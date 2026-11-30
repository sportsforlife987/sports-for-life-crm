"""Stage a Master CRM workbook and verify it without modifying the live CRM."""
import argparse
import hashlib
import json
import sqlite3
from collections import Counter
from contextlib import closing
from datetime import date, datetime, time
from pathlib import Path
from tempfile import TemporaryDirectory
from xml.etree import ElementTree
from zipfile import ZipFile

from openpyxl import load_workbook
from openpyxl.utils.cell import range_boundaries

from backend import crm_store


def encode(values):
    def format_cell(value):
        if isinstance(value, (datetime, date, time)):
            return value.isoformat()
        raise TypeError(f'Unsupported workbook cell type: {type(value).__name__}')

    return json.dumps(values, default=format_cell, ensure_ascii=False, separators=(',', ':'))


def lead_key(value):
    if value is None or value == '':
        return None
    if isinstance(value, str):
        return 'text:' + value.casefold()
    return 'number:' + str(int(value) if isinstance(value, float) and value.is_integer() else value)


def workbook_table(path):
    with ZipFile(path) as archive:
        for name in archive.namelist():
            if name.startswith('xl/tables/') and name.endswith('.xml'):
                table = ElementTree.fromstring(archive.read(name))
                if table.get('name') == 'MasterCRMData':
                    return table.get('ref')
    raise ValueError('MasterCRMData table was not found.')


def formula_headers(path):
    book = load_workbook(path, read_only=True, data_only=False)
    try:
        row = next(book['Unique_Leads'].iter_rows(min_row=2, max_row=2, max_col=56, values_only=True))
        return {header: getattr(value, 'text', value)
                for header, value in zip(crm_store.HEADERS + crm_store.DERIVED, row)
                if str(getattr(value, 'text', value)).startswith('=')}
    finally:
        book.close()


def normalized(value):
    if value is None or value == '':
        return ''
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    if isinstance(value, datetime):
        return value.isoformat(timespec='seconds')
    return str(value)


def projection_input(values, epoch1904):
    row = {}
    for header, value in zip(crm_store.HEADERS, values):
        if not crm_store.DATES.is_date_column(header):
            row[header] = '' if value is None else value
        elif isinstance(value, datetime):
            row[header] = value.isoformat(timespec='seconds')
        elif isinstance(value, time):
            row[header] = '' if value == time() else value.isoformat()
        else:
            row[header] = crm_store.clean_value(header, value, epoch1904)
    return row


def stage(path, destination, report_path):
    with path.open('rb') as source:
        source_hash = hashlib.file_digest(source, 'sha256').hexdigest()
    table_range = workbook_table(path)
    first_column, first_row, last_column, last_row = range_boundaries(table_range)
    if (first_column, first_row, last_column) != (1, 1, 50):
        raise ValueError(f'Unexpected MasterCRMData table range: {table_range}')
    formulas = formula_headers(path)
    if 'UNIQUE(MasterCRMData[Lead Number])' not in formulas.get('Lead Number', ''):
        raise ValueError('Unique_Leads has an unexpected Lead Number formula.')

    destination.parent.mkdir(parents=True, exist_ok=True)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=destination.parent) as temp:
        candidate = Path(temp) / destination.name
        book = load_workbook(path, read_only=True, data_only=True)
        try:
            with closing(sqlite3.connect(candidate)) as con, con:
                report = load_and_verify(book, con, last_row)
        finally:
            book.close()
        report.update(workbook=str(path), sha256=source_hash, database=str(destination),
                      master_table_range=table_range, unique_lead_number_formula=formulas['Lead Number'],
                      example_reverse_lookup_formula=formulas['First Name'])
        with path.open('rb') as source:
            if hashlib.file_digest(source, 'sha256').hexdigest() != source_hash:
                raise RuntimeError('Workbook changed while staging.')
        candidate.replace(destination)
    report_path.write_text(json.dumps(report, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
    return report


def load_and_verify(book, con, last_row):
    con.executescript("""
        CREATE TABLE master_history(excel_row INTEGER PRIMARY KEY, lead_key TEXT, cells TEXT NOT NULL);
        CREATE TABLE unique_cached(excel_row INTEGER PRIMARY KEY, lead_key TEXT, cells TEXT NOT NULL);
        CREATE TABLE unique_selection(
            lead_key TEXT PRIMARY KEY, first_excel_row INTEGER NOT NULL,
            last_excel_row INTEGER NOT NULL REFERENCES master_history(excel_row), trial_done INTEGER NOT NULL
        );
        CREATE TABLE stage_metadata(name TEXT PRIMARY KEY, value TEXT NOT NULL);
    """)
    master = book['Master CRM File'].iter_rows(max_row=last_row, max_col=50, values_only=True)
    if list(next(master)) != crm_store.HEADERS:
        raise ValueError('Master CRM headers differ from the application headers.')
    first, last, manual = {}, {}, set()
    history_counts, blank_rows, unkeyed_rows = Counter(), 0, 0
    trial_done = set()
    source_digest = hashlib.sha256()

    def history():
        nonlocal blank_rows, unkeyed_rows
        for number, values in enumerate(master, 2):
            if all(value is None or value == '' for value in values):
                blank_rows += 1
                continue
            key, payload = lead_key(values[0]), encode(values)
            source_digest.update(encode((number, key, payload)).encode())
            if key is None:
                unkeyed_rows += 1
            else:
                first.setdefault(key, number)
                last[key] = (number, values)
                history_counts[key] += 1
                if key.startswith('text:manual'):
                    manual.add(key)
                if str(values[24]).casefold() == 'trail done':
                    trial_done.add(key)
            yield number, key, payload

    con.executemany('INSERT INTO master_history VALUES(?,?,?)', history())
    con.execute('CREATE INDEX master_history_lead ON master_history(lead_key,excel_row)')
    con.execute("""
        INSERT INTO unique_selection
        SELECT lead_key, MIN(excel_row), MAX(excel_row),
               MAX(CASE WHEN lower(json_extract(cells, '$[24]')) = 'trail done' THEN 1 ELSE 0 END)
        FROM master_history WHERE lead_key IS NOT NULL GROUP BY lead_key
    """)
    stored = {key: (start, end, done) for key, start, end, done in con.execute('SELECT * FROM unique_selection')}
    if stored != {key: (first[key], row[0], int(key in trial_done)) for key, row in last.items()}:
        raise RuntimeError('Stored first/last row selection differs from Excel row order.')
    stored_digest = hashlib.sha256()
    for row in con.execute('SELECT * FROM master_history ORDER BY excel_row'):
        stored_digest.update(encode(row).encode())
    if stored_digest.digest() != source_digest.digest():
        raise RuntimeError('Stored history differs from the source cells or row order.')

    headers = crm_store.HEADERS + crm_store.DERIVED
    unique = book['Unique_Leads'].iter_rows(max_col=56, values_only=True)
    if list(next(unique)) != headers:
        raise ValueError('Unique_Leads headers differ from the application headers.')
    locations = {}
    for source, target in book['Location mapping'].iter_rows(max_col=2, values_only=True):
        if source not in ('', None):
            locations.setdefault(str(source).casefold(), target if target is not None else '')
    cached_keys, errors, mismatches = [], Counter(), Counter()
    matches, compared, manual_compared, manual_matches = 0, 0, 0, 0
    status_overrides = Counter()

    def cached():
        nonlocal matches, compared, manual_compared, manual_matches
        for number, values in enumerate(unique, 2):
            key = lead_key(values[0])
            if key is None:
                continue
            yield number, key, encode(values)
            cached_keys.append(key)
            if key not in last:
                continue
            compared += 1
            is_manual = key in manual
            manual_compared += is_manual
            try:
                source = projection_input(last[key][1], book.epoch.year == 1904)
                projected = crm_store.unique_row(source, key in trial_done, locations)
            except (ValueError, TypeError) as error:
                errors[type(error).__name__] += 1
                continue
            different = [h for h, v in zip(headers, values)
                         if h != 'Lead Number' and normalized(v) != normalized(projected[h])]
            mismatches.update(different)
            if source['Status8'] in ('Won', 'Lost'):
                status_overrides[source['Status8']] += 1
            matches += not different
            manual_matches += is_manual and not different

    con.executemany('INSERT INTO unique_cached VALUES(?,?,?)', cached())
    con.execute('CREATE INDEX unique_cached_lead ON unique_cached(lead_key)')
    raw_count, manual_rows, repeated = con.execute("""
        SELECT COUNT(*), SUM(lead_key LIKE 'text:manual%'), COUNT(*) - COUNT(DISTINCT cells)
        FROM master_history
    """).fetchone()
    expected_rows = sum(history_counts.values()) + unkeyed_rows
    if raw_count != expected_rows or raw_count + blank_rows != last_row - 1:
        raise RuntimeError('Staged row counts do not reconcile with the workbook table.')
    if con.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
        raise RuntimeError('Staging database integrity check failed.')
    con.execute('INSERT INTO stage_metadata VALUES(?,?)', ('history_sha256', source_digest.hexdigest()))
    counts = Counter(cached_keys)
    return {
        'master_rows': raw_count, 'blank_table_rows': blank_rows, 'unkeyed_nonblank_rows': unkeyed_rows,
        'manual_ids': len(manual), 'manual_rows': manual_rows, 'unique_selected_ids': len(last),
        'identical_raw_row_copies_beyond_first': repeated,
        'rows_beyond_first_per_id': sum(n - 1 for n in history_counts.values()),
        'lead_3825_rows': history_counts['number:3825'] + history_counts['text:3825'],
        'zero_raw_rows_by_type': {k: n for k, n in history_counts.items() if k in ('number:0', 'text:0')},
        'zero_cached_rows_by_type': {k: n for k, n in counts.items() if k in ('number:0', 'text:0')},
        'cached_unique_rows': len(cached_keys),
        'cached_keys_absent_from_nonblank_raw': sorted(counts.keys() - last.keys()),
        'raw_keys_absent_from_cache': sorted(last.keys() - counts.keys()),
        'first_occurrence_order_matches_for_shared_keys': list(first) == [k for k in counts if k in last],
        'raw_history_and_last_occurrence_verified': True,
        'python_projection_rows_compared': compared,
        'python_projection_full_matches': matches,
        'python_projection_manual_rows_compared': manual_compared,
        'python_projection_manual_full_matches': manual_matches,
        'python_projection_errors': dict(errors),
        'python_projection_mismatches_by_column': dict(mismatches.most_common()),
        'python_projection_won_lost_inputs': dict(status_overrides),
    }


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--workbook', type=Path, default=crm_store.REFERENCE)
    parser.add_argument('--database', type=Path, default=crm_store.ROOT / 'local_data' / 'master_crm_stage.sqlite3')
    parser.add_argument('--report', type=Path, default=crm_store.ROOT / 'outputs' / 'day10_history_audit_v5' / 'staging_verification.json')
    args = parser.parse_args()
    if args.database.resolve() != (crm_store.ROOT / 'local_data' / 'master_crm_stage.sqlite3').resolve():
        parser.error('The staging database must use the isolated master_crm_stage.sqlite3 path.')
    print(json.dumps(stage(args.workbook.resolve(), args.database.resolve(), args.report.resolve()), indent=2))
