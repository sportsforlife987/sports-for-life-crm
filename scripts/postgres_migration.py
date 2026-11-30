"""Snapshot SQLite and transfer verified copies into new PostgreSQL schemas.

This intentionally does not switch the website's database or modify source files.
Only `load` writes PostgreSQL, into three previously nonexistent schemas.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
from datetime import datetime, timezone

ROOT = Path(__file__).resolve().parents[1]
SOURCES = {
    'master_crm.sqlite3': 'crm_reference',
    'live_crm.sqlite3': 'crm_live',
    'sports_reports.sqlite3': 'crm_reports',
}
FORMAT_VERSION = 1
MODULUS = 1 << 256


def identifier(value):
    return '"' + value.replace('"', '""') + '"'


def read_sqlite(path):
    # mode=ro reads committed WAL data; immutable=1 would incorrectly ignore WAL.
    con = sqlite3.connect(Path(path).resolve().as_uri() + '?mode=ro', uri=True, timeout=60)
    con.execute('PRAGMA query_only=ON')
    return con


def digest_rows(rows):
    """Order-independent multiset fingerprint, including NULL, types and duplicates."""
    total = count = 0
    for row in rows:
        encoded = json.dumps(list(row), ensure_ascii=False, separators=(',', ':'),
                             allow_nan=False).encode('utf-8')
        total = (total + int.from_bytes(hashlib.sha256(encoded).digest(), 'big')) % MODULUS
        count += 1
    return {'rows': count, 'sha256_multiset': f'{total:064x}'}


def table_metadata(con, name):
    columns = []
    for _, column, kind, required, default, pk in con.execute('PRAGMA table_info(' + identifier(name) + ')'):
        kind = kind.upper()
        if kind not in ('TEXT', 'INTEGER', 'INT', 'REAL'):
            raise ValueError(f'Unsupported column type in {name}.{column}: {kind}')
        if default is not None and not re.fullmatch(r'-?\d+(?:\.\d+)?|NULL', default, re.I):
            raise ValueError(f'Unsupported default in {name}.{column}')
        columns.append({'name': column, 'type': kind, 'required': bool(required),
                        'default': default, 'pk': pk})
    if not columns:
        raise ValueError('Empty table definition: ' + name)
    # Preserve both declared UNIQUE constraints and explicit indexes, including
    # unique indexes on staging tables made using CREATE TABLE AS SELECT.
    indexes = []
    for row in con.execute('PRAGMA index_list(' + identifier(name) + ')'):
        _, index_name, unique, origin, partial = row
        if origin == 'pk':
            continue
        if partial:
            raise ValueError('Partial index requires an explicit migration: ' + index_name)
        fields = [r[2] for r in con.execute('PRAGMA index_info(' + identifier(index_name) + ')')]
        if any(field is None for field in fields):
            raise ValueError('Expression index requires an explicit migration: ' + index_name)
        details = list(con.execute('PRAGMA index_xinfo(' + identifier(index_name) + ')'))
        if any(r[5] and (r[3] or r[4] != 'BINARY') for r in details):
            raise ValueError('Non-default index order/collation requires an explicit migration: ' + index_name)
        indexes.append({'name': index_name, 'unique': bool(unique), 'columns': fields})
    if list(con.execute('PRAGMA foreign_key_list(' + identifier(name) + ')')):
        raise ValueError('Foreign keys require an explicit migration: ' + name)
    sql = con.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone()[0]
    if re.search(r'\b(CHECK|COLLATE|GENERATED|AUTOINCREMENT)\b', sql, re.I):
        raise ValueError('Table constraints require an explicit migration: ' + name)
    # PostgreSQL primary keys disallow nulls, unlike SQLite text primary keys.
    keys = [identifier(c['name']) + ' IS NULL' for c in columns if c['pk']]
    if keys and con.execute('SELECT 1 FROM ' + identifier(name) + ' WHERE ' + ' OR '.join(keys) + ' LIMIT 1').fetchone():
        raise ValueError('Null primary key requires cleanup before migration: ' + name)
    fields = ','.join(identifier(c['name']) for c in columns)
    fingerprint = digest_rows(con.execute('SELECT ' + fields + ' FROM ' + identifier(name)))
    return {'name': name, 'columns': columns, 'indexes': indexes, **fingerprint}


def inspect_snapshot(path):
    con = read_sqlite(path)
    try:
        if con.execute('PRAGMA quick_check').fetchone()[0] != 'ok':
            raise ValueError('SQLite integrity check failed: ' + path.name)
        unsupported = con.execute("SELECT name FROM sqlite_master WHERE type IN ('view','trigger')").fetchall()
        if unsupported:
            raise ValueError('Views/triggers require an explicit migration: ' + path.name)
        names = [r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
        tables = [table_metadata(con, name) for name in names]
        checks = {}
        if {'current', 'raw'} <= set(names):
            checks['orphan_current_records'] = con.execute('SELECT COUNT(*) FROM current c LEFT JOIN raw r ON r.id=c.raw_id WHERE r.id IS NULL').fetchone()[0]
            if checks['orphan_current_records']:
                raise ValueError('Current records reference missing history rows: ' + path.name)
        return {'tables': tables, 'checks': checks}
    finally:
        con.close()


def schema_statements(database):
    schema = database['schema']
    yield 'CREATE SCHEMA ' + identifier(schema)
    for table in database['tables']:
        definitions = []
        pk = sorted((c for c in table['columns'] if c['pk']), key=lambda c: c['pk'])
        for column in table['columns']:
            kind = {'TEXT': 'TEXT', 'INT': 'BIGINT', 'INTEGER': 'BIGINT', 'REAL': 'DOUBLE PRECISION'}[column['type']]
            definition = identifier(column['name']) + ' ' + kind
            if len(pk) == 1 and column['pk'] and column['type'] == 'INTEGER' and column['name'] == 'id':
                definition += ' GENERATED BY DEFAULT AS IDENTITY'
            elif column['default'] is not None:
                definition += ' DEFAULT ' + column['default']
            if column['required']:
                definition += ' NOT NULL'
            definitions.append(definition)
        if pk:
            definitions.append('PRIMARY KEY (' + ','.join(identifier(c['name']) for c in pk) + ')')
        qualified = identifier(schema) + '.' + identifier(table['name'])
        yield 'CREATE TABLE ' + qualified + ' (' + ','.join(definitions) + ')'
        for number, index in enumerate(table['indexes']):
            # SQLite's autoindex names are implementation details, not public API.
            index_name = table['name'] + '_migrated_' + str(number)
            yield ('CREATE ' + ('UNIQUE ' if index['unique'] else '') + 'INDEX ' + identifier(index_name)
                   + ' ON ' + qualified + ' (' + ','.join(identifier(c) for c in index['columns']) + ')')


def prepare(source_dir, output_dir):
    source_dir, output_dir = Path(source_dir), Path(output_dir)
    for filename in SOURCES:
        if not (source_dir / filename).is_file():
            raise ValueError('Missing source database: ' + filename)
    # A unique output directory prevents accidental snapshot replacement.
    output_dir.mkdir(parents=True, exist_ok=False)
    manifest = {'format_version': FORMAT_VERSION, 'created_at': datetime.now(timezone.utc).isoformat(),
                'fingerprint': 'sum-of-sha256-rows-mod-2^256', 'databases': []}
    for filename, schema in SOURCES.items():
        source = read_sqlite(source_dir / filename)
        target = sqlite3.connect(output_dir / filename)
        try:
            source.backup(target)
        finally:
            target.close()
            source.close()
        manifest['databases'].append({'file': filename, 'schema': schema,
                                      **inspect_snapshot(output_dir / filename)})
    sql = ['-- Review only; postgres_migration.py load executes this in one verified transaction.']
    for database in manifest['databases']:
        sql.extend(statement + ';' for statement in schema_statements(database))
    (output_dir / 'schema.sql').write_text('\n'.join(sql) + '\n', encoding='utf-8')
    # Written last: an incomplete prepare must never look like a usable bundle.
    (output_dir / 'manifest.json').write_text(json.dumps(manifest, indent=2) + '\n', encoding='utf-8')
    return manifest


def validate_bundle(bundle):
    bundle = Path(bundle)
    manifest = json.loads((bundle / 'manifest.json').read_text(encoding='utf-8'))
    if manifest.get('format_version') != FORMAT_VERSION:
        raise ValueError('Unsupported migration bundle version.')
    if [(d['file'], d['schema']) for d in manifest['databases']] != list(SOURCES.items()):
        raise ValueError('Unexpected migration source/schema mapping.')
    for database in manifest['databases']:
        observed = inspect_snapshot(bundle / database['file'])
        if observed != {'tables': database['tables'], 'checks': database['checks']}:
            raise ValueError('Snapshot differs from its manifest: ' + database['file'])
    return manifest


def connection_url():
    from dotenv import dotenv_values
    value = os.environ.get('POSTGRES_MIGRATION_URL')
    if value is None:
        value = dotenv_values(ROOT / '.env', interpolate=False).get('POSTGRES_MIGRATION_URL', '')
    value = (value or '').strip()
    if not value.startswith(('postgresql://', 'postgres://')):
        raise ValueError('Configure POSTGRES_MIGRATION_URL locally before loading or verifying.')
    return value


def postgres_connection(url):
    try:
        import psycopg
    except ImportError:
        raise ValueError('Install requirements-postgres.txt before loading or verifying.') from None
    # URI never appears in command arguments, manifest, logs or exception output.
    return psycopg.connect(url, connect_timeout=15, application_name='sfl_crm_migration')


def verify_connection(con, manifest):
    results = []
    for database in manifest['databases']:
        schema = database['schema']
        names = {row[0] for row in con.execute('SELECT table_name FROM information_schema.tables WHERE table_schema=%s AND table_type=%s', (schema, 'BASE TABLE'))}
        if names != {table['name'] for table in database['tables']}:
            raise ValueError('PostgreSQL tables differ from the snapshot: ' + schema)
        for table in database['tables']:
            fields = ','.join(identifier(c['name']) for c in table['columns'])
            qualified = identifier(schema) + '.' + identifier(table['name'])
            # Server-side cursor avoids loading the history database into memory.
            with con.cursor(name='verify_' + schema + '_' + table['name']) as cursor:
                cursor.execute('SELECT ' + fields + ' FROM ' + qualified)
                observed = digest_rows(cursor)
            expected = {key: table[key] for key in ('rows', 'sha256_multiset')}
            if observed != expected:
                raise ValueError('PostgreSQL content mismatch: ' + schema + '.' + table['name'])
            results.append({'schema': schema, 'table': table['name'], **observed})
    return results


def load(bundle, url=None, dry_run=False):
    bundle = Path(bundle)
    manifest = validate_bundle(bundle)
    if dry_run:
        return {'mode': 'dry-run', 'databases': len(manifest['databases']),
                'tables': sum(len(d['tables']) for d in manifest['databases']),
                'rows': sum(t['rows'] for d in manifest['databases'] for t in d['tables'])}
    with postgres_connection(url or connection_url()) as con:
        # Serializes competing migration commands; runtime cutover remains separate.
        con.execute('SELECT pg_advisory_xact_lock(1936092236, 1)')
        for database in manifest['databases']:
            if con.execute('SELECT 1 FROM information_schema.schemata WHERE schema_name=%s', (database['schema'],)).fetchone():
                raise ValueError('Target schema already exists; nothing was overwritten: ' + database['schema'])
        for database in manifest['databases']:
            for statement in schema_statements(database):
                con.execute(statement)
            source = read_sqlite(bundle / database['file'])
            try:
                for table in database['tables']:
                    fields = ','.join(identifier(c['name']) for c in table['columns'])
                    qualified = identifier(database['schema']) + '.' + identifier(table['name'])
                    with con.cursor().copy('COPY ' + qualified + ' (' + fields + ') FROM STDIN') as copy:
                        for row in source.execute('SELECT ' + fields + ' FROM ' + identifier(table['name'])):
                            copy.write_row(row)
                    for column in table['columns']:
                        if column['name'] == 'id' and column['pk'] and column['type'] == 'INTEGER':
                            # Explicit imported IDs must not collide with future inserts.
                            maximum = con.execute('SELECT MAX(' + identifier(column['name']) + ') FROM ' + qualified).fetchone()[0]
                            sequence = con.execute('SELECT pg_get_serial_sequence(%s,%s)', (qualified, column['name'])).fetchone()[0]
                            if sequence:
                                con.execute('SELECT setval(%s,%s,%s)', (sequence, max(maximum or 1, 1), maximum is not None))
            finally:
                source.close()
        results = verify_connection(con, manifest)
        # psycopg commits only after all tables verify. Any failure rolls back DDL
        # and imported data together; existing schemas are never touched.
    return {'mode': 'loaded-and-verified', 'tables': len(results), 'rows': sum(t['rows'] for t in results)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    snapshot = commands.add_parser('prepare', help='Read-only SQLite backup and manifest; no PostgreSQL required.')
    snapshot.add_argument('--source-dir', type=Path, default=ROOT / 'local_data')
    snapshot.add_argument('--output', type=Path, required=True)
    transfer = commands.add_parser('load', help='Import into new PostgreSQL schemas; refuse overwrite.')
    transfer.add_argument('bundle', type=Path)
    transfer.add_argument('--dry-run', action='store_true')
    check = commands.add_parser('verify', help='Read-only PostgreSQL content comparison.')
    check.add_argument('bundle', type=Path)
    args = parser.parse_args()
    try:
        if args.command == 'prepare':
            manifest = prepare(args.source_dir, args.output)
            result = {'mode': 'prepared', 'bundle': str(args.output),
                      'tables': sum(len(d['tables']) for d in manifest['databases']),
                      'rows': sum(t['rows'] for d in manifest['databases'] for t in d['tables'])}
        elif args.command == 'load':
            result = load(args.bundle, dry_run=args.dry_run)
        else:
            manifest = validate_bundle(args.bundle)
            with postgres_connection(connection_url()) as con:
                con.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
                tables = verify_connection(con, manifest)
            result = {'mode': 'verified', 'tables': len(tables), 'rows': sum(t['rows'] for t in tables)}
    except (ValueError, FileNotFoundError) as error:
        parser.exit(1, str(error) + '\n')
    except Exception as error:
        # Database exceptions can contain credentials or row payloads. Keep those
        # private; a driver error never becomes a public debug traceback.
        parser.exit(1, 'Migration failed (' + type(error).__name__ + '). No cutover was performed.\n')
    print(json.dumps(result, indent=2))


if __name__ == '__main__':
    main()
