import asyncio
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from types import SimpleNamespace
from uuid import uuid4

import pytest

from app import discovery, reaction_limits
from app.account_safety import ensure_row, public_state
from app.db import now
from app.progress import Operations, mark_stage
from test_app import account
from test_profiles import panel


def test_defaults_and_explicit_choice_are_account_local(panel):
    client, app, _ = panel
    headers = {'X-Story-Account':'2'}
    db = app.state.hub.databases[2]
    assert not public_state(db)['reactions_enabled']
    account(db, SimpleNamespace(cipher=lambda:app.state.gateway.cipher), reactions=None)
    def state():
        return client.get('/api/state',headers=headers).json()
    assert state()['account_safety']['reactions_enabled']
    ensure_row(db)
    data = state()
    assert data['account_safety']['reactions_enabled']
    assert data['reaction_pacing']['settings'] == {'minute_limit':1,'hour_limit':7,'interval_seconds':10}
    assert data['reaction_pacing']['day_limit'] == 777
    assert data['discovery']['settings'] == {'hour_limit':300,'day_limit':2500,'cache_seconds':120}
    assert client.post('/api/account/safety/reactions',json={'enabled':False},headers=headers).is_success
    reaction_limits.save_settings(db, {'minute_limit':2,'hour_limit':9,'interval_seconds':20})
    db.recover()
    assert not state()['account_safety']['reactions_enabled']
    assert state()['reaction_pacing']['settings']['hour_limit'] == 9
    assert client.get('/api/state').json()['account_safety']['reactions_enabled']


@pytest.mark.parametrize('saved,flood',[(False,False),(True,False),(False,True)])
def test_recheck_only_default_search_wait_retains_usage_and_other_stops(panel,saved,flood):
    _,app,_=panel
    db=app.state.db
    stamp=now()
    db.execute("INSERT INTO discovery_usage VALUES('90000',?,1337)",(stamp-7200,))
    db.execute("INSERT INTO discovery_usage VALUES('90000',?,163)",(stamp-60,))
    if saved:
        discovery.save_settings(db,{'day_limit':1500,'hour_limit':300,'cache_seconds':120})
    if flood:
        db.execute("INSERT OR REPLACE INTO runtime VALUES('telegram_wait_until',?)",(stamp+900,))
    def wait(reason,status='waiting'):
        job=db.create_job('scan',{'phase':'gather'})
        db.update_job(job,status=status,pause_reason=reason,next_run=stamp+7200)
        return job
    search=wait('discovery_budget')
    manual=wait('user','paused')
    daily=wait('daily_limit')
    db.recover()
    budget=discovery.state(db)
    assert (budget['hour_used'],budget['day_used']) == (163,1500)
    assert budget['day_remaining'] == (0 if saved else 1000)
    assert db.job(daily)['next_run']==stamp+7200
    assert db.job(manual)['status']=='paused'
    due=db.job(search)['next_run']
    if saved:assert due==stamp+7200
    elif flood:assert due==stamp+900
    else:assert stamp<=due<=now()


def test_only_same_slot_and_login_can_observe_active_profile_step(panel,monkeypatch):
    client,app,_=panel
    endpoint='/api/account/progress'
    assert client.get('/api/state').json()['progress_version']==1
    key={'X-Story-Operation':uuid4().hex}
    entered,go=Event(),Event()
    original=app.state.gateway.username_availability
    async def hold(*args,**kwargs):
        entered.set()
        await asyncio.to_thread(go.wait,6)
        return await original(*args,**kwargs)
    monkeypatch.setattr(app.state.gateway,'username_availability',hold)
    with ThreadPoolExecutor(1) as pool:
        future=pool.submit(client.post,'/api/account/profile/generate',
                           json={'request_id':str(uuid4())},headers=key)
        try:
            assert entered.wait(5)
            response=client.get(endpoint,headers=key)
            assert response.headers['cache-control']=='no-store'
            assert response.json()=={'active_account':1,'progress':{
                'position':4,'total':9,'label':'Проверяем свободный username'}}
            for headers in [{}, key|{'X-Story-Account':'2'}, {'X-Story-Operation':uuid4().hex}]:
                assert client.get(endpoint,headers=headers).json()['progress'] is None
        finally:
            go.set()
        assert future.result().is_success
    assert client.get(endpoint,headers=key).json()['progress'] is None
    client.cookies.clear()
    assert client.get(endpoint,headers=key).status_code==401


def test_operation_cleanup_and_untrusted_fields():
    ops=Operations()
    req=SimpleNamespace(url=SimpleNamespace(path='/api/account/tdata'),
                        headers={'x-story-operation':uuid4().hex},method='POST')
    login={'csrf':uuid4().hex}
    gateway=SimpleNamespace(import_stage='cloud_check')
    with pytest.raises(RuntimeError):
        with ops.track(req,3,login):
            mark_stage('gateway')
            assert ops.read(req,3,login,gateway)['position']==7
            assert ops.read(req,3,{'csrf':'other'},gateway) is None
            gateway.import_stage='private input'
            assert 'private input' not in str(ops.read(req,3,login,gateway))
            raise RuntimeError
    assert not ops.active
