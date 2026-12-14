import json
from datetime import datetime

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


def test_dashboard_counts_current_moscow_day_and_deduplicates_global_authors(setup,monkeypatch):
    client,db,_,_,config=setup;account(db,config);login(client)
    stamp=int(datetime.fromisoformat('2026-12-14T12:00:00+03:00').timestamp());monkeypatch.setattr('app.db.now',lambda:stamp)
    other=client.app.state.hub.databases[15];second_account(other,config)
    view(db,111,1,stamp-7200);view(db,111,2,stamp-3600);view(other,111,1,stamp-30)
    view(db,999,9,stamp-86400)  # Exact cutoff is outside the rolling window.
    db.execute('INSERT INTO view_attempts VALUES(?,?,?,?)',('90000','111',1,stamp-20))
    db.execute('INSERT INTO view_attempts VALUES(?,?,?,?)',('90000','222',3,stamp-10))
    reaction(db,111,1,stamp-40);reaction(other,111,1,stamp-20)
    reaction(db,333,4,stamp-10,'uncertain')
    result=client.get('/api/dashboard').json()
    assert result['totals']=={'views':3,'authors':1,'reactions':2,'unconfirmed_stories':1,'unconfirmed_reactions':1}
    assert result['window_start']==stamp-12*3600 and len(result['series'])==24
    assert result['version']==2 and result['period']=='day' and result['timezone']=='Europe/Moscow'
    assert result['reset_at']==stamp+12*3600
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


def test_task_metrics_are_lifetime_separate_from_account_day_stats(setup):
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
    assert client.get('/api/dashboard',headers={'X-Story-Account':'31'}).status_code==400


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


def test_midnight_resets_reporting_but_preserves_rolling_budgets_and_ledgers(setup,monkeypatch):
    client,db,_,_,config=setup;account(db,config);login(client)
    end=int(datetime.fromisoformat('2027-01-01T00:00:00+03:00').timestamp())
    start=end-86400;clock=[end-2];monkeypatch.setattr('app.db.now',lambda:clock[0])
    view(db,101,1,start-1);view(db,102,2,start);view(db,103,3,end-2)
    db.execute('INSERT INTO view_attempts VALUES(?,?,?,?)',('90000','104',4,end-2))
    reaction(db,103,3,end-2)
    before=client.get('/api/dashboard').json()
    assert before['totals']['views']==2 and before['totals']['authors']==2 and before['totals']['reactions']==1
    assert before['totals']['unconfirmed_stories']==1
    assert before['accounts'][0]['view_budget']['used']==4
    writes=[];db.on_change=lambda:writes.append(True)
    clock[0]=end
    after=client.get('/api/dashboard').json()
    assert after['totals']==dict.fromkeys(before['totals'],0)
    assert after['window_start']==end and after['reset_at']==end+86400
    assert after['accounts'][0]['view_budget']['used']==2
    assert after['accounts'][0]['reaction_budget']['used']==1
    assert not writes and db.one('SELECT COUNT(*) n FROM views')['n']==3
    assert sum(row['views']+row['reactions'] for row in after['series'])==0
    view(db,105,5,end)
    current=client.get('/api/dashboard').json()
    assert current['totals']['views']==1 and current['series'][0]['views']==1


def test_midnight_changes_etag_even_for_empty_statistics(setup,monkeypatch):
    client,db,_,_,config=setup;account(db,config);login(client)
    boundary=int(datetime.fromisoformat('2026-12-15T00:00:00+03:00').timestamp())
    clock=[boundary-1];monkeypatch.setattr('app.db.now',lambda:clock[0])
    first=client.get('/api/dashboard');clock[0]=boundary
    next_day=client.get('/api/dashboard',headers={'If-None-Match':first.headers['etag']})
    assert next_day.status_code==200 and next_day.headers['etag']!=first.headers['etag']
    assert next_day.json()['window_start']==boundary
    assert client.get('/api/dashboard',headers={'If-None-Match':next_day.headers['etag']}).status_code==304


def test_account_phone_is_cached_and_scoped_without_telegram_reads(setup):
    client,db,gw,_,config=setup;account(db,config);login(client)
    other=client.app.state.hub.databases[30];second_account(other,config)
    for source,number in [(db,'+19995550101'),(other,'+19995550102')]:
        source.execute('INSERT INTO account_profile(id,updated_at,phone) VALUES(1,?,?)',(now(),number))
    async def forbidden(*args,**kwargs):raise AssertionError('Phone reads must use the existing cache')
    gw.read_profile=forbidden;gw.client_for_account=forbidden
    all_data=client.get('/api/dashboard').json()
    assert {row['account']['phone'] for row in all_data['accounts']}=={'+19995550101','+19995550102'}
    scoped=client.get('/api/dashboard?scope=account',headers={'X-Story-Account':'30'})
    assert scoped.json()['accounts'][0]['account']['phone']=='+19995550102'
    assert '+19995550101' not in scoped.text and 'credential' not in scoped.text
    assert 'private' in scoped.headers['cache-control']


def test_restored_legacy_profile_gains_phone_column_without_overwriting_other_slots(setup):
    client,db,_,_,config=setup;account(db,config)
    other=client.app.state.hub.databases[30];second_account(other,config)
    db.execute('INSERT INTO account_profile(id,updated_at,phone) VALUES(1,?,?)',(now(),'+19995550101'))
    with db.connect() as c:c.execute('ALTER TABLE account_30_account_profile DROP COLUMN phone')
    db.initialize_schema()
    assert db.public_account()['phone']=='+19995550101'
    assert other.public_account()['phone']==''
