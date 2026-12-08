"""Remove cards while retaining durable effect and upload idempotency records."""
from .db import now
from .source_store import SourceStoreError


def _hide_jobs(c, members, params):
    c.execute(f"""UPDATE jobs SET hidden=1,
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
