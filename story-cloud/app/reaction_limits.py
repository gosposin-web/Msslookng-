"""Account-wide reaction pacing and one attempted reaction per author per day.

These are application controls, not Telegram-approved safety thresholds. Unknown
effects consume the same allowance as confirmed effects. No deadline returned by
Telegram is shortened by settings, a restart, or gradual recovery.
"""
import uuid

from . import db as _clock
from .policy import WINDOW_SECONDS

DEFAULT_SETTINGS={'minute_limit':1,'hour_limit':7,'interval_seconds':10}
SETTING_BOUNDS={'minute_limit':(1,30),'hour_limit':(1,777),'interval_seconds':(1,300)}
RECOVERY_STEP=900


def now():
    return _clock.now()


def settings(db):
    values={}
    keys=['reaction_pacing_'+key for key in SETTING_BOUNDS]
    stored={r['key']:r['value'] for r in db.all('SELECT key,value FROM runtime WHERE key IN (?,?,?)',keys)}
    for key,(low,high) in SETTING_BOUNDS.items():
        value=stored.get('reaction_pacing_'+key)
        values[key]=value if type(value) is int and low<=value<=high else DEFAULT_SETTINGS[key]
    return values


def save_settings(db,values):
    if set(values)!=set(SETTING_BOUNDS):raise ValueError('Нужны три параметра темпа реакций.')
    for key,(low,high) in SETTING_BOUNDS.items():
        if type(values[key]) is not int or not low<=values[key]<=high:
            raise ValueError('Некорректные параметры темпа реакций.')
    with db.connect() as c:
        for key,value in values.items():
            c.execute('INSERT INTO runtime VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value',
                      ('reaction_pacing_'+key,value))
        wait=c.execute("SELECT value FROM runtime WHERE key='telegram_wait_until'").fetchone()
        deadline=max(now(),wait['value'] if wait else 0)
        c.execute("UPDATE jobs SET next_run=?,updated_at=? WHERE status='waiting' AND pause_reason='reaction_rate'",
                  (deadline,now()))
    return pacing_budget(db)


def require_no_flood_wait(db):
    """Recheck the stored deadline inside the account lock and at RPC dispatch."""
    row=db.one("SELECT value FROM runtime WHERE key='telegram_wait_until'")
    remaining=row['value']-now() if row else 0
    if remaining>0:
        from .account_access import rate_limit_error
        error=rate_limit_error(remaining)
        error.cached_restriction=True
        raise error


def record_flood_wait(db,seconds,*,operation=''):
    """Deduplicate the same rejection flowing through several error handlers."""
    stamp=now();seconds=max(1,int(seconds));deadline=stamp+seconds
    with db.connect() as c:
        c.execute('BEGIN IMMEDIATE')
        old=c.execute("SELECT value FROM runtime WHERE key='telegram_wait_until'").fetchone()
        old_deadline=old['value'] if old else 0
        deadline=max(deadline,old_deadline)
        rows={r['key']:r['value'] for r in c.execute("SELECT key,value FROM runtime WHERE key IN ('reaction_flood_level','reaction_flood_last_at')")}
        if old_deadline<=stamp:
            if hasattr(c,'slot'):
                from .fleet_safety import restriction
                restriction(c,'FLOOD_WAIT',operation,stamp)
            level=min(3,rows.get('reaction_flood_level',0)+1) if rows.get('reaction_flood_last_at',0)>stamp-WINDOW_SECONDS else 1
            for key,value in [('reaction_flood_level',level),('reaction_flood_last_at',stamp)]:
                c.execute('INSERT INTO runtime VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value',(key,value))
        for key,value in [('telegram_wait_until',deadline),('reaction_recovery_started',deadline)]:
            c.execute('INSERT INTO runtime VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=MAX(value,excluded.value)',(key,value))
    return deadline


def attempt_timestamps(db,account_id,since):
    """Use each durable attempt, with a no-double-count fallback for old ledgers."""
    rows=db.all('''SELECT created_at stamp FROM reaction_send_attempts WHERE account_id=? AND created_at>?
        UNION ALL
        SELECT r.updated_at stamp FROM reaction_tasks r WHERE r.account_id=? AND r.updated_at>?
        AND r.status IN ('done','sending','uncertain','rejected')
        AND NOT EXISTS(SELECT 1 FROM reaction_send_attempts a WHERE a.account_id=r.account_id
            AND a.user_id=r.user_id AND a.story_id=r.story_id)
        ORDER BY stamp''',(account_id,since,account_id,since))
    return [row['stamp'] for row in rows]


def reserve_attempt(db,task):
    token=uuid.uuid4().hex;stamp=now()
    with db.connect() as c:
        c.execute('BEGIN IMMEDIATE')
        if not c.execute("SELECT 1 FROM jobs WHERE id=? AND status='running'",(task['job_id'],)).fetchone():return None
        result=c.execute("UPDATE reaction_tasks SET status='sending',updated_at=? WHERE account_id=? AND user_id=? AND story_id=? AND status='pending'",
                         (stamp,task['account_id'],task['user_id'],task['story_id']))
        if result.rowcount!=1:return None
        c.execute('DELETE FROM reaction_send_attempts WHERE account_id=? AND created_at<=?',(task['account_id'],stamp-WINDOW_SECONDS))
        c.execute('INSERT INTO reaction_send_attempts VALUES(?,?,?,?,?,?)',
                  (token,task['account_id'],task['user_id'],task['story_id'],task['job_id'],stamp))
    return token


def pacing_budget(db):
    conf=settings(db);stamp=now();account=db.account()
    timestamps=attempt_timestamps(db,account['user_id'],stamp-3600) if account else []
    minute=[t for t in timestamps if t>stamp-60]
    values={r['key']:r['value'] for r in db.all("SELECT key,value FROM runtime WHERE key IN ('reaction_flood_level','reaction_recovery_started','telegram_wait_until')")}
    start=values.get('reaction_recovery_started',0);level=min(3,max(0,values.get('reaction_flood_level',0)))
    remaining=max(0,level-max(0,stamp-start)//RECOVERY_STEP) if start else 0
    multiplier=2**remaining;interval=conf['interval_seconds']*multiplier
    candidates=[]
    if len(minute)>=conf['minute_limit']:candidates.append((minute[-conf['minute_limit']]+61,'minute'))
    if len(timestamps)>=conf['hour_limit']:candidates.append((timestamps[-conf['hour_limit']]+3601,'hour'))
    if timestamps and timestamps[-1]+interval>stamp:
        interval_deadline=timestamps[-1]+interval
        for phase in range(1,level+1):
            at=start+phase*RECOVERY_STEP
            if start and at>stamp:
                interval_deadline=min(interval_deadline,max(at,timestamps[-1]+conf['interval_seconds']*2**(level-phase)))
        candidates.append((interval_deadline,'interval'))
    if values.get('telegram_wait_until',0)>stamp:candidates.append((values['telegram_wait_until'],'telegram'))
    deadline,reason=max(candidates,default=(0,''))
    daily=db.reaction_budget(account['user_id']) if account else {'used':0,'limit':777,'remaining':777,'next_available_at':0}
    return {'settings':conf,'minute_used':len(minute),'hour_used':len(timestamps),
        'day_used':daily['used'],'day_limit':daily['limit'],'day_remaining':daily['remaining'],
        'day_next_available_at':daily['next_available_at'] if not daily['remaining'] else 0,
        'minute_remaining':max(0,conf['minute_limit']-len(minute)),
        'hour_remaining':max(0,conf['hour_limit']-len(timestamps)),
        'effective_interval':interval,'adaptive_multiplier':multiplier,
        'adaptive_until':start+level*RECOVERY_STEP if remaining else 0,
        'next_available_at':deadline,'reason':reason,'available':not deadline,
        'author_window_seconds':WINDOW_SECONDS}


def author_used(db,account_id,user_id,*,include_pending=False,exclude_story_id=None,connection=None):
    stamp=now()
    statuses="'done','sending','uncertain','rejected'"+(" ,'pending'" if include_pending else '')
    sql=f'''SELECT story_id,status,updated_at FROM reaction_tasks WHERE account_id=? AND user_id=?
        AND status IN ({statuses}) AND updated_at>? AND (status<>'pending' OR expires>?)'''
    args=[account_id,user_id,stamp-WINDOW_SECONDS,stamp]
    if exclude_story_id is not None:sql+=' AND story_id<>?';args.append(exclude_story_id)
    sql+=' ORDER BY updated_at DESC LIMIT 1'
    row=connection.execute(sql,args).fetchone() if connection else db.one(sql,args)
    return bool(row)


def wait_message(budget):
    reason={'minute':'Минутный лимит реакций аккаунта.', 'hour':'Часовой лимит реакций аккаунта.',
            'interval':'Выдерживаем интервал между реакциями.', 'telegram':'Действует обязательная пауза Telegram.'}.get(budget['reason'],'Ожидание темпа реакций.')
    return reason+' Очередь продолжится автоматически.'
