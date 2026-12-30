"""Explicit, account-local chat cleanup with a durable no-repeat leave intent."""
import asyncio
import hashlib
import json
import re

from .account_access import AccountAccessError, account_error
from .account_safety import BLOCK_CODES, protect, require_active
from .db import now
from .reaction_limits import record_flood_wait, require_no_flood_wait
from .snapshot import SnapshotError
from .telegram import PROFILE_GUARD

ACTIVE = ('queued', 'running', 'waiting')
TERMINAL = ('done', 'cancelled', 'stopped')


class CleanupStopped(Exception):
    pass


def _row(db, account_id, request_id=None, active=False):
    return db.one("SELECT * FROM chat_cleanups WHERE account_id=?" +
                  (" AND id=?" if request_id else "") +
                  (" AND status IN ('queued','running','waiting')" if active else "") +
                  " ORDER BY created_at DESC,rowid DESC LIMIT 1",
                  (account_id, request_id) if request_id else (account_id,))


def public_result(row):
    if not row:
        return None
    payload=json.loads(row['payload'])
    return {key:row[key] for key in ('id','status','created_at','updated_at','next_run')} | {
        key:payload.get(key,0) for key in ('scanned','total','position','left','protected','unknown','absent','unconfirmed')
    } | {'phase':payload.get('phase','scan'),'message':payload.get('message','')}


def public_state(db):
    account=db.account()
    return public_result(_row(db,account['user_id'])) if account else None


def _persist(db, row, payload, status, next_run=0):
    with db.connect() as c:
        c.execute('BEGIN IMMEDIATE')
        current=c.execute('SELECT status FROM chat_cleanups WHERE id=? AND account_id=?',
                          (row['id'],row['account_id'])).fetchone()
        if not current:
            return
        if current['status']=='cancelled':
            status='cancelled'
        payload=dict(payload)
        if status in TERMINAL:
            for key in ('targets','seen','cursor','inflight'):
                payload.pop(key,None)
        c.execute('UPDATE chat_cleanups SET payload=?,status=?,next_run=?,updated_at=? WHERE id=? AND account_id=?',
                  (json.dumps(payload),status,next_run,now(),row['id'],row['account_id']))


def start(db, request_id, account_id):
    if not re.fullmatch(r'[A-Za-z0-9_-]{16,80}',request_id):
        raise AccountAccessError('REQUEST_INVALID','Откройте подтверждение очистки заново.')
    account=db.account()
    if not account or account['user_id']!=account_id:
        raise AccountAccessError('ACCOUNT_CHANGED','Выбранный аккаунт изменился. Откройте очистку заново.')
    require_active(db)
    with db.connect() as c:
        c.execute('BEGIN IMMEDIATE')
        old=c.execute('SELECT * FROM chat_cleanups WHERE id=?',(request_id,)).fetchone()
        if old:
            if old['account_id']!=account_id:
                raise AccountAccessError('REQUEST_CONFLICT','Этот запрос относится к другому аккаунту.')
            return public_result(dict(old)) | {'replayed':True}
        active=c.execute("SELECT * FROM chat_cleanups WHERE account_id=? AND status IN ('queued','running','waiting') LIMIT 1",
                         (account_id,)).fetchone()
        if active:
            return public_result(dict(active)) | {'replayed':True}
        payload={'phase':'scan','scanned':0,'total':0,'position':0,'left':0,'protected':0,
                 'unknown':0,'absent':0,'unconfirmed':0,'targets':[],'seen':[],
                 'credential':hashlib.sha256(account['credential']).hexdigest(),
                 'message':'Собираем группы и каналы. Личные переписки сохраняются.'}
        c.execute('INSERT INTO chat_cleanups VALUES(?,?,?,?,?,?,0)',
                  (request_id,account_id,'queued',json.dumps(payload),now(),now()))
    return public_state(db)


def cancel(db, request_id):
    account=db.account()
    row=_row(db,account['user_id'],request_id) if account else None
    if not row:
        raise AccountAccessError('CLEANUP_NOT_FOUND','Очистка не найдена у выбранного аккаунта.')
    if row['status'] in ACTIVE:
        payload=json.loads(row['payload'])
        payload['message']='Очистка остановлена. Уже отправленный запрос может завершиться.'
        _persist(db,row,payload,'cancelled')
    return public_result(_row(db,account['user_id'],request_id))


async def advance(db, gateway, storage=None):
    account=db.account()
    row=_row(db,account['user_id'],active=True) if account else None
    if not row:
        return False
    if row['next_run']>now() or gateway.lock.locked():
        return True
    payload=json.loads(row['payload'])
    generation=getattr(storage,'restore_generation',0)
    sent=False

    def guard():
        if storage and (not storage.ready or generation!=storage.restore_generation):
            raise SnapshotError('Облачное сохранение изменилось. Ждём восстановления.')
        current=db.account()
        if (not current or current['user_id']!=row['account_id'] or
                hashlib.sha256(current['credential']).hexdigest()!=payload['credential']):
            raise AccountAccessError('ACCOUNT_CHANGED','Подключение аккаунта изменилось. Очистка остановлена.')
        current_row=_row(db,row['account_id'],row['id'])
        if not current_row or current_row['status'] not in ACTIVE:
            raise CleanupStopped

    async def durable():
        if storage:
            await storage.flush()
        guard()

    token=PROFILE_GUARD.set(guard)
    try:
        async with gateway.lock:
            guard()
            require_active(db)
            require_no_flood_wait(db)
            # A surviving intent can represent a completed leave with a lost ACK.
            # Skip it once after recovery instead of issuing that leave again.
            if payload.pop('inflight',None) is not None:
                payload['position']+=1
                payload['unconfirmed']+=1
            if payload['phase']=='scan':
                async with asyncio.timeout(25):
                    page=await gateway.cleanup_page(payload.get('cursor'))
                guard()
                if page['cursor'] and page['cursor']['key']==(payload.get('cursor') or {}).get('key'):
                    raise AccountAccessError('CLEANUP_SCAN_STALLED','Telegram не продвинул список чатов. Очистка остановлена до выхода из чатов.')
                seen=set(payload['seen'])
                for target in page['targets']:
                    if target['key'] not in seen:
                        payload['targets'].append(target['peer'])
                        seen.add(target['key'])
                payload.update(seen=list(seen),scanned=payload['scanned']+page['scanned'],
                               protected=payload['protected']+page['protected'],unknown=payload['unknown']+page['unknown'],
                               total=len(payload['targets']),cursor=page['cursor'])
                if payload['total']>5000 or payload['scanned']>100000:
                    raise AccountAccessError('CLEANUP_LIST_TOO_LARGE','Список слишком большой. Очистка остановлена до выхода из чатов.')
                if not page['cursor']:
                    payload['phase']='leave'
                    payload['message']='Проверяем права перед каждым выходом. Администраторские и собственные чаты сохраняются.'
                _persist(db,row,payload,'running',now()+1)
                await durable()
                return True
            if payload['position']>=payload['total']:
                payload.update(phase='done',message='Очистка завершена. Группы и каналы с правами администратора или владельца сохранены.')
                _persist(db,row,payload,'done')
                if storage:await storage.flush()
                db.event(f"Очистка чатов завершена: выходов {payload['left']}, сохранено с правами {payload['protected']}, без подтверждения {payload['unconfirmed']}.")
                return False
            peer=payload['targets'][payload['position']]
            payload['inflight']=payload['position']
            _persist(db,row,payload,'running')
            await durable()
            # The fresh role lookup follows the durable intent, so a long save
            # cannot leave us using stale administrator permissions.
            async with asyncio.timeout(20):
                role=await gateway.cleanup_role(peer)
                guard()
                require_active(db)
                if role=='member':
                    sent=True
                    role=await gateway.cleanup_leave(peer)
            guard()
            key={'left':'left','protected':'protected','absent':'absent'}.get(role,'unknown')
            payload[key]+=1
            payload['position']+=1
            payload.pop('inflight',None)
            payload.pop('retries',None)
            sent=False
            # The next durable intent also saves this acknowledged outcome.
            # Keeping the previous remote intent until then prevents a repeat
            # after a crash, without a second cloud round trip per chat.
            _persist(db,row,payload,'running',now())
            return True
    except asyncio.CancelledError:
        raise
    except CleanupStopped:
        return False
    except Exception as exc:
        if storage and generation!=getattr(storage,'restore_generation',0):
            return True
        error=account_error(exc)
        if sent and error.code not in ('CLEANUP_CONNECTION_CHANGED',) and not error.retry_after:
            payload['position']+=1
            payload['unconfirmed']+=1
        payload.pop('inflight',None)
        retries=payload.get('retries',0)+1
        payload['retries']=retries
        if error.retry_after:
            deadline=record_flood_wait(db,error.retry_after)
            payload['message']='Telegram запросил паузу. Очистка продолжится автоматически после её окончания.'
            _persist(db,row,payload,'waiting',deadline)
        elif error.code=='FLEET_HELD':
            payload['message']='Очистка ждёт снятия общей защитной паузы.'
            _persist(db,row,payload,'waiting',now()+5)
        elif error.code in BLOCK_CODES or error.code=='ACCOUNT_CHANGED':
            protect(db,error)
            payload['message']=str(error)
            _persist(db,row,payload,'stopped')
        elif isinstance(exc,(SnapshotError,TimeoutError,ConnectionError,OSError)) or error.code=='CLEANUP_CONNECTION_CHANGED':
            payload['message']='Ждём восстановления соединения или облачного сохранения. Неподтверждённый выход не повторяется.'
            _persist(db,row,payload,'waiting',now()+min(300,5*2**min(retries,6)))
        elif sent:
            payload['message']='Один выход не подтверждён и пропущен. Продолжаем остальные чаты.'
            _persist(db,row,payload,'waiting',now()+5)
        else:
            payload['message']=str(error)
            _persist(db,row,payload,'stopped')
        current=_row(db,row['account_id'],row['id'])
        return bool(current and current['status'] in ACTIVE)
    finally:
        PROFILE_GUARD.reset(token)
