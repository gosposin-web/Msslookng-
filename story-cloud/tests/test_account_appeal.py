import json
from types import SimpleNamespace

import pytest
from telethon import errors, functions, types

from app.account_access import AccountAccessError, account_error
from app.account_safety import protect, state as safety_state
from app.account_appeal import (APPEAL_TEXT,begin_appeal,advance_appeal,public_appeal,
                               reply_action,row_and_data,save,start_parameter,stop_appeal)
from app.appeal_gateway import request_allowed
from app.db import now
from app.snapshot import SnapshotError
from app.telegram import TelegramGateway
from test_app import setup, account, login


def frozen(db):
    protect(db,AccountAccessError('ACCOUNT_FROZEN','Заморожен',appeal_url='https://t.me/SpamBot?start=appeal',freeze_until=now()+86400))


def mock_bot(gw):
    history=[];sent=[]
    async def resolve():return types.InputPeerUser(77001,42)
    async def messages(peer):return history
    async def send(peer,action,random_id):
        sent.append((action,random_id));return ''
    gw.appeal_resolve=resolve;gw.appeal_history=messages;gw.appeal_send=send
    return history,sent


async def step(db,gw,storage=None):
    db.execute('UPDATE account_appeals SET next_run=0')
    await advance_appeal(db,gw,storage)


def incoming(uid,text,buttons=()):return {'id':uid,'out':False,'text':text,'buttons':list(buttons)}


@pytest.mark.parametrize('url',['https://t.me/evilbot','https://t.me/SpamBot?startapp=x',
    'https://t.me/SpamBot?start=x&start=y','https://t.me:444/SpamBot','https://name@t.me/SpamBot',
    'http://t.me/SpamBot','https://telegram.org/support','https://t.me/SpamBot?start=x%0Aother'])
def test_appeal_links_cannot_route_messages_to_other_bots_or_websites(url):
    with pytest.raises(AccountAccessError):start_parameter(url)


@pytest.mark.asyncio
async def test_one_click_navigates_and_submits_only_once_waiting_for_official_receipt(setup):
    _,db,gw,_,config=setup;account(db,config);frozen(db);history,sent=mock_bot(gw)
    first=begin_appeal(db,gw.cipher)
    assert first['status']=='queued' and not sent
    assert begin_appeal(db,gw.cipher)==first
    await step(db,gw);assert sent[0][0]['kind']=='start'
    history.append(incoming(10,'Choose an action',[{'kind':'text','text':'Submit an appeal'}]))
    await step(db,gw);assert sent[1][0]['kind']=='navigate'
    history.append(incoming(11,'Please describe your problem.'))
    await step(db,gw);assert sent[2][0]['value']==APPEAL_TEXT
    status=public_appeal(db,gw.cipher)
    assert status['sent_at'] and status['status']=='waiting'
    history.append(incoming(12,'Your appeal has been received.'))
    await step(db,gw);assert public_appeal(db,gw.cipher)['status']=='submitted'
    begin_appeal(db,gw.cipher);await step(db,gw)
    assert len(sent)==3 and len({s[1] for s in sent})==3
    assert safety_state(db)['status']=='frozen' and not safety_state(db)['reactions_enabled']
    stored=db.one('SELECT payload FROM account_appeals')['payload']
    assert APPEAL_TEXT.encode() not in stored and b'Your appeal' not in stored


@pytest.mark.asyncio
@pytest.mark.parametrize('text',['Please solve this CAPTCHA','Please provide your full legal name',
    'Do you confirm you have never sent spam?','Unknown new dialogue step'])
async def test_personal_questions_challenges_and_unknown_steps_stop_without_fabricating_answers(setup,text):
    _,db,gw,_,config=setup;account(db,config);frozen(db);history,sent=mock_bot(gw)
    begin_appeal(db,gw.cipher);await step(db,gw)
    history.append(incoming(10,text));await step(db,gw)
    result=public_appeal(db,gw.cipher)
    assert result['status']=='needs_input' and result['needed'] and result['bot_reply']==text
    begin_appeal(db,gw.cipher);await step(db,gw);assert len(sent)==1


@pytest.mark.asyncio
async def test_an_existing_receipt_is_not_overwritten_by_a_duplicate_appeal(setup):
    _,db,gw,_,config=setup;account(db,config);frozen(db);history,sent=mock_bot(gw)
    history.append(incoming(100,'Your appeal has been submitted.'))
    begin_appeal(db,gw.cipher);await step(db,gw)
    assert not sent and public_appeal(db,gw.cipher)['status']=='needs_input'


@pytest.mark.asyncio
async def test_lost_send_and_restart_never_repeat_the_message(setup):
    _,db,gw,_,config=setup;account(db,config);frozen(db);_,sent=mock_bot(gw)
    async def lost(peer,action,random_id):sent.append((action,random_id));raise TimeoutError('synthetic-private-session')
    gw.appeal_send=lost
    begin_appeal(db,gw.cipher);await step(db,gw)
    assert public_appeal(db,gw.cipher)['status']=='uncertain'
    begin_appeal(db,gw.cipher);await step(db,gw);assert len(sent)==1
    assert 'private-session' not in json.dumps(public_appeal(db,gw.cipher))
    # Crash after a durable intent but before an acknowledgement is equally ambiguous.
    _,data=row_and_data(db,gw.cipher);save(db,gw.cipher,'waiting',data)
    await step(db,gw);assert len(sent)==1 and public_appeal(db,gw.cipher)['status']=='uncertain'


@pytest.mark.asyncio
async def test_durable_flush_and_restore_generation_are_checked_before_sending(setup):
    _,db,gw,_,config=setup;account(db,config);frozen(db);_,sent=mock_bot(gw)
    class Storage:
        ready=True;restore_generation=0
        async def flush(self):
            _,data=row_and_data(db,gw.cipher)
            assert data['inflight']
            self.restore_generation+=1
    begin_appeal(db,gw.cipher)
    with pytest.raises(SnapshotError):await step(db,gw,Storage())
    assert not sent


@pytest.mark.asyncio
async def test_explicit_floodwait_preserves_the_navigation_and_waits_until_deadline(setup):
    _,db,gw,_,config=setup;account(db,config);frozen(db);history,sent=mock_bot(gw)
    begin_appeal(db,gw.cipher);await step(db,gw)
    history.append(incoming(10,'Choose an action',[{'kind':'text','text':'Appeal'}]))
    original=gw.appeal_send
    async def flooded(*args):raise errors.FloodWaitError(None,90)
    gw.appeal_send=flooded
    await step(db,gw)
    assert public_appeal(db,gw.cipher)['next_run']>=now()+89
    assert row_and_data(db,gw.cipher)[1]['pending']['kind']=='navigate'
    gw.appeal_send=original
    await step(db,gw);assert len(sent)==1
    db.execute("UPDATE runtime SET value=0 WHERE key='telegram_wait_until'")
    await step(db,gw);assert len(sent)==2 and sent[-1][0]['kind']=='navigate'


@pytest.mark.asyncio
async def test_stop_expiry_and_recovered_state_never_send_messages(setup):
    _,db,gw,_,config=setup;account(db,config);frozen(db);_,sent=mock_bot(gw)
    begin_appeal(db,gw.cipher);stop_appeal(db,gw.cipher);await step(db,gw);assert not sent
    _,data=row_and_data(db,gw.cipher)
    save(db,gw.cipher,'queued',data,expires_at=now()-1)
    await step(db,gw);assert public_appeal(db,gw.cipher)['status']=='expired' and not sent
    save(db,gw.cipher,'queued',data,expires_at=now()+100)
    db.execute("UPDATE account_safety SET status='recovered'")
    await step(db,gw);assert public_appeal(db,gw.cipher)['status']=='done' and not sent


@pytest.mark.asyncio
async def test_unverified_bot_wrong_peer_and_arbitrary_message_are_rejected(setup):
    _,db,_,_,config=setup;account(db,config);frozen(db);gw=TelegramGateway(db,config.cipher());calls=[]
    user=types.User(77001,bot=True,verified=False,username='SpamBot',access_hash=42)
    class Client:
        async def __call__(self,request):
            calls.append(request);return SimpleNamespace(peer=types.PeerUser(user.id),users=[user])
    async def client(**kwargs):return Client()
    gw.client_for_account=client
    with pytest.raises(AccountAccessError):await gw.appeal_resolve()
    assert len(calls)==1
    user.verified=True;peer=await gw.appeal_resolve()
    with pytest.raises(AccountAccessError):await gw.appeal_send(types.InputPeerUser(999,42),{'kind':'start'},7)
    assert len(calls)==2
    request=functions.messages.SendMessageRequest(peer=peer,message='arbitrary content',random_id=9)
    gw._appeal_request=request;gw._appeal_peer=peer
    assert not request_allowed(gw,request)


def test_appeal_api_requires_authentication_csrf_and_a_confirmed_restriction(setup):
    client,db,gw,_,config=setup;account(db,config)
    assert client.post('/api/account/recovery/appeal').status_code==401
    login(client)
    assert client.post('/api/account/recovery/appeal').json()['code']=='APPEAL_RESTRICTION_REQUIRED'
    frozen(db)
    result=client.post('/api/account/recovery/appeal')
    assert result.status_code==200 and result.json()['appeal']['status']=='queued'
    assert client.get('/api/state').json()['appeal_version']==1
    client.headers.pop('X-CSRF-Token')
    assert client.post('/api/account/recovery/appeal-stop').status_code==403


def test_appeal_records_remain_isolated_even_with_identical_account_ids(setup):
    from app.accounts import AccountDB
    _,db,gw,_,config=setup;account(db,config);frozen(db)
    second=AccountDB(db.path,2);account(second,config);frozen(second)
    begin_appeal(db,gw.cipher)
    assert public_appeal(second,gw.cipher) is None
    begin_appeal(second,gw.cipher);stop_appeal(second,gw.cipher)
    assert public_appeal(db,gw.cipher)['status']=='queued'
    assert public_appeal(second,gw.cipher)['status']=='stopped'


@pytest.mark.asyncio
async def test_rpc_guard_allows_only_the_current_verified_bot_request_while_frozen(setup):
    _,db,_,_,config=setup;account(db,config);frozen(db)
    gw=TelegramGateway(db,config.cipher());calls=[]
    user=types.User(77001,bot=True,verified=True,username='SpamBot',access_hash=42)
    class Client:
        async def __call__(self,request):return await self._call(None,request)
        async def _call(self,sender,request,*args,**kwargs):
            calls.append(request)
            if isinstance(request,functions.contacts.ResolveUsernameRequest):
                return SimpleNamespace(peer=types.PeerUser(user.id),users=[user])
            if isinstance(request,functions.messages.SendMessageRequest):
                return types.UpdateShortSentMessage(id=1,pts=1,pts_count=1,date=None,out=True)
    client=Client();gw.install_safety_hook(client)
    async def get_client(**kwargs):return client
    gw.client_for_account=get_client
    peer=await gw.appeal_resolve()
    await gw.appeal_send(peer,{'kind':'start'},123)
    assert len(calls)==2
    with pytest.raises(AccountAccessError):await client(functions.messages.SendMessageRequest(peer,'other',random_id=5))
    with pytest.raises(AccountAccessError):await client(functions.stories.ReadStoriesRequest(types.InputPeerUser(222,3),7))
    assert len(calls)==2 and safety_state(db)['status']=='frozen'
