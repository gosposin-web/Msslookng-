"""One selected account, four explicit fields, durable per-field outcomes.

Legacy drawings stay available for old receipts. A generation is never
silently replayed after an uncertain write or a lost checkpoint generation.
"""
import asyncio
import io
import json
import re
import secrets
from functools import lru_cache
from pathlib import Path

from PIL import Image

from .account_access import AccountAccessError, account_error
from .account_safety import require_active, protect
from .avatar import prepare_avatar
from .db import now
from .illustrated_avatar import render as draw_avatar
from .reaction_limits import record_flood_wait
from .snapshot import SnapshotError
from .progress import mark_stage
from .telegram import PROFILE_GUARD

COOLDOWN = 600
FIELDS = ('about', 'name', 'username', 'photo')
NAMES = (('Алина', 'alina'), ('Анна', 'anna'), ('Мария', 'maria'), ('Ева', 'eva'),
         ('София', 'sofia'), ('Дарья', 'daria'), ('Виктория', 'vika'), ('Полина', 'polina'),
         ('Алиса', 'alisa'), ('Кира', 'kira'), ('Валерия', 'valeria'), ('Милана', 'milana'),
         ('Елизавета', 'liza'), ('Вероника', 'nika'), ('Екатерина', 'katya'), ('Анастасия', 'nastya'),
         ('Елена', 'elena'), ('Галина', 'galina'), ('Ольга', 'olga'), ('Ирина', 'irina'),
         ('Наталья', 'natalya'), ('Татьяна', 'tanya'), ('Светлана', 'sveta'), ('Юлия', 'yulia'),
         ('Надежда', 'nadya'), ('Людмила', 'lyuda'), ('Любовь', 'lyuba'), ('Вера', 'vera'))
EMOJIS = ('✊', '😁', '😊', '✨', '🌸', '💫', '💛', '😌', '🌿', '🦋', '☀️', '😎')
SURNAMES = ('Чек био', 'Смотри закреп', 'Чекни опис', 'Читай описание',
            'Загляни в био', 'Больше в описании', 'Смотри описание', 'Смотри мой профиль',
            'Открой описание', 'Открой моё био', 'Открой профиль', 'Открой закреп',
            'Открой мой канал', 'Открой канал в профиле', 'Почитай био', 'Почитай описание',
            'Почитай закреп', 'Загляни в профиль', 'Загляни в описание', 'Загляни в мой канал',
            'Загляни в закреп', 'Посмотри био', 'Посмотри описание', 'Посмотри закреп',
            'Посмотри профиль', 'Посмотри мой канал', 'Читай био', 'Читай закреп',
            'Читай мой профиль', 'Чекни био', 'Чекни профиль', 'Чекни закреп',
            'Чекни описание', 'Проверь био', 'Проверь профиль', 'Проверь описание',
            'Проверь закреп', 'Ссылка в био', 'Ссылка в описании', 'Ссылка в профиле',
            'Канал в профиле', 'Канал в описании', 'Мой канал в био', 'Всё в био',
            'Всё в описании', 'Всё в закрепе', 'Всё в профиле', 'Подробности в био',
            'Подробности в описании', 'Подробности в закрепе', 'Подробности в профиле',
            'Подробнее в био', 'Подробнее в описании', 'Подробнее в закрепе', 'Подробнее в профиле',
            'Начни с био', 'Начни с описания', 'Начни с закрепа', 'Начни с профиля',
            'Зайди в профиль', 'Зайди в мой канал', 'Перейди в профиль', 'Перейди в мой канал',
            'Нажми на канал в профиле', 'Загляни — всё в описании', 'Открой — всё в закрепе',
            'Самое интересное в био', 'Самое интересное в закрепе', 'Важное в описании',
            'Важное в закрепе', 'Главное в био', 'Главное в описании', 'Главное в закрепе',
            'Больше в профиле', 'Больше в закрепе', 'Больше в моём канале',
            'Продолжение в профиле', 'Продолжение в описании', 'Продолжение в канале',
            'Все детали в био', 'Все детали в описании', 'Все детали в закрепе',
            'Все детали в профиле', 'Загляни за подробностями', 'Открой профиль — там детали',
            'Загляни в канал — там больше')
BIOS = ('В каждом дне есть место хорошему', 'Счастье складывается из мелочей',
        'Сохраняй моменты, которые согревают', 'Мечтам нужны маленькие шаги',
        'Смотри на мир с любопытством', 'Пусть сегодня будет чуть больше света')
ANIME_SHEET = Path(__file__).with_name('anime_v1.webp')
ANIME_COUNT = 32
REJECTED = frozenset({'USERNAME_OCCUPIED', 'USERNAME_INVALID', 'USERNAME_PURCHASE_AVAILABLE',
                     'USERNAME_NOT_MODIFIED', 'ABOUT_TOO_LONG', 'ABOUT_INVALID', 'FIRSTNAME_INVALID',
                     'PHOTO_SIZE', 'PHOTO_INVALID', 'PHOTO_TOO_SMALL', 'PHOTO_DIMENSIONS'})


@lru_cache(maxsize=16)
def avatar(identifier):
    try:
        if not identifier.startswith('anime1_'):
            return prepare_avatar(draw_avatar(identifier))
        if not re.fullmatch(r'anime1_[01][0-9a-f]{31}', identifier):
            raise ValueError('invalid portrait')
        row, column = divmod(int(identifier[7:9], 16), 4)
        with Image.open(ANIME_SHEET) as sheet:
            side = sheet.width // 4
            if sheet.size != (side * 4, side * 8):
                raise ValueError('invalid sheet')
            x, y = column * side, row * side
            tile = sheet.crop((x+3, y+3, x+side-3, y+side-3))
        buf = io.BytesIO()
        tile.save(buf, 'PNG')
        return prepare_avatar(buf.getvalue())
    except (OSError, ValueError):
        raise AccountAccessError('AVATAR_NOT_FOUND', 'Изображение не найдено.') from None


def public_result(row):
    value = json.loads(row['payload'])
    # A persisted in-flight intent is evidence of possible execution, not ACK.
    steps = {key: dict(value['steps'][key]) for key in FIELDS}
    for item in steps.values():
        if item['status'] == 'sending': item.update(status='uncertain', message='Подтверждение ещё не получено. Не повторяем автоматически.')
    return {'id': row['id'], 'status': 'uncertain' if row['status']=='applying' else row['status'],
            'plan': value['plan'], 'steps': steps, 'message': value.get('message',''),
            'created_at': row['created_at'], 'updated_at': row['updated_at'],
            'next_allowed_at': row['created_at']+COOLDOWN,
            'avatar_url': '/api/account/profile/generator/avatar/'+value['plan']['avatar']}


def get_result(db, request_id):
    row = db.one('SELECT * FROM profile_generations WHERE id=?', (request_id,))
    account = db.account()
    if not row or not account or row['account_id'] != account['user_id']:
        raise AccountAccessError('GENERATION_NOT_FOUND', 'Запрос генерации не найден у выбранного аккаунта.')
    return public_result(row)


def latest(db):
    account = db.account()
    if not account: return None
    row = db.one('SELECT * FROM profile_generations WHERE account_id=? ORDER BY created_at DESC,rowid DESC LIMIT 1', (account['user_id'],))
    return public_result(row) if row else None


def plan_for(profile, previous=None, used_surnames=()):
    first, stem = secrets.choice(NAMES)
    first += ' '+secrets.choice(EMOJIS)
    own = {profile.get('last_name', ''), (previous or {}).get('plan', {}).get('last_name', '')}
    available = [value for value in SURNAMES if value not in own and value not in used_surnames]
    suffix = secrets.choice(available or [value for value in SURNAMES if value not in own])
    about = secrets.choice(BIOS)
    # Only the selected phrase goes into the bio. A pinned channel is separate.
    old = (previous or {}).get('plan', {}).get('avatar', '')
    choices = [i for i in range(ANIME_COUNT) if not old.startswith(f'anime1_{i:02x}')]
    portrait = f'anime1_{secrets.choice(choices):02x}' + secrets.token_hex(15)
    return {'first_name': first, 'last_name': suffix, 'username': stem+'_'+secrets.token_hex(4),
            'about': about, 'avatar': portrait}


async def generate(db, gateway, storage, request_id, *, used_surnames=()):
    if not re.fullmatch(r'[A-Za-z0-9_-]{16,80}', request_id):
        raise AccountAccessError('REQUEST_INVALID', 'Обновите форму генератора.')
    account = db.account()
    if not account: raise AccountAccessError('ACCOUNT_REQUIRED','Сначала подключите аккаунт.')
    uid = account['user_id']
    previous = db.one('SELECT * FROM profile_generations WHERE id=?',(request_id,))
    if previous:
        if previous['account_id']!=uid:raise AccountAccessError('REQUEST_CONFLICT','Запрос относится к другому аккаунту.')
        return public_result(previous)|{'replayed':True}
    last = latest(db)
    if last and last['next_allowed_at']>now():
        raise AccountAccessError('GENERATION_COOLDOWN','Профиль уже меняли недавно.',
                                 'Следующая генерация будет доступна через '+str(last['next_allowed_at']-now())+' сек.')
    generation = getattr(storage,'restore_generation',0)

    def guard():
        if storage and (not storage.ready or generation!=storage.restore_generation):
            raise SnapshotError('Сохранение восстановлено во время генерации. Проверьте профиль; повтор исключён.')
        if not db.account() or db.account()['user_id']!=uid:
            raise AccountAccessError('ACCOUNT_CHANGED','Подключение аккаунта изменилось. Генерация остановлена.')

    async def durable():
        if storage: await storage.flush()
        guard()

    token=PROFILE_GUARD.set(guard)
    try:return await _apply(db,gateway,storage,request_id,uid,last,generation,guard,durable,used_surnames)
    finally:PROFILE_GUARD.reset(token)


async def _apply(db,gateway,storage,request_id,uid,last,generation,guard,durable,used_surnames):
    guard()
    require_active(db)
    mark_stage('profile')
    profile = await gateway.read_profile()
    guard()
    plan = plan_for(profile,last,used_surnames)
    # All expensive image validation happens before the first profile mutation.
    mark_stage('avatar')
    photo, thumbnail = await asyncio.to_thread(avatar,plan['avatar'])
    guard()
    value = {'plan':plan,'steps':{field:{'status':'pending','message':''} for field in FIELDS},'message':''}
    def save(status='applying'):
        db.execute('UPDATE profile_generations SET payload=?,status=?,updated_at=? WHERE id=? AND account_id=?',
                   (json.dumps(value,ensure_ascii=False),status,now(),request_id,uid))

    # Check up to three generated names; no username enumeration or endless retry.
    mark_stage('availability')
    for attempt in range(3):
        await durable()
        require_active(db)
        availability = await gateway.username_availability(plan['username'])
        guard()
        if availability.get('available'): break
        if availability.get('status') not in ('occupied','purchase_required','invalid'):break
        if attempt<2:plan['username']=secrets.choice(NAMES)[1]+'_'+secrets.token_hex(4)
    else:availability={}
    if not availability.get('available'):
        value['steps']['username']={'status':'skipped','code':'USERNAME_UNAVAILABLE','message':'Не нашли свободный вариант за три проверки. Текущий username сохранён.'}
    db.execute('INSERT INTO profile_generations(id,account_id,payload,status,created_at,updated_at) VALUES(?,?,?,?,?,?)',
               (request_id,uid,json.dumps(value,ensure_ascii=False),'applying',now(),now()))
    save()

    actions={'about':lambda:gateway.change_about(plan['about'],refresh=False),
             'name':lambda:gateway.change_name(plan['first_name'],plan['last_name']),
             'username':lambda:gateway.change_username(plan['username']),
             'photo':lambda:gateway.change_avatar(photo,thumbnail)}
    status='done'
    for field in FIELDS:
        if value['steps'][field]['status']=='skipped':continue
        try:
            guard()
            require_active(db)
            mark_stage(field)
            value['steps'][field]={'status':'sending','message':''};save()
            await durable()
            require_active(db)
            result = await actions[field]()
            guard()
            if field=='name' and (not isinstance(result,dict) or any(result.get(key)!=plan[key] for key in ('first_name','last_name'))):
                raise AccountAccessError('PROFILE_WRITE_UNCERTAIN','Telegram не подтвердил изменение имени и фамилии.')
            value['steps'][field]={'status':'done','message':'Подтверждено Telegram.'};save()
            await durable()
        except BaseException as exc:
            if storage and (not storage.ready or generation!=storage.restore_generation):
                raise SnapshotError('Сохранение восстановлено. Проверьте профиль без повторной отправки.') from None
            error=account_error(exc)
            known = error.code in REJECTED or bool(error.retry_after) or error.code in ('ACCOUNT_FROZEN','SPAM_RESTRICTED','SESSION_REVOKED','SESSION_EXPIRED')
            value['steps'][field]={'status':'failed' if known else 'uncertain','code':error.code,
                                   'message':str(error) if known else 'Подтверждение не получено. Проверьте это поле в Telegram; автоматического повтора нет.'}
            if error.retry_after:record_flood_wait(db,error.retry_after)
            protect(db,error)
            status='partial' if known else 'uncertain'
            if field in ('about','name') or not known or error.retry_after or error.code not in REJECTED:
                for following in FIELDS[FIELDS.index(field)+1:]:
                    if value['steps'][following]['status']=='pending':value['steps'][following]={'status':'skipped','message':'Не выполнялось после остановки генерации.'}
                value['message']='Генерация остановлена. Применённые поля указаны отдельно.';save(status)
                if storage:await storage.flush()
                if isinstance(exc,(asyncio.CancelledError,SnapshotError)):raise
                break
            save(status)
            if storage:await storage.flush()
    else:
        if any(item['status']!='done' for item in value['steps'].values()):status='partial'
        value['message']='Профиль обновлён.' if status=='done' else 'Профиль изменён частично. Проверьте результаты полей.'
        save(status);await durable()
    db.event('Генератор профиля: '+('готово.' if status=='done' else 'проверьте частичный результат.'),level='info' if status=='done' else 'warning')
    return get_result(db,request_id)
