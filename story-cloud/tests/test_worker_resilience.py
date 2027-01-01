import asyncio
import sqlite3
from contextlib import contextmanager

import pytest
from telethon import errors

from app.account_access import AccountAccessError
from app.db import now
from app.discovery import RPC_GUARD, state as discovery_state
from app.telegram import Page, TelegramGateway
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
@pytest.mark.parametrize('cloud', [False, True])
async def test_empty_high_slot_worker_does_not_allocate_a_namespace(setup, monkeypatch, cloud):
    client, _, _, _, _ = setup
    hub = client.app.state.hub
    worker = hub.workers[50]
    class Store:
        ready=True
        async def flush(self):raise AssertionError('Empty slot must not flush')
    worker.storage = Store() if cloud else None
    asleep=asyncio.Event()
    original=asyncio.sleep
    async def slept(seconds):
        asleep.set()
        await original(100)
    monkeypatch.setattr('app.worker.asyncio.sleep', slept)
    task=asyncio.create_task(worker.run())
    try:
        await asyncio.wait_for(asleep.wait(), 2)
        assert not worker.db.provisioned
    finally:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):await task


@pytest.mark.asyncio
async def test_all_seventy_five_account_workers_can_run_independent_jobs_concurrently(setup):
    client, _, _, _, config = setup
    hub=client.app.state.hub
    entered=set()
    completed=set()
    ready=asyncio.Event()
    release=asyncio.Event()
    finished=asyncio.Event()
    for slot, worker in hub.workers.items():
        account(worker.db, config, reactions=False)
        worker.db.create_job('scan', {})
        async def step(job, worker=worker, slot=slot):
            entered.add(slot)
            if len(entered)==75:ready.set()
            await release.wait()
            worker.db.update_job(job['id'], status='done')
            completed.add(slot)
            if len(completed)==75:finished.set()
            return 0
        worker.scan=step
    tasks=[asyncio.create_task(worker.run()) for worker in hub.workers.values()]
    try:
        await asyncio.wait_for(ready.wait(), 10)
        assert entered==set(range(1,76))
        assert all(worker.db.one('SELECT status FROM jobs')['status']=='running' for worker in hub.workers.values())
        release.set()
        await asyncio.wait_for(finished.wait(), 10)
        assert all(worker.db.one('SELECT status FROM jobs')['status']=='done' for worker in hub.workers.values())
    finally:
        for task in tasks:task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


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
async def test_successful_read_progress_breaks_the_error_streak(setup):
    _,db,gateway,worker,config=setup
    account(db,config);source(db)
    jid=db.create_job('masslook',{'phase':'gather'},'source')
    gateway.fail=ConnectionError()
    for _ in range(3):
        await tick(db,worker)
    assert db.job(jid)['retries']==3
    gateway.fail=None
    await tick(db,worker)
    assert db.job(jid)['collected']==2 and db.job(jid)['retries']==0
    gateway.fail=ConnectionError()
    await tick(db,worker)
    assert db.job(jid)['status']=='waiting' and db.job(jid)['retries']==1
    gateway.fail=None
    async def empty(*args):return []
    gateway.stories=empty
    await tick(db,worker)
    assert db.job(jid)['checked']==1 and db.job(jid)['retries']==0
    assert not gateway.calls and not gateway.reactions


@pytest.mark.asyncio
async def test_cloud_wait_does_not_use_up_the_read_timeout(setup,monkeypatch):
    _,db,gateway,worker,config=setup
    account(db,config);source(db)
    jid=db.create_job('masslook',{'phase':'gather'},'source')
    monkeypatch.setattr('app.worker.STEP_DEADLINE_SECONDS',0.05)
    events=[]
    class Store:
        ready=True;restore_generation=0
        async def flush(self):
            if RPC_GUARD.get():
                await asyncio.sleep(0.09)
                events.append('saved')
    async def read(*args):
        await RPC_GUARD.get()(1)
        events.append('read')
        return Page([],0,True,'Synthetic')
    worker.storage=Store();gateway.gather=read
    await tick(db,worker)
    assert events==['saved','read']
    assert db.job(jid)['retries']==0 and db.job(jid)['status']=='queued'
    assert discovery_state(db)['hour_used']==1


@pytest.mark.asyncio
async def test_several_acknowledged_pre_rpc_saves_get_separate_waits(setup,monkeypatch):
    _,db,gateway,worker,config=setup
    account(db,config);source(db)
    jid=db.create_job('masslook',{'phase':'gather'},'source')
    monkeypatch.setattr('app.worker.READ_SAVE_SECONDS',0.25)
    monkeypatch.setattr('app.worker.READ_SAVE_TOTAL_SECONDS',1)
    events=[]
    class Store:
        ready=True;restore_generation=0
        async def flush(self):
            if RPC_GUARD.get():
                await asyncio.sleep(0.12)
                events.append('saved')
    async def read(*args):
        # A page may need several helper RPCs. Each reservation still has to
        # reach the cloud before its own RPC; their sum exceeds one wait limit.
        for _ in range(3):
            await RPC_GUARD.get()(1)
            events.append('read')
        return Page([],0,True,'Synthetic')
    worker.storage=Store();gateway.gather=read
    await tick(db,worker)
    assert events==['saved','read']*3
    assert db.job(jid)['retries']==0 and db.job(jid)['query_count']==3
    assert discovery_state(db)['hour_used']==3
    assert not gateway.calls and not gateway.reactions


@pytest.mark.asyncio
async def test_total_checkpoint_wait_is_bounded_and_unused_rpc_is_not_sent(setup,monkeypatch):
    _,db,gateway,worker,config=setup
    account(db,config);source(db)
    jid=db.create_job('masslook',{'phase':'gather'},'source')
    monkeypatch.setattr('app.worker.READ_SAVE_SECONDS',0.1)
    monkeypatch.setattr('app.worker.READ_SAVE_TOTAL_SECONDS',0.14)
    reads=[]
    class Store:
        ready=True;restore_generation=0
        async def flush(self):
            if RPC_GUARD.get():await asyncio.sleep(0.06)
    async def read(*args):
        for n in range(3):
            await RPC_GUARD.get()(1)
            reads.append(n)
        pytest.fail('A page with an exhausted total wait must yield before the third RPC')
    worker.storage=Store();gateway.gather=read
    await tick(db,worker)
    row=db.job(jid)
    assert reads==[0,1] and row['status']=='waiting'
    assert row['query_count']==2 and discovery_state(db)['hour_used']==2
    assert 'за один шаг' in row['message']
    assert not gateway.calls and not gateway.reactions


@pytest.mark.asyncio
async def test_timed_out_read_save_is_bounded_and_keeps_the_chat(setup,monkeypatch,caplog):
    _,db,gateway,worker,config=setup
    account(db,config);source(db)
    jid=db.create_job('masslook',{'phase':'gather'},'source')
    monkeypatch.setattr('app.worker.READ_SAVE_SECONDS',0.015)
    monkeypatch.setattr('app.worker.STEP_DEADLINE_SECONDS',0.15)
    class Store:
        ready=True;restore_generation=0
        async def flush(self):
            if RPC_GUARD.get():await asyncio.Event().wait()
    async def read(*args):
        await RPC_GUARD.get()(1)
        pytest.fail('No read before durable reservation')
    worker.storage=Store();gateway.gather=read
    for attempt in range(1,5):
        await tick(db,worker)
        row=db.job(jid)
        assert row['status']=='waiting'
        assert row['retries']==attempt and row['query_count']==0
        assert 'сохранени' in row['message'] and 'Telegram' not in row['message']
        assert 0<row['next_run']-now()<=120
    assert row['pause_reason']=='storage_recovery' and not row['report_failed']
    db.recover()
    db.resume_automatic()
    assert db.job(jid)['status']=='waiting'
    assert db.claim() is None and not discovery_state(db)['hour_used']
    assert 'code=READ_SAVE_TIMEOUT' in caplog.text and 'slot=1' in caplog.text
    assert jid not in caplog.text and '@test_group' not in caplog.text


@pytest.mark.asyncio
async def test_all_pre_read_saves_share_one_allowance(monkeypatch):
    from app.worker import _ReadClock
    from types import SimpleNamespace
    monkeypatch.setattr('app.worker.READ_SAVE_TOTAL_SECONDS',45)
    class Timer:
        deadline=45
        def when(self):return self.deadline
        def reschedule(self,at):self.deadline=at
        def expired(self):return False
    class Clock:
        current=0
        def time(self):return self.current
        async def flush(self):self.current+=24
    timer=Timer();clock=Clock()
    monkeypatch.setattr('app.worker.asyncio',SimpleNamespace(get_running_loop=lambda:clock))
    step=_ReadClock(timer)
    await step.flush(clock)
    assert timer.when()==69 and step.remaining==21
    clock.current+=10
    with pytest.raises(TimeoutError):
        await step.flush(clock)
    assert step.save_expired
    assert step.total_expired


@pytest.mark.asyncio
async def test_a_synchronous_checkpoint_cannot_overrun_its_own_wait_limit(monkeypatch):
    from app.worker import _ReadClock
    from types import SimpleNamespace
    class Timer:
        deadline=45
        def when(self):return self.deadline
        def reschedule(self,at):self.deadline=at
        def expired(self):return False
    class Clock:
        current=0
        def time(self):return self.current
        async def flush(self):self.current+=46
    clock=Clock();monkeypatch.setattr('app.worker.asyncio',SimpleNamespace(get_running_loop=lambda:clock))
    step=_ReadClock(Timer())
    with pytest.raises(TimeoutError):await step.flush(clock)
    assert step.save_expired and not step.total_expired
    assert step.remaining>0


@pytest.mark.asyncio
async def test_external_cancel_during_read_save_never_sends_or_reschedules(setup):
    _,db,gateway,worker,config=setup
    account(db,config);source(db)
    jid=db.create_job('masslook',{'phase':'gather'},'source')
    started=asyncio.Event()
    class Store:
        ready=True;restore_generation=0
        async def flush(self):
            if RPC_GUARD.get():
                started.set()
                await asyncio.Event().wait()
    async def read(*args):
        await RPC_GUARD.get()(1)
        pytest.fail('Read after cancellation')
    worker.storage=Store();gateway.gather=read
    task=asyncio.create_task(tick(db,worker))
    await asyncio.wait_for(started.wait(),3)
    db.update_job(jid,status='paused',pause_reason='manual')
    task.cancel()
    with pytest.raises(asyncio.CancelledError):await task
    row=db.job(jid)
    assert row['pause_reason']=='manual' and row['status']=='paused'
    assert row['retries']==row['query_count']==0
    assert not gateway.calls and not gateway.reactions


@pytest.mark.asyncio
async def test_public_chat_lookup_has_specific_safe_error_and_preserves_account_blocks(setup,caplog):
    _,db,_,worker,config=setup
    account(db,config);source(db)
    class Client:
        error=ValueError('private detail')
        async def get_entity(self,ref):raise self.error
    client=Client()
    gateway=TelegramGateway(db,config.cipher())
    async def connected():return client
    gateway.client_for_account=connected
    worker.gateway=gateway
    jid=db.create_job('masslook',{'phase':'gather'},'source')
    await tick(db,worker)
    row=db.job(jid)
    assert row['status']=='failed' and 'адрес' in row['message']
    assert 'CHAT_LOOKUP_FAILED' in caplog.text and 'slot=1' in caplog.text
    assert all(s not in caplog.text+row['message'] for s in ('private detail',jid,'@test_group'))
    client.error=AccountAccessError('ACCOUNT_FROZEN','Тест')
    for ref in ('@test_group','-1000000000001'):
        with pytest.raises(AccountAccessError) as error:
            await gateway.resolve(ref)
        assert error.value is client.error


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


def test_legacy_read_save_pauses_resume_without_changing_manual_or_uncertain_work(setup):
    _,db,_,_,config=setup;account(db,config)
    for phase in ('gather','check','view'):
        jid=db.create_job('masslook',{'phase':phase})
        db.update_job(jid,status='paused',pause_reason='storage_error',next_run=0)
        db.resume_automatic()
        assert db.job(jid)['status']==('queued' if phase in ('gather','check') else 'paused')
    for reason,payload in [('manual',{'phase':'gather'}),('storage_error',{'phase':'gather','uncertain':True}),('storage_error',{'phase':'check','sending':True})]:
        jid=db.create_job('masslook',payload)
        db.update_job(jid,status='paused',pause_reason=reason)
        db.resume_automatic()
        assert db.job(jid)['status']=='paused'


def test_restart_shortens_only_old_safe_read_checkpoint_waits(setup):
    _,db,_,_,config=setup;account(db,config);stamp=now()
    jobs={}
    cases=[
        ('gather','masslook','waiting','storage',{'phase':'gather'},False),
        ('check','masslook','waiting','storage_recovery',{'phase':'check'},False),
        ('manual','masslook','paused','manual',{'phase':'gather'},False),
        ('flood','masslook','waiting','flood_wait',{'phase':'gather'},False),
        ('budget','masslook','waiting','discovery_budget',{'phase':'gather'},False),
        ('view','masslook','waiting','storage',{'phase':'view'},False),
        ('unknown','masslook','waiting','storage_recovery',{'phase':'gather','uncertain':{}},False),
        ('sending','masslook','waiting','storage_recovery',{'phase':'check','sending':{}},False),
        ('hidden','masslook','waiting','storage_recovery',{'phase':'check'},True),
        ('other_kind','scan','waiting','storage',{},False),
        ('short','masslook','waiting','storage',{'phase':'gather'},False),
    ]
    # Keep the unrelated budget wait governed by its existing explicit settings.
    db.execute("INSERT INTO runtime VALUES('discovery_day_limit',2500)")
    db.execute("INSERT INTO runtime VALUES('telegram_wait_until',?)",(stamp+1800,))
    for label,kind,status,reason,payload,hidden in cases:
        jid=db.create_job(kind,payload);jobs[label]=jid
        db.update_job(jid,status=status,pause_reason=reason,next_run=stamp+(30 if label=='short' else 900))
        if hidden:db.execute('UPDATE jobs SET hidden=1 WHERE id=?',(jid,))
    before={label:db.job(jid) for label,jid in jobs.items()}
    db.recover()
    for label,jid in jobs.items():
        after=db.job(jid)
        if label in ('gather','check'):
            assert 0<after['next_run']-stamp<=121
            assert after['status']=='waiting' and after['pause_reason']==before[label]['pause_reason']
        else:assert after==before[label]
    assert db.one("SELECT value FROM runtime WHERE key='telegram_wait_until'")['value']==stamp+1800
    assert db.claim() is None
