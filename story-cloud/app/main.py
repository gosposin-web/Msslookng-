import asyncio
import csv
import hashlib
import hmac
import html
import io
import json
import logging
import re
import secrets
import tempfile
import uuid
from contextlib import AsyncExitStack,asynccontextmanager, suppress
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, Response, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.gzip import GZipMiddleware
from pydantic import BaseModel, Field
from fastapi.exceptions import RequestValidationError
from fastapi.exception_handlers import request_validation_exception_handler

from .archive import ArchiveError, MAX_UPLOAD, extract_tdata
from .config import Config
from .db import DB, now
from . import fleet_safety
from .accounts import AccountHub, MAX_ACCOUNTS, QUEUE_SLOTS
from .dialogs import DialogReader
from .progress import Operations, mark_stage
from .channels import create_channel as create_owned_channel, sync_channels
from .account_settings import choices as settings_choices, apply as apply_selected_settings
from .chat_cleanup import (start as start_chat_cleanup, cancel as cancel_chat_cleanup,
                           public_state as chat_cleanup_state)
from .account_appeal import begin_appeal, stop_appeal, public_appeal
from .reaction_limits import (pacing_budget, save_settings as save_reaction_settings,
                              record_flood_wait, require_no_flood_wait)
from .work_schedule import state as work_state, save as save_work_schedule
from .channel_posts import MAX_CHANNEL_POSTS
from .telegram import TelegramError, TelegramGateway, normalize_chat, api_credentials, PROFILE_GUARD
from .worker import VIEW_LIMIT_24H, Worker
from .policy import REACTION_LIMIT_24H, REACTION_POLICY_VERSION
from .account_safety import (public_state as public_safety, protect, require_active,
                             check_recovery, set_watch, set_reactions, resume_recovered)
from .snapshot import SnapshotStore, SnapshotError
from .account_access import AccountAccessError, account_error
from .avatar import MAX_PHOTO_UPLOAD, prepare_avatar
from .diagnostics import import_diagnostic, public_view_error
from .chat_files import MAX_CHAT_FILE, MAX_FILE_CHATS, ChatFileError, parse_chat_file
from .source_store import SourceStoreError, add_source as store_source, import_sources, control_import, start_scan
from .masslook_tasks import create_task, list_tasks, task_chats, control_task
from .task_deletion import hide_task, hide_job, bulk_control
from .discovery import state as discovery_state, save_settings as save_discovery_settings
from .task_reports import reaction_stats, REACTION_REASONS, chat_report, report_csv
from .dashboard import dashboard as read_dashboard, task_options, task_dashboard, Reader as DashboardReader
from .profile_generator import (generate as generate_profile, latest as latest_generation,
                                get_result as generation_result, avatar as generated_avatar)
from .people_imports import (MAX_PEOPLE_FILE, PeopleImportError, PeopleList,
                             normalize_person, parse_people_file, queue_people)
from .proxies import ProxyStoreError

STATIC = Path(__file__).parent / 'static'
COOKIE = 'story_cloud_session'


def conditional_json(request,payload):
    response=JSONResponse(payload)
    etag='W/"'+hashlib.sha256(response.body).hexdigest()+'"'
    headers={'ETag':etag,'Cache-Control':'private, no-store',
             'Vary':'Cookie, X-Story-User, X-Story-Account, Accept-Encoding'}
    candidates=request.headers.get('if-none-match','').split(',')
    if any(tag.strip()=='*' or tag.strip().removeprefix('W/')==etag[2:] for tag in candidates):
        return Response(status_code=304,headers=headers)
    response.headers.update(headers)
    return response


class BodyLimitMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope['type']!='http':
            return await self.app(scope,receive,send)
        limit = (MAX_UPLOAD+128*1024 if scope['path']=='/api/account/tdata' else
                 MAX_CHAT_FILE+64*1024 if scope['path'] in ('/api/sources/import','/api/people/import','/api/masslook/tasks') else
                 MAX_PHOTO_UPLOAD+64*1024 if scope['path']=='/api/account/profile/photo' else 128*1024)
        headers=dict(scope.get('headers',[]))
        try:
            content_length=int(headers.get(b'content-length',b'0'))
        except ValueError:
            return await JSONResponse({'detail':'Некорректная длина запроса.'},status_code=400)(scope,receive,send)
        if content_length>limit:
            return await JSONResponse({'detail':'Размер запроса превышает лимит.'},status_code=413)(scope,receive,send)
        total=0
        started=False

        async def limited_receive():
            nonlocal total
            message=await receive()
            total+=len(message.get('body',b''))
            if total>limit:
                raise HTTPException(413,'Размер запроса превышает лимит.')
            return message

        async def guarded_send(message):
            nonlocal started
            if message['type']=='http.response.start':
                started=True
            await send(message)
        try:
            await self.app(scope,limited_receive,guarded_send)
        except HTTPException as exc:
            if not started:
                await JSONResponse({'detail':exc.detail},status_code=exc.status_code)(scope,receive,send)
            else:
                raise


class LoginInput(BaseModel):
    password: str = Field(min_length=1,max_length=512)


class SourceInput(BaseModel):
    ref: str = Field(min_length=1,max_length=200)
    mode: str = 'members'
    max_users: int = Field(default=300,ge=1,le=5000)


class ViewInput(BaseModel):
    user_ids: list[str] = Field(min_length=1,max_length=500)
    delay: int = Field(default=15,ge=5,le=300)


class MasslookInput(BaseModel):
    delay: int = Field(default=5,ge=5,le=300)


class PersonInput(BaseModel):
    username: str = Field(min_length=1, max_length=200)
    request_id: str = Field(default='', max_length=80)


class ControlInput(BaseModel):
    action: str


class ReviewedInput(BaseModel):
    revision: int = Field(strict=True, ge=1)
    reviewed: bool = Field(strict=True)


class JobsPauseInput(BaseModel):
    model_config = {'extra': 'forbid'}
    paused: bool = Field(strict=True)
    revision: int = Field(strict=True, ge=0)
    resume_all: bool = Field(default=False, strict=True)


class SwitchInput(BaseModel):
    enabled: bool


class ReactionPacingInput(BaseModel):
    minute_limit: int = Field(ge=1,le=30,strict=True)
    hour_limit: int = Field(ge=1,le=777,strict=True)
    interval_seconds: int = Field(ge=1,le=300,strict=True)


class WorkScheduleInput(BaseModel):
    model_config = {'extra': 'forbid'}
    mode: Literal['always','intervals']
    timezone: str = Field(min_length=1,max_length=64)
    intervals: list[dict[str,str]] = Field(default_factory=list,max_length=8)


class DiscoveryInput(BaseModel):
    model_config = {'extra': 'forbid'}
    hour_limit: int = Field(ge=1,le=3000,strict=True)
    day_limit: int = Field(ge=1,le=10000,strict=True)
    cache_seconds: int = Field(ge=0,le=600,strict=True)


class SettingsAccountTarget(BaseModel):
    model_config = {'extra': 'forbid'}
    slot: int = Field(ge=1,le=MAX_ACCOUNTS,strict=True)
    user_id: str = Field(pattern=r'^[0-9]{1,24}$')


class SelectedDiscoverySettings(DiscoveryInput):
    model_config = {'extra': 'forbid'}


class SelectedReactionSettings(ReactionPacingInput):
    model_config = {'extra': 'forbid'}


class SelectedDiscoveryInput(BaseModel):
    model_config = {'extra': 'forbid'}
    targets: list[SettingsAccountTarget] = Field(min_length=1,max_length=MAX_ACCOUNTS)
    settings: SelectedDiscoverySettings


class SelectedReactionsInput(BaseModel):
    model_config = {'extra': 'forbid'}
    targets: list[SettingsAccountTarget] = Field(min_length=1,max_length=MAX_ACCOUNTS)
    settings: SelectedReactionSettings | None = None
    enabled: bool | None = Field(default=None,strict=True)


class TaskTarget(BaseModel):
    model_config = {'extra': 'forbid'}
    kind: Literal['task','job']
    id: str = Field(min_length=1,max_length=128)


class BulkTaskInput(BaseModel):
    model_config = {'extra': 'forbid'}
    action: Literal['pause','delete']
    items: list[TaskTarget] = Field(min_length=1,max_length=100)


class ProxyAssignmentInput(BaseModel):
    # Only an explicit null removes an assignment.
    proxy_id: str | None = Field(min_length=1,max_length=80)


class NameInput(BaseModel):
    first_name: str = Field(max_length=64)
    last_name: str = Field(default='',max_length=64)


class AboutInput(BaseModel):
    about: str = Field(default='',max_length=140)


class PersonalChannelInput(BaseModel):
    ref: str = Field(default='',max_length=200)


class ChannelInput(BaseModel):
    title: str = Field(min_length=1,max_length=128)
    about: str = Field(default='',max_length=255)
    username: str = Field(min_length=5,max_length=33)
    pin: bool = True
    request_id: str = Field(min_length=16,max_length=80)
    post_links: str = Field(default='',max_length=8000)
    hide_author: bool = False


class ChatCleanupInput(BaseModel):
    request_id: str = Field(min_length=16,max_length=80)
    account_id: str = Field(pattern=r'^[0-9]{1,24}$')


class UsernameCheckInput(BaseModel):
    username: str = Field(min_length=1,max_length=33)
    scope: Literal['profile','channel'] = 'profile'
    channel_id: str = Field(default='',max_length=32)


class UsernameInput(BaseModel):
    username: str = Field(default='',max_length=33)


class ProfileGenerationInput(BaseModel):
    request_id: str = Field(min_length=16,max_length=80,pattern=r'^[A-Za-z0-9_-]+$')


def create_app(config=None, gateway_factory=TelegramGateway, run_worker=True):
    config=config or Config.from_env()
    config.validate()
    cipher=config.cipher()
    hub=AccountHub(config.data_dir/'story-cloud.sqlite3',cipher,gateway_factory,Worker,
                   (lambda root:SnapshotStore(root,config)) if config.snapshot_site_url else None)
    db=hub.proxy('databases')
    gateway=hub.proxy('gateways')
    storage=hub.storage
    worker=hub.workers[1]
    dialogs=DialogReader()
    operations=Operations()
    for item in hub.gateways.values():
        item.account_lookup=hub.find_user
    # An unprivileged readiness document may be embedded only by the configured
    # panel. The return URL is configuration, never a visitor-supplied URL.
    try:
        origin=urlsplit(config.public_origin)
        wake_origin=(config.public_origin.rstrip('/') if origin.scheme=='https' and origin.hostname
                     and re.fullmatch(r'[A-Za-z0-9.-]+',origin.hostname) and not origin.username
                     and not origin.password and not origin.port and origin.path in ('','/')
                     and not origin.query and not origin.fragment else '')
    except ValueError:
        wake_origin=''
    logging.getLogger('telethon').setLevel(logging.CRITICAL)
    logging.getLogger('opentele').setLevel(logging.CRITICAL)

    @asynccontextmanager
    async def lifespan(app):
        storage_task=asyncio.create_task(storage.run(hub.close)) if storage else None
        tasks=[asyncio.create_task(item.run()) for item in hub.workers.values()] if run_worker else []
        try:
            yield
        finally:
            for task in tasks:
                task.cancel()
            for task in tasks:
                with suppress(asyncio.CancelledError):
                    await task
            try:
                if storage_task:
                    storage_task.cancel()
                    with suppress(asyncio.CancelledError):
                        await storage_task
                    await storage.close()
            finally:
                await hub.close()

    app=FastAPI(title='ZAVOD 2.1',lifespan=lifespan,docs_url=None,redoc_url=None,openapi_url=None)
    app.state.hub=hub
    app.state.db=hub.databases[1]
    app.state.gateway=hub.gateways[1]
    app.state.worker=worker
    app.state.storage=storage
    app.add_middleware(BodyLimitMiddleware)
    app.add_middleware(GZipMiddleware,minimum_size=1024,compresslevel=6)

    @app.exception_handler(SnapshotError)
    async def unavailable_storage(request, exc):
        return JSONResponse({'detail':str(exc)},status_code=503)

    @app.exception_handler(RequestValidationError)
    async def proxy_validation_error(request,exc):
        if request.url.path.startswith('/api/proxies') or request.url.path=='/api/account/proxy':
            return JSONResponse({'detail':'Проверьте поля настройки прокси.'},status_code=400)
        return await request_validation_exception_handler(request,exc)

    @app.middleware('http')
    async def headers(request,call_next):
        if storage and not storage.ready and request.url.path.startswith('/api/') and request.url.path!='/api/auth/me':
            return JSONResponse({'detail':'Бесплатный сервер восстанавливается. Подождите около минуты.'},status_code=503)
        login=None
        if request.url.path.startswith('/api/') and request.url.path!='/api/auth/login' and request.method not in ('GET','HEAD','OPTIONS'):
            try:
                login=authenticated(request)
            except HTTPException as exc:
                return JSONResponse({'detail':exc.detail},status_code=exc.status_code)
        if login and request.method=='POST' and fleet_safety.blocked_path(request.url.path) and fleet_safety.held(db):
            return JSONResponse({'detail':fleet_safety.MESSAGE,'code':'FLEET_HELD'},status_code=409)
        with operations.track(request,db.slot,login):
            response=await call_next(request)
            # A read or failed mutation may have just recorded a Telegram restriction.
            if storage and request.url.path.startswith('/api/') and (
                    (request.method not in ('GET','HEAD','OPTIONS') and response.status_code<400)
                    or response.status_code in (400,429)):
                try:
                    mark_stage('save')
                    await storage.flush()
                except SnapshotError as exc:
                    return JSONResponse({'detail':str(exc)},status_code=503)
        response.headers.setdefault('Cache-Control','no-store')
        response.headers['X-Content-Type-Options']='nosniff'
        response.headers['Referrer-Policy']='no-referrer'
        response.headers['X-Frame-Options']='DENY'
        response.headers['Content-Security-Policy']="default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; script-src 'self'; connect-src 'self'; base-uri 'self'; frame-ancestors 'none'; form-action 'self'"
        if request.url.path=='/wake' and wake_origin and response.status_code==200:
            # /wake contains only public readiness and a fixed return link.
            del response.headers['X-Frame-Options']
            response.headers['Content-Security-Policy']=response.headers['Content-Security-Policy'].replace("frame-ancestors 'none'",'frame-ancestors '+wake_origin)
        if config.cookie_secure:
            response.headers['Strict-Transport-Security']='max-age=31536000'
        return response

    @app.middleware('http')
    async def account_context(request,call_next):
        raw=request.headers.get('x-story-account')
        if raw is None and request.method in ('GET','HEAD') and (request.url.path=='/api/account/profile/photo' or
                request.url.path.startswith('/api/account/profile/generator/avatar/')):
            raw=request.query_params.get('account')
        raw=raw or '1'
        if not re.fullmatch(r'[1-9][0-9]?',raw) or int(raw)>MAX_ACCOUNTS:
            return JSONResponse({'detail':f'Выберите аккаунт от 1 до {MAX_ACCOUNTS}.'},status_code=400)
        token=hub.bind(1 if request.url.path.startswith('/api/auth/') else int(raw))
        try:
            return await call_next(request)
        finally:
            hub.reset(token)

    def check_origin(request):
        origin=request.headers.get('origin')
        expected=config.public_origin or str(request.base_url).rstrip('/')
        if origin and origin!=expected:
            raise HTTPException(403,'Запрос с другого сайта отклонён.')

    def authenticated(request: Request):
        bridge=request.headers.get('x-story-bridge-secret','')
        bridge_user=request.headers.get('x-story-user','')
        if config.bridge_secret and bridge_user and hmac.compare_digest(bridge,config.bridge_secret):
            token=hmac.new(config.bridge_secret.encode(),bridge_user.encode(),hashlib.sha256).hexdigest()
            login={'csrf':token,'token_hash':'bridge','expires':now()+43200}
            if request.method not in ('GET','HEAD','OPTIONS'):
                check_origin(request)
                if not hmac.compare_digest(request.headers.get('x-csrf-token',''),token):
                    raise HTTPException(403,'Обновите страницу и повторите действие.')
            return login
        token=request.cookies.get(COOKIE,'')
        login=hub.databases[1].one('SELECT * FROM logins WHERE token_hash=? AND expires>?',
                     (hashlib.sha256(token.encode()).hexdigest(),now())) if token else None
        if not login:
            raise HTTPException(401,'Войдите в панель.')
        if request.method not in ('GET','HEAD','OPTIONS'):
            check_origin(request)
            if not hmac.compare_digest(request.headers.get('x-csrf-token',''),login['csrf']):
                raise HTTPException(403,'Обновите страницу и повторите действие.')
        return login

    def need_account():
        if not db.account():
            raise HTTPException(409,'Сначала подключите аккаунт во вкладке «Аккаунт».')

    @app.get('/health')
    def health():
        healthy=not storage or (storage.ready and storage.healthy)
        return {'ok':True,'service':'story-cloud','ready':healthy,
                'storage_state':'ready' if healthy else 'restoring' if not storage.ready else 'checkpoint_error' if storage.error else 'lease_expired',
                'mode':'free' if config.free_mode else 'standard',
                'api_mode':'custom' if config.telegram_api_id and config.telegram_api_hash else 'public' if config.public_api_defaults else 'required'}

    @app.get('/wake',response_class=Response)
    def wake():
        if not wake_origin:
            raise HTTPException(404,'Страница запуска не настроена.')
        return Response((STATIC/'wake.html').read_text().replace('__STORY_PANEL_ORIGIN__',html.escape(wake_origin,quote=True)),
                        media_type='text/html',headers={'Cache-Control':'no-store'})

    @app.post('/api/auth/login')
    def login(body: LoginInput, request: Request, response: Response):
        check_origin(request)
        # Password and request bodies are never written to logs or application state.
        ip=hashlib.sha256(((request.client.host if request.client else 'unknown')+config.encryption_secret).encode()).hexdigest()
        db.execute('DELETE FROM login_failures WHERE created_at<?',(now()-900,))
        if db.one('SELECT COUNT(*) n FROM login_failures WHERE ip=?',(ip,))['n']>=5:
            raise HTTPException(429,'Слишком много попыток. Подождите 15 минут.')
        if not hmac.compare_digest(hashlib.sha256(body.password.encode()).digest(),hashlib.sha256(config.admin_password.encode()).digest()):
            db.execute('INSERT INTO login_failures VALUES(?,?)',(ip,now()))
            raise HTTPException(401,'Неверный пароль панели.')
        token=secrets.token_urlsafe(32)
        csrf=secrets.token_urlsafe(32)
        db.execute('DELETE FROM logins WHERE expires<=?',(now(),))
        db.execute('INSERT INTO logins VALUES(?,?,?)',(hashlib.sha256(token.encode()).hexdigest(),csrf,now()+43200))
        response.set_cookie(COOKIE,token,httponly=True,secure=config.cookie_secure,samesite='strict',max_age=43200,path='/')
        return {'csrf':csrf}

    @app.get('/api/auth/me')
    def me(login=Depends(authenticated)):
        return {'csrf':login['csrf']}

    @app.post('/api/auth/logout')
    def logout(request: Request,response: Response,login=Depends(authenticated)):
        db.execute('DELETE FROM logins WHERE token_hash=?',(login['token_hash'],))
        response.delete_cookie(COOKIE,path='/',secure=config.cookie_secure,httponly=True,samesite='strict')
        return {'ok':True}

    @app.get('/api/safety')
    def safety_report(login=Depends(authenticated)):
        return fleet_safety.report(hub.databases[1])

    @app.post('/api/safety/jobs')
    async def set_all_jobs(body: JobsPauseInput,login=Depends(authenticated)):
        if body.resume_all and storage:
            generation = storage.restore_generation
            if not storage.healthy:
                raise HTTPException(503,'Хранилище ещё не готово. Задания не запущены.')
            try:
                await storage.flush()
            except SnapshotError as exc:
                raise HTTPException(503,str(exc)) from None
            if not storage.healthy or storage.restore_generation != generation:
                raise HTTPException(503,'Идёт восстановление данных. Задания не запущены.')
        try:
            return fleet_safety.set_jobs_paused(hub.databases[1], paused=body.paused,
                                                revision=body.revision, resume_all=body.resume_all)
        except ValueError as exc:
            raise HTTPException(409,str(exc)) from None

    @app.post('/api/safety/pause')
    async def pause_all(login=Depends(authenticated)):
        return fleet_safety.change(hub.databases[1])

    @app.post('/api/safety/review')
    async def review_all(body: ReviewedInput,login=Depends(authenticated)):
        if not body.reviewed:
            raise HTTPException(400,'Подтвердите проверку аккаунтов.')
        if any(g.lock.locked() for g in hub.gateways.values()) or hub.import_lock.locked():
            raise HTTPException(409,'Дождитесь завершения уже отправленного запроса.')
        try:
            return fleet_safety.change(hub.databases[1],review=body.revision)
        except ValueError as exc:
            raise HTTPException(409,str(exc)) from None

    @app.get('/api/accounts')
    def accounts(login=Depends(authenticated)):
        return {'accounts':hub.public_accounts(),'active_account':db.slot,'max_accounts':MAX_ACCOUNTS,'queue_slots':QUEUE_SLOTS}

    @app.get('/api/account/progress')
    async def current_progress(request: Request,login=Depends(authenticated)):
        return {'active_account':db.slot,'progress':operations.read(request,db.slot,login,gateway)}

    @app.get('/api/state')
    def state(request: Request,login=Depends(authenticated)):
        with db.panel_state() as selected:
            return state_response(request, selected)

    def state_response(request, db):
        counts=db.one("SELECT COUNT(*) people,COALESCE(SUM(EXISTS(SELECT 1 FROM json_each(p.stories) s WHERE json_extract(s.value,'$.expires')>?)),0) active FROM people p",(now(),))
        sources=db.all('''SELECT s.*,(SELECT COUNT(*) FROM source_people sp WHERE sp.source_id=s.id) AS collected,
                          j.status scan_status,j.message scan_message,j.id scan_id
                          FROM sources s LEFT JOIN jobs j ON j.id=(SELECT id FROM jobs WHERE hidden=0 AND source_id=s.id AND kind IN ('scan','masslook') ORDER BY created_at DESC,rowid DESC LIMIT 1)
                          ORDER BY s.created_at DESC,s.rowid DESC''')
        jobs=[]
        for row in db.all("SELECT * FROM jobs WHERE hidden=0 AND NOT EXISTS(SELECT 1 FROM masslook_task_jobs m WHERE m.job_id=jobs.id) ORDER BY CASE status WHEN 'running' THEN 0 WHEN 'waiting' THEN 1 WHEN 'queued' THEN 2 WHEN 'paused' THEN 3 ELSE 4 END,created_at DESC,rowid DESC LIMIT 600"):
            p=json.loads(row['payload'])
            item = db.public_job(row)|{'total':len(p.get('user_ids',[])) if row['kind']=='view' else row['collected'],
                                       'phase':p.get('phase','gather')}
            item['reaction_stats']=reaction_stats(row['reaction_stats'])
            if row['kind']=='masslook':item.update(batch_size=1,batch_pending=max(0,len(p.get('user_ids',[]))-p.get('position',0)))
            if row['kind'] in ('masslook','view'):item['last_view_error']=public_view_error(p.get('last_view_error'))
            if row['kind']=='people_import':
                item.update(total=len(p.get('refs',[])), processed=p.get('position',0),
                            added=p.get('added',0), rejected=p.get('rejected',0),
                            duplicate_users=p.get('duplicate_users',0), import_errors=p.get('errors',[])[:20])
            if row['kind']=='channel_posts':
                results=p.get('results',[])[:MAX_CHANNEL_POSTS]
                item.update(total=len(p.get('post_links',[])),processed=p.get('position',0),
                            channel_title=p.get('channel_title','Канал'),
                            published=sum(r['status']=='forwarded' for r in results),
                            published_messages=sum(r.get('messages',0) for r in results),
                            rejected=sum(r['status']=='skipped' for r in results),
                            post_results=results,uncertain_post=bool(p.get('sending')))
            jobs.append(item)
        cooldown=db.one("SELECT value FROM runtime WHERE key='telegram_wait_until'")
        head=db.one("SELECT id,status,message FROM jobs WHERE hidden=0 AND kind='masslook' AND status IN ('queued','running','waiting','paused') ORDER BY created_at,rowid LIMIT 1")
        queue_pause=None
        if head and head['status']=='paused' and not db.one("SELECT id FROM jobs WHERE hidden=0 AND kind='masslook' AND status IN ('queued','running','waiting')"):
            waiting=db.one("SELECT COUNT(*) n FROM jobs WHERE hidden=0 AND kind='masslook' AND status IN ('queued','waiting')")['n']
            queue_pause={'id':head['id'],'message':head['message'],'waiting_count':waiting}
        job_counts={r['status']:r['n'] for r in db.all('SELECT status,COUNT(*) n FROM jobs WHERE hidden=0 GROUP BY status')}
        imports=db.all('''SELECT i.id,i.created_at,COUNT(j.id) total,
                           SUM(j.status='queued') queued,SUM(j.status='running') running,
                           SUM(j.status='waiting') waiting,SUM(j.status='paused') paused,
                           SUM(j.status='done') done,SUM(j.status='failed') failed,SUM(j.status='cancelled') cancelled
                           FROM source_imports i JOIN source_import_jobs ij ON ij.import_id=i.id
                           JOIN jobs j ON j.id=ij.job_id
                           WHERE j.hidden=0 AND NOT EXISTS(SELECT 1 FROM masslook_tasks t WHERE t.request_id='legacy_'||i.id)
                           GROUP BY i.id ORDER BY i.created_at DESC,i.rowid DESC LIMIT 5''')
        budget=db.view_budget()
        payload={'account':db.public_account(),'accounts':hub.public_accounts(),'active_account':db.slot,'max_accounts':MAX_ACCOUNTS,'queue_slots':QUEUE_SLOTS,'module_version':2,'workspace_version':1,'task_version':3,
                'proxy':hub.proxy_store.selected(db.slot),
                'channels':db.all('SELECT id,title,username,created_at FROM channels ORDER BY created_at DESC LIMIT 100'),
                'sources':sources,'jobs':jobs,'events':db.all('SELECT * FROM events ORDER BY id DESC LIMIT 50'),
                'fleet_safety':fleet_safety.status(hub.databases[1]),'job_counts':job_counts,'job_total':sum(job_counts.values()),'source_imports':imports,'queue_pause':queue_pause,
                'masslook_tasks':list_tasks(db),
                'max_file_chats':MAX_FILE_CHATS,'task_delete_version':1,
                'discovery_version':1,'discovery':discovery_state(db),
                'task_bulk_version':1,'chat_report_version':1,'reaction_report_version':1,
                'dashboard_version':2,'profile_generator_version':2,'progress_version':1,'anime_version':1,'dialogs_version':1,'profile_generation':latest_generation(db),
                'reaction_reason_labels':REACTION_REASONS,
                'stats':{'people':counts['people'],'active':counts['active'],'views_24h':budget['confirmed']},
                'view_budget':budget,'reaction_limit_24h':REACTION_LIMIT_24H,'reaction_policy_version':REACTION_POLICY_VERSION,
                'reaction_pacing_version':1,'reaction_pacing':pacing_budget(db),'account_settings_version':1,
                'work_schedule_version':1,'work_schedule':work_state(db),
                'safety_version':1,'account_safety':public_safety(db),'appeal_version':1,
                'account_appeal':public_appeal(db,gateway.cipher),'channel_management_version':2,
                'chat_cleanup_version':1,'chat_cleanup':chat_cleanup_state(db),'queue_recovery_version':1,
                'view_limit_24h':VIEW_LIMIT_24H,'cooldown_until':cooldown['value'] if cooldown else 0,
                'telegram_api_configured':bool(config.telegram_api_id and config.telegram_api_hash) or config.public_api_defaults,
                'telegram_api_mode':'custom' if config.telegram_api_id and config.telegram_api_hash else 'public' if config.public_api_defaults else 'required',
                'auth_mode':'chatgpt' if config.bridge_secret else 'password',
                'free_mode':config.free_mode,'storage_error':storage.error if storage else '',
                'storage_capacity':storage.capacity() if isinstance(storage,SnapshotStore) else None}
        return conditional_json(request,payload)

    @app.get('/api/proxies')
    def list_proxies(offset: int=0,limit: int=50,login=Depends(authenticated)):
        try:return hub.proxy_store.list(offset,limit)|{'selected':hub.proxy_store.selected(db.slot),'active_account':db.slot}
        except ProxyStoreError as exc:raise HTTPException(exc.status,str(exc)) from None

    @app.post('/api/proxies')
    def add_proxy(body: dict,login=Depends(authenticated)):
        try:return {'proxy':hub.proxy_store.save(body)}
        except ProxyStoreError as exc:raise HTTPException(exc.status,str(exc)) from None

    @app.patch('/api/proxies/{proxy_id}')
    async def edit_proxy(proxy_id: str,body: dict,login=Depends(authenticated)):
        slots=hub.proxy_store.assigned_slots(proxy_id)
        if any(hub.gateways[slot].lock.locked() for slot in slots):
            raise HTTPException(409,'Аккаунт с этим прокси занят. Приостановите его задание и повторите сохранение.')
        try:
            async with AsyncExitStack() as stack:
                for slot in slots:await stack.enter_async_context(hub.gateways[slot].lock)
                proxy=hub.proxy_store.save(body,proxy_id)
                for slot in slots:await hub.gateways[slot].close()
            return {'proxy':proxy}
        except ProxyStoreError as exc:raise HTTPException(exc.status,str(exc)) from None

    @app.delete('/api/proxies/{proxy_id}')
    def delete_proxy(proxy_id: str,login=Depends(authenticated)):
        try:hub.proxy_store.delete(proxy_id);return {'ok':True}
        except ProxyStoreError as exc:raise HTTPException(exc.status,str(exc)) from None

    @app.post('/api/account/proxy')
    async def assign_proxy(body: ProxyAssignmentInput,login=Depends(authenticated)):
        if gateway.lock.locked():raise HTTPException(409,'Аккаунт занят. Приостановите задание и повторите назначение прокси.')
        try:
            async with gateway.lock:
                result=hub.proxy_store.assign(db.slot,body.proxy_id)
                await gateway.close()
            return {'proxy':result,'active_account':db.slot}
        except ProxyStoreError as exc:raise HTTPException(exc.status,str(exc)) from None

    @app.post('/api/account/tdata')
    async def import_tdata(request: Request,file: UploadFile=File(...),api_id: int=Form(0),
                           api_hash: str=Form(''),passcode: str=Form(''),password: str=Form(''),
                           login=Depends(authenticated)):
        if db.account():
            raise HTTPException(409,'Сначала отключите текущий аккаунт.')
        if gateway.lock.locked() or hub.import_lock.locked():
            raise HTTPException(409,'Другое действие или импорт ещё выполняется. Попробуйте позже.')
        try:
            api_id,api_hash=api_credentials(config,api_id,api_hash)
        except TelegramError as exc:
            raise HTTPException(400,str(exc)) from None
        if len(passcode)>512 or len(password)>512:
            raise HTTPException(400,'Слишком длинный пароль.')
        stage = 'archive_read'
        mark_stage(stage)
        try:
            async with hub.import_lock, gateway.lock:
                check_telegram_cooldown()
                if storage:
                    await storage.flush()
                with tempfile.TemporaryDirectory(prefix='story-tdata-') as temp:
                    root=Path(temp)
                    archive=root/'account.zip'
                    size=0
                    with open(archive,'wb') as dst:
                        archive.chmod(0o600)
                        while chunk:=await file.read(64*1024):
                            size+=len(chunk)
                            if size>MAX_UPLOAD:
                                raise HTTPException(413,'Максимальный размер ZIP — 20 МБ.')
                            dst.write(chunk)
                    extracted=root/'tdata'
                    extracted.mkdir(mode=0o700)
                    stage = 'archive_extract'
                    mark_stage(stage)
                    folder=await asyncio.to_thread(extract_tdata,archive,extracted)
                    async with asyncio.timeout(90):
                        stage = 'gateway'
                        mark_stage(stage)
                        gateway.import_stage = 'desktop_read'
                        await gateway.import_tdata(folder,api_id,api_hash,passcode,password)
        except HTTPException:
            raise
        except ArchiveError as exc:
            return error_response(AccountAccessError('TDATA_ARCHIVE_INVALID',str(exc),
                                  'Загрузите ZIP с файлами авторизации вашего Telegram Desktop.'),import_stage=stage)
        except SnapshotError as exc:
            logging.getLogger('uvicorn.error.story_cloud').warning(
                'account_import_blocked slot=%s code=STORAGE_UNAVAILABLE stage=%s',db.slot,stage)
            raise HTTPException(503,str(exc)) from None
        except Exception as exc:
            return error_response(exc,import_stage=getattr(gateway,'import_stage','unknown') if stage=='gateway' else stage)
        finally:
            await file.close()
        return {'ok':True}

    def check_telegram_cooldown():
        require_no_flood_wait(db)

    def error_response(exc, *, import_stage=''):
        error = account_error(exc)
        if db.account():protect(db,error)
        payload = error.payload()
        if import_stage:
            payload.update(import_diagnostic(exc,error.code,import_stage))
            logging.getLogger('uvicorn.error.story_cloud').warning(
                'account_import_failed slot=%s code=%s stage=%s diagnostic_id=%s',
                db.slot,error.code,import_stage,payload.get('diagnostic_id',''))
        if error.retry_after and not getattr(error,'cached_restriction',False):
            record_flood_wait(db,error.retry_after)
        status = 429 if error.retry_after else 500 if error.code=='CLIENT_INTERNAL_ERROR' else 400
        return JSONResponse(payload,status_code=status,
                            headers={'Retry-After':str(error.retry_after)} if error.retry_after else {})

    @asynccontextmanager
    async def profile_lock(wait):
        try:
            async with asyncio.timeout(wait):
                await gateway.lock.acquire()
        except TimeoutError:
            raise HTTPException(409,'Аккаунт занят. Дождитесь окончания действия и попробуйте ещё раз.') from None
        try:yield
        finally:gateway.lock.release()

    async def profile_action(operation, *, mutation=False, result_key='account', timeout=45, wait_for_lock=0):
        need_account()
        if gateway.lock.locked() and not wait_for_lock:
            raise HTTPException(409,'Аккаунт занят другим действием. Дождитесь его окончания или приостановите задание.')
        try:
            async with profile_lock(wait_for_lock or 45):
                need_account()
                check_telegram_cooldown()
                identity=db.account()['user_id']
                generation=getattr(storage,'restore_generation',0)
                def guard_profile():
                    if storage and (not storage.ready or generation!=storage.restore_generation):
                        raise SnapshotError('Сохранение восстановлено во время изменения профиля. Проверьте результат без повторной отправки.')
                    if not db.account() or db.account()['user_id']!=identity:
                        raise AccountAccessError('ACCOUNT_CHANGED','Подключение аккаунта изменилось. Действие остановлено.')
                if storage:
                    await storage.flush()
                guard_profile()
                token=PROFILE_GUARD.set(guard_profile)
                try:
                    async with asyncio.timeout(timeout):
                        profile = await operation()
                    guard_profile()
                    if mutation:db.event('Профиль обновлён в Telegram.')
                    # Profile reads update the durable cache too.
                    if storage:await storage.flush()
                    guard_profile()
                    return {'ok':True,result_key:profile}
                finally:PROFILE_GUARD.reset(token)
        except HTTPException:
            raise
        except SnapshotError as exc:
            raise HTTPException(503,str(exc)) from None
        except Exception as exc:
            return error_response(exc)

    @app.get('/api/account/dialogs/{kind}')
    async def read_dialogs(kind: Literal['inbox','archive','history'], request: Request,
                           login=Depends(authenticated)):
        check_origin(request)
        if config.bridge_secret and login['token_hash'] != 'bridge':
            raise HTTPException(403,'Откройте диалоги через личную панель.')
        if not hmac.compare_digest(request.headers.get('x-csrf-token','').encode(),login['csrf'].encode()):
            raise HTTPException(403,'Обновите страницу и заново откройте диалоги.')
        owner=request.headers.get('x-story-dialog-owner','')
        ref=request.headers.get('x-story-dialog','')
        if request.headers.get('x-story-account') != str(db.slot) or not owner:
            raise HTTPException(400,'Выберите аккаунт для просмотра диалогов.')
        if (ref or kind=='history') and not re.fullmatch(r'[A-Za-z0-9_-]{32}',ref):
            raise HTTPException(400,'Откройте диалог через список аккаунта.')

        async def read():
            account=db.account()
            if owner!=str(account['user_id']):
                raise HTTPException(409,'Аккаунт изменился. Обновите список диалогов.')
            require_active(db)
            result=await dialogs.read(gateway,account,db.slot,login['csrf'],
                                      getattr(storage,'restore_generation',0),kind,ref)
            if db.account()['credential']!=account['credential']:
                raise HTTPException(409,'Подключение изменилось. Откройте диалоги заново.')
            return result
        return await profile_action(read,result_key='page',timeout=25,wait_for_lock=4)

    @app.get('/api/account/chat-cleanup')
    def cleanup_status(login=Depends(authenticated)):
        return {'cleanup':chat_cleanup_state(db),'active_account':db.slot}

    @app.post('/api/account/chat-cleanup')
    async def cleanup_start(body: ChatCleanupInput,login=Depends(authenticated)):
        try:
            result=start_chat_cleanup(db,body.request_id,body.account_id)
            if storage:await storage.flush()
            return {'ok':True,'cleanup':result,'active_account':db.slot}
        except SnapshotError as exc:raise HTTPException(503,str(exc)) from None
        except AccountAccessError as exc:return error_response(exc)

    @app.post('/api/account/chat-cleanup/{request_id}/cancel')
    async def cleanup_cancel(request_id: str,login=Depends(authenticated)):
        try:
            result=cancel_chat_cleanup(db,request_id)
            if storage:await storage.flush()
            return {'ok':True,'cleanup':result,'active_account':db.slot}
        except SnapshotError as exc:raise HTTPException(503,str(exc)) from None
        except AccountAccessError as exc:return error_response(exc)

    @app.get('/api/account/profile')
    async def profile(login=Depends(authenticated)):
        return await profile_action(gateway.read_profile)

    @app.post('/api/account/recovery/check')
    async def recovery_check(login=Depends(authenticated)):
        try:return {'ok':True,'safety':await check_recovery(db,gateway,storage)}
        except SnapshotError as exc:raise HTTPException(503,str(exc)) from None
        except Exception as exc:return error_response(exc)

    @app.post('/api/account/recovery/appeal')
    async def recovery_appeal(login=Depends(authenticated)):
        need_account()
        if gateway.lock.locked():raise HTTPException(409,'Аккаунт занят. Дождитесь окончания текущего действия.')
        try:
            async with gateway.lock:
                if storage:await storage.flush()
                result=begin_appeal(db,gateway.cipher)
                if storage:await storage.flush()
                return {'ok':True,'appeal':result,'safety':public_safety(db)}
        except SnapshotError as exc:raise HTTPException(503,str(exc)) from None
        except Exception as exc:return error_response(exc)

    @app.post('/api/account/recovery/appeal-stop')
    async def recovery_appeal_stop(login=Depends(authenticated)):
        need_account()
        if gateway.lock.locked():raise HTTPException(409,'Дождитесь окончания текущего шага апелляции.')
        try:
            async with gateway.lock:
                result=stop_appeal(db,gateway.cipher)
                if storage:await storage.flush()
                return {'ok':True,'appeal':result,'safety':public_safety(db)}
        except SnapshotError as exc:raise HTTPException(503,str(exc)) from None
        except Exception as exc:return error_response(exc)

    @app.post('/api/account/recovery/watch')
    async def recovery_watch(body: SwitchInput,login=Depends(authenticated)):
        try:
            result=set_watch(db,body.enabled)
            if storage:await storage.flush()
            return {'ok':True,'safety':result}
        except SnapshotError as exc:raise HTTPException(503,str(exc)) from None
        except Exception as exc:return error_response(exc)

    @app.post('/api/account/recovery/resume')
    async def recovery_resume(login=Depends(authenticated)):
        try:
            if storage:await storage.flush()
            result=resume_recovered(db)
            if storage:await storage.flush()
            return {'ok':True,'safety':result}
        except SnapshotError as exc:raise HTTPException(503,str(exc)) from None
        except Exception as exc:return error_response(exc)

    @app.get('/api/accounts/settings')
    def selected_settings_choices(login=Depends(authenticated)):
        return {'accounts':settings_choices(hub),'active_account':db.slot,'max_accounts':MAX_ACCOUNTS}

    async def selected_settings(targets,kind,values=None,enabled=None):
        try:
            result=await apply_selected_settings(hub,storage,[target.model_dump() for target in targets],
                                                 kind=kind,values=values,enabled=enabled)
            return {'ok':True,**result,'active_account':db.slot}
        except ValueError as exc:raise HTTPException(422,str(exc)) from None
        except SnapshotError as exc:raise HTTPException(503,str(exc)) from None

    @app.post('/api/accounts/settings/discovery')
    async def selected_discovery(body: SelectedDiscoveryInput,login=Depends(authenticated)):
        return await selected_settings(body.targets,'discovery',body.settings.model_dump())

    @app.post('/api/accounts/settings/reactions')
    async def selected_reactions(body: SelectedReactionsInput,login=Depends(authenticated)):
        values=body.settings.model_dump() if body.settings is not None else None
        return await selected_settings(body.targets,'reactions',values,body.enabled)

    @app.post('/api/account/safety/reactions')
    async def safety_reactions(body: SwitchInput,login=Depends(authenticated)):
        if body.enabled and fleet_safety.held(db):
            raise HTTPException(409,fleet_safety.MESSAGE)
        try:
            result=set_reactions(db,body.enabled)
            if storage:await storage.flush()
            return {'ok':True,'safety':result}
        except SnapshotError as exc:raise HTTPException(503,str(exc)) from None
        except Exception as exc:return error_response(exc)

    @app.post('/api/account/safety/reaction-pacing')
    async def reaction_pacing(body: ReactionPacingInput,login=Depends(authenticated)):
        need_account()
        if gateway.lock.locked():raise HTTPException(409,'Аккаунт занят. Дождитесь завершения текущего действия.')
        try:
            async with gateway.lock:
                if storage:await storage.flush()
                generation=getattr(storage,'restore_generation',0)
                result=save_reaction_settings(db,body.model_dump())
                if storage:
                    await storage.flush()
                    if not storage.ready or generation!=storage.restore_generation:
                        raise SnapshotError('Хранилище восстановлено во время сохранения настроек. Повторите действие.')
                return {'ok':True,'reaction_pacing':result}
        except SnapshotError as exc:raise HTTPException(503,str(exc)) from None
        except Exception as exc:return error_response(exc)

    @app.post('/api/account/work-schedule')
    async def account_work_schedule(body: WorkScheduleInput,login=Depends(authenticated)):
        need_account()
        if gateway.lock.locked():raise HTTPException(409,'Аккаунт занят. Дождитесь завершения текущего шага.')
        try:
            async with gateway.lock:
                if storage:await storage.flush()
                generation=getattr(storage,'restore_generation',0)
                result=save_work_schedule(db,body.model_dump())
                if storage:
                    await storage.flush()
                    if not storage.ready or generation!=storage.restore_generation:
                        raise SnapshotError('Хранилище восстановлено во время сохранения расписания. Повторите действие.')
                return {'ok':True,'work_schedule':result}
        except ValueError as exc:raise HTTPException(422,str(exc)) from None
        except SnapshotError as exc:raise HTTPException(503,str(exc)) from None
        except Exception as exc:return error_response(exc)

    @app.post('/api/account/discovery')
    async def account_discovery(body: DiscoveryInput,login=Depends(authenticated)):
        need_account()
        # Settings are local writes. The next RPC rechecks them under its own
        # durable reservation, so a long scan need not lock out the phone UI.
        try:
            if storage:await storage.flush()
            generation=getattr(storage,'restore_generation',0)
            result=save_discovery_settings(db,body.model_dump())
            if storage:
                await storage.flush()
                if not storage.ready or generation!=storage.restore_generation:
                    raise SnapshotError('Хранилище восстановлено во время сохранения. Повторите действие.')
            return {'ok':True,'discovery':result}
        except ValueError as exc:raise HTTPException(422,str(exc)) from None
        except SnapshotError as exc:raise HTTPException(503,str(exc)) from None

    @app.post('/api/account/profile/name')
    async def profile_name(body: NameInput,login=Depends(authenticated)):
        return await profile_action(lambda:gateway.change_name(body.first_name,body.last_name),mutation=True)

    @app.post('/api/account/profile/generate')
    async def profile_generate(body: ProfileGenerationInput,login=Depends(authenticated)):
        need_account()
        if db.one('SELECT id FROM profile_generations WHERE id=?',(body.request_id,)):
            try:return {'ok':True,'generation':generation_result(db,body.request_id)|{'replayed':True}}
            except AccountAccessError as exc:return error_response(exc)
        used_surnames={item.get('last_name','') for item in hub.public_accounts()}
        return await profile_action(lambda:generate_profile(db,gateway,storage,body.request_id,used_surnames=used_surnames),
                                    result_key='generation',timeout=90,wait_for_lock=8)

    @app.get('/api/account/profile/generate/{request_id}')
    def profile_generation_status(request_id: str,login=Depends(authenticated)):
        try:return {'generation':generation_result(db,request_id)}
        except AccountAccessError:raise HTTPException(404,'Запрос генерации не найден.') from None

    @app.get('/api/account/profile/generator/avatar/{identifier}')
    async def generated_profile_avatar(identifier: str,request: Request,login=Depends(authenticated)):
        account=db.account()
        if not account or not db.one("SELECT id FROM profile_generations WHERE account_id=? AND json_extract(payload,'$.plan.avatar')=? LIMIT 1",
                                     (account['user_id'],identifier)):
            raise HTTPException(404,'Изображение не найдено.')
        try:_,thumbnail=await asyncio.to_thread(generated_avatar,identifier)
        except AccountAccessError:raise HTTPException(404,'Изображение не найдено.') from None
        etag='"'+hashlib.sha256(thumbnail).hexdigest()+'"'
        headers={'ETag':etag,'Cache-Control':'private, max-age=86400','Vary':'Cookie, X-Story-User, X-Story-Account'}
        if request.headers.get('if-none-match')==etag:return Response(status_code=304,headers=headers)
        return Response(thumbnail,media_type='image/jpeg',headers=headers)

    @app.post('/api/account/profile/about')
    async def profile_about(body: AboutInput,login=Depends(authenticated)):
        return await profile_action(lambda:gateway.change_about(body.about),mutation=True)

    @app.post('/api/account/profile/channel')
    async def profile_channel(body: PersonalChannelInput,login=Depends(authenticated)):
        return await profile_action(lambda:gateway.pin_channel(body.ref),mutation=True)

    @app.post('/api/account/channels')
    async def channel_create(body: ChannelInput,login=Depends(authenticated)):
        need_account()
        if gateway.lock.locked():
            raise HTTPException(409,'Аккаунт занят. Приостановите задание или дождитесь окончания действия.')
        try:
            async with gateway.lock:
                check_telegram_cooldown()
                if storage:
                    await storage.flush()
                async with asyncio.timeout(90):
                    result=await create_owned_channel(db,gateway,storage,body.title,body.about,body.username,body.pin,body.request_id,
                                                      body.post_links,body.hide_author)
                if storage:
                    await storage.flush()
                return result
        except SnapshotError as exc:
            raise HTTPException(503,str(exc)) from None
        except Exception as exc:
            return error_response(exc)

    @app.post('/api/account/channels/sync')
    async def channel_sync(login=Depends(authenticated)):
        return await profile_action(lambda:sync_channels(db,gateway,storage),result_key='channels_sync')

    @app.post('/api/account/username/check')
    async def username_check(body: UsernameCheckInput,login=Depends(authenticated)):
        return await profile_action(lambda:gateway.username_availability(body.username,body.scope,body.channel_id),
                                    result_key='username_check')

    @app.post('/api/account/channels/{channel_id}/username')
    async def channel_username(channel_id: str,body: UsernameInput,login=Depends(authenticated)):
        async def change():
            await gateway.channel_username(channel_id,body.username)
            return await gateway.read_profile()
        return await profile_action(change,mutation=True)

    @app.post('/api/account/profile/username')
    async def profile_username(body: UsernameInput,login=Depends(authenticated)):
        return await profile_action(lambda:gateway.change_username(body.username),mutation=True)

    @app.post('/api/account/profile/photo')
    async def profile_photo(file: UploadFile=File(...),login=Depends(authenticated)):
        need_account()
        try:
            data = await file.read(MAX_PHOTO_UPLOAD+1)
            photo,thumbnail = await asyncio.to_thread(prepare_avatar,data)
        except Exception as exc:
            return error_response(exc)
        finally:
            await file.close()
        return await profile_action(lambda:gateway.change_avatar(photo,thumbnail),mutation=True)

    @app.get('/api/account/profile/photo')
    def get_profile_photo(request: Request,login=Depends(authenticated)):
        row = db.one('SELECT photo,photo_revision FROM account_profile WHERE id=1')
        if not row or not row['photo']:
            raise HTTPException(404,'Аватарка не загружена.')
        etag = '"'+row['photo_revision']+'"'
        cache = {'ETag':etag,'Cache-Control':'private, max-age=300','Vary':'Cookie, X-Story-User'}
        if request.headers.get('if-none-match') == etag:
            return Response(status_code=304,headers=cache)
        return Response(row['photo'],media_type='image/jpeg',headers=cache)

    @app.delete('/api/account')
    async def disconnect(login=Depends(authenticated)):
        # Cancel first. Once the current RPC ends, the lock protects session revocation.
        db.execute("UPDATE jobs SET status='cancelled',message='Аккаунт отключён.' WHERE status IN ('queued','running','waiting','paused')")
        revoked=False
        async with gateway.lock:
            if db.account():
                try:
                    async with asyncio.timeout(15):
                        client=await gateway.client_for_account()
                        await client.log_out()
                        revoked=True
                except Exception:
                    pass
            await gateway.close()
            hub.proxy_store.assign(db.slot,None)
            with db.connect() as c:
                c.execute('DELETE FROM account')
                c.execute('DELETE FROM people')
                c.execute('DELETE FROM views')
                c.execute('DELETE FROM view_attempts')
                c.execute('DELETE FROM runtime')
                c.execute('DELETE FROM source_imports')
                c.execute('DELETE FROM people_imports')
                c.execute('DELETE FROM reaction_tasks')
                c.execute('DELETE FROM reaction_send_attempts')
                c.execute('DELETE FROM account_safety')
                c.execute('DELETE FROM account_appeals')
                c.execute('DELETE FROM discovery_usage')
                c.execute('DELETE FROM discovery_cache')
                c.execute('DELETE FROM channel_requests')
                c.execute('DELETE FROM channels')
                c.execute('DELETE FROM chat_cleanups')
                c.execute('DELETE FROM jobs WHERE id IN (SELECT job_id FROM masslook_task_jobs)')
                c.execute('DELETE FROM masslook_tasks')
            db.event('Аккаунт отключён. Локальные данные сессии и аудитории удалены.')
        return {'ok':True,'revoked':revoked,'message':('Облачная сессия завершена.' if revoked else 'Данные удалены. Завершите сессию ZAVOD 2.0 в настройках Telegram, если она осталась активной.')}

    @app.post('/api/sources')
    def add_source(body: SourceInput,login=Depends(authenticated)):
        try:
            ref=normalize_chat(body.ref)
        except TelegramError as exc:
            raise HTTPException(400,str(exc)) from None
        if body.mode not in ('members','authors'):
            raise HTTPException(400,'Выберите участников или авторов сообщений.')
        try:
            return {'id':store_source(db,ref,body.mode,body.max_users)}
        except SourceStoreError as exc:
            raise HTTPException(exc.status,str(exc)) from None

    @app.post('/api/sources/import')
    async def import_chats(file: UploadFile=File(...),mode: str=Form('members'),
                           max_users: int=Form(300),start_scans: bool=Form(True),request_id: str=Form(''),
                           auto_view: bool=Form(False),delay: int=Form(15),
                           login=Depends(authenticated)):
        try:
            if mode not in ('members','authors') or not 1<=max_users<=5000:
                raise HTTPException(400,'Выберите режим сбора и лимит от 1 до 5000 человек на каждый чат.')
            if not 5<=delay<=300:raise HTTPException(400,'Интервал просмотра — от 5 до 300 секунд.')
            data=await file.read(MAX_CHAT_FILE+1)
            parsed=await asyncio.to_thread(parse_chat_file,data,file.filename or '')
            if storage:
                await storage.flush()
            return import_sources(db,parsed,data,mode,max_users,start_scans,request_id or uuid.uuid4().hex,auto_view=auto_view,delay=delay)
        except ChatFileError as exc:
            raise HTTPException(400,str(exc)) from None
        except SourceStoreError as exc:
            raise HTTPException(exc.status,str(exc)) from None
        except SnapshotError as exc:
            raise HTTPException(503,str(exc)) from None
        finally:
            await file.close()

    @app.post('/api/source-imports/{import_id}/control')
    def control_chat_import(import_id: str,body: ControlInput,login=Depends(authenticated)):
        try:
            changed=control_import(db,import_id,body.action)
            if body.action=='cancel':db.cleanup_terminal_masslook()
            return {'ok':True,'changed':changed}
        except SourceStoreError as exc:
            raise HTTPException(exc.status,str(exc)) from None

    @app.delete('/api/sources/{source_id}')
    def delete_source(source_id: str,login=Depends(authenticated)):
        if db.one("SELECT id FROM jobs WHERE hidden=0 AND source_id=? AND status IN ('queued','running','waiting','paused')",(source_id,)):
            raise HTTPException(409,'Сначала остановите задание этого чата.')
        db.execute('DELETE FROM sources WHERE id=?',(source_id,))
        return {'ok':True}

    @app.post('/api/sources/{source_id}/scan')
    def scan(source_id: str,login=Depends(authenticated)):
        try:
            return {'id':start_scan(db,source_id)}
        except SourceStoreError as exc:
            raise HTTPException(exc.status,str(exc)) from None

    @app.post('/api/sources/{source_id}/masslook')
    def masslook(source_id: str,body: MasslookInput,login=Depends(authenticated)):
        try:
            return {'id':start_scan(db,source_id,auto_view=True,delay=body.delay)}
        except SourceStoreError as exc:
            raise HTTPException(exc.status,str(exc)) from None

    @app.post('/api/masslook/tasks')
    async def new_masslook_task(file: UploadFile=File(...),name: str=Form(...),mode: str=Form('members'),
                               max_users: int=Form(5000),delay: int=Form(5),request_id: str=Form(''),
                               login=Depends(authenticated)):
        try:
            data=await file.read(MAX_CHAT_FILE+1)
            parsed=await asyncio.to_thread(parse_chat_file,data,file.filename or '')
            if storage:await storage.flush()
            return create_task(db,parsed,data,name=name,filename=file.filename or '',mode=mode,
                               max_users=max_users,delay=delay,request_id=request_id or uuid.uuid4().hex)
        except ChatFileError as exc:
            raise HTTPException(400,str(exc)) from None
        except SourceStoreError as exc:
            raise HTTPException(exc.status,str(exc)) from None
        except SnapshotError as exc:
            raise HTTPException(503,str(exc)) from None
        finally:
            await file.close()

    @app.get('/api/masslook/tasks/{task_id}')
    def masslook_task_details(task_id: str,offset: int=0,limit: int=50,login=Depends(authenticated)):
        if not 0<=offset<=100000 or not 1<=limit<=50:raise HTTPException(400,'Некорректная страница чатов.')
        try:return task_chats(db,task_id,offset,limit)
        except SourceStoreError as exc:raise HTTPException(exc.status,str(exc)) from None

    @app.post('/api/masslook/tasks/{task_id}/control')
    def control_masslook_task(task_id: str,body: ControlInput,login=Depends(authenticated)):
        try:return control_task(db,task_id,body.action)
        except SourceStoreError as exc:raise HTTPException(exc.status,str(exc)) from None

    async def remove_task_card(identifier,*,group):
        try:
            if storage:await storage.flush()
            generation=getattr(storage,'restore_generation',0)
            result=hide_task(db,identifier) if group else hide_job(db,identifier)
            if storage:
                await storage.flush()
                if not storage.ready or generation!=storage.restore_generation:
                    raise SnapshotError('Хранилище восстановлено во время удаления. Обновите список и повторите действие.')
            return result
        except SourceStoreError as exc:raise HTTPException(exc.status,str(exc)) from None
        except SnapshotError as exc:raise HTTPException(503,str(exc)) from None

    @app.delete('/api/masslook/tasks/{task_id}')
    async def remove_masslook_task(task_id: str,login=Depends(authenticated)):
        return await remove_task_card(task_id,group=True)

    @app.delete('/api/jobs/{job_id}')
    async def remove_job(job_id: str,login=Depends(authenticated)):
        return await remove_task_card(job_id,group=False)

    @app.post('/api/tasks/bulk')
    async def bulk_tasks(body: BulkTaskInput,login=Depends(authenticated)):
        try:
            if storage:await storage.flush()
            generation=getattr(storage,'restore_generation',0)
            result=bulk_control(db,[item.model_dump() for item in body.items],body.action)
            if storage:
                await storage.flush()
                if not storage.ready or generation!=storage.restore_generation:
                    raise SnapshotError('Хранилище восстановлено во время группового действия. Обновите список и повторите.')
            return result
        except SourceStoreError as exc:raise HTTPException(exc.status,str(exc)) from None
        except SnapshotError as exc:raise HTTPException(503,str(exc)) from None

    @app.get('/api/reports/chats')
    def report_chats(sort: str='yield',offset: int=0,limit: int=25,login=Depends(authenticated)):
        try:return chat_report(db,sort=sort,offset=offset,limit=limit)
        except ValueError as exc:raise HTTPException(422,str(exc)) from None

    @app.get('/api/dashboard')
    def dashboard_snapshot(request: Request,scope: str='all',login=Depends(authenticated)):
        try:return conditional_json(request,read_dashboard(hub,db.slot,scope=scope))
        except ValueError as exc:raise HTTPException(422,str(exc)) from None

    @app.get('/api/dashboard/tasks')
    def dashboard_tasks(request: Request,offset: int=0,search: str='',login=Depends(authenticated)):
        try:
            if not 0<=offset<=2147483647 or len(search)>80:raise ValueError('Некорректные параметры списка заданий.')
            with hub.databases[1].connect() as c:
                c.execute('BEGIN');reader=DashboardReader(c,db.slot)
                result=task_options(reader,offset=offset,search=search) if db.provisioned and reader.account() else {'tasks':[],'total':0,'offset':0,'limit':50,'search':search}
                return conditional_json(request,result|{'active_account':db.slot})
        except ValueError as exc:raise HTTPException(422,str(exc)) from None

    @app.get('/api/dashboard/tasks/{kind}/{identifier}')
    def dashboard_task(request: Request,kind: str,identifier: str,login=Depends(authenticated)):
        try:
            if len(identifier)>128 or not db.provisioned:raise SourceStoreError('Задание не найдено.',404)
            with hub.databases[1].connect() as c:
                c.execute('BEGIN');reader=DashboardReader(c,db.slot)
                if not reader.account():raise SourceStoreError('Задание не найдено.',404)
                result=task_dashboard(reader,kind,identifier)|{'active_account':db.slot,'as_of':now()}
                return conditional_json(request,result)
        except SourceStoreError as exc:raise HTTPException(exc.status,str(exc)) from None

    @app.get('/api/reports/chats.csv')
    def export_chat_report(sort: str='yield',login=Depends(authenticated)):
        try:data=report_csv(db,sort=sort)
        except ValueError as exc:raise HTTPException(422,str(exc)) from None
        return Response(data,media_type='text/csv; charset=utf-8',
                        headers={'Content-Disposition':'attachment; filename="zavod-chat-report.csv"'})

    @app.post('/api/people')
    def add_person(body: PersonInput,login=Depends(authenticated)):
        try:
            ref=normalize_person(body.username)
            return queue_people(db,PeopleList([ref],0,[],0),ref.encode(),body.request_id or uuid.uuid4().hex)
        except PeopleImportError as exc:
            raise HTTPException(exc.status,str(exc)) from None

    @app.post('/api/people/import')
    async def import_people(file: UploadFile=File(...),request_id: str=Form(''),login=Depends(authenticated)):
        try:
            data=await file.read(MAX_PEOPLE_FILE+1)
            parsed=await asyncio.to_thread(parse_people_file,data,file.filename or '')
            if storage:
                await storage.flush()
            return queue_people(db,parsed,data,request_id or uuid.uuid4().hex)
        except PeopleImportError as exc:
            raise HTTPException(exc.status,str(exc)) from None
        except SnapshotError as exc:
            raise HTTPException(503,str(exc)) from None
        finally:
            await file.close()

    def people_query(search='',source='',active=False):
        sql='SELECT DISTINCT p.* FROM people p'
        args=[]
        filters=[]
        if source=='manual':
            filters.append("EXISTS(SELECT 1 FROM job_people jp JOIN jobs j ON j.id=jp.job_id WHERE jp.user_id=p.user_id AND j.kind='people_import')")
        elif source:
            sql+=' JOIN source_people sp ON sp.user_id=p.user_id'
            filters.append('sp.source_id=?')
            args.append(source)
        if search:
            filters.append('(p.name LIKE ? OR p.username LIKE ? OR p.user_id=?)')
            args.extend(['%'+search[:100]+'%','%'+search[:100]+'%',search[:100]])
        if active:
            filters.append("EXISTS(SELECT 1 FROM json_each(p.stories) s WHERE json_extract(s.value,'$.expires')>?)")
            args.append(now())
        if filters:
            sql+=' WHERE '+' AND '.join(filters)
        return sql+' ORDER BY p.checked_at DESC,p.user_id',args

    @app.get('/api/people')
    def people(request: Request,search: str='',source: str='',active: bool=True,offset: int=0,login=Depends(authenticated)):
        if offset<0 or offset>100000:
            raise HTTPException(400,'Недопустимое смещение.')
        sql,args=people_query(search,source,active)
        total=db.one('SELECT COUNT(*) n FROM ('+sql+')',args)['n']
        rows=db.all(sql+' LIMIT 100 OFFSET ?',[*args,offset])
        account=db.account()
        counts=db.view_counts(account['user_id'],[row['user_id'] for row in rows]) if account else {}
        result=[]
        for row in rows:
            item=db.public_person(row)
            item['viewed_count'],item['unconfirmed_count']=counts.get(row['user_id'],(0,0))
            result.append(item)
        return conditional_json(request,{'people':result,'total':total,'offset':offset})

    @app.get('/api/people/export')
    def export(search: str='',source: str='',active: bool=True,login=Depends(authenticated)):
        sql,args=people_query(search,source,active)
        out=io.StringIO()
        writer=csv.writer(out)
        writer.writerow(['user_id','name','username','active_stories','checked_at'])
        def safe(value):
            value=str(value or '')
            return "'"+value if value.startswith(('=','+','-','@','\t','\r','\n')) else value
        for row in db.all(sql,args):
            p=db.public_person(row)
            writer.writerow([p['user_id'],safe(p['name']),safe(p['username']),p['stories_count'],p['checked_at']])
        return Response(out.getvalue().encode('utf-8-sig'),media_type='text/csv; charset=utf-8',
                        headers={'Content-Disposition':'attachment; filename="story-audience.csv"'})

    @app.post('/api/jobs/view')
    def view(body: ViewInput,login=Depends(authenticated)):
        ids=list(dict.fromkeys(body.user_ids))
        if not all(re.fullmatch(r'[0-9]{1,20}',uid) for uid in ids):
            raise HTTPException(400,'Неверный список пользователей.')
        with db.connect() as c:
            c.execute('BEGIN IMMEDIATE')
            if not c.execute('SELECT id FROM account WHERE id=1').fetchone():
                raise HTTPException(409,'Сначала подключите аккаунт.')
            if c.execute("SELECT id FROM jobs WHERE hidden=0 AND kind='view' AND status IN ('queued','running','waiting','paused')").fetchone():
                raise HTTPException(409,'Сначала завершите или остановите текущее задание просмотра.')
            selected=[]
            for uid in ids:
                person=c.execute('SELECT * FROM people WHERE user_id=?',(uid,)).fetchone()
                if person and db.public_person(dict(person))['stories_count']:
                    selected.append(uid)
                    c.execute('UPDATE people SET is_transient=0 WHERE user_id=?',(uid,))
            if not selected:
                raise HTTPException(400,'У выбранных пользователей сейчас нет проверенных активных историй.')
            job_id=uuid.uuid4().hex
            c.execute("INSERT INTO jobs(id,kind,status,payload,created_at,updated_at) VALUES(?,'view','queued',?,?,?)",
                      (job_id,json.dumps({'user_ids':selected,'position':0,'delay':body.delay,'auto_react':True}),now(),now()))
            c.execute('INSERT INTO events(job_id,level,message,created_at) VALUES(?,?,?,?)',(job_id,'info','Задание добавлено в очередь.',now()))
            return {'id':job_id}

    @app.post('/api/jobs/{job_id}/control')
    def control(job_id: str,body: ControlInput,login=Depends(authenticated)):
        with db.connect() as c:
            c.execute('BEGIN IMMEDIATE')
            job=c.execute('SELECT * FROM jobs WHERE id=? AND hidden=0',(job_id,)).fetchone()
            if not job:
                raise HTTPException(404,'Задание не найдено.')
            action=body.action
            if action=='pause' and job['status'] in ('queued','running','waiting'):
                c.execute("UPDATE jobs SET status='paused',pause_reason='manual',message='Приостановлено пользователем.',updated_at=? WHERE id=?",(now(),job_id))
            elif action=='cancel' and job['status'] in ('queued','running','waiting','paused','failed'):
                c.execute("UPDATE jobs SET status='cancelled',pause_reason='manual',message='Остановлено пользователем.',updated_at=? WHERE id=?",(now(),job_id))
            elif action=='resume' and job['status'] in ('paused','failed'):
                if public_safety(db)['blocked']:raise HTTPException(409,'Сначала проверьте восстановление аккаунта в разделе «Разморозка».')
                if not c.execute('SELECT id FROM account WHERE id=1').fetchone():
                    raise HTTPException(409,'Сначала подключите аккаунт.')
                if job['kind'] in ('scan','masslook') and c.execute("SELECT id FROM jobs WHERE hidden=0 AND source_id=? AND id<>? AND kind IN ('scan','masslook') AND status IN ('queued','running','waiting','paused')",(job['source_id'],job_id)).fetchone():
                    raise HTTPException(409,'Для этого чата уже есть другой незавершённый сбор.')
                c.execute("UPDATE reaction_tasks SET status='uncertain',message='Неподтверждённая реакция пропущена.' WHERE job_id=? AND status='sending'",(job_id,))
                payload=json.loads(job['payload'])
                if payload.get('uncertain'):
                    payload['position']=payload.get('position',0)+1
                    payload.pop('uncertain')
                    c.execute('INSERT INTO events(job_id,level,message,created_at) VALUES(?,?,?,?)',
                              (job_id,'warning','Истории с неподтверждённым результатом пропущены при продолжении.',now()))
                c.execute("UPDATE jobs SET status=?,payload=?,message=?,pause_reason='',retries=0,updated_at=? WHERE id=?",
                          ('waiting' if job['next_run']>now() else 'queued',json.dumps(payload),'Задание продолжено.',now(),job_id))
            else:
                raise HTTPException(409,'Состояние задания уже изменилось. Обновите страницу.')
        if action=='cancel' and job['kind']=='masslook':db.cleanup_masslook(job_id,final=True)
        return {'ok':True}

    app.mount('/assets',StaticFiles(directory=STATIC),name='assets')

    @app.get('/')
    def index():
        return FileResponse(STATIC/'index.html')

    return app
