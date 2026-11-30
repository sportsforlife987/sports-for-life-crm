"""Verified task counters and opportunity status; read-only upstream calls."""
import json
import time
from collections import Counter
from datetime import datetime, timezone

TASK_COLUMNS = {'Phone Call': 'Phone Call Count',
                'Lead Phone Call Follow Up': 'Lead Phone Follow UpTask Count'}
COLUMNS = set(TASK_COLUMNS.values()) | {'Counter', 'Status8'}
REFRESH_SECONDS = 15 * 60
PAGE_SIZE = 1000


def initialize(con):
    con.execute('CREATE TABLE IF NOT EXISTS enrichment_tasks(task_id TEXT PRIMARY KEY,prospect_id TEXT,task_type TEXT,status INTEGER)')
    con.execute('CREATE INDEX IF NOT EXISTS enrichment_task_lead ON enrichment_tasks(prospect_id)')
    con.execute('CREATE TABLE IF NOT EXISTS task_counts(prospect_id TEXT PRIMARY KEY,phone INTEGER,followup INTEGER)')
    con.execute('CREATE TABLE IF NOT EXISTS opportunity_records(activity_id TEXT PRIMARY KEY,prospect_id TEXT,rank TEXT,status TEXT)')
    con.execute('CREATE TABLE IF NOT EXISTS opportunity_latest(prospect_id TEXT PRIMARY KEY,activity_id TEXT,rank TEXT,status TEXT)')


def request(keys, call, endpoint, body=None, stop=None):
    for attempt in range(5):
        try:
            return call(keys, endpoint, body) if body is not None else call(keys, endpoint)
        except Exception as error:
            detail = str(getattr(error, 'detail', '')).lower()
            retry = isinstance(error, OSError) or any(s in detail for s in ('rate limit', 'could not read', 'http 500', 'http 502', 'http 503'))
            if not retry or attempt == 4 or getattr(error, 'retry_exhausted', False):
                raise
            if stop is not None and stop.wait(2 ** (attempt + 1)):
                return None
            if stop is None:
                time.sleep(2 ** (attempt + 1))


def task_record(source, type_id):
    if str((source.get('TaskType') or {}).get('Id', '')).casefold() != type_id.casefold():
        raise ValueError('Task type filter was not honored; counters were not changed.')
    if not source.get('UserTaskId'):
        raise ValueError('Task has no identity; counters were not changed.')
    standalone = source.get('RelatedEntity') == 0 and not source.get('RelatedEntityId')
    if not standalone and (not source.get('RelatedEntityId') or source.get('RelatedEntity') != 1):
        raise ValueError('Task has no verified lead association; counters were not changed.')
    if type(source.get('StatusCode')) is not int:
        raise ValueError('Task has no valid status; counters were not changed.')
    return (source['UserTaskId'].casefold(), (source.get('RelatedEntityId') or '').casefold(), source['StatusCode'])


def opportunity_record(source):
    if str(source.get('ActivityEvent')) != '12000' or not source.get('ProspectActivityId') or not source.get('RelatedProspectId') or not source.get('CreatedOn'):
        raise ValueError('Opportunity has no verified activity or lead association.')
    status = source.get('Status') or ''
    if status not in ('', 'Open', 'Won', 'Lost'):
        raise ValueError('Opportunity status definitions changed; mapping was not changed.')
    activity_id = source['ProspectActivityId'].casefold()
    rank = '|'.join((source['CreatedOn'], source.get('ModifiedOn') or source['CreatedOn'], activity_id))
    return (activity_id, source['RelatedProspectId'].casefold(), rank, status)


def fetch_pages(keys, call, body_for_offset, parse, stop, progress, label):
    """Require unique IDs and the endpoint's final total before publishing zeros."""
    records = {}
    offset = 0
    previous_total = 0
    for _ in range(10000):
        if stop.is_set():
            return None
        endpoint, body = body_for_offset(offset)
        value = request(keys, call, endpoint, body, stop)
        if stop.is_set():
            return None
        if not isinstance(value, dict) or not isinstance(value.get('List'), list) or type(value.get('RecordCount')) is not int:
            raise ValueError(f'Unexpected {label} response; previous values were preserved.')
        total = value['RecordCount']
        rows = value['List']
        if total < previous_total:
            raise ValueError(f'{label} records changed during pagination. Retry the sync.')
        previous_total = total
        for source in rows:
            record = parse(source)
            if record[0] in records:
                raise ValueError(f'{label} pagination repeated a record; previous values were preserved.')
            records[record[0]] = record
        offset += len(rows)
        progress(f'Mapping {label} · {offset:,} of {total:,}')
        if offset == total:
            return list(records.values())
        if offset > total or not rows:
            raise ValueError(f'{label} pagination is incomplete; previous values were preserved.')
        if stop.wait(.4):
            return None
    raise ValueError(f'{label} safety page limit reached.')


def fetch_snapshot(keys, call, started, stop, progress):
    catalog = request(keys, call, 'Task.svc/RetrieveTaskType', stop=stop)
    if stop.is_set():
        return None
    if not isinstance(catalog, list):
        raise ValueError('Task type definitions are unavailable.')
    tasks = []
    for name in TASK_COLUMNS:
        matches = [r for r in catalog if r.get('Name') == name and r.get('Id')]
        if len(matches) != 1:
            raise ValueError(f'The {name} task type could not be identified unambiguously.')
        type_id = matches[0]['Id']
        def body(offset):
            return 'Task.svc/Retrieve', {
                'Parameter': {'LookupName': 'TaskType', 'LookupValue': type_id, 'StatusCode': -1},
                'Paging': {'Offset': offset, 'RowCount': PAGE_SIZE},
                'Sorting': {'ColumnName': 'CreatedOn', 'Direction': '0'}}
        rows = fetch_pages(keys, call, body, lambda r: task_record(r, type_id), stop, progress, name + ' tasks')
        if rows is None:
            return None
        tasks.extend((task_id, pid, name, status) for task_id, pid, status in rows)
    def body(offset):
        return 'ProspectActivity.svc/CustomActivity/RetrieveByActivityEvent', {
            'Parameter': {'FromDate': '1900-01-01 00:00:00', 'ToDate': '2100-01-01 00:00:00',
                          'ActivityEvent': 12000, 'RemoveEmptyValue': False},
            'Paging': {'PageIndex': offset // PAGE_SIZE + 1, 'PageSize': PAGE_SIZE},
            'Sorting': {'ColumnName': 'CreatedOn', 'Direction': 0}}
    opportunities = fetch_pages(keys, call, body, opportunity_record, stop, progress, 'opportunities')
    return None if opportunities is None else (tasks, opportunities)


def project(con, prospect_id, row):
    ready = con.execute("SELECT value FROM sync_meta WHERE key='enrichment_snapshot_started_at'").fetchone()
    if ready:
        # A lead created after this snapshot has unknown task coverage until the next scan.
        from backend import live_crm
        if not row.get('Created On') or row['Created On'] <= live_crm.api_date(ready[0]):
            counts = con.execute('SELECT phone,followup FROM task_counts WHERE prospect_id=?', (prospect_id,)).fetchone()
            phone, followup = tuple(counts) if counts else (0, 0)
            row.update({'Phone Call Count': phone, 'Lead Phone Follow UpTask Count': followup, 'Counter': phone + followup})
    opportunity = con.execute('SELECT status FROM opportunity_latest WHERE prospect_id=?', (prospect_id,)).fetchone()
    if opportunity:
        row['Status8'] = opportunity[0]


def publish(live, tasks, opportunities, started):
    """Replace a complete snapshot and append changed projections in one transaction."""
    if len({r[0] for r in tasks}) != len(tasks) or len({r[0] for r in opportunities}) != len(opportunities):
        raise ValueError('Source snapshot contains duplicate identities.')
    with live.connect() as con:
        initialize(con)
        con.execute('DELETE FROM enrichment_tasks')
        con.executemany('INSERT INTO enrichment_tasks VALUES(?,?,?,?)', tasks)
        con.execute('DELETE FROM task_counts')
        con.execute("INSERT INTO task_counts SELECT prospect_id,SUM(task_type='Phone Call'),SUM(task_type='Lead Phone Call Follow Up') FROM enrichment_tasks WHERE prospect_id<>'' GROUP BY prospect_id")
        con.execute('DELETE FROM opportunity_records')
        con.executemany('INSERT INTO opportunity_records VALUES(?,?,?,?)', opportunities)
        con.execute('DELETE FROM opportunity_latest')
        con.execute('INSERT INTO opportunity_latest SELECT prospect_id,activity_id,rank,status FROM (SELECT *,ROW_NUMBER() OVER(PARTITION BY prospect_id ORDER BY rank DESC) AS position FROM opportunity_records) WHERE position=1')
        con.execute('INSERT OR REPLACE INTO sync_meta VALUES(?,?)', ('enrichment_snapshot_started_at', started.isoformat()))
        sources = [json.loads(r[0]) for r in con.execute('SELECT payload FROM api_records')]
        batch = con.execute('INSERT INTO batches(name,imported_at,rows) VALUES(?,?,0)', ('Task counts and opportunity status mapping', datetime.now(timezone.utc).isoformat())).lastrowid
        live.ingest(sources, batch, connection=con)
        con.execute('INSERT OR REPLACE INTO sync_meta VALUES(?,?)', ('enrichment_completed_at', datetime.now(timezone.utc).isoformat()))
        report = {'tasks': dict(Counter(r[2] for r in tasks)), 'task_states': dict(Counter(str(r[3]) for r in tasks)),
                  'unlinked_tasks_excluded':sum(not r[1] for r in tasks),
                  'opportunities': len(opportunities), 'opportunity_leads': con.execute('SELECT COUNT(*) FROM opportunity_latest').fetchone()[0]}
        con.execute('INSERT OR REPLACE INTO sync_meta VALUES(?,?)', ('enrichment_coverage', json.dumps(report)))
    return report


def sync(live, keys, call, started):
    previous = live.metadata_value('enrichment_completed_at')
    if previous and (started - datetime.fromisoformat(previous)).total_seconds() < REFRESH_SECONDS:
        return True
    result = fetch_snapshot(keys, call, started, live.STOP, lambda message: live.STATE.update(message=message))
    if result is None or live.STOP.is_set():
        return False
    publish(live, *result, started)
    return True
