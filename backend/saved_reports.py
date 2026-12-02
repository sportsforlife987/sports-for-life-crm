"""Durable report definitions; values are always queried from live CRM."""
import json
import sqlite3
from backend import database as storage
from datetime import date, datetime, timezone
from pathlib import Path
from uuid import uuid4
from contextlib import contextmanager

DB = Path(__file__).resolve().parents[1] / 'local_data' / 'sports_reports.sqlite3'


@contextmanager
def connect():
    target = storage.target(DB)
    if isinstance(target, storage.PostgresTarget):
        with storage.connect(target) as con:
            if 'reports' not in con.table_names():
                con.execute('CREATE TABLE IF NOT EXISTS reports (id TEXT PRIMARY KEY, name TEXT NOT NULL, definition TEXT NOT NULL, updated_at TEXT NOT NULL)')
            yield con
        return
    DB.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(DB)
    con.row_factory = sqlite3.Row
    try:
        with con:
            con.execute('CREATE TABLE IF NOT EXISTS reports (id TEXT PRIMARY KEY, name TEXT NOT NULL, definition TEXT NOT NULL, updated_at TEXT NOT NULL)')
            yield con
    finally:
        con.close()


def validate(value):
    if not isinstance(value, dict):
        raise ValueError('Provide a report name and settings.')
    name = value.get('name')
    settings = value.get('settings')
    if not isinstance(name, str) or not 1 <= len(name.strip()) <= 100:
        raise ValueError('Use a report name between 1 and 100 characters.')
    if not isinstance(settings, dict):
        raise ValueError('Report settings are required.')
    choices = {'report': {'overview', 'leads', 'calls', 'interest', 'trials', 'registrations', 'won'},
               'layout': {'status', 'month', 'month_status'}, 'basis': {'created', 'modified'},
               'source': {'api', 'all', 'manual', 'workbook', 'leadsquared'}}
    result = {}
    for key, allowed in choices.items():
        if settings.get(key) not in allowed:
            raise ValueError('Choose valid report settings.')
        result[key] = settings[key]
    if result['source'] == 'workbook' and (result['report'], result['basis']) != ('leads', 'created'):
        raise ValueError('The staged workbook is available for Created On > Leads Created.')
    if result['source'] == 'leadsquared' and result['report'] != 'leads':
        raise ValueError('LeadSquared Sport is available for lead reports.')
    if result['report'] == 'won' and (result['basis'], result['layout'], result['source']) != ('created', 'status', 'api'):
        raise ValueError('Won leads uses Created On and API lead records.')
    result['centre_basis'] = settings.get('centre_basis', 'raw')
    if result['centre_basis'] not in ('raw', 'mapped'):
        raise ValueError('Choose recorded or workbook-mapped centres.')
    if result['report'] == 'overview' and result['layout'] == 'month_status':
        raise ValueError('Sports overview does not support month and status columns.')
    for key in ('start', 'end', 'sport', 'centre'):
        text = settings.get(key, '')
        if not isinstance(text, str) or len(text) > 300:
            raise ValueError('Invalid filter value.')
        if key in ('start', 'end') and text:
            date.fromisoformat(text)
        result[key] = text
    if result['start'] and result['end'] and result['start'] > result['end']:
        raise ValueError('Start date must be on or before end date.')
    result['trial_done_only'] = settings.get('trial_done_only', False)
    if not isinstance(result['trial_done_only'], bool):
        raise ValueError('Invalid completed trials setting.')
    expanded = value.get('expanded', [])
    if not isinstance(expanded, list) or len(expanded) > 200 or any(not isinstance(x, str) or len(x) > 300 for x in expanded):
        raise ValueError('Invalid expanded centres.')
    return name.strip(), {'settings': result, 'expanded': expanded}


def list_reports():
    with connect() as con:
        return [dict(id=r['id'], name=r['name'], updated_at=r['updated_at'], **json.loads(r['definition']))
                for r in con.execute('SELECT * FROM reports ORDER BY updated_at DESC, id')]


def save(value, report_id=None):
    name, definition = validate(value)
    updated = datetime.now(timezone.utc).isoformat()
    with connect() as con:
        if report_id:
            if not con.execute('SELECT 1 FROM reports WHERE id=?', (report_id,)).fetchone():
                raise LookupError('Saved report no longer exists. Save a new report.')
            con.execute('UPDATE reports SET name=?, definition=?, updated_at=? WHERE id=?',
                        (name, json.dumps(definition), updated, report_id))
        else:
            report_id = str(uuid4())
            con.execute('INSERT INTO reports VALUES (?,?,?,?)', (report_id, name, json.dumps(definition), updated))
    return dict(id=report_id, name=name, updated_at=updated, **definition)


def delete(report_id):
    with connect() as con:
        return con.execute('DELETE FROM reports WHERE id=?', (report_id,)).rowcount > 0


def rename(report_id, value):
    name = value.get('name') if isinstance(value, dict) else None
    if not isinstance(name, str) or not 1 <= len(name.strip()) <= 100:
        raise ValueError('Use a report name between 1 and 100 characters.')
    updated = datetime.now(timezone.utc).isoformat()
    with connect() as con:
        if not con.execute('UPDATE reports SET name=?,updated_at=? WHERE id=?', (name.strip(), updated, report_id)).rowcount:
            raise LookupError('Saved report no longer exists. Refresh the saved reports list.')
        row = con.execute('SELECT * FROM reports WHERE id=?', (report_id,)).fetchone()
        return dict(id=row['id'],name=row['name'],updated_at=row['updated_at'],**json.loads(row['definition']))
