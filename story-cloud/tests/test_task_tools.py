import csv
import io
import json

import pytest
from telethon.errors import ReactionInvalidError

from app.db import now
from app.task_deletion import bulk_control, hide_job
from app.task_reports import chat_report, reaction_stats
from test_app import setup, account, login, tick
from test_masslook_tasks import create
from test_zavod_features import target


def items(task_id, job_id):
    return [{'kind':'task','id':task_id},{'kind':'job','id':job_id}]


def test_bulk_validates_every_card_before_writing_and_rejects_children(setup):
    client,db,_,_,config=setup;account(db,config);login(client)
    task=create(client).json()['id'];job=db.create_job('view',{'user_ids':[]})
    body={'action':'delete','items':items(task,'missing')}
    assert client.post('/api/tasks/bulk',json=body).status_code==404
    assert db.one('SELECT hidden FROM masslook_tasks WHERE id=?',(task,))['hidden']==0
    child=db.one('SELECT job_id FROM masslook_task_jobs WHERE task_id=?',(task,))['job_id']
    body['items']=items(task,child)
    assert client.post('/api/tasks/bulk',json=body).status_code==409
    body['items']=items(task,job)
    result=client.post('/api/tasks/bulk',json=body)
    assert result.status_code==200 and result.json()['affected']==2
    assert client.post('/api/tasks/bulk',json=body).json()['affected']==0
    db.recover();db.resume_automatic()
    assert db.claim() is None and client.get('/api/state').json()['masslook_tasks']==[]


def test_bulk_pause_preserves_server_wait_and_leaves_completed_cards_completed(setup):
    client,db,_,_,config=setup;account(db,config);login(client)
    task=create(client).json()['id'];done=db.create_job('view',{'user_ids':[]})
    db.update_job(done,status='done')
    wait=now()+3600;db.execute("INSERT INTO runtime VALUES('telegram_wait_until',?)",(wait,))
    child=db.one('SELECT job_id FROM masslook_task_jobs WHERE task_id=?',(task,))['job_id']
    db.update_job(child,status='waiting',next_run=wait,pause_reason='discovery_budget')
    result=client.post('/api/tasks/bulk',json={'action':'pause','items':items(task,done)})
    assert result.json()['affected']==1
    assert db.job(done)['status']=='done' and db.job(child)['pause_reason']=='manual'
    assert db.job(child)['next_run']==wait
    assert db.one("SELECT value FROM runtime WHERE key='telegram_wait_until'")['value']==wait
    db.resume_automatic();assert db.claim() is None


def test_bulk_auth_csrf_slot_and_payload_bounds(setup):
    client,db,_,_,config=setup
    body={'action':'delete','items':[{'kind':'job','id':'unknown'}]}
    assert client.post('/api/tasks/bulk',json=body).status_code==401
    account(db,config);login(client);task=create(client).json()['id']
    body['items']=[{'kind':'task','id':task}]
    other=client.app.state.hub.databases[15];account(other,config)
    assert client.post('/api/tasks/bulk',json=body,headers={'X-Story-Account':'15'}).status_code==404
    token=client.headers.pop('X-CSRF-Token')
    assert client.post('/api/tasks/bulk',json=body).status_code==403
    client.headers['X-CSRF-Token']=token
    for bad in [{**body,'items':[]},{**body,'items':body['items']*101},{**body,'action':'resume'},{**body,'extra':True}]:
        assert client.post('/api/tasks/bulk',json=bad).status_code==422
    assert client.post('/api/tasks/bulk',json={**body,'items':body['items']*2}).status_code==400
    assert db.one('SELECT hidden FROM masslook_tasks WHERE id=?',(task,))['hidden']==0


@pytest.mark.asyncio
@pytest.mark.parametrize('unknown',[False,True])
async def test_bulk_delete_during_a_view_keeps_late_ack_or_unknown_and_sends_nothing_else(setup,unknown):
    client,db,gw,worker,config=setup;account(db,config);login(client)
    task=create(client,refs='@only_group').json()['id']
    job=db.one('SELECT job_id FROM masslook_task_jobs WHERE task_id=?',(task,))['job_id']
    extra=db.create_job('view',{'user_ids':[]})
    target(db,gw)
    db.update_job(job,status='running',payload={'phase':'view','user_ids':['11111'],'position':0,'delay':5,'auto_react':True})
    calls=[]
    async def register(person,ids):
        calls.append(ids);bulk_control(db,items(task,extra),'delete')
        if unknown:raise ConnectionError('synthetic lost reply')
        return True
    gw.register_views=register
    await worker.process(job,read_steps=1)
    budget=db.view_budget()
    assert budget['unconfirmed' if unknown else 'confirmed']==1
    assert len(calls)==1 and not gw.reactions and db.claim() is None
    assert client.get('/api/state').json()['masslook_tasks']==[]
    assert db.job(job)['hidden']==1


@pytest.mark.asyncio
@pytest.mark.parametrize('premium,enabled,reason',[(False,False,'disabled'),(True,True,'premium_rule'),(None,True,'premium_unknown'),(False,True,'planned')])
async def test_reaction_decisions_explain_zero_or_success_without_replaying_old_views(setup,premium,enabled,reason):
    _,db,gw,worker,config=setup;account(db,config,reactions=enabled);target(db,gw);gw.premium=premium
    jid=db.create_job('view',{'user_ids':['11111'],'position':0,'delay':5,'auto_react':True})
    for _ in range(6):await tick(db,worker)
    stats=reaction_stats(db.job(jid)['reaction_stats'])
    assert stats[reason]==1 and db.job(jid)['viewed']==1
    assert stats.get('sent',0)==int(reason=='planned')
    before=dict(stats)
    for _ in range(2):await tick(db,worker)
    assert reaction_stats(db.job(jid)['reaction_stats'])==before


@pytest.mark.asyncio
@pytest.mark.parametrize('unknown',[False,True])
async def test_reaction_report_distinguishes_explicit_rejection_from_unknown_reply(setup,unknown):
    _,db,gw,worker,config=setup;account(db,config);target(db,gw)
    async def react(*args,**kwargs):
        gw.reactions.append(True)
        if unknown:raise ConnectionError('synthetic')
        raise ReactionInvalidError(request=None)
    gw.react_story=react
    jid=db.create_job('view',{'user_ids':['11111'],'position':0,'delay':5,'auto_react':True})
    for _ in range(6):await tick(db,worker)
    stats=reaction_stats(db.job(jid)['reaction_stats'])
    assert stats['uncertain' if unknown else 'rejected']==1
    assert not stats.get('sent') and len(gw.reactions)==1
    assert db.one('SELECT COUNT(*) n FROM reaction_send_attempts')['n']==1


def test_chat_comparison_aggregates_runs_and_retains_hidden_errors_with_account_isolation(setup):
    client,db,_,_,config=setup;account(db,config)
    assert client.get('/api/reports/chats').status_code==401
    login(client)
    first=db.create_job('masslook',{'source':{'ref':'@alpha'}})
    second=db.create_job('masslook',{'source':{'ref':'@alpha'}})
    third=db.create_job('masslook',{'source':{'ref':'@beta'}})
    db.update_job(first,status='done',checked=100,found=10,viewed=20)
    db.update_job(second,status='failed',checked=50,found=10)
    db.update_job(third,status='done',checked=10,found=9)
    db.execute('UPDATE jobs SET query_count=3,cache_hits=40,work_ms=60000,metrics_started_at=?,metrics_base_checked=25 WHERE id=?',(now(),first))
    hide_job(db,second)
    data=client.get('/api/reports/chats?sort=yield').json()
    assert data['rows'][0]['ref']=='@beta'
    alpha=next(r for r in data['rows'] if r['ref']=='@alpha')
    assert (alpha['runs'],alpha['checked'],alpha['found'],alpha['errors'])==(2,150,20,1)
    assert alpha['story_percent']==13.33 and alpha['checks_per_minute']==75
    assert alpha['query_count']==3 and alpha['tracked_runs']==1
    other=client.app.state.hub.databases[15];account(other,config)
    assert client.get('/api/reports/chats',headers={'X-Story-Account':'15'}).json()['rows']==[]
    for query in ['sort=not_a_sort','offset=-1','limit=100','offset=99999999999999999999999999999']:
        assert client.get('/api/reports/chats?'+query).status_code==422


def test_report_csv_uses_one_snapshot_even_if_chat_ranking_changes_between_pages(setup,monkeypatch):
    from app import task_reports
    client,db,_,_,config=setup;account(db,config);login(client)
    ids=[]
    for i in range(55):
        jid=db.create_job('masslook',{'source':{'ref':'@group_'+str(i)}});ids.append(jid)
        db.update_job(jid,status='done',checked=55-i)
    original=task_reports.chat_report;changed=[]
    def during_export(*args,**kwargs):
        result=original(*args,**kwargs)
        if kwargs.get('_connection') is not None and kwargs.get('offset')==0 and not changed:
            changed.append(True);db.update_job(ids[-1],checked=9999)
        return result
    monkeypatch.setattr(task_reports,'chat_report',during_export)
    response=client.get('/api/reports/chats.csv?sort=checks')
    assert response.status_code==200
    rows=list(csv.DictReader(io.StringIO(response.content.decode('utf-8-sig'))))
    assert len(rows)==55 and len({row['ref'] for row in rows})==55
    assert all(row['ref'].startswith("'@group_") for row in rows)
    assert rows[-1]['checked']=='1'
