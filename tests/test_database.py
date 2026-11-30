import unittest
from unittest.mock import patch
from pathlib import Path
from backend import database


class CompatibilityTests(unittest.TestCase):
    def test_qmark_and_percent_literals_are_preserved(self):
        self.assertEqual(database.parameters("SELECT '?' AS note, ? WHERE text LIKE '50%'"),
                         "SELECT '?' AS note, %s WHERE text LIKE '50%%'")
        self.assertEqual(database.parameters("SELECT 'it''s ?' WHERE key=?"), "SELECT 'it''s ?' WHERE key=%s")

    def test_supported_upsert_and_json_translation(self):
        translated = database.translate('INSERT OR REPLACE INTO sync_meta VALUES(?,?)')
        self.assertIn('ON CONFLICT (key) DO UPDATE SET value=excluded.value', translated)
        self.assertIn("payload::jsonb ->> 'Trail Status'", database.translate("SELECT json_extract(payload,'$.\"Trail Status\"')"))
        self.assertIn('GREATEST(current.trial_done,', database.translate('MAX(current.trial_done,excluded.trial_done)'))
        self.assertIn('AS ranked WHERE position=1', database.translate('SELECT * FROM (SELECT 1) WHERE position=1'))

    def test_unknown_replacement_fails_closed(self):
        with self.assertRaises(ValueError): database.translate('INSERT OR REPLACE INTO unknown VALUES(?)')

    def test_rows_support_mapping_and_sequence_access(self):
        row = database.Row(('key', 'value'), ('x', 3))
        self.assertEqual(dict(row), {'key': 'x', 'value': 3})
        self.assertEqual(tuple(row), ('x', 3))
        self.assertEqual(row['value'], row[1])

    def test_missing_url_does_not_fall_back(self):
        with patch.object(database, 'setting', side_effect=lambda name, default='': 'postgres' if name=='CRM_DATABASE_BACKEND' else ''):
            with self.assertRaisesRegex(ValueError, 'no SQLite fallback'):
                database.target(database.ROOT / 'local_data/live_crm.sqlite3')
            self.assertIsInstance(database.target(Path('tmp/fixture.sqlite3')), Path)


if __name__ == '__main__': unittest.main()
