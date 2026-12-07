"""Bounded channel post imports with durable send intents and explicit results."""
import asyncio
import re
import secrets
from dataclasses import dataclass
from urllib.parse import parse_qs, urlsplit

from telethon import errors

from .account_access import AccountAccessError, account_error
from .snapshot import SnapshotError
from .work_schedule import WorkWindowClosed, require_open

MAX_CHANNEL_POSTS = 20
FATAL_ACCOUNT_ERRORS = {'SESSION_REVOKED', 'SESSION_EXPIRED', 'SESSION_INVALID',
                        'SESSION_DUPLICATED', 'ACCOUNT_BANNED', 'ACCOUNT_DELETED', 'ACCOUNT_FROZEN'}


@dataclass(frozen=True)
class PostLink:
    url: str
    ref: str
    message_id: int
    single: bool = False


def parse_post_link(value):
    value = value.strip()
    if value.startswith(('t.me/', 'telegram.me/')):
        value = 'https://' + value
    try:
        url = urlsplit(value)
        if (url.scheme != 'https' or url.hostname not in ('t.me', 'telegram.me')
                or url.username or url.password or url.port not in (None, 443)):
            raise ValueError()
        public = re.fullmatch(r'/(?:s/)?([A-Za-z][A-Za-z0-9_]{2,31})/([1-9][0-9]{0,9})/?', url.path)
        private = re.fullmatch(r'/c/([1-9][0-9]{0,15})/([1-9][0-9]{0,9})/?', url.path)
        if private:
            ref = '-100' + private[1]
            path = '/c/' + private[1] + '/' + private[2]
            message_id = int(private[2])
        elif public:
            ref = '@' + public[1].lower()
            path = '/' + public[1].lower() + '/' + public[2]
            message_id = int(public[2])
        else:
            raise ValueError()
        if message_id > 2147483647:
            raise ValueError()
        single = 'single' in parse_qs(url.query, keep_blank_values=True)
        return PostLink('https://t.me' + path + ('?single' if single else ''), ref, message_id, single)
    except (ValueError, TypeError):
        raise AccountAccessError('POST_LINK_INVALID', 'Нужна ссылка на публикацию Telegram.',
                                 'Например: https://t.me/channel/123. По одной ссылке на строку.') from None


def parse_post_links(value):
    if not isinstance(value, str) or len(value) > 8000:
        raise AccountAccessError('POST_LINKS_INVALID', 'Список ссылок слишком большой.')
    rows = [row.strip() for row in value.splitlines() if row.strip()]
    if len(rows) > MAX_CHANNEL_POSTS:
        raise AccountAccessError('POST_LIMIT', f'Можно добавить до {MAX_CHANNEL_POSTS} ссылок за один раз.')
    return list(dict.fromkeys(parse_post_link(row).url for row in rows))


class PostForwardUncertain(AccountAccessError):
    def __init__(self):
        super().__init__('POST_FORWARD_UNCERTAIN', 'Telegram не подтвердил пересылку публикации.',
                         'Проверьте канал. При продолжении этот пост будет пропущен, чтобы исключить дубль.')


async def process_posts(worker, job):
    """One linked post per step; never retry an ambiguous send automatically."""
    db, gateway, storage = worker.db, worker.gateway, worker.storage
    payload = job['payload']
    links = payload['post_links']
    position = int(payload.get('position', 0))
    results = payload.setdefault('results', [])

    def advance(status, message, *, count=0, keys=()):
        results.append({'link': links[position], 'status': status, 'message': message, 'messages': count})
        payload['position'] = position + 1
        payload['seen_keys'] = list(dict.fromkeys(payload.get('seen_keys', []) + list(keys)))
        payload.pop('sending', None)
        payload.pop('prepared', None)
        published = sum(r['status'] == 'forwarded' for r in results)
        uncertain = sum(r['status'] == 'uncertain' for r in results)
        skipped = sum(r['status'] == 'skipped' for r in results)
        note = f'Публикации: перенесено {published}, пропущено {skipped}, без подтверждения {uncertain}.'
        fields = {'payload': payload, 'checked': position + 1, 'unconfirmed': uncertain, 'message': note}
        if position + 1 >= len(links) and db.running(job['id']):
            fields['status'] = 'done'
        db.update_job(job['id'], **fields)

    if position >= len(links):
        db.update_job(job['id'], status='done', message='Обработка ссылок завершена.')
        return 0
    # A persisted intent survived a restart or an uncertain result. Continuing
    # means skip, never resend; all members of that album are protected too.
    if payload.get('sending'):
        advance('uncertain', 'Подтверждение не получено. Повторная пересылка исключена.',
                keys=payload['sending'].get('plan', {}).get('keys', []))
        return 3
    if not db.one('SELECT id FROM channels WHERE id=?', (payload['channel_id'],)):
        db.update_job(job['id'], status='failed', message='Созданный канал не найден у этого аккаунта.')
        return 0
    try:
        plan = payload.get('prepared') or await gateway.prepare_channel_post(links[position])
    except Exception as exc:
        error = account_error(exc)
        if (error.retry_after or error.code in FATAL_ACCOUNT_ERRORS
                or isinstance(exc, (TimeoutError, ConnectionError, OSError))):
            raise
        if error.code == 'CLIENT_INTERNAL_ERROR':
            raise
        worker.ensure_snapshot(job)
        advance('skipped', str(error))
        return 3
    worker.ensure_snapshot(job)
    if not db.running(job['id']):
        return 0
    seen = set(payload.get('seen_keys', []))
    remaining = [(mid, key) for mid, key in zip(plan['ids'], plan['keys']) if key not in seen]
    if not remaining:
        advance('skipped', 'Этот пост или альбом уже обработан в этом задании.')
        return 0
    plan = {**plan, 'ids': [item[0] for item in remaining], 'keys': [item[1] for item in remaining]}
    payload['prepared'] = plan
    payload['sending'] = {'plan': plan, 'random_ids': [secrets.randbits(63) or 1 for _ in plan['ids']]}
    db.update_job(job['id'], payload=payload, message='Пересылаем публикацию в созданный канал.')
    if storage:
        await storage.flush()
    worker.ensure_snapshot(job)
    if not db.running(job['id']):
        payload.pop('sending', None)
        db.update_job(job['id'], payload=payload)
        return 0
    try:
        require_open(db)
        confirmed = await gateway.forward_channel_post(payload['channel_id'], plan,
                        payload.get('hide_author', False), payload['sending']['random_ids'])
        worker.ensure_snapshot(job)
        if type(confirmed) is not int or confirmed != len(plan['ids']):
            raise PostForwardUncertain()
    except (asyncio.CancelledError, SnapshotError):
        raise
    except (errors.FloodWaitError, WorkWindowClosed):
        payload.pop('sending', None)
        db.update_job(job['id'], payload=payload)
        raise
    except Exception as exc:
        worker.ensure_snapshot(job)
        error = account_error(exc)
        if error.retry_after:
            payload.pop('sending', None)
            db.update_job(job['id'], payload=payload)
            raise
        if error.code in FATAL_ACCOUNT_ERRORS:
            raise
        if isinstance(exc, errors.RPCError) or (isinstance(exc, AccountAccessError)
                and not isinstance(exc, PostForwardUncertain)):
            advance('skipped', str(error))
            return 3
        db.update_job(job['id'], status='paused', payload=payload,
                      message='Пост мог быть отправлен. Проверьте канал: при продолжении пропустим его без повтора.')
        return 0
    advance('forwarded', 'Telegram подтвердил пересылку.', count=confirmed, keys=plan['keys'])
    return 3
