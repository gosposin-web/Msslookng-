"""Idempotent creation and explicit partial results for owned channels."""
import asyncio
import hashlib
import json
import logging
import re

from telethon.errors import FloodWaitError
from .account_access import AccountAccessError, ChannelCreateRejected, account_error
from .account_safety import require_active, protect
from .reaction_limits import record_flood_wait
from .db import now
from .snapshot import SnapshotError
from .progress import mark_stage
from .channel_posts import parse_post_links


def public_channel(row):
    return {key:row[key] for key in ('id','title','username','created_at')}


async def create_channel(db,gateway,storage,title,about,username,pin,request_id,post_links='',hide_author=False):
    title=title.strip()
    username=username.strip().removeprefix('@')
    if not title or len(title)>128 or '\x00' in title+about:
        raise AccountAccessError('CHANNEL_TITLE_INVALID','Название обязательно, до 128 символов.')
    if len(about)>255:
        raise AccountAccessError('CHANNEL_ABOUT_TOO_LONG','Описание канала — до 255 символов.')
    if not re.fullmatch(r'[A-Za-z0-9_-]{16,80}',request_id):
        raise AccountAccessError('REQUEST_INVALID','Обновите форму создания канала.')
    account=db.account()
    if not account:
        raise AccountAccessError('ACCOUNT_REQUIRED','Сначала подключите аккаунт.')
    links=parse_post_links(post_links)
    settings=[account['user_id'],title,about,username,pin]
    if links:
        settings.extend([links,bool(hide_author)])
    fingerprint=hashlib.sha256(json.dumps(settings,ensure_ascii=False).encode()).hexdigest()
    previous=db.one('SELECT * FROM channel_requests WHERE id=?',(request_id,))
    channel=None
    if previous:
        if previous['fingerprint']!=fingerprint and previous['status']!='retryable':
            raise AccountAccessError('REQUEST_CONFLICT','Этот запрос уже относится к другим настройкам канала.')
        if previous['status']=='done':
            return json.loads(previous['result'])|{'replayed':True}
        if previous['status'] in ('creating','uncertain'):
            raise AccountAccessError('CHANNEL_CREATE_UNCERTAIN','Канал мог быть создан, но подтверждение не получено.',
                                     'Проверьте каналы в Telegram. Повтор этого запроса не создаст второй канал.')
        if previous['status']=='created':
            channel=db.one('SELECT * FROM channels WHERE id=?',(json.loads(previous['result'])['channel_id'],))
            if not channel:
                raise AccountAccessError('CHANNEL_RESULT_MISSING','Результат создания недоступен. Проверьте Telegram.')
    if channel is None:
        require_active(db)
        mark_stage('availability')
        await gateway.check_channel_username(username)
        db.execute("INSERT INTO channel_requests VALUES(?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET status='creating',fingerprint=excluded.fingerprint,result='{}'",
                   (request_id,fingerprint,'{}','creating',now()))
        if storage:
            await storage.flush()
        generation=getattr(storage,'restore_generation',0)
        try:
            mark_stage('create')
            channel=await gateway.create_channel(title,about)
            if storage and (not storage.ready or generation!=storage.restore_generation):
                raise SnapshotError('Канал мог быть создан. Проверьте Telegram перед повтором.')
        except (ChannelCreateRejected,FloodWaitError) as exc:
            error=account_error(exc)
            if generation!=getattr(storage,'restore_generation',0):raise SnapshotError('Хранилище восстановлено во время создания канала.') from None
            protect(db,error)
            db.execute("UPDATE channel_requests SET status='retryable',result=? WHERE id=?",
                       (json.dumps({'code':error.code,'stage':getattr(exc,'stage','telegram')}),request_id))
            logging.getLogger('uvicorn.error.story_cloud').warning('channel_create_rejected slot=%s stage=%s code=%s',getattr(db,'slot',1),getattr(exc,'stage','telegram'),error.code)
            if storage:await storage.flush()
            raise error from None
        except BaseException as exc:
            if generation==getattr(storage,'restore_generation',0):
                db.execute("UPDATE channel_requests SET status='uncertain' WHERE id=?",(request_id,))
                if storage:await storage.flush()
            logging.getLogger('uvicorn.error.story_cloud').warning('channel_create_uncertain slot=%s exception=%s',getattr(db,'slot',1),type(exc).__name__)
            if isinstance(exc,(asyncio.CancelledError,SnapshotError)):
                raise
            raise AccountAccessError('CHANNEL_CREATE_UNCERTAIN','Результат создания канала не подтверждён.',
                                     'Проверьте каналы в Telegram. Повторная отправка создания исключена.') from None
        channel=channel|{'created_at':now()}
        with db.connect() as c:
            c.execute('INSERT INTO channels(id,title,username,peer,created_at) VALUES(?,?,?,?,?)',
                      (channel['id'],channel['title'],channel.get('username'),channel['peer'],channel['created_at']))
            c.execute("UPDATE channel_requests SET status='created',result=? WHERE id=?",
                      (json.dumps({'channel_id':channel['id']}),request_id))
        if storage:
            await storage.flush()
    warning=''
    pinned=False
    try:
        mark_stage('address')
        await gateway.channel_username(channel['id'],username)
        if pin:
            mark_stage('pin')
            await gateway.pin_channel(channel['id'])
            pinned=True
    except Exception as exc:
        error=account_error(exc)
        if error.retry_after:
            record_flood_wait(db,error.retry_after)
        warning='Канал создан. '+str(error)+' Username и закрепление можно настроить отдельно.'
    row=db.one('SELECT * FROM channels WHERE id=?',(channel['id'],))
    result={'ok':True,'channel':public_channel(row),'account':db.public_account(),'pinned':pinned,
            'warning':warning,'replayed':False}
    with db.connect() as c:
        if links:
            job_id='channel-posts-'+hashlib.sha256(request_id.encode()).hexdigest()
            payload={'channel_id':channel['id'],'channel_title':channel['title'],'post_links':links,
                     'hide_author':bool(hide_author),'position':0,'results':[]}
            c.execute("""INSERT OR IGNORE INTO jobs(id,kind,status,payload,created_at,updated_at)
                         VALUES(?,'channel_posts','queued',?,?,?)""",(job_id,json.dumps(payload),now(),now()))
            result.update(posts_job_id=job_id,posts_total=len(links))
        c.execute("UPDATE channel_requests SET status='done',result=? WHERE id=?",(json.dumps(result,ensure_ascii=False),request_id))
    db.event('Канал создан.'+(' Закреплён в профиле.' if pinned else ''))
    return result


async def sync_channels(db,gateway,storage=None):
    """Read existing channels; never retry an ambiguous create or match by title."""
    generation=getattr(storage,'restore_generation',0)
    rows=await gateway.owned_channels()
    if storage and (not storage.ready or generation!=storage.restore_generation):
        raise SnapshotError('Хранилище восстановлено во время чтения каналов. Повторите проверку.')
    with db.connect() as c:
        for row in rows:
            c.execute('''INSERT INTO channels(id,title,username,peer,created_at) VALUES(?,?,?,?,?)
                ON CONFLICT(id) DO UPDATE SET title=excluded.title,username=excluded.username,peer=excluded.peer''',
                (row['id'],row['title'],row.get('username'),row['peer'],now()))
    return {'synced':len(rows),'limit':200}
