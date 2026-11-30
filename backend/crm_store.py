"""Persistent Master CRM history and workbook-compatible unique lead projection."""
import csv
import hashlib
import importlib.util
import json
import sqlite3
from backend import database as storage
import threading
from functools import lru_cache
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zipfile import ZipFile
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
DB = ROOT / 'local_data' / 'master_crm.sqlite3'
REFERENCE = ROOT / 'Master CRM' / 'Master_CRM_File_Optimized V3 (5).xlsx'
CLEANER = ROOT / 'Master CRM' / 'V4-cleaner'

def load_rules(name):
    spec = importlib.util.spec_from_file_location('crm_v4_' + name, CLEANER / (name + '.py'))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module

DATES = load_rules('date_rules')
NUMBERS = load_rules('numeric_rules')
HEADERS = ['Lead Number','First Name','Last Name','Phone Number','Lead Source','Source Campaign','Sports','Location','Created On','Owner','Interaction Type','ActivityDate','Lead Outcome','Lead Connected Outcome','Lead Not Connected Outcome','Lead Follow Up Date Time','Serviceable','Lead Phone Follow UpTask Count','Phone Call Count','Counter','Phone Call Notes','Notes','ActivityDate2','Book Trail Date Time','Trail Status','Trail Followup Date Time','Trail Reschedule Date Time','Feedback','Feedback Remarks','Notes3','ActivityDate4','Registration Status','Registration Follow Up Date','Registration Not Done Reason','Notes5','ActivityDate6','Payment Status','Status','Payment Follow Up Date Time','Payment Follow Up','Notes7','Total Amount Paid','Status8','Stage','Modified On','Sport','Training Centre','Location9','Ad Name','Ad Set Name']
DERIVED = ['Modified On Month','Created On Month','Location (Mapped)','Trial Modified On Month','Phone Call Task Modified On Month','Registration Task Modified On Month']
IST = timezone(timedelta(hours=5, minutes=30))
JOB = {'state':'idle','rows':0,'message':''}
LOCK = threading.Lock()
N = '{http://schemas.openxmlformats.org/spreadsheetml/2006/main}'
BASE_DDL = """
CREATE TABLE IF NOT EXISTS batches(id INTEGER PRIMARY KEY, digest TEXT UNIQUE, name TEXT, imported_at TEXT, rows INTEGER);
CREATE TABLE IF NOT EXISTS raw(id INTEGER PRIMARY KEY, batch_id INTEGER, lead_key TEXT, created TEXT, modified TEXT, payload TEXT);
CREATE INDEX IF NOT EXISTS raw_modified ON raw(modified);
CREATE TABLE IF NOT EXISTS current(lead_key TEXT PRIMARY KEY, raw_id INTEGER, trial_done INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS locations(source TEXT PRIMARY KEY, target TEXT);
"""


@contextmanager
def connect(database=None, snapshot=False):
    database = storage.target(database or DB)
    if isinstance(database, storage.PostgresTarget):
        with storage.connect(database, snapshot=snapshot) as con:
            if not {'batches', 'raw', 'current', 'locations'} <= con.table_names():
                con.executescript(BASE_DDL)
            yield con
        return
    database.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(database, timeout=60)
    con.row_factory = sqlite3.Row
    con.execute('PRAGMA journal_mode=WAL')
    con.executescript(BASE_DDL)
    try:
        with con:
            yield con
    finally:
        con.close()


def cell_value(cell, shared):
    kind = cell.get('t')
    if kind == 'inlineStr': return ''.join(cell.itertext())
    value = cell.find(N+'v')
    if value is None: return ''
    if kind == 's': return shared[int(value.text)]
    if kind in ('str','e'): return value.text or ''
    return float(value.text) if '.' in (value.text or '') else int(value.text or 0)


def workbook_rows(path, sheet_name):
    with ZipFile(path) as archive:
        shared = []
        if 'xl/sharedStrings.xml' in archive.namelist():
            with archive.open('xl/sharedStrings.xml') as shared_stream:
                for _, element in ET.iterparse(shared_stream, events=['end']):
                    if element.tag == N+'si':
                        shared.append(''.join(t.text or '' for t in element.iter(N+'t')))
                        element.clear()
        relationships = {r.get('Id'):r.get('Target') for r in ET.fromstring(archive.read('xl/_rels/workbook.xml.rels'))}
        workbook = ET.fromstring(archive.read('xl/workbook.xml'))
        epoch = workbook.find(N+'workbookPr')
        epoch1904 = epoch is not None and epoch.get('date1904') in ('1','true')
        sheet = next((s for s in workbook.find(N+'sheets') if s.get('name') == sheet_name), None)
        if sheet is None: raise ValueError('Required worksheet not found: ' + sheet_name)
        target = relationships[sheet.get('{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id')]
        target = target.lstrip('/') if target.startswith('/') else 'xl/'+target
        with archive.open(target) as sheet_stream:
            for _, row in ET.iterparse(sheet_stream, events=['end']):
                if row.tag != N+'row': continue
                values = {}
                for cell in row.findall(N+'c'):
                    letters = ''.join(c for c in cell.get('r','') if c.isalpha())
                    index = 0
                    for letter in letters: index = index*26+ord(letter)-64
                    if index: values[index-1] = cell_value(cell, shared)
                if values: yield [values.get(i,'') for i in range(max(values)+1)], epoch1904
                row.clear()


def clean_value(header, value, epoch1904=False):
    if value is None or value == '': return ''
    if isinstance(value,str) and value.strip().casefold() in ('[no value]','null_value'): return ''
    key = header.strip().casefold()
    if DATES.is_date_column(header):
        if isinstance(value,(int,float)):
            date = datetime(1904,1,1) + timedelta(days=value) if epoch1904 else datetime(1899,12,30)+timedelta(days=value)
        else:
            # Stored ISO is internal only; exported text goes through the actual V4 parser.
            date = DATES.parse_source_date(str(value))
        return date.isoformat(timespec='seconds') if date else ''
    if key in NUMBERS.INTEGER_COLUMNS | NUMBERS.AMOUNT_COLUMNS:
        result = NUMBERS.numeric_cell(header, str(value))
        if result is None: return value  # manual and overlong IDs stay literal
        return int(result[0]) if key in NUMBERS.INTEGER_COLUMNS else result[0]
    return value


def identity(value):
    if value is None or str(value).strip() == '': return None
    return str(value).casefold()


def extract(path, master=False):
    if path.suffix.lower() == '.csv':
        with path.open(encoding='utf-8-sig', newline='') as stream:
            reader = csv.reader(stream)
            headers = next(reader, [])
            if headers != HEADERS: raise ValueError('Daily export must have the same 50 columns, in order, as Master CRM.')
            for number, values in enumerate(reader,2):
                if len(values) != len(headers): raise ValueError(f'Row {number}: column count does not match the master.')
                yield {h:clean_value(h,v) for h,v in zip(headers,values)}
    else:
        sheet_name = 'Master CRM File' if master else None
        if not sheet_name:
            with ZipFile(path) as archive:
                names = [s.get('name') for s in ET.fromstring(archive.read('xl/workbook.xml')).find(N+'sheets')]
            sheet_name = 'Master CRM File' if 'Master CRM File' in names else names[0]
        headers = None
        for values, epoch in workbook_rows(path,sheet_name):
            if headers is None:
                if values[:1] != ['Lead Number']: continue
                headers = values[:50]
                if headers != HEADERS: raise ValueError('Workbook must contain the 50 Master CRM columns in their original order.')
                continue
            if not any(v != '' for v in values): continue
            values = (values+['']*50)[:50]
            yield {h:clean_value(h,v,epoch) for h,v in zip(headers,values)}
        if headers is None: raise ValueError('No Master CRM header row found.')


def import_file(path, master=False):
    with path.open('rb') as handle:
        digest = hashlib.file_digest(handle,'sha256').hexdigest()
    with connect() as con:
        existing = con.execute('SELECT rows FROM batches WHERE digest=?',(digest,)).fetchone()
        if existing: return {'rows':existing['rows'],'already_imported':True}
        batch = con.execute('INSERT INTO batches(digest,name,imported_at,rows) VALUES(?,?,?,0)',(digest,path.name,datetime.now(IST).isoformat())).lastrowid
        count = 0
        for row in extract(path,master):
            key = identity(row['Lead Number'])
            raw_id = con.execute('INSERT INTO raw(batch_id,lead_key,created,modified,payload) VALUES(?,?,?,?,?)',(batch,key,row['Created On'],row['Modified On'],json.dumps(row,ensure_ascii=False))).lastrowid
            if key is not None:
                con.execute('INSERT INTO current(lead_key,raw_id,trial_done) VALUES(?,?,?) ON CONFLICT(lead_key) DO UPDATE SET raw_id=excluded.raw_id,trial_done=MAX(current.trial_done,excluded.trial_done)',(key,raw_id,int(row['Trail Status']=='Trail Done')))
            count += 1
            if count%2000 == 0: JOB.update(rows=count,message=f'Cleaning and importing {count:,} rows…')
        if master:
            for values,_ in workbook_rows(path,'Location mapping'):
                if len(values)>1 and values[0] != '':
                    con.execute('INSERT OR IGNORE INTO locations VALUES(?,?)',(str(values[0]).casefold(),str(values[1])))
        con.execute('UPDATE batches SET rows=? WHERE id=?',(count,batch))
    return {'rows':count,'already_imported':False}


def start_import(path, master=False, remove_after=False):
    if not LOCK.acquire(blocking=False): raise ValueError('An import is already running.')
    JOB.update(state='running',rows=0,message='Reading workbook and applying V4 rules…')
    def work():
        try:
            result = import_file(path,master)
            JOB.update(state='complete',rows=result['rows'],message='This exact file was already imported; no rows added.' if result['already_imported'] else f"Imported {result['rows']:,} rows. Master history and Unique Leads updated.")
        except Exception as error:
            JOB.update(state='error',message='Import rolled back: '+str(error)[:220])
        finally:
            if remove_after: path.unlink(missing_ok=True)
            LOCK.release()
    threading.Thread(target=work,daemon=True).start()
    return dict(JOB)


def month(value):
    if not value: return ''
    date = datetime.fromisoformat(str(value))
    return f'{date:%Y} - M{date:%m} ({date:%b %y})'


def workbook_sport(sport, campaign, lead_sport):
    if 'table' in str(sport).lower(): sport = 'Table Tennis'
    if sport in ('', 0, None):
        campaign = str(campaign or '').lower()
        sport = next((label for needle,label in [('table','Table Tennis'),('badminton','Badminton'),('badmiton','Badminton'),('basketball','Basketball'),('football','Football'),('squash','Squash'),('tennis','Tennis'),('cricket','Cricket'),('chess','Chess')] if needle in campaign),'')
        if not sport:
            sport = lead_sport
            if 'table' in str(sport).lower(): sport = 'Table Tennis'
    return sport


def unique_row(row, trial_done, locations, opportunity_overrides=True):
    row = dict(row)
    row['Sports'] = workbook_sport(row['Sports'], row['Source Campaign'], row['Sport'])
    row['Location'] = next((row[h] for h in ['Location','Location9','Training Centre'] if row[h] not in ('',0)), '')
    # Historical Excel uses opportunity overrides; live API outcomes retain their activity source.
    status = row['Status8'] if opportunity_overrides else ''
    if status == 'Won':
        row.update({'Lead Outcome':'Connected','Lead Connected Outcome':'Interested','Trail Status':'Trail Done','Registration Status':'Registration Done'})
    else:
        if status == 'Lost': row['Registration Status'] = 'Not Interested'
        if status == 'Lost' and (row['Book Trail Date Time'] or row['Trail Followup Date Time']): row['Trail Status'] = 'Not Interested'
        elif trial_done: row['Trail Status'] = 'Trail Done'
        elif row['Trail Status'] in ('',0) and row['Book Trail Date Time']:
            row['Trail Status'] = 'Future Trial' if row['Book Trail Date Time'][:10] >= datetime.now(IST).date().isoformat() else 'Trial Status Not Updated'
    def number(v):
        try: return float(v or 0)
        except (TypeError,ValueError): return 0
    row['Counter'] = number(row['Lead Phone Follow UpTask Count'])+number(row['Phone Call Count'])
    row.update({'Modified On Month':month(row['Modified On']),'Created On Month':month(row['Created On']),'Location (Mapped)':locations.get(str(row['Location']).casefold(),''),'Trial Modified On Month':month(row['ActivityDate2'] or row['Modified On']),'Phone Call Task Modified On Month':month(row['ActivityDate'] or row['Modified On']),'Registration Task Modified On Month':month(row['ActivityDate4'] or row['Modified On'])})
    return row


def summary(database=None):
    today = datetime.now(IST).date()
    with connect(database) as con:
        total = con.execute('SELECT COUNT(*) FROM current').fetchone()[0]
        raw = con.execute('SELECT COUNT(*) FROM raw').fetchone()[0]
        counts = {}
        for label,day in [('today',today),('yesterday',today-timedelta(days=1))]:
            counts[label] = con.execute('SELECT COUNT(*) FROM current c JOIN raw r ON r.id=c.raw_id WHERE r.created>=? AND r.created<?',(day.isoformat(),(day+timedelta(days=1)).isoformat())).fetchone()[0]
        batches = [dict(r) for r in con.execute('SELECT name,imported_at,rows FROM batches ORDER BY id DESC LIMIT 10')]
        blank = con.execute('SELECT COUNT(*) FROM raw WHERE lead_key IS NULL').fetchone()[0]
    return {'total_unique':total,'master_rows':raw,**counts,'date':today.isoformat(),'batches':batches,'missing_ids':blank,'job':dict(JOB)}


TABLE_DATES = {'modified':'Modified On', 'created':'Created On', 'trial_booked':'Book Trail Date Time',
               'phone_followup':'Lead Follow Up Date Time', 'trial_followup':'Trail Followup Date Time',
               'registration_followup':'Registration Follow Up Date', 'payment_followup':'Payment Follow Up Date Time'}


def register_table_fields(con, view, preserve_manual):
    locations = dict(con.execute('SELECT source,target FROM locations')) if view == 'unique' else {}
    tables={r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    references=dict(con.execute('SELECT lead_key,centre FROM sports_reference_centres')) if view=='unique' and 'sports_reference_centres' in tables else {}
    aliases=dict(con.execute('SELECT source,target FROM sports_locations')) if view=='unique' and 'sports_locations' in tables else {}
    @lru_cache(maxsize=512)
    def projected(payload, trial_done):
        row = json.loads(payload)
        manual = str(row.get('Lead Number', '')).strip().casefold().startswith('manual')
        row = unique_row(row, trial_done, locations, opportunity_overrides=not preserve_manual) if view == 'unique' and not (preserve_manual and manual) else row
        if view=='unique' and (references or aliases):
            from backend import sports_centres
            row['Location (Mapped)'],_=sports_centres.resolve(identity(row.get('Lead Number')),row.get('Location',''),references,aliases)
        if view=='unique' and preserve_manual and not manual and row.get('Lead Phone Follow UpTask Count','') == '' and row.get('Phone Call Count','') == '':
            row['Counter']=''  # Unknown task coverage is distinct from a verified zero.
        return row
    def field(payload, trial_done, name):
        value = projected(payload, trial_done).get(name, '')
        if DATES.is_date_column(name) and isinstance(value, (int, float)):
            value = clean_value(name, value)
        text = str(value if value is not None else '').strip()
        if name == 'Sports':
            canonical = {s.casefold():s for s in ('Badminton','Basketball','Chess','Cricket','Football',
                         'Skating','Squash','Swimming','Table Tennis','Tennis','eSports')}
            text = canonical.get(text.casefold(), text)
        missing = ('', '0', '[no value]', 'null_value') if name in ('Sports','Lead Outcome') else ('', '[no value]', 'null_value')
        return '' if text.casefold() in missing else text
    if getattr(con, 'dialect', 'sqlite') != 'postgres':
        con.create_function('table_field', 3, field)
    return field


def column_expression(name, trial):
    if trial != '0' or DATES.is_date_column(name):
        return f"table_field(r.payload,{trial},'{name}')"
    raw=f"trim(COALESCE(CAST(json_extract(r.payload, '$.\"{name}\"') AS TEXT),''))"
    missing="'','[no value]','null_value'"+(",'0'" if name in ('Sports','Lead Outcome') else '')
    expression=f"CASE WHEN lower({raw}) IN ({missing}) THEN '' ELSE {raw} END"
    if name=='Sports':
        cases=' '.join(f"WHEN '{s.casefold()}' THEN '{s}'" for s in ('Badminton','Basketball','Chess','Cricket','Football','Skating','Squash','Swimming','Table Tennis','Tennis','eSports'))
        expression=f'CASE lower({expression}) {cases} ELSE {expression} END'
    return expression


def column_clauses(filters, trial, exclude=None):
    if not isinstance(filters, dict) or len(filters)>56: raise ValueError('Invalid column filters.')
    clauses=[];args=[]
    for name, rule in filters.items():
        if name not in HEADERS+DERIVED or not isinstance(rule,dict): raise ValueError('Invalid filter column.')
        if name==exclude: continue
        expression=column_expression(name,trial)
        if 'values' in rule:
            values=rule['values']
            if not isinstance(values,list) or len(values)>300 or any(not isinstance(v,str) or len(v)>10000 for v in values): raise ValueError('Invalid filter values.')
            if not values: clauses.append('0');continue
            clauses.append(expression+' IN ('+','.join('?' for _ in values)+')');args.extend(values)
        for bound,operator in (('from','>='),('through','<')):
            value=rule.get(bound,'')
            if not isinstance(value,str): raise ValueError('Invalid filter date.')
            if value:
                if not DATES.is_date_column(name): raise ValueError('Choose a date column.')
                parsed=datetime.strptime(value,'%Y-%m-%d')
                if bound=='through':value=(parsed+timedelta(days=1)).date().isoformat()
                clauses.append(expression+"<>'' AND "+expression+operator+'?');args.append(value)
        if rule.get('from') and rule.get('through') and rule['from']>rule['through']: raise ValueError('Invalid date range.')
    return clauses,args


def filter_options(view='unique', database=None, preserve_manual=False, column=None, filters=None, search='', q=''):
    if view not in ('master', 'unique'): raise ValueError('Choose a valid sheet.')
    if isinstance(storage.target(database or DB), storage.PostgresTarget):
        from backend import postgres_views
        return postgres_views.filter_options(view, database, preserve_manual, column, filters, search, q)
    source = 'raw r' if view == 'master' else 'current c JOIN raw r ON r.id=c.raw_id'
    trial = 'c.trial_done' if view == 'unique' else '0'
    with connect(database) as con:
        register_table_fields(con, view, preserve_manual)
        if column is not None:
            if column not in HEADERS+(DERIVED if view=='unique' else []): raise ValueError('Invalid filter column.')
            clauses,args=column_clauses(filters or {},trial,exclude=column)
            if DATES.is_date_column(column): return {'values':[], 'has_more':False, 'is_date':True}
            expression=column_expression(column,trial)
            if q:
                clauses.append("r.payload LIKE ? ESCAPE '!'");args.append('%'+q.replace('!','!!').replace('%','!%').replace('_','!_')+'%')
            if search:
                clauses.append(expression+" LIKE ? ESCAPE '!'");args.append('%'+search.replace('!','!!').replace('%','!%').replace('_','!_')+'%')
            where=' WHERE '+' AND '.join(clauses) if clauses else ''
            values=[r[0] for r in con.execute('SELECT DISTINCT '+expression+' AS value FROM '+source+where+' ORDER BY value LIMIT 201',args)]
            return {'values':values[:200],'has_more':len(values)>200,'is_date':DATES.is_date_column(column)}
        def choices(field):
            return sorted(r[0] for r in con.execute(f'SELECT DISTINCT table_field(r.payload,{trial},?) FROM '+source, (field,)))
        return {'sports': choices('Sports'), 'outcomes': choices('Lead Outcome')}


def query(view='unique',page=1,q='',start='',end='',database=None,preserve_manual=False,
          sports=None,outcome='',basis='modified',filters=None):
    if view not in ('master','unique') or page<1: raise ValueError('Invalid sheet or page.')
    if isinstance(storage.target(database or DB), storage.PostgresTarget):
        from backend import postgres_views
        return postgres_views.query(view, page, q, start, end, database, preserve_manual,
                                    sports, outcome, basis, filters)
    source = 'raw r' if view=='master' else 'current c JOIN raw r ON r.id=c.raw_id'
    clauses=[];args=[]
    if q:
        clauses.append('r.payload LIKE ? ESCAPE "!"');args.append('%'+q.replace('!','!!').replace('%','!%').replace('_','!_')+'%')
    if basis not in TABLE_DATES: raise ValueError('Choose a valid date field.')
    trial = 'c.trial_done' if view == 'unique' else '0'
    date_field = 'r.'+basis if basis in ('created','modified') else f"table_field(r.payload,{trial},'{TABLE_DATES[basis]}')"
    if start: clauses.append(date_field+'>=?');args.append(start)
    if end: clauses.append(date_field+"<>'' AND "+date_field+'<?');args.append((datetime.strptime(end,'%Y-%m-%d')+timedelta(days=1)).date().isoformat())
    if sports:
        if len(sports)>100 or any(len(s)>300 for s in sports): raise ValueError('Too many sport filters.')
        clauses.append(f"table_field(r.payload,{trial},'Sports') IN ("+','.join('?' for _ in sports)+')');args.extend(sports)
    if outcome:
        if len(outcome)>300: raise ValueError('Invalid outcome.')
        clauses.append(f"table_field(r.payload,{trial},'Lead Outcome')=?");args.append('' if outcome=='__blank__' else outcome)
    column_where,column_args=column_clauses(filters or {},trial)
    clauses.extend(column_where);args.extend(column_args)
    where=' WHERE '+' AND '.join(clauses) if clauses else ''
    with connect(database) as con:
        register_table_fields(con,view,preserve_manual)
        total=con.execute('SELECT COUNT(*) FROM '+source+where,args).fetchone()[0]
        extra=',c.trial_done' if view=='unique' else ''
        records=con.execute('SELECT r.id,r.payload'+extra+' FROM '+source+where+' ORDER BY r.id DESC LIMIT 100 OFFSET ?',args+[(page-1)*100]).fetchall()
        locations={r[0]:r[1] for r in con.execute('SELECT source,target FROM locations')} if view=='unique' else {}
        rows=[]
        for r in records:
            payload=json.loads(r['payload'])
            manual = preserve_manual and str(payload.get('Lead Number', '')).strip().casefold().startswith('manual')
            if view=='unique' and not manual:
                original_counter=payload.get('Counter','')
                payload=unique_row(payload,r['trial_done'],locations,opportunity_overrides=not preserve_manual)
                if preserve_manual and original_counter=='':payload['Counter']=''
            rows.append(payload)
    return {'columns':HEADERS+(DERIVED if view=='unique' else []),'rows':rows,'total':total,'page':page,'pages':max(1,(total+99)//100),'view':view}
