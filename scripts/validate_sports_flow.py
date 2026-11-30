"""Reconcile three Sports Flow reports with stored CRM and a read-only workbook."""
from collections import Counter
from datetime import datetime
import hashlib
import json
from pathlib import Path
import urllib.request

from backend import crm_store
from backend import live_crm
from backend import saved_reports
from backend import sports_flow

ROOT = Path(__file__).resolve().parents[1]
WORKBOOK = ROOT / 'Master CRM' / 'Master_CRM_File_Optimized V3 (3).xlsx'


def label(value, missing='Not recorded'):
    text = str(value if value is not None else '').strip()
    return missing if text.casefold() in ('', '0', '[no value]', 'null_value') else text


def normalize(field, value, epoch=False):
    if value in ('', None): return ''
    if crm_store.DATES.is_date_column(field) and isinstance(value, str):
        try: return datetime.fromisoformat(value).isoformat(timespec='seconds')
        except ValueError: pass
    return str(crm_store.clean_value(field, value, epoch)).strip()


def run():
    today = datetime.now(crm_store.IST).date().isoformat()
    start = '2026-04-01'
    output = ROOT / 'local_data' / 'sports-validation'
    output.mkdir(parents=True, exist_ok=True)
    with live_crm.connect(snapshot=True) as con:
        records = con.execute('SELECT c.lead_key,c.trial_done,r.created,r.payload FROM current c JOIN raw r ON r.id=c.raw_id').fetchall()
        references = dict(con.execute('SELECT lead_key,centre FROM sports_reference_centres'))
        aliases = dict(con.execute('SELECT source,target FROM sports_locations'))
        manifest = con.execute("SELECT value FROM sync_meta WHERE key='sports_centre_reference_manifest'").fetchone()
    current = {r['lead_key']: r for r in records}
    selected = [r for r in records if start <= (r['created'] or '')[:10] <= today]
    independent = {key: Counter() for key in ('leads', 'calls', 'trials')}
    cells = {key: Counter() for key in independent}
    api = manual = 0
    for record in selected:
        row = json.loads(record['payload'])
        is_manual = record['lead_key'].strip().casefold().startswith('manual')
        manual += is_manual; api += not is_manual
        # Independent counting from the joined current CRM population. The shared
        # projection is used only for the same Sports/centre display definitions.
        if not is_manual:
            projected = crm_store.unique_row(row, record['trial_done'], {}, opportunity_overrides=False)
        else: projected = row
        sport = label(projected.get('Sports'), '') or label(projected.get('Sport'), 'Unclassified sport')
        sport = sports_flow.SPORT_NAMES.get(sport.casefold(), sport)
        if record['lead_key'] in references:
            centre = references[record['lead_key']] or 'Centre not recorded'
        else:
            location = str(projected.get('Location', '')).casefold()
            centre = (str(aliases[location]) if aliases[location] not in ('', None) else 'Centre not recorded') if location in aliases else 'Unmapped centre'
        call = label(row.get('Lead Outcome'))
        trial = label(row.get('Trail Status'))
        if not is_manual:
            if record['trial_done']: trial = 'Trail Done'
            elif row.get('Trail Status') in ('', 0) and row.get('Book Trail Date Time'):
                trial = 'Future Trial' if row['Book Trail Date Time'][:10] >= today else 'Trial Status Not Updated'
        for report, status in (('leads', 'Leads'), ('calls', call), ('trials', trial)):
            if report == 'trials' and status == 'Not recorded': continue
            independent[report][status] += 1
            cells[report][(sport, centre, status)] += 1
    print(json.dumps({'stage': 'CRM counted', 'selected_leads': len(selected), 'manual': manual}), flush=True)
    comparisons = []
    definitions = []
    for report, title in (('leads', 'Check · Leads by sport and centre'), ('calls', 'Check · Call outcomes by sport and centre'), ('trials', 'Check · Trial status by sport and centre')):
        settings = dict(report=report, layout='status', basis='created', source='all', start=start, end=today,
                        sport='', centre='', trial_done_only=False, centre_basis='mapped')
        url = 'http://127.0.0.1:8000/api/crm/sports-flow?' + __import__('urllib.parse', fromlist=['urlencode']).urlencode(settings)
        with urllib.request.urlopen(url, timeout=120) as response: result = json.load(response)
        observed = Counter({column['key']: value for column, value in zip(result['columns'], result['totals']['values'])})
        observed_cells = Counter()
        for sport in result['rows']:
            for centre in sport['centres']:
                for column, count in zip(result['columns'], centre['values']):
                    if count: observed_cells[(sport['name'], centre['name'], column['key'])] = count
        mismatch = cells[report] != observed_cells or independent[report] != observed
        check = {'report': report, 'crm_total': sum(independent[report].values()), 'sports_flow_total': result['report_count'],
                 'all_cells_match': not mismatch, 'status_counts': dict(observed),
                 'sport_groups': len(result['rows']), 'centre_groups': sum(len(s['centres']) for s in result['rows'])}
        comparisons.append(check)
        if mismatch:
            (output / 'crm-mismatch.json').write_text(json.dumps(check, indent=2), encoding='utf-8')
            raise ValueError('Sports Flow differs from the stored CRM: ' + report)
        definitions.append({'name': title, 'settings': settings, 'expanded': []})
        print(json.dumps({'stage': 'report checked', **check}), flush=True)

    workbook_rows = crm_store.workbook_rows(WORKBOOK, 'Unique_Leads')
    headers, _ = next(workbook_rows)
    workbook = {}; raw_count = 0; selected_rows = 0
    for values, epoch in workbook_rows:
        row = dict(zip(headers, values)); key = crm_store.identity(row.get('Lead Number'))
        if key is None: continue
        raw_count += 1
        created = crm_store.clean_value('Created On', row.get('Created On', ''), epoch)
        row['_created'] = created
        if start <= str(created)[:10] <= today: selected_rows += 1
        row['_epoch1904'] = epoch
        workbook[key] = row  # Last occurrence, matching current-reference policy.
    wb_selected = {key: row for key, row in workbook.items() if start <= str(row['_created'])[:10] <= today}
    db_selected = {r['lead_key']: r for r in selected}
    common = wb_selected.keys() & db_selected.keys()
    differences = Counter(); manual_differences = Counter(); example_ids = {}
    manual_full = Counter(); manual_compared = 0; centre_differences = 0
    for key in common:
        raw = json.loads(db_selected[key]['payload']); stored = raw; reference = wb_selected[key]
        is_manual = key.strip().casefold().startswith('manual')
        if not is_manual:
            stored = crm_store.unique_row(stored, db_selected[key]['trial_done'], {}, opportunity_overrides=False)
        for field in ('Sports', 'Lead Outcome', 'Trail Status', 'Registration Status'):
            left, right = label(stored.get(field)), label(reference.get(field))
            if left != right:
                differences[field] += 1
                if is_manual: manual_differences[field] += 1
                example_ids.setdefault(field, [])
                if len(example_ids[field]) < 10: example_ids[field].append(key)
        if is_manual:
            manual_compared += 1
            for field in crm_store.HEADERS:
                if normalize(field, raw.get(field, '')) != normalize(field, reference.get(field, ''), reference['_epoch1904']):
                    manual_full[field] += 1
        from backend import sports_centres
        mapped, _ = sports_centres.resolve(key, stored.get('Location', ''), references, aliases)
        value = reference.get('Location (Mapped)', '')
        expected = 'Centre not recorded' if value in ('', None) else str(value)
        centre_differences += mapped != expected
    # Inspect the cached worksheet, but do not guess the hidden selection behind
    # '(Multiple Items)' or treat Count of Lead Number as a distinct count.
    cached_totals = []
    for values, _ in crm_store.workbook_rows(WORKBOOK, 'Sport Flow'):
        if values and str(values[0]).strip().casefold() == 'grand total':
            cached_totals.append(values[1] if len(values) > 1 else None)
    workbook_check = {'file': WORKBOOK.name, 'sha256': hashlib.sha256(WORKBOOK.read_bytes()).hexdigest(),
        'physical_nonblank_id_rows': raw_count, 'distinct_ids': len(workbook),
        'selected_physical_rows': selected_rows, 'selected_distinct_ids': len(wb_selected),
        'shared_selected_ids': len(common), 'only_in_saved_crm': len(db_selected.keys() - wb_selected.keys()),
        'only_in_workbook': len(wb_selected.keys() - db_selected.keys()),
        'workbook_manual_ids': sum(k.strip().casefold().startswith('manual') for k in wb_selected),
        'field_differences_on_shared_ids': dict(differences), 'manual_field_differences': dict(manual_differences),
        'manual_records_compared_all_50_fields': manual_compared, 'manual_full_field_differences': dict(manual_full),
        'centre_assignment_differences_on_shared_ids': centre_differences,
        'cached_sport_flow_first_pivot_grand_totals': cached_totals,
        'mapping_source': json.loads(manifest[0]).get('file') if manifest else None,
        'comparison_note': 'Identical Created On date range and last occurrence per ID. Workbook cached pivots may use different month selections and count repeated IDs. API field timestamps may be newer or partially synced.'}
    # Keep mismatch examples private and free of names/phone numbers.
    (output / 'difference-example-ids.json').write_text(json.dumps(example_ids, indent=2), encoding='utf-8')
    existing = {r['name']: r for r in saved_reports.list_reports()}
    saved = []
    for definition in definitions:
        prior = existing.get(definition['name'])
        report = saved_reports.save(definition, prior['id'] if prior else None)
        saved.append({'id': report['id'], 'name': report['name']})
    result = {'checked_at': datetime.now(crm_store.IST).isoformat(), 'dates': {'start': start, 'end': today},
        'crm_selected_leads': len(selected), 'api_leads': api, 'manual_records': manual,
        'crm_report_checks': comparisons, 'workbook_comparison': workbook_check, 'created_reports': saved,
        'manual_only_in_crm': sum(k.strip().casefold().startswith('manual') for k in db_selected.keys() - wb_selected.keys()),
        'manual_only_in_workbook': sum(k.strip().casefold().startswith('manual') for k in wb_selected.keys() - db_selected.keys())}
    (output / 'results.json').write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(result, ensure_ascii=True), flush=True)


if __name__ == '__main__': run()
