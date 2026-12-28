"""Account-local workspaces inside the existing encrypted checkpoint."""
import asyncio
import re
import sqlite3
import threading
from contextlib import contextmanager
from functools import lru_cache
from pathlib import Path

from .db import DB

MAX_ACCOUNTS = 50
# The new slots are for account management only. Do not start additional
# background workers or change queue concurrency on upgrade.
QUEUE_SLOTS = 30
SCOPED_TABLES = frozenset({
    'account', 'account_profile', 'sources', 'people', 'source_people',
    'jobs', 'job_people', 'views', 'view_attempts', 'events', 'runtime',
    'source_imports', 'source_import_jobs', 'people_imports',
    'reaction_tasks', 'reaction_send_attempts', 'channel_requests', 'channels', 'masslook_seen',
    'masslook_tasks', 'masslook_task_jobs', 'account_safety', 'account_appeals',
    'discovery_usage', 'discovery_cache', 'profile_generations',
})
SCOPED_INDEXES = frozenset({
    'jobs_queue', 'jobs_source_created', 'job_people_unchecked',
    'views_recent', 'view_attempts_recent', 'reaction_tasks_pending', 'reaction_tasks_recent',
    'reaction_send_attempts_recent', 'reaction_send_attempts_story', 'people_transient',
})
_NAMES = SCOPED_TABLES | SCOPED_INDEXES
_IDENTIFIER = re.compile(r'\b(?:' + '|'.join(sorted(_NAMES, key=len, reverse=True)) + r')\b', re.I)
_QUOTED = re.compile(r"""('(?:''|[^'])*'|"[^"]*"|`[^`]*`|\[[^\]]*\])""")


def account_slot(value):
    if type(value) is not int or not 1 <= value <= MAX_ACCOUNTS:
        raise ValueError(f'Аккаунт: выберите номер от 1 до {MAX_ACCOUNTS}.')
    return value


def scoped_sql(sql, slot):
    account_slot(slot)
    if slot == 1:
        return sql
    return _scoped_sql_cached(sql, slot)


@lru_cache(maxsize=2048)
def _scoped_sql_cached(sql, slot):
    prefix = f'account_{slot}_'
    tokens = re.findall(r"""'(?:''|[^'])*'|"(?:[^"]|"")*"|`(?:[^`]|``)*`|\[[^\]]*\]|[A-Za-z_][A-Za-z0-9_]*|\s+|.""", sql, re.S)
    significant = [i for i, token in enumerate(tokens) if not token.isspace()]
    for position, index in enumerate(significant):
        token = tokens[index]
        if token.startswith("'"):
            continue
        quoted = token[:1] in ('"', '`', '[')
        name = token[1:-1] if quoted else token
        if name.casefold() not in _NAMES:
            continue
        before = tokens[significant[position-1]].upper() if position else ''
        after = tokens[significant[position+1]] if position+1 < len(significant) else ''
        prior = [tokens[j].upper() for j in significant[max(0,position-4):position]]
        table_position = before in {'FROM','JOIN','INTO','UPDATE','REFERENCES','TABLE','INDEX'}
        table_position |= prior in (['TABLE','IF','NOT','EXISTS'], ['INDEX','IF','NOT','EXISTS'])
        table_position |= before == 'ON' and after == '('
        table_position |= before == '(' and position > 1 and tokens[significant[position-2]].upper() == 'TABLE_INFO'
        if table_position or after == '.':
            replacement = prefix + name.casefold()
            tokens[index] = token[0] + replacement + token[-1] if quoted else replacement
    return ''.join(tokens)


class ScopedCursor(sqlite3.Cursor):
    def execute(self, sql, parameters=(), /):
        return super().execute(scoped_sql(sql, self.connection.slot), parameters)

    def executemany(self, sql, parameters, /):
        return super().executemany(scoped_sql(sql, self.connection.slot), parameters)

    def executescript(self, sql, /):
        return super().executescript(scoped_sql(sql, self.connection.slot))


class ScopedConnection(sqlite3.Connection):
    slot = 1

    def cursor(self, factory=ScopedCursor):
        return super().cursor(factory=factory)

    def execute(self, sql, parameters=(), /):
        return super().execute(scoped_sql(sql, self.slot), parameters)

    def executemany(self, sql, parameters, /):
        return super().executemany(scoped_sql(sql, self.slot), parameters)

    def executescript(self, sql, /):
        return super().executescript(scoped_sql(sql, self.slot))


class _ReadConnection:
    """One read-only SQLite handle per hub, never a cache of query results."""
    def __init__(self, path):
        self.uri = Path(path).resolve().as_uri() + '?mode=ro'
        self.lock = threading.Lock()
        self.connection = None

    def read(self, slot, sql, params):
        # A busy panel request must not make the event loop wait on its lock.
        if not self.lock.acquire(blocking=False):
            return None
        try:
            if self.connection is None:
                conn = sqlite3.connect(self.uri, uri=True, timeout=10,
                                       check_same_thread=False, isolation_level=None)
                conn.row_factory = sqlite3.Row
                conn.execute('PRAGMA query_only=ON')
                self.connection = conn
            # No mutable slot on this connection. Exhaust the cursor before
            # releasing the lock so the next SELECT sees new commits.
            cursor = self.connection.execute(scoped_sql(sql, slot), params)
            try:
                return [dict(row) for row in cursor.fetchall()]
            finally:
                cursor.close()
        finally:
            self.lock.release()

    def close(self):
        with self.lock:
            if self.connection is not None:
                self.connection.close()
                self.connection = None


def existing_slots(c):
    """Read the actual namespaces in the caller's transaction, including restored ones."""
    rows = c.execute("SELECT name FROM sqlite_master WHERE type='table' AND name GLOB 'account_*_account'")
    names = {r[0] for r in rows}
    return (1, *(n for n in range(2, MAX_ACCOUNTS + 1) if f'account_{n}_account' in names))


class _Connections:
    """Reuse a few idle handles. A checked out handle always has exactly one owner."""
    def __init__(self):
        self.lock = threading.Lock()
        self.idle = []
        self.epoch = 0
        self.schema_lock = threading.RLock()
        self.provisioned = frozenset()

    def take(self):
        with self.lock:
            return self.epoch, self.idle.pop() if self.idle else None

    def put(self, epoch, conn):
        with self.lock:
            if epoch == self.epoch and len(self.idle) < 3:
                self.idle.append(conn)
                return
        conn.close()

    def close(self):
        with self.lock:
            self.epoch += 1
            old, self.idle = self.idle, []
        for conn in old:
            conn.close()


class _EmptyProfile(DB):
    """Provide normal defaults for the state page without growing the live file."""
    def __init__(self, slot, connection):
        self.slot = slot
        self.connection = connection
        connection.row_factory = sqlite3.Row
        self.initialize_schema()
        connection.execute('PRAGMA query_only=ON')

    def connect(self):
        return self.connection


class AccountDB(DB):
    def __init__(self, path: Path, slot=1, *, schema_ready=False, pool=None):
        self.slot = account_slot(slot)
        self._reader = None
        self._pool = pool
        if schema_ready:
            self.path = Path(path)
            self.on_change = None
        else:
            super().__init__(path)

    def initialize_schema(self):
        super().initialize_schema()
        if self.slot == 1:
            from .proxies import create_proxy_schema
            create_proxy_schema(self)
            # Restore every existing namespace. Do not reserve pages for the
            # extra twenty slots in a full legacy checkpoint.
            with self.connect() as c:
                slots = frozenset(existing_slots(c)).union(range(1, QUEUE_SLOTS + 1))
            for slot in sorted(slots - {1}):
                AccountDB(self.path, slot, pool=self._pool)
            from .fleet_safety import install
            install(self)
            if self._pool:
                self._pool.provisioned = slots

    @property
    def provisioned(self):
        return not self._pool or self.slot <= QUEUE_SLOTS or self.slot in self._pool.provisioned

    @contextmanager
    def panel_state(self):
        if self.provisioned:
            yield self
            return
        preview = sqlite3.connect(':memory:')
        try:
            yield _EmptyProfile(self.slot, preview)
        finally:
            preview.close()

    def claim(self):
        if self.slot <= QUEUE_SLOTS:
            return super().claim()
        return None

    def _ensure_slot(self):
        if self.provisioned:
            return
        from .checkpoint_codec import MAX_DATABASE
        from .snapshot import SnapshotError
        with self._pool.schema_lock:
            if self.provisioned:
                return
            root = AccountDB(self.path, 1, schema_ready=True, pool=self._pool)
            with root.connect() as c:
                pages = c.execute('PRAGMA page_count').fetchone()[0]
                size = c.execute('PRAGMA page_size').fetchone()[0]
                if pages * size > MAX_DATABASE - 1024 * 1024:
                    raise SnapshotError('Недостаточно места для нового слота. Проверьте размер базы в разделе «Аккаунты».')
            # The temporary initializer never recursively provisions itself.
            AccountDB(self.path, self.slot)
            from .fleet_safety import install
            install(root)
            self._pool.provisioned = self._pool.provisioned | {self.slot}
            if self.on_change:
                self.on_change()

    def all(self, sql, params=()):
        if self._reader is not None and sql.lstrip()[:6].upper() == 'SELECT':
            if not self.provisioned and scoped_sql(sql, self.slot) != sql:
                self._ensure_slot()
            rows = self._reader.read(self.slot, sql, params)
            if rows is not None:
                return rows
        return super().all(sql, params)

    @contextmanager
    def connect(self):
        if self._reader is not None:
            self._ensure_slot()
        pool = self._pool
        epoch, c = pool.take() if pool else (0, None)
        if c is None:
            c = sqlite3.connect(self.path, timeout=10, factory=ScopedConnection,
                                check_same_thread=not bool(pool))
            c.row_factory = sqlite3.Row
            c.execute('PRAGMA foreign_keys=ON')
        c.slot = self.slot
        try:
            changes = c.total_changes
            yield c
            c.commit()
            if c.total_changes != changes and self.on_change:
                self.on_change()
        except BaseException:
            try:
                c.rollback()
            finally:
                c.close()
            raise
        else:
            if pool:
                c.slot = 1
                pool.put(epoch, c)
            else:
                c.close()


class AccountHub:
    def __init__(self, path, cipher, gateway_factory, worker_factory, storage_factory=None):
        self._pool = _Connections()
        root = AccountDB(Path(path), 1, pool=self._pool)
        self.databases = {1: root}
        self.databases.update({slot: AccountDB(Path(path), slot, schema_ready=True, pool=self._pool) for slot in range(2, MAX_ACCOUNTS + 1)})
        self._reader = _ReadConnection(root.path)
        for db in self.databases.values():
            db._reader = self._reader
        self.storage = storage_factory(root) if storage_factory else None
        if self.storage:
            for db in self.databases.values():
                db.on_change = self.storage.changed
        self.gateways = {slot: gateway_factory(db, cipher) for slot, db in self.databases.items()}
        from .proxies import ProxyStore
        self.proxy_store=ProxyStore(root,cipher)
        for slot,gateway in self.gateways.items():
            gateway.proxy_provider=lambda slot=slot:self.proxy_store.connection(slot)
        self.workers = {
            slot: worker_factory(db, self.gateways[slot], self.storage)
            for slot, db in self.databases.items() if slot <= QUEUE_SLOTS
        }
        self.import_lock = asyncio.Lock()
        from contextvars import ContextVar
        self._active = ContextVar('zavod_active_account', default=1)

    def bind(self, slot):
        return self._active.set(account_slot(slot))

    def reset(self, token):
        self._active.reset(token)

    def public_accounts(self):
        accounts = []
        for slot, db in self.databases.items():
            if not db.provisioned:
                continue
            account = db.public_account()
            if account:
                accounts.append(account | {'slot': slot})
        return accounts

    def find_user(self, user_id):
        return next((account for account in self.public_accounts() if account['user_id'] == str(user_id)), None)

    async def close(self):
        try:
            await asyncio.gather(*(gateway.close() for gateway in self.gateways.values()))
        finally:
            self._reader.close()
            self._pool.close()

    def proxy(self, collection):
        if collection not in ('databases', 'gateways', 'workers'):
            raise ValueError('Unknown account collection')
        return AccountProxy(self, collection)


class AccountProxy:
    __slots__ = ('_hub', '_collection')

    def __init__(self, hub, collection):
        object.__setattr__(self, '_hub', hub)
        object.__setattr__(self, '_collection', collection)

    def _target(self):
        return getattr(self._hub, self._collection)[self._hub._active.get()]

    def __getattr__(self, name):
        return getattr(self._target(), name)

    def __setattr__(self, name, value):
        setattr(self._target(), name, value)
