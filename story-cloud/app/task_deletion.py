"""Remove cards while retaining durable effect and upload idempotency records."""
from .db import now
from .source_store import SourceStoreError
from .task_reports import bump


def _hide_jobs(c, members, params):
    for row in c.execute(f"SELECT job_id,COUNT(*) n FROM reaction_tasks WHERE status='pending' "
                         f"AND job_id IN (SELECT id FROM jobs WHERE {members}) GROUP BY job_id",params).fetchall():
        bump(None,row['job_id'],'cancelled',connection=c,count=row['n'])
    c.execute(f"""UPDATE jobs SET hidden=1,report_failed=CASE WHEN status='failed' THEN 1 ELSE report_failed END,
        status=CASE WHEN status IN ('queued','running','waiting','paused','failed') THEN 'cancelled' ELSE status END,
        updated_at=? WHERE {members}""",(now(),*params))
    # Only known-unsent work can be discarded. Sending/uncertain/done/rejected
    # tasks and the independent send-attempt journal remain quota evidence.
    c.execute(f"""UPDATE reaction_tasks SET status='skipped',message='Задание удалено из списка.',
        updated_at=? WHERE status='pending' AND job_id IN (SELECT id FROM jobs WHERE {members})""",
        (now(),*params))


def hide_task(db,task_id):
    with db.connect() as c:
        c.execute('BEGIN IMMEDIATE')
        row=c.execute('SELECT hidden FROM masslook_tasks WHERE id=?',(task_id,)).fetchone()
        if not row:raise SourceStoreError('Задание не найдено.',404)
        if row['hidden']:return {'ok':True,'replayed':True}
        c.execute("UPDATE masslook_tasks SET hidden=1,status='cancelled',updated_at=? WHERE id=?",(now(),task_id))
        _hide_jobs(c,'id IN (SELECT job_id FROM masslook_task_jobs WHERE task_id=?)',(task_id,))
    db.cleanup_terminal_masslook()
    return {'ok':True,'replayed':False}


def hide_job(db,job_id):
    with db.connect() as c:
        c.execute('BEGIN IMMEDIATE')
        row=c.execute('SELECT hidden FROM jobs WHERE id=?',(job_id,)).fetchone()
        if not row:raise SourceStoreError('Задание не найдено.',404)
        if c.execute('SELECT 1 FROM masslook_task_jobs WHERE job_id=?',(job_id,)).fetchone():
            raise SourceStoreError('Удаляйте задание вместе со всем файлом чатов.',409)
        if row['hidden']:return {'ok':True,'replayed':True}
        _hide_jobs(c,'id=?',(job_id,))
    db.cleanup_terminal_masslook()
    return {'ok':True,'replayed':False}


def bulk_control(db,items,action):
    """Validate the entire account-local selection before changing any card."""
    if action not in ('pause','delete') or not 1<=len(items)<=100:
        raise SourceStoreError('Выберите от 1 до 100 карточек и действие.')
    keys=[(item['kind'],item['id']) for item in items]
    if len(set(keys))!=len(keys) or any(kind not in ('task','job') for kind,_ in keys):
        raise SourceStoreError('В выборе есть повторы или неизвестный тип задания.')
    changed=0;affected=0
    with db.connect() as c:
        c.execute('BEGIN IMMEDIATE')
        targets=[]
        for kind,identifier in keys:
            table='masslook_tasks' if kind=='task' else 'jobs'
            row=c.execute(f'SELECT hidden FROM {table} WHERE id=?',(identifier,)).fetchone()
            if not row or (row['hidden'] and action!='delete'):
                raise SourceStoreError('Часть выбранных заданий не найдена. Обновите список.',404)
            if kind=='job' and c.execute('SELECT 1 FROM masslook_task_jobs WHERE job_id=?',(identifier,)).fetchone():
                raise SourceStoreError('Выбирайте карточку файла целиком, а не его отдельный чат.',409)
            if not row['hidden']:targets.append((kind,identifier))
        for kind,identifier in targets:
            members='id IN (SELECT job_id FROM masslook_task_jobs WHERE task_id=?)' if kind=='task' else 'id=?'
            if action=='delete':
                _hide_jobs(c,members,(identifier,))
                if kind=='task':
                    c.execute("UPDATE masslook_tasks SET hidden=1,status='cancelled',updated_at=? WHERE id=?",(now(),identifier))
                affected+=1
            else:
                n=c.execute(f"UPDATE jobs SET status='paused',pause_reason='manual',message='Задание приостановлено пользователем.',updated_at=? "
                            f"WHERE {members} AND hidden=0 AND status IN ('queued','running','waiting')",(now(),identifier)).rowcount
                if n and kind=='task':
                    c.execute("UPDATE masslook_tasks SET status='paused',updated_at=? WHERE id=?",(now(),identifier))
                changed+=n;affected+=int(bool(n))
    if action=='delete':db.cleanup_terminal_masslook()
    return {'ok':True,'action':action,'selected':len(keys),'affected':affected,'changed_jobs':changed}
