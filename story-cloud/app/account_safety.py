"""Persistent stop on restrictions and bounded, read-only recovery checks."""
import asyncio

from .db import now
from .account_access import AccountAccessError, account_error, frozen_error
from .snapshot import SnapshotError
from .reaction_limits import record_flood_wait
from . import fleet_safety

BLOCK_CODES = {'ACCOUNT_FROZEN','ACCOUNT_BANNED','ACCOUNT_DELETED','SESSION_REVOKED',
               'SESSION_EXPIRED','SESSION_INVALID','SESSION_DUPLICATED','SPAM_RESTRICTED',
               'ACTION_UNCERTAIN','ACCOUNT_CHECK_REQUIRED'}
CHECK_INTERVAL = 900
WATCH_DURATION = 86400


def state(db):
    account=db.account()
    row=db.one('SELECT * FROM account_safety WHERE account_id=?',(account['user_id'],)) if account else None
    return row or {'status':'active','code':'','message':'','appeal_url':'','delete_at':0,
                   'checked_at':0,'next_check':0,'watch_until':0,'reactions_enabled':int(bool(account)),'failures':0,'revision':0,'view_failures':0,'reaction_failures':0}


def public_state(db):
    row=state(db)
    return {k:row[k] for k in ('status','code','message','appeal_url','delete_at','checked_at',
        'next_check','watch_until')} | {'reactions_enabled':bool(row['reactions_enabled']),'blocked':row['status']!='active',
        'can_resume':row['status']=='recovered','watch_enabled':row['watch_until']>now()}


def ensure_row(db):
    account=db.account()
    if not account:raise AccountAccessError('ACCOUNT_REQUIRED','Сначала подключите аккаунт.')
    db.execute('INSERT OR IGNORE INTO account_safety(account_id,reactions_enabled) VALUES(?,1)',(account['user_id'],))
    return account['user_id']


def require_active(db):
    if fleet_safety.held(db):
        raise AccountAccessError('FLEET_HELD',fleet_safety.MESSAGE)
    row=state(db)
    if row['status']!='active':
        error=AccountAccessError(row['code'] or 'ACCOUNT_REVIEW_REQUIRED',
            'Автоматические действия аккаунта остановлены. Откройте «Разморозка».',
            row['message'],appeal_url=row['appeal_url'],freeze_until=row['delete_at'])
        error.cached_restriction=True
        raise error


def protect(db, error, *, operation=''):
    if error.code not in BLOCK_CODES:return False
    if getattr(error,'cached_restriction',False):return True
    uid=ensure_row(db)
    status='frozen' if error.code=='ACCOUNT_FROZEN' else 'restricted'
    message=str(error)+' Все задания этого аккаунта остановлены.'
    with db.connect() as c:
        c.execute('BEGIN IMMEDIATE')
        before=c.execute('SELECT * FROM account_safety WHERE account_id=?',(uid,)).fetchone()
        if before['status']!=status or before['code']!=error.code:
            fleet_safety.restriction(c,error.code,operation,now())
        # A repeated generic RPC rejection must not erase an appeal deadline.
        previous=before['code']==error.code
        deadline=error.freeze_until or (before['delete_at'] if previous else 0)
        link=error.appeal_url or (before['appeal_url'] if previous else '')
        if hasattr(c,'slot') and previous and (deadline!=before['delete_at'] or link!=before['appeal_url']):
            c.execute('UPDATE fleet_guard SET revision=revision+1 WHERE id=1')
        c.execute('''UPDATE account_safety SET status=?,code=?,message=?,appeal_url=?,delete_at=?,
            reactions_enabled=0,revision=revision+1 WHERE account_id=?''',
            (status,error.code,message,link,deadline,uid))
        c.execute("UPDATE jobs SET status='paused',pause_reason='account',message=?,updated_at=? WHERE status IN ('queued','running','waiting')",(message,now()))
    return True


def effect_failed(db, exc, *, kind='view'):
    error=account_error(exc)
    if error.code=='FLEET_HELD' or protect(db,error):return
    if state(db)['status']!='active':return
    uid=ensure_row(db)
    column='reaction_failures' if kind=='reaction' else 'view_failures'
    db.execute(f'UPDATE account_safety SET failures=failures+1,{column}={column}+1 WHERE account_id=?',(uid,))
    if state(db)[column]>=3:
        protect(db,AccountAccessError('ACTION_UNCERTAIN',
            'Три действия одного типа подряд остались без подтверждения. Нужна проверка аккаунта в Telegram.'))


def effect_succeeded(db, *, kind='view'):
    account=db.account()
    column='reaction_failures' if kind=='reaction' else 'view_failures'
    if account:db.execute(f"UPDATE account_safety SET {column}=0 WHERE account_id=? AND {column}<>0 AND status='active'",(account['user_id'],))


def set_reactions(db, enabled):
    if enabled:require_active(db)
    uid=ensure_row(db)
    db.execute('UPDATE account_safety SET reactions_enabled=? WHERE account_id=?',(int(enabled),uid))
    return public_state(db)


def set_watch(db, enabled):
    uid=ensure_row(db)
    db.execute('UPDATE account_safety SET watch_until=?,next_check=?,revision=revision+1 WHERE account_id=?',
               (now()+WATCH_DURATION if enabled else 0,now(),uid))
    return public_state(db)


async def check_recovery(db, gateway, storage=None, *, automatic=False):
    uid=ensure_row(db)
    before=state(db)
    if automatic and (before['watch_until']<=now() or before['next_check']>now()):return public_state(db)
    if not automatic and before['checked_at'] and before['checked_at']+60>now():return public_state(db)
    if gateway.lock.locked():return public_state(db)
    async with gateway.lock:
        wait=db.one("SELECT value FROM runtime WHERE key='telegram_wait_until'")
        if wait and wait['value']>now():
            db.execute('UPDATE account_safety SET next_check=? WHERE account_id=?',(max(now()+CHECK_INTERVAL,wait['value']),uid))
            return public_state(db)
        before=state(db)
        db.execute('UPDATE account_safety SET checked_at=?,next_check=?,revision=revision+1 WHERE account_id=?',
                   (now(),now()+CHECK_INTERVAL,uid))
        revision=state(db)['revision']
        generation=getattr(storage,'restore_generation',0)
        if storage:await storage.flush()
        try:
            async with asyncio.timeout(20):await gateway.check_account_state()
        except Exception as exc:
            if isinstance(exc,SnapshotError):raise
            error=account_error(exc)
            if storage and (not storage.ready or generation!=storage.restore_generation):raise SnapshotError('Хранилище восстановлено во время проверки.')
            # A newer restriction/watch change wins over this late response.
            if state(db)['revision']!=revision:return public_state(db)
            if error.code in BLOCK_CODES:
                protect(db,error,operation='check')
                if error.code!='ACCOUNT_FROZEN':db.execute('UPDATE account_safety SET watch_until=0 WHERE account_id=?',(uid,))
            else:
                db.execute('UPDATE account_safety SET message=? WHERE account_id=?',
                           ('Статус не подтверждён. '+str(error),uid))
            if error.retry_after:
                deadline=record_flood_wait(db,error.retry_after)
                db.execute('UPDATE account_safety SET next_check=? WHERE account_id=?',(max(now()+CHECK_INTERVAL,deadline),uid))
        else:
            if storage and (not storage.ready or generation!=storage.restore_generation):raise SnapshotError('Хранилище восстановлено во время проверки.')
            if state(db)['revision']!=revision:return public_state(db)
            recoverable=before['code']!='SPAM_RESTRICTED'
            status=('recovered' if before['status']!='active' else 'active') if recoverable else 'restricted'
            message=('Telegram не сообщает о заморозке. Задания остаются на паузе до вашего продолжения.'
                     if status=='recovered' else 'Заморозка не обнаружена.' if status=='active' else
                     'Проверка чтения не подтверждает снятие спам-ограничения. Проверьте официальный Telegram и @SpamBot.')
            db.execute("UPDATE account_safety SET status=?,message=?,watch_until=0,appeal_url='',delete_at=0 WHERE account_id=? AND revision=?",
                       (status,message,uid,revision))
        if storage:await storage.flush()
    return public_state(db)


def resume_recovered(db):
    uid=ensure_row(db)
    with db.connect() as c:
        c.execute('BEGIN IMMEDIATE')
        row=c.execute('SELECT status FROM account_safety WHERE account_id=?',(uid,)).fetchone()
        if row['status']!='recovered':raise AccountAccessError('RECOVERY_NOT_CONFIRMED','Сначала подтвердите снятие заморозки кнопкой проверки.')
        wait=c.execute("SELECT value FROM runtime WHERE key='telegram_wait_until'").fetchone()
        deadline=max(now(),wait['value'] if wait else 0)
        c.execute("UPDATE account_safety SET status='active',code='',message='',appeal_url='',delete_at=0,reactions_enabled=0,watch_until=0,failures=0,view_failures=0,reaction_failures=0,revision=revision+1 WHERE account_id=?",(uid,))
        c.execute("UPDATE jobs SET status=?,pause_reason='',next_run=?,message='Продолжено после проверки без автореакций.',updated_at=? WHERE status='paused' AND pause_reason='account'",
                  ('waiting' if deadline>now() else 'queued',deadline,now()))
    return public_state(db)
