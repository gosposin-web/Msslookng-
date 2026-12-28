"""Read-only Moscow calendar-day snapshots and lifetime task statistics.

All account namespaces share one SQLite file. One read transaction keeps each
dashboard internally consistent without contacting Telegram or changing queues.
"""
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from . import db as clock
from .accounts import scoped_sql, existing_slots
from .account_safety import state as safety_state
from .discovery import settings as discovery_settings, _budget as discovery_budget
from .policy import VIEW_LIMIT_24H, REACTION_LIMIT_24H, WINDOW_SECONDS
from .reaction_limits import attempt_timestamps, settings as reaction_settings
from .source_store import SourceStoreError
from .task_reports import REACTION_REASONS, reaction_stats
from .work_schedule import state as schedule_state

STATES = ('queued', 'running', 'waiting', 'paused', 'done', 'failed', 'cancelled')
STORY_JOBS = "'view','masslook','scan','people_import'"
TASK_NAMES = {'view': 'Просмотр аудитории', 'masslook': 'Масслукинг',
              'scan': 'Проверка чата', 'people_import': 'Проверка списка пользователей'}
REPORT_TIMEZONE = 'Europe/Moscow'


def report_window(stamp):
    zone = ZoneInfo(REPORT_TIMEZONE)
    day = datetime.fromtimestamp(stamp, zone).date()
    start = int(datetime.combine(day, time.min, zone).timestamp())
    end = int(datetime.combine(day+timedelta(days=1), time.min, zone).timestamp())
    return start, end


class Reader:
    def __init__(self, connection, slot):
        self.connection, self.slot = connection, slot

    def execute(self, sql, params=()):
        return self.connection.execute(scoped_sql(sql, self.slot), params)

    def all(self, sql, params=()):
        return [dict(row) for row in self.execute(sql, params).fetchall()]

    def one(self, sql, params=()):
        row = self.execute(sql, params).fetchone()
        return dict(row) if row else None

    def account(self):
        return self.one('''SELECT a.user_id,a.name,a.username,a.created_at,COALESCE(p.phone,'') phone
            FROM account a LEFT JOIN account_profile p ON p.id=a.id WHERE a.id=1''')


def _counts(rows, key='status'):
    result = dict.fromkeys(STATES, 0)
    for row in rows:
        if row[key] in result:
            result[row[key]] += row.get('n', 1)
    return result


def _card_counts(db):
    return _counts(db.all('''WITH totals AS (
        SELECT m.task_id,SUM(j.status='running') running,SUM(j.status='queued') queued,
        SUM(j.status='paused') paused FROM masslook_task_jobs m JOIN jobs j ON j.id=m.job_id GROUP BY m.task_id
        ), current AS (
        SELECT m.task_id,j.status,ROW_NUMBER() OVER(PARTITION BY m.task_id ORDER BY
        CASE j.status WHEN 'running' THEN 0 WHEN 'waiting' THEN 1 WHEN 'queued' THEN 2 WHEN 'paused' THEN 3 ELSE 4 END,m.position) rank
        FROM masslook_task_jobs m JOIN jobs j ON j.id=m.job_id), cards AS (
        SELECT CASE WHEN t.status IN ('paused','cancelled') THEN t.status WHEN a.running>0 THEN 'running'
        WHEN r.status='waiting' THEN 'waiting' WHEN a.queued>0 THEN 'queued'
        WHEN a.paused>0 THEN 'paused' ELSE 'done' END status
        FROM masslook_tasks t LEFT JOIN totals a ON a.task_id=t.id
        LEFT JOIN current r ON r.task_id=t.id AND r.rank=1 WHERE t.hidden=0
        UNION ALL SELECT j.status FROM jobs j WHERE j.hidden=0
        AND NOT EXISTS(SELECT 1 FROM masslook_task_jobs m WHERE m.job_id=j.id))
        SELECT status,COUNT(*) n FROM cards GROUP BY status'''))


def _allowance(timestamps, limit, stamp):
    used = len(timestamps)
    return {'used': used, 'limit': limit, 'remaining': max(0, limit - used),
            'next_available_at': timestamps[used-limit] + WINDOW_SECONDS + 1 if used >= limit else 0}


def _account(db, account, stamp):
    cutoff = stamp - WINDOW_SECONDS; uid = account['user_id']
    day_start, day_end = report_window(stamp)
    ledger = db.all('''SELECT viewed_at stamp,user_id,1 confirmed FROM views WHERE account_id=? AND viewed_at>?
        UNION ALL SELECT a.created_at stamp,a.user_id,0 confirmed FROM view_attempts a
        WHERE a.account_id=? AND a.created_at>? AND NOT EXISTS(SELECT 1 FROM views v
        WHERE v.account_id=a.account_id AND v.user_id=a.user_id AND v.story_id=a.story_id AND v.viewed_at>?)
        ORDER BY stamp''', (uid, cutoff, uid, cutoff, cutoff))
    confirmed = [r for r in ledger if r['confirmed'] and day_start <= r['stamp'] <= stamp]
    unknown = [r for r in ledger if not r['confirmed'] and day_start <= r['stamp'] <= stamp]
    reactions = db.all("SELECT updated_at stamp,status FROM reaction_tasks WHERE account_id=? AND updated_at>? "
                       "AND status IN ('done','sending','uncertain')", (uid, cutoff))
    sent = [r for r in reactions if r['status'] == 'done' and day_start <= r['stamp'] <= stamp]
    reaction_unknown = sum(r['status'] != 'done' and day_start <= r['stamp'] <= stamp for r in reactions)
    series = [{'start': day_start + hour*3600, 'end': day_start + (hour+1)*3600, 'views': 0, 'reactions': 0}
              for hour in range(24)]
    for rows, key in [(confirmed, 'views'), (sent, 'reactions')]:
        for row in rows:
            series[min(23, max(0, (row['stamp']-day_start)//3600))][key] += 1
    authors = {r['user_id'] for r in confirmed}
    safety = safety_state(db); counts = _card_counts(db)
    waits = db.all('''SELECT pause_reason,MIN(CASE WHEN next_run>? THEN next_run END) next_run,
        COUNT(*) steps FROM jobs WHERE hidden=0 AND status IN ('waiting','paused')
        GROUP BY pause_reason ORDER BY steps DESC,pause_reason LIMIT 8''', (stamp,))
    cooldown = db.one("SELECT value FROM runtime WHERE key='telegram_wait_until'")
    schedule = schedule_state(db, at=stamp, connection=db)
    # Only reporting resets at midnight. Safety budgets retain their rolling 24h ledger.
    budget = _allowance([r['stamp'] for r in ledger], VIEW_LIMIT_24H, stamp)
    budget.update(confirmed=sum(r['confirmed'] for r in ledger), unconfirmed=sum(not r['confirmed'] for r in ledger))
    attempts = attempt_timestamps(db, uid, cutoff)
    pacing = reaction_settings(db)
    status = ('restricted' if safety['status'] != 'active' else
              'waiting' if cooldown and cooldown['value']>stamp and (counts['queued'] or counts['running']) else
              'running' if counts['running'] else
              'waiting' if (counts['queued'] or counts['waiting']) and
              (not schedule['allowed'] or (cooldown and cooldown['value']>stamp) or (counts['waiting'] and not counts['queued'])) else
              'queued' if counts['queued'] else 'paused' if counts['paused'] else 'idle')
    return {'slot': db.slot, 'account': account, 'status': status,
            'stats': {'views': len(confirmed), 'authors': len(authors), 'reactions': len(sent),
                      'unconfirmed_stories': len(unknown), 'unconfirmed_reactions': reaction_unknown},
            'tasks': counts, 'view_budget': budget,
            'reaction_budget': _allowance(attempts, REACTION_LIMIT_24H, stamp),
            'reaction_pacing': {'settings': pacing,
                                'minute_used': sum(t>stamp-60 for t in attempts),
                                'hour_used': sum(t>stamp-3600 for t in attempts)},
            'discovery': discovery_budget(db, uid, discovery_settings(db), stamp),
            'safety': {'blocked': safety['status'] != 'active', 'status': safety['status'],
                       'code': safety['code'], 'message': safety['message'],
                       'reactions_enabled': bool(safety['reactions_enabled'])},
            'schedule': {'allowed': schedule['allowed'], 'next_open_at': schedule['next_open_at'],
                         'timezone': schedule['settings']['timezone']},
            'cooldown_until': max(0, cooldown['value'] if cooldown else 0), 'waits': waits,
            'future_records': sum(r['stamp']>stamp for r in ledger) + sum(r['stamp']>stamp for r in reactions),
            '_authors': authors, '_series': series}


def dashboard(hub, active_slot, *, scope='all'):
    if scope not in ('all', 'account'):
        raise ValueError('Выберите все аккаунты или текущий аккаунт.')
    stamp = clock.now(); accounts = []; authors = set()
    day_start, day_end = report_window(stamp)
    totals = dict.fromkeys(('views', 'authors', 'reactions', 'unconfirmed_stories', 'unconfirmed_reactions'), 0)
    counts = dict.fromkeys(STATES, 0)
    series = [{'start': day_start+i*3600, 'end': day_start+(i+1)*3600,
               'views': 0, 'reactions': 0} for i in range(24)]
    with hub.databases[1].connect() as c:
        c.execute('BEGIN')
        for slot in existing_slots(c):
            if scope == 'account' and slot != active_slot: continue
            reader = Reader(c, slot); account = reader.account()
            if not account: continue
            row = _account(reader, account, stamp)
            authors.update(row.pop('_authors'))
            for target, source in zip(series, row.pop('_series')):
                target['views'] += source['views']; target['reactions'] += source['reactions']
            for key in totals:
                if key != 'authors': totals[key] += row['stats'][key]
            for key in counts: counts[key] += row['tasks'][key]
            accounts.append(row)
    totals['authors'] = len(authors)
    return {'version': 2, 'scope': scope, 'active_account': active_slot, 'as_of': stamp,
            'period': 'day', 'timezone': REPORT_TIMEZONE, 'reset_at': day_end,
            'window_start': day_start, 'window_end': day_end, 'window_seconds': day_end-day_start,
            'accounts': accounts, 'totals': totals, 'tasks': counts, 'series': series,
            'future_records': sum(a['future_records'] for a in accounts)}


def task_options(db, *, offset=0, search='', limit=50):
    if type(offset) is not int or not 0 <= offset <= 2147483647 or len(search)>80 or not 1 <= limit <= 50:
        raise ValueError('Некорректные параметры списка заданий.')
    query = '''WITH choices AS (
        SELECT id,'task' kind,name,filename,status,created_at FROM masslook_tasks WHERE hidden=0
        UNION ALL SELECT j.id,'job' kind,CASE j.kind WHEN 'view' THEN 'Просмотр аудитории'
        WHEN 'scan' THEN 'Проверка чата' WHEN 'people_import' THEN 'Список пользователей' ELSE 'Масслукинг' END name,
        '' filename,j.status,j.created_at FROM jobs j WHERE j.hidden=0 AND j.kind IN (''' + STORY_JOBS + ''')
        AND NOT EXISTS(SELECT 1 FROM masslook_task_jobs m WHERE m.job_id=j.id))
    '''
    term = '%' + search.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_') + '%'
    where = " WHERE name LIKE ? ESCAPE '\\' OR filename LIKE ? ESCAPE '\\'"
    total = db.one(query + 'SELECT COUNT(*) n FROM choices' + where, (term, term))['n']
    rows = db.all(query + 'SELECT * FROM choices' + where + ' ORDER BY created_at DESC,kind,id LIMIT ? OFFSET ?',
                  (term, term, limit, offset))
    return {'tasks': rows, 'total': total, 'offset': offset, 'limit': limit, 'search': search}


def task_dashboard(db, kind, identifier):
    if kind not in ('task', 'job'):
        raise SourceStoreError('Выберите задание.', 422)
    if kind == 'task':
        row = db.one('SELECT id,name,filename,status,created_at FROM masslook_tasks WHERE id=? AND hidden=0', (identifier,))
        clause = 'id IN (SELECT job_id FROM masslook_task_jobs WHERE task_id=?)'
    else:
        row = db.one('SELECT id,kind,status,created_at FROM jobs WHERE id=? AND hidden=0 AND kind IN (' + STORY_JOBS + ')', (identifier,))
        if row and db.one('SELECT 1 FROM masslook_task_jobs WHERE job_id=?', (identifier,)):
            raise SourceStoreError('Выберите файловое задание целиком.', 409)
        clause = 'id=?'
    if not row:
        raise SourceStoreError('Задание не найдено.', 404)
    if kind == 'job': row['name'] = TASK_NAMES.get(row['kind'], 'Задание')
    jobs = db.all('SELECT status,pause_reason,message,next_run,collected,checked,found,viewed,viewed_users,unconfirmed,reacted,'
                  'query_count,cache_hits,work_ms,metrics_started_at,metrics_base_checked,report_failed,reaction_stats '
                  'FROM jobs WHERE ' + clause, (identifier,))
    fields = ('collected', 'checked', 'found', 'viewed', 'viewed_users', 'unconfirmed', 'reacted', 'query_count', 'cache_hits', 'work_ms')
    totals = {key: sum(j[key] for j in jobs) for key in fields}
    totals['tracked_steps'] = sum(bool(j['metrics_started_at']) for j in jobs)
    totals['tracked_checks'] = sum(max(0,j['checked']-j['metrics_base_checked']) for j in jobs if j['metrics_started_at'])
    totals['checks_per_minute'] = round(60000*totals['tracked_checks']/totals['work_ms'],2) if totals['work_ms'] and totals['tracked_checks'] else None
    reasons = dict.fromkeys(REACTION_REASONS, 0)
    for job in jobs:
        for key, count in reaction_stats(job['reaction_stats']).items(): reasons[key] += count
    counts = _counts(jobs)
    priority={'running':0,'waiting':1,'queued':2,'paused':3,'done':4,'failed':5,'cancelled':6}
    current = min(jobs, key=lambda j: priority.get(j['status'],99)) if jobs else None
    if kind=='task':
        row['status']=(row['status'] if row['status'] in ('paused','cancelled') else
                       'running' if counts['running'] else 'waiting' if current and current['status']=='waiting' else
                       'queued' if counts['queued'] else 'paused' if counts['paused'] else 'done')
    return {'task': row | {'kind': kind}, 'period': 'lifetime', 'totals': totals, 'steps': counts,
            'total_steps': len(jobs), 'finished_steps': sum(counts[k] for k in ('done','failed','cancelled')),
            'failed_runs': sum(bool(j['report_failed']) or j['status']=='failed' for j in jobs),
            'reaction_stats': {key: count for key, count in reasons.items() if count},
            'current': {key: current[key] for key in ('status','pause_reason','message','next_run')} if current else None,
            'metrics_note': 'Счётчики задания — за всё время; проверки и просмотры авторов могут повторяться по чатам. '
            'Запросы, кэш, время и причины реакций учитываются с момента внедрения этих метрик.'}
