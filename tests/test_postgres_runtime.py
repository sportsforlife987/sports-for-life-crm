"""Run the existing business regression cases against isolated real PG schemas.

Uses only the local sfl_crm_test database, with generated per-test schema names.
Production CRM schemas are never used or dropped.
"""
from pathlib import Path
import os
import unittest
from unittest.mock import patch
from uuid import uuid4

from backend import database
from scripts import local_postgres


class PostgreSQLFixture:
    def setUp(self):
        import psycopg
        from psycopg import sql
        self.pg_url = local_postgres.url('sfl_crm_test')
        self.pg_schemas = {}
        original = database.target

        def isolated(path):
            if isinstance(path, database.PostgresTarget): return path
            path = Path(path).resolve()
            if path.suffix == '.sqlite3' and path.parent != (database.ROOT / 'local_data').resolve():
                if path not in self.pg_schemas:
                    name = 'test_' + uuid4().hex
                    with psycopg.connect(self.pg_url) as con:
                        con.execute(sql.SQL('CREATE SCHEMA {}').format(sql.Identifier(name)))
                    self.pg_schemas[path] = name
                return database.PostgresTarget(self.pg_url, self.pg_schemas[path])
            return original(path)

        def cleanup():
            with psycopg.connect(self.pg_url) as con:
                for name in self.pg_schemas.values():
                    con.execute(sql.SQL('DROP SCHEMA {} CASCADE').format(sql.Identifier(name)))

        self.addCleanup(cleanup)
        change = patch.object(database, 'target', isolated)
        change.start(); self.addCleanup(change.stop)
        super().setUp()


def load_tests(loader, tests, pattern):
    if os.environ.get('RUN_POSTGRES_TESTS') != '1':
        class OptIn(unittest.TestCase):
            @unittest.skip('Set RUN_POSTGRES_TESTS=1 after provisioning local PostgreSQL.')
            def test_postgresql_runtime(self): pass
        return loader.loadTestsFromTestCase(OptIn)
    from tests import test_crm_store, test_live_crm, test_crm_filters, test_crm_enrichment
    from tests import test_activity_dates, test_sports_flow, test_sports_centres, test_saved_reports
    suite = unittest.TestSuite()
    for module in (test_crm_store, test_live_crm, test_crm_filters, test_crm_enrichment,
                   test_activity_dates, test_sports_flow, test_sports_centres, test_saved_reports):
        for name, candidate in vars(module).items():
            if isinstance(candidate, type) and issubclass(candidate, unittest.TestCase) and candidate.__module__ == module.__name__:
                subclass = type('PostgreSQL_' + name, (PostgreSQLFixture, candidate), {})
                suite.addTests(loader.loadTestsFromTestCase(subclass))
    return suite


if __name__ == '__main__': unittest.main()
