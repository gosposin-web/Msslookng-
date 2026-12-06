"""One owner-started, durable appeal to the verified official SpamBot.

Unknown sends are never replayed. Only neutral appeal text and unambiguous appeal
navigation are automated; facts, declarations, external forms and challenges are
left for the owner. The bot's reply is evidence, not an app promise of recovery.
"""
import asyncio
import json
import re
import secrets
from urllib.parse import parse_qs, urlsplit

from .account_access import AccountAccessError, account_error
from .account_safety import state as safety_state, set_watch
from .db import now
from .snapshot import SnapshotError

APPEAL_TEXT=('Здравствуйте. Прошу пересмотреть ограничение моего аккаунта. '
             'Готов предоставить необходимые сведения. Сообщите, пожалуйста, '
             'причину ограничения и дальнейшие действия.')
NAVIGATION={'appeal','submit appeal','submit an appeal','appeal restriction',
            'подать апелляцию','апелляция','обжаловать ограничение'}
RUNNING={'queued','waiting','submitted'}


def start_parameter(url):
    if not url:return ''
    try:
        u=urlsplit(url)
        query=parse_qs(u.query,keep_blank_values=True,strict_parsing=True) if u.query else {}
        if (u.scheme!='https' or u.hostname!='t.me' or u.username or u.password
                or u.port not in (None,443) or u.path.rstrip('/').casefold()!='/spambot'
                or u.fragment or set(query)-{'start'} or len(query.get('start',[]))>1):raise ValueError()
        value=query.get('start',[''])[0]
        if value and not re.fullmatch(r'[A-Za-z0-9_-]{1,64}',value):raise ValueError()
        return value
    except (ValueError,TypeError):
        raise AccountAccessError('APPEAL_MANUAL_REQUIRED','Telegram указал форму апелляции, которую нужно открыть лично.',
                                 'Откройте официальную ссылку в панели. Автоматическая отправка в другие адреса исключена.') from None


def row_and_data(db,cipher):
    account=db.account()
    row=db.one('SELECT * FROM account_appeals WHERE account_id=?',(account['user_id'],)) if account else None
    return (row,json.loads(cipher.decrypt(row['payload']))) if row else (None,{})


def public_appeal(db,cipher):
    row,data=row_and_data(db,cipher)
    if not row:return None
    return {key:data.get(key,'') for key in ('message','bot_reply','needed','sent_at','code')}|{
        'status':row['status'],'next_run':row['next_run'],'updated_at':row['updated_at'],
        'running':row['status'] in RUNNING,'expires_at':row['expires_at']}


def save(db,cipher,status,data,*,next_run=0,expires_at=None):
    uid=db.account()['user_id']
    if expires_at is None:
        old=db.one('SELECT expires_at FROM account_appeals WHERE account_id=?',(uid,))
        expires_at=old['expires_at'] if old else now()+86400
    db.execute('''INSERT INTO account_appeals VALUES(?,?,?,?,?,?) ON CONFLICT(account_id) DO UPDATE SET
        status=excluded.status,payload=excluded.payload,next_run=excluded.next_run,
        expires_at=excluded.expires_at,updated_at=excluded.updated_at''',
        (uid,status,cipher.encrypt(json.dumps(data,ensure_ascii=False).encode()),next_run,expires_at,now()))


def begin_appeal(db,cipher):
    s=safety_state(db)
    if s['code'] not in ('ACCOUNT_FROZEN','SPAM_RESTRICTED') or s['status']=='recovered':
        raise AccountAccessError('APPEAL_RESTRICTION_REQUIRED','Сначала подтвердите ограничение аккаунта кнопкой проверки статуса.')
    row,_=row_and_data(db,cipher)
    if row:return public_appeal(db,cipher)
    try:parameter=start_parameter(s['appeal_url'])
    except AccountAccessError as exc:
        save(db,cipher,'needs_input',{'message':str(exc),'needed':exc.hint,'code':exc.code})
    else:
        save(db,cipher,'queued',{'message':'Готовим обращение к официальному @SpamBot.',
            'parameter':parameter,'actions':0,'cursor':0,'polls':0})
        set_watch(db,True)
    return public_appeal(db,cipher)


def stop_appeal(db,cipher):
    row,data=row_and_data(db,cipher)
    if row and row['status'] in RUNNING:
        data['message']='Автоматическое обращение остановлено. Уже отправленные сообщения остаются в Telegram.'
        save(db,cipher,'stopped',data)
    return public_appeal(db,cipher)


def reply_action(message):
    """Fail closed on an unknown dialogue, including legal/factual declarations."""
    text=message.get('text','')
    folded=' '.join(text.casefold().split())
    if any(s in folded for s in ('captcha','капч','verify you are human','подтвердите, что вы человек')):
        return 'needs_input','Пройдите проверку человека в официальном Telegram.'
    if any(s in folded for s in ('your appeal has been submitted','your appeal has been received',
            'ваша апелляция отправлена','ваша апелляция получена','обращение передано на рассмотрение')):
        return 'submitted','Официальный бот подтвердил получение апелляции. Решение принимает Telegram.'
    if any(s in folded for s in ('no limits are currently applied','your account is free from any limitations',
            'на ваш аккаунт не наложено никаких ограничений','ваш аккаунт свободен от ограничений')):
        return 'done','@SpamBot сообщил об отсутствии спам-ограничений. Проверьте статус аккаунта; задания остаются на паузе.'
    # Never answer a factual attestation, identity question, or accept bot terms.
    if any(s in folded for s in ('full legal name','your full name','phone number','email address',
            'never sent','never send','do you confirm','agree to','promise','настоящее имя','номер телефона',
            'электронной почты','не отправляли','не рассылали','подтверждаете','обеща','согласны')):
        return 'needs_input','Бот запросил личные сведения или подтверждение фактов. Ответьте лично в Telegram.'
    for button in message.get('buttons',[]):
        if button['text'].strip().casefold() in NAVIGATION and button['kind'] in ('text','callback'):
            return 'navigate',button
    if re.search(r'(?:describe|explain).*(?:your problem|your issue|what happened|your appeal)|'
                 r'(?:send|write|submit).*(?:your appeal|appeal text)|'
                 r'опишите.*(?:проблем|ситуац)|напишите.*(?:апелляци|обращени)',folded):
        return 'appeal',APPEAL_TEXT
    return 'needs_input','Нужен ваш ответ в Telegram. Автоматический ответ на этот шаг не определён.'


async def advance_appeal(db,gateway,storage=None):
    row,data=row_and_data(db,gateway.cipher)
    if not row or row['status'] not in RUNNING or row['next_run']>now() or gateway.lock.locked():return
    async with gateway.lock:
        generation=getattr(storage,'restore_generation',0)
        def current():
            if storage and (not storage.ready or generation!=storage.restore_generation):
                raise SnapshotError('Хранилище восстановлено во время апелляции.')
        async def persist(status,*,next_run=0):
            current();save(db,gateway.cipher,status,data,next_run=next_run)
            if storage:await storage.flush()
            current()
        if data.get('inflight'):
            data.update(message='Telegram не подтвердил предыдущее сообщение. Повторная отправка исключена.',
                        needed='Проверьте диалог с @SpamBot в Telegram.',code='APPEAL_SEND_UNCERTAIN')
            await persist('uncertain');return
        if row['expires_at']<=now():
            data['message']='Наблюдение за апелляцией завершено через 24 часа. Проверьте ответ @SpamBot в Telegram.'
            await persist('expired');return
        if safety_state(db)['status'] in ('recovered','active'):
            data['message']='Ограничение больше не требует автоматического обращения. Новые сообщения не отправлены.'
            await persist('done');return
        wait=db.one("SELECT value FROM runtime WHERE key='telegram_wait_until'")
        if wait and wait['value']>now():
            data['message']='Ждём окончания паузы Telegram перед обращением.'
            await persist(row['status'],next_run=wait['value']);return
        try:
            async with asyncio.timeout(25):
                peer=await gateway.appeal_resolve()
                messages=await gateway.appeal_history(peer)
                current()
                latest=max((m for m in messages if not m['out']),key=lambda m:m['id'],default=None)
                if data.get('pending'):
                    action=data.pop('pending')
                elif row['status']=='queued':
                    if latest and reply_action(latest)[0]=='submitted':
                        data.update(bot_reply=latest['text'][:2000],message='В диалоге уже есть подтверждение обращения. Новое не отправлено.',
                                    needed='Проверьте, относится ли ответ @SpamBot к текущему ограничению.')
                        await persist('needs_input');return
                    data['cursor']=max((m['id'] for m in messages),default=0)
                    action={'kind':'start','parameter':data['parameter']}
                else:
                    if not latest or latest['id']<=data['cursor']:
                        data['polls']=data.get('polls',0)+1
                        if row['status']!='submitted' and data['polls']>=12:
                            data.update(message='Ответ @SpamBot не получен за время ожидания.',needed='Проверьте диалог в Telegram. Новая апелляция не отправлена.')
                            await persist('needs_input');return
                        await persist(row['status'],next_run=now()+(900 if row['status']=='submitted' else 15));return
                    data.update(bot_reply=latest['text'][:2000],cursor=latest['id'],polls=0)
                    kind,value=reply_action(latest)
                    if kind in ('needs_input','submitted','done'):
                        data['message']=value
                        if kind=='needs_input':data['needed']=value
                        await persist(kind,next_run=now()+900 if kind=='submitted' else 0);return
                    if data.get('appeal_sent') or data['actions']>=4:
                        data.update(message='Автоматическая часть обращения завершена.',needed='Продолжите диалог с @SpamBot лично; повторная апелляция не отправлена.')
                        await persist('needs_input');return
                    action={'kind':kind,'value':value,'message_id':latest['id']}
                data['inflight']={'action':action,'random_id':secrets.randbits(63) or 1}
                await persist('waiting')
                # The durable intent must precede every outgoing message/callback.
                notice=await gateway.appeal_send(peer,action,data['inflight']['random_id'])
                current()
                data.pop('inflight');data['actions']+=1
                if action['kind']=='appeal':data.update(appeal_sent=True,sent_at=now())
                if notice:
                    data.update(bot_reply=notice,message='@SpamBot запросил ваше участие.',needed=reply_action({'text':notice})[1])
                    if not isinstance(data['needed'],str):data['needed']='Прочитайте ответ бота и продолжите в Telegram.'
                    await persist('needs_input');return
                data['message']=('Текст обращения отправлен. Ждём подтверждения @SpamBot.' if action['kind']=='appeal'
                                 else 'Официальный диалог открыт. Ждём следующего шага @SpamBot.')
                await persist('waiting',next_run=now()+15)
        except (asyncio.CancelledError,SnapshotError):raise
        except Exception as exc:
            current();error=account_error(exc);data['code']=error.code
            if error.retry_after:
                # An explicit FloodWait rejects the request; transport ambiguity does not.
                pending=data.pop('inflight',None)
                if pending:data['pending']=pending['action']
                until=now()+error.retry_after
                db.execute("INSERT INTO runtime VALUES('telegram_wait_until',?) ON CONFLICT(key) DO UPDATE SET value=MAX(value,excluded.value)",(until,))
                data['message']='Telegram назначил паузу. Продолжим после её окончания.'
                await persist('queued' if row['status']=='queued' else 'waiting',next_run=until)
            elif data.get('inflight'):
                data.update(message='Подтверждение отправки обращения не получено. Повторная отправка исключена.',
                            needed='Проверьте диалог с @SpamBot в официальном Telegram.')
                await persist('uncertain')
            else:
                data.update(message=str(error),needed='Откройте официальный Telegram и продолжите апелляцию там.')
                await persist('needs_input')
