import json
import sqlite3
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

from .policy import VIEW_LIMIT_24H, REACTION_LIMIT_24H, WINDOW_SECONDS

READ_SAVE_RETRY_MAX_SECONDS = 120


def now():
    return int(time.time())


class DB:
    def __init__(self, path: Path):
        self.path = path
        self.on_change = None
        self.initialize_schema()
        self.path.chmod(0o600)

    def initialize_schema(self):
        # Also run after restoring a checkpoint written by an older version.
        with self.connect() as c:
            c.executescript('''
                PRAGMA journal_mode=WAL;
                BEGIN IMMEDIATE;
                CREATE TABLE IF NOT EXISTS account (
                    id INTEGER PRIMARY KEY CHECK(id=1), user_id TEXT NOT NULL,
                    name TEXT NOT NULL, username TEXT, credential BLOB NOT NULL,
                    created_at INTEGER NOT NULL);
                CREATE TABLE IF NOT EXISTS account_profile (
                    id INTEGER PRIMARY KEY REFERENCES account(id) ON DELETE CASCADE CHECK(id=1),
                    first_name TEXT NOT NULL DEFAULT '', last_name TEXT NOT NULL DEFAULT '',
                    photo BLOB, photo_id TEXT NOT NULL DEFAULT '', photo_revision TEXT NOT NULL DEFAULT '',
                    updated_at INTEGER NOT NULL,
                    about TEXT NOT NULL DEFAULT '', is_premium INTEGER,
                    personal_channel_id TEXT NOT NULL DEFAULT '',personal_channel_title TEXT NOT NULL DEFAULT '',
                    personal_channel_username TEXT NOT NULL DEFAULT '',phone TEXT NOT NULL DEFAULT '');
                CREATE TABLE IF NOT EXISTS chat_cleanups (
                    id TEXT PRIMARY KEY,account_id TEXT NOT NULL,status TEXT NOT NULL,
                    payload TEXT NOT NULL,created_at INTEGER NOT NULL,updated_at INTEGER NOT NULL,
                    next_run INTEGER NOT NULL DEFAULT 0);
                CREATE TABLE IF NOT EXISTS sources (
                    id TEXT PRIMARY KEY, ref TEXT NOT NULL UNIQUE, title TEXT NOT NULL,
                    mode TEXT NOT NULL, max_users INTEGER NOT NULL, created_at INTEGER NOT NULL);
                CREATE TABLE IF NOT EXISTS people (
                    user_id TEXT PRIMARY KEY, name TEXT NOT NULL, username TEXT,
                    peer BLOB NOT NULL, stories TEXT NOT NULL DEFAULT '[]',
                    checked_at INTEGER, created_at INTEGER NOT NULL,
                    is_premium INTEGER,premium_checked_at INTEGER,is_transient INTEGER NOT NULL DEFAULT 0);
                CREATE TABLE IF NOT EXISTS source_people (
                    source_id TEXT NOT NULL REFERENCES sources(id) ON DELETE CASCADE,
                    user_id TEXT NOT NULL REFERENCES people(user_id) ON DELETE CASCADE,
                    PRIMARY KEY(source_id,user_id));
                CREATE TABLE IF NOT EXISTS jobs (
                    id TEXT PRIMARY KEY, kind TEXT NOT NULL, source_id TEXT,
                    status TEXT NOT NULL, payload TEXT NOT NULL,
                    collected INTEGER NOT NULL DEFAULT 0, checked INTEGER NOT NULL DEFAULT 0,
                    found INTEGER NOT NULL DEFAULT 0, viewed INTEGER NOT NULL DEFAULT 0,
                    created_at INTEGER NOT NULL, updated_at INTEGER NOT NULL,
                    next_run INTEGER NOT NULL DEFAULT 0, message TEXT NOT NULL DEFAULT '',
                    retries INTEGER NOT NULL DEFAULT 0,
                    reacted INTEGER NOT NULL DEFAULT 0,viewed_users INTEGER NOT NULL DEFAULT 0,
                    unconfirmed INTEGER NOT NULL DEFAULT 0,pause_reason TEXT NOT NULL DEFAULT '',
                    hidden INTEGER NOT NULL DEFAULT 0,query_count INTEGER NOT NULL DEFAULT 0,
                    cache_hits INTEGER NOT NULL DEFAULT 0,work_ms INTEGER NOT NULL DEFAULT 0,
                    metrics_started_at INTEGER NOT NULL DEFAULT 0,metrics_base_checked INTEGER NOT NULL DEFAULT 0,
                    report_failed INTEGER NOT NULL DEFAULT 0,reaction_stats TEXT NOT NULL DEFAULT '{}');
                CREATE TABLE IF NOT EXISTS job_people (
                    job_id TEXT NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
                    user_id TEXT NOT NULL REFERENCES people(user_id) ON DELETE CASCADE,
                    checked INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(job_id,user_id));
                CREATE TABLE IF NOT EXISTS masslook_seen (
                    job_id TEXT NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
                    user_id TEXT NOT NULL, PRIMARY KEY(job_id,user_id));
                CREATE TABLE IF NOT EXISTS views (
                    account_id TEXT NOT NULL, user_id TEXT NOT NULL, story_id INTEGER NOT NULL,
                    viewed_at INTEGER NOT NULL, PRIMARY KEY(account_id,user_id,story_id));
                CREATE TABLE IF NOT EXISTS view_attempts (
                    account_id TEXT NOT NULL, user_id TEXT NOT NULL, story_id INTEGER NOT NULL,
                    created_at INTEGER NOT NULL, PRIMARY KEY(account_id,user_id,story_id));
                CREATE TABLE IF NOT EXISTS events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, job_id TEXT, level TEXT NOT NULL,
                    message TEXT NOT NULL, created_at INTEGER NOT NULL);
                CREATE TABLE IF NOT EXISTS logins (
                    token_hash TEXT PRIMARY KEY, csrf TEXT NOT NULL, expires INTEGER NOT NULL);
                CREATE TABLE IF NOT EXISTS login_failures (
                    ip TEXT NOT NULL, created_at INTEGER NOT NULL);
                CREATE TABLE IF NOT EXISTS runtime (key TEXT PRIMARY KEY, value INTEGER NOT NULL);
                CREATE TABLE IF NOT EXISTS discovery_usage (
                    account_id TEXT NOT NULL,minute INTEGER NOT NULL,attempts INTEGER NOT NULL,
                    PRIMARY KEY(account_id,minute));
                CREATE TABLE IF NOT EXISTS discovery_cache (
                    account_id TEXT NOT NULL,user_id TEXT NOT NULL,stories TEXT,positive INTEGER NOT NULL,
                    checked_at INTEGER NOT NULL,expires_at INTEGER NOT NULL,
                    PRIMARY KEY(account_id,user_id));
                CREATE TABLE IF NOT EXISTS account_safety (
                    account_id TEXT PRIMARY KEY,status TEXT NOT NULL DEFAULT 'active',code TEXT NOT NULL DEFAULT '',
                    message TEXT NOT NULL DEFAULT '',appeal_url TEXT NOT NULL DEFAULT '',delete_at INTEGER NOT NULL DEFAULT 0,
                    checked_at INTEGER NOT NULL DEFAULT 0,next_check INTEGER NOT NULL DEFAULT 0,watch_until INTEGER NOT NULL DEFAULT 0,
                    reactions_enabled INTEGER NOT NULL DEFAULT 0,failures INTEGER NOT NULL DEFAULT 0,revision INTEGER NOT NULL DEFAULT 0,
                    view_failures INTEGER NOT NULL DEFAULT 0,reaction_failures INTEGER NOT NULL DEFAULT 0);
                CREATE TABLE IF NOT EXISTS account_appeals (
                    account_id TEXT PRIMARY KEY,status TEXT NOT NULL,payload BLOB NOT NULL,
                    next_run INTEGER NOT NULL,expires_at INTEGER NOT NULL,updated_at INTEGER NOT NULL);
                CREATE TABLE IF NOT EXISTS source_imports (
                    id TEXT PRIMARY KEY, fingerprint TEXT NOT NULL, result TEXT NOT NULL, created_at INTEGER NOT NULL);
                CREATE TABLE IF NOT EXISTS source_import_jobs (
                    import_id TEXT NOT NULL REFERENCES source_imports(id) ON DELETE CASCADE,
                    job_id TEXT NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
                    PRIMARY KEY(import_id,job_id));
                CREATE TABLE IF NOT EXISTS masslook_tasks (
                    id TEXT PRIMARY KEY, request_id TEXT NOT NULL UNIQUE, fingerprint TEXT NOT NULL,
                    name TEXT NOT NULL, filename TEXT NOT NULL, mode TEXT NOT NULL,
                    max_users INTEGER NOT NULL, delay INTEGER NOT NULL, status TEXT NOT NULL,
                    created_at INTEGER NOT NULL, updated_at INTEGER NOT NULL,hidden INTEGER NOT NULL DEFAULT 0);
                CREATE TABLE IF NOT EXISTS masslook_task_jobs (
                    task_id TEXT NOT NULL REFERENCES masslook_tasks(id) ON DELETE CASCADE,
                    job_id TEXT NOT NULL UNIQUE REFERENCES jobs(id) ON DELETE CASCADE,
                    ref TEXT NOT NULL, position INTEGER NOT NULL,
                    PRIMARY KEY(task_id,position));
                CREATE TABLE IF NOT EXISTS people_imports (
                    id TEXT PRIMARY KEY, fingerprint TEXT NOT NULL, result TEXT NOT NULL,
                    job_id TEXT NOT NULL REFERENCES jobs(id) ON DELETE CASCADE, created_at INTEGER NOT NULL);
                CREATE TABLE IF NOT EXISTS reaction_tasks (
                    account_id TEXT NOT NULL,user_id TEXT NOT NULL,story_id INTEGER NOT NULL,
                    job_id TEXT NOT NULL,status TEXT NOT NULL,expires INTEGER NOT NULL,
                    message TEXT NOT NULL DEFAULT '',updated_at INTEGER NOT NULL,
                    emoji TEXT NOT NULL DEFAULT '👍',author_policy TEXT NOT NULL DEFAULT 'nonpremium',
                    PRIMARY KEY(account_id,user_id,story_id));
                CREATE TABLE IF NOT EXISTS channels (
                    id TEXT PRIMARY KEY,title TEXT NOT NULL,username TEXT,peer BLOB NOT NULL,
                    created_at INTEGER NOT NULL);
                CREATE TABLE IF NOT EXISTS reaction_send_attempts (
                    id TEXT PRIMARY KEY,account_id TEXT NOT NULL,user_id TEXT NOT NULL,
                    story_id INTEGER NOT NULL,job_id TEXT NOT NULL,created_at INTEGER NOT NULL);
                CREATE TABLE IF NOT EXISTS channel_requests (
                    id TEXT PRIMARY KEY,fingerprint TEXT NOT NULL,result TEXT NOT NULL,
                    status TEXT NOT NULL,created_at INTEGER NOT NULL);
                CREATE TABLE IF NOT EXISTS profile_generations (
                    id TEXT PRIMARY KEY,owner_id INTEGER NOT NULL DEFAULT 1 REFERENCES account(id) ON DELETE CASCADE,
                    account_id TEXT NOT NULL,payload TEXT NOT NULL,status TEXT NOT NULL,
                    created_at INTEGER NOT NULL,updated_at INTEGER NOT NULL);
                CREATE INDEX IF NOT EXISTS jobs_queue ON jobs(status,next_run,created_at);
                CREATE INDEX IF NOT EXISTS jobs_source_created ON jobs(source_id,created_at);
                CREATE INDEX IF NOT EXISTS job_people_unchecked ON job_people(job_id,checked,user_id);
                CREATE INDEX IF NOT EXISTS views_recent ON views(account_id,viewed_at);
                CREATE INDEX IF NOT EXISTS view_attempts_recent ON view_attempts(account_id,created_at);
                CREATE INDEX IF NOT EXISTS reaction_tasks_recent ON reaction_tasks(account_id,updated_at);
                CREATE INDEX IF NOT EXISTS reaction_send_attempts_recent ON reaction_send_attempts(account_id,created_at);
                CREATE INDEX IF NOT EXISTS reaction_send_attempts_story ON reaction_send_attempts(account_id,user_id,story_id);
            ''')
            additions={
                'people':{'is_premium':'INTEGER','premium_checked_at':'INTEGER','is_transient':'INTEGER NOT NULL DEFAULT 0'},
                'jobs':{'reacted':'INTEGER NOT NULL DEFAULT 0','viewed_users':'INTEGER NOT NULL DEFAULT 0',
                        'unconfirmed':'INTEGER NOT NULL DEFAULT 0', 'pause_reason':"TEXT NOT NULL DEFAULT ''",
                        'hidden':'INTEGER NOT NULL DEFAULT 0',
                        'query_count':'INTEGER NOT NULL DEFAULT 0','cache_hits':'INTEGER NOT NULL DEFAULT 0',
                        'work_ms':'INTEGER NOT NULL DEFAULT 0','metrics_started_at':'INTEGER NOT NULL DEFAULT 0',
                        'metrics_base_checked':'INTEGER NOT NULL DEFAULT 0',
                        'report_failed':'INTEGER NOT NULL DEFAULT 0',
                        'reaction_stats':"TEXT NOT NULL DEFAULT '{}'"},
                'masslook_tasks':{'hidden':'INTEGER NOT NULL DEFAULT 0'},
                'account_profile':{'about':"TEXT NOT NULL DEFAULT ''",'is_premium':'INTEGER',
                    'personal_channel_id':"TEXT NOT NULL DEFAULT ''",'personal_channel_title':"TEXT NOT NULL DEFAULT ''",
                    'personal_channel_username':"TEXT NOT NULL DEFAULT ''",'phone':"TEXT NOT NULL DEFAULT ''"},
                'reaction_tasks':{'emoji':"TEXT NOT NULL DEFAULT '👍'",'author_policy':"TEXT NOT NULL DEFAULT 'nonpremium'"},
                'account_safety':{'view_failures':'INTEGER NOT NULL DEFAULT 0','reaction_failures':'INTEGER NOT NULL DEFAULT 0'},
            }
            for table,fields in additions.items():
                existing={row['name'] for row in c.execute('PRAGMA table_info('+table+')')}
                for name,definition in fields.items():
                    if name not in existing:
                        c.execute('ALTER TABLE '+table+' ADD COLUMN '+name+' '+definition)
                        if table=='jobs' and name=='report_failed':
                            c.execute("UPDATE jobs SET report_failed=1 WHERE status='failed'")
            c.execute('CREATE INDEX IF NOT EXISTS people_transient ON people(is_transient)')

    @contextmanager
    def connect(self):
        c = sqlite3.connect(self.path, timeout=10)
        c.row_factory = sqlite3.Row
        c.execute('PRAGMA foreign_keys=ON')
        try:
            changes=c.total_changes
            yield c
            c.commit()
            if c.total_changes!=changes and self.on_change:
                self.on_change()
        except BaseException:
            c.rollback()
            raise
        finally:
            c.close()

    def all(self, sql, params=()):
        with self.connect() as c:
            return [dict(r) for r in c.execute(sql, params).fetchall()]

    def one(self, sql, params=()):
        rows = self.all(sql, params)
        return rows[0] if rows else None

    def execute(self, sql, params=()):
        with self.connect() as c:
            return c.execute(sql, params).rowcount

    def account(self):
        return self.one('SELECT * FROM account WHERE id=1')

    def public_account(self):
        account = self.account()
        if not account:
            return None
        profile = self.one('SELECT first_name,last_name,phone,photo_revision,updated_at,about,is_premium,personal_channel_id,personal_channel_title,personal_channel_username,photo IS NOT NULL AS has_avatar FROM account_profile WHERE id=1')
        return {k:account[k] for k in ('user_id','name','username','created_at')} | {
            'first_name':profile['first_name'] if profile else None,
            'last_name':profile['last_name'] if profile else None,
            'phone':profile['phone'] if profile else '',
            'has_avatar':bool(profile and profile['has_avatar']),
            'photo_revision':profile['photo_revision'] if profile else '',
            'profile_loaded':bool(profile),
            'about':profile['about'] if profile else '',
            'is_premium':bool(profile and profile['is_premium']),
            'personal_channel':({'id':profile['personal_channel_id'],'title':profile['personal_channel_title'],
                                 'username':profile['personal_channel_username']} if profile and profile['personal_channel_id'] else None),
        }

    def event(self, message, job_id=None, level='info'):
        with self.connect() as c:
            c.execute('INSERT INTO events(job_id,level,message,created_at) VALUES(?,?,?,?)',
                      (job_id, level, message, now()))
            c.execute('DELETE FROM events WHERE id NOT IN (SELECT id FROM events ORDER BY id DESC LIMIT 1000)')

    def create_job(self, kind, payload, source_id=None):
        job_id = uuid.uuid4().hex
        self.execute('''INSERT INTO jobs(id,kind,source_id,status,payload,created_at,updated_at)
                        VALUES(?,?,?,'queued',?,?,?)''',
                     (job_id, kind, source_id, json.dumps(payload), now(), now()))
        self.event('Задание добавлено в очередь.', job_id)
        return job_id

    def job(self, job_id):
        row = self.one('SELECT * FROM jobs WHERE id=?', (job_id,))
        if row:
            row['payload'] = json.loads(row['payload'])
        return row

    def update_job(self, job_id, **fields):
        allowed = {'payload','status','collected','checked','found','viewed','viewed_users','unconfirmed','reacted','message','next_run','retries','pause_reason'}
        if not set(fields) <= allowed:
            raise ValueError('Unknown job fields')
        if fields.get('status')=='failed':fields['report_failed']=1
        if 'payload' in fields:
            fields['payload'] = json.dumps(fields['payload'])
        fields['updated_at'] = now()
        with self.connect() as c:
            c.execute('UPDATE jobs SET ' + ','.join(f'{k}=?' for k in fields) + ' WHERE id=?',
                      [*fields.values(),job_id])

    def claim(self):
        from .work_schedule import state as work_state
        with self.connect() as c:
            c.execute('BEGIN IMMEDIATE')
            if hasattr(c,'slot') and c.execute('SELECT held OR jobs_paused FROM fleet_guard WHERE id=1').fetchone()[0]:
                return None
            if c.execute("SELECT 1 FROM account_safety s JOIN account a ON a.user_id=s.account_id WHERE s.status<>'active'").fetchone():return None
            wait = c.execute("SELECT value FROM runtime WHERE key='telegram_wait_until'").fetchone()
            if wait and wait['value']>now():
                return None
            if not work_state(self,connection=c)['allowed']:
                return None
            row = c.execute("""SELECT id FROM jobs WHERE hidden=0 AND status IN ('queued','waiting') AND next_run<=?
                               AND (kind<>'masslook' OR id=(SELECT id FROM jobs WHERE kind='masslook'
                                   AND hidden=0 AND status IN ('queued','running','waiting') ORDER BY created_at,rowid LIMIT 1))
                               ORDER BY created_at,rowid LIMIT 1""", (now(),)).fetchone()
            if not row:
                return None
            c.execute("UPDATE jobs SET status='running',pause_reason='',updated_at=? WHERE id=?", (now(),row['id']))
            return row['id']

    def running(self, job_id):
        return bool(self.one("SELECT id FROM jobs WHERE id=? AND hidden=0 AND status='running'", (job_id,)))

    def requeue(self, job_id, delay=0):
        self.execute("UPDATE jobs SET status='queued',next_run=?,updated_at=? WHERE id=? AND hidden=0 AND status='running'", (now()+delay,now(),job_id))

    def view_budget(self, account_id=None):
        if account_id is None:
            account=self.account()
            account_id=account['user_id'] if account else ''
        stamp=now()
        cutoff=stamp-WINDOW_SECONDS
        # One story consumes one place even if an old checkpoint contains both
        # an intent and its confirmation. Job counters use different units.
        rows=self.all('''SELECT viewed_at stamp,1 confirmed FROM views
            WHERE account_id=? AND viewed_at>?
            UNION ALL SELECT a.created_at stamp,0 confirmed FROM view_attempts a
            WHERE a.account_id=? AND a.created_at>?
            AND NOT EXISTS(SELECT 1 FROM views v WHERE v.account_id=a.account_id
                AND v.user_id=a.user_id AND v.story_id=a.story_id AND v.viewed_at>?)
            ORDER BY stamp''',(account_id,cutoff,account_id,cutoff,cutoff))
        used=len(rows)
        confirmed=sum(row['confirmed'] for row in rows)
        deadline=max(stamp+1,rows[used-VIEW_LIMIT_24H]['stamp']+WINDOW_SECONDS+1) if used>=VIEW_LIMIT_24H else 0
        return {'scope':'account','window_seconds':WINDOW_SECONDS,'limit':VIEW_LIMIT_24H,
                'confirmed':confirmed,'unconfirmed':used-confirmed,'used':used,
                'remaining':max(0,VIEW_LIMIT_24H-used),'next_available_at':deadline}

    def reaction_budget(self, account_id):
        from .reaction_limits import attempt_timestamps
        stamp=now()
        timestamps=attempt_timestamps(self,account_id,stamp-WINDOW_SECONDS)
        used=len(timestamps)
        deadline=max(stamp+1,timestamps[used-REACTION_LIMIT_24H]+WINDOW_SECONDS+1) if used>=REACTION_LIMIT_24H else 0
        return {'limit':REACTION_LIMIT_24H,'used':used,'remaining':max(0,REACTION_LIMIT_24H-used),'next_available_at':deadline}

    def view_limit_deadline(self, account_id):
        return self.view_budget(account_id)['next_available_at'] or now()

    def resume_daily_limits(self):
        rows=self.all("SELECT * FROM jobs WHERE kind IN ('view','masslook') AND status IN ('waiting','paused') AND pause_reason='daily_limit'")
        if not rows:return
        account=self.account()
        if not account:return
        budgets={}
        for row in rows:
            kind='reactions' if json.loads(row['payload']).get('phase')=='reactions' else 'views'
            if kind not in budgets:
                budgets[kind]=self.reaction_budget(account['user_id']) if kind=='reactions' else self.view_budget(account['user_id'])
            budget=budgets[kind]
            if not budget['remaining']:continue
            # Reprice existing 200/day waits after an upgrade. Conditional writes
            # preserve a concurrent manual pause; claim() still enforces FloodWait.
            self.execute("""UPDATE jobs SET status='queued',pause_reason='',next_run=?,message=?,updated_at=?
                WHERE id=? AND status=? AND pause_reason='daily_limit' AND next_run=?""",
                (now(),'В суточном лимите аккаунта есть место. Продолжаем автоматически.',now(),row['id'],row['status'],row['next_run']))

    def resume_automatic(self):
        """Called only after the worker has a ready, successfully flushed store.

        Explicit user/account pauses stay stopped. Unknown effects are skipped,
        never resent. The exact old messages migrate the already-paused queue.
        """
        old_negative={'Telegram не подтвердил регистрацию просмотров. Они не включены в счётчик.',
                      'Telegram не подтвердил просмотр. Счётчик не увеличен.'}
        old_unknown={'Ответ на просмотр не получен. Счётчик не увеличен; повтор исключён до проверки.',
                     'Результат реакции не подтверждён. При продолжении она будет пропущена.'}
        self.resume_daily_limits()
        for row in self.all("SELECT * FROM jobs WHERE status='paused' AND kind IN ('view','masslook')"):
            payload=json.loads(row['payload'])
            message=row['message']
            if row['pause_reason']=='storage_error':
                # Retry only interrupted reads. Explicit pauses and unknown
                # Telegram writes still require their existing review flow.
                if (row['kind']=='masslook' and payload.get('phase','gather') in ('gather','check')
                        and not payload.get('uncertain') and not payload.get('sending')
                        and row['next_run']<=now()):
                    self.execute("""UPDATE jobs SET status='queued',pause_reason='',retries=0,
                        message='Облачное сохранение восстановлено. Поиск продолжен автоматически.',updated_at=?
                        WHERE id=? AND status='paused' AND pause_reason='storage_error'""",(now(),row['id']))
                continue
            if row['pause_reason']=='storage' and row['next_run']>now():continue
            legacy=not row['pause_reason'] and message in old_negative|old_unknown
            if row['pause_reason'] not in ('storage','uncertain_view') and not legacy:
                if not row['pause_reason'] and message=='Достигнут внутренний лимит: 200 историй за 24 часа.':
                    account=self.account()
                    if account:self._resume_legacy_limit(row,self.view_limit_deadline(account['user_id']),'Ожидаем освобождения суточного лимита. Продолжим автоматически.')
                elif not row['pause_reason'] and message=='Достигнут внутренний лимит: 200 реакций за 24 часа.':
                    oldest=self.one("SELECT MIN(updated_at) stamp FROM reaction_tasks WHERE status IN ('done','sending','uncertain') AND updated_at>?",(now()-86400,))['stamp']
                    self._resume_legacy_limit(row,max(now(),(oldest or now()-86400)+86401),'Ожидаем освобождения лимита реакций. Продолжим автоматически.')
                continue
            if legacy and message in old_negative and not payload.get('uncertain'):
                # The old negative-ACK branch removed its intent without moving
                # the cursor. Retain a conservative no-repeat record for it.
                position=payload.get('position',0)
                ids=payload.get('user_ids',[])
                person=self.one('SELECT stories FROM people WHERE user_id=?',(ids[position],)) if position<len(ids) else None
                account=self.account()
                if person and account:
                    for story in json.loads(person['stories']):
                        self.execute('INSERT OR IGNORE INTO view_attempts VALUES(?,?,?,?)',
                                     (account['user_id'],ids[position],story['id'],now()))
                payload['position']=position+1
            self.execute("""UPDATE jobs SET status='queued',payload=?,pause_reason='',message=?,updated_at=?
                WHERE id=? AND status='paused' AND pause_reason=? AND message=?""",
                (json.dumps(payload),'Очередь продолжена автоматически. Неподтверждённые действия пропускаются без повтора.',
                 now(),row['id'],row['pause_reason'],row['message']))

    def _resume_legacy_limit(self,row,deadline,message):
        self.execute("""UPDATE jobs SET status='waiting',pause_reason='daily_limit',next_run=?,message=?,updated_at=?
            WHERE id=? AND status='paused' AND pause_reason='' AND message=?""",
            (deadline,message,now(),row['id'],row['message']))

    def recover(self):
        self.execute("""INSERT OR IGNORE INTO account_safety(account_id,status,code,message)
            SELECT user_id,'restricted','ACCOUNT_CHECK_REQUIRED','Ранее аккаунт был остановлен. Проверьте восстановление в разделе «Разморозка».'
            FROM account WHERE EXISTS(SELECT 1 FROM jobs WHERE status='paused' AND pause_reason='account')""")
        self.adopt_source_imports()
        # Older read-checkpoint timeouts backed off for fifteen minutes. Only
        # shorten those safe read waits; Telegram waits and unknown writes win.
        stamp=now()
        self.execute("""UPDATE jobs SET next_run=?,updated_at=?
            WHERE hidden=0 AND kind='masslook' AND status='waiting'
            AND pause_reason IN ('storage','storage_recovery') AND next_run>?
            AND COALESCE(json_extract(payload,'$.phase'),'gather') IN ('gather','check')
            AND json_type(payload,'$.uncertain') IS NULL
            AND json_type(payload,'$.sending') IS NULL
            AND NOT EXISTS(SELECT 1 FROM reaction_tasks r WHERE r.job_id=jobs.id
                AND r.status IN ('sending','uncertain'))""",
            (stamp+READ_SAVE_RETRY_MAX_SECONDS,stamp,stamp+READ_SAVE_RETRY_MAX_SECONDS))
        # A wait computed with the former daily default may be stale. Retain
        # actual usage, explicit settings, Telegram deadlines and manual pauses.
        if self.one("""SELECT 1 FROM jobs WHERE hidden=0 AND status='waiting'
                AND pause_reason='discovery_budget' AND next_run>?
                AND NOT EXISTS(SELECT 1 FROM runtime WHERE key='discovery_day_limit') LIMIT 1""",(now(),)):
            from .discovery import state as discovery_state
            budget=discovery_state(self)
            if budget['available']:
                stamp=now()
                self.execute("""UPDATE jobs SET next_run=MAX(?,COALESCE(
                    (SELECT value FROM runtime WHERE key='telegram_wait_until'),0)),updated_at=?
                    WHERE hidden=0 AND status='waiting' AND pause_reason='discovery_budget' AND next_run>?""",
                    (stamp,stamp,stamp))
        # Discovery/checking has no Telegram side effect. Preserve deliberate
        # user pauses, but resume safe read steps interrupted by a server restart.
        self.execute("""UPDATE jobs SET status='queued',message='Поиск историй продолжен после перезапуска.',updated_at=?
                        WHERE status='running' AND kind='masslook'
                        AND json_extract(payload,'$.phase') IN ('gather','check')
                        AND json_type(payload,'$.uncertain') IS NULL
                        AND NOT EXISTS(SELECT 1 FROM reaction_tasks r WHERE r.job_id=jobs.id AND r.status='sending')""",(now(),))
        self.execute("UPDATE reaction_tasks SET status='uncertain',message='Сервер перезапущен до подтверждения реакции.' WHERE status='sending'")
        # Durable view intents survive a crash. Continue through the skip branch;
        # a restart does not require a click and never resends an unknown effect.
        for row in self.all("SELECT * FROM jobs WHERE status='running' AND kind IN ('view','masslook')"):
            payload=json.loads(row['payload'])
            unconfirmed=row['unconfirmed']
            if payload.get('uncertain') and not payload['uncertain'].get('counted'):
                payload['uncertain']['counted']=True
                unconfirmed+=1
            self.execute("""UPDATE jobs SET status='queued',payload=?,unconfirmed=?,message=?,updated_at=?
                WHERE id=? AND status='running'""",(json.dumps(payload),unconfirmed,
                'Задание восстановлено после перезапуска. Неподтверждённые действия пропускаются без повтора.',now(),row['id']))
        self.execute("UPDATE jobs SET status='queued',updated_at=? WHERE status='running' AND kind IN ('scan','people_import')", (now(),))
        self.execute("""UPDATE jobs SET status=CASE WHEN json_type(payload,'$.sending') IS NULL THEN 'queued' ELSE 'paused' END,
                        message=CASE WHEN json_type(payload,'$.sending') IS NULL THEN 'Перенос постов продолжен после перезапуска.'
                        ELSE 'Пост мог быть отправлен. При продолжении пропустим его без повтора.' END,updated_at=?
                        WHERE status='running' AND kind='channel_posts'""",(now(),))
        self.cleanup_terminal_masslook()

    def adopt_source_imports(self):
        """Wrap existing file queues without restarting or duplicating their jobs."""
        with self.connect() as c:
            for imported in c.execute('SELECT * FROM source_imports').fetchall():
                rows=c.execute('''SELECT j.id,j.status,s.ref,s.mode,s.max_users,j.payload FROM source_import_jobs m
                    JOIN jobs j ON j.id=m.job_id LEFT JOIN sources s ON s.id=j.source_id
                    WHERE m.import_id=? AND j.kind='masslook' ORDER BY j.created_at,j.rowid''',(imported['id'],)).fetchall()
                if not rows:continue
                task_id='legacy_'+imported['id']
                first=rows[0]
                delay=json.loads(first['payload']).get('delay',15)
                c.execute('INSERT OR IGNORE INTO masslook_tasks(id,request_id,fingerprint,name,filename,mode,max_users,delay,status,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)',
                    (task_id,task_id,imported['fingerprint'],'Ранее загруженные чаты','Список из предыдущей версии',
                     first['mode'] or 'members',first['max_users'] or 5000,delay,
                     'cancelled' if all(r['status']=='cancelled' for r in rows) else 'active',imported['created_at'],now()))
                for position,row in enumerate(rows):
                    c.execute('INSERT OR IGNORE INTO masslook_task_jobs VALUES(?,?,?,?)',
                        (task_id,row['id'],row['ref'] or 'Удалённый чат',position))

    def public_job(self, row):
        return {k: v for k,v in row.items() if k not in ('payload','hidden')}

    def public_person(self, row):
        stories = [s for s in json.loads(row['stories']) if s['expires'] > now()]
        return {k:v for k,v in row.items() if k not in ('peer','stories','is_transient')} | {
            'stories_count':len(stories), 'expires_at':max((s['expires'] for s in stories),default=None)}

    def save_person(self, person, source_id, job_id):
        return self.save_people([person],source_id,job_id)

    def save_people(self, people, source_id, job_id, limit=None):
        with self.connect() as c:
            count=c.execute('SELECT COUNT(*) n FROM job_people WHERE job_id=?',(job_id,)).fetchone()['n']
            for person in people:
                if limit is not None and count>=limit:
                    break
                c.execute('''INSERT INTO people(user_id,name,username,peer,created_at) VALUES(?,?,?,?,?)
                         ON CONFLICT(user_id) DO UPDATE SET name=excluded.name,username=excluded.username,peer=excluded.peer,is_transient=0''',
                      (person['user_id'],person['name'],person.get('username'),person['peer'],now()))
                c.execute('INSERT OR IGNORE INTO source_people VALUES(?,?)', (source_id,person['user_id']))
                count+=c.execute('INSERT OR IGNORE INTO job_people(job_id,user_id) VALUES(?,?)', (job_id,person['user_id'])).rowcount
            return count

    def viewed_ids(self, account_id, user_id):
        return {r['story_id'] for r in self.all('''SELECT story_id FROM views WHERE account_id=? AND user_id=?
                                                 UNION SELECT story_id FROM view_attempts WHERE account_id=? AND user_id=?''',
                                               (account_id,user_id,account_id,user_id))}

    def confirmed_viewed_ids(self,account_id,user_id):
        return {r['story_id'] for r in self.all('SELECT story_id FROM views WHERE account_id=? AND user_id=?',
                                               (account_id,user_id))}

    def view_counts(self,account_id,user_ids):
        if not user_ids:return {}
        placeholders=','.join('?' for _ in user_ids)
        rows=self.all(f'''SELECT user_id,0 AS pending,COUNT(*) AS n FROM views
                         WHERE account_id=? AND user_id IN ({placeholders}) GROUP BY user_id
                         UNION ALL
                         SELECT a.user_id,1 AS pending,COUNT(*) AS n FROM view_attempts a
                         WHERE a.account_id=? AND a.user_id IN ({placeholders})
                         AND NOT EXISTS(SELECT 1 FROM views v WHERE v.account_id=a.account_id
                                        AND v.user_id=a.user_id AND v.story_id=a.story_id)
                         GROUP BY a.user_id''',[account_id,*user_ids,account_id,*user_ids])
        result={}
        for row in rows:result.setdefault(row['user_id'],[0,0])[row['pending']]=row['n']
        return result

    def cleanup_masslook(self,job_id,user_ids=None,*,final=False):
        with self.connect() as c:
            if user_ids is not None:
                c.executemany('DELETE FROM job_people WHERE job_id=? AND user_id=?',[(job_id,uid) for uid in user_ids])
            if final:
                c.execute('DELETE FROM job_people WHERE job_id=?',(job_id,))
                c.execute('DELETE FROM masslook_seen WHERE job_id=?',(job_id,))
            c.execute('''DELETE FROM people WHERE is_transient=1
                         AND NOT EXISTS(SELECT 1 FROM job_people jp WHERE jp.user_id=people.user_id)
                         AND NOT EXISTS(SELECT 1 FROM source_people sp WHERE sp.user_id=people.user_id)''')

    def cleanup_terminal_masslook(self):
        with self.connect() as c:
            final="SELECT id FROM jobs WHERE kind='masslook' AND status IN ('done','cancelled')"
            c.execute('DELETE FROM job_people WHERE job_id IN ('+final+')')
            c.execute('DELETE FROM masslook_seen WHERE job_id IN ('+final+')')
            c.execute('''DELETE FROM people WHERE is_transient=1
                AND NOT EXISTS(SELECT 1 FROM job_people jp WHERE jp.user_id=people.user_id)
                AND NOT EXISTS(SELECT 1 FROM source_people sp WHERE sp.user_id=people.user_id)''')
