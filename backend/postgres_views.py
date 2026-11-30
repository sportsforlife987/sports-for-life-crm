"""PostgreSQL table views using the same Python projections as SQLite.

Ordinary pagination/date/search stays in SQL. Complex projected-column filters
stream candidates in bounded batches to preserve exact workbook/manual rules,
instead of maintaining a second subtly different implementation in SQL.
"""
from datetime import datetime, timedelta
import json

from backend import crm_store as crm

ASCII_FOLD = str.maketrans('ABCDEFGHIJKLMNOPQRSTUVWXYZ', 'abcdefghijklmnopqrstuvwxyz')


def contains(value, search):
    # SQLite LIKE is case-insensitive for ASCII, case-sensitive for other letters.
    return search.translate(ASCII_FOLD) in value.translate(ASCII_FOLD)


def source(view):
    return ('current c JOIN raw r ON r.id=c.raw_id', 'c.trial_done') if view == 'unique' else ('raw r', '0')


def search_clause(q):
    if not q: return [], []
    return ["strpos(translate(r.payload,'ABCDEFGHIJKLMNOPQRSTUVWXYZ','abcdefghijklmnopqrstuvwxyz'),?)>0"], [q.translate(ASCII_FOLD)]


def matches(record, field, filters, exclude=None):
    for name, rule in (filters or {}).items():
        if name == exclude: continue
        value = field(record['payload'], record['trial_done'], name)
        if 'values' in rule and value not in rule['values']: return False
        if rule.get('from') and value < rule['from']: return False
        if rule.get('through'):
            last = (datetime.strptime(rule['through'], '%Y-%m-%d') + timedelta(days=1)).date().isoformat()
            if not value or value >= last: return False
    return True


def render(records, con, view, preserve_manual):
    locations = dict(con.execute('SELECT source,target FROM locations')) if view == 'unique' else {}
    result = []
    for record in records:
        row = json.loads(record['payload'])
        manual = preserve_manual and str(row.get('Lead Number', '')).strip().casefold().startswith('manual')
        if view == 'unique' and not manual:
            original_counter = row.get('Counter', '')
            row = crm.unique_row(row, record['trial_done'], locations, opportunity_overrides=not preserve_manual)
            if preserve_manual and original_counter == '': row['Counter'] = ''
        result.append(row)
    return result


def filter_options(view, database, preserve_manual, column, filters, search, q):
    relation, trial = source(view)
    crm.column_clauses(filters or {}, trial, exclude=column)  # Shared validation.
    if column is not None and column not in crm.HEADERS + (crm.DERIVED if view == 'unique' else []):
        raise ValueError('Invalid filter column.')
    if column is not None and crm.DATES.is_date_column(column):
        return {'values': [], 'has_more': False, 'is_date': True}
    with crm.connect(database) as con:
        field = crm.register_table_fields(con, view, preserve_manual)
        clauses, args = search_clause(q if column is not None else '')
        where = ' WHERE ' + ' AND '.join(clauses) if clauses else ''
        values = set(); sports = set(); outcomes = set()
        for record in con.stream('SELECT r.payload,' + trial + ' AS trial_done FROM ' + relation + where, args):
            if column is None:
                sports.add(field(record['payload'], record['trial_done'], 'Sports'))
                outcomes.add(field(record['payload'], record['trial_done'], 'Lead Outcome'))
            elif matches(record, field, filters, exclude=column):
                value = field(record['payload'], record['trial_done'], column)
                if not search or contains(value, search): values.add(value)
        if column is None: return {'sports': sorted(sports), 'outcomes': sorted(outcomes)}
        ordered = sorted(values)
        return {'values': ordered[:200], 'has_more': len(ordered) > 200, 'is_date': False}


def query(view, page, q, start, end, database, preserve_manual, sports, outcome, basis, filters):
    if basis not in crm.TABLE_DATES: raise ValueError('Choose a valid date field.')
    if sports and (len(sports) > 100 or any(len(s) > 300 for s in sports)):
        raise ValueError('Too many sport filters.')
    if len(outcome) > 300: raise ValueError('Invalid outcome.')
    relation, trial = source(view)
    crm.column_clauses(filters or {}, trial)
    if any('values' in rule and not rule['values'] for rule in (filters or {}).values()):
        return {'columns': crm.HEADERS + (crm.DERIVED if view == 'unique' else []),
                'rows': [], 'total': 0, 'page': page, 'pages': 1, 'view': view}
    clauses, args = search_clause(q)
    last = (datetime.strptime(end, '%Y-%m-%d') + timedelta(days=1)).date().isoformat() if end else ''
    if basis in ('created', 'modified'):
        if start: clauses.append('r.' + basis + '>=?'); args.append(start)
        if last: clauses.append('r.' + basis + "<>'' AND r." + basis + '<?'); args.append(last)
    where = ' WHERE ' + ' AND '.join(clauses) if clauses else ''
    base = 'SELECT r.id,r.payload,' + trial + ' AS trial_done FROM ' + relation + where
    with crm.connect(database, snapshot=True) as con:
        complex_filter = bool(filters or sports or outcome or basis not in ('created', 'modified'))
        if not complex_filter:
            total = con.execute('SELECT COUNT(*) FROM ' + relation + where, args).fetchone()[0]
            selected = con.execute(base + ' ORDER BY r.id DESC LIMIT 100 OFFSET ?', args + [(page - 1) * 100]).fetchall()
        else:
            field = crm.register_table_fields(con, view, preserve_manual)
            selected = []; total = 0; offset = (page - 1) * 100
            for record in con.stream(base + ' ORDER BY r.id DESC', args):
                if basis not in ('created', 'modified'):
                    value = field(record['payload'], record['trial_done'], crm.TABLE_DATES[basis])
                    if start and value < start or last and (not value or value >= last): continue
                if sports and field(record['payload'], record['trial_done'], 'Sports') not in sports: continue
                if outcome and field(record['payload'], record['trial_done'], 'Lead Outcome') != ('' if outcome == '__blank__' else outcome): continue
                if not matches(record, field, filters): continue
                if offset <= total < offset + 100: selected.append(record)
                total += 1
        rows = render(selected, con, view, preserve_manual)
    return {'columns': crm.HEADERS + (crm.DERIVED if view == 'unique' else []), 'rows': rows,
            'total': total, 'page': page, 'pages': max(1, (total + 99) // 100), 'view': view}
