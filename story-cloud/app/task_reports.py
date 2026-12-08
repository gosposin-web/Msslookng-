"""Explain future reaction decisions and compare account-local chat runs."""
import csv
import io
import json

from .db import now

REACTION_REASONS = {
    'disabled': 'Автореакции выключены',
    'premium_rule': 'Premium: автор не выбран правилом каждого третьего',
    'premium_unknown': 'Статус Premium не подтверждён',
    'author_recent': 'Этому автору уже оставлена или запланирована реакция',
    'existing_reaction': 'На истории уже есть реакция',
    'previous_record': 'Для этой истории уже сохранён результат реакции',
    'unavailable': 'Нет подходящей истории для реакции',
    'cancelled': 'Задание остановлено после отправки просмотра',
    'planned': 'Реакций запланировано',
    'expired': 'История истекла до реакции',
    'policy_changed': 'Перед отправкой статус автора не подошёл под правило',
    'rejected': 'Telegram отклонил реакцию',
    'uncertain': 'Результат реакции неизвестен — повтор исключён',
    'sent': 'Реакций подтверждено',
}


def reaction_stats(value):
    try:
        data = json.loads(value) if isinstance(value, str) else value
    except (ValueError, TypeError):
        return {}
    if not isinstance(data, dict):
        return {}
    return {k: data[k] for k in REACTION_REASONS if type(data.get(k)) is int and data[k] > 0}


def bump(db, job_id, reason, *, connection=None, count=1):
    if reason not in REACTION_REASONS or type(count) is not int or count < 1:
        raise ValueError('Unknown reaction decision')
    path = '$.' + reason
    sql = "UPDATE jobs SET reaction_stats=json_set(reaction_stats,?,COALESCE(json_extract(reaction_stats,?),0)+?) WHERE id=?"
    args = (path, path, count, job_id)
    if connection is not None:
        connection.execute(sql, args)
    else:
        db.execute(sql, args)


def finish_reaction(db, task, reason, message, *, status='skipped'):
    with db.connect() as c:
        changed = c.execute("UPDATE reaction_tasks SET status=?,message=?,updated_at=? WHERE account_id=? "
                            "AND user_id=? AND story_id=? AND status IN ('pending','sending')",
                            (status, message, now(), task['account_id'], task['user_id'], task['story_id'])).rowcount
        if changed:
            bump(db, task['job_id'], reason, connection=c)
    return bool(changed)


def chat_report(db, *, sort='yield', offset=0, limit=25, _connection=None):
    sorts = {'yield': 'story_percent DESC,checked DESC', 'checks': 'checked DESC',
             'errors': 'errors DESC,checked DESC', 'repeats': 'cache_hits DESC',
             'queries': 'query_count DESC', 'time': 'work_ms DESC'}
    if sort not in sorts or type(offset) is not int or not 0 <= offset <= 2147483647 or not 1 <= limit <= 50:
        raise ValueError('Некорректные параметры отчёта.')
    if _connection is None:
        with db.connect() as c:
            c.execute('BEGIN')
            return chat_report(db,sort=sort,offset=offset,limit=limit,_connection=c)
    common = '''WITH runs AS (
        SELECT j.*,COALESCE(s.ref,json_extract(j.payload,'$.source.ref'),m.ref) ref
        FROM jobs j LEFT JOIN sources s ON s.id=j.source_id
        LEFT JOIN masslook_task_jobs m ON m.job_id=j.id WHERE j.kind='masslook'
        ), stats AS (
        SELECT ref,COUNT(*) runs,SUM(report_failed=1 OR status='failed') errors,
        SUM(checked) checked,SUM(found) found,SUM(viewed) viewed,SUM(reacted) reacted,
        SUM(query_count) query_count,SUM(cache_hits) cache_hits,SUM(work_ms) work_ms,
        SUM(metrics_started_at>0) tracked_runs,
        SUM(CASE WHEN metrics_started_at>0 THEN MAX(0,checked-metrics_base_checked) ELSE 0 END) tracked_checks,
        MAX(updated_at) last_run_at,
        CASE WHEN SUM(checked)>0 THEN ROUND(100.0*SUM(found)/SUM(checked),2) ELSE 0 END story_percent
        FROM runs WHERE ref IS NOT NULL GROUP BY ref)
    '''
    total = _connection.execute(common + 'SELECT COUNT(*) n FROM stats').fetchone()['n']
    rows = [dict(r) for r in _connection.execute(common + 'SELECT * FROM stats ORDER BY ' + sorts[sort] + ',ref LIMIT ? OFFSET ?',
                                                (limit, offset))]
    for row in rows:
        row['checks_per_minute'] = (round(60000 * row['tracked_checks'] / row['work_ms'], 2)
                                    if row['tracked_checks'] and row['work_ms'] else None)
    return {'rows': rows, 'total': total, 'sort': sort, 'offset': offset, 'limit': limit,
            'includes_hidden': True, 'metrics_note': 'Запросы, кэш и время учитываются с этого обновления. '
            'Доля историй рассчитана по проверкам во всех запусках, включая удалённые карточки.'}


def report_csv(db, *, sort='yield'):
    out = io.StringIO(); writer = csv.writer(out)
    columns = ['ref', 'runs', 'checked', 'found', 'story_percent', 'viewed', 'reacted',
               'query_count', 'cache_hits', 'work_ms', 'tracked_runs', 'errors']
    writer.writerow(columns)
    offset = 0
    with db.connect() as c:
        c.execute('BEGIN')
        while True:
            data = chat_report(db, sort=sort, offset=offset, limit=50,_connection=c)
            for row in data['rows']:
                values = [row[k] for k in columns]
                # Spreadsheet formulas are never emitted from user-provided refs.
                ref = str(values[0])
                values[0] = "'" + ref if ref.startswith(('=', '+', '-', '@', '\t', '\r', '\n')) else ref
                writer.writerow(values)
            offset += len(data['rows'])
            if offset >= data['total'] or not data['rows']:
                return out.getvalue().encode('utf-8-sig')
