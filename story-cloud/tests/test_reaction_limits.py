import json
import sqlite3

import pytest
from telethon import errors

from app.account_safety import protect
from app.account_access import AccountAccessError
from app.accounts import AccountDB
from app.db import now
from app.reaction_limits import (settings, save_settings, pacing_budget, author_used,
                                 record_flood_wait, RECOVERY_STEP)
from test_app import setup, account, login
from test_zavod_features import target


@pytest.fixture
def controls(setup,monkeypatch):
    client,db,gw,worker,config=setup
    clock=[now()]
    monkeypatch.setattr('app.db.now',lambda:clock[0])
    monkeypatch.setattr('app.worker.now',lambda:clock[0])
    monkeypatch.setattr('app.reaction_limits.DEFAULT_SETTINGS',
                        {'minute_limit':6,'hour_limit':60,'interval_seconds':10})
    account(db,config);sent=[]
    async def stories(person):return [{'id':s,'expires':clock[0]+3600} for s in (7,8,9)]
    async def premium(person):return False
    async def react(person,story_id,emoji='👍'):sent.append((person['user_id'],story_id,emoji))
    gw.stories=stories;gw.premium_for_person=premium;gw.react_story=react
    return client,db,gw,worker,config,clock,sent


def pending(controls,uid,story=7,*,status='pending',stamp=None):
    _,db,gw,_,_,clock,_=controls;person=gw.person(int(uid))
    if not db.one('SELECT 1 FROM people WHERE user_id=?',(str(uid),)):target(db,gw,int(uid))
    jid=db.create_job('view',{'user_ids':[str(uid)],'position':0,'delay':5,'auto_react':True,
                              'phase':'reactions','reaction_user':str(uid)})
    db.execute('''INSERT INTO reaction_tasks(account_id,user_id,story_id,job_id,status,expires,updated_at,emoji,author_policy)
        VALUES(?,?,?,?,?,?,?,?,?)''',('90000',str(uid),story,jid,status,clock[0]+3600,
                                    clock[0] if stamp is None else stamp,'👍','nonpremium'))
    return jid


async def ready(db,worker):
    jid=db.claim()
    if jid:await worker.process(jid,read_steps=1)
    return jid


async def drain(controls,steps=40):
    _,db,_,worker,_,clock,_=controls
    for _ in range(steps):
        if await ready(db,worker):continue
        row=db.one("SELECT MIN(next_run) stamp FROM jobs WHERE status IN ('queued','waiting')")
        if not row or row['stamp'] is None:break
        clock[0]=max(clock[0]+1,row['stamp'])


@pytest.mark.asyncio
async def test_all_stories_are_viewed_but_only_the_latest_receives_a_reaction(controls):
    _,db,gw,_,_,_,sent=controls;target(db,gw)
    jid=db.create_job('view',{'user_ids':['11111'],'position':0,'delay':5,'auto_react':True})
    await drain(controls)
    assert db.job(jid)['viewed']==3 and db.job(jid)['reacted']==1
    assert len(sent)==1 and sent[0][1]==9
    assert db.one('SELECT COUNT(*) n FROM views')['n']==3


@pytest.mark.asyncio
async def test_author_limit_spans_jobs_and_expires_after_24_hours(controls):
    _,db,gw,_,_,clock,sent=controls;target(db,gw)
    def job():return db.create_job('view',{'user_ids':['11111'],'position':0,'delay':5,'auto_react':True})
    job();await drain(controls)
    first_stamp=db.one('SELECT updated_at FROM reaction_tasks')['updated_at']
    async def newer(person):return [{'id':10,'expires':clock[0]+3600},{'id':11,'expires':clock[0]+3600}]
    gw.stories=newer;second=job();await drain(controls)
    assert len(sent)==1 and db.job(second)['viewed']==2 and db.job(second)['reacted']==0
    clock[0]=first_stamp+86401
    async def newest(person):return [{'id':12,'expires':clock[0]+3600}]
    gw.stories=newest;job();await drain(controls)
    assert len(sent)==2 and sent[-1][1]==12


@pytest.mark.asyncio
@pytest.mark.parametrize('status',['sending','uncertain','done','rejected'])
async def test_prior_author_effects_and_unknowns_block_a_second_story(controls,status):
    _,db,gw,worker,_,_,sent=controls
    old=pending(controls,11111,status=status)
    db.update_job(old,status='done')
    jid=db.create_job('view',{'user_ids':['11111'],'position':0,'delay':5,'auto_react':True})
    await drain(controls)
    assert not sent and db.job(jid)['viewed']==3


@pytest.mark.asyncio
async def test_existing_telegram_reaction_prevents_more_reactions_to_the_same_author(controls):
    _,db,gw,_,_,clock,sent=controls;target(db,gw)
    async def stories(person):return [{'id':7,'expires':clock[0]+3600,'has_reaction':True},
                                      {'id':8,'expires':clock[0]+3600}]
    gw.stories=stories
    jid=db.create_job('view',{'user_ids':['11111'],'position':0,'delay':5,'auto_react':True})
    await drain(controls)
    assert not sent and db.job(jid)['viewed']==2


@pytest.mark.asyncio
async def test_legacy_multiple_pending_reactions_send_only_one(controls):
    _,db,_,_,_,clock,sent=controls;jid=pending(controls,11111)
    db.execute('''INSERT INTO reaction_tasks(account_id,user_id,story_id,job_id,status,expires,updated_at,emoji,author_policy)
        VALUES(?,?,?,?,?,?,?,?,?)''',('90000','11111',8,jid,'pending',clock[0]+3600,clock[0],'🔥','alternating'))
    await drain(controls)
    assert len(sent)==1 and db.job(jid)['reacted']==1
    assert db.one('SELECT status FROM reaction_tasks WHERE story_id=8')['status']=='skipped'


@pytest.mark.asyncio
async def test_known_rejection_consumes_the_author_allowance_and_pacing_attempt(controls):
    _,db,gw,_,_,_,sent=controls
    async def reject(*args,**kwargs):sent.append('rejected');raise errors.UserPrivacyRestrictedError(None)
    gw.react_story=reject;jid=pending(controls,11111)
    await drain(controls)
    assert sent==['rejected'] and db.job(jid)['reacted']==0
    assert db.one('SELECT status FROM reaction_tasks')['status']=='rejected'
    assert author_used(db,'90000','11111')
    assert pacing_budget(db)['hour_used']==1 and db.reaction_budget('90000')['used']==1


@pytest.mark.asyncio
async def test_one_pending_reservation_prevents_another_job_from_scheduling_same_author(controls):
    _,db,gw,_,_,_,sent=controls;jid=pending(controls,11111)
    db.update_job(jid,status='paused',pause_reason='manual')
    other=db.create_job('view',{'user_ids':['11111'],'position':0,'delay':5,'auto_react':True})
    await drain(controls)
    assert not sent and db.job(other)['viewed']==3
    assert db.one('SELECT COUNT(*) n FROM reaction_tasks')['n']==1
    assert db.job(jid)['status']=='paused'


@pytest.mark.asyncio
async def test_expired_pending_reaction_does_not_reserve_the_author(controls):
    _,db,gw,_,_,clock,sent=controls;old=pending(controls,11111)
    db.execute('UPDATE reaction_tasks SET expires=?',(clock[0]-1,))
    db.update_job(old,status='paused',pause_reason='manual')
    db.create_job('view',{'user_ids':['11111'],'position':0,'delay':5,'auto_react':True})
    await drain(controls)
    assert len(sent)==1 and sent[0][1]==9


@pytest.mark.asyncio
async def test_interval_is_shared_by_jobs_and_waiting_does_not_make_an_extra_premium_query(controls):
    _,db,gw,worker,_,clock,sent=controls;calls=[]
    async def premium(person):calls.append(person['user_id']);return False
    gw.premium_for_person=premium
    first=pending(controls,11111);second=pending(controls,22222)
    await ready(db,worker);await ready(db,worker)
    assert len(sent)==1 and calls==['11111']
    waiting=db.job(second)
    assert waiting['status']=='waiting' and waiting['pause_reason']=='reaction_rate'
    assert waiting['next_run']==clock[0]+10
    clock[0]+=10
    await drain(controls)
    assert len(sent)==2 and calls==['11111','22222']


def test_rolling_minute_and_hour_budgets_include_unknowns_and_rejected_attempts(controls):
    _,db,_,_,_,clock,_=controls
    save_settings(db,{'minute_limit':2,'hour_limit':3,'interval_seconds':1})
    for n,status in enumerate(['done','uncertain','rejected']):pending(controls,15000+n,status=status,stamp=clock[0]-20+n)
    p=pacing_budget(db)
    assert p['minute_used']==3 and p['hour_used']==3
    assert p['reason']=='hour' and p['next_available_at']==clock[0]-20+3601
    save_settings(db,{'minute_limit':2,'hour_limit':10,'interval_seconds':1})
    p=pacing_budget(db)
    assert p['reason']=='minute' and p['next_available_at']==clock[0]-19+61


def test_flood_wait_is_deduplicated_and_recovery_is_gradual(controls):
    _,db,_,_,_,clock,_=controls;base=clock[0]
    assert record_flood_wait(db,60)==base+60
    record_flood_wait(db,30)
    assert db.one("SELECT value FROM runtime WHERE key='reaction_flood_level'")['value']==1
    assert db.one("SELECT value FROM runtime WHERE key='telegram_wait_until'")['value']==base+60
    assert pacing_budget(db)['reason']=='telegram'
    clock[0]=base+61;deadline=record_flood_wait(db,30)
    assert db.one("SELECT value FROM runtime WHERE key='reaction_flood_level'")['value']==2
    clock[0]=deadline
    assert pacing_budget(db)['effective_interval']==40
    clock[0]+=RECOVERY_STEP
    assert pacing_budget(db)['effective_interval']==20
    clock[0]+=RECOVERY_STEP
    assert pacing_budget(db)['effective_interval']==10


def test_recovery_interval_uses_the_next_faster_phase_without_oversleeping(controls):
    _,db,_,_,_,clock,_=controls
    save_settings(db,{'minute_limit':6,'hour_limit':60,'interval_seconds':300})
    deadline=record_flood_wait(db,1);clock[0]=deadline+1;deadline=record_flood_wait(db,1)
    clock[0]=deadline+RECOVERY_STEP-10
    pending(controls,11111,status='done',stamp=clock[0])
    assert pacing_budget(db)['next_available_at']==clock[0]+600


def test_pacing_settings_cannot_remove_telegram_or_manual_pauses(controls):
    _,db,_,_,_,clock,_=controls
    paused=pending(controls,11111);db.update_job(paused,status='paused',pause_reason='manual')
    waiting=pending(controls,22222);db.update_job(waiting,status='waiting',pause_reason='reaction_rate',next_run=clock[0]+999)
    deadline=record_flood_wait(db,120)
    save_settings(db,{'minute_limit':30,'hour_limit':777,'interval_seconds':1})
    assert db.job(paused)['status']=='paused' and db.job(paused)['pause_reason']=='manual'
    assert db.job(waiting)['next_run']==deadline and db.claim() is None
    protect(db,AccountAccessError('ACCOUNT_FROZEN','Заморожен'))
    clock[0]=deadline+1
    assert db.claim() is None


def test_pacing_and_author_state_survive_backup_restore_and_are_account_scoped(controls,tmp_path):
    _,db,_,_,config,clock,_=controls
    pending(controls,11111,status='uncertain')
    save_settings(db,{'minute_limit':3,'hour_limit':20,'interval_seconds':15})
    record_flood_wait(db,60)
    other=AccountDB(db.path,2);account(other,config)
    assert settings(other)=={'minute_limit':6,'hour_limit':60,'interval_seconds':10}
    assert pacing_budget(other)['hour_used']==0 and not author_used(other,'90000','11111')
    backup=tmp_path/'restored.sqlite3'
    with db.connect() as source,sqlite3.connect(backup) as destination:source.backup(destination)
    restored=AccountDB(backup);restored.recover()
    assert settings(restored)['interval_seconds']==15
    assert pacing_budget(restored)['reason']=='telegram'
    assert author_used(restored,'90000','11111')
    assert not author_used(AccountDB(backup,2),'90000','11111')


@pytest.mark.asyncio
async def test_lost_reaction_response_is_not_repeated_for_another_story(controls):
    _,db,gw,_,_,clock,sent=controls;target(db,gw)
    async def uncertain(person,story_id,emoji='👍'):
        sent.append(story_id);raise TimeoutError('synthetic-private-detail')
    gw.react_story=uncertain
    db.create_job('view',{'user_ids':['11111'],'position':0,'delay':5,'auto_react':True})
    await drain(controls)
    assert db.one('SELECT status FROM reaction_tasks')['status']=='uncertain'
    async def newer(person):return [{'id':10,'expires':clock[0]+3600}]
    gw.stories=newer
    second=db.create_job('view',{'user_ids':['11111'],'position':0,'delay':5,'auto_react':True})
    await drain(controls)
    assert sent==[9] and db.job(second)['viewed']==1 and db.job(second)['reacted']==0


@pytest.mark.asyncio
async def test_premium_flood_wait_keeps_the_same_pending_reaction_and_waits(controls):
    _,db,gw,worker,_,clock,sent=controls;jid=pending(controls,11111)
    async def limited(person,story_id,emoji='👍'):
        sent.append(story_id)
        if len(sent)==1:raise errors.FloodPremiumWaitError(None,60)
    gw.react_story=limited
    await ready(db,worker)
    assert db.one('SELECT status FROM reaction_tasks')['status']=='pending'
    assert db.reaction_budget('90000')['used']==1
    assert db.one("SELECT value FROM runtime WHERE key='reaction_flood_level'")['value']==1
    assert db.claim() is None and db.job(jid)['next_run']==clock[0]+60
    clock[0]+=60;await drain(controls)
    assert sent==[7,7] and db.job(jid)['reacted']==1
    assert db.reaction_budget('90000')['used']==2


@pytest.mark.asyncio
async def test_short_flood_rejections_still_obey_the_adaptive_interval(controls):
    _,db,gw,worker,_,clock,sent=controls;pending(controls,11111);base=clock[0]
    async def limited(person,story_id,emoji='👍'):
        sent.append(clock[0]);raise errors.FloodWaitError(None,1)
    gw.react_story=limited
    await ready(db,worker)
    clock[0]=base+1;await ready(db,worker)
    assert sent==[base]
    assert db.one("SELECT next_run FROM jobs WHERE status='waiting'")['next_run']==base+20
    clock[0]=base+20;await ready(db,worker)
    assert sent==[base,base+20] and db.reaction_budget('90000')['used']==2


@pytest.mark.asyncio
async def test_premium_flood_view_rejection_does_not_become_an_unknown_effect(controls):
    _,db,gw,worker,_,clock,_=controls;target(db,gw)
    async def limited(person,ids):raise errors.FloodPremiumWaitError(None,60)
    gw.register_views=limited
    jid=db.create_job('view',{'user_ids':['11111'],'position':0,'delay':5,'auto_react':True})
    await ready(db,worker)
    assert db.job(jid)['viewed']==0 and db.job(jid)['unconfirmed']==0
    assert db.one('SELECT COUNT(*) n FROM view_attempts')['n']==0
    assert not db.one('SELECT * FROM reaction_tasks')
    assert db.claim() is None


@pytest.mark.asyncio
async def test_durable_reservation_is_flushed_before_the_reaction_packet(controls):
    _,db,gw,worker,_,_,sent=controls;pending(controls,11111);flushed=[]
    class Storage:
        ready=True;restore_generation=0
        async def flush(self):
            if db.one("SELECT 1 FROM reaction_tasks WHERE status='sending'"):
                flushed.append(True)
                assert pacing_budget(db)['minute_used']==1
    worker.storage=Storage()
    async def react(person,story_id,emoji='👍'):
        assert flushed;sent.append(story_id)
    gw.react_story=react
    await ready(db,worker)
    assert sent==[7]


def test_pacing_api_requires_auth_csrf_valid_limits_and_scopes_writes(controls):
    client,db,_,_,config,_,_=controls
    body={'minute_limit':3,'hour_limit':20,'interval_seconds':15}
    assert client.post('/api/account/safety/reaction-pacing',json=body).status_code==401
    login(client)
    assert client.post('/api/account/safety/reaction-pacing',json=dict(body,minute_limit=0)).status_code==422
    assert client.post('/api/account/safety/reaction-pacing',json=dict(body,interval_seconds='15')).status_code==422
    other=client.app.state.hub.databases[2];account(other,config)
    result=client.post('/api/account/safety/reaction-pacing',json=body,headers={'X-Story-Account':'2'})
    assert result.status_code==200 and settings(other)==body
    assert settings(db)=={'minute_limit':6,'hour_limit':60,'interval_seconds':10}
    assert client.get('/api/state').json()['reaction_pacing_version']==1
    client.headers.pop('X-CSRF-Token')
    assert client.post('/api/account/safety/reaction-pacing',json=body).status_code==403
