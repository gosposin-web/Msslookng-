import asyncio
import json
import threading
import time
from pathlib import Path

import httpx
import pytest

from app.config import Config
from app.db import DB, now
from app.snapshot import SnapshotError, SnapshotStore
from app.worker import Worker
from test_app import FakeGateway, account, source, tick
from app.chat_files import parse_chat_file
from app.source_store import import_sources


class Remote:
    def __init__(self):
        self.owner=None
        self.body=None
        self.etag=None
        self.version=0

    def __call__(self,request):
        owner=request.headers['X-Story-Instance']
        if request.url.path=='/internal/lease':
            if self.owner and self.owner!=owner:
                return httpx.Response(409)
            if request.method=='DELETE':
                self.owner=None
                return httpx.Response(200,json={'expires':0})
            self.owner=owner
            return httpx.Response(200,json={'expires':now()+90})
        if request.method=='GET':
            return httpx.Response(200,content=self.body,headers={'ETag':self.etag}) if self.body else httpx.Response(404)
        if request.method=='PUT':
            if self.owner!=owner:
                return httpx.Response(409)
            if self.etag and request.headers.get('if-match')!=self.etag:
                return httpx.Response(412)
            self.body=request.content
            self.version+=1
            self.etag='"'+str(self.version)+'"'
            return httpx.Response(200,json={'ok':True},headers={'ETag':self.etag})
        raise AssertionError('Unexpected request')


def config(path):
    c=Config(path,'test-password-long-enough','stable-test-encryption-key-over-32-characters',
             bridge_secret='test-bridge-secret',snapshot_site_url='https://private.test',snapshot_site_token='test-token')
    c.validate()
    return c


@pytest.mark.asyncio
async def test_cloud_checkpoint_survives_total_local_disk_loss(tmp_path):
    remote=Remote()
    transport=httpx.MockTransport(remote)
    c=config(tmp_path/'first')
    db=DB(c.data_dir/'state.sqlite3')
    store=SnapshotStore(db,c,transport=transport)
    assert await store.acquire()
    store.ready=True
    account(db,c)
    source(db)
    job=db.create_job('scan',{'phase':'check'},'source')
    db.execute('INSERT INTO view_attempts VALUES(?,?,?,?)',('90000','11111',7,now()))
    await store.flush()
    assert b'SQLite format' not in remote.body
    assert b'secret-session' not in remote.body
    await store.close()

    second=config(tmp_path/'after-sleep')
    db2=DB(second.data_dir/'state.sqlite3')
    restored=SnapshotStore(db2,second,transport=transport)
    assert await restored.acquire()
    await restored.restore()
    restored.ready=True
    assert db2.account()['user_id']=='90000'
    assert second.cipher().decrypt(db2.account()['credential'])==b'secret-session'
    assert db2.job(job)['payload']['phase']=='check'
    assert db2.viewed_ids('90000','11111')=={7}
    db2.event('After restore')
    await restored.flush()
    assert remote.version==2
    await restored.close()


@pytest.mark.asyncio
async def test_second_instance_cannot_overwrite_or_run(tmp_path):
    remote=Remote()
    transport=httpx.MockTransport(remote)
    c=config(tmp_path/'one')
    a=SnapshotStore(DB(c.data_dir/'state.sqlite3'),c,transport=transport)
    assert await a.acquire()
    a.ready=True
    await a.flush()
    c2=config(tmp_path/'two')
    b=SnapshotStore(DB(c2.data_dir/'state.sqlite3'),c2,transport=transport)
    assert not await b.acquire()
    b.ready=True
    b.deadline=now()+90
    with pytest.raises(SnapshotError):
        await b.flush()
    assert not b.ready
    await b.close()
    await a.close()


@pytest.mark.asyncio
async def test_wrong_encryption_key_does_not_silently_start_empty(tmp_path):
    remote=Remote()
    c=config(tmp_path/'one')
    transport=httpx.MockTransport(remote)
    db=DB(c.data_dir/'state.sqlite3')
    a=SnapshotStore(db,c,transport=transport)
    assert await a.acquire()
    a.ready=True
    account(db,c)
    await a.flush()
    await a.close()
    c2=config(tmp_path/'two')
    c2.encryption_secret='a-different-encryption-key-of-enough-length'
    db2=DB(c2.data_dir/'state.sqlite3')
    b=SnapshotStore(db2,c2,transport=transport)
    assert await b.acquire()
    with pytest.raises(SnapshotError):
        await b.restore()
    assert db2.account() is None
    await b.client.aclose()


@pytest.mark.asyncio
async def test_view_never_runs_until_intent_is_saved(tmp_path):
    c=config(tmp_path/'app')
    db=DB(c.data_dir/'state.sqlite3')
    gateway=FakeGateway(db,c.cipher())
    account(db,c)
    source(db)
    scan=db.create_job('scan',{})
    db.save_person(gateway.person(11111),'source',scan)
    db.update_job(scan,status='done')
    class FailingStorage:
        calls=0
        async def flush(self):
            self.calls+=1
            if self.calls>1:
                raise SnapshotError('Storage offline')
    worker=Worker(db,gateway,FailingStorage())
    jid=db.create_job('view',{'user_ids':['11111'],'position':0,'delay':5})
    await tick(db,worker)
    assert gateway.calls==[]
    assert db.job(jid)['status']=='paused'


@pytest.mark.asyncio
async def test_restore_of_old_checkpoint_migrates_profile_schema(tmp_path):
    remote=Remote()
    transport=httpx.MockTransport(remote)
    c=config(tmp_path/'old')
    db=DB(c.data_dir/'state.sqlite3')
    store=SnapshotStore(db,c,transport=transport)
    assert await store.acquire()
    store.ready=True
    account(db,c)
    db.execute('DROP TABLE account_profile')
    db.execute('DROP TABLE source_import_jobs')
    db.execute('DROP TABLE source_imports')
    await store.flush()
    await store.close()
    c2=config(tmp_path/'new')
    db2=DB(c2.data_dir/'state.sqlite3')
    restored=SnapshotStore(db2,c2,transport=transport)
    assert await restored.acquire()
    await restored.restore()
    assert db2.public_account()['profile_loaded'] is False
    db2.execute('INSERT INTO account_profile(id,first_name,last_name,updated_at) VALUES(1,?,?,?)',('Имя','',now()))
    assert db2.public_account()['first_name']=='Имя'
    assert db2.all('SELECT * FROM source_imports')==[]
    await restored.client.aclose()


@pytest.mark.asyncio
async def test_file_queue_and_retry_identity_survive_total_local_disk_loss(tmp_path):
    remote=Remote();transport=httpx.MockTransport(remote)
    c=config(tmp_path/'first');db=DB(c.data_dir/'state.sqlite3')
    store=SnapshotStore(db,c,transport=transport)
    assert await store.acquire();store.ready=True
    account(db,c)
    data=b'@group_one\n@group_two\n@group_three'
    parsed=parse_chat_file(data,'chats.txt');key='a'*32
    result=import_sources(db,parsed,data,'members',2,True,key)
    assert result['queued']==3
    db.claim()
    await store.flush();await store.close()
    c2=config(tmp_path/'after-sleep');db2=DB(c2.data_dir/'state.sqlite3')
    restored=SnapshotStore(db2,c2,transport=transport)
    assert await restored.acquire();await restored.restore()
    assert restored.restore_generation==1
    db2.recover()
    assert db2.one("SELECT COUNT(*) n FROM jobs WHERE status='queued'")['n']==3
    assert import_sources(db2,parsed,data,'members',2,True,key)['replayed']
    assert db2.one('SELECT COUNT(*) n FROM jobs')['n']==3
    assert db2.one('SELECT COUNT(*) n FROM source_import_jobs')['n']==3
    await restored.client.aclose()


@pytest.mark.asyncio
async def test_malformed_lease_response_is_retryable(tmp_path):
    c=config(tmp_path/'lease');db=DB(c.data_dir/'state.sqlite3')
    store=SnapshotStore(db,c,transport=httpx.MockTransport(lambda request:httpx.Response(200,content=b'invalid json')))
    with pytest.raises(SnapshotError):
        await store.acquire()
    assert store.deadline==0
    await store.client.aclose()


@pytest.mark.asyncio
async def test_save_without_etag_is_not_reported_as_durable(tmp_path):
    remote=Remote()
    def transport(request):
        response=remote(request)
        if request.method=='PUT':
            response.headers.pop('etag',None)
        return response
    c=config(tmp_path/'etag');db=DB(c.data_dir/'state.sqlite3')
    store=SnapshotStore(db,c,transport=httpx.MockTransport(transport))
    assert await store.acquire();store.ready=True
    with pytest.raises(SnapshotError):
        await store.flush()
    assert store.saved<store.revision
    await store.client.aclose()


@pytest.mark.asyncio
async def test_checkpoint_preparation_keeps_event_loop_responsive(tmp_path):
    remote=Remote();c=config(tmp_path/'responsive');db=DB(c.data_dir/'state.sqlite3')
    store=SnapshotStore(db,c,transport=httpx.MockTransport(remote))
    assert await store.acquire();store.ready=True
    started=threading.Event();released=threading.Event();original=store._snapshot_data
    def slow_backup():
        started.set()
        assert released.wait(2),'The event loop could not release checkpoint preparation'
        return original()
    store._snapshot_data=slow_backup
    task=asyncio.create_task(store.flush())
    try:
        assert await asyncio.to_thread(started.wait,1)
        assert not task.done()
        released.set();await task
        assert remote.version==1 and store.saved==store.revision
    finally:
        released.set()
        if not task.done():task.cancel()
        await store.client.aclose()


@pytest.mark.asyncio
async def test_checkpoint_prepared_before_restore_cannot_be_written(tmp_path):
    remote=Remote();c=config(tmp_path/'generation');db=DB(c.data_dir/'state.sqlite3')
    store=SnapshotStore(db,c,transport=httpx.MockTransport(remote))
    assert await store.acquire();store.ready=True
    entered=threading.Event();released=threading.Event();original=store._snapshot_data
    def slow_backup():
        entered.set();assert released.wait(2);return original()
    store._snapshot_data=slow_backup
    task=asyncio.create_task(store.flush())
    try:
        assert await asyncio.to_thread(entered.wait,1)
        store.restore_generation+=1;released.set()
        with pytest.raises(SnapshotError):await task
        assert remote.version==0 and store.saved==0
    finally:
        released.set()
        if not task.done():task.cancel()
        await store.client.aclose()


@pytest.mark.asyncio
async def test_lease_renews_while_checkpoint_upload_holds_write_lock(tmp_path,monkeypatch):
    monkeypatch.setattr('app.snapshot.LEASE_TICK_SECONDS',.005)
    remote=Remote();entered=asyncio.Event();release=asyncio.Event();renewed=asyncio.Event()
    lease_calls=0
    async def transport(request):
        nonlocal lease_calls
        if request.url.path=='/internal/lease' and request.method=='POST':
            lease_calls+=1
            if lease_calls>1:renewed.set()
        if request.method=='PUT':entered.set();await release.wait()
        return remote(request)
    c=config(tmp_path/'slow-upload');db=DB(c.data_dir/'state.sqlite3')
    store=SnapshotStore(db,c,transport=httpx.MockTransport(transport))
    assert await store.acquire();store.ready=True;store.deadline=time.time()+60
    flush=asyncio.create_task(store.flush());keeper=asyncio.create_task(store._keep_lease(None))
    try:
        await asyncio.wait_for(entered.wait(),2)
        await asyncio.wait_for(renewed.wait(),2)
        assert not flush.done() and store.ready
        release.set();await flush
        assert store.saved==store.revision
    finally:
        release.set();keeper.cancel()
        with pytest.raises(asyncio.CancelledError):await keeper
        if not flush.done():flush.cancel()
        await store.client.aclose()


@pytest.mark.asyncio
async def test_same_instance_lease_requests_are_serialized(tmp_path):
    remote=Remote();inflight=0;maximum=0
    async def transport(request):
        nonlocal inflight,maximum
        inflight+=1;maximum=max(maximum,inflight)
        await asyncio.sleep(.01)
        result=remote(request);inflight-=1
        return result
    c=config(tmp_path/'lease-race');db=DB(c.data_dir/'state.sqlite3')
    store=SnapshotStore(db,c,transport=httpx.MockTransport(transport))
    assert await asyncio.gather(store.acquire(),store.acquire())==[True,True]
    assert maximum==1
    await store.client.aclose()


@pytest.mark.asyncio
async def test_write_failure_is_unhealthy_until_durable_ack(tmp_path):
    remote=Remote();offline=True
    def transport(request):
        if request.method=='PUT' and offline:return httpx.Response(503)
        return remote(request)
    c=config(tmp_path/'write-error');db=DB(c.data_dir/'state.sqlite3')
    store=SnapshotStore(db,c,transport=httpx.MockTransport(transport))
    assert await store.acquire();store.ready=True
    with pytest.raises(SnapshotError):await store.flush()
    assert not store.healthy and store.saved<store.revision
    offline=False;await store.flush()
    assert store.healthy and store.saved==store.revision
    await store.client.aclose()


@pytest.mark.asyncio
async def test_run_cancels_lease_keeper_on_shutdown(tmp_path):
    c=config(tmp_path/'shutdown');db=DB(c.data_dir/'state.sqlite3')
    store=SnapshotStore(db,c,transport=httpx.MockTransport(Remote()))
    entered=asyncio.Event();cancelled=asyncio.Event()
    async def keeper(on_lost):
        entered.set()
        try:await asyncio.Event().wait()
        finally:cancelled.set()
    store._keep_lease=keeper
    task=asyncio.create_task(store.run())
    await entered.wait();task.cancel()
    with pytest.raises(asyncio.CancelledError):await task
    assert cancelled.is_set()
    await store.client.aclose()


@pytest.mark.asyncio
async def test_lost_lease_fences_waiting_checkpoint_and_notifies_once(tmp_path,monkeypatch):
    monkeypatch.setattr('app.snapshot.LEASE_TICK_SECONDS',.005)
    remote=Remote();c=config(tmp_path/'lost');db=DB(c.data_dir/'state.sqlite3')
    store=SnapshotStore(db,c,transport=httpx.MockTransport(remote))
    assert await store.acquire();store.ready=True;store.deadline=time.time()+60
    remote.owner='other-instance';lost=asyncio.Event();calls=0
    async def on_lost():
        nonlocal calls
        calls+=1;lost.set()
    keeper=asyncio.create_task(store._keep_lease(on_lost))
    try:
        await asyncio.wait_for(lost.wait(),2)
        assert not store.ready and not store.healthy and store.deadline==0
        with pytest.raises(SnapshotError):await store.flush()
        await store._lost(on_lost)
        assert calls==1 and remote.version==0
    finally:
        keeper.cancel()
        with pytest.raises(asyncio.CancelledError):await keeper
        await store.client.aclose()


@pytest.mark.asyncio
async def test_lease_lost_during_upload_does_not_ack_local_barrier(tmp_path):
    remote=Remote();c=config(tmp_path/'late-ack');db=DB(c.data_dir/'state.sqlite3')
    store=None
    async def transport(request):
        result=remote(request)
        if request.method=='PUT':await store._lost(None)
        return result
    store=SnapshotStore(db,c,transport=httpx.MockTransport(transport))
    assert await store.acquire();store.ready=True
    with pytest.raises(SnapshotError):await store.flush()
    assert remote.version==1 and store.saved==0 and store.last_snapshot is None
    assert not store.healthy
    await store.client.aclose()
