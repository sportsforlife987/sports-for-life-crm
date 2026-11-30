"""Reference-backed centre assignments. Never changes source API records."""
import hashlib
import json
from collections import defaultdict
from pathlib import Path

from backend import crm_store
from backend import live_crm


def resolve(lead_key, location, references, aliases):
    if lead_key in references:
        return references[lead_key] or 'Centre not recorded', 'reference_lead'
    key = str(location if location is not None else '').casefold()
    if key in aliases:
        return str(aliases[key]) if aliases[key] not in ('', None) else 'Centre not recorded', 'reference_alias'
    return 'Unmapped centre', 'unmapped'


def install(path):
    """Import mapping rules only. Preserve Excel first-match and last-row policies."""
    path = Path(path)
    aliases = {}; alias_conflicts = defaultdict(set)
    for values, _ in crm_store.workbook_rows(path, 'Location mapping'):
        if len(values) < 2 or values[0] in ('', None):
            continue
        key, target = str(values[0]).casefold(), str(values[1])
        aliases.setdefault(key, target)
        alias_conflicts[key].add(target)
    rows = crm_store.workbook_rows(path, 'Unique_Leads')
    headers = next(rows)[0]
    references = {}; raw_rows = {}; id_conflicts = defaultdict(set)
    for values, _ in rows:
        row = dict(zip(headers, values)); key = crm_store.identity(row.get('Lead Number'))
        if key is None:
            continue
        target = str(row.get('Location (Mapped)', ''))
        references[key] = target
        raw_rows[key] = row
        id_conflicts[key].add(target)
    evidence = defaultdict(set)
    for row in raw_rows.values():
        location = str(row.get('Location', '')).casefold()
        if location:
            evidence[location].add(str(row.get('Location (Mapped)', '')))
    # New location values may have a reference classification (including 0 or blank)
    # even if the workbook's separate alias sheet omitted them. Require unanimity.
    supplemental = {}
    for location, targets in evidence.items():
        if location not in aliases and len(targets) == 1:
            supplemental[location] = next(iter(targets))
    aliases.update(supplemental)
    manifest = {
        'file': path.name, 'sha256': hashlib.sha256(path.read_bytes()).hexdigest(),
        'lead_assignments': len(references), 'aliases': len(aliases),
        'supplemental_aliases': len(supplemental),
        'physical_centre_labels': len({v for v in references.values() if v not in ('', '0')}),
        'alias_conflicts': {k: sorted(v) for k, v in alias_conflicts.items() if len(v) > 1},
        'lead_conflicts': {k: sorted(v) for k, v in id_conflicts.items() if len(v) > 1},
        'rules': 'Reference Lead Number first, including blank/zero; last row per ID. Alias sheet first match. Supplemental exact aliases require unanimous reference evidence.'}
    live_crm.initialize()
    with live_crm.connect() as con:
        con.execute('CREATE TABLE IF NOT EXISTS sports_locations(source TEXT PRIMARY KEY,target TEXT)')
        con.execute('CREATE TABLE IF NOT EXISTS sports_reference_centres(lead_key TEXT PRIMARY KEY,centre TEXT)')
        con.execute('DELETE FROM sports_locations')
        con.execute('DELETE FROM sports_reference_centres')
        con.executemany('INSERT INTO sports_locations VALUES (?,?)', aliases.items())
        con.executemany('INSERT INTO sports_reference_centres VALUES (?,?)', references.items())
        con.execute('INSERT OR REPLACE INTO sync_meta VALUES (?,?)', ('sports_centre_reference_manifest', json.dumps(manifest)))
    return manifest


if __name__ == '__main__':
    import sys
    print(json.dumps(install(sys.argv[1]), indent=2))
