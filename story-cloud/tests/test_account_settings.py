import asyncio

import pytest

from app import account_settings as batch
from app.account_safety import public_state, set_reactions
from app.db import now
from app.discovery import settings as discovery
from app.reaction_limits import settings as pacing, pacing_budget, record_flood_wait
from app.snapshot import SnapshotError
from test_app import setup, login
from test_multiaccount_api import connected

SEARCH = {'hour_limit':125,'day_limit':750,'cache_seconds':90}
PACE = {'minute_limit':3,'hour_limit':45,'interval_seconds':20}


@pytest.fixture
def selected(setup):
    client,db,gw,worker,config=setup
    login(client)
    hub=client.app.state.hub
    for slot in (1,2,51,75):
        connected(hub.databases[slot],config,90000+slot)
        set_reactions(hub.databases[slot],False)
    return client,hub,config


def targets(*slots):
    return [{'slot':slot,'user_id':str(90000+slot)} for slot in slots]


def test_choices_need_auth_and_include_connected_high_slots_only(setup):
    client,db,gw,worker,config=setup
    assert client.get('/api/accounts/settings').status_code==401
    login(client)
    hub=client.app.state.hub
    connected(hub.databases[75],config,90075)
    tables=db.one("SELECT COUNT(*) n FROM sqlite_master WHERE type='table'")['n']
    result=client.get('/api/accounts/settings').json()
    assert result['max_accounts']==75
    assert [row['slot'] for row in result['accounts']]==[75]
    assert set(result['accounts'][0])=={'slot','user_id','name','username','blocked','reactions_enabled'}
    assert db.one("SELECT COUNT(*) n FROM sqlite_master WHERE type='table'")['n']==tables
    assert client.get('/api/state').json()['account_settings_version']==1
    assert not hub.databases[74].provisioned


def test_only_selected_accounts_receive_search_and_combined_reactions(selected):
    client,hub,_=selected
    untouched=(discovery(hub.databases[2]),pacing(hub.databases[2]),public_state(hub.databases[2]))
    payload={'targets':targets(1,51,75),'settings':SEARCH}
    response=client.post('/api/accounts/settings/discovery',json=payload)
    assert response.status_code==200 and response.json()['applied']==3
    response=client.post('/api/accounts/settings/reactions',json={**payload,'settings':PACE,'enabled':True})
    assert response.status_code==200 and response.json()['applied']==3
    for slot in (1,51,75):
        db=hub.databases[slot]
        assert discovery(db)==SEARCH and pacing(db)==PACE
        assert public_state(db)['reactions_enabled']
        assert hub.gateways[slot].calls==[] and hub.gateways[slot].reactions==[]
    assert untouched==(discovery(hub.databases[2]),pacing(hub.databases[2]),public_state(hub.databases[2]))


@pytest.mark.parametrize('kind,payload',[
    ('discovery',{'targets':[],'settings':SEARCH}),
    ('discovery',{'targets':targets(1,1),'settings':SEARCH}),
    ('discovery',{'targets':[{'slot':76,'user_id':'90076'}],'settings':SEARCH}),
    ('discovery',{'targets':[{'slot':True,'user_id':'90001'}],'settings':SEARCH}),
    ('discovery',{'targets':targets(1),'settings':{**SEARCH,'hour_limit':751}}),
    ('discovery',{'targets':targets(1),'settings':{**SEARCH,'cache_seconds':601}}),
    ('discovery',{'targets':targets(1),'settings':{**SEARCH,'day_limit':'750'}}),
    ('reactions',{'targets':targets(1)}),
    ('reactions',{'targets':targets(1),'enabled':'true'}),
    ('reactions',{'targets':targets(1),'enabled':True,'unexpected':1}),
    ('reactions',{'targets':targets(1),'settings':{**PACE,'hour_limit':778}}),
    ('reactions',{'targets':targets(1),'settings':{**PACE,'interval_seconds':0}}),
])
def test_invalid_batch_is_rejected_before_any_write(selected,kind,payload):
    client,hub,_=selected
    before=(discovery(hub.databases[1]),pacing(hub.databases[1]),public_state(hub.databases[1]))
    assert client.post('/api/accounts/settings/'+kind,json=payload).status_code==422
    assert before==(discovery(hub.databases[1]),pacing(hub.databases[1]),public_state(hub.databases[1]))


def test_batch_requires_csrf(selected):
    client,hub,_=selected
    client.headers.pop('X-CSRF-Token')
    assert client.post('/api/accounts/settings/reactions',json={'targets':targets(1),'enabled':True}).status_code==403
    assert not public_state(hub.databases[1])['reactions_enabled']


def test_stale_or_empty_slot_is_skipped_without_affecting_other_targets(selected):
    client,hub,_=selected
    response=client.post('/api/accounts/settings/discovery',json={
        'targets':[{'slot':1,'user_id':'99999'},*targets(51,74)],'settings':SEARCH}).json()
    assert (response['applied'],response['skipped'])==(1,2)
    assert response['results'][0]['code']=='ACCOUNT_CHANGED'
    assert discovery(hub.databases[1])!=SEARCH and discovery(hub.databases[51])==SEARCH
    assert not hub.databases[74].provisioned


def test_protected_enable_is_atomic_but_disable_and_preferences_remain_available(selected):
    client,hub,_=selected;db=hub.databases[75]
    db.execute("UPDATE account_safety SET status='frozen',code='ACCOUNT_FROZEN' WHERE account_id='90075'")
    before=pacing(db)
    response=client.post('/api/accounts/settings/reactions',json={'targets':targets(1,75),'settings':PACE,'enabled':True}).json()
    assert response['applied']==1 and response['skipped']==1
    assert response['results'][1]['code']=='ACCOUNT_FROZEN'
    assert pacing(db)==before and not public_state(db)['reactions_enabled']
    assert client.get('/api/accounts/settings').json()['accounts'][-1]['blocked']
    response=client.post('/api/accounts/settings/reactions',json={'targets':targets(75),'settings':PACE,'enabled':False}).json()
    assert response['applied']==1 and pacing(db)==PACE
    assert public_state(db)['blocked']


def test_global_protection_is_not_cleared_by_batch(selected):
    client,hub,_=selected
    hub.databases[1].execute("UPDATE fleet_guard SET held=1,reason='test',revision=revision+1 WHERE id=1")
    response=client.post('/api/accounts/settings/reactions',json={'targets':targets(1,75),'settings':PACE,'enabled':True}).json()
    assert response['applied']==0 and response['skipped']==2
    assert all(r['code']=='FLEET_HELD' for r in response['results'])
    assert all(a['blocked'] for a in client.get('/api/accounts/settings').json()['accounts'])
    assert client.post('/api/accounts/settings/reactions',json={'targets':targets(1,75),'enabled':False}).json()['applied']==2
    assert hub.databases[1].one('SELECT held FROM fleet_guard')['held']==1


def test_combined_update_rolls_back_on_failure_without_stopping_other_accounts(selected,monkeypatch):
    client,hub,_=selected;original=batch.set_reactions
    def fail(db,enabled):
        if db.slot==75:raise RuntimeError('private diagnostic that must not leave the server')
        return original(db,enabled)
    monkeypatch.setattr(batch,'set_reactions',fail)
    before=pacing(hub.databases[75])
    response=client.post('/api/accounts/settings/reactions',json={'targets':targets(1,75),'settings':PACE,'enabled':True})
    assert response.status_code==200
    assert response.json()['applied']==1 and response.json()['failed']==1
    assert pacing(hub.databases[75])==before
    assert 'private diagnostic' not in response.text


def test_usage_telegram_and_manual_pauses_survive(selected):
    client,hub,_=selected;db=hub.databases[75];stamp=now()
    db.execute('INSERT INTO discovery_usage VALUES(?,?,?)',('90075',stamp//60*60,17))
    db.execute("INSERT INTO runtime VALUES('telegram_wait_until',?)",(stamp+5000,))
    record_flood_wait(db,120)
    jid=db.create_job('view',{'user_ids':[]})
    db.execute("UPDATE jobs SET status='paused',pause_reason='manual',next_run=? WHERE id=?",(stamp+7000,jid))
    old=db.job(jid);old_pacing=pacing_budget(db)
    client.post('/api/accounts/settings/discovery',json={'targets':targets(75),'settings':SEARCH})
    client.post('/api/accounts/settings/reactions',json={'targets':targets(75),'settings':PACE,'enabled':True})
    assert db.one('SELECT attempts FROM discovery_usage')['attempts']==17
    assert db.one("SELECT value FROM runtime WHERE key='telegram_wait_until'")['value']==stamp+5000
    new=db.job(jid)
    assert (new['status'],new['pause_reason'],new['next_run'])==(old['status'],old['pause_reason'],old['next_run'])
    budget=pacing_budget(db)
    assert budget['day_limit']==777 and budget['adaptive_multiplier']==old_pacing['adaptive_multiplier']


@pytest.mark.asyncio
async def test_pacing_busy_accounts_are_bounded_and_other_updates_do_not_wait(selected,monkeypatch):
    _,hub,_=selected;lock=hub.gateways[75].lock
    monkeypatch.setattr(batch,'LOCK_SECONDS',0.01)
    await lock.acquire()
    try:
        response=await batch.apply(hub,None,targets(1,75),kind='reactions',values=PACE)
        assert response['applied']==1 and response['results'][1]['code']=='ACCOUNT_BUSY'
        response=await batch.apply(hub,None,targets(75),kind='discovery',values=SEARCH)
        assert response['applied']==1
        response=await batch.apply(hub,None,targets(75),kind='reactions',enabled=True)
        assert response['applied']==1
    finally:lock.release()


@pytest.mark.asyncio
async def test_identity_is_rechecked_after_waiting_for_account_lock(selected):
    _,hub,_=selected;lock=hub.gateways[75].lock
    await lock.acquire()
    task=asyncio.create_task(batch.apply(hub,None,targets(75),kind='reactions',values=PACE,enabled=True))
    await asyncio.sleep(0)
    hub.databases[75].execute("UPDATE account SET user_id='99999'")
    lock.release()
    result=await task
    assert result['applied']==0 and result['results'][0]['code']=='ACCOUNT_CHANGED'
    assert pacing(hub.databases[75])!=PACE


@pytest.mark.asyncio
async def test_cloud_flushes_bound_batch_and_restore_leaves_no_pending_writer(selected):
    _,hub,_=selected
    class Store:
        ready=True;restore_generation=0;flushes=0
        async def flush(self):self.flushes+=1
    store=Store()
    result=await batch.apply(hub,store,targets(1,75),kind='discovery',values=SEARCH)
    assert result['applied']==2 and store.flushes==2
    lock=hub.gateways[75].lock;await lock.acquire()
    task=asyncio.create_task(batch.apply(hub,store,targets(75),kind='reactions',values=PACE))
    await asyncio.sleep(0)
    store.restore_generation+=1;lock.release()
    with pytest.raises(SnapshotError):await task
    assert pacing(hub.databases[75])!=PACE and not lock.locked()


@pytest.mark.asyncio
async def test_cancelled_batch_releases_waiters_and_never_writes_later(selected):
    _,hub,_=selected;lock=hub.gateways[75].lock;await lock.acquire()
    task=asyncio.create_task(batch.apply(hub,None,targets(75),kind='reactions',values=PACE))
    await asyncio.sleep(0);task.cancel()
    with pytest.raises(asyncio.CancelledError):await task
    lock.release();await asyncio.sleep(0)
    assert pacing(hub.databases[75])!=PACE


def test_all_75_connected_accounts_can_be_selected(setup):
    client,db,gw,worker,config=setup;login(client);hub=client.app.state.hub
    for slot in range(1,76):connected(hub.databases[slot],config,90000+slot)
    response=client.post('/api/accounts/settings/discovery',json={'targets':targets(*range(1,76)),'settings':SEARCH})
    assert response.status_code==200 and response.json()['applied']==75
    assert len(client.get('/api/accounts/settings').json()['accounts'])==75
    assert all(discovery(hub.databases[slot])==SEARCH for slot in range(1,76))
