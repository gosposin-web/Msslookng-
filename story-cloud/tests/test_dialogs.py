from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from telethon import types

from app import dialogs
from app.account_access import AccountAccessError
from app.account_safety import protect
from test_app import account, login, setup
from test_profiles import panel, ProtocolClient


BASE = '/api/account/dialogs/'
AT = datetime(2026, 12, 19, 16, 5, tzinfo=timezone.utc)


def message(number, text='synthetic-private-text', **extra):
    return SimpleNamespace(id=number, message=text, date=AT, out=number%2 == 0, **extra)


def chat(number, **attrs):
    return SimpleNamespace(id=number, title='Собеседник '+str(number), unread_count=5,
            message=message(number), date=AT, pinned=False, entity=types.User(number),
            input_entity=types.InputPeerUser(number, 123456789987654321), is_group=False, is_channel=False,
            **attrs)


def attach(protocol, uid=90000):
    protocol.get_me=AsyncMock(return_value=types.InputPeerUser(uid, 9876543))
    protocol.get_dialogs=AsyncMock(return_value=[chat(123),chat(777000),chat(489000)])
    protocol.get_messages=AsyncMock(return_value=[message(4,'<svg onload=alert(1)>',reply_to_msg_id=2),
            message(3, 'caption', media=True, photo=True, sender=types.User(55,first_name='Автор')),
            message(2, 'redacted',sender_id=777000)])
    return protocol


@pytest.fixture
def viewer(panel):
    client, app, protocol=panel
    attach(protocol)
    client.headers.update({'X-Story-Account':'1','X-Story-Dialog-Owner':'90000'})
    return client,app,protocol


def test_open_and_read_are_explicit_and_never_acknowledge_or_cache(viewer):
    client,app,protocol=viewer
    state=client.get('/api/state').json()
    assert state['dialogs_version']==state['anime_version']==1
    assert not protocol.get_dialogs.called
    response=client.get(BASE+'inbox')
    assert response.status_code==200, response.text
    assert response.headers['cache-control']=='no-store'
    assert '123456789987654321' not in response.text and '777000' not in response.text
    rows=response.json()['page']['items']
    assert len(rows)==1 and rows[0]['unread']==5 and rows[0]['preview']=='synthetic-private-text'
    assert not protocol.get_messages.called
    response=client.get(BASE+'history',headers={'X-Story-Dialog':rows[0]['ref']})
    assert response.status_code==200, response.text
    assert response.headers['cache-control']=='no-store' and 'redacted' not in response.text
    messages=response.json()['page']['items']
    assert [m['id'] for m in messages]==[2,3,4]
    assert messages[1]['media']=='Фото' and messages[1]['sender']=='Автор'
    assert messages[2]['reply_to']==2 and messages[2]['out'] and messages[2]['text'].startswith('<svg')
    assert not protocol.calls
    assert 'synthetic-private-text' not in client.get('/api/state').text
    with app.state.db.connect() as c:
        assert all('synthetic-private-text' not in line for line in c.iterdump())


def test_authentication_scope_and_no_arbitrary_peer_reads(viewer):
    client,_,protocol=viewer
    for headers,status in (({'X-Story-Account':''},400),({'X-Story-Dialog-Owner':'90030'},409),
                           ({'X-CSRF-Token':'wrong'},403),({'Origin':'https://different.test'},403)):
        assert client.get(BASE+'inbox',headers=headers).status_code==status
    for ref in ('', '123', 'x'*32):
        assert client.get(BASE+'history',headers={'X-Story-Dialog':ref}).status_code==400
    assert client.post(BASE+'history').status_code==405
    client.cookies.clear()
    assert client.get(BASE+'inbox').status_code==401
    assert not protocol.get_me.called and not protocol.get_messages.called


def test_cross_account_relogin_and_expired_cursor_are_rejected(viewer,monkeypatch):
    client,app,protocol=viewer
    ref=client.get(BASE+'inbox').json()['page']['items'][0]['ref']
    client.headers['X-Story-Dialog']=ref
    db=app.state.hub.databases[30]
    account(db,SimpleNamespace(cipher=lambda:app.state.gateway.cipher))
    db.execute("UPDATE account SET user_id='90030'")
    second=attach(ProtocolClient(),90030)
    app.state.hub.gateways[30].client=second
    response=client.get(BASE+'history',headers={'X-Story-Account':'30','X-Story-Dialog-Owner':'90030'})
    assert response.json()['code']=='DIALOG_EXPIRED' and not second.get_messages.called
    assert client.get(BASE+'archive').json()['code']=='DIALOG_EXPIRED'
    login(client)
    assert client.get(BASE+'history').json()['code']=='DIALOG_EXPIRED'
    client.headers.pop('X-Story-Dialog')
    with monkeypatch.context() as patch:
        patch.setattr(dialogs,'REF_LIFETIME',0)
        ref=client.get(BASE+'archive').json()['page']['items'][0]['ref']
    assert client.get(BASE+'history',headers={'X-Story-Dialog':ref}).json()['code']=='DIALOG_EXPIRED'
    assert not protocol.get_messages.called


def test_paging_and_archive_keep_the_original_peer_and_offset(viewer,monkeypatch):
    client,_,protocol=viewer
    monkeypatch.setattr(dialogs,'DIALOG_PAGE',2)
    monkeypatch.setattr(dialogs,'HISTORY_PAGE',2)
    items=[chat(11),chat(12),chat(13)]
    items[0].pinned=True
    protocol.get_dialogs.side_effect=[items,[items[-1]]]
    first=client.get(BASE+'archive').json()['page']
    assert first['items'][0]['pinned'] and protocol.get_dialogs.call_args.kwargs['folder']==1
    assert client.get(BASE+'inbox',headers={'X-Story-Dialog':first['next']}).status_code==400
    second=client.get(BASE+'archive',headers={'X-Story-Dialog':first['next']}).json()['page']
    assert not second['next'] and len(second['items'])==1
    args=protocol.get_dialogs.call_args.kwargs
    assert args['ignore_pinned'] and args['offset_id']==12 and args['offset_peer']==items[1].input_entity
    history=client.get(BASE+'history',headers={'X-Story-Dialog':first['items'][0]['ref']}).json()['page']
    assert [m['id'] for m in history['items']]==[3,4]
    protocol.get_messages.return_value=[message(2)]
    older=client.get(BASE+'history',headers={'X-Story-Dialog':history['next']}).json()['page']
    assert not older['next'] and len(older['items'])==1
    protocol.get_messages.assert_awaited_with(items[0].input_entity,limit=3,offset_id=3)


def test_wrong_telegram_identity_and_safety_block_stop_before_dialogs(viewer):
    client,app,protocol=viewer
    protocol.get_me.return_value=types.InputPeerUser(88888, 123)
    assert client.get(BASE+'inbox').json()['code']=='ACCOUNT_CHANGED'
    protect(app.state.db,AccountAccessError('ACCOUNT_FROZEN','Synthetic freeze'))
    assert client.get(BASE+'inbox').status_code==400
    assert protocol.get_me.await_count==1 and not protocol.get_dialogs.called


def test_errors_never_expose_telegram_payload(viewer):
    client,_,protocol=viewer
    protocol.get_dialogs.side_effect=RuntimeError('sensitive raw data')
    response=client.get(BASE+'inbox')
    assert response.status_code>=400 and 'sensitive raw data' not in response.text


def test_private_deployment_requires_the_authenticated_site_and_its_csrf(setup):
    client,db,gateway,_,config=setup
    account(db, config)
    config.bridge_secret='local-test-only'
    gateway.client_for_account=AsyncMock(return_value=attach(ProtocolClient()))
    login(client)
    client.headers.update({'X-Story-Account':'1','X-Story-Dialog-Owner':'90000'})
    assert client.get(BASE+'inbox').status_code==403
    client.headers.update({'X-Story-Bridge-Secret':config.bridge_secret, 'X-Story-User':'mock-owner'})
    assert client.get(BASE+'inbox').status_code==403
    assert not gateway.client_for_account.called
    client.headers['X-CSRF-Token']=client.get('/api/auth/me').json()['csrf']
    result=client.get(BASE+'inbox').json()['page']
    client.headers['X-Story-Dialog']=result['items'][0]['ref']
    assert client.get(BASE+'history').status_code==200
    client.headers['X-Story-User']='different-mock-owner'
    client.headers['X-CSRF-Token']=client.get('/api/auth/me').json()['csrf']
    assert client.get(BASE+'history').json()['code']=='DIALOG_EXPIRED'


@pytest.mark.asyncio
async def test_real_telethon_dialog_and_message_objects_use_only_read_queries():
    from telethon import TelegramClient, functions
    from telethon.sessions import StringSession
    requests=[]
    peer=types.PeerUser(321)
    other=types.User(321,first_name='Тест',access_hash=42)
    owner=types.User(90000,first_name='Я',access_hash=43,is_self=True)
    def incoming():
        return types.Message(id=7,date=AT,peer_id=peer,from_id=peer,message='Входящее')
    class OfflineClient(TelegramClient):
        async def __call__(self, request, *args, **kwargs):
            requests.append(type(request))
            if isinstance(request, functions.users.GetUsersRequest):
                return [owner]
            if isinstance(request, functions.messages.GetDialogsRequest):
                entry=types.Dialog(peer,7,0,0,1,0,0,0,types.PeerNotifySettings())
                return types.messages.Dialogs([entry],[incoming()],[],[other])
            if isinstance(request, functions.messages.GetHistoryRequest):
                assert request.peer.user_id==321
                return types.messages.Messages([incoming()],[],[],[other])
            raise AssertionError('Unexpected Telegram request')
    client=OfflineClient(StringSession(),12345,'0'*32,receive_updates=False)
    gateway=SimpleNamespace(client_for_account=AsyncMock(return_value=client))
    reader=dialogs.DialogReader()
    args=(gateway,dict(user_id='90000',credential=b'test-only'),1,'mock',0)
    inbox=await reader.read(*args,'inbox','')
    assert inbox['items'][0]['title']=='Тест' and inbox['items'][0]['unread']==1
    page=await reader.read(*args,'history',inbox['items'][0]['ref'])
    assert page['items'][0]['text']=='Входящее' and page['items'][0]['sender']=='Тест'
    assert requests==[functions.users.GetUsersRequest,functions.messages.GetDialogsRequest,
                      functions.messages.GetHistoryRequest]
    assert not client.is_connected()
