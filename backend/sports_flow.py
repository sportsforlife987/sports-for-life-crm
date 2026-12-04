"""Read-only sport and centre pivots over CRM and staged workbook records."""
import json
import sqlite3
from collections import Counter, defaultdict
from contextlib import closing
from datetime import date, timedelta

from backend import crm_store
from backend import live_crm
from backend import sports_centres

WORKBOOK_STAGE = crm_store.ROOT / 'local_data' / 'master_crm_stage.sqlite3'
REPORTS = {'overview', 'leads', 'calls', 'interest', 'trials', 'registrations', 'won'}
ACTIVITY_DATE_FIELDS = {'calls': 'ActivityDate', 'interest': 'ActivityDate',
                        'trials': 'ActivityDate2', 'registrations': 'ActivityDate4'}
DATE_LABELS = {'ActivityDate': 'Phone Call Task Modified On', 'ActivityDate2': 'Trial Modified On',
               'ActivityDate4': 'Registration Task Modified On'}
SPORT_NAMES = {s.casefold(): s for s in ('Badminton', 'Basketball', 'Chess', 'Cricket',
               'Football', 'Skating', 'Squash', 'Swimming', 'Table Tennis', 'Tennis', 'eSports')}
OVERVIEW = ['Leads', 'Connected', 'Not connected', 'Outcome not recorded',
            'Interested', 'Trials done', 'Registrations done']
STATUS_ORDER = {
    'calls': ['Not recorded', 'Connected', 'Not Connected'],
    'interest': ['Not recorded', 'Conversation in Progress', 'Interested', 'Not Eligible', 'Not Interested'],
    'trials': ['Future Trial', 'Not Interested', 'Trail Done', 'Trail Rescheduled', 'Trial Follow-up', 'Trial Status Not Updated'],
    'registrations': ['Not Interested', 'Registration Done', 'Registration Not Done'],
    'won': ['Won'],
}


def label(value, missing='Not recorded'):
    text = str(value if value is not None else '').strip()
    return missing if text.casefold() in ('', '0', '[no value]', 'null_value') else text


def workbook_records(first, last):
    if not WORKBOOK_STAGE.is_file():
        raise ValueError('The staged Master CRM workbook is unavailable.')
    headers = crm_store.HEADERS + crm_store.DERIVED
    with closing(sqlite3.connect(WORKBOOK_STAGE.as_uri() + '?mode=ro', uri=True)) as con:
        rows = con.execute("""
            SELECT lead_key, cells FROM unique_cached
            WHERE (? = '' OR json_extract(cells, '$[8]') >= ?)
              AND (? = '' OR json_extract(cells, '$[8]') < ?)
            ORDER BY excel_row
        """, (first, first, last, last))
        records = []
        for key, payload in rows:
            row = dict(zip(headers, json.loads(payload)))
            records.append({'lead_key': key.removeprefix('text:'), 'created': row['Created On'], 'workbook_row': row})
        return records


def live_records(centre_basis, use_workbook_sport, leadsquared=False, *, opportunity_status=False,
                 workbook_rules=False, date_activity=None, basis='created', first='', last=''):
    live_crm.initialize()
    with live_crm.connect(snapshot=True) as con:
        con.execute('BEGIN')
        prospect = """lower(json_extract(a.payload,'$."ProspectID"'))"""
        if leadsquared:
            query = 'SELECT a.lead_key, c.trial_done, r.payload, a.payload AS api_payload'
            tables_sql = ' FROM api_records a LEFT JOIN current c ON c.lead_key=a.lead_key LEFT JOIN raw r ON r.id=c.raw_id'
        else:
            query = 'SELECT c.lead_key,c.trial_done,r.created,r.modified,r.payload'
            tables_sql = ' FROM current c JOIN raw r ON r.id=c.raw_id LEFT JOIN api_records a ON a.lead_key=c.lead_key'
        tables_sql += f' LEFT JOIN phone_latest p ON p.prospect_id={prospect}'
        query += ', p.payload AS phone_payload'
        for kind in ('trial', 'registration'):
            query += f', {kind}.payload AS {kind}_payload'
            tables_sql += f' LEFT JOIN {kind}_latest {kind} ON {kind}.prospect_id={prospect}'
        if use_workbook_sport:
            query += """, CASE WHEN a.lead_key IS NULL THEN json_extract(r.payload,'$."Sports"')
                               ELSE json_extract(p.payload,'$."Sports"') END AS activity_sport"""
        if date_activity:
            alias, event = {'phone': ('p', 200), 'trial': ('trial', 202),
                            'registration': ('registration', 201)}[date_activity]
            con.create_function('selected_activity_id', 1, lambda rank: str(rank or '').rsplit('|', 1)[-1])
            query += ', d.activity_date AS matched_activity_date'
            tables_sql += f'''
                LEFT JOIN activity_dates d ON d.activity_id=selected_activity_id({alias}.rank)
                AND d.prospect_id={prospect} AND d.event={event}
            '''
        if workbook_rules:
            query += ', completed_trial.prospect_id AS completed_trial_history'
            tables_sql += f"""
                LEFT JOIN (
                    SELECT DISTINCT prospect_id FROM trial_records
                    WHERE json_extract(payload,'$."Trail Status"')='Trail Done'
                ) completed_trial ON completed_trial.prospect_id={prospect}
            """
        if workbook_rules:
            query += ', o.status AS opportunity_status'
            tables_sql += f' LEFT JOIN opportunity_latest o ON o.prospect_id={prospect}'
        conditions = []
        parameters = []
        if opportunity_status:
            tables_sql += f' JOIN opportunity_latest o ON o.prospect_id={prospect}'
            conditions.append("o.status='Won'")
        # These reports use the stored lead timestamp directly. Activity reports
        # and raw LeadSquared reports still resolve their timestamps in Python.
        if not leadsquared and not date_activity:
            timestamp = 'r.created' if basis == 'created' else 'r.modified'
            if first:
                conditions.append(f'{timestamp} >= ?')
                parameters.append(first)
            if last:
                conditions.append(f"{timestamp} <> '' AND {timestamp} < ?")
                parameters.append(last)
        if conditions:
            tables_sql += ' WHERE ' + ' AND '.join(conditions)
        if leadsquared:
            tables_sql += ' ORDER BY a.lead_key'
        records = con.execute(query + tables_sql, parameters).fetchall()
        locations = {r[0]: r[1] for r in con.execute('SELECT source,target FROM locations')}
        tables = con.table_names() if getattr(con, 'dialect', 'sqlite') == 'postgres' else set()
        if 'sports_locations' not in tables:
            con.execute('CREATE TABLE IF NOT EXISTS sports_locations(source TEXT PRIMARY KEY,target TEXT)')
        report_locations = {r[0]: r[1] for r in con.execute('SELECT source,target FROM sports_locations')}
        if 'sports_reference_centres' not in tables:
            con.execute('CREATE TABLE IF NOT EXISTS sports_reference_centres(lead_key TEXT PRIMARY KEY,centre TEXT)')
        reference_centres = {r[0]: r[1] for r in con.execute('SELECT lead_key,centre FROM sports_reference_centres')}
        if centre_basis == 'mapped' and not report_locations:
            raise ValueError('Workbook centre mapping is unavailable. Choose recorded locations.')
        completed = con.execute("SELECT value FROM sync_meta WHERE key='completed_at'").fetchone()
        metadata = {r[0]: r[1] for r in con.execute("""
            SELECT key,value FROM sync_meta WHERE key IN (
                'phone_completed_at','trial_completed_at','registration_completed_at',
                'payment_completed_at','enrichment_completed_at','activity_dates_completed_at','opportunity_completed_at',
                'hosted_activity_dates_cursor','hosted_opportunity_cursor'
            )
        """)}
        watermarks = {key: value for key, value in metadata.items() if key.endswith('_completed_at')}
        progress = {key.removeprefix('hosted_').removesuffix('_cursor'): json.loads(value)['page'] - 1
                    for key, value in metadata.items() if key.endswith('_cursor')}
    return records, locations, report_locations, reference_centres, completed, watermarks, progress


def pivot(report='overview', layout='status', basis='created', source='all',
          start='', end='', sport='', centre='', trial_done_only=False, centre_basis='raw'):
    if report not in REPORTS or layout not in ('status', 'month', 'month_status') or basis not in ('created', 'modified') or source not in ('api', 'manual', 'all', 'workbook', 'leadsquared'):
        raise ValueError('Choose a valid report, layout, date basis and source.')
    if centre_basis not in ('raw', 'mapped'):
        raise ValueError('Choose recorded or workbook-mapped centres.')
    if report == 'won' and (basis, layout, source) != ('created', 'status', 'api'):
        raise ValueError('Won leads uses Created On and API lead records.')
    workbook = source == 'workbook'
    leadsquared = source == 'leadsquared'
    if workbook and (report, basis) != ('leads', 'created'):
        raise ValueError('The staged workbook is available for Created On > Leads Created.')
    if leadsquared and report != 'leads':
        raise ValueError('LeadSquared Sport is available for lead reports.')
    try:
        first = date.fromisoformat(start).isoformat() if start else ''
        last = (date.fromisoformat(end) + timedelta(days=1)).isoformat() if end else ''
    except (ValueError, OverflowError):
        raise ValueError('Choose valid dates.') from None
    if first and last and first >= last:
        raise ValueError('Start date must be on or before end date.')
    activity_field = ACTIVITY_DATE_FIELDS.get(report) if basis == 'modified' else None
    date_label = 'Created On' if basis == 'created' else DATE_LABELS.get(activity_field, 'Modified On')
    date_activity = {'calls': 'phone', 'interest': 'phone', 'trials': 'trial',
                     'registrations': 'registration'}.get(report) if basis == 'modified' else None
    monthly_phone = date_activity == 'phone' and report == 'calls' and layout == 'month_status'
    registration_by_centre = date_activity == 'registration' and layout == 'status' and not trial_done_only
    workbook_rules = leadsquared or (source == 'api' and report in ('calls', 'interest', 'trials', 'registrations')
                                     and (basis == 'created' or layout == 'month_status'))
    monthly_activity = None
    if (basis, layout) == ('modified', 'month_status'):
        monthly_activity = {'trials': 'trial', 'registrations': 'registration'}.get(report)
    use_workbook_sport = not (workbook or leadsquared) and (report, basis) == ('leads', 'created')
    if workbook:
        records = workbook_records(first, last)
        centre_basis = 'mapped'
        completed, watermarks, progress = None, {}, {}
    else:
        records, locations, report_locations, reference_centres, completed, watermarks, progress = live_records(
            centre_basis, use_workbook_sport, leadsquared, opportunity_status=report == 'won',
            workbook_rules=workbook_rules, date_activity=date_activity, basis=basis, first=first, last=last)
    groups = defaultdict(Counter)
    children = defaultdict(lambda: defaultdict(Counter))
    totals = Counter()
    sports = set(); centres = set(); months = set(); statuses = set()
    summary = Counter(); undated = 0; report_count = 0
    unmapped = 0; reference_used = 0; centre_sources = Counter()
    seen_prospects = set()
    include_monthly_breakdowns = (report, layout, basis, source) == ('leads', 'month', 'created', 'leadsquared')
    monthly_outcomes = defaultdict(Counter)
    outcome_totals = Counter()
    monthly_connected = defaultdict(Counter)
    connected_totals = Counter()
    monthly_trials = defaultdict(Counter)
    trial_totals = Counter()
    monthly_registrations = defaultdict(Counter)
    registration_totals = Counter()
    for record in records:
        manual = str(record['lead_key']).strip().casefold().startswith('manual')
        if source in ('api', 'leadsquared') and manual or source == 'manual' and not manual:
            continue
        if leadsquared:
            api = json.loads(record['api_payload'])
            prospect_id = str(api.get('ProspectID') or '').strip().casefold()
            if not prospect_id or prospect_id in seen_prospects:
                continue
            seen_prospects.add(prospect_id)
            stamp = live_crm.api_date(api.get('CreatedOn' if basis == 'created' else 'ModifiedOn'))
        else:
            stamp = record[basis] or ''
        row = record['workbook_row'] if workbook else None
        if activity_field:
            row = json.loads(record['payload'])
            activity_date = record['matched_activity_date']
            if activity_date is None:
                activity_date = row.get(activity_field)
            if label(activity_date, '') and isinstance(activity_date, (int, float)):
                activity_date = crm_store.clean_value(activity_field, activity_date)
            activity_date = label(activity_date, '')
            stamp = activity_date or stamp
        if first and stamp < first or last and (not stamp or stamp >= last):
            continue
        if workbook:
            row_sport = str(row.get('Sports') or '(blank)')
            mapped = row.get('Location (Mapped)')
            row_centre = '(blank)' if mapped in ('', None) else str(mapped)
            centre_source = 'workbook'
        else:
            row = json.loads(record['payload']) if record['payload'] else live_crm.map_row(api)
            if not manual:
                for kind in ('phone', 'trial', 'registration'):
                    projection = record[f'{kind}_payload']
                    if projection:
                        row.update(json.loads(projection))
                if workbook_rules and record['opportunity_status']:
                    row['Status8'] = record['opportunity_status']
            if not manual:
                trial_done = record['trial_done']
                if workbook_rules:
                    trial_done = trial_done or record['completed_trial_history']
                row = crm_store.unique_row(
                    row, trial_done, locations, opportunity_overrides=workbook_rules)
            if include_monthly_breakdowns:
                row_sport = label(api.get(live_crm.FIELD_MAP['Sport']), 'Unclassified sport')
            elif use_workbook_sport:
                activity_sport = row.get('Sports') if manual else record['activity_sport']
                row_sport = label(crm_store.workbook_sport(activity_sport, row.get('Source Campaign'),
                                                          row.get('Sport')), 'Unclassified sport')
            else:
                row_sport = label(row.get('Sports'), '') or label(row.get('Sport'), 'Unclassified sport')
            row_sport = SPORT_NAMES.get(row_sport.casefold(), row_sport)
            row_centre = (label(row.get('Location'), '') or label(row.get('Location9'), '')
                          or label(row.get('Training Centre'), 'Unclassified centre'))
            if centre_basis == 'mapped':
                row_centre, centre_source = sports_centres.resolve(record['lead_key'], row.get('Location', ''), reference_centres, report_locations)
        sports.add(row_sport)
        if not sport or sport == row_sport:
            centres.add(row_centre)
        if sport and row_sport != sport or centre and row_centre != centre:
            continue
        call = label(row.get('Lead Outcome'))
        interest = label(row.get('Lead Connected Outcome'))
        trial = label(row.get('Trail Status'))
        registration = label(row.get('Registration Status'))
        summary['leads'] += 1
        if centre_basis == 'mapped':
            reference_used += centre_source == 'reference_lead'
            centre_sources[centre_source] += 1
        unmapped += centre_basis == 'mapped' and row_centre == 'Unmapped centre'
        summary['connected'] += call == 'Connected'
        summary['trials_done'] += trial == 'Trail Done'
        summary['registrations_done'] += registration == 'Registration Done'
        summary['manual'] += manual
        month = stamp[:7] if stamp else 'Undated'
        if include_monthly_breakdowns and label(row.get('Lead Number') or api.get('ProspectAutoId'), ''):
            sport_name = row_sport
            monthly_outcomes[sport_name][month, call] += 1
            outcome_totals[month, call] += 1
            if call == 'Connected':
                monthly_connected[sport_name][month, interest] += 1
                connected_totals[month, interest] += 1
            if trial != 'Not recorded':
                monthly_trials[sport_name][month, trial] += 1
                trial_totals[month, trial] += 1
            if trial == 'Trail Done' and registration != 'Not recorded':
                monthly_registrations[sport_name][month, registration] += 1
                registration_totals[month, registration] += 1
        if monthly_phone and call == 'Connected':
            monthly_connected[row_sport][month, interest] += 1
            connected_totals[month, interest] += 1
        undated += not bool(stamp)
        if report == 'interest' and call != 'Connected':
            continue
        if report == 'trials' and trial == 'Not recorded':
            continue
        if report == 'registrations' and ((registration == 'Not recorded' and not registration_by_centre)
                                          or (trial_done_only and trial != 'Trail Done')):
            continue
        status = {'overview':'Leads', 'leads':'Leads', 'calls':call, 'interest':interest,
                  'trials':trial, 'registrations':registration, 'won':'Won'}[report]
        if workbook and layout == 'status':
            status = 'Count of Lead Number'
        statuses.add(status); months.add(month); report_count += 1
        metrics = {'Leads':1, 'Connected':int(call == 'Connected'),
                   'Not connected':int(call == 'Not Connected'),
                   'Outcome not recorded':int(call == 'Not recorded'),
                   'Interested':int(call == 'Connected' and interest == 'Interested'),
                   'Trials done':int(trial == 'Trail Done'),
                   'Registrations done':int(registration == 'Registration Done')}
        if layout == 'status':
            values = metrics if report == 'overview' else {status:1}
        elif layout == 'month' or report == 'overview':
            values = {month:1}
        else:
            values = {month + '|' + status:1}
        groups[row_sport].update(values)
        children[row_sport][row_centre].update(values)
        totals.update(values)
    ordered_months = sorted(months, key=lambda x:(x == 'Undated', x))
    preferred = STATUS_ORDER.get(report, ['Leads'])
    ordered_statuses = [s for s in preferred if s in statuses] + sorted(statuses - set(preferred))
    if monthly_phone:
        ordered_statuses = preferred + sorted(statuses - set(preferred))
    if layout == 'status':
        if report in ('calls', 'interest', 'trials', 'won') or (report == 'registrations' and trial_done_only):
            ordered_statuses = preferred + sorted(statuses - set(preferred))
        if registration_by_centre:
            ordered_statuses = ['Not recorded', *preferred] + sorted(statuses - set(preferred) - {'Not recorded'})
        labels = {
            'calls': {'Not recorded': '(blank)' if date_activity == 'phone' else 'No call outcome recorded'},
            'interest': {'Not recorded': 'No connected outcome recorded'},
            'trials': {'Trail Done': 'Trial Done', 'Trail Rescheduled': 'Trial Rescheduled'},
            'registrations': {'Not recorded': '(blank)'},
        }.get(report, {})
        columns = [{'key':s,'label':labels.get(s, s),'group':''}
                   for s in (OVERVIEW if report == 'overview' else ordered_statuses)]
    elif layout == 'month' or report == 'overview':
        columns = [{'key':m,'label':m,'group':''} for m in ordered_months]
    else:
        columns = [{'key':m+'|'+s,'label':s,'group':m} for m in ordered_months for s in ordered_statuses]

    def pack(name, values):
        counts = [values[c['key']] for c in columns]
        total = values['Leads'] if report == 'overview' and layout == 'status' else sum(counts)
        return {'name':name, 'values':counts, 'total':total}

    rows = []
    for name in sorted(groups, key=lambda x:(x == 'Unclassified sport', x.casefold())):
        entry = pack(name, groups[name])
        entry['centres'] = [pack(c, values) for c,values in sorted(children[name].items(), key=lambda x:x[0].casefold())]
        rows.append(entry)
    result = {'columns':columns, 'rows':rows, 'totals':pack('Grand total', totals),
            'summary':dict(summary), 'report_count':report_count, 'undated':undated,
            'date_label':date_label, 'unmapped_centres':unmapped,
            'reference_centres_used':reference_used, 'centre_assignment_sources':dict(centre_sources),
            'sports':sorted(sports), 'centres':sorted(centres),
            'completed_at':completed[0] if completed else None,
            'mapping_watermarks':watermarks, 'activity_backfill_pages':progress, 'sync':dict(live_crm.STATE),
            'filters':{'report':report,'layout':layout,'basis':basis,'source':source,
                       'start':start,'end':end,'sport':sport,'centre':centre,'trial_done_only':trial_done_only,'centre_basis':centre_basis}}
    if monthly_phone or monthly_activity:
        width = len(ordered_statuses)

        def monthly_row(row):
            values = row['values']
            return {'name': row['name'], 'total': row['total'],
                    'values': [values[i:i + width] for i in range(0, len(values), width)]}

        breakdown_key = f'monthly_{monthly_activity or "phone"}_outcomes'
        result[breakdown_key] = {
            'months': ordered_months,
            'outcomes': ['(blank)' if status == 'Not recorded' else status for status in ordered_statuses],
            'rows': [monthly_row(row) for row in rows],
            'totals': monthly_row(result['totals']),
        }
    if monthly_phone:
        result['monthly_phone_connected'] = monthly_breakdown(
            ordered_months, monthly_connected, connected_totals, STATUS_ORDER['interest'])
    if include_monthly_breakdowns:
        result['monthly_outcomes'] = monthly_breakdown(
            ordered_months, monthly_outcomes, outcome_totals, STATUS_ORDER['calls'])
        connected_statuses = STATUS_ORDER['interest']
        if not any(status == 'Not recorded' for _, status in connected_totals):
            connected_statuses = connected_statuses[1:]
        result['monthly_connected'] = monthly_breakdown(
            ordered_months, monthly_connected, connected_totals, connected_statuses)
        trial_statuses = ['Not Interested', 'Trail Done', 'Trail Rescheduled',
                          'Trial Follow-up', 'Trial Status Not Updated', 'Future Trial']
        recorded_statuses = {status for _, status in trial_totals}
        result['monthly_trials'] = monthly_breakdown(
            ordered_months, monthly_trials, trial_totals,
            [status for status in trial_statuses if status in recorded_statuses])
        recorded_registrations = {status for _, status in registration_totals}
        result['monthly_registrations'] = monthly_breakdown(
            ordered_months, monthly_registrations, registration_totals,
            [status for status in STATUS_ORDER['registrations'] if status in recorded_registrations])
    return result


def monthly_breakdown(months, groups, totals, preferred):
    outcomes = preferred + sorted({outcome for _, outcome in totals} - set(preferred))

    def outcome_row(name, counts):
        return {'name': name, 'values': [[counts[month, outcome] for outcome in outcomes]
                                         for month in months], 'total': sum(counts.values())}

    return {
        'months': months,
        'outcomes': ['(blank)' if outcome == 'Not recorded' else outcome for outcome in outcomes],
        'rows': [outcome_row(name, groups[name]) for name in sorted(groups, key=str.casefold)],
        'totals': outcome_row('Grand total', totals),
    }
