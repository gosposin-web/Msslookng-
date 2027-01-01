"""Explicit, identity-bound preference updates for selected account namespaces."""
import asyncio
import logging
from contextlib import contextmanager

from .account_access import AccountAccessError
from .account_safety import require_active, set_reactions, public_state as safety_state
from .db import DB
from .discovery import save_settings as save_discovery
from .reaction_limits import save_settings as save_pacing
from .snapshot import SnapshotError
from .fleet_safety import held

LOCK_SECONDS = 5
LOG = logging.getLogger('story_cloud.settings')


class _Transaction(DB):
    """Reuse existing validators and setters inside one account transaction."""
    def __init__(self, db, connection):
        self.path, self.slot, self.connection = db.path, db.slot, connection

    @contextmanager
    def connect(self):
        yield self.connection


def choices(hub):
    rows=[]
    for account in hub.public_accounts():
        slot=account['slot']
        safety=safety_state(hub.databases[slot])
        rows.append({key:account[key] for key in ('slot','user_id','name','username')} | {
            'blocked':safety['blocked'] or held(hub.databases[slot]),
            'reactions_enabled':safety['reactions_enabled']})
    return rows


async def apply(hub, storage, targets, *, kind, values=None, enabled=None):
    slots=[target['slot'] for target in targets]
    if len(set(slots))!=len(slots):
        raise ValueError('Один аккаунт выбран несколько раз.')
    if kind=='discovery' and values['hour_limit']>values['day_limit']:
        raise ValueError('Часовой бюджет не может превышать суточный.')
    if kind=='reactions' and values is None and enabled is None:
        raise ValueError('Задайте темп или включение автореакций.')
    if storage:await storage.flush()
    generation=getattr(storage,'restore_generation',0)

    def guard():
        if storage and (not storage.ready or generation!=storage.restore_generation):
            raise SnapshotError('Хранилище восстанавливается. Проверьте настройки перед повторным применением.')

    async def one(target):
        slot=target['slot'];db=hub.databases[slot];locked=False
        result={'slot':slot,'user_id':target['user_id']}
        try:
            guard()
            if not db.provisioned:
                raise AccountAccessError('ACCOUNT_CHANGED','В этом слоте нет подключённого аккаунта.')
            # Budget and on/off updates are local preferences. Pacing retains
            # the same account lock as its existing single-account endpoint.
            if kind=='reactions' and values is not None:
                async with asyncio.timeout(LOCK_SECONDS):
                    await hub.gateways[slot].lock.acquire()
                locked=True
            guard()
            with db.connect() as connection:
                connection.execute('BEGIN IMMEDIATE')
                tx=_Transaction(db,connection)
                account=tx.account()
                if not account or account['user_id']!=target['user_id']:
                    raise AccountAccessError('ACCOUNT_CHANGED','Аккаунт в слоте изменился. Откройте выбор заново.')
                if enabled is True:require_active(tx)
                if kind=='discovery':save_discovery(tx,values)
                else:
                    if values is not None:save_pacing(tx,values)
                    if enabled is not None:set_reactions(tx,enabled)
                tx.event('Настройки '+('бюджета поиска' if kind=='discovery' else 'автореакций')+' применены к выбранному аккаунту.')
                guard()
            return result | {'status':'applied','message':'Настройки сохранены.'}
        except SnapshotError:
            raise
        except TimeoutError:
            return result | {'status':'skipped','code':'ACCOUNT_BUSY','message':'Аккаунт занят. Повторите после завершения текущего действия.'}
        except AccountAccessError as exc:
            return result | {'status':'skipped','code':exc.code,'message':str(exc)}
        except Exception as exc:
            LOG.warning('selected_settings_failed slot=%d exception=%s',slot,type(exc).__name__)
            return result | {'status':'failed','code':'SETTINGS_FAILED','message':'Не удалось сохранить настройки этого аккаунта.'}
        finally:
            if locked:hub.gateways[slot].lock.release()

    tasks=[asyncio.create_task(one(target)) for target in targets]
    try:
        results=await asyncio.gather(*tasks)
    except BaseException:
        # A restore or a cancelled request must not leave background writers.
        for task in tasks:task.cancel()
        await asyncio.gather(*tasks,return_exceptions=True)
        raise
    guard()
    if storage:await storage.flush()
    guard()
    return {'results':results,'applied':sum(row['status']=='applied' for row in results),
            'skipped':sum(row['status']=='skipped' for row in results),
            'failed':sum(row['status']=='failed' for row in results)}
