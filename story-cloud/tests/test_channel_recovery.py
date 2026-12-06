import json
from types import SimpleNamespace

import pytest
from telethon import errors, functions, types

from app.account_access import AccountAccessError, ChannelCreateRejected, account_error
from app.account_safety import protect
from app.channels import create_channel, sync_channels
from app.telegram import TelegramGateway
from test_app import setup, account
from test_zavod_features import ChannelGateway


@pytest.mark.asyncio
@pytest.mark.parametrize('exc,code',[(errors.ChannelsTooMuchError(None),'CHANNEL_LIMIT'),
    (errors.UserRestrictedError(None),'SPAM_RESTRICTED'),
    (errors.RPCError(None,'FROZEN_METHOD_INVALID',420),'ACCOUNT_FROZEN'),
    (errors.FloodWaitError(None,37),'RATE_LIMIT')])
async def test_explicit_create_rejection_keeps_the_actual_reason_and_safe_retry(setup,exc,code):
    _,db,_,_,config=setup;account(db,config)
    gateway=TelegramGateway(db,config.cipher())
    class Client:
        async def __call__(self,request):raise exc
    async def client():return Client()
    gateway.client_for_account=client
    async def check(name):pass
    gateway.check_channel_username=check
    args=(db,gateway,None,'Канал','','test_channel',False,'rejected-channel-create')
    with pytest.raises(AccountAccessError) as result:await create_channel(*args)
    assert result.value.code==code
    assert db.one('SELECT status FROM channel_requests')['status']=='retryable'
    assert db.one('SELECT COUNT(*) n FROM channels')['n']==0
    if code in ('ACCOUNT_FROZEN','SPAM_RESTRICTED'):
        assert db.one('SELECT status FROM account_safety')['status']!='active'


@pytest.mark.asyncio
async def test_connection_failure_before_the_create_rpc_is_not_an_uncertain_create(setup):
    _,db,_,_,config=setup;account(db,config);gateway=TelegramGateway(db,config.cipher())
    async def unavailable():raise ConnectionError('synthetic confidential detail')
    gateway.client_for_account=unavailable
    with pytest.raises(ChannelCreateRejected) as result:await gateway.create_channel('Канал','')
    assert result.value.code=='CONNECTION_FAILED' and result.value.stage=='connect'
    assert 'confidential' not in str(result.value)


@pytest.mark.asyncio
async def test_a_cached_restriction_never_creates_an_uncertain_intent(setup):
    _,db,_,_,config=setup;account(db,config)
    protect(db,account_error(errors.UserRestrictedError(None)))
    gateway=ChannelGateway(db)
    with pytest.raises(AccountAccessError) as result:
        await create_channel(db,gateway,None,'Канал','','test_channel',False,'blocked-channel-create')
    assert result.value.code=='SPAM_RESTRICTED' and gateway.creates==0
    assert not db.one('SELECT * FROM channel_requests')


@pytest.mark.asyncio
async def test_settings_can_be_fixed_after_a_definite_rejection(setup):
    _,db,_,_,config=setup;account(db,config);gateway=ChannelGateway(db)
    async def rejected(title,about):raise ChannelCreateRejected(AccountAccessError('CHANNEL_TITLE_INVALID','Отказ'),'telegram')
    original=gateway.create_channel;gateway.create_channel=rejected
    args=(db,gateway,None,'Канал','','test_channel',False,'editable-channel-create')
    with pytest.raises(AccountAccessError):await create_channel(*args)
    gateway.create_channel=original
    result=await create_channel(db,gateway,None,'Исправлено','','test_channel',False,'editable-channel-create')
    assert result['ok'] and result['channel']['title']=='Исправлено'
    assert (await create_channel(db,gateway,None,'Исправлено','','test_channel',False,'editable-channel-create'))['replayed']
    assert gateway.creates==1


@pytest.mark.asyncio
async def test_a_server_failure_after_sending_remains_uncertain_and_durable(setup):
    _,db,_,_,config=setup;account(db,config);gateway=ChannelGateway(db);flushed=[]
    async def unknown(title,about):raise errors.ServerError(None,'INTERNAL',500)
    gateway.create_channel=unknown
    class Storage:
        ready=True;restore_generation=0
        async def flush(self):flushed.append(db.one('SELECT status FROM channel_requests')['status'])
    with pytest.raises(AccountAccessError) as result:
        await create_channel(db,gateway,Storage(),'Канал','','test_channel',False,'uncertain-server-create')
    assert result.value.code=='CHANNEL_CREATE_UNCERTAIN'
    assert flushed==['creating','uncertain']


@pytest.mark.asyncio
async def test_create_result_requires_a_single_owned_broadcast_and_never_uses_an_unrelated_chat(setup):
    _,db,_,_,config=setup;account(db,config);gateway=TelegramGateway(db,config.cipher())
    def channel(uid,creator):return types.Channel(uid,'Канал',types.ChatPhotoEmpty(),None,
                                                broadcast=True,creator=creator,access_hash=42)
    response=SimpleNamespace(chats=[channel(1,False),channel(2,True)])
    class Client:
        async def __call__(self,request):return response
    async def client():return Client()
    gateway.client_for_account=client
    result=await gateway.create_channel('Канал','')
    assert result['id']=='2'
    response.chats=[channel(1,True),channel(2,True)]
    with pytest.raises(AccountAccessError) as error:await gateway.create_channel('Канал','')
    assert error.value.code=='CHANNEL_CREATE_UNCERTAIN'


@pytest.mark.asyncio
async def test_sync_does_not_retry_or_guess_the_result_of_an_uncertain_creation(setup):
    _,db,gw,_,config=setup;account(db,config)
    db.execute('INSERT INTO channel_requests VALUES(?,?,?,?,?)',('uncertain-record-123','fingerprint','{}','uncertain',1))
    async def owned():return [{'id':'2','title':'Канал','username':'a_channel','peer':b'synthetic'}]
    gw.owned_channels=owned
    assert (await sync_channels(db,gw))['synced']==1
    await sync_channels(db,gw)
    assert db.one('SELECT COUNT(*) n FROM channels')['n']==1
    assert db.one('SELECT status FROM channel_requests')['status']=='uncertain'
