"""Exercise real Telethon envelopes/decoders with synthetic bytes, never a socket."""
import asyncio
import json
import struct

import pytest
from telethon import functions, types
from telethon.errors import TypeNotFoundError
from telethon.extensions import BinaryReader
from telethon.sessions import StringSession
from telethon.tl.tlobject import TLRequest

from app.db import now
from app.diagnostics import public_view_error, view_diagnostic
from app.telegram import Page, create_cloud_client
from app.telegram_rpc import preserve_no_updates_decoder
from test_app import setup, account, login, source, tick


def vector(values):
    return struct.pack('<II',0x1cb5c415,len(values))+b''.join(struct.pack('<i',v) for v in values)


def read_request():
    return functions.stories.ReadStoriesRequest(types.InputPeerUser(12345,42),max_id=7)


def test_original_generic_decoder_fails_on_a_valid_nonempty_integer_vector():
    wire=vector([7])
    assert read_request().read_result(BinaryReader(wire))==[7]
    with pytest.raises(TypeNotFoundError):
        TLRequest.read_result(BinaryReader(wire))


@pytest.mark.parametrize('values',[[],[7],[7,12],[0,2147483647,-1]])
def test_no_updates_wrapper_keeps_the_query_decoder_and_exact_request_bytes(values):
    query=read_request();wrapped=functions.InvokeWithoutUpdatesRequest(query)
    before=bytes(wrapped)
    assert preserve_no_updates_decoder()
    assert wrapped.read_result(BinaryReader(vector(values)))==values
    assert bytes(wrapped)==before and wrapped.query is query
    assert functions.InvokeWithoutUpdatesRequest(wrapped).read_result(BinaryReader(vector(values)))==values


@pytest.mark.parametrize('constructor,result',[(0x997275b5,True),(0xbc799737,False)])
def test_regular_boolean_rpc_results_keep_their_original_meaning(constructor,result):
    query=functions.stories.IncrementStoryViewsRequest(types.InputPeerUser(12345,42),id=[7])
    assert functions.InvokeWithoutUpdatesRequest(query).read_result(BinaryReader(struct.pack('<I',constructor))) is result


def test_tagged_object_vectors_still_decode_normally():
    query=functions.stories.GetPeerMaxIDsRequest(id=[types.InputPeerUser(12345,42)])
    values=[types.RecentStory(),types.RecentStory(max_id=7)]
    wire=struct.pack('<II',0x1cb5c415,len(values))+b''.join(bytes(v) for v in values)
    result=functions.InvokeWithoutUpdatesRequest(query).read_result(BinaryReader(wire))
    assert [v.max_id for v in result]==[None,7]


def test_an_sdk_supplied_specific_decoder_is_not_overwritten(monkeypatch):
    def native(self,reader):return 'sdk-native'
    monkeypatch.setattr(functions.InvokeWithoutUpdatesRequest,'read_result',native)
    assert preserve_no_updates_decoder() is False
    assert functions.InvokeWithoutUpdatesRequest.read_result is native


@pytest.mark.asyncio
async def test_actual_telethon_call_with_updates_disabled_receives_the_integer_vector():
    client=create_cloud_client(StringSession(),12345,'0'*32,receive_updates=False)
    requests=[]
    class Sender:
        def send(self,request,ordered=False):
            requests.append(request)
            future=asyncio.get_running_loop().create_future()
            try:future.set_result(request.read_result(BinaryReader(vector([7]))))
            except Exception as exc:future.set_exception(exc)
            return future
    result=await client._call(Sender(),read_request())
    assert result==[7] and client._no_updates is True
    assert len(requests)==1 and isinstance(requests[0],functions.InvokeWithoutUpdatesRequest)
    assert not client.is_connected()


def test_view_diagnostics_never_include_exception_messages_or_protocol_bytes(caplog):
    sensitive=b'example-private-payload-do-not-log'
    exc=TypeNotFoundError(7,sensitive)
    diagnostic=view_diagnostic(exc,'view_rpc')
    assert diagnostic['code']=='RPC_RESPONSE_DECODE'
    assert diagnostic['exception_type']=='TypeNotFoundError'
    assert sensitive.decode() not in caplog.text+json.dumps(diagnostic)
    assert public_view_error(diagnostic)==diagnostic
    assert public_view_error({'code':'RPC_RESPONSE_DECODE','session':sensitive.decode()}) is None


def test_recovery_telemetry_exposes_counts_without_account_identity_or_session(setup,caplog):
    _,db,_,worker,config=setup
    account(db,config)
    db.create_job('masslook',{'phase':'gather'})
    with caplog.at_level('INFO',logger='uvicorn.error.story_cloud'):
        worker.log_recovery_state()
    assert 'telegram_queue_recovered slot=1 acknowledged_today=0 attempts_today=0 queued=1' in caplog.text
    assert '90000' not in caplog.text and 'my_account' not in caplog.text and 'secret-session' not in caplog.text


@pytest.mark.asyncio
async def test_real_no_updates_decoder_completes_a_view_then_queues_the_nonpremium_reaction(setup):
    client,db,gateway,worker,config=setup
    account(db,config);source(db);login(client)
    async def register(person,ids):
        query=functions.stories.ReadStoriesRequest(types.InputPeerUser(int(person['user_id']),42),max_id=max(ids))
        result=functions.InvokeWithoutUpdatesRequest(query).read_result(BinaryReader(vector(ids)))
        gateway.calls.append((person['user_id'],ids))
        return isinstance(result,list) and all(type(v) is int for v in result)
    gateway.register_views=register
    jid=client.post('/api/sources/source/masslook',json={'delay':5}).json()['id']
    for _ in range(12):await tick(db,worker)
    job=db.job(jid)
    assert job['status']=='done' and job['viewed']==1 and job['reacted']==1 and job['unconfirmed']==0
    assert len(gateway.calls)==1 and len(gateway.reactions)==1


@pytest.mark.asyncio
async def test_decoder_failures_are_visible_in_task_details_without_payload_leaks(setup):
    client,db,gateway,worker,config=setup
    account(db,config);login(client)
    task=client.post('/api/masslook/tasks',data={'name':'Диагностика','request_id':'d'*32},
                     files={'file':('chats.txt',b'@first_group','text/plain')}).json()['id']
    async def broken(person,ids):return TLRequest.read_result(BinaryReader(vector(ids)))
    gateway.register_views=broken
    for _ in range(3):
        await tick(db,worker)
        if db.one('SELECT SUM(unconfirmed) n FROM jobs')['n']:break
    state=client.get('/api/state').json()
    error=state['masslook_tasks'][0]['last_view_error']
    assert error['exception_type']=='TypeNotFoundError' and error['code']=='RPC_RESPONSE_DECODE'
    details=client.get('/api/masslook/tasks/'+task).json()
    assert details['chats'][0]['last_view_error']['diagnostic_id']==error['diagnostic_id']
    assert state['masslook_tasks'][0]['viewed']==0 and gateway.reactions==[]
    assert 'remaining' not in json.dumps(details) and 'peer' not in json.dumps(details)


@pytest.mark.asyncio
async def test_bounded_read_quantum_advances_twelve_pages_with_one_checkpoint_boundary(setup,monkeypatch):
    _,db,gateway,worker,config=setup
    account(db,config);source(db);db.execute('UPDATE sources SET max_users=5000')
    jid=db.create_job('masslook',{'phase':'gather','cursor':0,'user_ids':[],'position':0,'delay':5},'source')
    pages=[];flushed=[]
    async def gather(ref,mode,cursor,limit):
        pages.append(cursor)
        return Page([gateway.person(10000+i) for i in range(cursor,cursor+limit)],cursor+limit,False,'Synthetic')
    async def candidates(people):return {p['user_id']:False for p in people}
    class Storage:
        ready=True
        restore_generation=0
        async def flush(self):flushed.append(db.job(jid)['checked'])
    gateway.gather=gather;gateway.story_candidates=candidates;worker.storage=Storage()
    monkeypatch.setattr('app.worker.READ_QUANTUM_SECONDS',100)
    assert db.claim()==jid
    await worker.process(jid)
    assert len(pages)==12 and db.job(jid)['checked']==1200
    assert len(flushed)==3 and flushed[-1]==1200
    assert db.one('SELECT COUNT(*) n FROM people')['n']==0
    assert gateway.calls==[]


@pytest.mark.asyncio
async def test_read_quantum_keeps_durable_intent_before_the_first_view(setup):
    _,db,gateway,worker,config=setup
    account(db,config);source(db)
    jid=db.create_job('masslook',{'phase':'gather','cursor':0,'user_ids':[],'position':0,'delay':5},'source')
    saved=[]
    class Storage:
        ready=True
        restore_generation=0
        async def flush(self):saved.append(db.one('SELECT COUNT(*) n FROM view_attempts')['n'])
    worker.storage=Storage()
    async def register(person,ids):
        assert saved[-1]==len(ids)
        gateway.calls.append((person['user_id'],ids))
        return True
    gateway.register_views=register
    assert db.claim()==jid
    await worker.process(jid)
    assert len(gateway.calls)==1 and db.job(jid)['viewed']==1


@pytest.mark.asyncio
async def test_manual_pause_during_a_quantum_stops_further_discovery(setup):
    _,db,gateway,worker,config=setup
    account(db,config);source(db)
    jid=db.create_job('masslook',{'phase':'gather','user_ids':[],'position':0,'delay':5},'source')
    calls=[]
    async def gather(*args):
        calls.append(1);db.update_job(jid,status='paused',pause_reason='manual')
        return Page([],1,False,'Synthetic')
    gateway.gather=gather
    assert db.claim()==jid
    await worker.process(jid)
    assert calls==[1] and db.job(jid)['status']=='paused'


@pytest.mark.asyncio
@pytest.mark.parametrize('previous,expected',[('confirmed','already_seen'),('unknown','previous_unknown'),('empty','no_active')])
async def test_skips_distinguish_old_successes_unknown_attempts_and_empty_stories(setup,previous,expected):
    _,db,gateway,worker,config=setup
    account(db,config);source(db)
    jid=db.create_job('view',{'user_ids':['11111'],'position':0,'delay':5})
    db.save_person(gateway.person(11111),'source',jid)
    if previous=='confirmed':db.execute('INSERT INTO views VALUES(?,?,?,?)',('90000','11111',7,now()))
    elif previous=='unknown':db.execute('INSERT INTO view_attempts VALUES(?,?,?,?)',('90000','11111',7,now()))
    else:
        async def empty(person):return []
        gateway.stories=empty
    await tick(db,worker)
    assert db.job(jid)['payload']['skip_counts']=={expected:1}
    assert db.job(jid)['viewed']==0 and gateway.calls==[] and gateway.reactions==[]
