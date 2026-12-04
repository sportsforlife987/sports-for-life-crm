"""Date-based enrollment records imported separately from the CRM lead history."""
import argparse
import csv
from datetime import date, datetime, timedelta
import hashlib
import json
from decimal import Decimal, InvalidOperation
from pathlib import Path
import threading
from uuid import uuid4

from backend import crm_store
from backend import live_crm

SHEET = 'October New Enrollments'
HEADERS = ['Enrollment ID','Academy ID','Player DB ID','Player Name','Player Gender','Registered By',
           'Enrolled Through','DOB','Mobile number','Coaching Center Location','Academy Name','Age Category',
           'Course Name','Training Frequency','Total Sessions','Slot Type','Slots','Payment Frequency',
           'Start Date','End Date','Payment Amount','Payment Method','Payment Currency','Paid At','Batch Name',
           'Sports','Payment ID','Transfer ID','Active','Campaign Name']
DATE_FIELDS = {'DOB', 'Start Date', 'End Date', 'Paid At'}
PREFERRED = ['Enrollment Date', 'Player Name', 'Sports', 'Coaching Center Location', 'Payment Amount', 'Enrollment ID', 'Record Source']
COLUMNS = PREFERRED + [h for h in HEADERS if h not in PREFERRED]
WRITE_LOCK = threading.RLock()


def number(value):
    if value in ('', None): return ''
    try:
        parsed = Decimal(str(value).replace(',', ''))
        if not parsed.is_finite(): raise InvalidOperation
        return int(parsed) if parsed == parsed.to_integral_value() else float(parsed)
    except (InvalidOperation, ValueError): raise ValueError('Use a valid payment amount or session count.') from None


def display_row(payload, epoch=False):
    result = {h: payload.get(h, '') for h in HEADERS}
    for field in DATE_FIELDS:
        value = result[field]
        if field != 'Paid At' and isinstance(value,str) and value.strip().casefold() in ('na','n/a','[no value]','null_value'):
            continue  # Preserve an explicitly unavailable source value.
        result[field] = stamp(value, epoch)
    for field in ('Payment Amount', 'Total Sessions'): result[field] = number(result[field])
    return result


def write_lock(con):
    if getattr(con, 'dialect', 'sqlite') == 'postgres':
        con.execute('SELECT pg_advisory_xact_lock(1936092236,3)')


def stamp(value, epoch=False):
    if value in ('', None): return ''
    if isinstance(value, (int, float)):
        parsed = datetime(1904, 1, 1) + timedelta(days=value) if epoch else datetime(1899, 12, 30) + timedelta(days=value)
    else:
        try: parsed = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
        except ValueError:
            parsed = crm_store.DATES.parse_source_date(str(value))
            if parsed is None: raise ValueError('An enrollment date could not be parsed.')
    if parsed.tzinfo is not None: parsed = parsed.astimezone(crm_store.IST).replace(tzinfo=None)
    return parsed.isoformat(timespec='seconds')


def initialize():
    with live_crm.connect() as con:
        if getattr(con, 'dialect', 'sqlite') == 'postgres' and {'enrollments', 'enrollment_imports'} <= con.table_names(): return
        con.execute('CREATE TABLE IF NOT EXISTS enrollments(row_key TEXT PRIMARY KEY,enrollment_id TEXT,enrollment_date TEXT,sport TEXT,centre TEXT,source_sheet TEXT,source_row INTEGER,payload TEXT)')
        con.execute('CREATE INDEX IF NOT EXISTS enrollments_date ON enrollments(enrollment_date)')
        con.execute('CREATE TABLE IF NOT EXISTS enrollment_imports(source_sheet TEXT PRIMARY KEY,digest TEXT,workbook TEXT,imported_at TEXT,row_count INTEGER)')


def import_workbook(path, sheet=SHEET):
    return import_file(path, sheet)


def import_file(path, sheet=None, filename=None, *, mail_period=None):
    path = Path(path)
    filename = Path(filename or path.name).name
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    if path.suffix.lower() == '.csv':
        with path.open(encoding='utf-8-sig', newline='') as stream:
            rows = list(csv.reader(stream))
        if not rows: raise ValueError('The CSV is empty.')
        headers = [h.strip() for h in rows[0]]
        source = ((row, False) for row in rows[1:])
    else:
        if path.suffix.lower() != '.xlsx': raise ValueError('Choose a CSV or XLSX export.')
        if sheet is None:
            from zipfile import ZipFile
            import xml.etree.ElementTree as ET
            with ZipFile(path) as archive:
                workbook = ET.fromstring(archive.read('xl/workbook.xml'))
                sheet = workbook.find(crm_store.N+'sheets')[0].get('name')
        # Close the workbook even when header/row validation fails. On Windows an
        # open generator retains the ZIP file and prevents upload cleanup.
        from contextlib import closing
        with closing(crm_store.workbook_rows(path, sheet)) as workbook_source:
            workbook_data = list(workbook_source)
        if not workbook_data: raise ValueError('The worksheet is empty.')
        headers, _ = workbook_data[0]
        source = iter(workbook_data[1:])
    if len(set(headers)) != len(headers) or set(headers) - set(HEADERS) or not set(HEADERS[:-1]) <= set(headers):
        raise ValueError('Use the 29 Metabase export columns; Campaign Name is optional.')
    baseline = sheet == SHEET
    source_name = SHEET if baseline else 'Metabase · ' + filename
    records = []
    seen = set()
    for number, (values, epoch) in enumerate(source, 2):
        if len(values) > len(headers) and not baseline and any(v not in ('',None) for v in values[len(headers):]):
            raise ValueError('A row has more values than its headers.')
        payload = dict(zip(headers, values))
        if not any(value not in ('', None) for value in payload.values()): continue
        display = display_row(payload, epoch)
        identifier = str(payload.get('Enrollment ID') or '').strip()
        if not identifier and not baseline: raise ValueError('Metabase rows need Enrollment ID. Use Add enrollment for manual students.')
        key = 'enrollment:' + identifier.casefold() if identifier else SHEET + ':' + str(number)
        if key in seen: raise ValueError('Duplicate Enrollment IDs in this file require review; no rows were imported.')
        seen.add(key)
        paid_date = display['Paid At'][:10]
        if mail_period:
            first, last = mail_period
            if paid_date and not first <= paid_date <= last:
                continue
        elif not paid_date or not display['Player Name']:
            raise ValueError('Every enrollment needs Player Name and Paid At.')
        records.append((key, identifier, display, payload, number))
    if hashlib.sha256(path.read_bytes()).hexdigest() != digest:
        raise ValueError('Workbook changed while importing. Retry the saved file.')
    initialize()
    # Install change tracking before publishing the new dataset.
    from backend import data_changes
    from backend import database
    data_changes.install([('enrollments', database.target(live_crm.DB))],
                         tables=('enrollments', 'enrollment_imports'))
    with WRITE_LOCK, live_crm.connect() as con:
        write_lock(con)
        prior = con.execute('SELECT row_count FROM enrollment_imports WHERE digest=? AND source_sheet=?', (digest,source_name)).fetchone()
        if prior: return {'rows': prior['row_count'], 'added': 0, 'updated': 0, 'already_imported': True}
        added = updated = preserved = unchanged = 0
        for key, identifier, display, original, row_number in records:
            prior = con.execute('SELECT payload FROM enrollments WHERE row_key=?', (key,)).fetchone()
            previous = json.loads(prior['payload']) if prior else None
            if previous and previous.get('manual_edited'): preserved += 1; continue
            if previous and 'Campaign Name' not in headers: display['Campaign Name'] = previous['display'].get('Campaign Name', '')
            if previous and previous['display'] == display: unchanged += 1; continue
            payload = json.dumps({'original': original, 'display': display}, ensure_ascii=False)
            values = (identifier, display['Paid At'], str(display['Sports']).strip(),
                      str(display['Coaching Center Location']).strip(), source_name, row_number, payload)
            if prior:
                con.execute('UPDATE enrollments SET enrollment_id=?,enrollment_date=?,sport=?,centre=?,source_sheet=?,source_row=?,payload=? WHERE row_key=?', (*values, key)); updated += 1
            else:
                con.execute('INSERT INTO enrollments VALUES(?,?,?,?,?,?,?,?)', (key, *values)); added += 1
        con.execute('DELETE FROM enrollment_imports WHERE source_sheet=?', (source_name,))
        con.execute('INSERT INTO enrollment_imports VALUES(?,?,?,?,?)',
                    (source_name, digest, filename, datetime.now(crm_store.IST).isoformat(), len(records)))
    return {'rows': len(records), 'added': added, 'updated': updated, 'unchanged': unchanged, 'manual_preserved': preserved, 'already_imported': False}


def save_manual(value, key=None):
    if not isinstance(value, dict) or set(value) - set(HEADERS) - {'Enrollment Date'}: raise ValueError('Invalid manual enrollment fields.')
    initialize()
    with WRITE_LOCK, live_crm.connect() as con:
        write_lock(con)
        prior = con.execute('SELECT enrollment_id,payload,source_sheet,source_row FROM enrollments WHERE row_key=?', (key,)).fetchone() if key else None
        if key and (prior is None or prior['enrollment_id']): raise ValueError('Only manual entries without an Enrollment ID can be edited here.')
        previous = json.loads(prior['payload']) if prior else None
        original = dict(previous['display']) if previous else {h: '' for h in HEADERS}
        original.update({k: v for k, v in value.items() if k in HEADERS})
        if 'Enrollment Date' in value: original['Paid At'] = value['Enrollment Date']
        for field in ('Player Name','Sports','Coaching Center Location','Paid At'):
            if not str(original.get(field, '')).strip(): raise ValueError('Player, sport, centre and enrollment date are required.')
        if original.get('Enrollment ID'): raise ValueError('Use a Metabase export for records with an Enrollment ID.')
        if any(len(str(v)) > 5000 for v in original.values()): raise ValueError('A field is too long.')
        display = display_row(original)
        encoded = json.dumps({'original': previous.get('original', original) if previous else original,
                              'display': display, 'manual_edited': True}, ensure_ascii=False)
        values = ('', display['Paid At'], str(display['Sports']).strip(), str(display['Coaching Center Location']).strip(),
                  prior['source_sheet'] if prior else 'Manual entries', prior['source_row'] if prior else 0, encoded)
        if prior: con.execute('UPDATE enrollments SET enrollment_id=?,enrollment_date=?,sport=?,centre=?,source_sheet=?,source_row=?,payload=? WHERE row_key=?', (*values,key))
        else:
            key = 'manual:' + str(uuid4()); con.execute('INSERT INTO enrollments VALUES(?,?,?,?,?,?,?,?)', (key,*values))
    return {'key': key, 'saved': True}


def query(start='2026-10-01', end='2026-10-31', q='', sport='', centre='', page=1, filters=None, column=None, search='', sort='Enrollment Date', direction='desc', all_rows=False):
    if sort not in DATE_FIELDS | {'Enrollment Date'} or direction not in ('asc','desc'): raise ValueError('Invalid date sort.')
    if page < 1: raise ValueError('Choose a valid page.')
    first = date.fromisoformat(start).isoformat() if start else ''
    last = (date.fromisoformat(end) + timedelta(days=1)).isoformat() if end else ''
    if first and last and first >= last: raise ValueError('From must be on or before Through.')
    initialize()
    filters = filters or {}
    if not isinstance(filters, dict) or len(filters) > len(COLUMNS): raise ValueError('Invalid column filters.')
    if column is not None and column not in COLUMNS: raise ValueError('Invalid column.')
    for field, rule in filters.items():
        if field not in COLUMNS or not isinstance(rule, dict): raise ValueError('Invalid column filter.')
        if 'values' in rule and (not isinstance(rule['values'], list) or len(rule['values'])>300 or any(not isinstance(v,str)or len(v)>5000 for v in rule['values'])): raise ValueError('Invalid values.')
        for key in ('from','through'):
            if rule.get(key):
                if not isinstance(rule[key],str): raise ValueError('Use a valid date.')
                if field not in DATE_FIELDS | {'Enrollment Date'}: raise ValueError('Choose a date column.')
                date.fromisoformat(rule[key])
        if rule.get('from') and rule.get('through') and rule['from']>rule['through']: raise ValueError('Invalid column date range.')
    clauses = []; args = []
    if first: clauses.append('enrollment_date>=?'); args.append(first)
    if last: clauses.append("enrollment_date<>'' AND enrollment_date<?"); args.append(last)
    if q: clauses.append("lower(payload) LIKE ? ESCAPE '!'"); args.append('%'+q.lower().replace('!', '!!').replace('%', '!%').replace('_', '!_')+'%')
    if sport: clauses.append('sport=?'); args.append(sport)
    if centre: clauses.append('centre=?'); args.append(centre)
    where = ' WHERE ' + ' AND '.join(clauses) if clauses else ''
    with live_crm.connect(snapshot=True) as con:
        records = con.execute('SELECT row_key,enrollment_id,enrollment_date,payload,source_sheet,source_row FROM enrollments' + where +
                              ' ORDER BY enrollment_date DESC,source_sheet,source_row', args).fetchall()
        sources = [dict(row) for row in con.execute('SELECT workbook,source_sheet,imported_at,row_count FROM enrollment_imports ORDER BY source_sheet')]
        sports = [r[0] for r in con.execute("SELECT DISTINCT sport FROM enrollments WHERE sport<>'' ORDER BY sport")]
        centres = [r[0] for r in con.execute("SELECT DISTINCT centre FROM enrollments WHERE centre<>'' ORDER BY centre")]
    rows = []
    for record in records:
        row = json.loads(record['payload'])['display']
        row = {'Enrollment Date': record['enrollment_date'], 'Record Source': record['source_sheet'], **row,
               '_key': record['row_key'], '_manual': not bool(record['enrollment_id'])}
        keep = True
        for field, rule in filters.items():
            if field == column: continue
            text = str(row.get(field, '') if row.get(field) is not None else '').strip()
            if rule.get('from') or rule.get('through'):
                try: date.fromisoformat(text[:10])
                except ValueError: keep = False
            if 'values' in rule and text not in rule['values']: keep = False
            if rule.get('from') and text < rule['from']: keep = False
            if rule.get('through') and (not text or text >= (date.fromisoformat(rule['through'])+timedelta(days=1)).isoformat()): keep = False
        if keep: rows.append(row)
    if column is not None:
        values = sorted({str(r.get(column, '') if r.get(column) is not None else '').strip() for r in rows})
        values = [v for v in values if search.casefold() in v.casefold()]
        return {'values': values[:200], 'has_more': len(values)>200, 'is_date': column in DATE_FIELDS | {'Enrollment Date'}}
    def valid_date(row):
        value = str(row.get(sort) or '')
        try: date.fromisoformat(value[:10]); return value
        except ValueError: return ''
    dated = [r for r in rows if valid_date(r)]
    missing = [r for r in rows if not valid_date(r)]
    dated.sort(key=lambda r: (valid_date(r), r['_key']), reverse=direction == 'desc')
    rows = dated + missing
    from collections import Counter
    sport_counts = Counter(str(r.get('Sports') or '').strip() or '(Blank)' for r in rows)
    centre_counts = Counter(str(r.get('Coaching Center Location') or '').strip() or '(Blank)' for r in rows)
    pairs = Counter((str(r.get('Sports') or '').strip() or '(Blank)', str(r.get('Coaching Center Location') or '').strip() or '(Blank)') for r in rows)
    daily = {}
    for row in rows:
        paid_day = str(row.get('Paid At') or '')[:10]
        if paid_day:
            sport_name = str(row.get('Sports') or '').strip() or '(Blank)'
            daily.setdefault(paid_day, Counter())[sport_name] += 1
    reports = {
        'sports': [{'name': name, 'count': count} for name,count in sorted(sport_counts.items())],
        'daily': [{'date': day, 'counts': counts} for day, counts in sorted(daily.items())],
        'centres': [{'name': name, 'count': count} for name,count in sorted(centre_counts.items())],
        'pivot': [{'name': name, 'count': count, 'centres': [{'name': centre, 'count': number} for (sport,centre),number in sorted(pairs.items()) if sport == name]} for name,count in sorted(sport_counts.items())]
    }
    total = len(rows); identified = sum(bool(r.get('Enrollment ID')) for r in rows)
    pages = max(1,(total+99)//100); page = min(page,pages)
    return {'reports': reports, 'columns': COLUMNS, 'rows': rows if all_rows else rows[(page-1)*100:page*100], 'total': total, 'identified': identified,
            'without_id': total-identified, 'page': page, 'pages': pages, 'sources': sources, 'sports': sports,
            'centres': centres, 'date_basis': 'Paid At', 'timezone': 'Asia/Kolkata'}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('workbook', type=Path)
    parser.add_argument('--sheet', default=SHEET)
    args = parser.parse_args()
    print(json.dumps(import_workbook(args.workbook, args.sheet)))
