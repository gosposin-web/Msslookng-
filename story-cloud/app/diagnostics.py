"""Log only import phase, exception type and code locations, never credentials."""
import logging
import re
import traceback
import uuid
import time
from pathlib import Path

IMPORT_STAGES = {
    'archive_read':'Загрузка архива',
    'archive_extract':'Проверка и распаковка архива',
    'desktop_read':'Чтение данных Telegram Desktop',
    'desktop_session':'Подготовка исходной сессии',
    'desktop_connect':'Соединение исходной сессии с Telegram',
    'desktop_check':'Проверка исходного аккаунта',
    'cloud_session':'Подготовка облачного подключения',
    'cloud_connect':'Соединение облачной сессии с Telegram',
    'cloud_login':'Подтверждение нового входа',
    'cloud_check':'Проверка новой облачной сессии',
    'save':'Сохранение подключения',
    'unknown':'Подключение аккаунта',
}


def import_diagnostic(exc, code, stage):
    stage = stage if stage in IMPORT_STAGES else 'unknown'
    diagnostic_id = uuid.uuid4().hex[:12]
    exception_type = re.sub(r'[^A-Za-z0-9_]', '', type(exc).__name__)[:80]
    # Exclude exception messages, source text, local variables, paths and payloads.
    frames = ','.join(f'{Path(f.filename).name}:{f.lineno}:{f.name}'
                      for f in traceback.extract_tb(exc.__traceback__)[-6:])
    logging.getLogger('story_cloud.import').warning(
        'telegram_import_failed diagnostic=%s stage=%s exception=%s code=%s frames=%s',
        diagnostic_id,stage,exception_type,code,frames)
    return {'diagnostic_id':diagnostic_id,'stage':stage,'stage_label':IMPORT_STAGES[stage]}


VIEW_STAGES={'view_rpc','view_ack','reaction_rpc'}


def view_diagnostic(exc,stage):
    """Never serialize a decoder exception: its text can contain protocol bytes."""
    stage=stage if stage in VIEW_STAGES else 'view_rpc'
    name=re.sub(r'[^A-Za-z0-9_]','',type(exc).__name__)[:80]
    codes={'TypeNotFoundError':'RPC_RESPONSE_DECODE','BufferError':'RPC_RESPONSE_DECODE',
           'ViewNotConfirmedError':'RPC_ACK_UNEXPECTED','TimeoutError':'RPC_RESPONSE_TIMEOUT',
           'CancelledError':'RPC_INTERRUPTED','ConnectionError':'RPC_CONNECTION_LOST',
           'OSError':'RPC_CONNECTION_LOST'}
    symbolic=getattr(exc,'message','')
    code=codes.get(name) or (symbolic if isinstance(symbolic,str) and re.fullmatch(r'[A-Z][A-Z0-9_]{0,79}',symbolic) else 'RPC_ACTION_FAILED')
    diagnostic={'diagnostic_id':uuid.uuid4().hex[:12],'stage':stage,'exception_type':name,'code':code,'at':int(time.time())}
    frames=','.join(f'{Path(f.filename).name}:{f.lineno}:{f.name}' for f in traceback.extract_tb(exc.__traceback__)[-6:])
    logging.getLogger('story_cloud.rpc').warning(
        'telegram_view_failed diagnostic=%s stage=%s exception=%s code=%s frames=%s',
        diagnostic['diagnostic_id'],stage,name,code,frames)
    return diagnostic


def public_view_error(value):
    if not isinstance(value,dict):return None
    if value.get('stage') not in VIEW_STAGES:return None
    if not re.fullmatch(r'[A-Z][A-Z0-9_]{0,79}',str(value.get('code',''))):return None
    if not re.fullmatch(r'[a-f0-9]{12}',str(value.get('diagnostic_id',''))):return None
    return {key:value[key] for key in ('diagnostic_id','stage','exception_type','code','at') if key in value}
