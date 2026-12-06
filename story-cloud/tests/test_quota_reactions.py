import json
import sqlite3

import pytest
from telethon import errors

from app.db import DB, now
from app.policy import VIEW_LIMIT_24H, ALTERNATING_REACTIONS
from app.telegram import TelegramGateway
from test_app import setup, account, login, tick
from test_zavod_features import target


def history(db, confirmed, uncertain, stamp=None):
    stamp=now()-100 if stamp is None else stamp
    with db.connect() as c:
        c.executemany('INSERT INTO views VALUES(?,?,?,?)',
                      [('90000','confirmed',i,stamp) for i in range(confirmed)])
        c.executemany('INSERT INTO view_attempts VALUES(?,?,?,?)',
                      [('90000','unknown',i,stamp) for i in range(uncertain)])


@pytest.mark.parametrize('confirmed,uncertain',[(111,89),(52,148)])
def test_screenshot_totals_explain_account_budget_and_expose_remaining(setup,confirmed,uncertain):
    client,db,_,_,config=setup
    account(db,config);login(client);history(db,confirmed,uncertain)
    # Another account and an already-confirmed intent must not inflate this one.
    db.execute('INSERT INTO views VALUES(?,?,?,?)',('other-account','other',1,now()))
    db.execute('INSERT INTO view_attempts VALUES(?,?,?,?)',('90000','confirmed',0,now()))
    state=client.get('/api/state').json()
    assert state['stats']['views_24h']==confirmed
    assert state['view_limit_24h']==777 and state['reaction_policy_version']==2
    budget=state['view_budget']
    assert budget['confirmed']==confirmed and budget['unconfirmed']==uncertain
    assert budget['used']==200 and budget['remaining']==577
    assert budget['limit']==777 and budget['scope']=='account'
    assert budget['next_available_at']==0
    assert 'account_id' not in budget


@pytest.mark.asyncio
async def test_old_200_wait_reprices_without_dropping_unknowns_or_bypassing_floodwait(setup):
    _,db,gateway,worker,config=setup
    account(db,config);target(db,gateway);history(db,111,89)
    jid=db.create_job('view',{'user_ids':['11111'],'position':0,'delay':5})
    db.update_job(jid,status='waiting',pause_reason='daily_limit',next_run=now()+6000)
    db.execute("INSERT INTO runtime VALUES('telegram_wait_until',?)",(now()+90,))
    db.resume_automatic()
    assert db.job(jid)['status']=='queued' and db.job(jid)['next_run']<=now()
    assert db.one('SELECT COUNT(*) n FROM view_attempts')['n']==89
    assert db.claim() is None and gateway.calls==[]
    db.execute("DELETE FROM runtime WHERE key='telegram_wait_until'")
    await tick(db,worker)
    assert db.job(jid)['viewed']==1 and db.view_budget()['used']==201


def test_manual_pause_wins_during_new_budget_repricing(setup,monkeypatch):
    _,db,_,_,config=setup;account(db,config)
    jid=db.create_job('masslook',{'phase':'view','user_ids':[]})
    db.update_job(jid,status='waiting',pause_reason='daily_limit',next_run=now()+100)
    real=db.view_budget
    def budget(account_id):
        result=real(account_id)
        db.update_job(jid,status='paused',pause_reason='manual',message='Ручная пауза')
        return result
    monkeypatch.setattr(db,'view_budget',budget)
    db.resume_automatic()
    assert db.job(jid)['status']=='paused' and db.job(jid)['pause_reason']=='manual'


@pytest.mark.asyncio
async def test_777_limit_includes_unknowns_and_reports_actual_account_totals(setup):
    _,db,gateway,worker,config=setup
    account(db,config);target(db,gateway);history(db,111,666)
    jid=db.create_job('view',{'user_ids':['11111'],'position':0,'delay':5})
    await tick(db,worker)
    job=db.job(jid)
    assert job['status']=='waiting' and job['pause_reason']=='daily_limit'
    assert '777/777' in job['message'] and '111' in job['message'] and '666' in job['message']
    assert db.view_budget()['remaining']==0 and gateway.calls==[]
    assert db.claim() is None


@pytest.mark.asyncio
async def test_last_budget_place_does_not_send_three_story_intents(setup):
    _,db,gateway,worker,config=setup
    account(db,config);target(db,gateway);history(db,111,665)
    async def stories(person):return [{'id':i,'expires':now()+3600} for i in (7,8,9)]
    gateway.stories=stories
    jid=db.create_job('view',{'user_ids':['11111'],'position':0,'delay':5})
    await tick(db,worker)
    assert gateway.calls==[('11111',[7])]
    assert db.view_budget()['used']==777 and db.job(jid)['viewed']==1


def test_rolling_deadline_expires_enough_places_and_ignores_old_history(setup,monkeypatch):
    _,db,_,_,config=setup;account(db,config)
    stamp=now();monkeypatch.setattr('app.db.now',lambda:stamp)
    with db.connect() as c:
        c.executemany('INSERT INTO views VALUES(?,?,?,?)',
                      [('90000','author',i,stamp-5000+i) for i in range(780)])
        c.execute('INSERT INTO view_attempts VALUES(?,?,?,?)',('90000','expired',1,stamp-86400))
    budget=db.view_budget()
    assert budget['used']==780 and budget['next_available_at']==stamp-5000+3+86401
    monkeypatch.setattr('app.db.now',lambda:budget['next_available_at']-2)
    assert db.view_budget()['remaining']==0
    monkeypatch.setattr('app.db.now',lambda:budget['next_available_at'])
    assert db.view_budget()['used']<=776 and db.view_budget()['remaining']>=1


@pytest.mark.asyncio
@pytest.mark.parametrize('premium',[True,False])
async def test_even_authors_rotate_and_nonpremium_odd_authors_always_react(setup,premium):
    _,db,gateway,worker,config=setup;account(db,config)
    ids=[str(11000+i) for i in range(1,9)]
    for uid in ids:target(db,gateway,int(uid))
    async def stories(person):return [{'id':7,'expires':now()+3600}]
    async def status(person):return premium
    sent=[]
    async def react(person,story_id,emoji='👍'):sent.append((person['user_id'],emoji))
    gateway.stories=stories;gateway.premium_for_person=status;gateway.react_story=react
    # Different jobs share one stable account sequence.
    jobs=[db.create_job('view',{'user_ids':[uid],'position':0,'delay':5,'auto_react':True}) for uid in ids]
    for _ in range(40):await tick(db,worker)
    expected=[]
    for i,uid in enumerate(ids,1):
        if i%2==0:expected.append((uid,ALTERNATING_REACTIONS[i//2-1]))
        elif not premium:expected.append((uid,'👍'))
    assert sent==expected
    assert all(db.job(j)['status']=='done' and db.job(j)['viewed']==1 for j in jobs)
    assert db.one("SELECT value FROM runtime WHERE key='reaction_author_sequence:90000'")['value']==8


@pytest.mark.asyncio
async def test_persisted_emoji_and_sequence_survive_restart_and_floodwait(setup,monkeypatch):
    _,db,gateway,worker,config=setup;account(db,config);target(db,gateway)
    db.execute('INSERT INTO runtime VALUES(?,1)',('reaction_author_sequence:90000',))
    async def status(person):return True
    sent=[]
    async def react(person,story_id,emoji='👍'):
        sent.append(emoji)
        if len(sent)==1:raise errors.FloodWaitError(None,capture=60)
    gateway.premium_for_person=status;gateway.react_story=react
    class Storage:
        ready=True
        restore_generation=0
        async def flush(self):
            task=db.one("SELECT * FROM reaction_tasks WHERE status='sending'")
            if task:assert task['emoji']=='❤️' and task['author_policy']=='alternating'
    worker.storage=Storage()
    jid=db.create_job('view',{'user_ids':['11111'],'position':0,'delay':5,'auto_react':True})
    await tick(db,worker);await tick(db,worker)
    assert db.job(jid)['status']=='waiting' and sent==['❤️']
    restored=DB(db.path);restored.recover();worker.db=restored
    stamp=now()+65
    monkeypatch.setattr('app.db.now',lambda:stamp);monkeypatch.setattr('app.worker.now',lambda:stamp)
    for _ in range(5):await tick(restored,worker)
    assert sent==['❤️','❤️'] and restored.job(jid)['reacted']==1
    assert restored.one("SELECT value FROM runtime WHERE key='reaction_author_sequence:90000'")['value']==2


def test_old_reaction_intent_migrates_with_its_original_nonpremium_rule(tmp_path):
    path=tmp_path/'old.sqlite3'
    with sqlite3.connect(path) as c:
        c.execute('''CREATE TABLE reaction_tasks(account_id TEXT,user_id TEXT,story_id INTEGER,
            job_id TEXT,status TEXT,expires INTEGER,message TEXT DEFAULT '',updated_at INTEGER,
            PRIMARY KEY(account_id,user_id,story_id))''')
        c.execute('INSERT INTO reaction_tasks VALUES(?,?,?,?,?,?,?,?)',('a','u',7,'j','pending',now()+100,'',now()))
    task=DB(path).one('SELECT * FROM reaction_tasks')
    assert task['emoji']=='👍' and task['author_policy']=='nonpremium'


@pytest.mark.asyncio
@pytest.mark.parametrize('emoji',ALTERNATING_REACTIONS)
async def test_gateway_sends_selected_ordinary_emoji_without_paid_fields(setup,emoji):
    _,db,fake,_,config=setup;account(db,config)
    gateway=TelegramGateway(db,config.cipher());requests=[]
    async def client(request):requests.append(request);return True
    async def client_for_account():return client
    gateway.client_for_account=client_for_account
    await gateway.react_story(fake.person(11111),7,emoji=emoji)
    assert requests[0].reaction.emoticon==emoji and not requests[0].add_to_recent
    assert bytes(requests[0])
