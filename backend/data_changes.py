"""Committed saved-data revisions. Reading them never calls LeadSquared."""
import hashlib
import json
from pathlib import Path

from backend import database


def targets():
    return [(name, database.target(database.ROOT / 'local_data' / name)) for name in database.SCHEMAS]


def install(selected=None, *, tables=None):
    for _, target in selected if selected is not None else targets():
        if not isinstance(target, database.PostgresTarget): continue
        from psycopg import sql
        with database.connect(target) as wrapped:
            con = wrapped.native
            schema = sql.Identifier(target.schema)
            con.execute('SELECT pg_advisory_xact_lock(1936092236,4)')
            if tables is not None:
                tracked = {row[0] for row in con.execute('''
                    SELECT c.relname FROM pg_trigger t
                    JOIN pg_class c ON c.oid=t.tgrelid
                    JOIN pg_namespace n ON n.oid=c.relnamespace
                    WHERE n.nspname=%s AND t.tgname='sfl_saved_data_change'
                    ''', (target.schema,))}
                pending = sorted(set(tables) - tracked)
                if not pending:
                    continue
            else:
                pending = wrapped.table_names()
            con.execute(sql.SQL('CREATE TABLE IF NOT EXISTS {}.sfl_data_revision '
                '(singleton INTEGER PRIMARY KEY CHECK(singleton=1),version BIGINT NOT NULL DEFAULT 0,last_txid BIGINT)').format(schema))
            con.execute(sql.SQL('INSERT INTO {}.sfl_data_revision(singleton) VALUES(1) ON CONFLICT DO NOTHING').format(schema))
            con.execute(sql.SQL('''CREATE OR REPLACE FUNCTION {}.sfl_mark_changed() RETURNS trigger
                LANGUAGE plpgsql AS $$ BEGIN
                  UPDATE {}.sfl_data_revision SET version=version+1,last_txid=txid_current()
                  WHERE singleton=1 AND last_txid IS DISTINCT FROM txid_current();
                  RETURN NULL;
                END $$''').format(schema, schema))
            for name in pending:
                # Staging is intentionally invisible until its atomic publication.
                if name == 'sfl_data_revision' or name.endswith('_pending'): continue
                table = sql.Identifier(target.schema, name)
                con.execute(sql.SQL('DROP TRIGGER IF EXISTS sfl_saved_data_change ON {}').format(table))
                con.execute(sql.SQL('CREATE TRIGGER sfl_saved_data_change AFTER INSERT OR UPDATE OR DELETE OR TRUNCATE '
                    'ON {} FOR EACH STATEMENT EXECUTE FUNCTION {}.sfl_mark_changed()').format(table, schema))


def revision(selected=None):
    versions = {}
    for name, target in selected if selected is not None else targets():
        if isinstance(target, database.PostgresTarget):
            with database.connect(target) as con:
                versions[name] = con.execute('SELECT version FROM sfl_data_revision WHERE singleton=1').fetchone()[0]
        else:
            # Compatibility mode: WAL/main-file changes also cover direct SQLite
            # writers. Extra refreshes are harmless; no business rows are altered.
            versions[name] = []
            for path in (Path(target), Path(str(target) + '-wal')):
                stat = path.stat() if path.exists() else None
                versions[name].append((stat.st_mtime_ns, stat.st_size) if stat else None)
    return {'revision': hashlib.sha256(json.dumps(versions, sort_keys=True).encode()).hexdigest()}


if __name__ == '__main__':
    install()
    print('Saved-data change tracking installed; no LeadSquared requests made.')
