"""No external clients, Telegram sessions or requests."""
import json

import pytest

from app import account_safety, fleet_safety
from app.account_access import AccountAccessError, frozen_error
from app.accounts import AccountDB
from app.db import now
from test_accounts import add_account
from test_app import setup, login


SWITCH = '/api/safety/jobs'


def test_start_all_recovers_paused_files_even_when_global_gate_is_already_open(setup):
    from app.chat_files import parse_chat_file
    from app.masslook_tasks import create_task, list_tasks
    client, root, *_ = setup
    slots = {n:client.app.state.hub.databases[n] for n in client.app.state.hub.workers}
    raw = b'@sample_group_one\n@sample_group_two\n'
    parsed = parse_chat_file(raw, 'groups.txt')
    deadline = now() + 1200
    for n, db in slots.items():
        add_account(db, 80000 + n)
        create_task(db, parsed, raw, name='Synthetic', filename='groups.txt', mode='members',
                    max_users=10, delay=20, request_id='synthetic_request')
        reason = 'account' if n > 26 else 'storage_error' if n > 15 else 'fleet'
        db.execute("UPDATE masslook_tasks SET status='paused'")
        db.execute("UPDATE jobs SET status='paused',pause_reason=?,retries=4,checked=17", (reason,))
        if n > 26:
            db.execute("INSERT INTO account_safety(account_id,status) VALUES(?,'restricted')", (str(80000+n),))
    slots[2].execute("UPDATE jobs SET pause_reason='manual',next_run=?", (deadline + 100,))
    slots[2].execute("INSERT INTO runtime VALUES('telegram_wait_until',?)", (deadline,))
    slots[3].execute("INSERT INTO runtime VALUES('telegram_wait_until',?)", (deadline,))
    login(client)
    client.headers['X-Story-Account'] = '29'
    before = client.get('/api/state').json()['fleet_safety']
    assert not before['jobs_paused']
    assert before['job_queues']['enabled'] == 0 and before['job_queues']['resumable'] == 26
    start = dict(paused=False, resume_all=True, revision=before['revision'])
    assert client.post(SWITCH, json=dict(start, resume_all=1)).status_code == 422
    assert client.post(SWITCH, json=dict(start, paused=True)).status_code == 409
    assert client.post(SWITCH, json=start, headers={'X-CSRF-Token':'bad'}).status_code == 403
    result = client.post(SWITCH, json=start).json()
    assert result['job_queues'] == dict(enabled=26, blocked=len(slots)-26, idle=0, review=0, resumable=0)
    assert result['revision'] == before['revision'] + 1 and not result['jobs_paused']
    for n, db in slots.items():
        wanted = 'paused' if n > 26 else 'waiting' if n in (2,3) else 'queued'
        assert db.one("SELECT COUNT(*) n FROM jobs WHERE status=? AND checked=17", (wanted,))['n'] == 2
        assert list_tasks(db)[0]['status'] == wanted
        if n in (2,3):
            assert db.one("SELECT MIN(next_run) n FROM jobs")['n'] == deadline + (100 if n == 2 else 0)
            assert db.claim() is None
        if n > 26:
            assert db.claim() is None
    stopped = client.post(SWITCH, json=dict(paused=True, revision=result['revision'])).json()
    assert all(db.claim() is None for db in slots.values())
    assert client.post(SWITCH, json=start).status_code == 409
    assert fleet_safety.workers_stopped(root)
    assert client.post(SWITCH, json=dict(start, revision=stopped['revision'])).is_success
    assert root.claim() and not slots[29].claim()


def test_start_all_excludes_unknown_effects_terminal_hidden_and_protected_jobs(setup):
    client, db, *_ = setup
    add_account(db, 80001)
    jobs = []
    for kind, status, reason, payload in (
        ('masslook','paused','manual',{'uncertain':{'story_ids':[1]}}),
        ('channel_posts','paused','storage_error',{'sending':{'id':1}}),
        ('view','paused','account',{}), ('scan','paused','manual',{}),
        ('view','paused','fleet',{}), ('masslook','paused','discovery_settings',{}),
        ('scan','failed','storage_error',{}), ('view','cancelled','manual',{}),
        ('scan','done','manual',{})):
        key = db.create_job(kind, payload)
        db.update_job(key, status=status, pause_reason=reason)
        jobs.append(key)
    db.execute('UPDATE jobs SET hidden=1 WHERE id=?', (jobs[3],))
    db.execute("""INSERT INTO reaction_tasks(account_id,user_id,story_id,job_id,status,expires,message,updated_at)
                  VALUES('80001','2',1,?,'sending',0,'',?)""", (jobs[4],now()))
    before = [db.job(k) for k in jobs]
    eligible = db.create_job('scan', {'cursor':22})
    db.update_job(eligible, status='paused', pause_reason='manual')
    login(client)
    start = dict(paused=False, resume_all=True, revision=0)
    result = client.post(SWITCH, json=start).json()
    assert result['job_queues']['review'] == 1
    assert db.claim() == eligible and db.job(eligible)['payload']['cursor'] == 22
    assert [db.job(k) for k in jobs] == before
    db.update_job(eligible, status='paused', pause_reason='manual')
    assert client.post(SWITCH, json=start).status_code == 409
    lock = fleet_safety.change(db)
    assert client.post(SWITCH, json=dict(start, revision=lock['revision'])).status_code == 409
    assert db.job(eligible)['status'] == 'paused' and fleet_safety.held(db)


def test_start_all_requires_a_stable_store_and_saves_before_ack(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from app.main import create_app
    from app.snapshot import SnapshotError
    from test_app import FakeGateway
    from test_snapshot import config

    class Store:
        ready = healthy = True
        restore_generation = 1
        mode = 'ok'

        def changed(self):
            pass

        async def flush(self):
            if self.mode == 'fail':
                raise SnapshotError('Synthetic storage failure')
            if self.mode == 'restore':
                self.restore_generation += 1
            if self.mode == 'observe':
                saved.append(root.job(job)['status'])

    store = Store()
    monkeypatch.setattr('app.main.SnapshotStore', lambda db, cfg: store)
    cfg = config(tmp_path)
    app = create_app(cfg, gateway_factory=FakeGateway, run_worker=False)
    root = app.state.db
    add_account(root, 80001)
    job = root.create_job('scan', {})
    root.update_job(job, status='paused', pause_reason='storage_error')
    client = TestClient(app, base_url='https://testserver')
    auth = client.post('/api/auth/login', json={'password': cfg.admin_password})
    client.headers['X-CSRF-Token'] = auth.json()['csrf']
    start = dict(paused=False, resume_all=True, revision=0)
    for mode in ('fail','restore','unhealthy'):
        store.mode = mode
        store.healthy = mode != 'unhealthy'
        assert client.post(SWITCH, json=start).status_code == 503
        assert root.job(job)['status'] == 'paused'
        assert fleet_safety.status(root)['revision'] == 0
    store.healthy = True
    store.mode = 'observe'
    saved = []
    assert client.post(SWITCH, json=start).is_success
    assert saved == ['paused','queued']
    client.close()


def test_one_switch_controls_all_slots_without_editing_individual_jobs(setup):
    client, root, *_ = setup
    slots = {n:client.app.state.hub.databases[n] for n in client.app.state.hub.workers}
    ids = {}
    for slot, db in slots.items():
        add_account(db, 90000 + slot)
        ids[slot] = db.create_job('scan', {'cursor': slot})
    last = slots[30]
    account_safety.set_reactions(last, False)
    manual = last.create_job('view', {'uncertain': {'story_ids': [1]}})
    last.update_job(manual, status='paused', pause_reason='manual')
    deadline = now() + 300
    slots[2].update_job(ids[2], status='waiting', pause_reason='daily_limit', next_run=deadline)
    slots[3].execute("INSERT INTO runtime VALUES('telegram_wait_until',?)", (deadline,))
    slots[4].update_job(ids[4], status='cancelled')
    slots[5].update_job(ids[5], status='paused', pause_reason='storage_error')
    before = {slot: db.job(ids[slot]) for slot, db in slots.items()}
    pause = {'paused': True, 'revision': 0}
    assert client.post(SWITCH, json=pause).status_code == 401
    login(client)
    client.headers['X-Story-Account'] = '30'
    assert client.post(SWITCH, json=pause, headers={'X-CSRF-Token':'bad'}).status_code == 403
    for body in ({'paused':True}, dict(pause, paused='false'), dict(pause, revision=False), dict(pause, slot=2)):
        assert client.post(SWITCH, json=body).status_code == 422
    paused = client.post(SWITCH, json=pause).json()
    assert paused['jobs_paused'] and not paused['held'] and paused['revision'] == 1
    assert client.post(SWITCH, json=pause).json() == paused
    assert all(db.claim() is None for db in slots.values())
    assert client.get('/api/state').json()['fleet_safety'] == paused
    assert client.get('/api/safety').json()['jobs_paused']
    assert not account_safety.state(last)['reactions_enabled']
    assert account_safety.state(root)['reactions_enabled']
    assert client.post('/api/jobs/'+ids[30]+'/control', json={'action':'pause'}).is_success
    client.headers['X-Story-Account'] = '1'
    resume = {'paused': False, 'revision': 1}
    assert client.post(SWITCH, json=dict(resume, revision=0)).status_code == 409
    done = client.post(SWITCH, json=resume).json()
    assert not done['jobs_paused'] and done['revision'] == 2
    assert client.post(SWITCH, json=resume).json() == done
    for slot, db in slots.items():
        if slot != 30:
            assert db.job(ids[slot]) == before[slot]
        assert db.claim() == (None if slot in (2,3,4,5,30) else ids[slot])
    assert last.job(manual)['payload']['uncertain'] and last.job(manual)['status'] == 'paused'
    assert last.job(ids[30])['pause_reason'] == 'manual'
    assert not account_safety.state(last)['reactions_enabled']
    assert [r['code'] for r in fleet_safety.report(root)['events']] == ['jobs_resumed','jobs_paused']


def test_switch_cannot_clear_a_safety_hold_or_replay_an_old_resume(setup):
    client, db, *_ = setup
    slots = client.app.state.hub.databases
    for n in (1, 2, 3):
        add_account(slots[n], 90000+n)
    job = db.create_job('scan', {})
    login(client)
    def switch(paused, revision):
        return client.post(SWITCH, json={'paused':paused, 'revision':revision})
    assert switch(True,0).is_success
    assert switch(False,1).is_success
    assert switch(True,2).is_success
    assert switch(False,1).status_code == 409
    assert db.claim() is None
    for slot in (2,3):
        account_safety.protect(slots[slot], AccountAccessError('SPAM_RESTRICTED','PEER_FLOOD'))
    g = fleet_safety.status(db)
    assert g['held'] and g['jobs_paused']
    assert switch(False,g['revision']).status_code == 409
    assert fleet_safety.status(db) == g
    reviewed = fleet_safety.change(db, review=g['revision'])
    assert reviewed['jobs_paused'] and not reviewed['held']
    assert switch(False,reviewed['revision']).is_success
    assert db.job(job)['pause_reason'] == 'fleet'
    assert db.claim() is None and account_safety.public_state(slots[2])['blocked']


@pytest.mark.asyncio
async def test_switch_during_claim_and_during_rpc_prevents_followup(setup):
    from app.telegram import TelegramGateway
    from app.work_schedule import IN_JOB
    from telethon import functions
    _,db,gw,worker,config = setup
    add_account(db,90001)
    job = db.create_job('scan', {'cursor': 1})
    assert db.claim() == job
    state = fleet_safety.set_jobs_paused(db, paused=True, revision=0)
    await worker.process(job)
    assert db.job(job)['status']=='queued' and db.claim() is None
    assert not gw.calls
    fleet_safety.set_jobs_paused(db, paused=False, revision=state['revision'])

    class Client:
        sent = 0
        async def _call(self, sender, request):
            self.sent += 1
            fleet_safety.set_jobs_paused(db,paused=True,revision=2)
    client = Client()
    TelegramGateway(db,config.cipher()).install_safety_hook(client)
    async def step(job):
        for _ in range(2):
            await client._call(None,functions.help.GetAppConfigRequest(hash=0))
    worker.scan = step
    assert db.claim() == job
    await worker.process(job)
    assert not IN_JOB.get() and client.sent == 1
    assert db.job(job)['status'] == 'queued' and db.claim() is None
    assert db.job(job)['payload'] == {'cursor':1}


@pytest.mark.asyncio
async def test_pause_between_intent_and_send_preserves_position_without_counting_a_view(setup):
    from test_app import account
    from test_zavod_features import target
    _,db,gw,worker,config = setup
    account(db,config)
    target(db,gw)
    job = db.create_job('view', {'user_ids':['11111'],'position':0,'delay':5})

    class Store:
        ready = True
        restore_generation = 1
        async def flush(self):
            if db.one('SELECT 1 FROM view_attempts'):
                fleet_safety.set_jobs_paused(db,paused=True,revision=0)

    worker.storage = Store()
    await worker.process(db.claim())
    row = db.job(job)
    assert row['status']=='queued' and db.claim() is None
    assert row['payload']['position']==0 and 'uncertain' not in row['payload']
    assert row['unconfirmed']==0 and db.view_budget()['used']==0 and not gw.calls


@pytest.mark.asyncio
async def test_switch_survives_old_schema_migration_and_encrypted_restore(tmp_path):
    import httpx
    from app.snapshot import SnapshotStore
    from test_snapshot import Remote, config
    remote = Remote()
    old = config(tmp_path/'old')
    root = AccountDB(old.data_dir/'state.sqlite3')
    add_account(root, 90001)
    job = root.create_job('scan', {})
    root.execute('ALTER TABLE fleet_guard DROP COLUMN jobs_paused')
    root = AccountDB(root.path)
    assert not fleet_safety.workers_stopped(root)
    store = SnapshotStore(root, old, transport=httpx.MockTransport(remote))
    assert await store.acquire()
    store.ready = True
    fleet_safety.set_jobs_paused(root, paused=True, revision=0)
    await store.flush()
    await store.close()
    new = config(tmp_path/'new')
    reopened = AccountDB(new.data_dir/'state.sqlite3')
    store = SnapshotStore(reopened, new, transport=httpx.MockTransport(remote))
    assert await store.acquire()
    await store.restore()
    reopened.recover()
    assert fleet_safety.status(reopened)['jobs_paused'] and reopened.claim() is None
    fleet_safety.set_jobs_paused(reopened, paused=False, revision=1)
    assert reopened.claim() == job
    await store.close()


def test_owner_stop_review_and_races_across_all_slots(setup):
    client, root, _, _, _ = setup
    hub = client.app.state.hub
    ids = {}
    for slot, db in hub.databases.items():
        add_account(db, 90000 + slot)
        ids[slot] = db.create_job('view', {'delay':10,'position':0})
        db.update_job(ids[slot], status=('waiting','running','queued')[slot%3])
    last = hub.databases[30]
    last.execute("INSERT INTO runtime VALUES ('telegram_wait_until',?)", (now()+900,))
    manual = last.create_job('scan', {})
    last.update_job(manual, status='paused', pause_reason='manual')
    done = last.create_job('scan', {})
    last.update_job(done, status='done')
    assert client.get('/api/safety').status_code == 401
    assert client.post('/api/safety/pause').status_code == 401
    login(client)
    assert client.post('/api/safety/pause',headers={'X-CSRF-Token':'bad'}).status_code == 403
    assert not fleet_safety.held(root)
    client.headers['X-Story-Account']='30'
    paused = client.post('/api/safety/pause').json()
    assert paused['held'] and paused['reason']=='manual'
    assert client.post('/api/safety/pause').json()==paused
    assert client.get('/api/state').json()['fleet_safety']==paused
    assert len(client.get('/api/safety').json()['accounts'])==75
    assert client.post('/api/account/safety/reactions',json={'enabled':True}).status_code==409
    assert client.post('/api/jobs/'+ids[30]+'/control',json={'action':'resume'}).status_code==409
    assert client.post('/api/masslook/tasks',json={}).status_code==409
    assert client.post('/api/account/channels',json={}).status_code==409
    for slot, db in hub.databases.items():
        assert db.job(ids[slot])['pause_reason']=='fleet'
        assert not account_safety.state(db)['reactions_enabled']
        assert db.claim() is None
    root.update_job(ids[1],status='waiting')
    assert root.job(ids[1])['status']=='paused'
    late = last.create_job('scan', {})
    assert last.job(late)['status']=='paused'
    assert last.job(done)['status']=='done' and last.job(manual)['pause_reason']=='manual'
    body={'reviewed':True, 'revision':paused['revision']}
    assert client.post('/api/safety/review',json={**body, 'reviewed':False}).status_code==400
    account_safety.protect(last, frozen_error(), operation='check')
    assert client.post('/api/safety/review',json=body).status_code==409
    body['revision']=client.get('/api/safety').json()['revision']
    assert not client.post('/api/safety/review',json=body).json()['held']
    assert last.one("SELECT value FROM runtime WHERE key='telegram_wait_until'")['value']>now()
    assert account_safety.state(last)['status']=='frozen'
    for db in (root,last):
        db.resume_automatic()
        assert db.claim() is None
        assert not account_safety.state(db)['reactions_enabled']


def test_automatic_hold_distinct_slot_window_and_safe_report(setup,monkeypatch):
    client, root, _, _, _ = setup
    login(client)
    slots=client.app.state.hub.databases
    clock=[now()]
    monkeypatch.setattr(account_safety, 'now', lambda:clock[0])
    for slot in (1,2,3,18,30): add_account(slots[slot], 90000+slot)
    spam=AccountAccessError('SPAM_RESTRICTED','private error content')
    assert not account_safety.protect(slots[1],AccountAccessError('IO_ERROR','timeout'))
    account_safety.protect(slots[1],spam)
    account_safety.protect(slots[1],spam)
    account_safety.protect(slots[2],AccountAccessError('ACTION_UNCERTAIN','unknown'))
    assert not fleet_safety.held(root)
    clock[0]+=3601
    account_safety.protect(slots[18],spam,operation='channel')
    assert not fleet_safety.held(root)
    clock[0]+=12
    deadline=clock[0]+300
    account_safety.protect(slots[30],frozen_error({'freeze_until_date':deadline,
        'freeze_appeal_url':'https://t.me/SpamBot?start=private'}),operation='view')
    account_safety.protect(slots[30],frozen_error())
    snapshot=client.get('/api/safety').json()
    assert snapshot['held'] and snapshot['reason']=='automatic'
    assert snapshot['accounts'][-1]['delete_at']==deadline
    assert [e['slot'] for e in snapshot['events']]==[0,30,18,2,1]
    assert snapshot['events'][1]['operation']=='view'
    assert not any(x in json.dumps(snapshot) for x in ('private','90030','Synthetic','t.me','credential'))
    fleet_safety.change(root,review=snapshot['revision'])
    account_safety.protect(slots[3],spam)
    assert not fleet_safety.held(root)


def test_upgrade_holds_existing_checkpoint_once_including_non_root(tmp_path):
    path=tmp_path/'upgrade.db'
    root=AccountDB(path)
    last=AccountDB(path,30,schema_ready=True)
    add_account(last,90030)
    jid=last.create_job('masslook',{'phase':'gather'})
    last.update_job(jid,status='running')
    root.execute('DELETE FROM fleet_guard')
    root=AccountDB(path)
    state=fleet_safety.status(root)
    assert state['held'] and state['reason']=='upgrade'
    last.recover()
    assert last.job(jid)['status']=='paused' and last.claim() is None
    reopened=AccountDB(path)
    assert fleet_safety.status(reopened)==state
    fleet_safety.change(reopened,review=state['revision'])
    assert not fleet_safety.held(AccountDB(path))
    assert last.job(jid)['status']=='paused'


@pytest.mark.asyncio
async def test_stop_between_save_and_rpc_prevents_telegram_action(setup):
    _, db, gateway, worker, _=setup
    add_account(db,90001)
    jid=db.create_job('view', {'user_ids':['11111'],'position':0,'delay':10})
    assert db.claim()==jid

    class Store:
        ready=True
        restore_generation=1
        async def flush(self):
            fleet_safety.change(db)

    worker.storage=Store()
    await worker.process(jid)
    assert not gateway.calls
    assert db.job(jid)['status']=='paused'


@pytest.mark.asyncio
async def test_restore_legacy_encrypted_checkpoint_is_held_before_first_claim(tmp_path):
    import httpx
    from app.db import DB
    from app.snapshot import SnapshotStore
    from test_snapshot import Remote, config

    remote=Remote()
    old=config(tmp_path/'old')
    db=DB(old.data_dir/'state.sqlite3')
    add_account(db,90001)
    job=db.create_job('masslook',{'phase':'gather'})
    db.update_job(job,status='running')
    store=SnapshotStore(db,old,transport=httpx.MockTransport(remote))
    assert await store.acquire()
    store.ready=True
    await store.flush()
    await store.close()
    for attempt in range(2):
        current=config(tmp_path/str(attempt))
        root=AccountDB(current.data_dir/'state.sqlite3')
        store=SnapshotStore(root,current,transport=httpx.MockTransport(remote))
        assert await store.acquire()
        await store.restore()
        assert root.account()['user_id']=='90001' and root.job(job)['pause_reason']=='fleet'
        assert root.claim() is None and fleet_safety.held(root)
        assert len(fleet_safety.report(root)['events'])==1
        store.ready=True
        await store.flush()
        await store.close()
        assert b'SQLite format' not in remote.body and b'synthetic-encrypted-credential' not in remote.body

