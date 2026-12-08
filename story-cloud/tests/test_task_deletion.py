import asyncio
import json
import sqlite3

import pytest

from app.accounts import AccountDB
from app.db import now
from app.task_deletion import hide_job
from app.masslook_tasks import create_task
from app.chat_files import parse_chat_file
from app.source_store import import_sources
from test_app import setup,account,login
from test_masslook_tasks import create
from test_zavod_features import target


def test_deleted_task_is_hidden_permanently_without_resurrecting_upload_retry(setup,tmp_path):
    client,db,_,_,config=setup;account(db,config);login(client)
    task=create(client).json()['id'];n=db.one('SELECT COUNT(*) n FROM jobs')['n']
    assert client.delete('/api/masslook/tasks/'+task).status_code==200
    assert client.delete('/api/masslook/tasks/'+task).json()['replayed']
    assert create(client).status_code==410
    assert client.get('/api/masslook/tasks/'+task).status_code==404
    assert client.post('/api/masslook/tasks/'+task+'/control',json={'action':'resume'}).status_code==404
    db.recover();db.resume_automatic()
    assert client.get('/api/state').json()['masslook_tasks']==[] and db.claim() is None
    assert db.one('SELECT COUNT(*) n FROM jobs')['n']==n
    backup=tmp_path/'copy.sqlite3'
    with db.connect() as src,sqlite3.connect(backup) as dst:src.backup(dst)
    restored=AccountDB(backup);restored.recover()
    assert restored.one('SELECT hidden FROM masslook_tasks WHERE id=?',(task,))['hidden']==1
    assert restored.claim() is None


def test_deletion_auth_csrf_isolation_and_child_guard(setup):
    client,db,_,_,config=setup
    assert client.delete('/api/jobs/missing').status_code==401
    account(db,config);login(client);task=create(client).json()['id']
    child=db.one('SELECT job_id FROM masslook_task_jobs WHERE task_id=?',(task,))['job_id']
    assert client.delete('/api/jobs/'+child).status_code==409
    other=client.app.state.hub.databases[15];account(other,config)
    assert client.delete('/api/masslook/tasks/'+task,headers={'X-Story-Account':'15'}).status_code==404
    assert client.delete('/api/jobs/'+child,headers={'X-Story-Account':'15'}).status_code==404
    token=client.headers.pop('X-CSRF-Token')
    assert client.delete('/api/masslook/tasks/'+task).status_code==403
    client.headers['X-CSRF-Token']=token
    assert db.one('SELECT hidden FROM masslook_tasks WHERE id=?',(task,))['hidden']==0


def test_completed_and_failed_jobs_disappear_from_list_and_counts(setup):
    client,db,_,_,config=setup;account(db,config);login(client)
    ids=[db.create_job('view',{'user_ids':[]}) for _ in range(2)]
    db.update_job(ids[0],status='done',viewed=3);db.update_job(ids[1],status='failed')
    for jid in ids:assert client.delete('/api/jobs/'+jid).status_code==200
    state=client.get('/api/state').json()
    assert state['jobs']==[] and state['job_total']==0 and state['job_counts']=={}
    assert db.one('SELECT COUNT(*) n FROM jobs')['n']==2
    assert client.post('/api/jobs/'+ids[0]+'/control',json={'action':'resume'}).status_code==404
    # Even a late completion/requeue cannot make a hidden job runnable or visible.
    db.update_job(ids[0],status='queued');assert db.claim() is None
    db.update_job(ids[0],status='running');assert not db.running(ids[0])
    assert client.get('/api/state').json()['jobs']==[]


def test_deletion_keeps_view_and_reaction_quota_evidence(setup):
    client,db,gw,_,config=setup;account(db,config);login(client);target(db,gw)
    jid=db.create_job('view',{'user_ids':['11111']})
    db.execute('INSERT INTO views VALUES(?,?,?,?)',('90000','11111',1,now()))
    db.execute('INSERT INTO view_attempts VALUES(?,?,?,?)',('90000','11111',2,now()))
    for story,status in enumerate(['done','uncertain','sending','pending'],3):
        db.execute('INSERT INTO reaction_tasks(account_id,user_id,story_id,job_id,status,expires,updated_at) VALUES(?,?,?,?,?,?,?)',('90000','11111',story,jid,status,now()+3600,now()))
    db.execute('INSERT INTO reaction_send_attempts VALUES(?,?,?,?,?,?)',('attempt','90000','11111',6,jid,now()))
    views=db.view_budget();reactions=db.reaction_budget('90000')
    assert client.delete('/api/jobs/'+jid).status_code==200
    assert db.view_budget()==views and db.reaction_budget('90000')==reactions
    assert [r['status'] for r in db.all('SELECT status FROM reaction_tasks ORDER BY story_id')]==['done','uncertain','sending','skipped']
    assert db.one('SELECT 1 FROM people WHERE user_id=?',('11111',)) # manual audience retained


def test_removed_legacy_import_does_not_reappear_on_adoption(setup):
    client,db,_,_,config=setup;account(db,config);login(client);data=b'@first_group\n@second_group'
    result=import_sources(db,parse_chat_file(data,'old.txt'),data,'members',300,True,'l'*32,auto_view=True)
    db.recover();task='legacy_'+result['import_id']
    assert client.delete('/api/masslook/tasks/'+task).status_code==200
    db.recover();db.recover()
    state=client.get('/api/state').json()
    assert state['masslook_tasks']==[] and state['source_imports']==[] and state['jobs']==[]
    assert db.one('SELECT COUNT(*) n FROM masslook_tasks')['n']==1


def test_deletion_frees_active_task_capacity_and_next_queue_head(setup,monkeypatch):
    client,db,_,_,config=setup;account(db,config);login(client)
    monkeypatch.setattr('app.masslook_tasks.MAX_ACTIVE_TASKS',1)
    first=create(client).json()['id'];assert create(client,key='b'*32).status_code==409
    assert client.delete('/api/masslook/tasks/'+first).status_code==200
    second=create(client,key='b'*32).json()['id']
    jid=db.claim();assert db.job(jid)['payload']['task_id']==second


@pytest.mark.asyncio
@pytest.mark.parametrize('confirmed',[True,False])
async def test_delete_during_inflight_view_keeps_result_or_unknown_and_sends_no_followup(setup,confirmed):
    client,db,gw,worker,config=setup;account(db,config);login(client);target(db,gw)
    entered=asyncio.Event();release=asyncio.Event();calls=[]
    async def stories(person):return [{'id':7,'expires':now()+3600}]
    async def send(person,ids):
        calls.append(ids);entered.set();await release.wait()
        if confirmed:return True
        raise TimeoutError('synthetic')
    gw.stories=stories;gw.register_views=send
    jid=db.create_job('view',{'user_ids':['11111'],'position':0,'delay':5,'auto_react':True})
    running=asyncio.create_task(worker.process(db.claim()))
    await asyncio.wait_for(entered.wait(),3)
    assert client.delete('/api/jobs/'+jid).status_code==200
    assert client.get('/api/state').json()['jobs']==[]
    release.set();await running
    assert len(calls)==1 and not db.one("SELECT 1 FROM reaction_tasks WHERE status='pending'")
    budget=db.view_budget();assert budget['used']==1 and budget['confirmed']==int(confirmed)
    assert db.job(jid)['hidden']==1 and db.claim() is None


def test_removing_500_chat_task_is_bounded_and_preserves_second_file(setup):
    client,db,_,_,config=setup;account(db,config);login(client)
    first=create(client,refs='\n'.join('@group_'+str(i) for i in range(500))).json()['id']
    second=create(client,key='b'*32).json()['id']
    assert client.delete('/api/masslook/tasks/'+first).status_code==200
    state=client.get('/api/state').json()
    assert [t['id'] for t in state['masslook_tasks']]==[second]
    assert state['max_file_chats']==500 and state['task_delete_version']==1
    assert db.one('SELECT COUNT(*) n FROM jobs WHERE hidden=1')['n']==500
    assert db.one('SELECT COUNT(*) n FROM jobs WHERE hidden=0')['n']==2
