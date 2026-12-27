"""Account-wide waits use local ledgers and fake RPCs only."""
import pytest
from telethon import errors, functions

from app import account_safety, fleet_safety
from app.account_access import AccountAccessError, account_error
from app.accounts import AccountDB
from app.db import now
from app.reaction_limits import record_flood_wait, require_no_flood_wait
from app.telegram import TelegramGateway
from test_accounts import add_account
from test_app import setup, login


class Client:
    def __init__(self, failure):
        self.failure = failure
        self.sent = 0

    async def _call(self, sender, request):
        self.sent += 1
        if self.failure:
            raise self.failure
        return []


def test_wire_errors_are_classified_without_guessing_from_free_text():
    for msg in ('FLOOD_WAIT_301', 'FLOOD_PREMIUM_WAIT_301'):
        e = account_error(errors.RPCError(None, msg, 420))
        assert e.code == 'RATE_LIMIT' and e.retry_after == 301
    assert account_error(errors.RPCError(None, 'FLOOD_WAIT', 420)).code == 'ACCOUNT_CHECK_REQUIRED'
    assert account_error(errors.RPCError(None, 'PEER_FLOOD', 400)).code == 'SPAM_RESTRICTED'
    assert not account_error(ValueError('FLOOD_WAIT_5000')).retry_after
    assert not account_error(errors.RPCError(None, 'FLOOD_WAIT_70 secret', 420)).retry_after


@pytest.mark.asyncio
@pytest.mark.parametrize('kind', [errors.FloodWaitError, errors.FloodPremiumWaitError])
async def test_caught_wait_stops_all_requests_for_slot_and_survives_restart(setup, monkeypatch, kind):
    client, root, _, _, config = setup
    slot = client.app.state.hub.databases[30]
    add_account(slot, 90030)
    add_account(root, 90001)
    stamp = [now()]
    monkeypatch.setattr('app.db.now', lambda: stamp[0])
    monkeypatch.setattr(fleet_safety,'now',lambda: stamp[0])
    rpc = Client(kind(None, 175))
    gateway = TelegramGateway(slot, config.cipher())
    gateway.install_safety_hook(rpc)
    with pytest.raises(kind):
        await rpc._call(None, functions.stories.GetPeerMaxIDsRequest(id=[]))
    # Even if the caller ignores the exception, the next request must stay local.
    rpc.failure = None
    deadline = stamp[0] + 175
    stamp[0] += 5
    assert record_flood_wait(slot, 1) == deadline
    require_no_flood_wait(root)
    reopened = AccountDB(root.path, 30, schema_ready=True)
    with pytest.raises(AccountAccessError) as err:
        require_no_flood_wait(reopened)
    assert err.value.retry_after == 170
    with pytest.raises(AccountAccessError):
        await rpc._call(None, functions.help.GetAppConfigRequest(hash=0))
    assert rpc.sent == 1
    report = fleet_safety.report(root)
    assert [a['cooldown_until'] for a in report['accounts']] == [0, deadline]
    assert [(e['slot'],e['code'],e['operation']) for e in report['events']] == [(30,'FLOOD_WAIT','stories')]
    assert not report['held'] and fleet_safety.status(root)['attention'] == 1
    stamp[0] = deadline
    require_no_flood_wait(reopened)
    assert fleet_safety.status(root)['attention'] == 0
    assert rpc.sent == 1


@pytest.mark.asyncio
async def test_pause_between_claim_and_dispatch_survives_second_claim(setup):
    _,db,gateway,worker,_ = setup
    add_account(db,90001)
    jid=db.create_job('scan',{})
    assert db.claim()==jid
    requested=[]
    async def fail_if_called(*args):
        requested.append(True)
    worker.scan=fail_if_called
    limit=record_flood_wait(db,100)
    await worker.process(jid)
    job=db.job(jid)
    assert job['status']=='waiting' and job['pause_reason']=='flood_wait'
    assert job['next_run']>=limit and db.claim() is None
    assert not requested and not gateway.calls


@pytest.mark.asyncio
async def test_peer_flood_halts_activity_without_an_auto_resume_deadline(setup):
    client,db,_,_,config=setup
    slots=client.app.state.hub.databases
    for slot in (1,2,3):
        add_account(slots[slot], 90000+slot)
    record_flood_wait(slots[3],240)
    for slot in (1,2):
        local=slots[slot]
        jid=local.create_job('scan',{})
        rpc=Client(errors.PeerFloodError(None))
        TelegramGateway(local,config.cipher()).install_safety_hook(rpc)
        with pytest.raises(errors.PeerFloodError):
            await rpc._call(None, functions.stories.GetPeerMaxIDsRequest(id=[]))
        assert local.job(jid)['status']=='paused' and not local.claim()
        state=account_safety.public_state(local)
        assert state['code']=='SPAM_RESTRICTED' and 'PEER_FLOOD' in state['message']
        assert not state['reactions_enabled'] and not state['can_resume']
        assert fleet_safety.held(db)==(slot==2)
        with pytest.raises(AccountAccessError):
            await rpc._call(None, functions.stories.GetPeerMaxIDsRequest(id=[]))
        assert rpc.sent==1


def test_dashboard_attempts_use_rolling_windows_without_new_calls(setup):
    client,db,gw,_,_=setup
    add_account(db,90001)
    login(client)
    for i,age in enumerate((5,120,4100)):
        db.execute('INSERT INTO reaction_send_attempts VALUES(?,?,?,?,?,?)',
                   (str(i),'90001',str(i),1,'job',now()-age))
    row=client.get('/api/dashboard').json()['accounts'][0]
    assert row['reaction_pacing']['hour_used']==2 and row['reaction_pacing']['minute_used']==1
    assert row['reaction_budget']['used']==3
    assert not gw.calls
