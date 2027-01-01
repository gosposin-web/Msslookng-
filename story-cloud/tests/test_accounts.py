import asyncio
import inspect
import json
import re
import sqlite3

import pytest

from app.accounts import AccountDB, AccountHub, SCOPED_TABLES, account_slot, scoped_sql
from app.db import DB, now


def add_account(db, user_id):
    db.execute('INSERT INTO account VALUES(1,?,?,?,?,?)',
               (str(user_id), 'Synthetic account', 'test_account',
                b'synthetic-encrypted-credential', now()))


def test_legacy_account_and_audience_stay_in_slot_one(tmp_path):
    path = tmp_path / 'state.sqlite3'
    legacy = DB(path)
    add_account(legacy, 90001)
    legacy.execute('INSERT INTO people(user_id,name,username,peer,created_at) VALUES(?,?,?,?,?)',
                   ('12345', 'Synthetic person', 'test_person', b'synthetic-peer', now()))
    legacy.create_job('view', {'user_ids': ['12345'], 'position': 0, 'delay': 15})
    root = AccountDB(path)
    assert root.account()['user_id'] == '90001'
    assert root.one('SELECT COUNT(*) n FROM people')['n'] == 1
    assert root.one('SELECT COUNT(*) n FROM jobs')['n'] == 1
    for slot in range(2, 31):
        other = AccountDB(path, slot)
        assert other.account() is None
        assert other.one('SELECT COUNT(*) n FROM people')['n'] == 0
        assert other.one('SELECT COUNT(*) n FROM jobs')['n'] == 0


def test_seventy_five_workspaces_allow_identical_target_and_source_ids(tmp_path):
    path = tmp_path / 'state.sqlite3'
    for slot in range(1, 76):
        db = AccountDB(path, slot)
        add_account(db, 90000 + slot)
        db.execute('INSERT INTO sources VALUES(?,?,?,?,?,?)',
                   ('same-source-id', '@test_group', 'Group ' + str(slot), 'members', slot, now()))
        db.execute('INSERT INTO people(user_id,name,username,peer,created_at) VALUES(?,?,?,?,?)',
                   ('12345', 'Person ' + str(slot), 'test_person', b'synthetic-peer', now()))
        db.execute('INSERT INTO source_people VALUES(?,?)', ('same-source-id', '12345'))
    for slot in range(1, 76):
        db = AccountDB(path, slot)
        assert db.account()['user_id'] == str(90000 + slot)
        assert db.one('SELECT * FROM sources')['max_users'] == slot
        assert db.one('SELECT * FROM people')['name'] == 'Person ' + str(slot)
    AccountDB(path, 2).execute('DELETE FROM people')
    assert AccountDB(path, 2).one('SELECT COUNT(*) n FROM people')['n'] == 0
    assert AccountDB(path, 1).one('SELECT COUNT(*) n FROM people')['n'] == 1


def test_jobs_and_telegram_wait_are_account_local(tmp_path):
    path = tmp_path / 'state.sqlite3'
    first, second = AccountDB(path, 1), AccountDB(path, 2)
    one = first.create_job('scan', {'phase': 'gather'})
    two = second.create_job('scan', {'phase': 'gather'})
    first.execute("INSERT INTO runtime VALUES('telegram_wait_until',?)", (now() + 100,))
    assert first.claim() is None
    assert second.claim() == two
    assert second.job(one) is None
    assert first.job(two) is None


def test_panel_login_is_shared_but_account_data_is_not(tmp_path):
    path = tmp_path / 'state.sqlite3'
    first, fifth = AccountDB(path, 1), AccountDB(path, 5)
    first.execute('INSERT INTO logins VALUES(?,?,?)', ('synthetic-token-hash', 'synthetic-csrf', now() + 100))
    assert fifth.one('SELECT * FROM logins')['csrf'] == 'synthetic-csrf'
    add_account(first, 90001)
    assert fifth.account() is None


def test_identifiers_are_scoped_without_changing_literals_or_parameters(tmp_path):
    db = AccountDB(tmp_path / 'state.sqlite3', 4)
    add_account(db, 90004)
    with db.connect() as c:
        row = c.execute("SELECT 'account' AS literal,user_id FROM account").fetchone()
        assert row['literal'] == 'account' and row['user_id'] == '90004'
        assert c.cursor().execute('SELECT user_id FROM "account"').fetchone()['user_id'] == '90004'
        assert c.cursor().execute('SELECT user_id FROM [account]').fetchone()['user_id'] == '90004'
        c.execute('UPDATE account SET name=?', ('people',))
    assert db.account()['name'] == 'people'
    assert scoped_sql("SELECT 'people and jobs', people.user_id FROM people", 2) == (
        "SELECT 'people and jobs', account_2_people.user_id FROM account_2_people")


def test_backup_preserves_all_seventy_five_accounts(tmp_path):
    path, backup = tmp_path / 'state.sqlite3', tmp_path / 'backup.sqlite3'
    root = AccountDB(path)
    for slot in range(1, 76):
        add_account(AccountDB(path, slot), 90000 + slot)
    target = sqlite3.connect(backup)
    try:
        with root.connect() as source:
            source.backup(target)
    finally:
        target.close()
    restored = AccountDB(backup)
    assert restored.account()['user_id'] == '90001'
    for slot in range(1, 76):
        assert AccountDB(backup, slot).account()['user_id'] == str(90000 + slot)


def test_legacy_restore_recreates_other_namespaces(tmp_path):
    path, old_path = tmp_path / 'state.sqlite3', tmp_path / 'older.sqlite3'
    root = AccountDB(path)
    add_account(DB(old_path), 80001)
    with sqlite3.connect(old_path) as source, sqlite3.connect(path) as target:
        source.backup(target)
    root.initialize_schema()
    assert root.account()['user_id'] == '80001'
    assert AccountDB(path, 5).account() is None
    assert AccountDB(path, 5).one('SELECT COUNT(*) n FROM people')['n'] == 0


def test_isolation_inventory_covers_the_existing_schema():
    tables = set(re.findall(r'CREATE TABLE IF NOT EXISTS (\w+)', inspect.getsource(DB.initialize_schema)))
    assert tables - {'logins', 'login_failures'} <= SCOPED_TABLES


@pytest.mark.parametrize('value', [0, 76, -1, True, '2', 1.5, None])
def test_invalid_slots_are_rejected(value):
    with pytest.raises(ValueError):
        account_slot(value)


def test_cached_sql_keeps_all_seventy_five_scopes_distinct_and_never_accepts_boolean_slot():
    sql="SELECT 'people' AS literal,people.user_id FROM people WHERE user_id=?"
    for _ in range(3):
        for slot in range(2,76):
            result=scoped_sql(sql,slot)
            assert result==f"SELECT 'people' AS literal,account_{slot}_people.user_id FROM account_{slot}_people WHERE user_id=?"
    scoped_sql(sql,1)
    with pytest.raises(ValueError):scoped_sql(sql,True)


def test_hub_initializes_each_account_schema_once_and_restores_existing_high_slots(tmp_path,monkeypatch):
    from types import SimpleNamespace
    original=AccountDB.initialize_schema;calls=[]
    def track(db):calls.append(db.slot);return original(db)
    monkeypatch.setattr(AccountDB,'initialize_schema',track)
    path=tmp_path/'hub.sqlite3'
    hub=AccountHub(path,None,lambda *args:SimpleNamespace(),lambda *args:None)
    assert sorted(calls)==list(range(1,31))
    add_account(hub.databases[30],90030);hub.databases[30].create_job('scan',{'phase':'gather'})
    calls.clear();hub=AccountHub(path,None,lambda *args:SimpleNamespace(),lambda *args:None)
    assert sorted(calls)==list(range(1,31))
    assert hub.databases[30].account()['user_id']=='90030' and len(hub.databases[30].all('SELECT * FROM jobs'))==1


class Gateway:
    def __init__(self, db, cipher):
        self.db = db
        self.import_stage = ''
        self.lock = asyncio.Lock()
        self.closed = False

    async def close(self):
        self.closed = True


class Worker:
    def __init__(self, db, gateway, storage):
        self.db, self.gateway, self.storage = db, gateway, storage


class Storage:
    def __init__(self, db):
        self.db = db
        self.revision = 0

    def changed(self):
        self.revision += 1


@pytest.mark.asyncio
async def test_panel_reader_reuses_one_handle_and_sees_commits_and_restores(tmp_path, monkeypatch):
    hub = AccountHub(tmp_path / 'state.sqlite3', None, Gateway, Worker, Storage)
    first, last = hub.databases[1], hub.databases[30]
    add_account(first, 90001)
    add_account(last, 90030)
    original, opens = sqlite3.connect, []

    def track(*args, **kwargs):
        opens.append(args[0])
        return original(*args, **kwargs)

    monkeypatch.setattr(sqlite3, 'connect', track)
    try:
        before = hub.storage.revision
        assert [row['slot'] for row in hub.public_accounts()] == [1, 30]
        assert last.account()['user_id'] == '90030'
        assert len(opens) == 1 and hub.storage.revision == before
        assert not hub._reader.connection.in_transaction
        with pytest.raises(sqlite3.OperationalError, match='readonly'):
            hub._reader.connection.execute('DELETE FROM account')
        backup = original(':memory:')
        try:
            with first.connect() as conn:
                conn.backup(backup)
            last.execute("UPDATE account SET name='new name'")
            assert hub.storage.revision == before + 1
            assert last.account()['name'] == 'new name'
            assert first.account()['name'] == 'Synthetic account'
            with first.connect() as conn:
                backup.backup(conn)
            assert last.account()['name'] == 'Synthetic account'
        finally:
            backup.close()
        await hub.close()
        assert hub._reader.connection is None
        assert last.account()['user_id'] == '90030'
    finally:
        await hub.close()


@pytest.mark.asyncio
async def test_parallel_panel_reads_do_not_switch_slots_or_wait_on_busy_reader(tmp_path):
    hub = AccountHub(tmp_path / 'state.sqlite3', None, Gateway, Worker)
    try:
        for slot in (1, 30):
            add_account(hub.databases[slot], 90000 + slot)
        def read(slot):
            return hub.databases[slot].one('SELECT user_id FROM account WHERE id=?', (1,))['user_id']
        with hub._reader.lock:
            assert await asyncio.wait_for(asyncio.to_thread(read, 30), 2) == '90030'
        slots = [1, 30] * 8
        results = await asyncio.gather(*(asyncio.to_thread(read, slot) for slot in slots))
        assert results == [str(90000 + slot) for slot in slots]
    finally:
        await hub.close()


def test_context_switch_keeps_workers_and_mutable_fields_isolated(tmp_path):
    hub = AccountHub(tmp_path / 'state.sqlite3', None, Gateway, Worker, Storage)
    db, gateway = hub.proxy('databases'), hub.proxy('gateways')
    add_account(db, 90001)
    token = hub.bind(2)
    try:
        add_account(db, 90002)
        gateway.import_stage = 'second-account-import'
        assert db.account()['user_id'] == '90002'
        assert hub.workers[1].db.slot == 1
        assert hub.workers[2].db.slot == 2
    finally:
        hub.reset(token)
    assert db.account()['user_id'] == '90001'
    assert gateway.import_stage == ''
    assert hub.gateways[2].import_stage == 'second-account-import'
    assert hub.storage.revision > 0
    public = hub.public_accounts()
    assert {account['slot'] for account in public} == {1, 2}
    assert 'credential' not in json.dumps(public)
    assert hub.find_user(90002)['slot'] == 2


@pytest.mark.asyncio
async def test_concurrent_contexts_remain_separate(tmp_path):
    hub = AccountHub(tmp_path / 'state.sqlite3', None, Gateway, Worker)
    proxy = hub.proxy('databases')
    async def request(slot):
        token = hub.bind(slot)
        try:
            await asyncio.sleep(0)
            assert proxy.slot == slot
            return proxy.slot
        finally:
            hub.reset(token)
    assert await asyncio.gather(*(request(slot) for slot in range(1, 76))) == list(range(1,76))
    assert proxy.slot == 1
    await hub.close()
    assert all(gateway.closed for gateway in hub.gateways.values())


@pytest.mark.asyncio
async def test_hub_reuses_writes_without_slot_or_transaction_leaks(tmp_path):
    hub = AccountHub(tmp_path/'pool.db', None, Gateway, Worker, Storage)
    first, other = hub.databases[1], hub.databases[30]
    try:
        with first.connect() as a:
            a.execute("INSERT INTO events(level,message,created_at) VALUES ('info','first',1)")
        with other.connect() as b:
            assert b is a and not b.in_transaction and b.slot == 30
            assert b.execute("PRAGMA foreign_keys").fetchone()[0] == 1
            assert not b.execute("SELECT * FROM events").fetchall()
            with first.connect() as separate:
                assert separate is not b and separate.slot == 1
        revision = hub.storage.revision
        with pytest.raises(RuntimeError):
            with other.connect() as c:
                c.execute("INSERT INTO events(level,message,created_at) VALUES ('info','abort',2)")
                raise RuntimeError('simulated rollback')
        assert hub.storage.revision == revision
        assert other.all("SELECT * FROM events") == []
        assert first.one("SELECT message FROM events")['message'] == 'first'
        await asyncio.gather(*(asyncio.to_thread(hub.databases[n].event, str(n)) for n in range(1,11)))
        for n in range(1,11):
            assert hub.databases[n].one('SELECT message FROM events ORDER BY id DESC LIMIT 1')['message'] == str(n)
        assert len(hub._pool.idle) <= 3
    finally:
        await hub.close()
    assert not hub._pool.idle


@pytest.mark.asyncio
async def test_existing_hub_adds_new_profile_schemas_only_on_demand(tmp_path):
    from app.accounts import existing_slots
    path = tmp_path/'sparse.db'
    hub = AccountHub(path, None, Gateway, Worker)
    try:
        assert len(hub.databases) == 75 and len(hub.workers) == 75
        assert not hub.public_accounts()
        with hub.databases[1].connect() as c:
            assert existing_slots(c) == tuple(range(1,31))
        await asyncio.gather(*(asyncio.to_thread(hub.databases[75].account) for _ in range(3)))
        add_account(hub.databases[75], 90075)
        assert [x['slot'] for x in hub.public_accounts()] == [75]
        with hub.databases[1].connect() as c:
            assert existing_slots(c) == (*range(1,31),75)
    finally:
        await hub.close()
    reopened = AccountHub(path, None, Gateway, Worker)
    try:
        assert reopened.databases[75].account()['user_id'] == '90075'
        assert not reopened.databases[31].provisioned
    finally:
        await reopened.close()


@pytest.mark.asyncio
async def test_seventy_five_slots_fit_a_grown_legacy_database_and_round_trip_page_patches(tmp_path):
    from app.checkpoint_codec import MAX_DATABASE,MAX_WIRE,encode_patch,apply_patch
    path=tmp_path/'grown.sqlite3'
    hub=AccountHub(path,None,Gateway,Worker)
    try:
        for slot in range(1,51):add_account(hub.databases[slot],90000+slot)
        root=hub.databases[1]
        root.execute('INSERT INTO people(user_id,name,username,peer,created_at) VALUES(?,?,?,?,?)',
                     ('12345','Synthetic','synthetic',b'legacy',now()))
        root.execute('UPDATE people SET peer=zeroblob(?) WHERE user_id=?',(14*1024*1024,'12345'))
        def snapshot():
            target=sqlite3.connect(':memory:')
            try:
                with root.connect() as source:source.backup(target)
                return target.serialize()
            finally:target.close()
        before=snapshot()
        assert len(before)<32*1024*1024
        for slot in range(51,76):add_account(hub.databases[slot],90000+slot)
        after=snapshot()
        assert 32*1024*1024<len(after)<=MAX_DATABASE==48*1024*1024
        assert MAX_WIRE==16*1024*1024
        patch=encode_patch(before,after)
        assert patch is not None and apply_patch(before,patch)==after
        assert root.one('SELECT length(peer) size FROM people')['size']==14*1024*1024
        assert hub.databases[75].account()['user_id']=='90075'
    finally:await hub.close()
