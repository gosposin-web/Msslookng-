import json
from types import SimpleNamespace
from uuid import uuid4

import pytest
from telethon import errors, functions, types

from app import chat_cleanup as cleanup
from app.account_access import AccountAccessError
from app.account_safety import protect
from app.db import now
from app.snapshot import SnapshotError
from app.telegram import TelegramGateway
from test_app import setup, account, login


@pytest.fixture
def selected(setup):
    client,db,gateway,worker,config=setup
    account(db,config);login(client)
    gateway.cleanup_calls=[]
    async def page(cursor=None):
        return {'targets':[{'key':str(i),'peer':str(i)} for i in range(3)],
                'scanned':5,'protected':1,'unknown':1,'cursor':None}
    async def role(peer):return 'protected' if peer=='1' else 'member'
    async def leave(peer):gateway.cleanup_calls.append(peer);return 'left'
    gateway.cleanup_page=page;gateway.cleanup_role=role;gateway.cleanup_leave=leave
    return client,db,gateway,config


def start(selected,key=None):
    return selected[0].post('/api/account/chat-cleanup',json={'request_id':key or str(uuid4()),'account_id':'90000'})


async def step(db,gateway,storage=None):
    db.execute('UPDATE chat_cleanups SET next_run=0')
    return await cleanup.advance(db,gateway,storage)


@pytest.mark.asyncio
async def test_explicit_cleanup_preserves_admin_and_unknown_and_is_idempotent(selected):
    client,db,gateway,_=selected;key=str(uuid4())
    assert client.get('/api/state').json()['chat_cleanup_version']==1
    assert client.get('/api/account/chat-cleanup').json()['cleanup'] is None
    assert not gateway.cleanup_calls
    result=start(selected,key);assert result.status_code==200,result.text
    assert start(selected,key).json()['cleanup']['replayed']
    assert start(selected).json()['cleanup']['id']==key
    for _ in range(5):await step(db,gateway)
    value=client.get('/api/account/chat-cleanup').json()['cleanup']
    assert value['status']=='done' and value['left']==2 and value['protected']==2 and value['unknown']==1
    assert gateway.cleanup_calls==['0','2']
    assert not any(k in value for k in ('targets','credential','cursor','inflight'))
    assert 'targets' not in json.loads(db.one('SELECT payload FROM chat_cleanups')['payload'])
    assert start(selected,key).json()['cleanup']['status']=='done'
    assert not await step(db,gateway)


@pytest.mark.asyncio
async def test_cancellation_and_selected_account_isolation(selected):
    client,db,gateway,config=selected;key=start(selected).json()['cleanup']['id']
    assert client.post('/api/account/chat-cleanup/'+key+'/cancel').status_code==200
    assert not await step(db,gateway) and not gateway.cleanup_calls
    for slot in (31,50):
        other=client.app.state.hub.databases[slot];account(other,config)
        client.headers['X-Story-Account']=str(slot)
        assert client.get('/api/account/chat-cleanup').json()['cleanup'] is None
        assert client.post('/api/account/chat-cleanup/'+key+'/cancel').status_code==400
        assert client.post('/api/account/chat-cleanup',json={'request_id':str(uuid4()),'account_id':'90001'}).status_code==400
    client.headers['X-Story-Account']='1'
    assert client.get('/api/account/chat-cleanup').json()['cleanup']['status']=='cancelled'


@pytest.mark.asyncio
async def test_intent_is_saved_before_fresh_role_and_leave(selected):
    _,db,gateway,_=selected;start(selected);snapshots=[]
    class Store:
        ready=True;restore_generation=1
        async def flush(self):snapshots.append(json.loads(db.one('SELECT payload FROM chat_cleanups')['payload']))
    async def checked(peer):
        assert snapshots[-1]['inflight']==0
        return 'protected'  # The account became admin after the list was scanned.
    gateway.cleanup_role=checked
    await step(db,gateway,Store());await step(db,gateway,Store())
    assert not gateway.cleanup_calls and cleanup.public_state(db)['protected']==2


@pytest.mark.asyncio
async def test_save_failure_prevents_leave_and_retries_automatically(selected):
    _,db,gateway,_=selected;start(selected);await step(db,gateway)
    class Store:
        ready=True;restore_generation=1
        async def flush(self):raise SnapshotError('Synthetic storage outage')
    await step(db,gateway,Store())
    assert not gateway.cleanup_calls and cleanup.public_state(db)['status']=='waiting'
    await step(db,gateway)
    assert gateway.cleanup_calls==['0']


@pytest.mark.asyncio
async def test_lost_leave_ack_or_recovered_intent_is_never_repeated(selected):
    _,db,gateway,_=selected;start(selected);await step(db,gateway)
    async def timeout(peer):gateway.cleanup_calls.append(peer);raise TimeoutError()
    gateway.cleanup_leave=timeout
    await step(db,gateway)
    assert cleanup.public_state(db)['unconfirmed']==1
    row=db.one('SELECT * FROM chat_cleanups');payload=json.loads(row['payload'])
    payload['inflight']=payload['position']
    db.execute('UPDATE chat_cleanups SET payload=?',(json.dumps(payload),))
    await step(db,gateway)
    assert gateway.cleanup_calls==['0','2']
    assert cleanup.public_state(db)['unconfirmed']==3


@pytest.mark.asyncio
async def test_flood_wait_honors_deadline_and_account_change_stops(selected):
    _,db,gateway,config=selected;start(selected);await step(db,gateway)
    async def flood(peer):raise errors.FloodWaitError(request=None,capture=120)
    gateway.cleanup_role=flood
    await step(db,gateway)
    value=cleanup.public_state(db)
    assert value['status']=='waiting' and value['next_run']>=now()+119
    assert await cleanup.advance(db,gateway) and not gateway.cleanup_calls
    db.execute('UPDATE account SET credential=?',(config.cipher().encrypt(b'another-session'),))
    await step(db,gateway)
    assert cleanup.public_state(db)['status']=='stopped' and not gateway.cleanup_calls


def test_protected_account_and_csrf_cannot_start(selected):
    client,db,_,_=selected
    client.headers.pop('X-CSRF-Token')
    assert start(selected).status_code==403
    login(client)
    protect(db,AccountAccessError('ACCOUNT_FROZEN','Synthetic account restriction'))
    assert start(selected).status_code==400
    assert db.one('SELECT * FROM chat_cleanups') is None


@pytest.mark.asyncio
async def test_gateway_only_leaves_groups_with_a_single_rpc_and_encrypts_peers(selected):
    _,db,_,config=selected;gateway=TelegramGateway(db,config.cipher());requests=[]
    class Client:
        def is_connected(self):return True
        async def __call__(self,request):requests.append(request);return types.Updates([],[],[],now(),0)
    gateway.client=Client()
    channel=gateway._cleanup_pack_peer(types.InputPeerChannel(123,456))
    chat=gateway._cleanup_pack_peer(types.InputPeerChat(124))
    assert '123' not in channel and gateway._cleanup_unpack_peer(channel).channel_id==123
    assert await gateway.cleanup_leave(channel)=='left'
    assert await gateway.cleanup_leave(chat)=='left'
    assert isinstance(requests[0],functions.channels.LeaveChannelRequest)
    assert isinstance(requests[1],functions.messages.DeleteChatUserRequest)
    assert isinstance(requests[1].user_id,types.InputUserSelf) and not requests[1].revoke_history
    with pytest.raises(AccountAccessError):await gateway.cleanup_leave(gateway._cleanup_pack_peer(types.InputPeerUser(99,1)))
    assert len(requests)==2


@pytest.mark.asyncio
async def test_gateway_scan_includes_archive_but_excludes_admins_owners_and_private_dialogs(selected):
    _,db,_,config=selected;gateway=TelegramGateway(db,config.cipher());options=[]
    def dialog(entity,peer,i):return SimpleNamespace(entity=entity,input_entity=peer,id=i,date=None,message=None)
    dialogs=[dialog(types.User(7),types.InputPeerUser(7,1),7),
             dialog(types.Chat(8,'Owner',None,1,now(),1,creator=True),types.InputPeerChat(8),-8),
             dialog(types.Chat(9,'Admin',None,1,now(),1,admin_rights=types.ChatAdminRights()),types.InputPeerChat(9),-9),
             dialog(types.Chat(10,'Member',None,1,now(),1),types.InputPeerChat(10),-10)]
    class Client:
        async def get_me(self,**kwargs):return types.InputPeerUser(90000,1)
        async def get_dialogs(self,**kwargs):options.append(kwargs);return dialogs
    async def connect():return Client()
    gateway.client_for_account=connect
    page=await gateway.cleanup_page()
    assert page['protected']==2 and len(page['targets'])==1 and page['targets'][0]['key']=='-10'
    assert 'folder' not in options[0] and options[0]['ignore_migrated']
    assert page['cursor'] is None


@pytest.mark.asyncio
async def test_gateway_requires_membership_of_the_current_account_and_fresh_admin_rights(selected):
    from telethon.tl.custom.participantpermissions import ParticipantPermissions
    _,db,_,config=selected;gateway=TelegramGateway(db,config.cipher())
    participant=types.ChannelParticipant(90000,now())
    class Client:
        async def get_permissions(self,peer,who):assert who=='me';return ParticipantPermissions(participant,False)
    async def connect():return Client()
    gateway.client_for_account=connect
    token=gateway._cleanup_pack_peer(types.InputPeerChannel(123,456))
    assert await gateway.cleanup_role(token)=='member'
    participant=types.ChannelParticipant(90001,now())
    assert await gateway.cleanup_role(token)=='unknown'
    participant=types.ChannelParticipantCreator(90000,types.ChatAdminRights())
    assert await gateway.cleanup_role(token)=='protected'


@pytest.mark.asyncio
async def test_archive_pagination_reuses_cursor_without_leaving_during_scan(selected):
    _,db,_,config=selected;gateway=TelegramGateway(db,config.cipher());options=[]
    dialogs=[SimpleNamespace(entity=types.User(i),input_entity=types.InputPeerUser(i,1),id=i,date=None,message=SimpleNamespace(id=i)) for i in range(1,102)]
    class Client:
        async def get_me(self,**kwargs):return types.InputPeerUser(90000,1)
        async def get_dialogs(self,**kwargs):options.append(kwargs);return dialogs if len(options)==1 else []
    async def connect():return Client()
    gateway.client_for_account=connect
    first=await gateway.cleanup_page();assert first['scanned']==100 and first['cursor']
    second=await gateway.cleanup_page(first['cursor'])
    assert second['cursor'] is None and not first['targets']
    assert options[1]['offset_peer'].user_id==100 and options[1]['offset_id']==100
    assert options[1]['ignore_pinned'] and 'folder' not in options[1]


@pytest.mark.asyncio
async def test_fleet_hold_waits_and_never_clears_protection(selected):
    from app import fleet_safety
    _,db,gateway,_=selected;start(selected)
    original=fleet_safety.held
    try:
        fleet_safety.held=lambda db:True
        await step(db,gateway)
        assert cleanup.public_state(db)['status']=='waiting' and not gateway.cleanup_calls
        assert fleet_safety.held(db)
    finally:fleet_safety.held=original


@pytest.mark.asyncio
async def test_next_intent_save_failure_keeps_the_prior_ack_and_does_not_skip_two_chats(selected):
    _,db,gateway,_=selected;start(selected);await step(db,gateway)
    class Store:
        ready=True;restore_generation=1
        async def flush(self):
            value=cleanup.public_state(db)
            if value['position'] and value['status']=='running':raise SnapshotError('Synthetic post ACK failure')
    store=Store()
    await step(db,gateway,store)
    assert cleanup.public_state(db)['position']==1
    await step(db,gateway,store)  # Saving the next intent fails before any RPC.
    assert gateway.cleanup_calls==['0']
    assert cleanup.public_state(db)['status']=='waiting'
    assert cleanup.public_state(db)['position']==1 and cleanup.public_state(db)['unconfirmed']==0
    await step(db,gateway)
    assert cleanup.public_state(db)['position']==2 and cleanup.public_state(db)['protected']==2


@pytest.mark.asyncio
async def test_cancellation_during_a_leave_never_starts_another_one(selected):
    _,db,gateway,_=selected;key=start(selected).json()['cleanup']['id'];await step(db,gateway)
    async def cancel_during_rpc(peer):
        gateway.cleanup_calls.append(peer)
        cleanup.cancel(db,key)
        return 'left'
    gateway.cleanup_leave=cancel_during_rpc
    await step(db,gateway)
    assert cleanup.public_state(db)['status']=='cancelled'
    assert not await step(db,gateway) and gateway.cleanup_calls==['0']


@pytest.mark.asyncio
async def test_each_new_intent_saves_the_prior_ack_without_a_second_checkpoint(selected):
    _,db,gateway,_=selected;start(selected);snapshots=[]
    class Store:
        ready=True;restore_generation=1
        async def flush(self):snapshots.append(json.loads(db.one('SELECT payload FROM chat_cleanups')['payload']))
    store=Store();await step(db,gateway,store)
    for position in range(3):
        before=len(snapshots)
        await step(db,gateway,store)
        assert len(snapshots)==before+1
        assert snapshots[-1]['inflight']==position
        assert cleanup.public_state(db)['position']==position+1
        assert cleanup.public_state(db)['next_run']<=now()
    assert snapshots[-1]['left']==1 and snapshots[-1]['protected']==2
    assert gateway.cleanup_calls==['0','2']
    await step(db,gateway,store)
    assert snapshots[-1]['phase']=='done' and snapshots[-1]['left']==2
    assert 'inflight' not in snapshots[-1]
    assert len(snapshots)==5  # Scan, three intentions, final result (formerly eight).


@pytest.mark.asyncio
async def test_crash_after_local_ack_does_not_repeat_a_leave(selected):
    _,db,gateway,_=selected;start(selected);saved=[]
    class Store:
        ready=True;restore_generation=1
        async def flush(self):saved.append(db.one('SELECT * FROM chat_cleanups'))
    store=Store();await step(db,gateway,store);await step(db,gateway,store)
    assert gateway.cleanup_calls==['0'] and cleanup.public_state(db)['left']==1
    # Simulate restoring the last acknowledged cloud checkpoint after a crash.
    snapshot=saved[-1]
    db.execute('UPDATE chat_cleanups SET payload=?,status=?,next_run=0',
               (snapshot['payload'],snapshot['status']))
    await step(db,gateway,store)
    assert gateway.cleanup_calls==['0']
    assert cleanup.public_state(db)['position']==2
    assert cleanup.public_state(db)['unconfirmed']==1


@pytest.mark.asyncio
async def test_worker_does_not_upload_a_separate_ack_between_cleanup_intents(selected,monkeypatch):
    import asyncio
    client,db,gateway,_=selected;start(selected);worker=client.app.state.worker
    pauses=[];snapshots=[];original_sleep=asyncio.sleep;clock=[now()+2]
    monkeypatch.setattr(cleanup,'now',lambda:int(clock[0]))
    class Store:
        ready=True;restore_generation=1
        async def flush(self):
            value=json.loads(db.one('SELECT payload FROM chat_cleanups')['payload'])
            status=cleanup.public_state(db)['status']
            assert not (status=='running' and value['position']>0 and 'inflight' not in value)
            snapshots.append(value)
    worker.storage=Store()
    async def sleep(seconds):
        pauses.append(seconds);clock[0]+=seconds
        if cleanup.public_state(db)['status']=='done':raise asyncio.CancelledError
        if len(pauses)>15:raise AssertionError('Cleanup failed to advance')
        await original_sleep(0)
    monkeypatch.setattr('app.worker.asyncio.sleep',sleep)
    with pytest.raises(asyncio.CancelledError):await worker.run()
    assert gateway.cleanup_calls==['0','2']
    assert len([s for s in snapshots if 'inflight' in s])==3
    assert pauses[:4]==[0.25]*4
