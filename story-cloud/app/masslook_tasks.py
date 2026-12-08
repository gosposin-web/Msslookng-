"""Account-local masslook tasks. Each task owns its uploaded list and settings."""
import hashlib
import json
import re
import uuid

from .db import now
from .source_store import SourceStoreError
from .diagnostics import public_view_error
from .task_reports import REACTION_REASONS, reaction_stats

MAX_ACTIVE_TASKS = 20


def create_task(db, parsed, data, *, name, filename, mode, max_users, delay, request_id):
    if not re.fullmatch(r'[A-Za-z0-9_-]{16,80}', request_id):
        raise SourceStoreError('Обновите форму задания и повторите загрузку.')
    name = ' '.join(name.split())
    if not name or len(name) > 80:
        raise SourceStoreError('Название задания — от 1 до 80 символов.')
    if mode not in ('members', 'authors') or type(max_users) is not int or not 1 <= max_users <= 5000:
        raise SourceStoreError('Выберите режим и лимит от 1 до 5000 человек на чат.')
    if type(delay) is not int or not 5 <= delay <= 300:
        raise SourceStoreError('Интервал между просмотрами — от 5 до 300 секунд.')
    filename = filename.replace('\\', '/').rsplit('/', 1)[-1][:120]
    with db.connect() as c:
        c.execute('BEGIN IMMEDIATE')
        account = c.execute('SELECT user_id FROM account WHERE id=1').fetchone()
        if not account:
            raise SourceStoreError('Сначала подключите аккаунт.', 409)
        settings = json.dumps([name, mode, max_users, delay, account['user_id']], ensure_ascii=True)
        fingerprint = hashlib.sha256(data + b'\0' + settings.encode()).hexdigest()
        previous = c.execute('SELECT id,fingerprint,hidden FROM masslook_tasks WHERE request_id=?', (request_id,)).fetchone()
        if previous:
            if previous['fingerprint'] != fingerprint:
                raise SourceStoreError('Запрос уже использован с другим файлом или настройками. Откройте новую форму.', 409)
            if previous['hidden']:
                raise SourceStoreError('Это задание уже удалено из списка. Для нового запуска создайте новое задание.',410)
            return {'ok': True, 'id': previous['id'], 'replayed': True, 'total': len(parsed.refs)}
        active = c.execute("""SELECT COUNT(*) n FROM masslook_tasks t WHERE t.hidden=0 AND t.status<>'cancelled'
            AND EXISTS(SELECT 1 FROM masslook_task_jobs m JOIN jobs j ON j.id=m.job_id
            WHERE m.task_id=t.id AND j.status IN ('queued','running','waiting','paused'))""").fetchone()['n']
        if active >= MAX_ACTIVE_TASKS:
            raise SourceStoreError(f'На одном аккаунте можно создать до {MAX_ACTIVE_TASKS} незавершённых заданий.', 409)
        task_id = uuid.uuid4().hex
        stamp = now()
        c.execute('INSERT INTO masslook_tasks(id,request_id,fingerprint,name,filename,mode,max_users,delay,status,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)',
                  (task_id, request_id, fingerprint, name, filename, mode, max_users, delay, 'active', stamp, stamp))
        for position, ref in enumerate(parsed.refs):
            job_id = uuid.uuid4().hex
            payload = {'phase': 'gather', 'cursor': 0, 'user_ids': [], 'position': 0,
                       'delay': delay, 'auto_react': True, 'task_id': task_id,
                       'source': {'ref': ref, 'title': ref, 'mode': mode, 'max_users': max_users}}
            c.execute("INSERT INTO jobs(id,kind,status,payload,created_at,updated_at) VALUES(?,'masslook','queued',?,?,?)",
                      (job_id, json.dumps(payload), stamp, stamp))
            c.execute('INSERT INTO masslook_task_jobs VALUES(?,?,?,?)', (task_id, job_id, ref, position))
        c.execute('INSERT INTO events(level,message,created_at) VALUES(?,?,?)',
                  ('info', f'Задание «{name}»: {len(parsed.refs)} чатов. Найденные истории смотрим сразу.', stamp))
        return {'ok': True, 'id': task_id, 'total': len(parsed.refs), 'replayed': False,
                'duplicates': parsed.duplicates, 'invalid_count': parsed.invalid_count,
                'invalid_rows': parsed.invalid}


def list_tasks(db):
    reaction_columns=','.join(f"SUM(COALESCE(json_extract(j.reaction_stats,'$.{key}'),0)) reaction_{key}"
                              for key in REACTION_REASONS)
    rows = db.all(f"""WITH totals AS (
        SELECT m.task_id,COUNT(*) total,
        SUM(j.status='queued') queued,SUM(j.status='running') running,
        SUM(j.status='waiting') waiting,SUM(j.status='paused') paused,
        SUM(j.status='done') done,SUM(j.status='failed') failed,SUM(j.status='cancelled') cancelled,
        SUM(j.collected) collected,SUM(j.checked) checked,SUM(j.found) found,
        SUM(j.viewed) viewed,SUM(j.viewed_users) viewed_users,SUM(j.unconfirmed) unconfirmed,SUM(j.reacted) reacted,
        SUM(j.query_count) query_count,SUM(j.cache_hits) cache_hits,SUM(j.work_ms) work_ms,
        SUM(j.metrics_started_at>0) tracked_runs,{reaction_columns},
        SUM(COALESCE(json_extract(j.payload,'$.skip_counts.already_seen'),0)) skipped_seen,
        SUM(COALESCE(json_extract(j.payload,'$.skip_counts.previous_unknown'),0)) skipped_unknown,
        SUM(COALESCE(json_extract(j.payload,'$.skip_counts.no_active'),0)) skipped_no_active
        FROM masslook_task_jobs m JOIN jobs j ON j.id=m.job_id GROUP BY m.task_id
        ), current AS (
        SELECT m.task_id,m.ref,j.id job_id,j.status job_status,j.message,j.next_run,j.pause_reason,
        ROW_NUMBER() OVER(PARTITION BY m.task_id ORDER BY
        CASE j.status WHEN 'running' THEN 0 WHEN 'waiting' THEN 1 WHEN 'queued' THEN 2 WHEN 'paused' THEN 3 ELSE 4 END,m.position) rank
        FROM masslook_task_jobs m JOIN jobs j ON j.id=m.job_id), failures AS (
        SELECT m.task_id,json_extract(j.payload,'$.last_view_error') error_json,
        ROW_NUMBER() OVER(PARTITION BY m.task_id ORDER BY json_extract(j.payload,'$.last_view_error.at') DESC,m.position DESC) rank
        FROM masslook_task_jobs m JOIN jobs j ON j.id=m.job_id
        WHERE json_type(j.payload,'$.last_view_error')='object')
        SELECT t.id,t.name,t.filename,t.mode,t.max_users,t.delay,t.status control_status,t.created_at,
        a.*,r.ref current_chat,r.job_id,r.job_status,r.message,r.next_run,r.pause_reason,f.error_json
        FROM masslook_tasks t JOIN totals a ON a.task_id=t.id LEFT JOIN current r ON r.task_id=t.id AND r.rank=1
        LEFT JOIN failures f ON f.task_id=t.id AND f.rank=1
        WHERE t.hidden=0
        ORDER BY t.created_at DESC,t.rowid DESC LIMIT 50""")
    for row in rows:
        row['reaction_stats']={key:row.pop('reaction_'+key) for key in REACTION_REASONS}
        row['reaction_stats']=reaction_stats(row['reaction_stats'])
        control = row.pop('control_status')
        row.pop('task_id', None)
        error_json=row.pop('error_json',None)
        row['last_view_error']=public_view_error(json.loads(error_json)) if error_json else None
        row['status'] = (control if control in ('paused', 'cancelled') else
                         'running' if row['running'] else
                         'waiting' if row['job_status'] == 'waiting' else
                         'queued' if row['queued'] else
                         'paused' if row['paused'] else 'done')
    return rows


def task_chats(db, task_id, offset=0, limit=50):
    if not db.one('SELECT id FROM masslook_tasks WHERE id=? AND hidden=0', (task_id,)):
        raise SourceStoreError('Задание не найдено.', 404)
    rows = db.all('''SELECT m.ref,m.position,j.id,j.status,j.message,j.collected,j.checked,j.found,
        j.viewed,j.viewed_users,j.unconfirmed,j.reacted,j.next_run,j.pause_reason,
        j.query_count,j.cache_hits,j.work_ms,j.metrics_started_at,j.reaction_stats,
        json_extract(j.payload,'$.last_view_error') error_json
        FROM masslook_task_jobs m JOIN jobs j ON j.id=m.job_id WHERE m.task_id=?
        ORDER BY m.position LIMIT ? OFFSET ?''', (task_id, limit, offset))
    total = db.one('SELECT COUNT(*) n FROM masslook_task_jobs WHERE task_id=?', (task_id,))['n']
    for row in rows:
        row['reaction_stats']=reaction_stats(row['reaction_stats'])
        error_json=row.pop('error_json',None)
        row['last_view_error']=public_view_error(json.loads(error_json)) if error_json else None
    return {'chats': rows, 'total': total, 'offset': offset, 'limit': limit}


def control_task(db, task_id, action):
    if action=='resume':
        from .account_safety import public_state
        if public_state(db)['blocked']:raise SourceStoreError('Сначала проверьте восстановление аккаунта в разделе «Разморозка».',409)
    if action not in ('pause', 'resume', 'cancel'):
        raise SourceStoreError('Выберите паузу, продолжение или остановку задания.')
    with db.connect() as c:
        c.execute('BEGIN IMMEDIATE')
        task = c.execute('SELECT status FROM masslook_tasks WHERE id=? AND hidden=0', (task_id,)).fetchone()
        if not task:
            raise SourceStoreError('Задание не найдено.', 404)
        if task['status'] == 'cancelled':
            raise SourceStoreError('Задание уже остановлено. Создайте новое с нужным файлом.', 409)
        members = 'id IN (SELECT job_id FROM masslook_task_jobs WHERE task_id=?)'
        if action == 'pause':
            changed = c.execute(f"UPDATE jobs SET status='paused',pause_reason='manual',message='Задание приостановлено пользователем.',updated_at=? WHERE {members} AND status IN ('queued','running','waiting')", (now(), task_id)).rowcount
        elif action == 'cancel':
            changed = c.execute(f"UPDATE jobs SET status='cancelled',pause_reason='manual',message='Задание остановлено пользователем.',updated_at=? WHERE {members} AND status IN ('queued','running','waiting','paused','failed')", (now(), task_id)).rowcount
        else:
            if not c.execute('SELECT id FROM account WHERE id=1').fetchone():
                raise SourceStoreError('Сначала подключите аккаунт.', 409)
            wait = c.execute("SELECT value FROM runtime WHERE key='telegram_wait_until'").fetchone()
            deadline = wait['value'] if wait else 0
            changed = c.execute(f"UPDATE jobs SET status=CASE WHEN MAX(next_run,?)>? THEN 'waiting' ELSE 'queued' END,next_run=MAX(next_run,?),pause_reason='',retries=0,message='Задание продолжено.',updated_at=? WHERE {members} AND status IN ('paused','failed')", (deadline, now(), deadline, now(), task_id)).rowcount
        if not changed:
            raise SourceStoreError('Состояние задания уже изменилось. Обновите страницу.', 409)
        c.execute('UPDATE masslook_tasks SET status=?,updated_at=? WHERE id=?',
                  ('active' if action == 'resume' else 'paused' if action == 'pause' else 'cancelled', now(), task_id))
    if action == 'cancel':
        db.cleanup_terminal_masslook()
    return {'ok': True, 'changed': changed}
