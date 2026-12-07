import json
import sqlite3
import subprocess
import sys
from datetime import datetime

import pytest

from app.accounts import AccountDB
from app.account_access import AccountAccessError
from app.account_safety import protect
from app.work_schedule import normalize, save, state, KEY
from test_app import setup, account, login
from test_zavod_features import target


def stamp(text):
    return int(datetime.fromisoformat(text).timestamp())


def conf(*windows, zone='Europe/Moscow', mode='intervals'):
    return {'mode':mode,'timezone':zone,'intervals':[{'start':a,'end':b} for a,b in windows]}


@pytest.fixture
def scheduled(setup,monkeypatch):
    client,db,gw,worker,config=setup
    clock=[stamp('2026-12-07T10:59:00+03:00')]
    monkeypatch.setattr('app.db.now',lambda:clock[0])
    monkeypatch.setattr('app.worker.now',lambda:clock[0])
    account(db,config)
    async def stories(person):return [{'id':10,'expires':clock[0]+3600}]
    async def premium(person):return False
    gw.stories=stories;gw.premium_for_person=premium
    return client,db,gw,worker,config,clock


def test_missing_settings_preserve_24h_and_repeated_closed_claims_make_no_writes(scheduled):
    _,db,_,_,_,clock=scheduled
    jid=db.create_job('scan',{})
    assert state(db)['allowed'] and db.claim()==jid
    db.requeue(jid)
    save(db,conf(('11:00','15:00')))
    writes=[];db.on_change=lambda:writes.append(True)
    for _ in range(3):assert db.claim() is None
    assert not writes and db.job(jid)['status']=='queued'
    clock[0]=stamp('2026-12-07T11:00:00+03:00')
    assert db.claim()==jid


@pytest.mark.parametrize('local,allowed,next_open',[
 ('10:59:59',False,'11:00:00'),('11:00:00',True,None),('14:59:59',True,None),
 ('15:00:00',False,'19:00:00'),('19:00:00',True,None),('23:29:59',True,None),
 ('23:30:00',False,'next'),
])
def test_multiple_windows_use_half_open_boundaries(scheduled,local,allowed,next_open):
    _,db,_,_,_,clock=scheduled
    save(db,conf(('11:00','15:00'),('19:00','23:30')))
    clock[0]=stamp('2026-12-07T'+local+'+03:00');s=state(db)
    assert s['allowed'] is allowed
    if next_open:assert s['next_open_at']==stamp(('2026-12-08T11:00:00' if next_open=='next' else '2026-12-07T'+next_open)+'+03:00')


def test_overnight_overlaps_and_midnight_are_one_continuous_window(scheduled):
    _,db,_,_,_,clock=scheduled
    save(db,conf(('22:00','02:00'),('01:00','03:00')))
    clock[0]=stamp('2026-12-07T23:30:00+03:00')
    assert state(db)['closes_at']==stamp('2026-12-08T03:00:00+03:00')
    clock[0]=stamp('2026-12-08T02:30:00+03:00');assert state(db)['allowed']
    save(db,conf(('23:00','00:00')))
    clock[0]=stamp('2026-12-08T00:00:00+03:00');assert not state(db)['allowed']


def test_dst_gap_and_both_repeated_hours_follow_the_selected_wall_clock(scheduled):
    _,db,_,_,_,clock=scheduled
    save(db,conf(('02:15','03:15'),zone='Europe/Berlin'))
    clock[0]=stamp('2026-03-29T00:59:00+00:00')
    assert state(db)['next_open_at']==stamp('2026-03-29T01:00:00+00:00')
    clock[0]+=60
    assert state(db)['allowed'] and state(db)['closes_at']==stamp('2026-03-29T01:15:00+00:00')
    save(db,conf(('02:10','02:20'),zone='Europe/Berlin'))
    for utc in ['00:15','01:15']:
        clock[0]=stamp('2026-10-25T'+utc+':00+00:00');assert state(db)['allowed']
    clock[0]=stamp('2026-10-25T00:21:00+00:00')
    assert not state(db)['allowed'] and state(db)['next_open_at']==stamp('2026-10-25T01:10:00+00:00')


@pytest.mark.parametrize('value',[
 conf(),conf(('11:00','11:00')),conf(('25:00','15:00')),conf(('11:00','15:00'),zone='../etc/passwd'),
 conf(('11:00','15:00'),zone='Not/AZone'),conf(*[('01:00','02:00')]*9),
 {'mode':'surprise','timezone':'UTC','intervals':[]},
])
def test_invalid_settings_do_not_replace_the_saved_schedule(scheduled,value):
    _,db,_,_,_,_=scheduled;save(db,conf(('11:00','15:00')))
    with pytest.raises(ValueError):save(db,value)
    assert state(db)['settings']==conf(('11:00','15:00'))


def test_persistence_isolation_and_old_snapshot_restore(scheduled,tmp_path):
    _,db,_,_,config,clock=scheduled;save(db,conf(('11:00','15:00')))
    other=AccountDB(db.path,2);account(other,config)
    assert state(other)['allowed'] and not state(db)['allowed']
    path=tmp_path/'copy.sqlite3'
    with db.connect() as c,sqlite3.connect(path) as dest:c.backup(dest)
    restored=AccountDB(path);restored.recover()
    assert state(restored)['settings']==conf(('11:00','15:00'))
    assert state(AccountDB(path,2))['allowed']
    restored.execute('DELETE FROM runtime WHERE key=?',(KEY,))
    assert state(restored)['allowed']


def test_corrupted_saved_schedule_fails_closed_and_can_be_repaired(scheduled):
    _,db,_,_,_,_=scheduled;db.execute('INSERT INTO runtime VALUES(?,?)',(KEY,'{broken'))
    jid=db.create_job('scan',{})
    assert state(db)['invalid'] and db.claim() is None
    save(db,conf(mode='always'));assert db.claim()==jid


def test_editing_schedule_preserves_manual_account_and_telegram_stops(scheduled):
    _,db,_,_,_,clock=scheduled
    manual=db.create_job('scan',{});db.update_job(manual,status='paused',pause_reason='manual')
    waiting=db.create_job('scan',{});db.update_job(waiting,status='waiting',pause_reason='work_schedule',next_run=clock[0]+9999)
    db.execute("INSERT INTO runtime VALUES('telegram_wait_until',?)",(clock[0]+600,))
    save(db,conf(mode='always'))
    assert db.job(waiting)['next_run']==clock[0]+600 and db.job(manual)['status']=='paused'
    assert db.claim() is None
    protect(db,AccountAccessError('ACCOUNT_FROZEN','Заморожен'))
    clock[0]+=700;save(db,conf(mode='always'))
    assert db.claim() is None and db.job(waiting)['pause_reason']=='account'


@pytest.mark.asyncio
async def test_window_closing_during_view_intent_flush_does_not_send_or_become_uncertain(scheduled):
    _,db,gw,worker,_,clock=scheduled;target(db,gw);calls=[]
    clock[0]=stamp('2026-12-07T14:59:59+03:00');save(db,conf(('11:00','15:00')))
    jid=db.create_job('view',{'user_ids':['11111'],'position':0,'delay':5,'auto_react':True})
    class Storage:
        ready=True;restore_generation=0
        async def flush(self):
            if db.one('SELECT 1 FROM view_attempts'):clock[0]=stamp('2026-12-07T15:00:00+03:00')
    worker.storage=Storage()
    async def view(*args):calls.append(True);return True
    gw.register_views=view
    await worker.process(db.claim())
    job=db.job(jid)
    assert not calls and job['status']=='waiting' and job['pause_reason']=='work_schedule'
    assert job['payload']['position']==0 and 'uncertain' not in job['payload']
    assert db.view_budget()['used']==0 and job['unconfirmed']==0


@pytest.mark.asyncio
async def test_window_closing_before_reaction_removes_known_unsent_attempt(scheduled):
    _,db,gw,worker,_,clock=scheduled;target(db,gw);calls=[]
    clock[0]=stamp('2026-12-07T14:59:59+03:00');save(db,conf(('11:00','15:00')))
    jid=db.create_job('view',{'user_ids':['11111'],'position':0,'delay':5,'auto_react':True,'phase':'reactions','reaction_user':'11111'})
    db.execute('INSERT INTO reaction_tasks(account_id,user_id,story_id,job_id,status,expires,updated_at) VALUES(?,?,?,?,?,?,?)',('90000','11111',10,jid,'pending',clock[0]+3600,clock[0]))
    class Storage:
        ready=True;restore_generation=0
        async def flush(self):
            if db.one("SELECT 1 FROM reaction_tasks WHERE status='sending'"):clock[0]=stamp('2026-12-07T15:00:00+03:00')
    worker.storage=Storage()
    async def react(*args,**kwargs):calls.append(True)
    gw.react_story=react
    await worker.process(db.claim())
    assert not calls and db.job(jid)['pause_reason']=='work_schedule'
    assert db.one('SELECT status FROM reaction_tasks')['status']=='pending'
    assert db.reaction_budget('90000')['used']==0


@pytest.mark.asyncio
async def test_window_closing_before_post_send_keeps_the_prepared_post(scheduled):
    _,db,gw,worker,_,clock=scheduled;calls=[]
    clock[0]=stamp('2026-12-07T14:59:59+03:00');save(db,conf(('11:00','15:00')))
    db.execute('INSERT INTO channels VALUES(?,?,?,?,?)',('70001','test','test',b'synthetic',clock[0]))
    jid=db.create_job('channel_posts',{'channel_id':'70001','post_links':['https://t.me/source/1'],'position':0,'delay':5})
    async def prepare(*args):return {'ids':[1],'keys':['source:1']}
    async def forward(*args):calls.append(True);return 1
    gw.prepare_channel_post=prepare;gw.forward_channel_post=forward
    class Storage:
        ready=True;restore_generation=0
        async def flush(self):
            if db.job(jid)['payload'].get('sending'):clock[0]=stamp('2026-12-07T15:00:00+03:00')
    worker.storage=Storage();await worker.process(db.claim())
    p=db.job(jid)['payload']
    assert not calls and 'sending' not in p and p['position']==0 and 'prepared' in p
    assert db.job(jid)['pause_reason']=='work_schedule'


def test_schedule_api_auth_validation_account_scope_and_private_etag(scheduled):
    client,db,_,_,config,_=scheduled;body=conf(('11:00','15:00'),('19:00','23:30'))
    assert client.post('/api/account/work-schedule',json=body).status_code==401
    login(client);other=client.app.state.hub.databases[2];account(other,config)
    assert client.post('/api/account/work-schedule',json=body,headers={'X-Story-Account':'2'}).status_code==200
    assert state(db)['settings']['mode']=='always' and state(other)['settings']==body
    assert client.post('/api/account/work-schedule',json=conf(('11:00','11:00'))).status_code==422
    r=client.get('/api/state');assert r.json()['work_schedule_version']==1
    assert client.get('/api/state',headers={'If-None-Match':r.headers['etag']}).status_code==304
    client.headers.pop('X-CSRF-Token')
    assert client.post('/api/account/work-schedule',json=body).status_code==403


def test_timezone_package_works_without_system_zoneinfo():
    subprocess.run([sys.executable,'-c',"from zoneinfo import ZoneInfo; assert ZoneInfo('Europe/Moscow'); assert ZoneInfo('Europe/Berlin')"],env={'PYTHONTZPATH':''},check=True)
