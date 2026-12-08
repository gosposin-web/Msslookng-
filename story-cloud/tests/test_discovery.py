import asyncio
import json
import sqlite3

import pytest
from telethon import functions
from telethon.errors import FloodWaitError

from app.accounts import AccountDB
from app.db import DB, now
from app.discovery import (state, settings, save_settings, reserve, cache_get, cache_get_many,
                           cache_put, cache_negatives, DiscoveryLimited, DiscoveryStopped, RPC_GUARD)
from app.snapshot import SnapshotError
from app.telegram import TelegramGateway, Page
from test_app import setup, account, login, tick


def limits(db, hour=3, day=10, cache=120):
    return save_settings(db, {'hour_limit': hour, 'day_limit': day, 'cache_seconds': cache})


def running(db):
    jid = db.create_job('scan', {'phase': 'gather'})
    db.update_job(jid, status='running')
    job = db.job(jid); job['_restore_generation'] = 0
    return job


def hooked(db, config, *, fail=None):
    class Client:
        calls = 0
        async def _call(self, sender, request, *args, **kwargs):
            self.calls += 1
            if fail:
                raise fail
            return []
    client = Client()
    TelegramGateway(db, config.cipher()).install_safety_hook(client)
    return client


@pytest.mark.asyncio
async def test_native_rpc_budget_is_shared_across_jobs_but_not_manual_calls(setup, monkeypatch):
    _, db, gw, worker, config = setup; account(db, config); limits(db, hour=2)
    client = hooked(db, config)
    query = functions.stories.GetPeerMaxIDsRequest(id=[])
    async def gather(*args):
        await client._call(None, query)
        return Page([], 0, True, 'Synthetic')
    gw.gather = gather
    first, second = running(db), running(db)
    await worker.query(first, 'gather')
    await worker.query(second, 'gather')
    with pytest.raises(DiscoveryLimited):
        await worker.query(first, 'gather')
    assert client.calls == 2 and state(db)['hour_used'] == 2
    assert db.job(first['id'])['query_count'] == 1
    assert RPC_GUARD.get() is None
    await client._call(None, query)  # Manual operations do not inherit worker context.
    assert client.calls == 3 and state(db)['hour_used'] == 2


@pytest.mark.asyncio
async def test_read_rejection_consumes_budget_and_context_is_reset(setup):
    _, db, gw, worker, config = setup; account(db, config)
    client = hooked(db, config, fail=FloodWaitError(request=None, capture=40))
    async def stories(person):
        return await client._call(None, functions.stories.GetPeerMaxIDsRequest(id=[]))
    gw.stories = stories
    with pytest.raises(FloodWaitError):
        await worker.query(running(db), 'stories', {})
    assert state(db)['hour_used'] == 1 and RPC_GUARD.get() is None


def test_hour_and_day_windows_survive_restart_and_settings_do_not_reset_usage(setup, monkeypatch, tmp_path):
    _, db, _, _, config = setup; account(db, config)
    clock = [now() // 60 * 60]; monkeypatch.setattr('app.db.now', lambda: clock[0])
    limits(db, hour=1, day=2); job = running(db)
    reserve(db, job['id']); budget = state(db)
    assert budget['next_available_at'] == clock[0] + 3660
    clock[0] += 3659
    assert not state(db)['available']
    clock[0] += 1
    reserve(db, job['id'])
    assert state(db)['day_used'] == 2
    limits(db, hour=2, day=2)
    assert not state(db)['available']
    backup = tmp_path / 'budget.sqlite3'
    with db.connect() as src, sqlite3.connect(backup) as dst:
        src.backup(dst)
    restored = AccountDB(backup)
    assert state(restored)['day_used'] == 2
    other = AccountDB(backup, 15); account(other, config)
    assert state(other)['hour_used'] == 0


@pytest.mark.asyncio
async def test_durable_read_reservation_rechecks_pause_and_never_sends_after_restore(setup):
    _, db, gw, worker, config = setup; account(db, config)
    client = hooked(db, config); job = running(db)
    async def gather(*args):
        await client._call(None, functions.stories.GetPeerMaxIDsRequest(id=[]))
    gw.gather = gather
    class Storage:
        ready = True; restore_generation = 0
        async def flush(self):
            assert state(db)['hour_used'] == 1
            db.update_job(job['id'], status='paused', pause_reason='manual')
    worker.storage = Storage()
    with pytest.raises(DiscoveryStopped):
        await worker.query(job, 'gather')
    assert client.calls == 0 and state(db)['hour_used'] == 0
    db.update_job(job['id'], status='running')
    async def restore():
        worker.storage.restore_generation += 1
    worker.storage.flush = restore
    with pytest.raises(SnapshotError):
        await worker.query(job, 'gather')
    assert client.calls == 0 and state(db)['hour_used'] == 1


@pytest.mark.asyncio
async def test_worker_budget_wait_resumes_without_clearing_manual_or_telegram_pauses(setup, monkeypatch):
    _, db, gw, worker, config = setup; account(db, config); limits(db, hour=1)
    clock = [now()]; monkeypatch.setattr('app.db.now', lambda: clock[0]); monkeypatch.setattr('app.worker.now', lambda: clock[0])
    job = running(db); reserve(db, job['id'])
    client = hooked(db, config)
    async def stories(person):
        await client._call(None, functions.stories.GetPeerMaxIDsRequest(id=[]))
        return []
    gw.stories = stories
    person = gw.person(11111)
    db.save_person(person, None, job['id'])
    db.update_job(job['id'], payload={'phase':'check'})
    # scan needs its configured source even while checking.
    db.execute('INSERT INTO sources VALUES(?,?,?,?,?,?)', ('s','@synthetic','s','members',1,clock[0]))
    db.execute('UPDATE jobs SET source_id=? WHERE id=?', ('s',job['id']))
    await worker.process(job['id'])
    assert db.job(job['id'])['pause_reason'] == 'discovery_budget'
    deadline = db.job(job['id'])['next_run']; assert db.claim() is None
    db.update_job(job['id'], status='paused', pause_reason='manual')
    clock[0] = deadline + 1; db.resume_automatic()
    assert db.claim() is None
    db.update_job(job['id'], status='waiting', pause_reason='discovery_budget')
    db.execute("INSERT INTO runtime VALUES('telegram_wait_until',?)", (clock[0]+30,))
    assert db.claim() is None
    clock[0] += 31
    assert db.claim() == job['id']


def test_cache_is_bounded_isolated_and_expires_without_trusting_positive_effects(setup, monkeypatch):
    _, db, _, _, config = setup; account(db, config)
    clock=[now()];monkeypatch.setattr('app.db.now',lambda:clock[0])
    cache_negatives(db,[str(i) for i in range(2100)])
    assert db.one('SELECT COUNT(*) n FROM discovery_cache')['n']==2000
    assert cache_get(db,'2099',full=True)==[]
    other=AccountDB(db.path,2);account(other,config)
    assert cache_get(other,'2099',full=True) is None
    cache_put(db,'positive',[{'id':1,'expires':clock[0]+3600}])
    assert cache_get(db,'positive') is True
    assert cache_get(db,'positive',full=True) is None
    assert db.one('SELECT COUNT(*) n FROM views')['n']==0
    clock[0]+=31;assert cache_get(db,'positive') is None
    clock[0]+=90;assert cache_get(db,'2099',full=True) is None
    cache_negatives(db,['new']);limits(db,cache=0)
    assert cache_get_many(db,['new'])=={} and db.one('SELECT COUNT(*) n FROM discovery_cache')['n']==0


@pytest.mark.asyncio
async def test_cross_job_negative_cache_reduces_checks_but_errors_are_not_cached(setup):
    _, db, gw, worker, config=setup;account(db,config)
    calls=[]
    async def stories(person):calls.append(person['user_id']);return []
    gw.stories=stories
    first,second=running(db),running(db)
    await worker.checked_stories(first,gw.person(123))
    await worker.checked_stories(second,gw.person(123))
    assert calls==['123'] and db.job(second['id'])['cache_hits']==1
    async def fail(person):raise ConnectionError('synthetic')
    gw.stories=fail
    with pytest.raises(ConnectionError):await worker.checked_stories(first,gw.person(456))
    assert cache_get(db,'456') is None


def test_settings_auth_validation_and_account_isolation(setup):
    client,db,_,_,config=setup
    values={'hour_limit':5,'day_limit':10,'cache_seconds':120}
    assert client.post('/api/account/discovery',json=values).status_code==401
    account(db,config);login(client)
    assert client.post('/api/account/discovery',json=values).status_code==200
    before=settings(db)
    for bad in [{**values,'hour_limit':True},{**values,'cache_seconds':601},{**values,'day_limit':1},{**values,'extra':1}]:
        assert client.post('/api/account/discovery',json=bad).status_code==422
    assert settings(db)==before
    other=client.app.state.hub.databases[15];account(other,config)
    assert settings(other)['hour_limit']==300
    token=client.headers.pop('X-CSRF-Token')
    assert client.post('/api/account/discovery',json=values).status_code==403
    client.headers['X-CSRF-Token']=token


def test_oversized_rpc_batch_fails_closed_instead_of_an_endless_budget_wait(setup):
    _,db,_,_,config=setup;account(db,config);limits(db,hour=1)
    with pytest.raises(DiscoveryLimited) as result:reserve(db,running(db)['id'],2)
    assert result.value.deadline==0 and state(db)['hour_used']==0


@pytest.mark.asyncio
async def test_overlapping_chats_reuse_a_negative_page_without_another_summary_rpc(setup):
    _,db,gw,worker,config=setup;account(db,config);limits(db,hour=3)
    client=hooked(db,config)
    async def read():await client._call(None,functions.stories.GetPeerMaxIDsRequest(id=[]))
    async def gather(*args):
        await read()
        return Page([gw.person(i) for i in range(100,150)],50,True,'Synthetic page')
    async def candidates(people):
        await read()
        return {p['user_id']:False for p in people}
    gw.gather=gather;gw.story_candidates=candidates
    jobs=[]
    for ref in ['@first_overlap','@second_overlap']:
        jid=db.create_job('masslook',{'phase':'gather','source':{'ref':ref,'mode':'members','max_users':50},
                                     'user_ids':[],'position':0,'delay':5,'auto_react':False})
        jobs.append(jid)
        for _ in range(3):await tick(db,worker)
        assert db.job(jid)['status']=='done'
    assert client.calls==3  # Two page reads, only one candidate summary.
    assert db.job(jobs[0])['query_count']==2
    assert db.job(jobs[1])['query_count']==1 and db.job(jobs[1])['cache_hits']==50
    assert db.job(jobs[1])['checked']==50 and db.job(jobs[1])['found']==0
    assert db.one('SELECT COUNT(*) n FROM people')['n']==0
