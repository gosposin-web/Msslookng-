import asyncio
import json
import logging
import sqlite3
import time

from telethon.errors import FloodWaitError, FloodPremiumWaitError

from .db import now, READ_SAVE_RETRY_MAX_SECONDS
from .telegram import friendly_error, PersonLookupError, TelegramError, ViewNotConfirmedError
from .snapshot import SnapshotError
from .account_access import account_error
from .channel_posts import process_posts
from .diagnostics import view_diagnostic
from .policy import VIEW_LIMIT_24H, REACTION_LIMIT_24H, author_reaction
from .account_safety import (state as safety_state, protect, BLOCK_CODES, require_active,
                             check_recovery, effect_failed, effect_succeeded)
from .account_appeal import advance_appeal
from .chat_cleanup import advance as advance_chat_cleanup
from . import fleet_safety
from .reaction_limits import (author_used, pacing_budget, wait_message, record_flood_wait,
                              require_no_flood_wait, reserve_attempt)
from .work_schedule import IN_JOB, JobsPaused, WorkWindowClosed, require_open, defer_job
from .discovery import (RPC_GUARD, DiscoveryLimited, DiscoveryStopped, reserve as reserve_query,
                        release as release_query, cache_get, cache_put,cache_get_many,cache_negatives)
from .task_reports import bump as reaction_decision, finish_reaction

ACTIVE = ('queued','running','waiting','paused')
TERMINAL = ('done','failed','cancelled')
STORY_BATCH_SIZE = 1
SCAN_PAGE_SIZE = 100
READ_QUANTUM_STEPS = 12
READ_QUANTUM_SECONDS = 3
STEP_DEADLINE_SECONDS = 45
READ_SAVE_SECONDS = 45
READ_SAVE_TOTAL_SECONDS = 120


class _ReadClock:
    """Bound each checkpoint and the cumulative wait without spending RPC time."""
    def __init__(self, timer):
        self.timer = timer
        self.remaining = READ_SAVE_TOTAL_SECONDS
        self.save_expired = False
        self.total_expired = False

    async def flush(self, storage):
        loop = asyncio.get_running_loop()
        started = loop.time()
        deadline = self.timer.when()
        if started >= deadline:
            raise TimeoutError
        # Charge only the actual wait to the checkpoint allowance. The active
        # deadline still covers every RPC and all work between checkpoints.
        allowance=min(READ_SAVE_SECONDS,self.remaining)
        self.timer.reschedule(started + allowance)
        try:
            await storage.flush()
        finally:
            elapsed = loop.time() - started
            self.remaining -= elapsed
            self.save_expired = self.timer.expired() or elapsed >= allowance
            self.total_expired = self.save_expired and (allowance<READ_SAVE_SECONDS or self.remaining<=0)
            if not self.timer.expired():
                self.timer.reschedule(deadline + elapsed)
        if self.save_expired:
            # A synchronous completion can beat delivery of the timeout.
            raise TimeoutError


def _failure_location(exc):
    """Keep only an application module and line, never text, locals or paths."""
    # asyncio.timeout wraps cancellation, whose traceback holds the actual wait.
    original=exc.__cause__ if isinstance(exc.__cause__,asyncio.CancelledError) else exc
    tb=original.__traceback__
    location='unknown'
    while tb is not None:
        module=tb.tb_frame.f_globals.get('__name__')
        if module in ('app.worker','app.snapshot','app.telegram','app.db','app.accounts','app.discovery'):
            location=f'{module.split(".")[-1]}:{tb.tb_lineno}'
        tb=tb.tb_next
    return location


class Worker:
    def __init__(self, db, gateway, storage=None):
        self.db = db
        self.gateway = gateway
        self.storage = storage

    async def run(self):
        recovered_generation=None
        needs_recovery=True
        while True:
            try:
                if not getattr(self.db, 'provisioned', True):
                    await asyncio.sleep(1)
                    continue
                if self.storage:
                    if not self.storage.ready:
                        await asyncio.sleep(1)
                        continue
                    if not self.db.account():
                        await asyncio.sleep(1)
                        continue
                generation=getattr(self.storage,'restore_generation',0)
                if needs_recovery or recovered_generation!=generation:
                    if self.storage:await self.storage.flush()
                    self.db.recover()
                    self.log_recovery_state()
                    if self.storage and fleet_safety.held(self.db):
                        await self.storage.flush()
                        if self.storage.ready and generation==getattr(self.storage,'restore_generation',0):
                            fleet_safety.log_verified(self.db)
                    recovered_generation=generation
                    needs_recovery=False
                if await advance_chat_cleanup(self.db,self.gateway,self.storage):
                    await asyncio.sleep(0.25)
                    continue
                # Cleanup saves its own intent immediately before the role check
                # and leave. Other work still starts with a durable checkpoint.
                if self.storage:await self.storage.flush()
                if fleet_safety.workers_stopped(self.db):
                    await asyncio.sleep(1)
                    continue
                await advance_appeal(self.db,self.gateway,self.storage)
                if not fleet_safety.workers_stopped(self.db) and safety_state(self.db)['watch_until']>now():
                    await check_recovery(self.db,self.gateway,self.storage,automatic=True)
                if fleet_safety.workers_stopped(self.db):
                    continue
                self.db.resume_automatic()
                job_id = self.db.claim()
                if not job_id:
                    await asyncio.sleep(1)
                    continue
                await self.process(job_id)
            except asyncio.CancelledError:
                raise
            except SnapshotError:
                await asyncio.sleep(3)
            except Exception as exc:
                # A transient database error must not permanently kill the worker.
                logging.getLogger('story_cloud.worker').error('worker_cycle_failed exception=%s',type(exc).__name__)
                needs_recovery=True
                await asyncio.sleep(5)

    def ensure_snapshot(self,job):
        if self.storage and (not getattr(self.storage,'ready',True) or
                job.get('_restore_generation')!=getattr(self.storage,'restore_generation',0)):
            raise SnapshotError('Облачное сохранение восстановлено заново. Задание приостановлено для проверки.')

    def log_recovery_state(self):
        """Private operational counts only: never identities, targets or credentials."""
        if not self.db.account():return
        counts={row['status']:row['n'] for row in self.db.all(
            "SELECT status,COUNT(*) n FROM jobs WHERE kind='masslook' GROUP BY status")}
        budget=self.db.view_budget()
        acknowledged=budget['confirmed']
        attempts=budget['unconfirmed']
        head=self.db.one("SELECT status,next_run,pause_reason FROM jobs WHERE kind='masslook' AND status IN ('queued','running','waiting','paused') ORDER BY created_at,rowid LIMIT 1")
        reason=(head or {}).get('pause_reason','')
        if reason not in ('','manual','storage','storage_error','account','daily_limit','fleet'):reason='other'
        logging.getLogger('uvicorn.error.story_cloud').info(
            'telegram_queue_recovered slot=%s acknowledged_today=%s attempts_today=%s queued=%s waiting=%s paused=%s next_wait_seconds=%s pause_reason=%s view_limit=%s used=%s remaining=%s',
            getattr(self.db,'slot',1),acknowledged,attempts,counts.get('queued',0),counts.get('waiting',0),counts.get('paused',0),
            max(0,(head or {}).get('next_run',0)-now()),reason or 'none',budget['limit'],budget['used'],budget['remaining'])

    def wait_for_telegram(self,job_id,seconds):
        seconds=max(1,int(seconds))
        deadline=record_flood_wait(self.db,seconds)
        if self.db.running(job_id):
            self.db.update_job(job_id,status='waiting',pause_reason='flood_wait',next_run=deadline,
                               message='FLOOD_WAIT · Telegram запросил паузу для всего аккаунта.')
            self.db.event(f'Ограничение Telegram: ожидание {seconds} сек.',job_id,'warning')

    async def process(self, job_id, *, read_steps=READ_QUANTUM_STEPS):
        job = self.db.job(job_id)
        if not job or job['status'] != 'running':
            return
        job['_restore_generation']=getattr(self.storage,'restore_generation',0)
        measured_at=time.perf_counter()
        step_timer=None
        read_clock=None
        try:
            if self.storage:
                await self.storage.flush()
            async with self.gateway.lock:
                require_active(self.db)
                if not self.db.running(job_id):
                    return
                if self.storage:
                    await self.storage.flush()
                self.ensure_snapshot(job)
                self.db.execute('UPDATE jobs SET metrics_started_at=?,metrics_base_checked=checked '
                                'WHERE id=? AND metrics_started_at=0',(now(),job_id))
                async with asyncio.timeout(STEP_DEADLINE_SECONDS) as step_timer:
                    if self.storage and job['kind']=='masslook':
                        read_clock=_ReadClock(step_timer)
                    action = {'scan':self.scan,'masslook':self.masslook,'view':self.view,
                              'people_import':self.import_people,'channel_posts':self.channel_posts}.get(job['kind'])
                    if not action:
                        raise TelegramError('Неизвестный тип задания. Обновите приложение.')
                    started=time.monotonic()
                    generation=job['_restore_generation']
                    for step in range(max(1,min(READ_QUANTUM_STEPS,read_steps))):
                        self.ensure_snapshot(job)
                        # A profile request may have received a wait after claim().
                        require_no_flood_wait(self.db)
                        require_open(self.db)
                        if read_clock and job['payload'].get('phase','gather') in ('gather','check') and not job['payload'].get('uncertain'):
                            job['_read_clock']=read_clock
                        scope = IN_JOB.set(True)
                        try:
                            delay=await action(job)
                        finally:
                            IN_JOB.reset(scope)
                        if job['kind']!='masslook' or delay or time.monotonic()-started>=READ_QUANTUM_SECONDS:
                            break
                        current=self.db.job(job_id)
                        if not current or current['status']!='running':break
                        current['_restore_generation']=generation
                        job=current
            self.db.requeue(job_id,delay=delay)
            if self.storage:
                await self.storage.flush()
        except asyncio.CancelledError:
            raise
        except DiscoveryStopped:
            pass
        except DiscoveryLimited as exc:
            self.ensure_snapshot(job)
            if self.db.running(job_id):
                self.db.update_job(job_id,status='waiting' if exc.deadline else 'paused',
                                   pause_reason='discovery_budget' if exc.deadline else 'discovery_settings',
                                   next_run=exc.deadline,message=str(exc))
            if self.storage:await self.storage.flush()
        except JobsPaused:
            self.ensure_snapshot(job)
            # Only a still-running step may go back in the queue. An owner
            # pause, cancellation or safety stop arriving in flight wins.
            self.db.requeue(job_id)
            if self.storage:await self.storage.flush()
        except WorkWindowClosed:
            self.ensure_snapshot(job)
            defer_job(self.db,job_id)
            if self.storage:await self.storage.flush()
        except SnapshotError as exc:
            current=self.db.job(job_id)
            if current and current['status'] in ('running','queued'):
                self.db.update_job(job_id,status='paused',pause_reason='storage',next_run=now()+5,message=str(exc))
        except sqlite3.OperationalError:
            if self.db.running(job_id):
                if job['kind'] in ('view','masslook','channel_posts'):
                    retries=job['retries']+1
                    self.db.update_job(job_id,status='paused',pause_reason='storage' if retries<=3 else 'storage_error',
                        retries=retries,next_run=now()+30,message='Не удалось сохранить результат. '+
                        ('Продолжим после восстановления сохранения.' if retries<=3 else 'Проверьте хранилище: три попытки восстановления не помогли.'))
                else:
                    retries=job['retries']+1
                    self.db.update_job(job_id,status='waiting' if retries<=3 else 'paused',retries=retries,
                                       next_run=now()+30,message='База данных временно недоступна. Сбор будет повторён.')
        except (FloodWaitError,FloodPremiumWaitError) as exc:
            # Exact server-requested minimum. Resume cannot clear this deadline.
            self.wait_for_telegram(job_id,exc.seconds)
            if self.storage:await self.storage.flush()
        except (TimeoutError,ConnectionError,OSError) as exc:
            if self.storage and (not getattr(self.storage,'ready',True) or
                    job['_restore_generation']!=getattr(self.storage,'restore_generation',0)):
                return
            if job['kind']=='channel_posts' and self.db.job(job_id)['payload'].get('sending'):
                if self.db.running(job_id):
                    self.db.update_job(job_id,status='paused',message='Пост мог быть отправлен. При продолжении пропустим его без повтора.')
                return
            if self.db.running(job_id):
                retries = self.db.job(job_id)['retries']+1
                status='waiting' if retries<=3 else 'failed'
                expired=isinstance(exc,TimeoutError) and step_timer is not None and step_timer.expired()
                code=('STEP_DEADLINE' if expired else 'IO_TIMEOUT' if isinstance(exc,TimeoutError)
                      else 'CONNECTION_FAILED' if isinstance(exc,ConnectionError) else 'IO_ERROR')
                reason=''
                if isinstance(exc,TimeoutError) and read_clock and read_clock.save_expired:
                    code='READ_SAVE_TIMEOUT'
                    status='waiting'
                    reason='storage' if retries<=3 else 'storage_recovery'
                    message=((f'Сохранения в облаке за один шаг заняли больше {READ_SAVE_TOTAL_SECONDS} секунд. '
                              if read_clock.total_expired else
                              f'За {READ_SAVE_SECONDS} секунд сервер не дождался подтверждения сохранения в облаке. ')+
                             'Поиск повторится автоматически после короткого ожидания. Подтверждение сохранения обязательно.')
                else:
                    message=(f'Сервер не успел завершить шаг за {STEP_DEADLINE_SECONDS} секунд. '+
                             ('Повторим автоматически.' if status=='waiting' else 'Попытки исчерпаны.')
                             if expired else friendly_error(exc))
                next_run=0 if status=='paused' else now()+min(READ_SAVE_RETRY_MAX_SECONDS if code=='READ_SAVE_TIMEOUT' else 300,15*2**min(retries,6))
                self.db.update_job(job_id,status=status,pause_reason=reason,
                                   retries=retries,next_run=next_run,message=message)
                logging.getLogger('story_cloud.worker').warning(
                    'job_interrupted code=%s status=%s attempt=%s location=%s slot=%s',
                    code,status,retries,_failure_location(exc),getattr(self.db,'slot',1))
        except Exception as exc:
            error=account_error(exc)
            if error.code=='FLEET_HELD':
                return
            if error.retry_after:
                self.wait_for_telegram(job_id,error.retry_after)
                if self.storage:await self.storage.flush()
                return
            if error.code in BLOCK_CODES:
                protect(self.db,error,operation=job['kind'])
                self.db.event(str(error)+' Автоматические действия остановлены.',job_id,'error')
                logging.getLogger('uvicorn.error.story_cloud').warning('account_actions_blocked slot=%s code=%s',getattr(self.db,'slot',1),error.code)
                if error.code=='ACCOUNT_FROZEN' and not fleet_safety.held(self.db) and not getattr(error,'cached_restriction',False) and not error.appeal_url and hasattr(self.gateway,'check_account_state'):
                    await check_recovery(self.db,self.gateway,self.storage)
                if self.storage:await self.storage.flush()
                await self.gateway.close()
                return
            if self.db.running(job_id):
                message = str(error) if error.code=='CLIENT_INTERNAL_ERROR' else friendly_error(exc)
                self.db.update_job(job_id,status='failed',message=message)
                self.db.event(message,job_id,'error')
                logging.getLogger('story_cloud.worker').warning('job_failed kind=%s exception=%s code=%s location=%s slot=%s',
                    job['kind'],type(exc).__name__,error.code,_failure_location(exc),getattr(self.db,'slot',1))
        finally:
            if not self.storage or (getattr(self.storage,'ready',True) and
                    job['_restore_generation']==getattr(self.storage,'restore_generation',0)):
                try:
                    self.db.execute('UPDATE jobs SET work_ms=work_ms+? WHERE id=? AND metrics_started_at>0',
                                    (max(0,int((time.perf_counter()-measured_at)*1000)),job_id))
                except sqlite3.OperationalError:
                    logging.getLogger('story_cloud.worker').warning('job_metrics_unavailable')

    async def query(self,job,method,*args):
        """Meter actual low-level reads, including helper RPCs resolving peers."""
        async def guard(cost):
            self.ensure_snapshot(job)
            require_active(self.db);require_open(self.db)
            token=reserve_query(self.db,job['id'],cost)
            try:
                if self.storage:
                    clock=job.get('_read_clock')
                    if clock:await clock.flush(self.storage)
                    else:await self.storage.flush()
                self.ensure_snapshot(job)
                require_active(self.db);require_open(self.db)
                if not self.db.running(job['id']):raise DiscoveryStopped()
            except SnapshotError:
                # A lost/restored checkpoint must not have its ledger edited by
                # an old generation. An unused reservation remains conservative.
                raise
            except BaseException:
                if not self.storage or (getattr(self.storage,'ready',True) and
                        job['_restore_generation']==getattr(self.storage,'restore_generation',0)):
                    release_query(self.db,token)
                raise
        context=RPC_GUARD.set(guard)
        try:return await getattr(self.gateway,method)(*args)
        finally:RPC_GUARD.reset(context)

    async def checked_stories(self,job,person):
        self.ensure_snapshot(job)
        cached=cache_get(self.db,person['user_id'],full=True)
        if cached is not None:
            self.db.execute('UPDATE jobs SET cache_hits=cache_hits+1 WHERE id=?',(job['id'],))
            return cached
        result=await self.query(job,'stories',person)
        self.ensure_snapshot(job)
        cache_put(self.db,person['user_id'],result)
        return result

    async def channel_posts(self, job):
        return await process_posts(self,job)

    async def scan(self, job):
        p = job['payload']
        source = self.db.one('SELECT * FROM sources WHERE id=?',(job['source_id'],))
        if not source:
            self.db.update_job(job['id'],status='cancelled',message='Источник удалён.')
            return 0
        if p.get('phase','gather') == 'gather':
            count = self.db.one('SELECT COUNT(*) n FROM job_people WHERE job_id=?',(job['id'],))['n']
            if count>=source['max_users'] or p.get('pages',0)>=100:
                p['phase']='check'
                self.db.update_job(job['id'],payload=p)
                return 0
            page = await self.query(job,'gather',source['ref'],source['mode'],p.get('cursor',0),source['max_users']-count)
            self.ensure_snapshot(job)
            if not self.db.running(job['id']):
                return 0
            count=self.db.save_people(page.people,source['id'],job['id'],source['max_users'])
            p['cursor']=page.cursor
            p['pages']=p.get('pages',0)+1
            if page.done or count>=source['max_users']:
                p['phase']='check'
            self.db.execute('UPDATE sources SET title=? WHERE id=?',(page.title,source['id']))
            self.db.update_job(job['id'],payload=p,collected=count,message='Собираем доступных пользователей.')
            return 2
        person = self.db.one('''SELECT p.* FROM people p JOIN job_people jp ON jp.user_id=p.user_id
                               WHERE jp.job_id=? AND jp.checked=0 ORDER BY p.user_id LIMIT 1''',(job['id'],))
        if not person:
            self.db.update_job(job['id'],status='done',message=f'Проверено {job["checked"]}; с историями: {job["found"]}.')
            self.db.event('Сбор завершён. Аудитория доступна для проверки.',job['id'])
            return 0
        stories = await self.checked_stories(job,person)
        self.ensure_snapshot(job)
        # Persist success before the next request. Pause after this RPC does not lose its result.
        with self.db.connect() as c:
            c.execute('UPDATE people SET stories=?,checked_at=? WHERE user_id=?',
                      (json.dumps(stories),now(),person['user_id']))
            c.execute('UPDATE job_people SET checked=1 WHERE job_id=? AND user_id=?',(job['id'],person['user_id']))
            c.execute('UPDATE jobs SET checked=checked+1,found=found+?,message=?,updated_at=? WHERE id=?',
                      (int(bool(stories)),'Проверяем доступные активные истории.',now(),job['id']))
        return 3

    async def import_people(self, job):
        p = job['payload']
        position = p.get('position', 0)
        if position >= len(p['refs']):
            self.db.update_job(job['id'], status='done', message=f'Пользователей: {job["collected"]}; с историями: {job["found"]}; пропущено: {p["rejected"]}.')
            return 0
        ref = p['refs'][position]
        if p.get('phase', 'resolve') == 'resolve':
            try:
                person = await self.query(job,'resolve_person',ref)
            except PersonLookupError as exc:
                self.ensure_snapshot(job)
                if not self.db.running(job['id']):
                    return 0
                p['position'] = position + 1
                p['rejected'] += 1
                if len(p['errors']) < 20:
                    p['errors'].append({'ref':ref,'message':str(exc)})
                self.db.update_job(job['id'],payload=p,retries=0,message=f'{ref}: {exc}')
                return 3
            self.ensure_snapshot(job)
            if not self.db.running(job['id']):
                return 0
            # Identity and cursor are committed together. A restart cannot count a
            # resolved username twice or lose the target before its story check.
            with self.db.connect() as c:
                duplicate = c.execute('SELECT user_id FROM job_people WHERE job_id=? AND user_id=?',
                                      (job['id'],person['user_id'])).fetchone()
                if duplicate:
                    p['duplicate_users'] += 1
                    p['position'] = position + 1
                    message = 'Повтор того же пользователя пропущен.'
                else:
                    existing = c.execute('SELECT user_id FROM people WHERE user_id=?',(person['user_id'],)).fetchone()
                    c.execute('''INSERT INTO people(user_id,name,username,peer,created_at) VALUES(?,?,?,?,?)
                                 ON CONFLICT(user_id) DO UPDATE SET name=excluded.name,username=excluded.username,peer=excluded.peer,is_transient=0''',
                              (person['user_id'],person['name'],person.get('username'),person['peer'],now()))
                    c.execute('INSERT INTO job_people(job_id,user_id) VALUES(?,?)',(job['id'],person['user_id']))
                    p['added'] += int(not existing)
                    p['phase'] = 'check'
                    p['user_id'] = person['user_id']
                    message = 'Пользователь добавлен. Проверяем доступные истории.'
                c.execute('UPDATE jobs SET payload=?,collected=collected+?,message=?,retries=0,updated_at=? WHERE id=?',
                          (json.dumps(p),int(not duplicate),message,now(),job['id']))
            return 3
        person = self.db.one('SELECT * FROM people WHERE user_id=?',(p['user_id'],))
        if not person:
            raise TelegramError('Пользователь удалён из базы. Добавьте его заново.')
        stories = await self.checked_stories(job,person)
        self.ensure_snapshot(job)
        if not self.db.running(job['id']):
            return 0
        p['position'] = position + 1
        p['phase'] = 'resolve'
        p.pop('user_id', None)
        with self.db.connect() as c:
            c.execute('UPDATE people SET stories=?,checked_at=? WHERE user_id=?',
                      (json.dumps(stories),now(),person['user_id']))
            c.execute('UPDATE job_people SET checked=1 WHERE job_id=? AND user_id=?',
                      (job['id'],person['user_id']))
            c.execute('UPDATE jobs SET payload=?,checked=checked+1,found=found+?,message=?,retries=0,updated_at=? WHERE id=?',
                      (json.dumps(p),int(bool(stories)),'Проверяем пользователей из списка.',now(),job['id']))
        return 3

    async def masslook(self,job):
        p=job['payload']
        if p.get('uncertain'):
            p['phase']='view'
            p.setdefault('user_ids',[])
            self.db.update_job(job['id'],payload=p)
        if p.get('phase') in ('view','reactions'):
            return await self.view(job)
        source=p.get('source') or self.db.one('SELECT * FROM sources WHERE id=?',(job['source_id'],))
        if not source:
            self.db.update_job(job['id'],status='cancelled',message='Источник удалён.')
            self.db.cleanup_masslook(job['id'],final=True)
            return 0
        pending=self.db.one('''SELECT p.* FROM people p JOIN job_people jp ON jp.user_id=p.user_id
                               WHERE jp.job_id=? AND jp.checked=0 ORDER BY jp.rowid LIMIT 1''',(job['id'],))
        if pending:
            stories=await self.checked_stories(job,pending)
            self.ensure_snapshot(job)
            if not self.db.running(job['id']):return 0
            queue=p.setdefault('user_ids',[])
            if stories and pending['user_id'] not in queue:queue.append(pending['user_id'])
            if stories:p['phase']='view';p['position']=0
            with self.db.connect() as c:
                c.execute('UPDATE people SET stories=?,checked_at=? WHERE user_id=?',(json.dumps(stories),now(),pending['user_id']))
                c.execute('UPDATE job_people SET checked=1 WHERE job_id=? AND user_id=?',(job['id'],pending['user_id']))
                c.execute('UPDATE jobs SET payload=?,checked=checked+1,found=found+?,message=?,retries=0,updated_at=? WHERE id=?',
                    (json.dumps(p),int(bool(stories)),'Истории найдены. Сразу переходим к просмотру.' if stories else 'Ищем доступные истории.',now(),job['id']))
            if not stories:self.db.cleanup_masslook(job['id'],[pending['user_id']])
            if stories:
                fresh=self.db.job(job['id'])
                fresh['_restore_generation']=job['_restore_generation']
                return await self.view(fresh)
            return 0
        if p.get('gather_done'):
            if p.get('user_ids'):
                p['phase']='view';p['position']=0
                self.db.update_job(job['id'],payload=p,message='Смотрим найденные истории.')
            else:
                self.db.update_job(job['id'],status='done',message=f'Проверено {job["checked"]}; найдено с историями {job["found"]}; подтверждено просмотров {job["viewed"]}.')
                self.db.cleanup_masslook(job['id'],final=True)
                self.db.event('Парсинг и просмотр завершены. Временные записи удалены.',job['id'])
            return 0
        remaining=source['max_users']-job['collected']
        page_budget=200 if source['mode']=='authors' else max(100,source['max_users']//SCAN_PAGE_SIZE+20)
        if remaining<=0 or p.get('pages',0)>=page_budget:
            p['gather_done']=True
            self.db.update_job(job['id'],payload=p)
            return 0
        page=await self.query(job,'gather',source['ref'],source['mode'],p.get('cursor',0),min(SCAN_PAGE_SIZE,remaining))
        self.ensure_snapshot(job)
        if not self.db.running(job['id']):return 0
        people=list({person['user_id']:person for person in page.people[:SCAN_PAGE_SIZE]}.values())
        if people:
            ids=[person['user_id'] for person in people]
            known={row['user_id'] for row in self.db.all(
                'SELECT user_id FROM masslook_seen WHERE job_id=? AND user_id IN ('+','.join('?' for _ in ids)+')',
                [job['id'],*ids])}
            people=[person for person in people if person['user_id'] not in known]
        check=getattr(self.gateway,'story_candidates',None)
        candidates={};fresh=[];hits=0
        cached_people=cache_get_many(self.db,[person['user_id'] for person in people])
        for person in people:
            cached=cached_people.get(person['user_id'])
            if cached is None:fresh.append(person)
            else:candidates[person['user_id']]=cached;hits+=1
        if check and fresh:
            candidates.update(await self.query(job,'story_candidates',fresh))
        self.ensure_snapshot(job)
        if not self.db.running(job['id']):return 0
        if hits:self.db.execute('UPDATE jobs SET cache_hits=cache_hits+? WHERE id=?',(hits,job['id']))
        cache_negatives(self.db,[person['user_id'] for person in fresh if candidates.get(person['user_id']) is False])
        added=0;negative=0
        with self.db.connect() as c:
            for person in people:
                if added>=remaining:break
                if not c.execute('INSERT OR IGNORE INTO masslook_seen VALUES(?,?)',(job['id'],person['user_id'])).rowcount:continue
                added+=1
                if candidates.get(person['user_id']) is False:
                    negative+=1
                    c.execute("UPDATE people SET stories='[]',checked_at=? WHERE user_id=?",(now(),person['user_id']))
                    continue
                c.execute('''INSERT INTO people(user_id,name,username,peer,created_at,is_transient) VALUES(?,?,?,?,?,1)
                             ON CONFLICT(user_id) DO UPDATE SET name=excluded.name,username=excluded.username,peer=excluded.peer''',
                    (person['user_id'],person['name'],person.get('username'),person['peer'],now()))
                c.execute('INSERT OR IGNORE INTO job_people(job_id,user_id) VALUES(?,?)',(job['id'],person['user_id']))
            p['cursor']=page.cursor;p['pages']=p.get('pages',0)+1;p['phase']='check'
            p['gather_done']=bool(page.done or job['collected']+added>=source['max_users'])
            if job['source_id']:
                c.execute('UPDATE sources SET title=? WHERE id=?',(page.title,source['id']))
            elif p.get('source'):
                p['source']['title']=page.title
            c.execute('UPDATE jobs SET payload=?,collected=collected+?,checked=checked+?,message=?,retries=0,updated_at=? WHERE id=?',
                (json.dumps(p),added,negative,'Быстрая проверка наличия историй. Найденных авторов смотрим по одному.',now(),job['id']))
        return 0

    async def view(self, job):
        p=job['payload']
        if p.get('uncertain'):
            p['position']=p.get('position',0)+1
            p.pop('uncertain',None)
            self.db.update_job(job['id'],payload=p,message='Неподтверждённый просмотр пропущен. Повторный запрос не отправлен.')
            return p.get('delay',15)
        if p.get('phase')=='reactions':
            return await self.react(job)
        position=p.get('position',0)
        if position>=len(p['user_ids']):
            if job['kind']=='masslook':
                self.db.cleanup_masslook(job['id'],p['user_ids'])
                p['user_ids']=[];p['position']=0;p['phase']='check'
                p.pop('uncertain',None)
                self.db.update_job(job['id'],payload=p,message='Продолжаем поиск следующего автора с историями.')
                return 0
            self.db.update_job(job['id'],status='done',message='Просмотр выбранной аудитории завершён.')
            self.db.event('Задание просмотра завершено.',job['id'])
            return 0
        account=self.db.account()
        if not account:
            raise TelegramError('Аккаунт отключён.')
        budget=self.db.view_budget(account['user_id'])
        recent=budget['used']
        if recent>=VIEW_LIMIT_24H:
            deadline=self.db.view_limit_deadline(account['user_id'])
            self.db.update_job(job['id'],status='waiting',pause_reason='daily_limit',next_run=deadline,
                message=f'Внутренний лимит всего аккаунта: {recent}/{VIEW_LIMIT_24H} историй за 24 часа. Подтверждено: {budget["confirmed"]}; без подтверждения: {budget["unconfirmed"]}. Продолжим автоматически, когда освободится место.')
            return 0
        person=self.db.one('SELECT * FROM people WHERE user_id=?',(p['user_ids'][position],))
        count=0
        pending=False
        skip_reason='no_active'
        if person:
            if job['kind']=='masslook' and (person.get('checked_at') or 0)>=now()-30:
                stories=[s for s in json.loads(person['stories']) if s['expires']>now()]
            else:
                stories=await self.checked_stories(job,person)
            self.ensure_snapshot(job)
            if not self.db.running(job['id']):
                return 0
            premium=await self.query(job,'premium_for_person',person) if p.get('auto_react',False) and safety_state(self.db)['reactions_enabled'] else None
            self.ensure_snapshot(job)
            if not self.db.running(job['id']):
                return 0
            self.db.execute('UPDATE people SET stories=?,checked_at=? WHERE user_id=?',
                            (json.dumps(stories),now(),person['user_id']))
            seen=self.db.viewed_ids(account['user_id'],person['user_id'])
            ids=sorted({story['id'] for story in stories if story['id'] not in seen})[:min(200,VIEW_LIMIT_24H-recent)]
            if stories and not ids:
                confirmed=self.db.confirmed_viewed_ids(account['user_id'],person['user_id'])
                skip_reason='previous_unknown' if any(s['id'] not in confirmed for s in stories) else 'already_seen'
            if ids:
                p['uncertain']={'user_id':person['user_id'],'story_ids':ids}
                with self.db.connect() as c:
                    c.execute('UPDATE jobs SET payload=? WHERE id=?',(json.dumps(p),job['id']))
                    for story_id in ids:
                        c.execute('INSERT OR IGNORE INTO view_attempts VALUES(?,?,?,?)',
                                  (account['user_id'],person['user_id'],story_id,now()))
                if self.storage:
                    await self.storage.flush()
                self.ensure_snapshot(job)
                if not self.db.running(job['id']):
                    p.pop('uncertain',None)
                    with self.db.connect() as c:
                        for story_id in ids:
                            c.execute('DELETE FROM view_attempts WHERE account_id=? AND user_id=? AND story_id=?',(account['user_id'],person['user_id'],story_id))
                        c.execute('UPDATE jobs SET payload=? WHERE id=?',(json.dumps(p),job['id']))
                    return 0
                try:
                    require_active(self.db)
                    require_open(self.db)
                    accepted=await self.gateway.register_views(person,ids)
                    if accepted is not True:raise ViewNotConfirmedError('Telegram не подтвердил просмотр. Счётчик не увеличен.')
                    self.ensure_snapshot(job)
                    logging.getLogger('uvicorn.error.story_cloud').info(
                        'telegram_view_rpc_acknowledged method=ReadStories count=%s slot=%s',len(ids),getattr(self.db,'slot',1))
                except (FloodWaitError,FloodPremiumWaitError,WorkWindowClosed):
                    p.pop('uncertain',None)
                    self.db.update_job(job['id'],payload=p)
                    with self.db.connect() as c:
                        for story_id in ids:
                            c.execute('DELETE FROM view_attempts WHERE account_id=? AND user_id=? AND story_id=?',
                                      (account['user_id'],person['user_id'],story_id))
                    raise
                except ViewNotConfirmedError as exc:
                    self.ensure_snapshot(job)
                    p['last_view_error']=view_diagnostic(exc,'view_ack')
                    p.pop('uncertain',None)
                    p['position']=position+1
                    with self.db.connect() as c:
                        # Keep attempted IDs even for a negative/malformed ACK.
                        # A later task must not silently resend the same effect.
                        c.execute("UPDATE jobs SET status=CASE WHEN status='running' THEN 'waiting' ELSE status END,payload=?,unconfirmed=unconfirmed+1,next_run=MAX(next_run,?),message=CASE WHEN status='running' THEN ? ELSE message END,updated_at=? WHERE id=?",
                            (json.dumps(p),now()+p.get('delay',5),str(exc)+' Попытка пропущена; очередь продолжится автоматически.',now(),job['id']))
                    effect_failed(self.db,exc)
                    return 0
                except BaseException as exc:
                    if isinstance(exc,SnapshotError):raise
                    if isinstance(exc,asyncio.CancelledError) and self.storage and (
                            not self.storage.ready or job.get('_restore_generation')!=getattr(self.storage,'restore_generation',0)):raise
                    self.ensure_snapshot(job)
                    diagnostic=view_diagnostic(exc,'view_rpc')
                    if self.db.running(job['id']):
                        p['last_view_error']=diagnostic
                        p['uncertain']['counted']=True
                        self.db.update_job(job['id'],status='waiting',payload=p,next_run=now()+p.get('delay',5),
                            unconfirmed=job.get('unconfirmed',0)+1,message=f'Просмотр не подтверждён: {diagnostic["code"]} ({diagnostic["exception_type"]}). Попытка будет пропущена без повтора.')
                    if isinstance(exc,Exception):effect_failed(self.db,exc)
                    raise
                with self.db.connect() as c:
                    p['last_view_ok_at']=now()
                    reaction_note=''
                    for story_id in ids:
                        c.execute('INSERT OR IGNORE INTO views VALUES(?,?,?,?)',
                                  (account['user_id'],person['user_id'],story_id,now()))
                        c.execute('DELETE FROM view_attempts WHERE account_id=? AND user_id=? AND story_id=?',
                                  (account['user_id'],person['user_id'],story_id))
                    current=c.execute('SELECT status FROM jobs WHERE id=?',(job['id'],)).fetchone()
                    decision=('disabled' if not p.get('auto_react',False) or not safety_state(self.db)['reactions_enabled'] else 'cancelled')
                    if p.get('auto_react',False) and safety_state(self.db)['reactions_enabled'] and current and current['status'] in ('running','paused'):
                        sequence_key='reaction_author_sequence:'+account['user_id']
                        c.execute('INSERT INTO runtime VALUES(?,1) ON CONFLICT(key) DO UPDATE SET value=value+1',(sequence_key,))
                        sequence=c.execute('SELECT value FROM runtime WHERE key=?',(sequence_key,)).fetchone()['value']
                        premium_sequence=0
                        if premium is True:
                            premium_key='reaction_premium_sequence:'+account['user_id']
                            c.execute('INSERT INTO runtime VALUES(?,1) ON CONFLICT(key) DO UPDATE SET value=value+1',(premium_key,))
                            premium_sequence=c.execute('SELECT value FROM runtime WHERE key=?',(premium_key,)).fetchone()['value']
                        plan=author_reaction(sequence,premium,premium_sequence)
                        eligible=[s for s in stories if s['id'] in ids and not s.get('has_reaction')]
                        already_reacted=any(s.get('has_reaction') and s['expires']>now() for s in stories)
                        reserved=bool(plan) and author_used(self.db,account['user_id'],person['user_id'],include_pending=True,connection=c)
                        if plan and eligible and not already_reacted and not reserved:
                            story=max(eligible,key=lambda s:s['id'])
                            inserted=c.execute('INSERT OR IGNORE INTO reaction_tasks(account_id,user_id,story_id,job_id,status,expires,updated_at,emoji,author_policy) VALUES(?,?,?,?,?,?,?,?,?)',
                                      (account['user_id'],person['user_id'],story['id'],job['id'],'pending',story['expires'],now(),*plan))
                            decision='planned' if inserted.rowcount else 'previous_record'
                        elif already_reacted or reserved:
                            decision='existing_reaction' if already_reacted else 'author_recent'
                            reaction_note='Этому автору уже оставлена или запланирована реакция; повтор за 24 часа пропущен.'
                        elif premium is None:
                            decision='premium_unknown'
                            reaction_note='Статус Premium не подтверждён; реакция пропущена.'
                        elif premium is True and not plan:
                            decision='premium_rule'
                            reaction_note='Premium: этот автор не выбран правилом каждого третьего.'
                        else:decision='unavailable'
                        pending=bool(c.execute("SELECT 1 FROM reaction_tasks WHERE job_id=? AND user_id=? AND status='pending'",
                                               (job['id'],person['user_id'])).fetchone())
                    reaction_decision(self.db,job['id'],decision,connection=c)
                    count=len(ids)
                    p.pop('uncertain',None)
                    if pending:
                        p['phase']='reactions'
                        p['reaction_user']=person['user_id']
                    else:
                        p['position']=position+1
                    c.execute('UPDATE jobs SET payload=?,checked=checked+?,viewed=viewed+?,viewed_users=viewed_users+1,message=?,updated_at=? WHERE id=?',
                              (json.dumps(p),int(job['kind']!='masslook'),count,'Просмотры подтверждены Telegram. '+('Отправляем выбранную реакцию.' if pending else reaction_note or 'Продолжаем просмотр.'),now(),job['id']))
                effect_succeeded(self.db)
                return 3 if pending else p['delay']
        p['position']=position+1
        skips=p.setdefault('skip_counts',{})
        skips[skip_reason]=skips.get(skip_reason,0)+1
        reasons={'previous_unknown':'Истории ранее запрашивались без подтверждения. Повторный запрос пропущен.',
                 'already_seen':'Истории уже подтверждённо просмотрены этим аккаунтом. Повтор пропущен.',
                 'no_active':'Новых доступных активных историй нет.'}
        self.db.update_job(job['id'],payload=p,checked=job['checked']+int(job['kind']!='masslook'),viewed=job['viewed']+count,
                           message=reasons[skip_reason])
        return p['delay']

    async def react(self,job):
        p=job['payload']
        task=self.db.one("SELECT * FROM reaction_tasks WHERE job_id=? AND user_id=? AND status='pending' ORDER BY story_id LIMIT 1",
                         (job['id'],p['reaction_user']))
        if not task:
            p['position']=p.get('position',0)+1
            if job['kind']=='masslook':p['phase']='view'
            else:p.pop('phase',None)
            p.pop('reaction_user',None)
            self.db.update_job(job['id'],payload=p,message='Переходим к следующему пользователю.')
            return p['delay']
        person=self.db.one('SELECT * FROM people WHERE user_id=?',(task['user_id'],))
        if not safety_state(self.db)['reactions_enabled']:
            finish_reaction(self.db,task,'disabled','Автореакции отключены владельцем.')
            return 0
        if task['expires']<=now():
            finish_reaction(self.db,task,'expired','История истекла.')
            return 0
        if author_used(self.db,task['account_id'],task['user_id'],exclude_story_id=task['story_id']):
            finish_reaction(self.db,task,'author_recent','Этому автору уже отправлялась реакция за последние 24 часа.')
            return 0
        pacing=pacing_budget(self.db)
        if not pacing['available']:
            self.db.update_job(job['id'],status='waiting',pause_reason='reaction_rate',next_run=pacing['next_available_at'],message=wait_message(pacing))
            return 0
        premium=await self.query(job,'premium_for_person',person) if person else None
        self.ensure_snapshot(job)
        if not self.db.running(job['id']):
            return 0
        key=(task['account_id'],task['user_id'],task['story_id'])
        # Preserve decisions already queued by v2; new v3 plans use a distinct tag.
        eligible=premium is False or (premium is True and task['author_policy'] in ('alternating','premium_third'))
        if not eligible or task['expires']<=now():
            message='История истекла.' if task['expires']<=now() else 'Статус Premium не подтверждён или автор не выбран правилом чередования.'
            finish_reaction(self.db,task,'expired' if task['expires']<=now() else 'policy_changed',message)
            return 3
        budget=self.db.reaction_budget(task['account_id'])
        if not budget['remaining']:
            self.db.update_job(job['id'],status='waiting',pause_reason='daily_limit',next_run=budget['next_available_at'],
                message=f'Достигнут внутренний лимит аккаунта: {REACTION_LIMIT_24H} реакций за 24 часа. Продолжим автоматически после ожидания.')
            return 0
        attempt=reserve_attempt(self.db,task)
        if not attempt:return 0
        try:
            if self.storage:
                await self.storage.flush()
            self.ensure_snapshot(job)
            require_active(self.db)
            if not self.db.running(job['id']) or not safety_state(self.db)['reactions_enabled']:
                self.db.execute("UPDATE reaction_tasks SET status='pending' WHERE account_id=? AND user_id=? AND story_id=?",key)
                self.db.execute('DELETE FROM reaction_send_attempts WHERE id=?',(attempt,))
                return 0
            require_open(self.db)
            await self.gateway.react_story(person,task['story_id'],emoji=task['emoji'])
            self.ensure_snapshot(job)
        except WorkWindowClosed:
            self.db.execute("UPDATE reaction_tasks SET status='pending' WHERE account_id=? AND user_id=? AND story_id=?",key)
            self.db.execute('DELETE FROM reaction_send_attempts WHERE id=?',(attempt,))
            raise
        except (FloodWaitError,FloodPremiumWaitError):
            self.db.execute("UPDATE reaction_tasks SET status='pending' WHERE account_id=? AND user_id=? AND story_id=?",key)
            raise
        except BaseException as exc:
            known={'ReactionInvalidError','StoryIdInvalidError','StoryIdEmptyError','PeerIdInvalidError','UserPrivacyRestrictedError','ChatWriteForbiddenError','UserIsBlockedError'}
            if type(exc).__name__ in known:
                finish_reaction(self.db,task,'rejected','Telegram не разрешил реакцию на эту историю.',status='rejected')
                return 3
            if job.get('_restore_generation')==getattr(self.storage,'restore_generation',0):
                p['last_view_error']=view_diagnostic(exc,'reaction_rpc')
                finish_reaction(self.db,task,'uncertain','Результат реакции не подтверждён. Повторная отправка исключена.',status='uncertain')
                if self.db.running(job['id']):
                    self.db.update_job(job['id'],status='waiting',payload=p,next_run=now()+p.get('delay',5),
                        message='Результат реакции не подтверждён. Пропустим её автоматически без повторной отправки.')
            if isinstance(exc,Exception):effect_failed(self.db,exc,kind='reaction')
            raise
        with self.db.connect() as c:
            c.execute("UPDATE reaction_tasks SET status='done',message='',updated_at=? WHERE account_id=? AND user_id=? AND story_id=?",(now(),*key))
            c.execute('UPDATE jobs SET reacted=reacted+1,message=?,updated_at=? WHERE id=?',(f'Реакция {task["emoji"]} отправлена.',now(),job['id']))
            reaction_decision(self.db,job['id'],'sent',connection=c)
        logging.getLogger('uvicorn.error.story_cloud').info(
            'telegram_reaction_rpc_acknowledged slot=%s',getattr(self.db,'slot',1))
        effect_succeeded(self.db,kind='reaction')
        return 3
