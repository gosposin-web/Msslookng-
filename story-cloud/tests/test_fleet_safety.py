"""No external clients, Telegram sessions or requests."""
import json

import pytest

from app import account_safety, fleet_safety
from app.account_access import AccountAccessError, frozen_error
from app.accounts import AccountDB
from app.db import now
from test_accounts import add_account
from test_app import setup, login


def test_owner_stop_review_and_races_across_thirty_slots(setup):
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
    assert len(client.get('/api/safety').json()['accounts'])==30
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
