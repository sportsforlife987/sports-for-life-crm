"""API-only CRM history. Reference workbook records never enter this database."""
import hashlib
import json
import threading
import time
import csv
from contextlib import nullcontext
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal, InvalidOperation
from datetime import datetime, timedelta, timezone

from backend import crm_store
from backend import crm_enrichment

DB = crm_store.ROOT / 'local_data' / 'live_crm.sqlite3'
LOCK = threading.Lock()
STOP = threading.Event()
STATE = {'state': 'idle', 'message': 'Live sync is off. Showing saved data. Click the connection button to start.', 'pages': 0, 'fetched': 0}
PAGE_SIZE = 1000
HOSTED_PAGE_SIZE = 50


def bounded_results(pool, function, values):
    """Keep only three remote requests queued; do not fan out an entire backfill."""
    values=iter(values);pending=[]
    for _ in range(3):
        try:pending.append(pool.submit(function,next(values)))
        except StopIteration:break
    while pending:
        yield pending.pop(0).result()
        try:pending.append(pool.submit(function,next(values)))
        except StopIteration:pass


FIELD_MAP = {
    'Lead Number': 'ProspectAutoId', 'First Name': 'FirstName', 'Last Name': 'LastName',
    'Phone Number': 'Phone', 'Lead Source': 'Source', 'Source Campaign': 'SourceCampaign',
    'Sports': 'mx_Sport', 'Location': 'mx_Location', 'Created On': 'CreatedOn',
    'Owner': 'OwnerIdEmailAddress', 'Interaction Type': 'mx_Interaction_Type',
    'Phone Call Notes': 'mx_Phone_Call_Notes', 'Notes': 'Notes',
    'Book Trail Date Time': 'mx_Trial_Date', 'Stage': 'ProspectStage',
    'Modified On': 'ModifiedOn', 'Sport': 'mx_Sport',
    'Training Centre': 'mx_Training_Centre', 'Ad Name': 'mx_Ad_Name',
    'Ad Set Name': 'mx_Ad_Set_Name', 'Location9': 'mx_Location',
}
PHONE_MAP = {'Lead Outcome': 'mx_Custom_18',
             'Lead Connected Outcome': 'mx_Custom_21',
             'Lead Not Connected Outcome': 'mx_Custom_22',
             'Lead Follow Up Date Time': 'mx_Custom_20',
             'Serviceable': 'mx_Custom_15'}
PHONE_SPORT_FIELD = 'mx_Custom_13'
PHONE_MAPPING_VERSION = '3-sport'
TRIAL_MAP = {'Trail Status': 'Status', 'Feedback': 'mx_Custom_1',
             'Feedback Remarks': 'mx_Custom_2',
             'Trail Reschedule Date Time': 'mx_Custom_3',
             'Trail Followup Date Time': 'mx_Custom_4',
             'Notes3': 'ActivityEvent_Note'}
REGISTRATION_MAP = {'Registration Status': 'Status',
                    'Registration Follow Up Date': 'mx_Custom_4',
                    'Registration Not Done Reason': 'mx_Custom_5',
                    'Notes5': 'ActivityEvent_Note', 'Payment Status': 'mx_Custom_1',
                    'Payment Follow Up Date Time': 'mx_Custom_2',
                    'Total Amount Paid': 'mx_Custom_3'}
PAYMENT_MAP = {'Status': 'Status', 'Payment Follow Up': 'mx_Custom_2',
               'Notes7': 'ActivityEvent_Note', 'Total Amount Paid': 'mx_Custom_1'}
ACTIVITY_DATE_MAP = {'phone': 'ActivityDate', 'trial': 'ActivityDate2',
                     'registration': 'ActivityDate4', 'payment': 'ActivityDate6'}


def connect(snapshot=False):
    return crm_store.connect(DB, snapshot=snapshot)


def initialize():
    with connect() as con:
        if getattr(con, 'dialect', 'sqlite') == 'postgres' and {
            'sync_meta', 'api_records', 'phone_latest', 'trial_latest', 'trial_records',
            'activity_dates', 'registration_latest', 'payment_latest', 'enrichment_tasks',
            'task_counts', 'opportunity_records', 'opportunity_latest'} <= con.table_names():
            return
        con.execute('CREATE TABLE IF NOT EXISTS sync_meta(key TEXT PRIMARY KEY,value TEXT)')
        con.execute('CREATE TABLE IF NOT EXISTS api_records(lead_key TEXT PRIMARY KEY,digest TEXT,payload TEXT)')
        con.execute('CREATE TABLE IF NOT EXISTS phone_latest(prospect_id TEXT PRIMARY KEY,rank TEXT,payload TEXT)')
        con.execute('CREATE TABLE IF NOT EXISTS trial_latest(prospect_id TEXT PRIMARY KEY,rank TEXT,payload TEXT)')
        con.execute('CREATE TABLE IF NOT EXISTS trial_records(activity_id TEXT PRIMARY KEY,prospect_id TEXT,rank TEXT,payload TEXT)')
        con.execute('CREATE TABLE IF NOT EXISTS activity_dates(activity_id TEXT PRIMARY KEY,prospect_id TEXT,event INTEGER,activity_date TEXT)')
        con.execute('CREATE INDEX IF NOT EXISTS trial_prospect ON trial_records(prospect_id)')
        for prefix in ('registration', 'payment'):
            con.execute(f'CREATE TABLE IF NOT EXISTS {prefix}_latest(prospect_id TEXT PRIMARY KEY,rank TEXT,payload TEXT)')
        crm_enrichment.initialize(con)


def api_date(value):
    if not value:
        return ''
    try:
        date = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
        if date.tzinfo is None:
            date = date.replace(tzinfo=timezone.utc)
        return date.astimezone(crm_store.IST).replace(tzinfo=None).isoformat(timespec='seconds')
    except ValueError:
        return ''


def map_row(source):
    result = {h: '' for h in crm_store.HEADERS}
    for header, schema in FIELD_MAP.items():
        value = source.get(schema)
        if header in ('Created On', 'Modified On', 'Book Trail Date Time'):
            result[header] = api_date(value)
        else:
            result[header] = crm_store.clean_value(header, value)
    result['Phone Number'] = source.get('Phone') or source.get('Mobile') or ''
    result['Owner'] = source.get('OwnerIdEmailAddress') or source.get('OwnerIdName') or source.get('OwnerId') or ''
    return result


def ingest(rows, batch, connection=None):
    """Append a history record only when the API record actually changes."""
    with (connect() if connection is None else nullcontext(connection)) as con:
        added = 0
        for source in rows:
            row = map_row(source)
            prospect_id = str(source.get('ProspectID', '')).casefold()
            registration_amount = ''
            for table in ('phone_latest', 'trial_latest', 'registration_latest', 'payment_latest'):
                activity = con.execute(f'SELECT payload,rank FROM {table} WHERE prospect_id=?', (prospect_id,)).fetchone()
                if activity:
                    projection = json.loads(activity[0])
                    if table == 'registration_latest':
                        registration_amount = projection.get('Total Amount Paid', '')
                    row.update(projection)
                    date = con.execute('SELECT activity_date FROM activity_dates WHERE activity_id=? AND prospect_id=? AND event=?',
                                       (activity['rank'].split('|')[-1],prospect_id,
                                        {'phone_latest':200,'trial_latest':202,'registration_latest':201,'payment_latest':207}[table])).fetchone()
                    if date:
                        row[ACTIVITY_DATE_MAP[table.removesuffix('_latest')]] = date[0]
            if registration_amount not in ('', None):
                row['Total Amount Paid'] = registration_amount
            crm_enrichment.project(con, prospect_id, row)
            trial_done = con.execute("SELECT 1 FROM trial_records WHERE prospect_id=? AND json_extract(payload,'$.\"Trail Status\"')='Trail Done' LIMIT 1", (prospect_id,)).fetchone() is not None
            key = crm_store.identity(row['Lead Number'])
            if key is None:
                raise ValueError('LeadSquared returned a lead without a Lead Number; sync is incomplete.')
            # Ignore engagement counters not represented in this CRM projection.
            payload = json.dumps(row, ensure_ascii=False, sort_keys=True)
            digest = hashlib.sha256(payload.encode()).hexdigest()
            old = con.execute('SELECT digest FROM api_records WHERE lead_key=?', (key,)).fetchone()
            if old and old[0] == digest:
                if trial_done:
                    con.execute('UPDATE current SET trial_done=1 WHERE lead_key=? AND trial_done=0', (key,))
                continue
            raw_id = con.execute('INSERT INTO raw(batch_id,lead_key,created,modified,payload) VALUES(?,?,?,?,?)',
                                 (batch, key, row['Created On'], row['Modified On'], payload)).lastrowid
            con.execute('INSERT INTO current VALUES(?,?,?) ON CONFLICT(lead_key) DO UPDATE SET raw_id=excluded.raw_id,trial_done=MAX(current.trial_done,excluded.trial_done)', (key, raw_id, int(trial_done)))
            con.execute('INSERT OR REPLACE INTO api_records VALUES(?,?,?)',
                        (key, digest, json.dumps(source, ensure_ascii=False)))
            added += 1
        con.execute('UPDATE batches SET rows=rows+? WHERE id=?', (added, batch))
    return added


def sync_phone_calls(keys, call, started):
    projection = {**PHONE_MAP, 'Sports': PHONE_SPORT_FIELD}
    labels = {**PHONE_MAP, 'Sport': PHONE_SPORT_FIELD}
    return sync_activities(keys, call, started, 'phone', 200, 'Phone Call', projection,
                           labels, {'Lead Follow Up Date Time'})


def sync_trials(keys, call, started):
    labels = dict(TRIAL_MAP)
    labels.pop('Notes3')
    labels['Notes'] = 'ActivityEvent_Note'
    return sync_activities(keys, call, started, 'trial', 202, 'Trial', TRIAL_MAP,
                           labels, {'Trail Reschedule Date Time', 'Trail Followup Date Time'})


def sync_registrations(keys, call, started):
    labels = dict(REGISTRATION_MAP)
    labels.pop('Notes5')
    labels['Notes'] = 'ActivityEvent_Note'
    return sync_activities(keys, call, started, 'registration', 201, 'Registration',
                           REGISTRATION_MAP, labels,
                           {'Registration Follow Up Date', 'Payment Follow Up Date Time'})


def sync_payments(keys, call, started):
    labels = dict(PAYMENT_MAP)
    labels.pop('Notes7')
    labels['Notes'] = 'ActivityEvent_Note'
    return sync_activities(keys, call, started, 'payment', 207, 'Payment',
                           PAYMENT_MAP, labels, {'Payment Follow Up'})


def activity_value(header, value, date_fields):
    if header in date_fields:
        return api_date(value)
    if header == 'Total Amount Paid' and value not in ('', None):
        try:
            number = Decimal(str(value).replace(',', ''))
            if not number.is_finite():
                raise InvalidOperation
            return int(number) if number == number.to_integral_value() else float(number)
        except (InvalidOperation, ValueError, OverflowError):
            raise ValueError('An activity contains an invalid Total Amount Paid; mapping was not applied.') from None
    return '' if value is None else value


def sync_activities(keys, call, started, prefix, event, name, mapping, expected_labels, date_fields):
    """Latest recorded call by CreatedOn, then ModifiedOn and activity ID.

    Store one coherent activity projection. Never borrow an outcome from an
    older call when the latest call has a blank field. Publish only after every
    page succeeds. This is current enrichment, not reconstructed lead history.
    """
    catalog = call(keys, 'ProspectActivity.svc/ActivityTypes.Get')
    activity = next((a for a in catalog if a.get('ActivityEvent') == event), None)
    if not activity:
        raise ValueError(f'{name} activity metadata is unavailable.')
    properties = activity.get('ActivityProperties') or '{}'
    fields = json.loads(properties).get('FormMetaData', []) if isinstance(properties, str) else properties.get('FormMetaData', [])
    labels = {f.get('SchemaName'): f.get('DisplayName') for f in fields}
    if any(labels.get(schema) != label for label, schema in expected_labels.items()):
        raise ValueError(f'{name} field definitions changed; mapping was not applied.')
    watermark = metadata_value(prefix + '_completed_at')
    if prefix == 'phone' and metadata_value('phone_mapping_version') != PHONE_MAPPING_VERSION:
        watermark = None  # Re-read every existing activity when projection fields change.
    since = (datetime.fromisoformat(watermark)-timedelta(days=1)).strftime('%Y-%m-%d %H:%M:%S') if watermark else '1900-01-01 00:00:00'
    with connect() as con:
        con.execute(f'DROP TABLE IF EXISTS {prefix}_pending')
        con.execute(f'CREATE TABLE {prefix}_pending(prospect_id TEXT PRIMARY KEY,rank TEXT,payload TEXT)')
        con.execute(f'INSERT INTO {prefix}_pending SELECT * FROM {prefix}_latest')
        if prefix == 'trial':
            con.execute('DROP TABLE IF EXISTS trial_records_pending')
            con.execute('CREATE TABLE trial_records_pending(activity_id TEXT PRIMARY KEY,prospect_id TEXT,rank TEXT,payload TEXT)')
            con.execute('INSERT INTO trial_records_pending SELECT * FROM trial_records')
    for page in range(1, 10001):
        if STOP.is_set():
            return False
        value = call(keys, 'ProspectActivity.svc/CustomActivity/RetrieveByActivityEvent', {
            'Parameter': {'FromDate': since, 'ToDate': started.strftime('%Y-%m-%d %H:%M:%S'),
                          'ActivityEvent': event, 'RemoveEmptyValue': False},
            'Paging': {'PageIndex': page, 'PageSize': PAGE_SIZE},
            'Sorting': {'ColumnName': 'ModifiedOn', 'Direction': 0}})
        if STOP.is_set():
            return False
        # LeadSquared represents a valid empty activity result as List: null.
        # Only accept that envelope when the explicit count is exactly zero.
        if isinstance(value, dict) and type(value.get('RecordCount')) is int and value['RecordCount'] == 0 and 'List' in value and value['List'] is None:
            value = {**value, 'List': []}
        if not isinstance(value, dict) or not isinstance(value.get('List'), list):
            raise ValueError(f'Unexpected {name} API response.')
        rows = value['List']
        with connect() as con:
            for source in rows:
                if str(source.get('ActivityEvent')) != str(event) or not source.get('RelatedProspectId') or not source.get('ProspectActivityId') or not source.get('CreatedOn'):
                    raise ValueError(f'{name} record is missing its activity or lead identity.')
                rank = '|'.join((str(source['CreatedOn']), str(source.get('ModifiedOn') or source['CreatedOn']), str(source['ProspectActivityId'])))
                projection = {h: activity_value(h, source.get(s), date_fields) for h, s in mapping.items()}
                con.execute(f'INSERT INTO {prefix}_pending VALUES(?,?,?) ON CONFLICT(prospect_id) DO UPDATE SET rank=excluded.rank,payload=excluded.payload WHERE excluded.rank>={prefix}_pending.rank',
                            (str(source['RelatedProspectId']).casefold(), rank, json.dumps(projection, ensure_ascii=False)))
                if prefix == 'trial':
                    con.execute('INSERT OR REPLACE INTO trial_records_pending VALUES(?,?,?,?)',
                                (source['ProspectActivityId'], str(source['RelatedProspectId']).casefold(), rank, json.dumps(projection, ensure_ascii=False)))
        STATE.update(message=f'Mapping {name} details · page {page}')
        total = value.get('RecordCount')
        if len(rows) < PAGE_SIZE or (type(total) is int and page * PAGE_SIZE >= total):
            break
        if STOP.wait(.35):
            return False
    else:
        raise ValueError(f'{name} safety page limit reached.')
    if STOP.is_set():
        return False
    # Append enriched current snapshots, preserving all previous history and manual rows.
    with connect() as con:
        if prefix == 'trial':
            con.execute('DELETE FROM trial_records')
            con.execute('INSERT INTO trial_records SELECT * FROM trial_records_pending')
            con.execute('DELETE FROM trial_pending')
            con.execute('INSERT INTO trial_pending SELECT prospect_id,rank,payload FROM (SELECT prospect_id,rank,payload,ROW_NUMBER() OVER(PARTITION BY prospect_id ORDER BY rank DESC) AS position FROM trial_records) WHERE position=1')
        con.execute(f'DELETE FROM {prefix}_latest')
        con.execute(f'INSERT INTO {prefix}_latest SELECT * FROM {prefix}_pending')
        sources = [json.loads(r[0]) for r in con.execute('SELECT payload FROM api_records')]
        batch = con.execute('INSERT INTO batches(name,imported_at,rows) VALUES(?,?,0)',
                            (f'{name} activity mapping', started.astimezone(crm_store.IST).isoformat())).lastrowid
    ingest(sources, batch)
    with connect() as con:
        con.execute('INSERT OR REPLACE INTO sync_meta VALUES(?,?)', (prefix + '_completed_at', started.isoformat()))
        if prefix == 'phone':
            con.execute('INSERT OR REPLACE INTO sync_meta VALUES(?,?)', ('phone_mapping_version', PHONE_MAPPING_VERSION))
    return True


def sync_activity_dates(keys, call, started):
    """Explicit ActivityDate from the change endpoint, joined by exact activity ID."""
    watermark=metadata_value('activity_dates_completed_at')
    since=(datetime.fromisoformat(watermark)-timedelta(days=1)).strftime('%Y-%m-%d %H:%M:%S') if watermark else '1900-01-01 00:00:00'
    with connect() as con:
        con.execute('DROP TABLE IF EXISTS activity_dates_pending')
        con.execute('CREATE TABLE activity_dates_pending AS SELECT * FROM activity_dates')
        con.execute('CREATE UNIQUE INDEX activity_dates_pending_id ON activity_dates_pending(activity_id)')
    def fetch(page):
        if STOP.is_set(): return page,None
        value=call(keys,'ProspectActivity.svc/RetrieveActivityChange',{
            'Parameter':{'FromDate':since,'ToDate':started.strftime('%Y-%m-%d %H:%M:%S'),'ActivityEvents':[200,201,202,207]},
            'Paging':{'PageIndex':page,'PageSize':PAGE_SIZE}})
        return page,value
    def pages():
        first=fetch(1);yield first
        if first[1] is None:return
        total=first[1].get('RecordCount')
        if type(total)is int:
            last=(total+PAGE_SIZE-1)//PAGE_SIZE
            if last>10000:raise ValueError('Activity-date safety page limit reached.')
            with ThreadPoolExecutor(max_workers=3)as pool:
                for result in bounded_results(pool,fetch,range(2,last+1)):
                    yield result
                    if STOP.is_set():return
        elif len(first[1].get('Activities',[]))>=PAGE_SIZE:
            for page in range(2,10001):
                result=fetch(page);yield result
                if result[1] is None or len(result[1].get('Activities',[]))<PAGE_SIZE:return
            raise ValueError('Activity-date safety page limit reached.')
    for page,value in pages():
        if STOP.is_set():return False
        if not isinstance(value,dict) or not isinstance(value.get('Activities'),list):
            raise ValueError('Unexpected activity-date response.')
        if STOP.is_set(): return False
        rows=value['Activities']
        with connect() as con:
            for entry in rows:
                source=entry.get('Activity',{})
                aid=source.get('ProspectActivityId');pid=str(source.get('RelatedProspectId')or '').lower()
                event=str(source.get('ActivityEvent',''))
                if event not in ('200','201','202','207') or not aid or not pid or 'ActivityDate' not in source:
                    raise ValueError('Activity-date response has an unexpected identity or missing field.')
                stamp=api_date(source.get('ActivityDate'))
                if source.get('ActivityDate') and not stamp: raise ValueError('Invalid API ActivityDate.')
                con.execute('INSERT OR REPLACE INTO activity_dates_pending VALUES(?,?,?,?)',(aid,pid,int(event),stamp))
        STATE.update(message=f'Mapping activity dates · page {page} · {value.get("RecordCount", "unknown")} records')
        total=value.get('RecordCount')
        if len(rows)<PAGE_SIZE or (type(total)is int and page*PAGE_SIZE>=total):break
        if STOP.wait(.35):return False
    if STOP.is_set():return False
    with connect() as con:
        con.execute('DELETE FROM activity_dates')
        con.execute('INSERT INTO activity_dates SELECT * FROM activity_dates_pending')
        sources=[json.loads(r[0])for r in con.execute('SELECT payload FROM api_records')]
        batch=con.execute('INSERT INTO batches(name,imported_at,rows)VALUES(?,?,0)',
                          ('Explicit activity dates',started.astimezone(crm_store.IST).isoformat())).lastrowid
    ingest(sources,batch)
    with connect() as con:
        con.execute('INSERT OR REPLACE INTO sync_meta VALUES(?,?)',('activity_dates_completed_at',started.isoformat()))
    return True


def metadata_value(key):
    with connect() as con:
        record = con.execute('SELECT value FROM sync_meta WHERE key=?', (key,)).fetchone()
        return record[0] if record else None


def repair_activity_date_coverage(keys, call, started):
    """Recover history-endpoint paging gaps with count-checked time windows."""
    with connect()as con:
        con.create_function('selected_activity_id',1,lambda rank:str(rank).rsplit('|',1)[-1])
        con.execute('CREATE TABLE IF NOT EXISTS activity_dates_repair_pending AS SELECT * FROM activity_dates')
        con.execute('CREATE UNIQUE INDEX IF NOT EXISTS activity_dates_repair_id ON activity_dates_repair_pending(activity_id)')
        con.execute('INSERT OR REPLACE INTO activity_dates_repair_pending SELECT * FROM activity_dates')
        missing=[]
        for prefix,event in (('phone',200),('trial',202),('registration',201),('payment',207)):
            missing.extend(con.execute(f'SELECT l.rank FROM {prefix}_latest l LEFT JOIN activity_dates_repair_pending d ON d.activity_id=selected_activity_id(l.rank) AND d.prospect_id=l.prospect_id AND d.event=? WHERE d.activity_id IS NULL',(event,)).fetchall())
        day_set={r['rank'].split('|')[1][:10] for r in missing}
        # Recheck recent windows even for existing IDs: edited dates can keep the same ID.
        day_set.update((started-timedelta(days=n)).strftime('%Y-%m-%d')for n in (0,1))
        days=sorted(day_set)
    gate=threading.Lock();next_request=[0.0]
    def window(bounds):
        lower,upper=bounds
        if STOP.is_set():return []
        for attempt in range(5):
            with gate:
                if STOP.wait(max(0,next_request[0]-time.monotonic())):return []
                next_request[0]=time.monotonic()+.3
            try:
                value=call(keys,'ProspectActivity.svc/RetrieveActivityChange',{'Parameter':{
                    'FromDate':lower.strftime('%Y-%m-%d %H:%M:%S'),'ToDate':upper.strftime('%Y-%m-%d %H:%M:%S'),'ActivityEvents':[200,201,202,207]},
                    'Paging':{'PageIndex':1,'PageSize':1000}})
                break
            except Exception as error:
                if attempt==4 or getattr(error,'retry_exhausted',False) or 'rate limit'not in str(getattr(error,'detail',error)).lower():raise
                if STOP.wait(2**attempt*2):return []
        if value==[] or value=={}:return []
        if isinstance(value,dict) and 'RecordCount' in value and value.get('Activities')in(None,[]) and value.get('RecordCount')in(None,0,'0'):
            return []
        if isinstance(value,dict) and isinstance(value.get('RecordCount'),str) and value['RecordCount'].isdigit():
            value['RecordCount']=int(value['RecordCount'])
        if not isinstance(value,dict)or not isinstance(value.get('Activities'),list)or type(value.get('RecordCount'))is not int:
            shape={'keys':list(value)if isinstance(value,dict)else [],'count_type':type(value.get('RecordCount')).__name__ if isinstance(value,dict)else type(value).__name__,
                   'entries_type':type(value.get('Activities')).__name__ if isinstance(value,dict)else '',
                   'from':lower.isoformat(),'through':upper.isoformat()}
            (crm_store.ROOT/'outputs'/'date_coverage_response_shape.json').write_text(json.dumps(shape),encoding='utf-8')
            raise ValueError('Invalid date-coverage response.')
        total=value['RecordCount'];entries=value['Activities']
        if total>1000:
            seconds=int((upper-lower).total_seconds())
            if seconds<2:raise ValueError('Too many activities in one second to verify date coverage.')
            middle=lower+timedelta(seconds=seconds//2)
            return window((lower,middle))+window((middle,upper))
        if len(entries)!=total:raise ValueError('Activity-date window count does not reconcile.')
        rows=[]
        for entry in entries:
            source=entry.get('Activity',{});event=str(source.get('ActivityEvent',''));aid=source.get('ProspectActivityId');pid=str(source.get('RelatedProspectId')or '').lower()
            if event not in('200','201','202','207')or not aid or not pid or 'ActivityDate'not in source:raise ValueError('Invalid date-coverage activity.')
            stamp=api_date(source.get('ActivityDate'))
            if source.get('ActivityDate')and not stamp:raise ValueError('Invalid explicit ActivityDate.')
            rows.append((aid,pid,int(event),stamp))
        return rows
    intervals=[(datetime.strptime(day,'%Y-%m-%d'),datetime.strptime(day,'%Y-%m-%d')+timedelta(days=1))for day in days]
    with ThreadPoolExecutor(max_workers=3)as pool:
        for i,rows in enumerate(bounded_results(pool,window,intervals),1):
            if STOP.is_set():return False
            with connect()as con:con.executemany('INSERT OR REPLACE INTO activity_dates_repair_pending VALUES(?,?,?,?)',rows)
            STATE.update(message=f'Verifying activity-date coverage · day {i} of {len(days)}')
    if STOP.is_set():return False
    with connect()as con:
        con.create_function('selected_activity_id',1,lambda rank:str(rank).rsplit('|',1)[-1])
        remaining=0
        for prefix,event in (('phone',200),('trial',202),('registration',201),('payment',207)):
            remaining+=con.execute(f'SELECT COUNT(*)FROM {prefix}_latest l LEFT JOIN activity_dates_repair_pending d ON d.activity_id=selected_activity_id(l.rank) AND d.prospect_id=l.prospect_id AND d.event=? WHERE d.activity_id IS NULL',(event,)).fetchone()[0]
        if remaining:raise ValueError(f'{remaining} selected activities still lack verified ActivityDate coverage.')
        con.execute('DELETE FROM activity_dates');con.execute('INSERT INTO activity_dates SELECT * FROM activity_dates_repair_pending')
        con.execute('DROP TABLE activity_dates_repair_pending')
        sources=[json.loads(r[0])for r in con.execute('SELECT payload FROM api_records')]
        batch=con.execute('INSERT INTO batches(name,imported_at,rows)VALUES(?,?,0)',('Verified date coverage',started.astimezone(crm_store.IST).isoformat())).lastrowid
    ingest(sources,batch)
    with connect()as con:con.execute('INSERT OR REPLACE INTO sync_meta VALUES(?,?)',('activity_dates_coverage_verified_at',started.isoformat()))
    return True


def import_manual_tsv(path):
    """Preserve supplied Manual-ID fields verbatim; only index dates separately.

    Existing IDs are never replaced. Repeated imports are therefore idempotent.
    """
    with open(path, encoding='utf-8-sig', newline='') as handle:
        reader = csv.DictReader(handle, delimiter='\t')
        if not set(crm_store.HEADERS).issubset(reader.fieldnames or []):
            raise ValueError('The manual source must contain all Master CRM columns.')
        rows = [dict(row) for row in reader
                if str(row.get('Lead Number', '')).strip().casefold().startswith('manual')]
    return import_manual_rows(rows)


def import_manual_rows(rows):
    rows = [dict(row) for row in rows
            if str(row.get('Lead Number', '')).strip().casefold().startswith('manual')]
    initialize()
    added = skipped = 0
    with connect() as con:
        batch = con.execute('INSERT INTO batches(name,imported_at,rows) VALUES(?,?,0)',
                            ('Preserved manual records', datetime.now(crm_store.IST).isoformat())).lastrowid
        for row in rows:
            key = crm_store.identity(row['Lead Number'])
            if con.execute('SELECT 1 FROM current WHERE lead_key=?', (key,)).fetchone():
                skipped += 1
                continue
            dates = [crm_store.clean_value(h, row[h]) for h in ('Created On', 'Modified On')]
            raw_id = con.execute('INSERT INTO raw(batch_id,lead_key,created,modified,payload) VALUES(?,?,?,?,?)',
                                 (batch, key, *dates, json.dumps(row, ensure_ascii=False))).lastrowid
            con.execute('INSERT INTO current VALUES(?,?,0)', (key, raw_id))
            added += 1
        con.execute('UPDATE batches SET rows=? WHERE id=?', (added, batch))
    return {'added': added, 'skipped': skipped}


def sync_enrichment(keys, call, started):
    return crm_enrichment.sync(__import__(__name__), keys, call, started)


def run(keys, call, normalize):
    from backend import database as storage
    try:
        with storage.sync_lease(DB) as acquired:
            if not acquired:
                STATE.update(state='paused', message='Another sync worker is already updating this database.')
                return
            _run(keys, call, normalize)
    except Exception:
        STATE.update(state='error', message='Database sync lease failed. Check the database connection and retry.')
    finally:
        LOCK.release()


def _run(keys, call, normalize):
    started = datetime.now(timezone.utc)
    try:
        watermark = metadata_value('lead_sync_completed_at')
        # Replay one day to cover indexing delays and changes during pagination.
        since = (datetime.fromisoformat(watermark)-timedelta(days=1)).strftime('%Y-%m-%d %H:%M:%S') if watermark else '1900-01-01 00:00:00'
        with connect() as con:
            batch = con.execute('INSERT INTO batches(name,imported_at,rows) VALUES(?,?,0)',
                                ('LeadSquared API sync', started.astimezone(crm_store.IST).isoformat())).lastrowid
        columns = sorted(set(FIELD_MAP.values()) | {'ProspectID', 'Mobile', 'OwnerIdName', 'OwnerId'})
        for page in range(1, 10001):
            if STOP.is_set():
                break
            value = call(keys, 'LeadManagement.svc/Leads.Get', {
                'Parameter': {'LookupName': 'ModifiedOn' if watermark else 'CreatedOn', 'LookupValue': since, 'SqlOperator': '>='},
                'Columns': {'Include_CSV': ','.join(columns)},
                'Sorting': {'ColumnName': 'ProspectAutoId', 'Direction': '0'},
                'Paging': {'PageIndex': page, 'PageSize': PAGE_SIZE},
            })
            rows, total = normalize(value)
            if STOP.is_set():
                break
            ingest(rows, batch)
            STATE.update(pages=page, fetched=STATE['fetched']+len(rows),
                         message=f"Syncing LeadSquared · {STATE['fetched']+len(rows):,} records read · page {page}")
            if len(rows) < PAGE_SIZE or (total is not None and page*PAGE_SIZE >= total):
                with connect() as con:
                    con.execute('INSERT OR REPLACE INTO sync_meta VALUES(?,?)', ('lead_sync_completed_at', started.isoformat()))
                    con.execute('INSERT OR REPLACE INTO sync_meta VALUES(?,?)', ('completed_at', started.isoformat()))
                STATE.update(state='complete', message='Lead records sync complete. Activity feeds refresh separately.')
                return
            if STOP.wait(.35):
                break
        else:
            raise ValueError('Safety page limit reached; totals are incomplete.')
        STATE.update(state='paused', message='Live fetching paused. Loaded API data is preserved.')
    except Exception as error:
        # HTTPException detail is already sanitized by the API adapter.
        if STOP.is_set():
            STATE.update(state='paused', message='Live fetching paused. Loaded API data is preserved.')
        else:
            STATE.update(state='error', message=getattr(error, 'detail', None) or (str(error) if isinstance(error, ValueError) else 'LeadSquared sync failed. Retry the connection.'))


def reserve_hosted_manual_sync():
    """Share the manual request cooldown across all hosted instances."""
    now = datetime.now(timezone.utc)
    with connect() as con:
        return con.execute('''
            INSERT INTO sync_meta (key, value) VALUES ('hosted_manual_sync_requested_at', ?)
            ON CONFLICT (key) DO UPDATE SET value=excluded.value
            WHERE sync_meta.value <= ? RETURNING key
        ''', (now.isoformat(), (now - timedelta(minutes=1)).isoformat())).fetchone() is not None


def hosted_step(keys, call, normalize, *, force=False):
    """Fetch and commit one page, with a shared cursor and lock on PostgreSQL."""
    with connect() as con:
        acquired = con.execute('SELECT pg_try_advisory_xact_lock(1936092236, 2)').fetchone()[0]
        if not acquired:
            return {'state': 'running', 'message': 'Another tab is refreshing LeadSquared.', 'retry_seconds': 5}
        saved = dict((row[0], row[1]) for row in con.execute(
            "SELECT key,value FROM sync_meta WHERE key IN ('lead_sync_completed_at','hosted_sync_cursor')"
        ))
        now = datetime.now(timezone.utc)
        watermark = saved.get('lead_sync_completed_at')
        if saved.get('hosted_sync_cursor'):
            cursor = json.loads(saved['hosted_sync_cursor'])
        else:
            previous = datetime.fromisoformat(watermark) if watermark else None
            if previous and now - previous < timedelta(seconds=60) and not force:
                return {'state': 'complete', 'message': 'Saved LeadSquared data is up to date.', 'retry_seconds': 60}
            cursor = {
                'started': now.isoformat(),
                'field': 'ModifiedOn' if previous else 'CreatedOn',
                'since': (previous - timedelta(minutes=15)).strftime('%Y-%m-%d %H:%M:%S') if previous else '1900-01-01 00:00:00',
                'page': 1,
            }
        page = cursor['page']
        if page > 10000:
            raise ValueError('LeadSquared page limit reached. Saved data remains available.')
        value = call(keys, 'LeadManagement.svc/Leads.Get', {
            'Parameter': {'LookupName': cursor['field'], 'LookupValue': cursor['since'], 'SqlOperator': '>='},
            'Columns': {'Include_CSV': ','.join(sorted(set(FIELD_MAP.values()) | {'ProspectID', 'Mobile', 'OwnerIdName', 'OwnerId'}))},
            'Sorting': {'ColumnName': 'ProspectAutoId', 'Direction': '0'},
            'Paging': {'PageIndex': page, 'PageSize': HOSTED_PAGE_SIZE},
        })
        rows, total = normalize(value)
        if len(rows) < HOSTED_PAGE_SIZE and total is not None and (page - 1) * HOSTED_PAGE_SIZE + len(rows) < total:
            raise ValueError('LeadSquared returned an incomplete page. Saved data remains available.')
        if rows:
            if 'batch' not in cursor:
                cursor['batch'] = con.execute('INSERT INTO batches(name,imported_at,rows) VALUES(?,?,0)',
                    ('Hosted LeadSquared sync', now.astimezone(crm_store.IST).isoformat())).lastrowid
            changed = ingest(rows, cursor['batch'], connection=con)
            print(f'Hosted lead sync page {page}: fetched={len(rows)} changed={changed}', flush=True)
        if len(rows) < HOSTED_PAGE_SIZE or (total is not None and page * HOSTED_PAGE_SIZE >= total):
            con.execute('INSERT OR REPLACE INTO sync_meta VALUES(?,?)', ('lead_sync_completed_at', cursor['started']))
            con.execute('INSERT OR REPLACE INTO sync_meta VALUES(?,?)', ('completed_at', datetime.now(timezone.utc).isoformat()))
            con.execute("DELETE FROM sync_meta WHERE key='hosted_sync_cursor'")
            return {'state': 'complete', 'message': 'Saved LeadSquared data refreshed.', 'retry_seconds': 60}
        cursor['page'] += 1
        con.execute('INSERT OR REPLACE INTO sync_meta VALUES(?,?)', ('hosted_sync_cursor', json.dumps(cursor)))
        return {'state': 'running', 'message': f'Refreshing LeadSquared · page {page} saved.', 'retry_seconds': 2}


HOSTED_ACTIVITIES = {
    'phone': (200, {**PHONE_MAP, 'Sports': PHONE_SPORT_FIELD}, {'Lead Follow Up Date Time'}),
    'trial': (202, TRIAL_MAP, {'Trail Reschedule Date Time', 'Trail Followup Date Time'}),
    'registration': (201, REGISTRATION_MAP, {'Registration Follow Up Date', 'Payment Follow Up Date Time'}),
    'payment': (207, PAYMENT_MAP, {'Payment Follow Up'}),
}


HOSTED_ACTIVITY_FEEDS = ('activity_dates', 'opportunity', *HOSTED_ACTIVITIES)


def hosted_activity_step(keys, call, kind, *, refresh_interval=timedelta(seconds=60)):
    """Refresh one page and commit the activity records with their resume cursor."""
    is_dates = kind == 'activity_dates'
    is_opportunity = kind == 'opportunity'
    event, mapping, date_fields = HOSTED_ACTIVITIES.get(kind, (12000 if is_opportunity else 299, {}, set()))
    completed_key = f'{kind}_completed_at'
    cursor_key = f'hosted_{kind}_cursor'
    with connect() as con:
        if not con.execute('SELECT pg_try_advisory_xact_lock(1936092236, ?)', (event,)).fetchone()[0]:
            return None
        saved = {row[0]: row[1] for row in con.execute(
            "SELECT key,value FROM sync_meta WHERE key IN (?,?,?)",
            (completed_key, cursor_key, 'enrichment_completed_at')
        )}
        now = datetime.now(timezone.utc)
        if saved.get(cursor_key):
            cursor = json.loads(saved[cursor_key])
        else:
            completed = saved.get(completed_key)
            if is_opportunity and not completed:
                completed = saved.get('enrichment_completed_at')
            previous = datetime.fromisoformat(completed).astimezone(timezone.utc) if completed else None
            if previous and now - previous < refresh_interval:
                return True
            since = previous - timedelta(days=1) if previous else datetime(1900, 1, 1, tzinfo=timezone.utc)
            cursor = {'start': since.isoformat(), 'end': now.isoformat(), 'page': 1}
        page = cursor['page']
        if page > 10000:
            raise ValueError(f'{kind} activity page limit reached.')
        page_size = 500
        parameters = {
            'FromDate': datetime.fromisoformat(cursor['start']).strftime('%Y-%m-%d %H:%M:%S'),
            'ToDate': datetime.fromisoformat(cursor['end']).strftime('%Y-%m-%d %H:%M:%S'),
        }
        paging = {'PageIndex': page, 'PageSize': page_size}
        if is_dates:
            parameters['ActivityEvents'] = [200, 201, 202, 207]
            response = call(keys, 'ProspectActivity.svc/RetrieveActivityChange',
                            {'Parameter': parameters, 'Paging': paging})
        else:
            parameters.update(ActivityEvent=event, RemoveEmptyValue=False)
            response = call(keys, 'ProspectActivity.svc/CustomActivity/RetrieveByActivityEvent', {
                'Parameter': parameters, 'Paging': paging,
                'Sorting': {'ColumnName': 'ModifiedOn', 'Direction': 0},
            })
        if not isinstance(response, dict):
            raise ValueError('Unexpected hosted activity response.')
        total = response.get('RecordCount')
        activities = response.get('Activities' if is_dates else 'List')
        if activities is None and type(total) is int and total == 0:
            activities = []
        if not isinstance(activities, list):
            raise ValueError('Unexpected hosted activity page.')
        if type(total) is int and len(activities) < page_size and (page - 1) * page_size + len(activities) < total:
            raise ValueError('Incomplete hosted activity page.')
        rows = []
        trial_rows = []
        for activity in activities:
            if is_dates:
                source = activity.get('Activity') or {}
                activity_id = source.get('ProspectActivityId')
                prospect = source.get('RelatedProspectId')
                activity_event = str(source.get('ActivityEvent', ''))
                if not activity_id or not prospect or activity_event not in ('200', '201', '202', '207') or 'ActivityDate' not in source:
                    raise ValueError('Activity-date response is missing its identity or explicit date.')
                stamp = api_date(source['ActivityDate'])
                if source['ActivityDate'] and not stamp:
                    raise ValueError('Invalid explicit activity date.')
                rows.append((activity_id, str(prospect).casefold(), int(activity_event), stamp))
                continue
            if is_opportunity:
                rows.append(crm_enrichment.opportunity_record(activity))
                continue
            prospect = activity.get('RelatedProspectId')
            activity_id = activity.get('ProspectActivityId')
            created = activity.get('CreatedOn')
            modified = activity.get('ModifiedOn') or created
            if str(activity.get('ActivityEvent')) != str(event) or not all((prospect, activity_id, created, modified)):
                raise ValueError('Activity is missing its identity or timestamps.')
            rank = '|'.join(map(str, (created, modified, activity_id)))
            projection = {field: activity_value(field, activity.get(schema), date_fields)
                          for field, schema in mapping.items()}
            saved_row = (str(prospect).casefold(), rank, json.dumps(projection, ensure_ascii=False))
            rows.append(saved_row)
            if kind == 'trial':
                trial_rows.append((str(activity_id), *saved_row))
        if trial_rows:
            con.executemany(
                'INSERT INTO trial_records VALUES(?,?,?,?) ON CONFLICT(activity_id) DO UPDATE '
                'SET prospect_id=excluded.prospect_id,rank=excluded.rank,payload=excluded.payload '
                'WHERE excluded.rank>=trial_records.rank', trial_rows)
        if rows and is_dates:
            con.executemany('INSERT OR REPLACE INTO activity_dates VALUES(?,?,?,?)', rows)
        elif rows and is_opportunity:
            con.executemany(
                'INSERT INTO opportunity_records VALUES(?,?,?,?) ON CONFLICT(activity_id) DO UPDATE '
                'SET prospect_id=excluded.prospect_id,rank=excluded.rank,status=excluded.status '
                'WHERE excluded.rank>=opportunity_records.rank', rows)
            con.executemany(
                'INSERT INTO opportunity_latest VALUES(?,?,?,?) ON CONFLICT(prospect_id) DO UPDATE '
                'SET activity_id=excluded.activity_id,rank=excluded.rank,status=excluded.status '
                'WHERE excluded.rank>=opportunity_latest.rank',
                sorted((prospect, activity_id, rank, status) for activity_id, prospect, rank, status in rows))
        elif rows:
            table = f'{kind}_latest'
            con.executemany(
                f'INSERT INTO {table} VALUES(?,?,?) ON CONFLICT(prospect_id) DO UPDATE '
                f'SET rank=excluded.rank,payload=excluded.payload WHERE excluded.rank>={table}.rank',
                sorted(rows),
            )
        if len(activities) < page_size or (type(total) is int and page * page_size >= total):
            con.execute('INSERT OR REPLACE INTO sync_meta VALUES(?,?)', (completed_key, cursor['end']))
            con.execute('DELETE FROM sync_meta WHERE key=?', (cursor_key,))
            return True
        cursor['page'] += 1
        con.execute('INSERT OR REPLACE INTO sync_meta VALUES(?,?)', (cursor_key, json.dumps(cursor)))
        return False


def run_daily_refresh(stop, keys, call, normalize):
    """Refresh local saved feeds daily, retrying incomplete feeds independently."""
    interval = timedelta(days=1)
    while not stop.is_set():
        try:
            watermark = metadata_value('lead_sync_completed_at')
            if not watermark or datetime.now(timezone.utc) - datetime.fromisoformat(watermark) >= interval:
                start(keys, call, normalize)
        except Exception as error:
            print(f'Local daily lead refresh will retry ({type(error).__name__}).', flush=True)
        for kind in HOSTED_ACTIVITY_FEEDS:
            try:
                while not stop.is_set():
                    if hosted_activity_step(keys, call, kind, refresh_interval=interval) is not False:
                        break
                    stop.wait(.35)
            except Exception as error:
                print(f'Local daily {kind} refresh will retry ({type(error).__name__}).', flush=True)
        stop.wait(900)


def start(keys, call, normalize):
    initialize()
    if not LOCK.acquire(blocking=False):
        return dict(STATE)
    STOP.clear()
    STATE.update(state='running', pages=0, fetched=0, message='Connecting to LeadSquared…')
    threading.Thread(target=run, args=(keys, call, normalize), daemon=True).start()
    return dict(STATE)


def stop():
    STOP.set()
    STATE.update(state='paused', message='Live fetching paused. Loaded API data is preserved.')
    return dict(STATE)


def summary(start='', end=''):
    initialize()
    result = crm_store.summary(DB)
    metadata_keys = (
        'completed_at', 'enrichment_completed_at', 'enrichment_coverage',
        'activity_dates_coverage_verified_at', 'registration_completed_at',
        'payment_completed_at', 'trial_completed_at', 'phone_completed_at',
    )
    with connect() as con:
        metadata = dict(con.execute(
            'SELECT key,value FROM sync_meta WHERE key IN (?,?,?,?,?,?,?,?)', metadata_keys
        ))
    result.update(source='live', sync=dict(STATE), completed_at=metadata.get('completed_at'),
                  unavailable_columns=[h for h in crm_store.HEADERS if h not in FIELD_MAP and h not in PHONE_MAP and h not in TRIAL_MAP and h not in REGISTRATION_MAP and h not in PAYMENT_MAP and h not in ACTIVITY_DATE_MAP.values() and h not in crm_enrichment.COLUMNS],
                  task_opportunity_mapping={'completed_at':metadata.get('enrichment_completed_at'),
                      'refresh_minutes':15, 'coverage':json.loads(metadata.get('enrichment_coverage') or '{}'),
                      'task_rule':'Distinct currently returned tasks of each exact task type, all returned task states; Counter is their sum.',
                      'status_rule':'Latest created opportunity (event 12000), then ModifiedOn and ID; does not override activity outcomes.'},
                  activity_date_mapping={'completed_at':metadata.get('activity_dates_coverage_verified_at'),'source':'Explicit API ActivityDate, joined by selected activity ID; UTC converted to IST'},
                  registration_mapping={'completed_at': metadata.get('registration_completed_at')},
                  payment_mapping={'completed_at': metadata.get('payment_completed_at'),
                                   'amount_rule': 'Latest registration amount, including zero; latest payment amount only if registration amount is blank. Never summed.'},
                  trial_mapping={'completed_at': metadata.get('trial_completed_at'),
                                 'selection': 'Latest recorded Trial by CreatedOn; Unique Leads retains observed Trail Done per workbook rules'},
                  phone_mapping={'completed_at': metadata.get('phone_completed_at'),
                                 'selection': 'Latest recorded Phone Call by CreatedOn, then ModifiedOn and activity ID'})
    first = datetime.strptime(start, '%Y-%m-%d') if start else None
    last = datetime.strptime(end, '%Y-%m-%d') + timedelta(days=1) if end else None
    with connect() as con:
        def count(source, field, lower=None, upper=None):
            where = f' WHERE r.{field}>=? AND r.{field}<?' if lower else ''
            args = (lower.isoformat(), upper.isoformat()) if lower else ()
            return con.execute('SELECT COUNT(*) FROM '+source+where, args).fetchone()[0]
        current = 'current c JOIN raw r ON r.id=c.raw_id'
        result['range'] = {
            'start': start, 'end': end,
            'new_unique': count(current, 'created', first, last),
            'previous_new_unique': count(current, 'created', first-(last-first), first) if first else None,
            'modified_unique': count(current, 'modified', first, last),
            'master_rows': count('raw r', 'modified', first, last),
        }
    return result


def query(view, page, q, start, end, sports=None, outcome='', basis='modified', filters=None):
    initialize()
    result = crm_store.query(view, page, q, start, end, database=DB, preserve_manual=True,
                             sports=sports, outcome=outcome, basis=basis, filters=filters)
    for row in result['rows']:
        if str(row.get('Lead Number', '')).strip().casefold().startswith('manual'):
            # Excel stores dates as serial numbers. Format for display only;
            # the original payload remains untouched in the database.
            for header, value in list(row.items()):
                if crm_store.DATES.is_date_column(header) and isinstance(value, (int, float)):
                    row[header] = crm_store.clean_value(header, value)
    if view == 'unique':
        # Use the same reference-backed centre assignment shown in Sports Flow.
        # Keep original Location/Training Centre fields intact for comparison.
        from backend import sports_centres
        with connect() as con:
            tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            references = dict(con.execute('SELECT lead_key,centre FROM sports_reference_centres')) if 'sports_reference_centres' in tables else {}
            aliases = dict(con.execute('SELECT source,target FROM sports_locations')) if 'sports_locations' in tables else {}
        for row in result['rows']:
            if references or aliases:
                row['Location (Mapped)'], _ = sports_centres.resolve(crm_store.identity(row.get('Lead Number')), row.get('Location', ''), references, aliases)
    return result
