"""Ephemeral activity for authenticated operations. Never store profile or chat data."""
from contextlib import contextmanager
from contextvars import ContextVar
from hashlib import sha256
import re

_CURRENT = ContextVar('operation_progress', default=None)
_STEPS = {
    '/api/account/profile/generate': (
        ('start', 'Подключаемся к аккаунту'),
        ('profile', 'Читаем профиль'),
        ('avatar', 'Подбираем аватар и описание'),
        ('availability', 'Проверяем свободный username'),
        ('about', 'Обновляем описание'),
        ('name', 'Обновляем имя и фамилию'),
        ('username', 'Устанавливаем username'),
        ('photo', 'Загружаем аватар'),
        ('save', 'Сохраняем результат'),
    ),
    '/api/account/channels': (
        ('start', 'Проверяем параметры канала'),
        ('availability', 'Проверяем адрес канала'),
        ('create', 'Создаём канал'),
        ('address', 'Устанавливаем адрес'),
        ('pin', 'Закрепляем канал в профиле'),
        ('save', 'Сохраняем результат'),
    ),
    '/api/account/tdata': (
        ('start', 'Принимаем архив'),
        ('archive_read', 'Читаем архив'),
        ('archive_extract', 'Проверяем содержимое архива'),
        ('gateway', 'Проверяем сессию'),
        ('desktop', 'Подключаемся к Telegram'),
        ('cloud', 'Подключаем облачную сессию'),
        ('verify', 'Проверяем аккаунт'),
        ('save', 'Сохраняем результат'),
    ),
}
_IMPORT = {'desktop_connect':'desktop', 'desktop_check':'desktop',
           'cloud_session':'cloud', 'cloud_connect':'cloud', 'cloud_login':'cloud',
           'cloud_check':'verify', 'save':'save', 'done':'save'}


def mark_stage(code):
    entry = _CURRENT.get()
    if entry is not None:
        entry['code'] = code


def _key(request, slot, login):
    operation = request.headers.get('x-story-operation', '')
    if login and re.fullmatch('[a-f0-9]{32}', operation):
        return slot, sha256(login['csrf'].encode()).digest(), operation


class Operations:
    def __init__(self):
        self.active = {}

    @contextmanager
    def track(self, request, slot, login):
        steps = _STEPS.get(request.url.path) if request.method == 'POST' else None
        key = _key(request, slot, login) if steps else None
        if key is None or key in self.active:
            yield
            return
        entry = self.active[key] = {'steps':steps, 'code':'start'}
        token = _CURRENT.set(entry)
        try:
            yield
        finally:
            _CURRENT.reset(token)
            self.active.pop(key, None)

    def read(self, request, slot, login, gateway):
        entry = self.active.get(_key(request, slot, login))
        if not entry:
            return None
        code = entry['code']
        if code == 'gateway':
            code = _IMPORT.get(getattr(gateway, 'import_stage', ''), code)
        for position, (stage, label) in enumerate(entry['steps'], 1):
            if stage == code:
                return {'position':position, 'total':len(entry['steps']), 'label':label}
        return None
