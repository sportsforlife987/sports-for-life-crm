import os
import unittest
from uuid import uuid4
from backend import database
from backend import data_changes
from scripts import local_postgres


@unittest.skipUnless(os.environ.get('RUN_POSTGRES_TESTS') == '1', 'Requires local PostgreSQL test database.')
class RevisionTests(unittest.TestCase):
    def setUp(self):
        import psycopg
        from psycopg import sql
        self.url = local_postgres.url('sfl_crm_test')
        self.schema = 'test_revision_' + uuid4().hex
        with psycopg.connect(self.url) as con:
            con.execute(sql.SQL('CREATE SCHEMA {}').format(sql.Identifier(self.schema)))
        self.addCleanup(self.cleanup)
        self.target = database.PostgresTarget(self.url, self.schema)
        self.selected = [('fixture', self.target)]
        with database.connect(self.target) as con:
            con.execute('CREATE TABLE records(id INTEGER PRIMARY KEY,value TEXT)')
            con.execute('CREATE TABLE records_pending(id INTEGER PRIMARY KEY,value TEXT)')
        data_changes.install(self.selected)

    def cleanup(self):
        import psycopg
        from psycopg import sql
        with psycopg.connect(self.url) as con:
            con.execute(sql.SQL('DROP SCHEMA {} CASCADE').format(sql.Identifier(self.schema)))

    def token(self): return data_changes.revision(self.selected)['revision']

    def test_direct_insert_update_delete_and_truncate_change_revision(self):
        previous = self.token()
        for statement in ("INSERT INTO records(value) VALUES('first')", "UPDATE records SET value='second'", 'DELETE FROM records', 'TRUNCATE records'):
            with database.connect(self.target) as con: con.execute(statement)
            current = self.token(); self.assertNotEqual(previous, current); previous=current

    def test_rollback_and_staging_do_not_publish_changes(self):
        previous = self.token()
        with self.assertRaises(ValueError):
            with database.connect(self.target) as con:
                con.execute("INSERT INTO records(value) VALUES('rolled back')")
                raise ValueError('abort')
        self.assertEqual(previous, self.token())
        with database.connect(self.target) as con:
            con.execute("INSERT INTO records_pending(value) VALUES('staged')")
        self.assertEqual(previous, self.token())

    def test_reads_are_stable_and_one_transaction_bumps_once(self):
        previous = self.token(); self.assertEqual(previous, self.token())
        with database.connect(self.target) as con:
            for _ in range(3): con.execute("INSERT INTO records(value) VALUES('row')")
            self.assertEqual(con.execute('SELECT version FROM sfl_data_revision').fetchone()[0], 1)
        self.assertNotEqual(previous, self.token())

    def test_targeted_install_keeps_existing_triggers(self):
        with database.connect(self.target) as con:
            con.execute('CREATE TABLE extra(id INTEGER PRIMARY KEY)')
            trigger_query = "SELECT oid FROM pg_trigger WHERE tgrelid='records'::regclass"
            trigger_oid = con.execute(trigger_query).fetchone()[0]

        data_changes.install(self.selected, tables=('records', 'extra'))

        previous = self.token()
        with database.connect(self.target) as con:
            self.assertEqual(con.execute(trigger_query).fetchone()[0], trigger_oid)
            con.execute('INSERT INTO extra VALUES(1)')
        self.assertNotEqual(previous, self.token())


if __name__ == '__main__': unittest.main()
