import json
from types import SimpleNamespace

import pytest
from telethon import errors, functions, types

from app.account_access import AccountAccessError
from app.channel_posts import parse_post_link, parse_post_links, PostForwardUncertain
from app.channels import create_channel
from app.db import now
from app.telegram import TelegramGateway
from test_app import setup, login, account, tick
from test_profiles import panel, ProtocolClient
from test_zavod_features import ChannelGateway


@pytest.mark.parametrize('value', ['https://evil.test/a/1', 'https://t.me@evil.test/a/1',
    'https://u:p@t.me/source/1', 'http://t.me/source/1', 'file:///source/1',
    'https://t.me/source/0', 'https://t.me/source/2147483648', 'https://t.me/+invite',
    'https://t.me/source/1/2', 'https://t.me/source/%31'])
def test_post_links_reject_non_telegram_destinations_and_non_posts(value):
    with pytest.raises(AccountAccessError): parse_post_link(value)


def test_post_links_normalize_preview_private_links_deduplicate_and_bound():
    assert parse_post_link('t.me/s/My_Channel/12?utm_source=test').url == 'https://t.me/my_channel/12'
    private = parse_post_link('https://t.me/c/12345678/17?single')
    assert private.ref == '-10012345678' and private.message_id == 17 and private.single
    assert len(parse_post_links('t.me/s/My_Channel/12\nhttps://t.me/my_channel/12')) == 1
    with pytest.raises(AccountAccessError, match='20'):
        parse_post_links('\n'.join(f'https://t.me/source/{i}' for i in range(1, 22)))


def test_username_checks_never_change_or_reserve_a_profile(panel):
    client, app, protocol = panel
    result = client.post('/api/account/username/check', json={'username':'@available_name'})
    assert result.status_code == 200
    assert result.json()['username_check']['status'] == 'available'
    assert protocol.me.username == 'old_name'
    assert not any(isinstance(r, functions.account.UpdateUsernameRequest) for r in protocol.calls)
    protocol.calls.clear()
    assert client.post('/api/account/username/check', json={'username':'OLD_NAME'}).json()['username_check']['status'] == 'current'
    assert not any(isinstance(r, functions.account.CheckUsernameRequest) for r in protocol.calls)
    protocol.calls.clear()
    invalid = client.post('/api/account/username/check', json={'username':'invalid!'})
    assert invalid.json()['username_check']['status'] == 'invalid' and protocol.calls == []


@pytest.mark.parametrize('failure,status', [(errors.UsernameOccupiedError(None),'occupied'),
    (errors.UsernamePurchaseAvailableError(None),'purchase_required'),
    (errors.UsernameInvalidError(None),'invalid')])
def test_username_rpc_results_do_not_claim_unavailable_names_are_free(panel, monkeypatch, failure, status):
    client, app, protocol = panel
    original = ProtocolClient.__call__
    async def invoke(self, request):
        if isinstance(request, functions.account.CheckUsernameRequest): raise failure
        return await original(self, request)
    monkeypatch.setattr(ProtocolClient, '__call__', invoke)
    result = client.post('/api/account/username/check', json={'username':'new_name'})
    assert result.status_code == 200
    assert result.json()['username_check']['status'] == status
    assert result.json()['username_check']['available'] is False


def test_channel_check_uses_channel_rpc_and_enforces_account_scope_csrf_and_wait(panel, monkeypatch):
    client, app, protocol = panel
    original = ProtocolClient.__call__
    calls = []
    async def invoke(self, request):
        if isinstance(request, functions.channels.CheckUsernameRequest):
            calls.append(request)
            return True
        return await original(self, request)
    monkeypatch.setattr(ProtocolClient, '__call__', invoke)
    result = client.post('/api/account/username/check', json={'username':'my_channel','scope':'channel'})
    assert result.status_code == 200 and result.json()['username_check']['available']
    assert isinstance(calls[0].channel, types.InputChannelEmpty)
    assert not any(isinstance(r, functions.channels.CreateChannelRequest) for r in protocol.calls)
    assert client.post('/api/account/username/check', json={'username':'my_channel'}, headers={'X-Story-Account':'15'}).status_code == 409
    csrf = client.headers.pop('X-CSRF-Token')
    assert client.post('/api/account/username/check', json={'username':'new_name'}).status_code == 403
    client.headers['X-CSRF-Token'] = csrf
    app.state.db.execute("INSERT INTO runtime VALUES('telegram_wait_until',?)", (now()+60,))
    assert client.post('/api/account/username/check', json={'username':'new_name'}).status_code == 429


@pytest.mark.asyncio
async def test_creation_queues_posts_once_and_rejects_changed_retries_before_new_channel(setup):
    _, db, _, _, config = setup
    account(db, config)
    gateway = ChannelGateway(db)
    args = (db,gateway,None,'Канал','','test_channel',False,'post-channel-request')
    first = await create_channel(*args, 'https://t.me/source/1', True)
    second = await create_channel(*args, 'https://t.me/source/1', True)
    assert second['replayed'] and gateway.creates == 1
    assert first['posts_job_id'] == second['posts_job_id']
    job = db.job(first['posts_job_id'])
    assert job['kind'] == 'channel_posts' and job['payload']['hide_author']
    assert db.one("SELECT COUNT(*) n FROM jobs WHERE kind='channel_posts'")['n'] == 1
    with pytest.raises(AccountAccessError) as error:
        await create_channel(*args, 'https://t.me/source/2', True)
    assert error.value.code == 'REQUEST_CONFLICT' and gateway.creates == 1


@pytest.mark.asyncio
async def test_invalid_post_list_never_creates_a_channel(setup):
    _, db, _, _, config = setup
    account(db, config)
    gateway = ChannelGateway(db)
    with pytest.raises(AccountAccessError):
        await create_channel(db,gateway,None,'Канал','','test_channel',False,'bad-post-request-123','https://evil.test/post/1')
    assert gateway.creates == 0


def test_last_slot_can_queue_channel_posts_in_its_own_workspace(setup):
    client, root, _, _, config = setup
    hub=client.app.state.hub
    db=hub.databases[50]
    account(db, config)
    gateway=ChannelGateway(db)
    for name in ('check_channel_username','create_channel','channel_username','pin_channel'):
        setattr(hub.gateways[50], name, getattr(gateway, name))
    login(client)
    result=client.post('/api/account/channels',headers={'X-Story-Account':'50'},
                       json={'title':'Synthetic channel','username':'test_channel','pin':False,
                             'request_id':'high-slot-channel-request','post_links':'https://t.me/source/1'})
    assert result.status_code==200,result.text
    job=db.job(result.json()['posts_job_id'])
    assert job['kind']=='channel_posts' and db.claim()==job['id']
    assert root.all('SELECT * FROM jobs')==[]


def post_job(db, config, urls=None):
    account(db, config)
    db.execute('INSERT INTO channels VALUES(?,?,?,?,?)',
               ('70001','Канал','my_channel',config.cipher().encrypt(json.dumps({'id':70001,'hash':123}).encode()),now()))
    return db.create_job('channel_posts', {'channel_id':'70001','channel_title':'Канал',
        'post_links':urls or ['https://t.me/source/1'], 'hide_author':False,'position':0,'results':[]})


def forwarding(gateway, *, album=False, failure=None):
    calls = []
    async def prepare(link):
        mid = parse_post_link(link).message_id
        ids = [10,11] if album else [mid]
        return {'peer':'encrypted-test-peer', 'ids':ids, 'keys':[f'source:{i}' for i in ids]}
    async def forward(cid, plan, hide, ids):
        calls.append((cid,plan,hide,ids))
        if failure: raise failure
        return len(plan['ids'])
    gateway.prepare_channel_post, gateway.forward_channel_post = prepare, forward
    return calls


@pytest.mark.asyncio
async def test_posts_flush_intent_before_send_and_never_inflate_story_views(setup):
    client, db, gateway, worker, config = setup
    jid = post_job(db, config)
    calls = forwarding(gateway)
    flushed = []
    class Storage:
        ready = True
        restore_generation = 0
        async def flush(self):
            if db.job(jid)['payload'].get('sending'): flushed.append(True)
    worker.storage = Storage()
    original = gateway.forward_channel_post
    async def send(*args):
        assert flushed and db.job(jid)['payload']['sending']['random_ids']
        return await original(*args)
    gateway.forward_channel_post = send
    await tick(db, worker)
    assert db.job(jid)['status'] == 'done' and len(calls) == 1
    assert db.job(jid)['viewed'] == 0 and db.one('SELECT COUNT(*) n FROM views')['n'] == 0
    login(client)
    public = next(j for j in client.get('/api/state').json()['jobs'] if j['id'] == jid)
    assert public['published'] == 1 and public['published_messages'] == 1
    assert 'encrypted-test-peer' not in json.dumps(public) and 'random_ids' not in json.dumps(public)


@pytest.mark.asyncio
async def test_lost_forward_reply_pauses_and_resume_skips_without_a_second_send(setup):
    client, db, gateway, worker, config = setup
    jid = post_job(db, config, ['https://t.me/source/1','https://t.me/source/2'])
    calls = forwarding(gateway, failure=ConnectionError('synthetic missing reply'))
    await tick(db, worker)
    assert db.job(jid)['status'] == 'paused' and db.job(jid)['payload']['sending']
    login(client)
    assert client.post('/api/jobs/'+jid+'/control',json={'action':'resume'}).status_code == 200
    await tick(db, worker)
    assert len(calls) == 1 and db.job(jid)['unconfirmed'] == 1
    second = forwarding(gateway)
    await tick(db, worker)
    assert db.job(jid)['status'] == 'done' and len(second) == 1


@pytest.mark.asyncio
async def test_album_links_do_not_duplicate_the_same_messages(setup):
    _, db, gateway, worker, config = setup
    jid = post_job(db, config, ['https://t.me/source/10','https://t.me/source/11'])
    calls = forwarding(gateway, album=True)
    await tick(db, worker); await tick(db, worker)
    assert len(calls) == 1 and calls[0][1]['ids'] == [10,11]
    results = db.job(jid)['payload']['results']
    assert [r['status'] for r in results] == ['forwarded','skipped']


@pytest.mark.asyncio
async def test_protected_posts_are_skipped_and_flood_wait_preserves_the_intent_boundary(setup):
    _, db, gateway, worker, config = setup
    jid = post_job(db, config)
    calls = forwarding(gateway, failure=errors.FloodWaitError(None,capture=60))
    await tick(db, worker)
    job = db.job(jid)
    assert job['status'] == 'waiting' and job['next_run'] >= now()+59
    assert 'sending' not in job['payload'] and db.claim() is None
    db.execute("UPDATE runtime SET value=0 WHERE key='telegram_wait_until'")
    forwarding(gateway, failure=errors.ChatForwardsRestrictedError(None))
    await tick(db, worker)
    assert db.job(jid)['status'] == 'done'
    assert db.job(jid)['payload']['results'][0]['status'] == 'skipped'


@pytest.mark.asyncio
async def test_restart_with_a_durable_send_intent_is_paused_not_resent(setup):
    _, db, gateway, worker, config = setup
    jid = post_job(db, config)
    payload = db.job(jid)['payload']
    payload['sending'] = {'plan':{'keys':['source:1']},'random_ids':[42]}
    db.update_job(jid,status='running',payload=payload)
    db.recover()
    assert db.job(jid)['status'] == 'paused'
    assert db.job(jid)['payload']['sending']['random_ids'] == [42]


@pytest.mark.asyncio
@pytest.mark.parametrize('hide_author',[False, True])
async def test_forward_rpc_uses_explicit_author_mode_and_requires_acknowledgement(setup, hide_author):
    _, db, _, _, config = setup
    post_job(db, config)
    gateway = TelegramGateway(db, config.cipher())
    requests = []
    class Client:
        ack = True
        async def __call__(self, request):
            requests.append(request)
            return SimpleNamespace(updates=[types.UpdateMessageID(id=71,random_id=42)] if self.ack else [])
    protocol = Client()
    async def client(): return protocol
    gateway.client_for_account = client
    peer = config.cipher().encrypt(json.dumps({'kind':'channel','id':999,'hash':123}).encode()).hex()
    plan = {'ids':[11],'peer':peer,'keys':['source:11']}
    assert await gateway.forward_channel_post('70001',plan,hide_author,[42]) == 1
    request = requests[-1]
    assert isinstance(request,functions.messages.ForwardMessagesRequest)
    assert bool(request.drop_author) == hide_author and request.id == [11] and request.random_id == [42]
    assert bytes(request)
    protocol.ack = False
    with pytest.raises(PostForwardUncertain):
        await gateway.forward_channel_post('70001',plan,hide_author,[43])


@pytest.mark.asyncio
async def test_channel_username_negative_ack_is_never_cached_as_a_success(setup):
    _, db, _, _, config = setup
    post_job(db, config)
    gateway = TelegramGateway(db, config.cipher())
    class Client:
        async def __call__(self, request): return False
    async def client(): return Client()
    gateway.client_for_account = client
    with pytest.raises(AccountAccessError) as error:
        await gateway.channel_username('70001','different_channel')
    assert error.value.code == 'CHANNEL_USERNAME_NOT_CONFIRMED'
    assert db.one('SELECT username FROM channels WHERE id=?',('70001',))['username'] == 'my_channel'
