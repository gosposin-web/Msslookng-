"""Account-local daily work windows. Missing settings preserve 24/7 operation.

UTC minute segments handle repeated and skipped local times without inventing
nonexistent wall-clock boundaries. The bounded cache contains no user identities.
"""
import json
import re
from contextvars import ContextVar
from datetime import datetime, timezone
from functools import lru_cache
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from . import db as clock

DEFAULT_ZONE = 'Europe/Moscow'
MAX_WINDOWS = 8
KEY = 'work_schedule'


def normalize(value):
    if not isinstance(value, dict) or set(value) != {'mode', 'timezone', 'intervals'}:
        raise ValueError('Укажите режим, часовой пояс и интервалы.')
    if value['mode'] not in ('always', 'intervals'):
        raise ValueError('Выберите круглосуточную работу или интервалы.')
    zone = value['timezone']
    if not isinstance(zone, str) or len(zone) > 64:
        raise ValueError('Выберите часовой пояс.')
    try: ZoneInfo(zone)
    except (ValueError, ZoneInfoNotFoundError):
        raise ValueError('Неизвестный часовой пояс.') from None
    windows = value['intervals']
    if not isinstance(windows, list) or len(windows) > MAX_WINDOWS:
        raise ValueError(f'Можно задать до {MAX_WINDOWS} интервалов.')
    cleaned = []
    for window in windows:
        if not isinstance(window, dict) or set(window) != {'start', 'end'}:
            raise ValueError('Нужны начало и конец каждого интервала.')
        if any(not isinstance(v, str) or not re.fullmatch(r'(?:[01]\d|2[0-3]):[0-5]\d', v)
               for v in window.values()):
            raise ValueError('Время указывается в формате ЧЧ:ММ.')
        if window['start'] == window['end']:
            raise ValueError('Начало и конец совпадают. Для полных суток выберите круглосуточный режим.')
        if window not in cleaned: cleaned.append(dict(window))
    if value['mode'] == 'intervals' and not cleaned:
        raise ValueError('Добавьте хотя бы один рабочий интервал.')
    return {'mode': value['mode'], 'timezone': zone,
            'intervals': sorted(cleaned, key=lambda w: (w['start'], w['end'])) if value['mode'] == 'intervals' else []}


def settings(db, connection=None):
    sql = 'SELECT value FROM runtime WHERE key=?'
    row = connection.execute(sql, (KEY,)).fetchone() if connection else db.one(sql, (KEY,))
    if not row: return {'mode': 'always', 'timezone': DEFAULT_ZONE, 'intervals': []}
    try: return normalize(json.loads(row['value']))
    except (TypeError, ValueError):
        # Corrupted saved data must never silently enable round-the-clock work.
        return {'mode': 'intervals', 'timezone': DEFAULT_ZONE, 'intervals': [], 'invalid': True}


def minute(text):
    hour, part = map(int, text.split(':'))
    return hour * 60 + part


@lru_cache(maxsize=128)
def segments(zone_name, windows, utc_day):
    zone = ZoneInfo(zone_name)
    start = utc_day * 86400
    result = []
    for stamp in range(start, start + 86400, 60):
        local = datetime.fromtimestamp(stamp, timezone.utc).astimezone(zone)
        wall = local.hour * 60 + local.minute
        allowed = any(a <= wall < b if a < b else wall >= a or wall < b for a, b in windows)
        if allowed:
            if result and result[-1][1] == stamp: result[-1][1] = stamp + 60
            else: result.append([stamp, stamp + 60])
    return tuple(tuple(r) for r in result)


def state(db, *, at=None, connection=None):
    conf = settings(db, connection)
    stamp = clock.now() if at is None else int(at)
    result = {'settings': conf, 'allowed': False, 'next_open_at': 0, 'closes_at': 0,
              'invalid': bool(conf.get('invalid'))}
    if result['invalid']: return result
    if conf['mode'] == 'always': return result | {'allowed': True}
    windows = tuple((minute(w['start']), minute(w['end'])) for w in conf['intervals'])
    merged = []
    for day in range(stamp // 86400, stamp // 86400 + 4):
        for begin, end in segments(conf['timezone'], windows, day):
            if merged and merged[-1][1] == begin: merged[-1][1] = end
            else: merged.append([begin, end])
    for begin, end in merged:
        if begin <= stamp < end:
            # Full coverage across the search horizon has no closing boundary.
            boundary = 0 if end == (stamp // 86400 + 4) * 86400 else end
            return result | {'allowed': True, 'closes_at': boundary}
        if begin > stamp: return result | {'next_open_at': begin}
    return result


class WorkWindowClosed(Exception):
    pass


class JobsPaused(WorkWindowClosed):
    """Reuse the pre-send cleanup for an interruption before a job RPC."""


IN_JOB = ContextVar('in_scheduled_job', default=False)


def require_jobs_enabled(db):
    if getattr(db, 'slot', None) and db.one('SELECT jobs_paused FROM fleet_guard WHERE id=1')['jobs_paused']:
        raise JobsPaused('Все задания на паузе.')


def require_open(db):
    require_jobs_enabled(db)
    if not state(db)['allowed']:
        raise WorkWindowClosed('Вне рабочего времени аккаунта. Продолжим в следующем интервале.')


def defer_job(db, job_id):
    current = state(db)
    deadline = current['next_open_at'] or clock.now() + 60
    db.execute("""UPDATE jobs SET status='waiting',pause_reason='work_schedule',
        next_run=MAX(next_run,?),message=?,updated_at=? WHERE id=? AND status='running'""",
        (deadline, 'Вне рабочего времени аккаунта. Продолжим автоматически в следующем интервале.',
         clock.now(), job_id))


def save(db, value):
    conf = normalize(value)
    with db.connect() as c:
        c.execute('BEGIN IMMEDIATE')
        c.execute('INSERT INTO runtime VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value',
                  (KEY, json.dumps(conf)))
        current = state(db, connection=c)
        wait = c.execute("SELECT value FROM runtime WHERE key='telegram_wait_until'").fetchone()
        deadline = max(clock.now(), current['next_open_at'], wait['value'] if wait else 0)
        c.execute("""UPDATE jobs SET next_run=?,updated_at=? WHERE status='waiting'
            AND pause_reason='work_schedule'""", (deadline, clock.now()))
    return state(db)
