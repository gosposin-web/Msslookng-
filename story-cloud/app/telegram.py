import asyncio
import json
import io
import re
import uuid
from contextlib import suppress
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

from telethon import TelegramClient, functions, types, errors
from telethon.sessions import StringSession

from .db import now
from .account_access import AccountAccessError, ChannelCreateRejected, account_error, inspect_account
from .channel_posts import parse_post_link, PostForwardUncertain
from .telegram_rpc import preserve_no_updates_decoder
from .appeal_gateway import AppealGateway, request_allowed as appeal_request_allowed

preserve_no_updates_decoder()
PROFILE_GUARD = ContextVar('profile_snapshot_guard', default=None)


def check_profile_guard():
    guard = PROFILE_GUARD.get()
    if guard: guard()


class TelegramError(ValueError):
    pass


class ViewNotConfirmedError(TelegramError):
    """Telegram explicitly returned a negative acknowledgement."""
    pass


class PersonLookupError(TelegramError):
    """A problem with one target, not the connected account or transport."""
    pass


def api_credentials(config,api_id=0,api_hash=''):
    """Resolve complete pairs atomically; never mix a custom ID with a public hash."""
    if api_id or api_hash:
        if not api_id or not api_hash:
            raise TelegramError('Укажите оба параметра: API ID и API Hash, либо оставьте оба поля пустыми.')
    elif config.telegram_api_id or config.telegram_api_hash:
        api_id,api_hash=config.telegram_api_id,config.telegram_api_hash
    elif config.public_api_defaults:
        # Published application parameters from the dependency, not account credentials.
        from opentele.api import API
        api_id,api_hash=API.TelegramDesktop.api_id,API.TelegramDesktop.api_hash
    if api_id<=0 or not re.fullmatch(r'[a-fA-F0-9]{32}',api_hash):
        raise TelegramError('Введите корректные API ID и API Hash своего приложения с my.telegram.org.')
    return api_id,api_hash


def create_cloud_client(session, api_id, api_hash, *, receive_updates,proxy=None):
    # opentele patches Telethon's constructor globally and adds an `api` argument
    # before api_id. Positional credentials silently turn api_hash into an int.
    return TelegramClient(session,api_id=api_id,api_hash=api_hash,
        device_model='ZAVOD 2.0',system_version='Cloud Linux',app_version='2.0',
        receive_updates=receive_updates,flood_sleep_threshold=0,request_retries=0,
        connection_retries=1,retry_delay=1,timeout=10,**({'proxy':proxy} if proxy else {}))


async def authorize_cloud(desktop_client, cloud_client, password):
    qr = await cloud_client.qr_login()
    # QRLogin.wait must be running before the Desktop session accepts the token.
    # It also requires the new client to receive UpdateLoginToken updates.
    waiting = asyncio.create_task(qr.wait(timeout=45))
    try:
        await asyncio.sleep(0)
        await desktop_client(functions.auth.AcceptLoginTokenRequest(qr.token))
        try:
            await waiting
        except errors.SessionPasswordNeededError:
            if not password:
                raise
            await cloud_client.sign_in(password=password)
    finally:
        if not waiting.done():
            waiting.cancel()
        with suppress(asyncio.CancelledError, Exception):
            await waiting


def normalize_chat(value: str) -> str:
    value = value.strip()
    if value.startswith(('t.me/','telegram.me/')):
        value='https://'+value
    if value.startswith(('http://','https://')):
        try:
            p = urlparse(value)
            valid=p.hostname in ('t.me','telegram.me') and not p.query and not p.fragment and not p.username and not p.password and p.port in (None,443,80)
        except ValueError:
            valid=False
        if not valid:
            raise TelegramError('Укажите ссылку t.me на группу или её @username.')
        value = p.path.strip('/')
    if value.startswith('+') and re.fullmatch(r'\+[A-Za-z0-9_-]{8,80}', value):
        return value
    if value.startswith('joinchat/'):
        return normalize_chat('+' + value.split('/',1)[1])
    if re.fullmatch(r'-[0-9]{5,20}', value):
        return value
    value = value.lstrip('@')
    if not re.fullmatch(r'[A-Za-z][A-Za-z0-9_]{3,31}', value):
        raise TelegramError('Укажите @username группы, ссылку t.me или ID доступного чата.')
    return '@' + value.lower()


def friendly_error(exc: Exception) -> str:
    if isinstance(exc, AccountAccessError):
        return str(exc)
    name = type(exc).__name__
    if name in {'ApiIdPublishedFloodError','ApiIdInvalidError'}:
        return 'Telegram отклонил параметры приложения. Укажите свои API ID и API Hash в дополнительных настройках подключения.'
    if name in {'ChatAdminRequiredError','ChatAdminRequired'}:
        return 'Telegram не открыл список участников. Нужны права администратора; можно выбрать сбор авторов сообщений.'
    if name in {'ChannelPrivateError','UserNotParticipantError','InviteHashExpiredError','InviteHashInvalidError'}:
        return 'Чат недоступен этому аккаунту. Проверьте ссылку и самостоятельно вступите в группу.'
    if name in {'UsernameInvalidError','UsernameNotOccupiedError'}:
        return 'Группа по этому имени не найдена.'
    if name in {'SessionPasswordNeededError','PasswordHashInvalidError','PasswordIncorrect','NoPasswordProvided'}:
        return 'Для создания облачной сессии нужен правильный пароль двухэтапной проверки Telegram.'
    if name in {'TDataBadDecryptKey','TDataInvalidMagic','TDataWrongPasscode'}:
        return 'Не удалось расшифровать tdata. Проверьте код-пароль Telegram Desktop.'
    if name in {'AuthKeyUnregisteredError','SessionRevokedError','AuthKeyDuplicatedError','UserDeactivatedError','AuthKeyNotFound'}:
        return 'Сессия аккаунта недействительна. Подключите аккаунт заново.'
    if name in {'FreshTokenRequiredError','SessionTooFreshError','PasswordTooFreshError','FreshResetAuthorisationForbiddenError'}:
        return 'Telegram пока запрещает новую авторизацию с этой сессии. Попробуйте позже.'
    if isinstance(exc, TelegramError):
        return str(exc)
    if isinstance(exc, (TimeoutError,ConnectionError,OSError)):
        return 'Telegram временно не отвечает. Можно повторить задание позже.'
    return 'Telegram не выполнил действие (' + name + '). Проверьте доступ аккаунта и повторите.'


@dataclass
class Page:
    people: list
    cursor: int
    done: bool
    title: str


class TelegramGateway(AppealGateway):
    def __init__(self, db, cipher):
        self.db = db
        self.cipher = cipher
        self.lock = asyncio.Lock()
        self.client = None
        self.client_proxy = None
        self.entity_cache = {}

    async def close(self):
        client,self.client=self.client,None
        self.client_proxy=None
        self.entity_cache.clear()
        if client:
            with suppress(Exception):
                await asyncio.wait_for(client.disconnect(),timeout=5)

    async def client_for_account(self, *, for_recovery=False):
        from .reaction_limits import require_no_flood_wait
        require_no_flood_wait(self.db)
        if not for_recovery:
            from .account_safety import require_active
            require_active(self.db)
        settings=getattr(self,'proxy_provider',lambda:None)()
        signature=settings['signature'] if settings else None
        if self.client and self.client.is_connected() and self.client_proxy==signature:
            self.install_safety_hook(self.client)
            return self.client
        account = self.db.account()
        if not account:
            raise TelegramError('Сначала подключите аккаунт.')
        if self.client:await self.close()
        proxy=await self.proxy_parameters(settings)
        d = json.loads(self.cipher.decrypt(account['credential']))
        self.client = create_cloud_client(
            StringSession(d['session']), d['api_id'], d['api_hash'],
            receive_updates=False,proxy=proxy)
        self.install_safety_hook(self.client)
        try:
            await self.connect_transport(self.client,bool(proxy))
            if not for_recovery:self.cache_phone(await inspect_account(self.client))
        except BaseException:
            await self.close()
            raise
        self.client_proxy=signature
        return self.client

    async def check_account_state(self):
        # Only self/config reads: no messages, appeals, reactions or story views.
        self._checking_recovery=True
        try:
            client=await self.client_for_account(for_recovery=True)
            await inspect_account(client)
        finally:self._checking_recovery=False

    def install_safety_hook(self,client):
        """Observe restrictions even when a higher-level helper catches the RPC error."""
        original=getattr(client,'_call',None)
        if not callable(original) or getattr(client,'_story_safety_hook',False):return
        from .account_safety import protect, require_active
        from .account_access import account_error
        from .reaction_limits import record_flood_wait, require_no_flood_wait
        from .work_schedule import IN_JOB, require_jobs_enabled
        async def guarded(sender,request,*args,**kwargs):
            check_profile_guard()
            require_no_flood_wait(self.db)
            config=isinstance(request,functions.help.GetAppConfigRequest)
            self_read=(isinstance(request,functions.users.GetUsersRequest) and len(request.id)==1
                       and isinstance(request.id[0],types.InputUserSelf))
            recovery=getattr(self,'_checking_recovery',False)
            appeal=appeal_request_allowed(self,request)
            if appeal and not recovery:
                from . import fleet_safety
                if fleet_safety.held(self.db):
                    raise AccountAccessError('FLEET_HELD',fleet_safety.MESSAGE)
            if recovery:
                if not (config or self_read):raise AccountAccessError('ACCOUNT_CHECK_FAILED','Проверка восстановления допускает только чтение своего статуса.')
            elif not (config or appeal):require_active(self.db)
            if not (recovery or config or self_read or appeal):
                from .discovery import before_rpc
                await before_rpc(request)
                require_active(self.db)
                require_no_flood_wait(self.db)
            check_profile_guard()
            if IN_JOB.get():
                require_jobs_enabled(self.db)
            try:return await original(sender,request,*args,**kwargs)
            except Exception as exc:
                from .fleet_safety import rpc_operation
                error=account_error(exc)
                if error.retry_after:
                    # Preserve the wait even if a higher-level helper handles
                    # the original exception as a partial read or lookup miss.
                    record_flood_wait(self.db,error.retry_after,operation=rpc_operation(request))
                elif not recovery or error.code=='SPAM_RESTRICTED':
                    protect(self.db,error,operation=rpc_operation(request))
                raise
        client._call=guarded
        client._story_safety_hook=True

    async def proxy_parameters(self,settings):
        from .proxies import resolve_connection,ProxyStoreError
        try:return await resolve_connection(settings)
        except ProxyStoreError:
            raise AccountAccessError('PROXY_ADDRESS_INVALID','Не удалось подключить выбранный прокси.',
                'Проверьте его публичный адрес и порт. Прямое подключение автоматически не включается.') from None

    async def connect_transport(self,client,using_proxy):
        try:await client.connect()
        except Exception as exc:
            if using_proxy and (isinstance(exc,(OSError,ConnectionError,TimeoutError)) or type(exc).__module__.startswith('python_socks')):
                raise AccountAccessError('PROXY_CONNECT_FAILED','Не удалось установить соединение через выбранный прокси.',
                    'Проверьте адрес, порт, логин и пароль прокси. Выберите другой прокси в настройках аккаунта, если этот недоступен.') from None
            raise

    async def import_tdata(self, folder: Path, api_id: int, api_hash: str,
                           passcode: str = '', password: str = ''):
        # Import only in this path: opentele extends Telethon globally.
        from opentele.td import TDesktop
        from opentele.api import UseCurrentSession
        self.import_stage = 'desktop_read'
        desktop = await asyncio.to_thread(TDesktop, str(folder), passcode=passcode)
        if not desktop.isLoaded() or not desktop.mainAccount:
            raise AccountAccessError('TDATA_INVALID','В tdata не найден активный аккаунт.',
                                     'Создайте свежий архив файлов авторизации Telegram Desktop.')
        client = None
        desktop_client = None
        persisted = False
        try:
            self.import_stage='proxy_connect'
            proxy=await self.proxy_parameters(getattr(self,'proxy_provider',lambda:None)())
            # Use the Desktop authorization only to accept a fresh, separate cloud login.
            # Manage both clients explicitly: opentele's QR helper leaks clients on errors.
            self.import_stage = 'desktop_session'
            desktop_client = await desktop.ToTelethon(flag=UseCurrentSession,
                receive_updates=False, flood_sleep_threshold=0, request_retries=0,
                connection_retries=1, timeout=10,**({'proxy':proxy} if proxy else {}))
            self.import_stage = 'desktop_connect'
            await self.connect_transport(desktop_client,bool(proxy))
            self.import_stage = 'desktop_check'
            original = await inspect_account(desktop_client)
            existing=getattr(self,'account_lookup',lambda uid:None)(original.id)
            if existing:
                raise AccountAccessError('ACCOUNT_ALREADY_CONNECTED','Этот Telegram-аккаунт уже подключён.',
                                         'Выберите его в списке аккаунтов.')
            self.import_stage = 'cloud_session'
            client = create_cloud_client(StringSession(),api_id,api_hash,receive_updates=True,proxy=proxy)
            self.import_stage = 'cloud_connect'
            await self.connect_transport(client,bool(proxy))
            self.import_stage = 'cloud_login'
            await authorize_cloud(desktop_client,client,password)
            self.import_stage = 'cloud_check'
            me = await inspect_account(client)
            if me.id != original.id:
                raise AccountAccessError('ACCOUNT_MISMATCH','Telegram вернул другой аккаунт. Импорт отменён.')
            self.import_stage = 'save'
            credential = self.cipher.encrypt(json.dumps({
                'session':StringSession.save(client.session),'api_id':api_id,'api_hash':api_hash
            }).encode())
            await self.close()
            with self.db.connect() as c:
                c.execute('INSERT INTO account(id,user_id,name,username,credential,created_at) VALUES(1,?,?,?,?,?)',
                          (str(me.id), display_name(me), me.username, credential, now()))
                c.execute('INSERT INTO account_profile(id,first_name,last_name,updated_at,phone) VALUES(1,?,?,?,?)',
                          (me.first_name or '',me.last_name or '',now(),self.phone_value(me)))
                c.execute('INSERT INTO events(level,message,created_at) VALUES(?,?,?)',
                          ('info','Аккаунт подключён. Создана отдельная облачная сессия.',now()))
            persisted = True
            self.import_stage = 'done'
        except BaseException:
            # Revoke a newly created cloud authorization if it could not be persisted.
            if client and not persisted:
                try:
                    await asyncio.wait_for(client.log_out(), timeout=5)
                except Exception:
                    pass
            raise
        finally:
            if client:
                with suppress(Exception):
                    await asyncio.wait_for(client.disconnect(),timeout=5)
            if desktop_client:
                with suppress(Exception):
                    await asyncio.wait_for(desktop_client.disconnect(),timeout=5)

    @staticmethod
    def phone_value(me):
        raw=str(getattr(me,'phone',None) or '').strip().removeprefix('+')
        return '+'+raw if re.fullmatch(r'[0-9]{5,15}',raw) else ''

    def cache_phone(self, me):
        # Reuse an ordinary self-check response; never add an RPC for dashboard reads.
        check_profile_guard()
        phone=self.phone_value(me)
        if not phone:return
        account=self.db.account()
        if not account or str(me.id)!=account['user_id']:
            raise AccountAccessError('ACCOUNT_MISMATCH','Сессия не соответствует подключённому аккаунту.')
        self.db.execute('''INSERT INTO account_profile(id,first_name,last_name,updated_at,phone)
            SELECT 1,?,?,?,? FROM account WHERE id=1 AND user_id=?
            ON CONFLICT(id) DO UPDATE SET phone=excluded.phone WHERE account_profile.phone<>excluded.phone''',
            (getattr(me,'first_name',None) or '',getattr(me,'last_name',None) or '',now(),phone,account['user_id']))

    def cache_profile(self, me, photo=None, *, replace_photo=False, photo_id=None):
        check_profile_guard()
        if str(me.id) != self.db.account()['user_id']:
            raise AccountAccessError('ACCOUNT_MISMATCH','Сессия не соответствует подключённому аккаунту.')
        with self.db.connect() as c:
            c.execute('UPDATE account SET name=?,username=? WHERE id=1', (display_name(me),me.username))
            c.execute('''INSERT INTO account_profile(id,first_name,last_name,updated_at,phone) VALUES(1,?,?,?,?)
                         ON CONFLICT(id) DO UPDATE SET first_name=excluded.first_name,last_name=excluded.last_name,updated_at=excluded.updated_at,
                         phone=CASE WHEN excluded.phone<>'' THEN excluded.phone ELSE account_profile.phone END''',
                      (me.first_name or '', me.last_name or '', now(),self.phone_value(me)))
            if replace_photo:
                c.execute('UPDATE account_profile SET photo=?,photo_id=?,photo_revision=? WHERE id=1',
                          (photo, photo_id or '', uuid.uuid4().hex))
        return self.db.public_account()

    async def cache_full_profile(self, client, me):
        full=await client(functions.users.GetFullUserRequest(types.InputUserSelf()))
        check_profile_guard()
        value=full.full_user
        channel_id=str(getattr(value,'personal_channel_id',None) or '')
        channel=next((c for c in getattr(full,'chats',[]) if str(c.id)==channel_id),None)
        self.db.execute('UPDATE account_profile SET about=?,is_premium=?,personal_channel_id=?,personal_channel_title=?,personal_channel_username=? WHERE id=1',
            (getattr(value,'about','') or '',int(bool(getattr(me,'premium',False))),channel_id,
             getattr(channel,'title','') or '',getattr(channel,'username','') or ''))
        return self.db.public_account()

    async def read_profile(self):
        client = await self.client_for_account()
        me = await inspect_account(client)
        self.cache_profile(me)
        photo_id = str(getattr(getattr(me,'photo',None),'photo_id','') or '')
        saved = self.db.one('SELECT photo_id,photo IS NOT NULL AS has_photo FROM account_profile WHERE id=1')
        if not saved or saved['photo_id'] != photo_id or (photo_id and not saved['has_photo']):
            photo = await client.download_profile_photo(me, file=bytes, download_big=False) if photo_id else None
            if photo is not None and len(photo) > 5*1024*1024:
                raise AccountAccessError('PHOTO_SIZE','Telegram вернул слишком большую фотографию профиля.')
            self.cache_profile(me, photo, replace_photo=True, photo_id=photo_id)
        return await self.cache_full_profile(client,me)

    async def change_name(self, first_name, last_name):
        first_name, last_name = first_name.strip(), last_name.strip()
        if not first_name or max(len(first_name),len(last_name)) > 64 or any(c in first_name+last_name for c in '\r\n\x00'):
            raise TelegramError('Имя обязательно. Имя и фамилия — до 64 символов, без переноса строки.')
        client = await self.client_for_account()
        me = await inspect_account(client)
        if first_name != (me.first_name or '') or last_name != (me.last_name or ''):
            me = await client(functions.account.UpdateProfileRequest(first_name=first_name,last_name=last_name))
        return self.cache_profile(me)

    async def change_username(self, username):
        username = username.strip().removeprefix('@')
        if username and not re.fullmatch(r'[A-Za-z0-9_]{5,32}',username):
            raise TelegramError('Username: 5–32 латинские буквы, цифры или подчёркивания. Пустое поле удаляет username.')
        client = await self.client_for_account()
        me = await inspect_account(client)
        if username == (me.username or ''):
            return self.cache_profile(me)
        if username and username.casefold() != (me.username or '').casefold():
            if not await client(functions.account.CheckUsernameRequest(username)):
                raise AccountAccessError('USERNAME_OCCUPIED','Этот username недоступен.','Выберите другой username.')
        try:
            me = await client(functions.account.UpdateUsernameRequest(username))
        except errors.UsernameNotModifiedError:
            me = await inspect_account(client)
        return self.cache_profile(me)

    async def username_availability(self, username, scope='profile', channel_id=''):
        username = username.strip().removeprefix('@')
        base = {'username': username, 'scope': scope, 'available': False}
        pattern = r'[A-Za-z][A-Za-z0-9_]{4,31}' if scope == 'channel' else r'[A-Za-z0-9_]{5,32}'
        if not re.fullmatch(pattern, username):
            return base | {'status': 'invalid', 'message': 'Нужны 5–32 латинские буквы, цифры или _. Для канала первая — буква.'}
        client = await self.client_for_account()
        if scope == 'profile':
            me = await inspect_account(client)
            if username.casefold() == (me.username or '').casefold():
                return base | {'available': True, 'status': 'current', 'message': 'Этот username уже установлен у вашего аккаунта.'}
            request = functions.account.CheckUsernameRequest(username)
        else:
            peer = types.InputChannelEmpty()
            if channel_id:
                channel = self.db.one('SELECT * FROM channels WHERE id=?', (channel_id,))
                if not channel:
                    raise AccountAccessError('CHANNEL_NOT_FOUND', 'Канал не найден у выбранного аккаунта.')
                if username.casefold() == (channel['username'] or '').casefold():
                    return base | {'available': True, 'status': 'current', 'message': 'Этот username уже установлен у вашего канала.'}
                peer = self.channel_peer(channel)
            request = functions.channels.CheckUsernameRequest(channel=peer, username=username)
        try:
            available = await client(request)
        except errors.UsernameOccupiedError:
            return base | {'status': 'occupied', 'message': 'Username уже занят.'}
        except errors.UsernamePurchaseAvailableError:
            return base | {'status': 'purchase_required', 'message': 'Telegram предлагает этот username только для покупки.'}
        except errors.UsernameInvalidError:
            return base | {'status': 'invalid', 'message': 'Telegram не принимает этот username.'}
        if available is True:
            return base | {'available': True, 'status': 'available', 'message': 'Username свободен сейчас. Проверка не резервирует его.'}
        if available is False:
            return base | {'status': 'occupied', 'message': 'Username недоступен для назначения.'}
        raise AccountAccessError('USERNAME_CHECK_FAILED', 'Telegram не вернул результат проверки username.')

    async def change_avatar(self, photo, thumbnail):
        client = await self.client_for_account()
        me = await inspect_account(client)
        upload = io.BytesIO(photo)
        upload.name = 'avatar.jpg'
        file = await client.upload_file(upload)
        result = await client(functions.photos.UploadProfilePhotoRequest(file=file))
        # The RPC's photo is authoritative; no second write or automatic retry.
        return self.cache_profile(me,thumbnail,replace_photo=True,photo_id=str(result.photo.id))

    async def change_about(self, about, *, refresh=True):
        if '\x00' in about:
            raise AccountAccessError('ABOUT_INVALID','Описание содержит недопустимый символ.')
        client=await self.client_for_account()
        me=await inspect_account(client)
        limit=140 if bool(getattr(me,'premium',False)) else 70
        if len(about)>limit:
            raise AccountAccessError('ABOUT_TOO_LONG',f'Описание этого аккаунта — до {limit} символов.')
        changed=await client(functions.account.UpdateProfileRequest(about=about))
        if not refresh:
            if not isinstance(changed,types.User) or changed.id!=me.id:
                raise AccountAccessError('PROFILE_WRITE_UNCERTAIN','Telegram не подтвердил изменение описания.')
            self.cache_profile(changed)
            self.db.execute('UPDATE account_profile SET about=?,updated_at=? WHERE id=1',(about,now()))
            return self.db.public_account()
        return await self.read_profile()

    async def premium_for_person(self, person):
        if not person:
            return None
        client=await self.client_for_account()
        try:
            user=await client.get_entity(self.peer(person))
        except (ValueError,errors.PeerIdInvalidError,errors.UserIdInvalidError):
            return None
        if not isinstance(user,types.User) or getattr(user,'min',False) or user.deleted:
            return None
        premium=bool(getattr(user,'premium',False))
        self.db.execute('UPDATE people SET is_premium=?,premium_checked_at=? WHERE user_id=?',
                        (int(premium),now(),person['user_id']))
        return premium

    async def react_story(self, person, story_id, emoji='👍'):
        from .policy import DEFAULT_REACTION, ALTERNATING_REACTIONS
        if emoji not in (DEFAULT_REACTION,*ALTERNATING_REACTIONS):
            raise TelegramError('Эта реакция не входит в список обычных реакций.')
        client=await self.client_for_account()
        await client(functions.stories.SendReactionRequest(peer=self.peer(person),story_id=story_id,
                     reaction=types.ReactionEmoji(emoticon=emoji),add_to_recent=False))

    def channel_peer(self, channel):
        data=json.loads(self.cipher.decrypt(channel['peer']))
        return types.InputChannel(int(data['id']),int(data['hash']))

    async def check_channel_username(self, username):
        username=username.strip().removeprefix('@')
        if not re.fullmatch(r'[A-Za-z][A-Za-z0-9_]{4,31}',username):
            raise AccountAccessError('CHANNEL_USERNAME_INVALID','Username канала: 5–32 латинские буквы, цифры и подчёркивания; первая — буква.')
        client=await self.client_for_account()
        if not await client(functions.channels.CheckUsernameRequest(channel=types.InputChannelEmpty(),username=username)):
            raise AccountAccessError('CHANNEL_USERNAME_OCCUPIED','Этот username канала уже занят.')
        return username.lower()

    async def create_channel(self, title, about):
        try:client=await self.client_for_account()
        except Exception as exc:raise ChannelCreateRejected(account_error(exc),'connect') from None
        try:
            result=await client(functions.channels.CreateChannelRequest(title=title,about=about,broadcast=True,megagroup=False))
        except errors.RPCError as exc:
            if 400<=exc.code<500:
                raise ChannelCreateRejected(account_error(exc),'telegram') from None
            raise
        channels=[c for c in getattr(result,'chats',[]) if isinstance(c,types.Channel)
                  and getattr(c,'broadcast',False) and getattr(c,'creator',False)]
        channel=channels[0] if len(channels)==1 else None
        if not channel or channel.access_hash is None:
            raise AccountAccessError('CHANNEL_CREATE_UNCERTAIN','Результат создания канала не подтверждён.','Проверьте список каналов в Telegram перед новой попыткой.')
        return {'id':str(channel.id),'title':channel.title,'username':channel.username,
                'peer':self.cipher.encrypt(json.dumps({'id':channel.id,'hash':channel.access_hash}).encode())}

    def _cleanup_pack_peer(self, peer):
        if isinstance(peer, types.InputPeerChannel):
            value={'kind':'channel','id':peer.channel_id,'hash':peer.access_hash}
        elif isinstance(peer, types.InputPeerChat):
            value={'kind':'chat','id':peer.chat_id}
        elif isinstance(peer, types.InputPeerUser):
            value={'kind':'user','id':peer.user_id,'hash':peer.access_hash}
        else:
            raise AccountAccessError('CLEANUP_PEER_UNAVAILABLE','Не удалось безопасно определить чат.')
        return self.cipher.encrypt(json.dumps(value).encode()).decode()

    def _cleanup_unpack_peer(self, token):
        try:
            value=json.loads(self.cipher.decrypt(token))
            if type(value['id']) is not int or value['id']<=0:raise ValueError
            if value['kind']=='chat':return types.InputPeerChat(value['id'])
            if type(value['hash']) is not int:raise ValueError
            if value['kind']=='channel':return types.InputPeerChannel(value['id'],value['hash'])
            if value['kind']=='user':return types.InputPeerUser(value['id'],value['hash'])
        except Exception:
            pass
        raise AccountAccessError('CLEANUP_PEER_UNAVAILABLE','Сохранённый адрес чата недоступен. Запустите очистку заново.')

    async def cleanup_page(self, cursor=None):
        client=await self.client_for_account()
        me=await client.get_me(input_peer=True)
        if str(getattr(me,'user_id',''))!=self.db.account()['user_id']:
            raise AccountAccessError('ACCOUNT_CHANGED','Подключение аккаунта изменилось.')
        options={'limit':101,'ignore_migrated':True}
        if cursor:
            options.update(offset_peer=self._cleanup_unpack_peer(cursor['peer']),
                           offset_id=cursor['offset_id'],ignore_pinned=True,
                           offset_date=datetime.fromtimestamp(cursor['date'],timezone.utc) if cursor['date'] else None)
        dialogs=await client.get_dialogs(**options)
        targets=[];protected=unknown=0
        for dialog in dialogs[:100]:
            entity=dialog.entity
            if not isinstance(entity,(types.Chat,types.Channel)):
                if isinstance(entity,(types.ChatForbidden,types.ChannelForbidden)):unknown+=1
                continue
            if getattr(entity,'left',False) or getattr(entity,'deactivated',False) or getattr(entity,'migrated_to',None):continue
            if getattr(entity,'creator',False) or getattr(entity,'admin_rights',None) is not None:
                protected+=1
                continue
            try:peer=self._cleanup_pack_peer(dialog.input_entity)
            except AccountAccessError:
                unknown+=1
                continue
            targets.append({'key':str(dialog.id),'peer':peer})
        next_cursor=None
        if len(dialogs)>100:
            last=dialogs[99]
            offset=getattr(getattr(last,'message',None),'id',0)
            date=int(last.date.timestamp()) if getattr(last,'date',None) else 0
            next_cursor={'peer':self._cleanup_pack_peer(last.input_entity),'offset_id':offset,
                         'date':date,'key':f'{last.id}:{offset}:{date}'}
        return {'targets':targets,'protected':protected,'unknown':unknown,'scanned':min(100,len(dialogs)),
                'cursor':next_cursor}

    async def cleanup_role(self, token):
        peer=self._cleanup_unpack_peer(token)
        if not isinstance(peer,(types.InputPeerChannel,types.InputPeerChat)):return 'unknown'
        client=await self.client_for_account()
        try:permissions=await client.get_permissions(peer,'me')
        except errors.UserNotParticipantError:return 'absent'
        except (errors.ChannelPrivateError,errors.ChatAdminRequiredError):return 'unknown'
        if permissions.is_creator or permissions.is_admin:return 'protected'
        participant=permissions.participant
        if permissions.has_left:return 'absent'
        if permissions.has_default_permissions:
            return 'member' if str(getattr(participant,'user_id',''))==self.db.account()['user_id'] else 'unknown'
        if isinstance(participant,types.ChannelParticipantBanned) and not participant.left:
            return 'member' if str(getattr(participant.peer,'user_id',''))==self.db.account()['user_id'] else 'unknown'
        return 'unknown'

    async def cleanup_leave(self, token):
        peer=self._cleanup_unpack_peer(token)
        if not isinstance(peer,(types.InputPeerChannel,types.InputPeerChat)):
            raise AccountAccessError('CLEANUP_PEER_UNAVAILABLE','Выход разрешён только из групп и каналов.')
        # Called immediately after a fresh role check, under the same gateway
        # lock. Never reconnect between that check and the leave request.
        client=self.client
        if not client or not client.is_connected():
            raise AccountAccessError('CLEANUP_CONNECTION_CHANGED','Соединение изменилось. Повторим проверку прав.')
        request=(functions.channels.LeaveChannelRequest(peer) if isinstance(peer,types.InputPeerChannel)
                 else functions.messages.DeleteChatUserRequest(peer.chat_id,types.InputUserSelf(),revoke_history=False))
        try:result=await client(request)
        except errors.UserCreatorError:return 'protected'
        except errors.UserNotParticipantError:return 'absent'
        if result is None or result is False:
            raise AccountAccessError('CHAT_LEAVE_UNCONFIRMED','Telegram не подтвердил выход. Повтор исключён.')
        return 'left'

    async def owned_channels(self):
        client=await self.client_for_account()
        rows=[]
        async for dialog in client.iter_dialogs(limit=200):
            c=dialog.entity
            if isinstance(c,types.Channel) and c.broadcast and c.creator and c.access_hash is not None:
                rows.append({'id':str(c.id),'title':c.title,'username':c.username,
                    'peer':self.cipher.encrypt(json.dumps({'id':c.id,'hash':c.access_hash}).encode())})
        return rows

    async def prepare_channel_post(self, link):
        parsed = parse_post_link(link)
        client = await self.client_for_account()
        try:
            source = await client.get_entity(int(parsed.ref) if parsed.ref.startswith('-') else parsed.ref)
        except (ValueError, errors.ChannelInvalidError, errors.PeerIdInvalidError):
            if not parsed.ref.startswith('-'):
                raise AccountAccessError('POST_SOURCE_UNAVAILABLE', 'Исходный канал недоступен этому аккаунту.') from None
            source = None
            async for dialog in client.iter_dialogs(limit=1000):
                if dialog.id == int(parsed.ref):
                    source = dialog.entity
                    break
            if source is None:
                raise AccountAccessError('POST_SOURCE_UNAVAILABLE', 'Аккаунт не имеет доступа к исходному каналу.')
        if not isinstance(source, (types.Channel, types.Chat)):
            raise AccountAccessError('POST_SOURCE_INVALID', 'Ссылка должна вести на публикацию канала или группы.')
        if getattr(source, 'noforwards', False):
            raise AccountAccessError('POST_PROTECTED', 'В исходном чате запрещена пересылка публикаций.')
        message = await client.get_messages(source, ids=parsed.message_id)
        if not isinstance(message, types.Message):
            raise AccountAccessError('POST_NOT_FOUND', 'Публикация удалена или недоступна этому аккаунту.')
        messages = [message]
        if message.grouped_id and not parsed.single:
            nearby = await client.get_messages(source, limit=20, min_id=max(0, message.id-10),
                                               max_id=min(2147483647, message.id+11))
            messages += [m for m in nearby if isinstance(m, types.Message) and m.grouped_id == message.grouped_id]
        messages = sorted({m.id: m for m in messages}.values(), key=lambda m: m.id)
        if len(messages) > 10 or any(getattr(m, 'noforwards', False) for m in messages):
            raise AccountAccessError('POST_PROTECTED', 'Telegram не разрешает переслать эту публикацию.')
        if isinstance(source, types.Channel):
            if not source.access_hash:
                raise AccountAccessError('POST_SOURCE_UNAVAILABLE', 'Не удалось получить доступ к исходному каналу.')
            peer = {'kind': 'channel', 'id': source.id, 'hash': source.access_hash}
        else:
            peer = {'kind': 'chat', 'id': source.id}
        return {'peer': self.cipher.encrypt(json.dumps(peer).encode()).hex(),
                'ids': [m.id for m in messages], 'keys': [f'{peer["kind"]}:{source.id}:{m.id}' for m in messages]}

    async def forward_channel_post(self, channel_id, plan, hide_author, random_ids):
        channel = self.db.one('SELECT * FROM channels WHERE id=?', (channel_id,))
        if not channel:
            raise AccountAccessError('CHANNEL_NOT_FOUND', 'Канал не найден у выбранного аккаунта.')
        target = self.channel_peer(channel)
        source = json.loads(self.cipher.decrypt(bytes.fromhex(plan['peer'])))
        peer = (types.InputPeerChannel(source['id'], source['hash']) if source['kind'] == 'channel'
                else types.InputPeerChat(source['id']))
        client = await self.client_for_account()
        result = await client(functions.messages.ForwardMessagesRequest(
            from_peer=peer, id=plan['ids'], random_id=random_ids,
            to_peer=types.InputPeerChannel(target.channel_id, target.access_hash), drop_author=bool(hide_author)))
        updates = getattr(result, 'updates', [])
        mapped = {u.random_id for u in updates if isinstance(u, types.UpdateMessageID) and u.id > 0}
        delivered = {u.message.id for u in updates if isinstance(u, types.UpdateNewChannelMessage)
                     and isinstance(u.message, types.Message) and u.message.id > 0
                     and getattr(u.message.peer_id, 'channel_id', None) == target.channel_id}
        if (set(random_ids).issubset(mapped) or len(delivered) == len(plan['ids'])
                or (len(plan['ids']) == 1 and isinstance(result, types.UpdateShortSentMessage) and result.id > 0)):
            return len(plan['ids'])
        raise PostForwardUncertain()

    async def channel_username(self, channel_id, username):
        channel=self.db.one('SELECT * FROM channels WHERE id=?',(channel_id,))
        if not channel:
            raise AccountAccessError('CHANNEL_NOT_FOUND','Канал не найден среди созданных этим аккаунтом.')
        username=username.strip().removeprefix('@')
        if not re.fullmatch(r'[A-Za-z][A-Za-z0-9_]{4,31}',username):
            raise AccountAccessError('CHANNEL_USERNAME_INVALID','Введите username канала: 5–32 символа, первая — латинская буква.')
        client=await self.client_for_account()
        try:
            confirmed=await client(functions.channels.UpdateUsernameRequest(channel=self.channel_peer(channel),username=username))
            if confirmed is not True:
                raise AccountAccessError('CHANNEL_USERNAME_NOT_CONFIRMED','Telegram не подтвердил изменение username канала.')
        except errors.UsernameNotModifiedError:
            pass
        self.db.execute('UPDATE channels SET username=? WHERE id=?',(username.lower(),channel_id))
        return self.db.public_account()

    async def pin_channel(self, ref):
        client=await self.client_for_account()
        if not ref.strip():
            peer=types.InputChannelEmpty()
        else:
            saved=self.db.one('SELECT * FROM channels WHERE id=?',(ref,))
            if saved:
                if not saved['username']:
                    raise AccountAccessError('CHANNEL_PUBLIC_REQUIRED','Сначала назначьте публичный username каналу.')
                peer=self.channel_peer(saved)
            else:
                normalized=normalize_chat(ref)
                if not normalized.startswith('@'):
                    raise AccountAccessError('CHANNEL_REF_INVALID','Укажите @username своего публичного канала.')
                entity=await client.get_entity(normalized)
                if not isinstance(entity,types.Channel) or not entity.broadcast or not entity.creator or not entity.username:
                    raise AccountAccessError('CHANNEL_OWNER_REQUIRED','Можно закрепить только свой публичный канал.')
                peer=types.InputChannel(entity.id,entity.access_hash)
        await client(functions.account.UpdatePersonalChannelRequest(channel=peer))
        return await self.read_profile()

    async def resolve(self, ref):
        client = await self.client_for_account()
        cached=self.entity_cache.get(ref)
        if cached and cached[0]>now()-300:
            return cached[1]
        if ref.startswith('+'):
            invite = await client(functions.messages.CheckChatInviteRequest(ref[1:]))
            if not isinstance(invite, types.ChatInviteAlready):
                raise TelegramError('Аккаунт ещё не состоит в этой группе. Вступите в неё вручную.')
            entity = invite.chat
        else:
            try:
                entity = await client.get_entity(int(ref) if ref.startswith('-') else ref)
            except (ValueError,errors.ChannelInvalidError,errors.PeerIdInvalidError) as exc:
                # Account and validation errors can also subclass ValueError.
                if isinstance(exc,ValueError) and type(exc) is not ValueError:
                    raise
                if not ref.startswith('-'):
                    raise AccountAccessError('CHAT_LOOKUP_FAILED',
                        'Не удалось открыть чат по этому имени. Проверьте адрес и доступ выбранного аккаунта.') from None
                # StringSession does not persist entity access hashes. Populate the
                # normal dialog cache only from chats already visible to this account.
                entity=None
                async for dialog in client.iter_dialogs(limit=1000):
                    if dialog.id==int(ref):
                        entity=dialog.entity
                        break
                if entity is None:
                    raise TelegramError('Чат по ID не найден среди доступных диалогов. Укажите его @username или ссылку t.me.')
        if not isinstance(entity,(types.Chat,types.Channel)) or (isinstance(entity,types.Channel) and not entity.megagroup):
            raise TelegramError('Нужна группа или супергруппа. Список подписчиков канала обычно недоступен.')
        self.entity_cache[ref]=(now(),entity)
        return entity

    def person(self, user):
        if not isinstance(user,types.User) or user.bot or user.deleted or user.is_self or not user.access_hash:
            return None
        return {'user_id':str(user.id),'name':display_name(user),'username':user.username,
                'peer':self.cipher.encrypt(json.dumps({'id':user.id,'hash':user.access_hash}).encode())}

    async def resolve_person(self, ref):
        client = await self.client_for_account()
        try:
            user = await client.get_entity(ref)
        except (errors.UsernameInvalidError, errors.UsernameNotOccupiedError,
                errors.PeerIdInvalidError, errors.UserIdInvalidError, ValueError):
            raise PersonLookupError('Пользователь с таким юзернеймом не найден.') from None
        if not isinstance(user, types.User):
            raise PersonLookupError('Этот юзернейм принадлежит чату или каналу, а не пользователю.')
        if user.bot:
            raise PersonLookupError('Это бот. Добавлять можно обычных пользователей.')
        if user.deleted:
            raise PersonLookupError('Этот аккаунт удалён.')
        if user.is_self:
            raise PersonLookupError('Это ваш подключённый аккаунт.')
        person = self.person(user)
        if not person:
            raise PersonLookupError('Telegram не предоставил доступ к этому пользователю.')
        return person

    async def gather(self, ref, mode, cursor, remaining):
        client = await self.client_for_account()
        entity = await self.resolve(ref)
        size = min(100, remaining)
        if mode == 'authors':
            # Only authors returned in readable messages; hidden membership isn't queried.
            page_limit=min(50,max(1,remaining))
            messages = await client.get_messages(entity,limit=page_limit,offset_id=cursor)
            people = []
            for message in messages:
                user = await message.get_sender()
                if person := self.person(user):
                    people.append(person)
            return Page(people, messages[-1].id if messages else cursor,
                        len(messages)<page_limit, entity.title)
        if isinstance(entity,types.Chat):
            users = await client.get_participants(entity)
            page = users[cursor:cursor+size]
            return Page([p for u in page if (p:=self.person(u))],cursor+len(page),
                        cursor+len(page)>=len(users),entity.title)
        result = await client(functions.channels.GetParticipantsRequest(
            channel=entity,filter=types.ChannelParticipantsSearch(''),offset=cursor,limit=size,hash=0))
        users = getattr(result,'users',[])
        participants = getattr(result,'participants',[])
        return Page([p for u in users if (p:=self.person(u))],cursor+len(participants),
                    len(participants)<size,entity.title)

    def peer(self, person):
        data = json.loads(self.cipher.decrypt(person['peer']))
        return types.InputPeerUser(int(data['id']),int(data['hash']))

    async def stories(self, person):
        client = await self.client_for_account()
        try:
            result = await client(functions.stories.GetPeerStoriesRequest(self.peer(person)))
        except Exception as exc:
            if type(exc).__name__ in {'UserPrivacyRestrictedError','UserIsBlockedError','UserIdInvalidError','PeerIdInvalidError','InputUserDeactivatedError','UserNotMutualContactError'}:
                return []
            raise
        stories = []
        for item in result.stories.stories:
            if not isinstance(item,types.StoryItem):
                continue
            expires = int(item.expire_date.timestamp())
            if expires > now():
                stories.append({'id':item.id,'expires':expires,'has_reaction':bool(getattr(item,'sent_reaction',None))})
        return stories

    async def story_candidates(self, people):
        """A read-only compact check; unknown results fall back to full story reads."""
        if not people:
            return {}
        client = await self.client_for_account()
        try:
            result = await client(functions.stories.GetPeerMaxIDsRequest(id=[self.peer(p) for p in people]))
        except (errors.PeerIdInvalidError, errors.UserIdInvalidError):
            return {}
        if not isinstance(result, list) or len(result) != len(people):
            return {}
        candidates = {}
        for person, summary in zip(people, result):
            # Support the integer summaries of earlier negotiated API layers too.
            if type(summary) is int and summary >= 0:
                candidates[person['user_id']] = summary > 0
            elif isinstance(summary, types.RecentStory):
                candidates[person['user_id']] = bool(summary.live or summary.max_id)
        return candidates

    async def register_views(self, person, story_ids):
        client = await self.client_for_account()
        # Active stories follow the official clients' mark-as-read path. The
        # result is Vector<int>, including [], rather than the Bool returned by
        # incrementStoryViews (used by clients for expired profile stories).
        # The durable caller records all attempted IDs before this effect.
        accepted = await client(functions.stories.ReadStoriesRequest(peer=self.peer(person),max_id=max(story_ids)))
        if not isinstance(accepted, list) or any(type(value) is not int for value in accepted):
            raise ViewNotConfirmedError('Telegram не подтвердил регистрацию просмотров. Они не включены в счётчик.')
        return True


def display_name(user):
    return ' '.join(p for p in (user.first_name,user.last_name) if p).strip() or user.username or str(user.id)
