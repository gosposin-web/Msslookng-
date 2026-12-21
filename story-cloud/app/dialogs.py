"""Owner-initiated, read-only access to the selected account's cloud dialogs."""
import hashlib
import hmac
import secrets
import time
from collections import OrderedDict

from telethon import utils

from .account_access import AccountAccessError

DIALOG_PAGE = 25
HISTORY_PAGE = 40
# System notifications and verification chats are not part of this viewer.
SYSTEM_USERS = {777000, 489000, 42777}
REF_LIFETIME = 20 * 60


def stamp(value):
    return int(value.timestamp()) if value else 0


def body(message):
    if not message:
        return '', ''
    source = getattr(getattr(message, 'fwd_from', None), 'from_id', None)
    if getattr(message, 'sender_id', None) in SYSTEM_USERS or getattr(source, 'user_id', None) in SYSTEM_USERS:
        return '', 'Служебное уведомление скрыто'
    if getattr(message, 'action', None):
        return '', 'Служебное сообщение'
    text = (getattr(message, 'message', None) or '')[:8192]
    media = ''
    if getattr(message, 'media', None) and not getattr(message, 'web_preview', None):
        media = next((title for field, title in (
            ('photo', 'Фото'), ('sticker', 'Стикер'), ('video_note', 'Видеосообщение'),
            ('gif', 'GIF'), ('video', 'Видео'), ('voice', 'Голосовое сообщение'),
            ('audio', 'Аудио'), ('poll', 'Опрос'), ('geo', 'Геопозиция'),
            ('contact', 'Контакт'), ('document', 'Файл')
        ) if getattr(message, field, None)), 'Вложение')
    return text, media or ('' if text else 'Сообщение без текста')


def message_item(message):
    text, media = body(message)
    sender = getattr(message, 'sender', None)
    return dict(id=message.id, at=stamp(message.date), out=bool(message.out),
                text=text, media=media, sender=utils.get_display_name(sender)[:128] if sender else '',
                reply_to=getattr(message, 'reply_to_msg_id', None),
                edited=bool(getattr(message, 'edit_date', None)))


class DialogReader:
    """Short-lived server-side peer references, never messages or Telethon Dialog objects."""
    def __init__(self):
        self._refs = OrderedDict()
        self._key = secrets.token_bytes(32)

    def _save(self, scope, kind, value):
        now = time.monotonic()
        while self._refs and (len(self._refs) >= 2048 or next(iter(self._refs.values()))[0] <= now):
            self._refs.popitem(last=False)
        ref = secrets.token_urlsafe(24)
        self._refs[ref] = (now + REF_LIFETIME, scope, kind, value)
        return ref

    def _resolve(self, scope, kind, ref):
        item = self._refs.get(ref)
        if not item or item[0] <= time.monotonic() or item[1:3] != (scope, kind):
            raise AccountAccessError('DIALOG_EXPIRED', 'Откройте список диалогов заново.')
        return item[3]

    async def read(self, gateway, account, slot, csrf, generation, kind, ref):
        # A restore or reconnection with new credentials invalidates old cursors.
        scope = (slot, account['user_id'], generation,
                 hashlib.sha256(account['credential']).digest(), hashlib.sha256(csrf.encode()).digest())
        position = self._resolve(scope, kind, ref) if ref or kind == 'history' else None
        client = await gateway.client_for_account()
        me = await client.get_me(input_peer=True)
        if str(getattr(me, 'user_id', '')) != str(account['user_id']):
            raise AccountAccessError('ACCOUNT_CHANGED', 'Обновите подключение выбранного аккаунта.')
        if kind == 'history':
            peer, before = position
            messages = await client.get_messages(peer, limit=HISTORY_PAGE+1, offset_id=before)
            rows = [message_item(m) for m in reversed(messages[:HISTORY_PAGE])]
            next_ref = ''
            if len(messages) > HISTORY_PAGE and (not before or rows[0]['id'] < before):
                next_ref = self._save(scope, kind, (peer, rows[0]['id']))
            return dict(active_account=slot, items=rows, next=next_ref)

        args = dict(folder=int(kind == 'archive'), limit=DIALOG_PAGE+1, ignore_migrated=True)
        if position:
            peer, offset_id, date = position
            args.update(ignore_pinned=True)
            if peer:
                args.update(offset_peer=peer, offset_id=offset_id, offset_date=date)
        dialogs = await client.get_dialogs(**args)
        rows = []
        for d in dialogs[:DIALOG_PAGE]:
            if d.id in SYSTEM_USERS or not d.input_entity:
                continue
            text, media = body(d.message)
            entity = d.entity
            title = 'Избранное' if getattr(entity, 'is_self', False) else d.title or 'Без имени'
            category = ('Группа' if d.is_group else 'Канал' if d.is_channel else
                        'Бот' if getattr(entity, 'bot', False) else 'Личный чат')
            # Stable for overlapping pages, without returning Telegram peer IDs.
            key = hmac.new(self._key, f'{slot}:{account["user_id"]}:{d.id}'.encode(), 'sha256').hexdigest()[:20]
            rows.append(dict(key=key, ref=self._save(scope, 'history', (d.input_entity, 0)),
                             title=title[:160], category=category, pinned=bool(d.pinned),
                             unread=d.unread_count, at=stamp(d.date),
                             out=bool(getattr(d.message, 'out', False)),
                             preview=' · '.join(v for v in (media, text) if v)[:160]))
        next_ref = ''
        if len(dialogs) > DIALOG_PAGE:
            last = next((d for d in reversed(dialogs[:DIALOG_PAGE]) if d.message and d.input_entity and not d.pinned), None)
            offset = (last.input_entity, last.message.id, last.date) if last else (None, 0, None)
            if offset != position:
                next_ref = self._save(scope, kind, offset)
        return dict(active_account=slot, items=rows, next=next_ref)
