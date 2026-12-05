import json
from types import SimpleNamespace

import pytest
from telethon import functions, types

from app.accounts import AccountDB
from app.chat_files import parse_chat_file
from app.db import now
from app.source_store import import_sources
from app.telegram import TelegramGateway, ViewNotConfirmedError
from test_app import setup, account, login, source, tick


def create(client, *, name='Первая задача', refs='@first_group\n@second_group', key='a'*32, **settings):
    return client.post('/api/masslook/tasks', data={'name':name,'request_id':key,**settings},
                       files={'file':('chats.txt',refs.encode(),'text/plain')})


def test_files_belong_to_independent_named_tasks_and_upload_retries_are_idempotent(setup):
    client,db,_,_,config=setup
    account(db,config);login(client)
    first=create(client,mode='members',max_users='42')
    assert first.status_code==200,first.text
    repeated=create(client,mode='members',max_users='42')
    assert repeated.json()['id']==first.json()['id'] and repeated.json()['replayed']
    assert create(client,name='Другая',mode='members',max_users='42').status_code==409
    second=create(client,name='Вторая задача',refs='@first_group',key='b'*32,mode='authors',max_users='17')
    assert second.status_code==200,second.text
    state=client.get('/api/state').json()
    assert state['task_version']==3 and len(state['masslook_tasks'])==2
    assert state['jobs']==[]  # Child chats are shown inside their own task.
    assert db.one('SELECT COUNT(*) n FROM sources')['n']==0
    assert db.one('SELECT COUNT(*) n FROM jobs')['n']==3
    a=client.get('/api/masslook/tasks/'+first.json()['id']).json()
    b=client.get('/api/masslook/tasks/'+second.json()['id']).json()
    assert [c['ref'] for c in a['chats']]==['@first_group','@second_group']
    assert [c['ref'] for c in b['chats']]==['@first_group']
    assert db.job(a['chats'][0]['id'])['payload']['source']['max_users']==42
    assert db.job(b['chats'][0]['id'])['payload']['source']['mode']=='authors'
    assert db.job(b['chats'][0]['id'])['payload']['source']['max_users']==17
    assert 'fingerprint' not in json.dumps(state) and 'peer' not in json.dumps(a)


def test_tasks_and_chat_details_are_isolated_between_account_slots(setup):
    client,db,_,_,config=setup
    account(db,config);login(client)
    other=AccountDB(db.path,15);account(other,config)
    first=create(client).json()['id']
    client.headers['X-Story-Account']='15'
    assert client.get('/api/state').json()['masslook_tasks']==[]
    assert client.get('/api/masslook/tasks/'+first).status_code==404
    second=create(client,name='Аккаунт 15',key='b'*32).json()['id']
    assert len(client.get('/api/state').json()['masslook_tasks'])==1
    client.headers['X-Story-Account']='1'
    assert client.get('/api/masslook/tasks/'+second).status_code==404
    assert [t['id'] for t in client.get('/api/state').json()['masslook_tasks']]==[first]


@pytest.mark.asyncio
async def test_pausing_one_task_allows_the_next_task_and_manual_pause_survives_recovery(setup):
    client,db,gateway,worker,config=setup
    account(db,config);login(client)
    first=create(client,refs='@first_group').json()['id']
    second=create(client,name='Вторая',refs='@second_group',key='b'*32).json()['id']
    assert client.post('/api/masslook/tasks/'+first+'/control',json={'action':'pause'}).status_code==200
    db.recover();db.resume_automatic()
    for _ in range(12):await tick(db,worker)
    tasks={t['id']:t for t in client.get('/api/state').json()['masslook_tasks']}
    assert tasks[first]['status']=='paused' and tasks[second]['status']=='done'
    assert tasks[first]['viewed']==0 and tasks[second]['viewed']==1
    deadline=now()+70
    db.execute("INSERT INTO runtime VALUES('telegram_wait_until',?)",(deadline,))
    assert client.post('/api/masslook/tasks/'+first+'/control',json={'action':'resume'}).status_code==200
    assert db.claim() is None
    assert db.one("SELECT value FROM runtime WHERE key='telegram_wait_until'")['value']==deadline
    db.execute('DELETE FROM runtime')
    for _ in range(12):await tick(db,worker)
    assert len(gateway.calls)==1  # A second file cannot repeat an already-viewed story.


def test_task_chat_pagination_file_bounds_and_missing_account_are_explicit(setup):
    client,db,_,_,config=setup
    login(client)
    assert create(client).status_code==409
    account(db,config)
    result=create(client,refs='\n'.join('@group_'+str(i) for i in range(200)))
    assert result.status_code==200,result.text
    task_id=result.json()['id']
    page=client.get('/api/masslook/tasks/'+task_id+'?offset=150&limit=50').json()
    assert page['total']==200 and len(page['chats'])==50
    assert page['chats'][0]['ref']=='@group_150'
    assert client.get('/api/masslook/tasks/'+task_id+'?limit=200').status_code==400
    assert create(client,refs='\n'.join('@group_'+str(i) for i in range(201)),key='b'*32).status_code==400
    assert db.one('SELECT COUNT(*) n FROM jobs')['n']==200
    assert client.post('/api/masslook/tasks/'+task_id+'/control',json={'action':'cancel'}).status_code==200
    assert client.get('/api/state').json()['masslook_tasks'][0]['status']=='cancelled'


def test_existing_file_queue_is_adopted_without_losing_progress_or_creating_jobs(setup):
    client,db,_,_,config=setup
    account(db,config);login(client)
    data=b'@first_group\n@second_group'
    result=import_sources(db,parse_chat_file(data,'old.txt'),data,'members',300,True,'c'*32,auto_view=True)
    jobs=db.all('SELECT id FROM jobs ORDER BY rowid')
    db.update_job(jobs[0]['id'],checked=123,found=2,viewed=2,status='waiting',next_run=now()+60)
    db.recover();db.recover()
    state=client.get('/api/state').json()
    assert db.one('SELECT COUNT(*) n FROM jobs')['n']==2
    assert len(state['masslook_tasks'])==1 and state['jobs']==[]
    task=state['masslook_tasks'][0]
    assert task['id']=='legacy_'+result['import_id']
    assert (task['total'],task['checked'],task['found'],task['viewed'])==(2,123,2,2)


@pytest.mark.asyncio
async def test_old_negative_ack_pause_continues_automatically_and_cannot_resend(setup):
    _,db,gateway,worker,config=setup
    account(db,config);source(db)
    person=gateway.person(11111)
    jid=db.create_job('masslook',{'phase':'view','position':0,'user_ids':['11111'],'delay':5},'source')
    db.save_person(person,'source',jid)
    db.execute('UPDATE people SET stories=?,checked_at=?',(json.dumps([{'id':7,'expires':now()+3600}]),now()))
    db.execute('UPDATE job_people SET checked=1')
    db.update_job(jid,status='paused',unconfirmed=1,message='Telegram не подтвердил регистрацию просмотров. Они не включены в счётчик.')
    db.resume_automatic()
    assert db.job(jid)['status']=='queued' and db.job(jid)['payload']['position']==1
    assert db.one('SELECT COUNT(*) n FROM view_attempts')['n']==1
    for _ in range(12):await tick(db,worker)
    assert gateway.calls==[] and db.job(jid)['viewed']==0
    assert db.job(jid)['unconfirmed']==1


@pytest.mark.asyncio
async def test_daily_limit_automatically_waits_for_a_real_capacity_deadline(setup,monkeypatch):
    client,db,gateway,worker,config=setup
    account(db,config);source(db);login(client)
    stamp=now()-1000
    with db.connect() as c:
        c.executemany('INSERT INTO views VALUES(?,?,?,?)',[('90000','old_author',i,stamp) for i in range(200)])
    jid=client.post('/api/sources/source/masslook',json={'delay':5}).json()['id']
    for _ in range(3):
        await tick(db,worker)
        if db.job(jid)['status']=='waiting':break
    job=db.job(jid)
    assert job['status']=='waiting' and job['pause_reason']=='daily_limit'
    assert job['next_run']==stamp+86401 and gateway.calls==[]
    assert db.claim() is None
    monkeypatch.setattr('app.db.now',lambda:job['next_run'])
    assert db.claim()==jid


def gateway_stub(result):
    requests=[]
    async def client(request):requests.append(request);return result
    async def client_for_account():return client
    return SimpleNamespace(client_for_account=client_for_account,peer=lambda p:types.InputPeerUser(int(p['user_id']),42)),requests


def test_manual_pause_wins_a_race_with_automatic_limit_recovery(setup,monkeypatch):
    _,db,_,_,config=setup
    account(db,config)
    jid=db.create_job('masslook',{'phase':'view','user_ids':[]})
    db.update_job(jid,status='paused',message='Достигнут внутренний лимит: 200 историй за 24 часа.')
    def deadline(account_id):
        db.update_job(jid,status='paused',pause_reason='manual',message='Приостановлено пользователем.')
        return now()+60
    monkeypatch.setattr(db,'view_limit_deadline',deadline)
    db.resume_automatic()
    assert db.job(jid)['status']=='paused' and db.job(jid)['pause_reason']=='manual'


@pytest.mark.asyncio
@pytest.mark.parametrize('result',[[],[7]])
async def test_active_story_read_accepts_the_protocol_vector_including_empty(result):
    gateway,requests=gateway_stub(result)
    assert await TelegramGateway.register_views(gateway,{'user_id':'11111'},[9,7]) is True
    assert len(requests)==1 and isinstance(requests[0],functions.stories.ReadStoriesRequest)
    assert requests[0].max_id==9


@pytest.mark.asyncio
@pytest.mark.parametrize('result',[False,True,None,[True],{'ok':True}])
async def test_malformed_read_ack_never_becomes_a_confirmed_view(result):
    gateway,_=gateway_stub(result)
    with pytest.raises(ViewNotConfirmedError):
        await TelegramGateway.register_views(gateway,{'user_id':'11111'},[7])


@pytest.mark.asyncio
async def test_compact_screen_handles_empty_positive_and_unknown_summaries():
    people=[{'user_id':str(i)} for i in range(1,5)]
    gateway,requests=gateway_stub([types.RecentStory(),types.RecentStory(max_id=8),object(),types.RecentStory(live=True,max_id=9)])
    result=await TelegramGateway.story_candidates(gateway,people)
    assert result=={'1':False,'2':True,'4':True}
    assert isinstance(requests[0],functions.stories.GetPeerMaxIDsRequest)
    gateway,_=gateway_stub([0,8,-1,True])
    assert await TelegramGateway.story_candidates(gateway,people)=={'1':False,'2':True}
