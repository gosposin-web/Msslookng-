"""Account-local read budgets and short-lived story checks, never effect ACKs."""
import json
from contextvars import ContextVar

from . import db as _clock

DEFAULT_SETTINGS = {'hour_limit': 300, 'day_limit': 1500, 'cache_seconds': 120}
BOUNDS = {'hour_limit': (1, 3000), 'day_limit': (1, 10000), 'cache_seconds': (0, 600)}
CACHE_LIMIT = 2000
RPC_GUARD = ContextVar('zavod_discovery_rpc_guard', default=None)


def now():
    return _clock.now()


class DiscoveryLimited(Exception):
    def __init__(self, deadline, message=None):
        self.deadline = deadline
        super().__init__(message or 'Исчерпан бюджет поисковых запросов аккаунта. Продолжим автоматически после ожидания.')


class DiscoveryStopped(Exception):
    pass


def settings(db):
    stored = {r['key']: r['value'] for r in db.all(
        "SELECT key,value FROM runtime WHERE key LIKE 'discovery_%'")}
    return {k: stored.get('discovery_' + k) if type(stored.get('discovery_' + k)) is int
            and lo <= stored['discovery_' + k] <= hi else DEFAULT_SETTINGS[k]
            for k, (lo, hi) in BOUNDS.items()}


def _budget(c, account_id, conf, stamp, cost=1):
    # Whole minute buckets make expiration conservative by at most 59 seconds.
    rows = c.execute('SELECT minute,attempts FROM discovery_usage WHERE account_id=? AND minute+60>? ORDER BY minute',
                     (account_id, stamp - 86400)).fetchall()
    result = {'settings': conf, 'bucket_seconds': 60}
    deadlines = []
    for name, window in [('hour', 3600), ('day', 86400)]:
        relevant = [r for r in rows if r['minute'] + 60 > stamp - window]
        used = sum(r['attempts'] for r in relevant)
        limit = conf[name + '_limit']
        result.update({name + '_used': used, name + '_remaining': max(0, limit - used)})
        if used + cost > limit:
            excess = used + cost - limit
            for r in relevant:
                excess -= r['attempts']
                if excess <= 0:
                    deadlines.append(r['minute'] + 60 + window)
                    break
            else:
                deadlines.append(stamp + window)
    result['next_available_at'] = max(deadlines, default=0)
    result['available'] = not deadlines
    return result


def state(db):
    account = db.account()
    with db.connect() as c:
        return _budget(c, account['user_id'] if account else '', settings(db), now())


def save_settings(db, values):
    if set(values) != set(BOUNDS) or any(type(values[k]) is not int or not lo <= values[k] <= hi
                                        for k, (lo, hi) in BOUNDS.items()):
        raise ValueError('Некорректные лимиты поиска или время кэша.')
    if values['hour_limit'] > values['day_limit']:
        raise ValueError('Часовой бюджет не может превышать суточный.')
    with db.connect() as c:
        for key, value in values.items():
            c.execute('INSERT INTO runtime VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value',
                      ('discovery_' + key, value))
        if not values['cache_seconds']:
            c.execute('DELETE FROM discovery_cache')
        # Re-evaluate the new budget, but do not clear any manual/server pause.
        c.execute("UPDATE jobs SET next_run=?,updated_at=? WHERE hidden=0 AND status='waiting' AND pause_reason='discovery_budget'",
                  (now(), now()))
    return state(db)


def reserve(db, job_id, cost=1):
    conf = settings(db); stamp = now()
    if cost>min(conf['hour_limit'],conf['day_limit']):
        raise DiscoveryLimited(0,'Пакет поисковых запросов больше настроенного бюджета. Увеличьте бюджет поиска или обратитесь к разработчику.')
    account = db.account()
    if not account:
        raise DiscoveryStopped()
    with db.connect() as c:
        c.execute('BEGIN IMMEDIATE')
        if not c.execute("SELECT 1 FROM jobs WHERE id=? AND hidden=0 AND status='running'", (job_id,)).fetchone():
            raise DiscoveryStopped()
        budget = _budget(c, account['user_id'], conf, stamp, cost)
        if not budget['available']:
            raise DiscoveryLimited(budget['next_available_at'])
        minute = stamp // 60 * 60
        c.execute('DELETE FROM discovery_usage WHERE minute+60<=?', (stamp - 86400,))
        c.execute('INSERT INTO discovery_usage(account_id,minute,attempts) VALUES(?,?,?) '
                  'ON CONFLICT(account_id,minute) DO UPDATE SET attempts=attempts+excluded.attempts',
                  (account['user_id'], minute, cost))
        c.execute('UPDATE jobs SET query_count=query_count+? WHERE id=?', (cost, job_id))
    return (account['user_id'], minute, cost, job_id)


def release(db, token):
    account_id, minute, cost, job_id = token
    with db.connect() as c:
        c.execute('UPDATE discovery_usage SET attempts=MAX(0,attempts-?) WHERE account_id=? AND minute=?',
                  (cost, account_id, minute))
        c.execute('UPDATE jobs SET query_count=MAX(0,query_count-?) WHERE id=?', (cost, job_id))


def cache_get(db, user_id, *, full=False):
    return cache_get_many(db,[user_id],full=full).get(user_id)


def cache_get_many(db, user_ids, *, full=False):
    ttl = settings(db)['cache_seconds']
    account = db.account()
    if not ttl or not account or not user_ids:
        return {}
    rows=db.all('SELECT * FROM discovery_cache WHERE account_id=? AND user_id IN ('+
                ','.join('?' for _ in user_ids)+')',(account['user_id'],*user_ids))
    return {row['user_id']:value for row in rows if (value:=_cache_value(row,ttl,full)) is not None}


def _cache_value(row,ttl,full):
    if not row or row['expires_at'] <= now() or row['checked_at'] + ttl <= now():
        return None
    if row['stories'] is None:
        return [] if full else False
    # Positive summaries can skip a repeated candidate query, but an actual
    # view still gets a fresh full read (privacy and sent reactions can change).
    if row['positive'] and row['checked_at'] + min(30, ttl) <= now():
        return None
    try:
        stories = json.loads(row['stories'])
        if not isinstance(stories,list) or any(not isinstance(s,dict) or type(s.get('id')) is not int
                or type(s.get('expires')) is not int for s in stories):return None
    except (ValueError,TypeError):return None
    if row['positive'] and any(s['expires'] <= now() for s in stories):
        return None
    if row['positive'] and full:
        return None
    return stories if full else bool(stories)


def cache_negatives(db,user_ids):
    ttl=settings(db)['cache_seconds'];account=db.account();stamp=now()
    if not ttl or not account or not user_ids:return
    with db.connect() as c:
        c.executemany('INSERT INTO discovery_cache(account_id,user_id,stories,positive,checked_at,expires_at) '
                      'VALUES(?,?,NULL,0,?,?) ON CONFLICT(account_id,user_id) DO UPDATE SET '
                      'stories=NULL,positive=0,checked_at=excluded.checked_at,expires_at=excluded.expires_at',
                      [(account['user_id'],uid,stamp,stamp+ttl) for uid in user_ids])
        _trim_cache(c,stamp)


def _trim_cache(c,stamp):
    c.execute('DELETE FROM discovery_cache WHERE expires_at<=?',(stamp,))
    c.execute('DELETE FROM discovery_cache WHERE rowid NOT IN '
              '(SELECT rowid FROM discovery_cache ORDER BY checked_at DESC,rowid DESC LIMIT ?)',(CACHE_LIMIT,))


def cache_put(db, user_id, stories=None, *, negative=False):
    conf = settings(db); ttl = conf['cache_seconds']; account = db.account(); stamp = now()
    if not ttl or not account:
        return
    # Only validated full reads and confirmed negative summaries are cached.
    if stories is None and not negative:
        return
    positive = bool(stories)
    expires = stamp + (min(30, ttl) if positive else ttl)
    if positive:
        expires = min(expires, min(s['expires'] for s in stories))
    with db.connect() as c:
        c.execute('INSERT INTO discovery_cache(account_id,user_id,stories,positive,checked_at,expires_at) VALUES(?,?,?,?,?,?) '
                  'ON CONFLICT(account_id,user_id) DO UPDATE SET stories=excluded.stories,positive=excluded.positive,'
                  'checked_at=excluded.checked_at,expires_at=excluded.expires_at',
                  (account['user_id'], user_id, json.dumps(stories) if stories is not None else None,
                   int(positive), stamp, expires))
        _trim_cache(c,stamp)


async def before_rpc(request):
    guard = RPC_GUARD.get()
    if guard is not None:
        cost=len(request) if isinstance(request,(list,tuple)) else 1
        if cost:await guard(cost)
