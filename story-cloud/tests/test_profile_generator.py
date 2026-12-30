import asyncio
import json
import re
from types import SimpleNamespace
from uuid import uuid4

import pytest
from telethon import functions, types

from app import profile_generator as generator
from app.account_access import AccountAccessError
from app.account_safety import protect
from app.db import now
from app.snapshot import SnapshotError
from app.telegram import PROFILE_GUARD
from test_app import account
from test_profiles import panel, ProtocolClient


def create(client, key=None):
    return client.post('/api/account/profile/generate',json={'request_id':key or str(uuid4())})


def effects(protocol):
    return [c for c in protocol.calls if isinstance(c,(functions.account.UpdateProfileRequest,
            functions.account.UpdateUsernameRequest,functions.photos.UploadProfilePhotoRequest))]


def test_one_click_changes_four_fields_removes_link_and_replays_without_writes(panel):
    client,app,protocol=panel;protocol.about='Мой канал https://t.me/synthetic_channel'
    key=str(uuid4());response=create(client,key)
    assert response.status_code==200,response.text
    result=response.json()['generation'];plan=result['plan']
    assert result['status']=='done' and all(s['status']=='done' for s in result['steps'].values())
    assert protocol.me.first_name==plan['first_name'] and protocol.me.last_name in generator.SURNAMES
    assert re.fullmatch(r'[a-z]+_[0-9a-f]{8}',protocol.me.username)
    assert protocol.about in generator.BIOS and len(protocol.about)<=70
    assert 'ИИ' not in protocol.about and protocol.me.last_name in generator.SURNAMES
    base,emoji=protocol.me.first_name.rsplit(' ',1)
    assert base in {name for name,_ in generator.NAMES} and emoji in generator.EMOJIS
    assert re.fullmatch(r'anime1_[01][0-9a-f]{31}',plan['avatar'])
    assert len(effects(protocol))==4 and protocol.upload[:2]==b'\xff\xd8'
    repeated=create(client,key).json()['generation'];assert repeated['replayed'] and repeated['plan']==plan
    assert len(effects(protocol))==4
    state=client.get('/api/state').json()
    assert state['profile_generator_version']==2 and state['profile_generation']['id']==key
    assert 'credential' not in json.dumps(result) and 'secret-session' not in json.dumps(result)


def test_unavailable_usernames_stop_after_three_reads_and_preserve_old_username(panel):
    client,_,protocol=panel;protocol.username_available=False
    result=create(client).json()['generation']
    assert result['status']=='partial' and result['steps']['username']['status']=='skipped'
    assert protocol.me.username=='old_name'
    assert sum(isinstance(c,functions.account.CheckUsernameRequest) for c in protocol.calls)==3
    assert not any(isinstance(c,functions.account.UpdateUsernameRequest) for c in protocol.calls)
    assert result['steps']['photo']['status']=='done'


def test_photo_timeout_preserves_prior_results_and_never_reuploads_on_replay(panel,monkeypatch):
    client,_,protocol=panel;original=ProtocolClient.__call__
    async def fail_photo(self,request):
        if isinstance(request,functions.photos.UploadProfilePhotoRequest):
            self.calls.append(request);raise TimeoutError('Synthetic lost ACK')
        return await original(self,request)
    monkeypatch.setattr(ProtocolClient,'__call__',fail_photo)
    key=str(uuid4());result=create(client,key).json()['generation']
    assert result['status']=='uncertain' and result['steps']['photo']['status']=='uncertain'
    assert all(result['steps'][field]['status']=='done' for field in ('about','name','username'))
    count=len(protocol.calls);create(client,key);assert len(protocol.calls)==count


def test_rejected_description_stops_the_remaining_profile_changes(panel,monkeypatch):
    client,app,protocol=panel
    async def fail(*args,**kwargs):raise AccountAccessError('ABOUT_TOO_LONG','Synthetic rejected bio')
    monkeypatch.setattr(app.state.gateway,'change_about',fail)
    result=create(client).json()['generation']
    assert result['status']=='partial' and result['steps']['about']['status']=='failed'
    assert all(result['steps'][field]['status']=='skipped' for field in ('name','username','photo'))
    assert not effects(protocol)


def test_frozen_account_stops_remaining_fields_and_retains_account_pause(panel,monkeypatch):
    client,app,protocol=panel
    async def frozen(*args):raise AccountAccessError('ACCOUNT_FROZEN','Synthetic restriction')
    monkeypatch.setattr(app.state.gateway,'change_name',frozen)
    result=create(client).json()['generation']
    assert result['steps']['about']['status']=='done' and result['steps']['name']['status']=='failed'
    assert result['steps']['photo']['status']=='skipped' and len(effects(protocol))==1
    assert client.get('/api/state').json()['account_safety']['blocked']


@pytest.mark.asyncio
async def test_each_effect_waits_for_durable_intent_and_commits_ack_before_next(panel,monkeypatch):
    client,app,_=panel;db=app.state.db;persisted=[]
    class Store:
        ready=True;restore_generation=1
        async def flush(self):
            row=db.one('SELECT payload FROM profile_generations ORDER BY rowid DESC LIMIT 1')
            persisted.append(json.loads(row['payload']) if row else None)
    for field,method in [('about','change_about'),('name','change_name'),('username','change_username'),('photo','change_avatar')]:
        original=getattr(app.state.gateway,method)
        async def checked(*args,field=field,original=original,**kwargs):
            assert persisted[-1]['steps'][field]['status']=='sending'
            for earlier in generator.FIELDS[:generator.FIELDS.index(field)]:assert persisted[-1]['steps'][earlier]['status']=='done'
            return await original(*args,**kwargs)
        monkeypatch.setattr(app.state.gateway,method,checked)
    result=await generator.generate(db,app.state.gateway,Store(),str(uuid4()))
    assert result['status']=='done' and persisted[-1]['steps']['photo']['status']=='done'


@pytest.mark.asyncio
async def test_checkpoint_flush_failure_blocks_all_profile_mutations(panel):
    _,app,protocol=panel;db=app.state.db
    class Store:
        ready=True;restore_generation=1
        async def flush(self):
            row=db.one('SELECT payload FROM profile_generations LIMIT 1')
            if row and json.loads(row['payload'])['steps']['about']['status'] in ('sending','uncertain'):
                raise SnapshotError('Synthetic durable storage unavailable')
    with pytest.raises(SnapshotError):await generator.generate(db,app.state.gateway,Store(),str(uuid4()))
    assert not effects(protocol)


def test_inflight_checkpoint_is_reported_unknown_and_never_replayed(panel):
    client,app,protocol=panel;key=str(uuid4());plan=generator.plan_for({})
    payload={'plan':plan,'steps':{f:{'status':'sending' if f=='about' else 'pending'} for f in generator.FIELDS}}
    app.state.db.execute('INSERT INTO profile_generations(id,account_id,payload,status,created_at,updated_at) VALUES(?,?,?,?,?,?)',
                         (key,'90000',json.dumps(payload),'applying',now(),now()))
    result=create(client,key).json()['generation']
    assert result['status']=='uncertain' and result['steps']['about']['status']=='uncertain'
    assert not protocol.calls


def test_cooldown_does_not_rewrite_profile_and_new_generation_can_pick_another_portrait(panel,monkeypatch):
    client,_,protocol=panel;first=create(client).json()['generation'];count=len(effects(protocol))
    blocked=create(client);assert blocked.status_code==400 and blocked.json()['code']=='GENERATION_COOLDOWN'
    assert len(effects(protocol))==count
    monkeypatch.setattr(generator,'now',lambda:first['created_at']+601)
    second=create(client).json()['generation'];assert second['status']=='done'
    assert second['plan']['avatar']!=first['plan']['avatar']


def test_slot_thirty_generation_cannot_read_or_change_slot_one(panel):
    client,app,first=panel;db=app.state.hub.databases[30]
    account(db,SimpleNamespace(cipher=lambda:app.state.gateway.cipher));db.execute("UPDATE account SET user_id='90030'")
    second=ProtocolClient();second.me=types.User(90030,is_self=True,first_name='Second',username='second_owner')
    app.state.hub.gateways[30].client=second
    client.headers['X-Story-Account']='30';key=str(uuid4());result=create(client,key).json()['generation']
    assert result['status']=='done' and len(effects(second))==4 and not first.calls
    url=result['avatar_url'];assert client.get(url).status_code==200
    client.headers.pop('X-Story-Account')
    assert client.get(url+'?account=30').status_code==200
    assert client.get(url+'?account=1').status_code==404
    client.headers['X-Story-Account']='1';assert client.get('/api/account/profile/generate/'+key).status_code==404
    assert client.get('/api/state').json()['profile_generation'] is None


def test_avatar_auth_etag_csrf_and_disconnect_cleanup(panel):
    client,app,protocol=panel;key=str(uuid4());result=create(client,key).json()['generation']
    url=result['avatar_url'];photo=client.get(url)
    assert photo.status_code==200 and photo.content[:2]==b'\xff\xd8'
    assert client.get(url,headers={'If-None-Match':photo.headers['ETag']}).status_code==304
    assert client.get('/api/account/profile/generator/avatar/invalid').status_code==404
    token=client.headers.pop('X-CSRF-Token');assert create(client).status_code==403
    client.headers['X-CSRF-Token']=token
    assert client.delete('/api/account').status_code==200
    assert app.state.db.one('SELECT COUNT(*) n FROM profile_generations')['n']==0
    client.cookies.clear();assert client.get(url).status_code==401


def test_bio_has_no_quotes_or_links_even_with_an_existing_link_or_channel():
    for phrase in generator.BIOS:
        assert re.fullmatch(r'[А-Яа-яЁё ,.!—-]+', phrase)
        assert not re.search(r'[«»"@/:·]|\w\.\w', phrase)
    for profile in ({'about':'https://example.test/'+('x'*65)}, {'about':'«Елена» · t.me/id12345678'},
                    {'about':'@synthetic'}, {'personal_channel_username':'another_channel'},
                    {'personal_channel':{'username':'synthetic_channel'}}):
        assert generator.plan_for(profile)['about'] in generator.BIOS


def test_all_anime_tiles_are_distinct_square_photos_with_stable_preview():
    import io
    from PIL import Image
    ids = [f'anime1_{i:02x}'+ '0'*30 for i in range(32)]
    images = [generator.avatar(identifier) for identifier in ids]
    assert len({photo for photo,_ in images}) == len(ids)
    assert generator.avatar(ids[0]) == images[0]
    for photo, preview in images:
        with Image.open(io.BytesIO(photo)) as picture:
            assert picture.width == picture.height >= 256 and picture.format == 'JPEG'
        with Image.open(io.BytesIO(preview)) as picture:
            assert picture.size == (256, 256)
    for value in ('anime1_20'+'0'*30, 'anime1_../', 'anime1_'+'0'*31):
        with pytest.raises(AccountAccessError):
            generator.avatar(value)


@pytest.mark.asyncio
async def test_restored_checkpoint_is_not_updated_by_the_old_generation(panel):
    _,app,protocol=panel;db=app.state.db
    class Store:
        ready=True;restore_generation=1
        async def flush(self):
            row=db.one('SELECT payload FROM profile_generations LIMIT 1')
            if row and json.loads(row['payload'])['steps']['about']['status']=='sending':self.restore_generation=2
    with pytest.raises(SnapshotError):await generator.generate(db,app.state.gateway,Store(),str(uuid4()))
    assert not effects(protocol)
    saved=json.loads(db.one('SELECT payload FROM profile_generations')['payload'])
    assert saved['steps']['about']['status']=='sending'


def test_profile_read_fetches_full_info_once_and_generator_does_not_reread_after_writes(panel):
    client,_,protocol=panel
    assert client.get('/api/account/profile').status_code==200
    assert sum(isinstance(c,functions.users.GetFullUserRequest) for c in protocol.calls)==1
    protocol.calls.clear();assert create(client).json()['generation']['status']=='done'
    assert sum(isinstance(c,functions.users.GetFullUserRequest) for c in protocol.calls)==1


def test_missing_bio_ack_is_uncertain_and_does_not_trigger_the_remaining_fields(panel,monkeypatch):
    client,_,protocol=panel;original=ProtocolClient.__call__
    async def missing_ack(self,request):
        if isinstance(request,functions.account.UpdateProfileRequest) and request.about is not None:
            self.calls.append(request);self.about=request.about;return None
        return await original(self,request)
    monkeypatch.setattr(ProtocolClient,'__call__',missing_ack)
    key=str(uuid4());result=create(client,key).json()['generation']
    assert result['status']=='uncertain' and result['steps']['about']['status']=='uncertain'
    assert all(result['steps'][f]['status']=='skipped' for f in ('name','username','photo'))
    assert len(effects(protocol))==1 and protocol.about in generator.BIOS
    create(client,key);assert len(effects(protocol))==1


@pytest.mark.asyncio
async def test_restore_during_profile_ack_cannot_write_into_the_new_snapshot(panel,monkeypatch):
    _,app,protocol=panel;db=app.state.db
    class Store:
        ready=True;restore_generation=1
        async def flush(self):pass
    store=Store();original=ProtocolClient.__call__;writes=[]
    db.on_change=lambda:writes.append(store.restore_generation)
    async def restored(self,request):
        result=await original(self,request)
        if isinstance(request,functions.account.UpdateProfileRequest):store.restore_generation=2
        return result
    monkeypatch.setattr(ProtocolClient,'__call__',restored)
    with pytest.raises(SnapshotError):await generator.generate(db,app.state.gateway,store,str(uuid4()))
    assert 2 not in writes and protocol.about in generator.BIOS
    assert db.public_account()['about']=='' and len(effects(protocol))==1
    assert PROFILE_GUARD.get() is None


@pytest.mark.asyncio
async def test_profile_transport_guard_stops_rpc_before_sending_and_is_context_local(panel):
    _,app,_=panel;calls=[]
    class Client:
        async def _call(self,*args,**kwargs):calls.append(True);return True
    client=Client();app.state.gateway.install_safety_hook(client)
    def stopped():raise SnapshotError('Synthetic lost generation')
    token=PROFILE_GUARD.set(stopped)
    try:
        with pytest.raises(SnapshotError):await client._call(None,functions.account.UpdateProfileRequest(about='test'))
    finally:PROFILE_GUARD.reset(token)
    assert not calls
    assert await client._call(None,functions.account.UpdateProfileRequest(about='test')) is True


def test_restriction_after_positive_name_ack_preserves_confirmation_and_stops_next_field(panel,monkeypatch):
    client,app,protocol=panel;original=ProtocolClient.__call__
    async def restricted_after_ack(self,request):
        result=await original(self,request)
        if isinstance(request,functions.account.UpdateProfileRequest) and request.first_name is not None:
            protect(app.state.db,AccountAccessError('ACCOUNT_FROZEN','Synthetic restriction after ACK'))
        return result
    monkeypatch.setattr(ProtocolClient,'__call__',restricted_after_ack)
    result=create(client).json()['generation']
    assert result['status']=='partial' and result['steps']['name']['status']=='done'
    assert result['steps']['about']['status']=='done' and len(effects(protocol))==2
    assert result['steps']['photo']['status']=='skipped'


def test_new_plans_use_distinct_receipts_and_plain_bios():
    plans=[generator.plan_for({}) for _ in range(40)]
    assert len({plan['avatar'] for plan in plans})==40
    assert all(re.fullmatch(r'anime1_[01][0-9a-f]{31}',p['avatar']) for p in plans)
    assert all(p['about'] in generator.BIOS and 'ИИ' not in p['about'] and 'персонаж' not in p['about'] for p in plans)
    assert all(p['last_name'] in generator.SURNAMES and len(p['last_name'])<=64 for p in plans)
    assert all(p['first_name'].rsplit(' ',1)[0] in {name for name,_ in generator.NAMES} and p['first_name'].rsplit(' ',1)[1] in generator.EMOJIS for p in plans)
    assert all('виртуальн' not in (p['first_name']+' '+p['last_name']+' '+p['about']).lower() for p in plans)


def test_drawing_is_stable_for_retry_and_distinct_across_a_broad_selection():
    import hashlib
    import io
    from PIL import Image
    identifiers=['draw1_'+format(i,'032x') for i in range(24)]
    photos=[generator.avatar(value) for value in identifiers]
    assert len({hashlib.sha256(photo).digest() for photo,_ in photos})==len(identifiers)
    assert generator.avatar(identifiers[0])==photos[0]
    for photo,thumb in (photos[0],photos[-1]):
        with Image.open(io.BytesIO(photo)) as picture:assert picture.format=='JPEG' and picture.size==(1024,1024)
        with Image.open(io.BytesIO(thumb)) as picture:assert picture.format=='JPEG' and picture.size==(256,256)
    assert generator.avatar.cache_info().currsize<=16


@pytest.mark.parametrize('identifier',['ai01','draw1_short','draw1_'+'A'*32,'draw1_'+'0'*33,'../image','draw1_'+'0'*10000])
def test_invalid_drawing_identifier_is_rejected_before_canvas_allocation(identifier,monkeypatch):
    from app import illustrated_avatar
    def allocate(*args,**kwargs):raise AssertionError('No canvas for an invalid identifier')
    monkeypatch.setattr(illustrated_avatar.Image,'new',allocate)
    with pytest.raises(AccountAccessError) as error:generator.avatar(identifier)
    assert error.value.code=='AVATAR_NOT_FOUND'


def test_valid_but_unowned_seed_is_not_rendered_by_the_preview_endpoint(panel,monkeypatch):
    client,_,_=panel
    import app.main as main
    def unexpected(*args):raise AssertionError('No render without an owned generation')
    monkeypatch.setattr(main,'generated_avatar',unexpected)
    assert client.get('/api/account/profile/generator/avatar/draw1_'+'0'*32).status_code==404


def test_rejected_character_name_prevents_uploading_its_portrait(panel,monkeypatch):
    client,app,protocol=panel
    async def rejected(*args):raise AccountAccessError('FIRSTNAME_INVALID','Synthetic rejected name')
    monkeypatch.setattr(app.state.gateway,'change_name',rejected)
    key=str(uuid4());result=create(client,key).json()['generation']
    assert result['status']=='partial' and result['steps']['name']['status']=='failed'
    assert result['steps']['about']['status']=='done'
    assert result['steps']['photo']['status']=='skipped' and result['steps']['username']['status']=='skipped'
    assert len(effects(protocol))==1
    create(client,key);assert len(effects(protocol))==1


def test_name_ack_with_a_different_name_stops_before_the_portrait(panel,monkeypatch):
    client,app,protocol=panel
    async def no_marker(*args):return {'first_name':'Synthetic','last_name':'Old name'}
    monkeypatch.setattr(app.state.gateway,'change_name',no_marker)
    result=create(client).json()['generation']
    assert result['status']=='uncertain' and result['steps']['name']['status']=='uncertain'
    assert result['steps']['photo']['status']=='skipped' and len(effects(protocol))==1


def test_russian_names_and_smileys_may_repeat_without_blocking_a_new_plan(monkeypatch):
    monkeypatch.setattr(generator.secrets,'choice',lambda values:values[0])
    first=generator.plan_for({})
    second=generator.plan_for({}, {'plan':first})
    assert first['first_name']==second['first_name']=='Алина ✊'
    assert first['last_name']=='Чек био' and second['last_name']=='Смотри закреп'
    assert first['avatar'][:9]!=second['avatar'][:9]


def test_name_ack_must_confirm_the_emoji_as_well_as_the_call_to_action(panel,monkeypatch):
    client,app,protocol=panel
    async def missing_emoji(first,last):return {'first_name':first.rsplit(' ',1)[0],'last_name':last}
    monkeypatch.setattr(app.state.gateway,'change_name',missing_emoji)
    result=create(client).json()['generation']
    assert result['status']=='uncertain' and result['steps']['name']['status']=='uncertain'
    assert result['steps']['photo']['status']=='skipped' and len(effects(protocol))==1


def test_surnames_are_varied_valid_and_avoid_previous_and_other_connected_accounts():
    choices=generator.SURNAMES
    assert len(choices)>=80 and len(set(choices))==len(choices)
    assert all(0<len(value)<=64 for value in choices)
    used=set(choices[:-3])
    profile={'last_name':choices[-3]};previous={'plan':{'last_name':choices[-2]}}
    assert generator.plan_for(profile,previous,used)['last_name']==choices[-1]
    assert generator.plan_for(profile,previous,set(choices))['last_name'] not in {choices[-3],choices[-2]}
