"""Compare the same frozen data through both application database backends."""
import argparse
from contextlib import contextmanager
from datetime import datetime, timedelta
import hashlib
import json
from pathlib import Path
from unittest.mock import patch

from backend import crm_store
from backend import database
from backend import live_crm
from scripts import local_postgres
from scripts import postgres_migration
from backend import report_export
from backend import saved_reports
from backend import sports_flow


@contextmanager
def backend(bundle, postgres, name):
    if postgres:
        url = local_postgres.url(name)
        targets = [database.PostgresTarget(url, schema) for schema in ('crm_reference', 'crm_live', 'crm_reports')]
    else:
        targets = [bundle / filename for filename in postgres_migration.SOURCES]
    with patch.object(crm_store, 'DB', targets[0]), patch.object(live_crm, 'DB', targets[1]), patch.object(saved_reports, 'DB', targets[2]):
        yield


def fingerprint(value):
    if not isinstance(value, bytes):
        value = json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
    return hashlib.sha256(value).hexdigest()


def verify(bundle, name, output, quick=False):
    bundle = Path(bundle)
    postgres_migration.validate_bundle(bundle)
    cases = []
    def case(label, function):
        with backend(bundle, False, name): expected = function()
        with backend(bundle, True, name): actual = function()
        expected_hash, actual_hash = fingerprint(expected), fingerprint(actual)
        result = {'case': label, 'match': expected_hash == actual_hash, 'sha256': actual_hash}
        cases.append(result)
        print(json.dumps({'case': label, 'match': result['match']}), flush=True)
        if not result['match']:
            output.write_text(json.dumps({'passed': False, 'cases': cases}, indent=2), encoding='utf-8')
            raise ValueError('Backend result mismatch: ' + label)
        return expected

    case('reference CRM summary', crm_store.summary)
    case('live CRM summary', live_crm.summary)
    today = datetime.now(crm_store.IST).date()
    first, last = (today - timedelta(days=6)).isoformat(), today.isoformat()
    case('seven-day CRM summary', lambda: live_crm.summary(first, last))
    if quick:
        case('master first page', lambda: live_crm.query('master', 1, '', '', ''))
        case('unique first page', lambda: live_crm.query('unique', 1, '', '', ''))
        case('saved report definitions', saved_reports.list_reports)
        case('Sports Flow mapped overview', lambda: sports_flow.pivot(centre_basis='mapped'))
        case('Sports Flow registrations month/status', lambda: sports_flow.pivot(report='registrations',
            layout='month_status', source='api', trial_done_only=True, centre_basis='mapped'))
        result = {'passed': True, 'case_count': len(cases), 'cases': cases,
                  'database': name, 'snapshot': bundle.name,
                  'verified_at': datetime.now(crm_store.IST).isoformat()}
        output.write_text(json.dumps(result, indent=2), encoding='utf-8')
        return result
    for view in ('master', 'unique'):
        for page in (1, 2):
            case(view + ' page ' + str(page), lambda v=view, p=page: live_crm.query(v, p, '', '', ''))
        case(view + ' literal search', lambda v=view: live_crm.query(v, 1, 'Manual', '', ''))
    case('column value filter', lambda: live_crm.query('unique', 1, '', '', '', filters={'Sports': {'values': ['Badminton']}}))
    case('empty column selection', lambda: live_crm.query('unique', 1, '', '', '', filters={'Sports': {'values': []}}))
    case('multiple date columns', lambda: live_crm.query('unique', 1, '', '', '', filters={
        'Created On': {'through': last}, 'Lead Follow Up Date Time': {'from': first, 'through': last}}))
    case('facet values under another filter', lambda: crm_store.filter_options('unique', database=live_crm.DB,
        preserve_manual=True, column='Sports', filters={'Lead Outcome': {'values': ['Connected']}}, search='bad'))
    definitions = case('saved report definitions', saved_reports.list_reports)
    for report in ('overview', 'leads', 'calls', 'interest', 'trials', 'registrations'):
        for layout, basis in (('status', 'created'), ('month', 'modified')):
            case('Sports Flow ' + report + '/' + layout + '/' + basis,
                 lambda r=report, l=layout, b=basis: sports_flow.pivot(report=r, layout=l, basis=b,
                       source='all', centre_basis='mapped'))
    case('Sports Flow registrations month/status', lambda: sports_flow.pivot(report='registrations',
        layout='month_status', basis='created', source='api', trial_done_only=True, centre_basis='mapped'))
    case('Sports Flow manual-only', lambda: sports_flow.pivot(source='manual', centre_basis='raw'))
    for definition in definitions:
        # Do not expose report names, individual records or connection strings.
        label = 'saved report ' + definition['id']
        settings = definition['settings']
        case(label, lambda s=settings: sports_flow.pivot(**s))
        case(label + ' CSV export', lambda s=settings: report_export.csv_bytes(sports_flow.pivot(**s)))
    result = {'passed': True, 'case_count': len(cases), 'cases': cases,
              'database': name, 'snapshot': bundle.name,
              'verified_at': datetime.now(crm_store.IST).isoformat()}
    output.write_text(json.dumps(result, indent=2), encoding='utf-8')
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('bundle', type=Path)
    parser.add_argument('--database', choices=('sfl_crm_rehearsal', 'sfl_crm'), default='sfl_crm_rehearsal')
    parser.add_argument('--output', type=Path, default=Path('local_data/postgres-parity.json'))
    parser.add_argument('--quick', action='store_true', help='Cutover smoke comparison after full rehearsal parity.')
    args = parser.parse_args()
    result = verify(args.bundle, args.database, args.output, args.quick)
    print(json.dumps({'passed': result['passed'], 'cases': result['case_count']}))
