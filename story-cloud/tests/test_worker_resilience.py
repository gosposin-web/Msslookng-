import asyncio
import sqlite3
from contextlib import contextmanager

import pytest
from telethon import errors

from app.account_access import AccountAccessError
from app.db import now
from test_app import setup,account,source,tick


@pytest.mark.asyncio
async def test_read_quantum_reduces_flush_rounds_and_stops_at_an_action_delay(setup,monkeypatch):
    _,db,_,worker,config=setup;account(db,config)
    class Storage:
        ready=True;restore_generation=1;flushes=0
        async def flush(self):self.flushes+=1
    store=Storage();worker.storage=store
    steps=[]
    async def read_step(job):
        steps.append(job['id']);db.execute('UPDATE jobs SET checked=checked+1 WHERE id=?',(job['id'],));return 0
    monkeypatch.setattr(worker,'masslook',read_step)
    for number in (8,12):
        jid=db.create_job('masslook',{});db.update_job(jid,status='running');before=store.flushes
        await worker.process(jid,read_steps=number)
        assert db.job(jid)['checked']==number and store.flushes-before==3
    assert len(steps)==20
    async def action_step(job):
        db.execute('UPDATE jobs SET checked=checked+1 WHERE id=?',(job['id'],));return 5
    monkeypatch.setattr(worker,'masslook',action_step)
    jid=db.create_job('masslook',{});db.update_job(jid,status='running');await worker.process(jid)
    assert db.job(jid)['checked']==1 and db.job(jid)['next_run']>=now()+4


@pytest.mark.asyncio
async def test_empty_cloud_slot_does_not_flush_or_poll_task_queues(setup,monkeypatch):
    _,db,_,worker,_=setup
    class Store:
        ready=True;restore_generation=1
        async def flush(self):raise AssertionError('Empty account must not flush another account changes')
    worker.storage=Store();original=asyncio.sleep;asleep=asyncio.Event()
    async def slept(seconds):asleep.set();await original(100)
    monkeypatch.setattr('app.worker.asyncio.sleep',slept)
    def claim():raise AssertionError('Empty account must not claim work')
    monkeypatch.setattr(db,'claim',claim)
    task=asyncio.create_task(worker.run())
    try:await asyncio.wait_for(asleep.wait(),2)
    finally:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):await task


@pytest.mark.asyncio
@pytest.mark.parametrize('exc',[errors.SessionRevokedError(None),errors.UserDeactivatedBanError(None),
                              AccountAccessError('ACCOUNT_FROZEN','Аккаунт заморожен.')])
async def test_account_wide_failure_pauses_all_queued_work(setup,exc):
    _,db,gateway,worker,config=setup
    account(db,config);source(db)
    first=db.create_job('scan',{'phase':'gather'},'source')
    second=db.create_job('scan',{'phase':'gather'},'source')
    gateway.fail=exc
    await tick(db,worker)
    assert db.job(first)['status']=='paused' and db.job(second)['status']=='paused'
    assert db.claim() is None


@pytest.mark.asyncio
async def test_network_failure_has_bounded_retries(setup):
    _,db,gateway,worker,config=setup
    account(db,config);source(db)
    jid=db.create_job('scan',{'phase':'gather'},'source')
    gateway.fail=ConnectionError('synthetic network failure')
    for _ in range(4):
        await tick(db,worker)
    assert db.job(jid)['status']=='failed'
    assert db.job(jid)['retries']==4


@pytest.mark.asyncio
async def test_step_deadline_is_visible_and_does_not_blame_telegram(setup,monkeypatch,caplog):
    _,db,gateway,worker,config=setup
    account(db,config);source(db)
    jid=db.create_job('masslook',{'phase':'gather','note':'private-synthetic-input'},'source')
    async def stalled_read(*args):
        await asyncio.Event().wait()
    real_timeout=asyncio.timeout
    def short_timeout(seconds):
        assert seconds==45
        return real_timeout(0.01)
    monkeypatch.setattr(gateway,'gather',stalled_read)
    monkeypatch.setattr('app.worker.asyncio.timeout',short_timeout)
    for attempt in range(1,5):
        assert await tick(db,worker)==jid
        row=db.job(jid)
        assert row['status']==('waiting' if attempt<4 else 'failed')
        assert row['retries']==attempt and row['viewed']==0
        assert '45' in row['message'] and 'Telegram' not in row['message']
    logs=[r.getMessage() for r in caplog.records if 'code=STEP_DEADLINE' in r.getMessage()]
    assert logs and 'attempt=4' in logs[-1] and 'status=failed' in logs[-1]
    assert 'location=worker:' in logs[-1]
    assert all(value not in caplog.text for value in ('private-synthetic-input','@test_group',jid))
    assert gateway.calls==[] and gateway.reactions==[]


@pytest.mark.asyncio
@pytest.mark.parametrize('error,code',[(ValueError,'CLIENT_INTERNAL_ERROR'),(TimeoutError,'IO_TIMEOUT')])
async def test_worker_diagnostic_omits_raw_error_and_source(setup,caplog,error,code):
    _,db,gateway,worker,config=setup
    account(db,config);source(db)
    jid=db.create_job('masslook',{'phase':'gather'},'source')
    gateway.fail=error('SYNTHETIC-PRIVATE-DETAIL')
    await tick(db,worker)
    assert 'code='+code in caplog.text and 'location=worker:' in caplog.text
    assert all(value not in caplog.text for value in ('SYNTHETIC-PRIVATE-DETAIL','@test_group',jid))
    assert 'STEP_DEADLINE' not in caplog.text
    assert db.job(jid)['status']==('failed' if error is ValueError else 'waiting')


@pytest.mark.asyncio
async def test_worker_survives_a_temporary_claim_database_error(setup,monkeypatch):
    _,db,gateway,worker,config=setup
    account(db,config);source(db)
    db.create_job('scan',{'phase':'gather'},'source')
    original_claim=db.claim;calls=0;processed=asyncio.Event()
    def flaky_claim():
        nonlocal calls
        calls+=1
        if calls==1:
            raise sqlite3.OperationalError('database is locked')
        return original_claim()
    original_sleep=asyncio.sleep
    async def fast_sleep(seconds):
        await original_sleep(0)
    original_process=worker.process
    async def process(jid):
        await original_process(jid)
        processed.set()
    monkeypatch.setattr(db,'claim',flaky_claim)
    monkeypatch.setattr(worker,'process',process)
    monkeypatch.setattr('app.worker.asyncio.sleep',fast_sleep)
    task=asyncio.create_task(worker.run())
    try:
        await asyncio.wait_for(processed.wait(),timeout=2)
        assert not task.done() and calls>=2
    finally:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task


@pytest.mark.asyncio
async def test_restored_snapshot_cannot_receive_results_from_an_old_scan(setup):
    _,db,gateway,worker,config=setup
    account(db,config);source(db)
    jid=db.create_job('scan',{'phase':'gather'},'source')
    class Storage:
        ready=True
        restore_generation=1
        async def flush(self):
            pass
    storage=Storage();worker.storage=storage
    original=gateway.gather
    async def gather(*args):
        result=await original(*args)
        storage.restore_generation=2
        return result
    gateway.gather=gather
    await tick(db,worker)
    assert db.job(jid)['status']=='paused'
    assert db.one('SELECT COUNT(*) n FROM people')['n']==0


@pytest.mark.asyncio
async def test_snapshot_loss_after_view_keeps_uncertain_intent_and_never_repeats(setup):
    _,db,gateway,worker,config=setup
    account(db,config);source(db)
    scan=db.create_job('scan',{'phase':'gather'},'source')
    for _ in range(5):
        await tick(db,worker)
    class Storage:
        ready=True
        restore_generation=1
        async def flush(self):
            pass
    storage=Storage();worker.storage=storage
    async def register(person,ids):
        gateway.calls.append((person['user_id'],ids))
        storage.restore_generation+=1
        return True
    gateway.register_views=register
    jid=db.create_job('view',{'user_ids':['11111'],'position':0,'delay':5})
    await tick(db,worker)
    assert db.job(jid)['status']=='paused'
    assert db.job(jid)['payload']['uncertain']
    assert db.one('SELECT COUNT(*) n FROM view_attempts')['n']==1
    other=db.create_job('view',{'user_ids':['11111'],'position':0,'delay':5})
    await tick(db,worker)
    assert len(gateway.calls)==1


@pytest.mark.asyncio
async def test_database_error_during_scan_is_retried(setup):
    _,db,gateway,worker,config=setup
    account(db,config);source(db)
    jid=db.create_job('scan',{'phase':'gather'},'source')
    original=gateway.gather;attempts=0
    async def flaky(*args):
        nonlocal attempts
        attempts+=1
        if attempts==1:
            raise sqlite3.OperationalError('database is locked')
        return await original(*args)
    gateway.gather=flaky
    await tick(db,worker)
    assert db.job(jid)['status']=='waiting'
    for _ in range(5):
        await tick(db,worker)
    assert db.job(jid)['status']=='done'


@pytest.mark.asyncio
async def test_database_failure_after_view_keeps_intent_and_pauses(setup,monkeypatch):
    _,db,gateway,worker,config=setup
    account(db,config);source(db)
    scan=db.create_job('scan',{'phase':'gather'},'source')
    for _ in range(5):
        await tick(db,worker)
    original=db.connect;failed=False
    class Connection:
        def __init__(self,real):
            self.real=real
        def execute(self,sql,params=()):
            nonlocal failed
            if 'INSERT OR IGNORE INTO views ' in sql and not failed:
                failed=True
                raise sqlite3.OperationalError('synthetic write failure')
            return self.real.execute(sql,params)
    @contextmanager
    def connection():
        with original() as real:
            yield Connection(real)
    monkeypatch.setattr(db,'connect',connection)
    jid=db.create_job('view',{'user_ids':['11111'],'position':0,'delay':5})
    await tick(db,worker)
    assert db.job(jid)['status']=='paused'
    assert db.job(jid)['payload']['uncertain']
    assert db.one('SELECT COUNT(*) n FROM view_attempts')['n']==1
    other=db.create_job('view',{'user_ids':['11111'],'position':0,'delay':5})
    await tick(db,worker)
    assert len(gateway.calls)==1


def test_restart_resumes_only_safe_masslook_reads_and_keeps_pauses_and_intents(setup):
    _,db,gateway,worker,config=setup
    account(db,config)
    jobs={}
    for label,phase,status in [('gather','gather','running'),('check','check','running'),
                               ('view','view','running'),('reactions','reactions','running'),
                               ('user_pause','gather','paused'),('wait','gather','waiting')]:
        jid=db.create_job('masslook',{'phase':phase,'user_ids':[],'position':0})
        db.update_job(jid,status=status,next_run=now()+99);jobs[label]=jid
    uncertain=db.create_job('masslook',{'phase':'check','uncertain':{'user_id':'10000','story_ids':[7]}})
    db.update_job(uncertain,status='running')
    legacy=db.create_job('view',{'user_ids':[],'position':0});db.update_job(legacy,status='running')
    db.recover()
    assert all(db.job(jobs[label])['status']=='queued' for label in ('gather','check'))
    assert all(db.job(jobs[label])['status']=='queued' for label in ('view','reactions'))
    assert db.job(jobs['user_pause'])['status']=='paused'
    assert db.job(jobs['wait'])['status']=='waiting' and db.job(jobs['wait'])['next_run']>now()
    assert db.job(uncertain)['status']=='queued' and db.job(uncertain)['payload']['uncertain']
    assert db.job(uncertain)['unconfirmed']==1
    db.recover()
    assert db.job(uncertain)['unconfirmed']==1
    assert db.job(legacy)['status']=='queued' and gateway.calls==[]
