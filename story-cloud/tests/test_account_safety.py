import asyncio
import json
from types import SimpleNamespace

import pytest
from telethon import errors, functions, types

from app.account_access import AccountAccessError, frozen_error, account_error
from app.account_safety import (state,public_state,protect,check_recovery,set_watch,
    resume_recovered,effect_failed,effect_succeeded,require_active)
from app.db import DB,now
from app.snapshot import SnapshotError
from app.telegram import TelegramGateway
from test_app import setup,account,login,tick
from test_zavod_features import target


@pytest.mark.asyncio
async def test_explicit_reactions_off_avoids_target_premium_lookups_and_reactions(setup):
    client,db,gw,worker,config=setup;account(db,config,reactions=False);target(db,gw);login(client)
    async def forbidden(*args,**kwargs):raise AssertionError('No reaction-related Telegram calls')
    gw.premium_for_person=forbidden;gw.react_story=forbidden
    jid=db.create_job('view',{'user_ids':['11111'],'position':0,'delay':5,'auto_react':True})
    for _ in range(4):await tick(db,worker)
    assert db.job(jid)['viewed']==1 and db.job(jid)['reacted']==0
    assert not client.get('/api/state').json()['account_safety']['reactions_enabled']
    assert client.post('/api/account/safety/reactions',json={'enabled':True}).json()['safety']['reactions_enabled']


@pytest.mark.asyncio
@pytest.mark.parametrize('exc',[errors.FrozenMethodInvalidError(None),errors.PeerFloodError(None)])
async def test_real_restriction_stops_all_jobs_and_persists_across_restart(setup,exc):
    client,db,gw,worker,config=setup;account(db,config);target(db,gw);login(client)
    gw.fail=exc
    first=db.create_job('view',{'user_ids':['11111'],'position':0,'delay':5})
    second=db.create_job('scan',{'phase':'gather'},'source')
    await tick(db,worker)
    assert db.job(first)['status']=='paused' and db.job(second)['status']=='paused'
    assert state(db)['status'] in ('frozen','restricted')
    assert not state(db)['reactions_enabled']
    assert client.post('/api/jobs/'+first+'/control',json={'action':'resume'}).status_code==409
    db.execute("UPDATE jobs SET status='queued'")
    restored=DB(db.path);restored.recover()
    assert restored.claim() is None and gw.calls==[]
    assert client.post('/api/account/recovery/resume').status_code==400


@pytest.mark.asyncio
async def test_frozen_check_has_official_appeal_and_deletion_deadline_but_no_auto_unfreeze(setup,monkeypatch):
    _,db,gw,_,config=setup;account(db,config)
    clock=[now()];monkeypatch.setattr('app.account_safety.now',lambda:clock[0])
    calls=[]
    async def frozen():
        calls.append(True)
        raise frozen_error({'freeze_appeal_url':'https://t.me/SpamBot?start=appeal','freeze_until_date':clock[0]-1})
    gw.check_account_state=frozen
    set_watch(db,True)
    result=await check_recovery(db,gw,automatic=True)
    assert result['status']=='frozen' and result['delete_at']<clock[0]
    assert result['appeal_url'].startswith('https://t.me/SpamBot') and not result['can_resume']
    for _ in range(5):await check_recovery(db,gw,automatic=True)
    assert len(calls)==1
    clock[0]+=900;await check_recovery(db,gw,automatic=True);assert len(calls)==2
    clock[0]+=86401;await check_recovery(db,gw,automatic=True);assert len(calls)==2
    assert state(db)['status']=='frozen'


@pytest.mark.asyncio
async def test_success_requires_manual_resume_keeps_unknowns_manual_pauses_and_floodwait(setup):
    _,db,gw,_,config=setup;account(db,config)
    automatic=db.create_job('view',{'user_ids':[]})
    manual=db.create_job('view',{'user_ids':[]});db.update_job(manual,status='paused',pause_reason='manual')
    db.execute('INSERT INTO view_attempts VALUES(?,?,?,?)',('90000','11111',7,now()))
    protect(db,frozen_error())
    async def healthy():pass
    gw.check_account_state=healthy
    result=await check_recovery(db,gw)
    assert result['status']=='recovered' and db.claim() is None
    # A cached profile guard must not turn a successful status check back into a freeze.
    with pytest.raises(AccountAccessError) as caught:require_active(db)
    protect(db,caught.value)
    assert state(db)['status']=='recovered'
    deadline=now()+900;db.execute("INSERT INTO runtime VALUES('telegram_wait_until',?)",(deadline,))
    resume_recovered(db)
    assert db.job(automatic)['status']=='waiting' and db.job(automatic)['next_run']==deadline
    assert db.job(manual)['status']=='paused' and db.job(manual)['pause_reason']=='manual'
    assert db.claim() is None and not state(db)['reactions_enabled']
    assert db.one('SELECT COUNT(*) n FROM view_attempts')['n']==1


@pytest.mark.asyncio
async def test_floodwait_blocks_recovery_rpc_without_shortening_deadline(setup):
    _,db,gw,_,config=setup;account(db,config);protect(db,frozen_error())
    calls=[]
    async def slow():calls.append(True);raise errors.FloodWaitError(None,capture=1800)
    gw.check_account_state=slow;set_watch(db,True)
    await check_recovery(db,gw,automatic=True)
    deadline=db.one("SELECT value FROM runtime WHERE key='telegram_wait_until'")['value']
    assert deadline>=now()+1799
    assert state(db)['next_check']>=deadline
    await check_recovery(db,gw)
    assert len(calls)==1 and state(db)['status']=='frozen'


@pytest.mark.asyncio
async def test_newer_watch_change_and_storage_restore_win_over_late_status(setup):
    _,db,gw,_,config=setup;account(db,config);protect(db,frozen_error())
    async def changed():set_watch(db,False)
    gw.check_account_state=changed
    await check_recovery(db,gw)
    assert state(db)['status']=='frozen'
    db.execute('UPDATE account_safety SET checked_at=0')
    class Storage:
        ready=True
        restore_generation=0
        async def flush(self):pass
    storage=Storage()
    async def restored():storage.restore_generation+=1
    gw.check_account_state=restored
    with pytest.raises(SnapshotError):await check_recovery(db,gw,storage)
    assert state(db)['status']=='frozen'


@pytest.mark.asyncio
async def test_nonfreeze_spam_restriction_is_not_cleared_by_self_read_success(setup):
    _,db,gw,_,config=setup;account(db,config);protect(db,account_error(errors.PeerFloodError(None)))
    async def healthy():pass
    gw.check_account_state=healthy
    result=await check_recovery(db,gw)
    assert result['blocked'] and not result['can_resume']
    assert state(db)['code']=='SPAM_RESTRICTED'


def test_uncertain_reaction_streak_survives_successful_views_and_requires_review(setup):
    _,db,_,_,config=setup;account(db,config)
    jid=db.create_job('view',{'user_ids':[]})
    for _ in range(3):
        effect_failed(db,TimeoutError('do not expose synthetic-private-bytes'),kind='reaction')
        effect_succeeded(db,kind='view')
    assert state(db)['code']=='ACTION_UNCERTAIN'
    assert db.job(jid)['status']=='paused' and db.claim() is None
    assert 'synthetic-private' not in json.dumps(public_state(db))


@pytest.mark.asyncio
async def test_recovery_gateway_only_reads_self_and_appconfig(setup):
    _,db,fake,_,config=setup;account(db,config)
    gw=TelegramGateway(db,config.cipher());requests=[]
    async def client(request):
        requests.append(request)
        if isinstance(request,functions.users.GetUsersRequest):return [types.User(id=90000,first_name='Synthetic')]
        if isinstance(request,functions.help.GetAppConfigRequest):return SimpleNamespace(config=types.JsonObject([]))
        raise AssertionError('Recovery must not send messages or effects')
    async def connection(**kwargs):assert kwargs=={'for_recovery':True};return client
    gw.client_for_account=connection
    await gw.check_account_state()
    assert len(requests)==2


def test_recovery_routes_require_login_csrf_and_existing_account(setup):
    client,db,_,_,config=setup
    assert client.post('/api/account/recovery/check').status_code==401
    login(client);account(db,config)
    csrf=client.headers.pop('X-CSRF-Token')
    assert client.post('/api/account/recovery/watch',json={'enabled':True}).status_code==403
    client.headers['X-CSRF-Token']=csrf
    before=public_state(db)
    assert client.post('/api/account/recovery/watch',headers={'X-Story-Account':'2'},json={'enabled':True}).status_code==400
    assert public_state(db)==before


def test_legacy_account_pause_backfills_guard_without_changing_credential(setup):
    _,db,_,_,config=setup;account(db,config)
    credential=db.account()['credential'];db.execute('DELETE FROM account_safety')
    jid=db.create_job('view',{'user_ids':[]});db.update_job(jid,status='paused',pause_reason='account')
    restored=DB(db.path);restored.recover()
    assert state(restored)['code']=='ACCOUNT_CHECK_REQUIRED'
    assert restored.account()['credential']==credential and restored.claim() is None


@pytest.mark.asyncio
async def test_rpc_hook_stops_followup_calls_even_if_a_helper_swallowed_the_freeze(setup):
    _,db,_,_,config=setup;account(db,config)
    gw=TelegramGateway(db,config.cipher());calls=[]
    class Client:
        async def _call(self,sender,request,*args,**kwargs):
            calls.append(request)
            if isinstance(request,functions.help.GetAppConfigRequest):return object()
            raise errors.FrozenMethodInvalidError(None)
    client=Client();gw.install_safety_hook(client);gw.install_safety_hook(client)
    request=functions.stories.ReadStoriesRequest(types.InputPeerUser(11111,42),7)
    try:await client._call(None,request)
    except errors.FrozenMethodInvalidError:pass
    assert state(db)['status']=='frozen'
    with pytest.raises(AccountAccessError):await client._call(None,request)
    assert len(calls)==1
    gw._checking_recovery=True
    await client._call(None,functions.help.GetAppConfigRequest(hash=0))
    with pytest.raises(AccountAccessError):await client._call(None,request)
    assert len(calls)==2


def test_safety_is_isolated_even_with_identical_synthetic_account_ids(setup):
    from app.accounts import AccountDB
    _,first,_,_,config=setup;account(first,config)
    second=AccountDB(first.path,2);account(second,config)
    first_job=first.create_job('view',{'user_ids':[]})
    second_job=second.create_job('view',{'user_ids':[]})
    protect(first,frozen_error())
    assert state(first)['status']=='frozen' and first.job(first_job)['status']=='paused'
    assert state(second)['status']=='active' and second.claim()==second_job
    second.execute('DELETE FROM account_safety')
    assert state(first)['status']=='frozen'


@pytest.mark.asyncio
async def test_safety_hook_preserves_real_telethon_no_updates_wire_and_decoder(setup):
    from test_telegram_rpc import create_cloud_client,StringSession,read_request,vector
    from telethon.extensions import BinaryReader
    _,db,_,_,config=setup;account(db,config)
    client=create_cloud_client(StringSession(),12345,'0'*32,receive_updates=False)
    gateway=TelegramGateway(db,config.cipher());gateway.install_safety_hook(client)
    sent=[]
    class Sender:
        def send(self,request,ordered=False):
            sent.append(request)
            future=asyncio.get_running_loop().create_future()
            future.set_result(request.read_result(BinaryReader(vector([7]))))
            return future
    query=read_request()
    assert await client._call(Sender(),query)==[7]
    assert bytes(sent[0])==bytes(functions.InvokeWithoutUpdatesRequest(query))
    assert client._no_updates and not client.is_connected()
