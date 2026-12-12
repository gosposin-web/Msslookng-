import json

import pytest

from app import dashboard as reports
from app.db import now
from test_app import setup, account, login
from test_masslook_tasks import create


def view(db, author, story, stamp):
    db.execute('INSERT INTO views VALUES(?,?,?,?)',(db.account()['user_id'],str(author),story,stamp))


def reaction(db, author, story, stamp, status='done'):
    db.execute('INSERT INTO reaction_tasks(account_id,user_id,story_id,job_id,status,expires,updated_at) VALUES(?,?,?,?,?,?,?)',
               (db.account()['user_id'],str(author),story,'synthetic-job',status,stamp+3600,stamp))


def second_account(db,config):
    account(db,config)
    db.execute("UPDATE account SET user_id='90015',name='Second owner'")


def test_dashboard_counts_actual_24h_results_and_deduplicates_global_authors(setup,monkeypatch):
    client,db,_,_,config=setup;account(db,config);login(client)
    stamp=now();monkeypatch.setattr('app.db.now',lambda:stamp)
    other=client.app.state.hub.databases[15];second_account(other,config)
    view(db,111,1,stamp-7200);view(db,111,2,stamp-3600);view(other,111,1,stamp-30)
    view(db,999,9,stamp-86400)  # Exact cutoff is outside the rolling window.
    db.execute('INSERT INTO view_attempts VALUES(?,?,?,?)',('90000','111',1,stamp-20))
    db.execute('INSERT INTO view_attempts VALUES(?,?,?,?)',('90000','222',3,stamp-10))
    reaction(db,111,1,stamp-40);reaction(other,111,1,stamp-20)
    reaction(db,333,4,stamp-10,'uncertain')
    result=client.get('/api/dashboard').json()
    assert result['totals']=={'views':3,'authors':1,'reactions':2,'unconfirmed_stories':1,'unconfirmed_reactions':1}
    assert result['window_start']==stamp-86400 and len(result['series'])==24
    assert sum(b['views'] for b in result['series'])==3
    assert sum(b['reactions'] for b in result['series'])==2
    first=result['accounts'][0]
    assert first['view_budget']['used']==db.view_budget()['used']==3
    scoped=client.get('/api/dashboard?scope=account',headers={'X-Story-Account':'15'}).json()
    assert len(scoped['accounts'])==1 and scoped['accounts'][0]['slot']==15
    assert scoped['totals']['views']==1 and scoped['totals']['authors']==1


def test_dashboard_does_not_write_change_pauses_or_contact_telegram(setup):
    client,db,gw,_,config=setup;account(db,config);login(client)
    task=create(client).json()['id']
    client.post('/api/masslook/tasks/'+task+'/control',json={'action':'pause'})
    wait=now()+3600;db.execute("INSERT INTO runtime VALUES('telegram_wait_until',?)",(wait,))
    async def forbidden(*args,**kwargs):raise AssertionError('Dashboard must never call Telegram')
    for name in ('gather','stories','premium_for_person','register_views','react_story','read_profile'):
        setattr(gw,name,forbidden)
    changes=[];db.on_change=lambda:changes.append(True)
    for url in ['/api/dashboard','/api/dashboard/tasks','/api/dashboard/tasks/task/'+task]:
        response=client.get(url);assert response.status_code==200,response.text
        assert 'credential' not in response.text and 'secret-session' not in response.text and 'peer' not in response.json()
    assert not changes
    assert db.one("SELECT value FROM runtime WHERE key='telegram_wait_until'")['value']==wait
    assert db.one('SELECT status FROM masslook_tasks WHERE id=?',(task,))['status']=='paused'


def test_all_accounts_use_one_read_snapshot_while_another_account_updates(setup,monkeypatch):
    client,db,_,_,config=setup;account(db,config);login(client)
    other=client.app.state.hub.databases[15];second_account(other,config)
    stamp=now();view(db,111,1,stamp-1);changed=[];original=reports._account
    def during(db_reader,identity,at):
        result=original(db_reader,identity,at)
        if db_reader.slot==1 and not changed:
            changed.append(True);view(other,222,1,stamp)
        return result
    monkeypatch.setattr(reports,'_account',during)
    assert client.get('/api/dashboard').json()['totals']['views']==1
    assert client.get('/api/dashboard').json()['totals']['views']==2


def test_file_cards_are_not_counted_as_hundreds_of_tasks_and_deleted_history_remains(setup):
    client,db,_,_,config=setup;account(db,config);login(client)
    task=create(client,refs='\n'.join('@synthetic_'+str(i) for i in range(200))).json()['id']
    view(db,111,1,now())
    state=client.get('/api/dashboard?scope=account').json()
    assert state['tasks']['queued']==1
    assert client.delete('/api/masslook/tasks/'+task).status_code==200
    assert client.get('/api/dashboard/tasks').json()['tasks']==[]
    assert client.get('/api/dashboard/tasks/task/'+task).status_code==404
    state=client.get('/api/dashboard?scope=account').json()
    assert state['totals']['views']==1 and state['tasks']['queued']==0


def test_task_metrics_are_lifetime_separate_from_account_24h_stats(setup):
    client,db,_,_,config=setup;account(db,config);login(client)
    task=create(client).json()['id']
    jobs=db.all('SELECT job_id FROM masslook_task_jobs WHERE task_id=? ORDER BY position',(task,))
    db.update_job(jobs[0]['job_id'],status='done',checked=100,found=10,viewed=8,viewed_users=3,reacted=2)
    db.update_job(jobs[1]['job_id'],status='waiting',pause_reason='discovery_budget',next_run=now()+600,checked=50,found=5,unconfirmed=2)
    db.execute('UPDATE jobs SET created_at=?,work_ms=60000,query_count=8,cache_hits=40,metrics_started_at=?,metrics_base_checked=25,reaction_stats=? WHERE id=?',
               (now()-7*86400,now(),json.dumps({'disabled':3}),jobs[0]['job_id']))
    result=client.get('/api/dashboard/tasks/task/'+task).json()
    assert result['period']=='lifetime' and result['task']['status']=='waiting'
    assert result['totals']['checked']==150 and result['totals']['viewed']==8
    assert result['totals']['checks_per_minute']==75 and result['totals']['unconfirmed']==2
    assert result['total_steps']==2 and result['finished_steps']==1
    assert result['reaction_stats']=={'disabled':3}
    assert client.get('/api/dashboard?scope=account').json()['totals']['views']==0
    child=jobs[0]['job_id']
    assert client.get('/api/dashboard/tasks/job/'+child).status_code==409


def test_task_picker_paginates_and_literal_search_is_not_sql_pattern(setup):
    client,db,_,_,config=setup;account(db,config);login(client)
    task=create(client,name='Особое %_ задание').json()['id']
    for _ in range(54):db.create_job('view',{'user_ids':[]})
    first=client.get('/api/dashboard/tasks').json();second=client.get('/api/dashboard/tasks?offset=50').json()
    assert first['total']==55 and len(first['tasks'])==50 and len(second['tasks'])==5
    assert len({(row['kind'],row['id']) for row in first['tasks']+second['tasks']})==55
    match=client.get('/api/dashboard/tasks',params={'search':'%_'}).json()
    assert match['total']==1 and match['tasks'][0]['id']==task


def test_dashboard_auth_scope_validation_private_etag_and_missing_task(setup,monkeypatch):
    client,db,_,_,config=setup
    for url in ['/api/dashboard','/api/dashboard/tasks','/api/dashboard/tasks/job/missing']:
        assert client.get(url).status_code==401
    account(db,config);login(client);stamp=now();monkeypatch.setattr('app.db.now',lambda:stamp)
    first=client.get('/api/dashboard');assert first.status_code==200
    assert 'private' in first.headers['cache-control']
    assert client.get('/api/dashboard',headers={'If-None-Match':first.headers['etag']}).status_code==304
    assert client.get('/api/dashboard?scope=surprise').status_code==422
    for query in ['offset=-1','offset=99999999999999999999','search='+'x'*81]:
        assert client.get('/api/dashboard/tasks?'+query).status_code==422
    assert client.get('/api/dashboard/tasks/job/missing').status_code==404
    assert client.get('/api/dashboard/tasks/no_kind/missing').status_code==422
    assert client.get('/api/dashboard',headers={'X-Story-Account':'16'}).status_code==400


def test_task_details_do_not_cross_account_boundaries(setup):
    client,db,_,_,config=setup;account(db,config);login(client)
    task=create(client).json()['id'];other=client.app.state.hub.databases[15];second_account(other,config)
    assert client.get('/api/dashboard/tasks/task/'+task,headers={'X-Story-Account':'15'}).status_code==404
    assert client.get('/api/dashboard/tasks',headers={'X-Story-Account':'15'}).json()['tasks']==[]


def test_future_dated_results_are_flagged_and_do_not_inflate_activity_chart(setup,monkeypatch):
    client,db,_,_,config=setup;account(db,config);login(client)
    stamp=now();monkeypatch.setattr('app.db.now',lambda:stamp)
    view(db,111,1,stamp+60)
    result=client.get('/api/dashboard').json()
    assert result['future_records']==1 and result['totals']['views']==0
    assert sum(b['views'] for b in result['series'])==0
    assert result['accounts'][0]['view_budget']['used']==1
