"""One durable stop for all account namespaces in this SQLite checkpoint."""
from contextlib import contextmanager
import logging
import sqlite3

from .db import now
from .accounts import QUEUE_SLOTS, existing_slots

WINDOW = 3600
TRIGGERS = ('ACCOUNT_FROZEN', 'ACCOUNT_BANNED', 'SPAM_RESTRICTED')
MESSAGE = 'Общая пауза. Проверьте аккаунты в разделе «Обзор».'
LOG = logging.getLogger('uvicorn.error.story_cloud')


@contextmanager
def _slot(c, slot):
    # Use one transaction even when the signal came from a non-root account.
    original = c.slot
    try:
        c.slot = slot
        yield
    finally:
        c.slot = original


def install(db):
    """Called after all namespaces exist, including after an R2 restore."""
    with db.connect() as c:
        c.execute('BEGIN IMMEDIATE')
        c.execute('''CREATE TABLE IF NOT EXISTS fleet_guard (
            id INTEGER PRIMARY KEY CHECK(id=1), held INTEGER NOT NULL, reason TEXT NOT NULL,
            changed_at INTEGER NOT NULL, revision INTEGER NOT NULL)''')
        # A global stop must not overwrite individual reasons or deadlines.
        if not any(row[1] == 'jobs_paused' for row in c.execute('PRAGMA table_info(fleet_guard)')):
            c.execute('ALTER TABLE fleet_guard ADD COLUMN jobs_paused INTEGER NOT NULL DEFAULT 0 CHECK(jobs_paused IN (0,1))')
        c.execute('''CREATE TABLE IF NOT EXISTS fleet_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT, at INTEGER NOT NULL, slot INTEGER NOT NULL,
            code TEXT NOT NULL, operation TEXT NOT NULL)''')
        # Late responses and already accepted queue requests must not re-arm a
        # job after a stop. Only internal numeric slots enter these identifiers.
        for slot in existing_slots(c):
            table = 'jobs' if slot == 1 else f'account_{slot}_jobs'
            for event in ('INSERT', 'UPDATE OF status'):
                sqlite3.Connection.execute(c, f"""CREATE TRIGGER IF NOT EXISTS hold_{table}_{event.split()[0]}
                    AFTER {event} ON {table}
                    WHEN NEW.status IN ('queued','running','waiting') AND
                         (SELECT held FROM fleet_guard WHERE id=1)=1
                    BEGIN UPDATE {table} SET status='paused',pause_reason='fleet',
                    message='Общая пауза. Проверьте аккаунты в разделе «Обзор».' WHERE id=NEW.id; END""")
        if not c.execute('INSERT OR IGNORE INTO fleet_guard(id,held,reason,changed_at,revision) VALUES(1,0,?,0,0)', ('',)).rowcount:
            return
        # Never resume an existing installation's queues on upgrade. Empty
        # scratch databases are discarded by SQLite backup during restore.
        for slot in existing_slots(c):
            with _slot(c, slot):
                if c.execute('SELECT 1 FROM account LIMIT 1').fetchone():
                    _stop(c, 'upgrade', now())
                    break


def _event(c, stamp, slot, code, operation=''):
    # No account identifiers, user input, exceptions or Telegram payloads.
    c.execute('INSERT INTO fleet_events(at,slot,code,operation) VALUES(?,?,?,?)',
              (stamp, slot, code, operation))
    c.execute('DELETE FROM fleet_events WHERE id <= (SELECT MAX(id)-500 FROM fleet_events)')
    c.execute('UPDATE fleet_guard SET revision=revision+1 WHERE id=1')


def _freeze_slot(c, stamp):
    # Keep unrelated manual/uncertain/account pauses and all pending intents.
    # Storage and uncertainty pauses may otherwise be revived automatically.
    c.execute("""UPDATE jobs SET status='paused',pause_reason='fleet',message=?,updated_at=?
                 WHERE status IN ('running','waiting','queued') OR
                 (status='paused' AND pause_reason IN ('storage','uncertain_view',''))""",
              (MESSAGE, stamp))
    c.execute("""UPDATE masslook_tasks SET status='paused',updated_at=?
                 WHERE status='active' AND id IN (SELECT m.task_id FROM masslook_task_jobs m
                 JOIN jobs j ON j.id=m.job_id WHERE j.status='paused')""", (stamp,))
    c.execute("""INSERT OR IGNORE INTO account_safety(account_id,reactions_enabled)
                 SELECT user_id,0 FROM account""")
    c.execute("""UPDATE account_appeals SET status='stopped',updated_at=?
                 WHERE status IN ('queued','waiting','submitted')""", (stamp,))
    c.execute("""UPDATE account_safety SET reactions_enabled=0, watch_until=0, revision=revision+1
                 WHERE reactions_enabled<>0 OR watch_until<>0""")


def _stop(c, reason, stamp):
    if c.execute('SELECT held FROM fleet_guard WHERE id=1').fetchone()[0]:
        return
    c.execute('UPDATE fleet_guard SET held=1,reason=?,changed_at=? WHERE id=1', (reason, stamp))
    for slot in existing_slots(c):
        with _slot(c, slot):
            _freeze_slot(c, stamp)
    _event(c, stamp, 0, reason)
    LOG.warning('fleet_safety_hold reason=%s', reason)


def restriction(c, code, operation, stamp):
    """Inside the same write transaction as the individual restriction."""
    if not hasattr(c, 'slot'):
        return
    if not operation:
        step = c.execute("SELECT kind FROM jobs WHERE status='running' ORDER BY updated_at DESC LIMIT 1").fetchone()
        if step and step[0] in ('scan','view','masslook','channel_posts','people_import'):
            operation = step[0]
    _event(c, stamp, c.slot, code, operation)
    if code in TRIGGERS:
        count = c.execute("""SELECT COUNT(DISTINCT slot) FROM fleet_events
            WHERE at BETWEEN ? AND ? AND code IN (?,?,?)
            AND id>COALESCE((SELECT MAX(id) FROM fleet_events WHERE code='review'),0)""",
                          (stamp-WINDOW, stamp, *TRIGGERS)).fetchone()[0]
        if count >= 2:
            _stop(c, 'automatic', stamp)


def held(db):
    return bool(getattr(db, 'slot', None) and db.one('SELECT held FROM fleet_guard WHERE id=1')['held'])


def workers_stopped(db):
    return bool(getattr(db, 'slot', None) and
                db.one('SELECT held OR jobs_paused AS stopped FROM fleet_guard WHERE id=1')['stopped'])


# Shared by the button and the explicit owner command. Do not retry unknown
# effects, archived tasks or failed steps. Current safety holds always win.
_RESUMABLE = """
    j.hidden=0 AND j.status='paused'
    AND j.pause_reason IN ('manual','fleet','storage','storage_error')
    AND json_type(j.payload,'$.uncertain') IS NULL
    AND json_type(j.payload,'$.sending') IS NULL
    AND j.id NOT IN (SELECT job_id FROM reaction_tasks WHERE status='sending')
    AND NOT EXISTS (SELECT 1 FROM masslook_task_jobs m
        JOIN masslook_tasks t ON t.id=m.task_id WHERE m.job_id=j.id
        AND (t.hidden<>0 OR t.status NOT IN ('active','paused')))
"""


def _resume_queues(c, stamp):
    """Run inside the switch transaction, only after an explicit Start all."""
    for slot in existing_slots(c):
        if slot > QUEUE_SLOTS:
            continue
        with _slot(c, slot):
            account = c.execute("""SELECT COALESCE(s.status,'active') AS state,
                COALESCE((SELECT value FROM runtime WHERE key='telegram_wait_until'),0) AS deadline
                FROM account a LEFT JOIN account_safety s ON s.account_id=a.user_id WHERE a.id=1""").fetchone()
            if not account or account['state'] != 'active':
                continue
            deadline = account['deadline']
            changed = c.execute(f"""UPDATE jobs AS j SET
                status=CASE WHEN MAX(next_run,?)>? THEN 'waiting' ELSE 'queued' END,
                next_run=MAX(next_run,?), pause_reason='', retries=0, updated_at=?,
                message=CASE WHEN MAX(next_run,?)>? THEN 'Ждём разрешённого времени запуска.'
                             ELSE 'Задание возвращено в очередь.' END
                WHERE {_RESUMABLE}""", (deadline, stamp, deadline, stamp, deadline, stamp)).rowcount
            if changed:
                # The dashboard reads both the file and its individual steps.
                c.execute("""UPDATE masslook_tasks SET status='active',updated_at=?
                    WHERE hidden=0 AND status='paused' AND id IN (
                        SELECT m.task_id FROM masslook_task_jobs m JOIN jobs j ON j.id=m.job_id
                        WHERE j.hidden=0 AND j.status IN ('queued','waiting','running'))""", (stamp,))


def set_jobs_paused(db, *, paused, revision, resume_all=False):
    """Old clients only change the gate. Explicit Start all also resumes queues."""
    with db.connect() as c:
        c.execute('BEGIN IMMEDIATE')
        row = c.execute('SELECT held,jobs_paused,revision FROM fleet_guard WHERE id=1').fetchone()
        if row['held']:
            raise ValueError('Сработала защита. Проверьте аккаунты в разделе «Обзор».')
        if paused and resume_all:
            raise ValueError('Нельзя одновременно приостановить и запустить задания.')
        if resume_all or bool(row['jobs_paused']) != paused:
            if revision != row['revision']:
                raise ValueError('Состояние изменилось. Проверьте положение кнопки и повторите действие.')
            stamp = now()
            if resume_all:
                _resume_queues(c, stamp)
            c.execute('UPDATE fleet_guard SET jobs_paused=? WHERE id=1', (int(paused),))
            _event(c, stamp, 0, 'jobs_paused' if paused else 'jobs_resumed')
    return status(db)


def status(db):
    summary = report(db, history=False)
    rows = summary.pop('accounts')
    deadlines = [(r['delete_at'],r['slot']) for r in rows if r['delete_at'] and r['status']=='frozen']
    summary['delete_at'],summary['deadline_slot'] = min(deadlines, default=(0,0))
    stamp = now()
    summary['attention'] = sum(r['status']!='active' or r['cooldown_until']>stamp for r in rows)
    return summary


def change(db, *, review=None):
    with db.connect() as c:
        c.execute('BEGIN IMMEDIATE')
        if review is None:
            _stop(c, 'manual', now())
        else:
            row = c.execute('SELECT held,revision FROM fleet_guard WHERE id=1').fetchone()
            if not row['held'] or review != row['revision']:
                raise ValueError('Состояние изменилось. Проверьте сводку ещё раз.')
            stamp = now()
            # Also catch writes finishing after the first stop. Never queue
            # anything or clear a Telegram restriction when lifting the latch.
            for slot in existing_slots(c):
                with _slot(c, slot):
                    _freeze_slot(c, stamp)
            c.execute("UPDATE fleet_guard SET held=0,reason='',changed_at=? WHERE id=1", (stamp,))
            _event(c, stamp, 0, 'review')
    return status(db)


def report(db, *, history=True):
    with db.connect() as c:
        c.execute('BEGIN')
        result = dict(c.execute('SELECT held,reason,changed_at,revision,jobs_paused FROM fleet_guard WHERE id=1').fetchone())
        result['held'] = bool(result['held'])
        result['jobs_paused'] = bool(result['jobs_paused'])
        result['accounts'] = []
        queues = dict(enabled=0, resumable=0, blocked=0, review=0, idle=0)
        result['job_queues'] = queues
        for slot in existing_slots(c):
            with _slot(c, slot):
                row = c.execute(f"""SELECT COALESCE(s.status,'active') status,COALESCE(s.code,'') code,
                    COALESCE(s.checked_at,0) checked_at, COALESCE(s.delete_at,0) delete_at,
                    COALESCE((SELECT value FROM runtime WHERE key='telegram_wait_until'),0) cooldown_until,
                    EXISTS(SELECT 1 FROM jobs WHERE hidden=0 AND status IN ('queued','running','waiting')) enabled,
                    EXISTS(SELECT 1 FROM jobs WHERE hidden=0 AND status='paused') stopped,
                    EXISTS(SELECT 1 FROM jobs j WHERE {_RESUMABLE}) resumable
                    FROM account a LEFT JOIN account_safety s ON a.user_id=s.account_id WHERE a.id=1""").fetchone()
                if row:
                    info = dict(row)
                    enabled, stopped, resumable = (info.pop(k) for k in ('enabled','stopped','resumable'))
                    if info['status'] != 'active':
                        queues['blocked'] += 1
                    else:
                        queues['enabled'] += enabled
                        queues['resumable'] += resumable
                        queues['review'] += int(stopped and not resumable)
                        queues['idle'] += int(not enabled and not stopped)
                    result['accounts'].append(info | {'slot':slot})
        if not history:
            return result
        result['events'] = [dict(r) for r in c.execute(
            'SELECT id,at,slot,code,operation FROM fleet_events ORDER BY id DESC LIMIT 100')]
        return result


def rpc_operation(request):
    return {
        'ReadStoriesRequest':'view', 'SendReactionRequest':'reaction',
        'GetPeerStoriesRequest':'stories', 'GetPeerMaxIDsRequest':'stories',
        'GetParticipantsRequest':'scan', 'CreateChannelRequest':'channel',
        'ForwardMessagesRequest':'channel_posts', 'UpdateProfileRequest':'profile',
        'UpdateUsernameRequest':'profile', 'UploadProfilePhotoRequest':'profile',
        'GetAppConfigRequest':'check', 'GetUsersRequest':'read',
        'GetDialogsRequest':'read', 'GetHistoryRequest':'read',
    }.get(type(request).__name__, '')


def blocked_path(path):
    return (path.startswith(('/api/account/profile/', '/api/account/channels',
                             '/api/account/dialogs/', '/api/account/username/',
                             '/api/jobs/', '/api/sources/', '/api/source-imports/'))
            or path in ('/api/account/tdata', '/api/account/profile', '/api/masslook/tasks',
                        '/api/account/recovery/resume', '/api/account/recovery/watch', '/api/account/recovery/appeal',
                        '/api/people/import', '/api/people', '/api/sources')
            or path.endswith('/control'))


def log_verified(db):
    """Post-flush confirmation for the private deployment log, no identities."""
    if not held(db):
        return
    active = db.one("SELECT COUNT(*) n FROM jobs WHERE status IN ('running','queued','waiting')")['n']
    enabled = db.one('SELECT reactions_enabled FROM account_safety s JOIN account a ON a.user_id=s.account_id')
    LOG.info('fleet_stop_saved slot=%d active=%d reactions=%d', db.slot, active,
             int(bool(enabled and enabled['reactions_enabled'])))
