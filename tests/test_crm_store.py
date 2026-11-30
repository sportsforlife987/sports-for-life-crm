import csv
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from backend import crm_store as store


class MasterTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name)
        change = patch.object(store, 'DB', self.path / 'test.sqlite3')
        change.start()
        self.addCleanup(change.stop)

    def export(self, name, records):
        path = self.path / name
        with path.open('w', encoding='utf-8-sig', newline='') as handle:
            writer = csv.DictWriter(handle, fieldnames=store.HEADERS)
            writer.writeheader()
            writer.writerows(records)
        return path

    def test_clean_history_unique_and_reimport(self):
        first = self.export('first.csv', [
            {'Lead Number':'00123','First Name':'Earlier','Created On':'Nov 05, 2026','Modified On':'Nov 05, 2026','Trail Status':'Trail Done'},
            {'Lead Number':'123','First Name':'Last appended','Created On':'Nov 05, 2026','Modified On':'Nov 04, 2026','Trail Status':'','Phone Call Count':'2','Lead Phone Follow UpTask Count':'3'},
            {'Lead Number':'Manual - 1','Created On':'Nov 04, 2026','Modified On':'Nov 05, 2026','Notes':'[No Value]'},
        ])
        self.assertEqual(store.import_file(first)['rows'], 3)
        self.assertTrue(store.import_file(first)['already_imported'])
        summary = store.summary()
        self.assertEqual(summary['master_rows'], 3)
        self.assertEqual(summary['total_unique'], 2)
        rows = store.query('unique')['rows']
        row = next(row for row in rows if row['Lead Number'] == 123)
        self.assertEqual(row['First Name'], 'Last appended')
        self.assertEqual(row['Trail Status'], 'Trail Done')
        self.assertEqual(row['Counter'], 5)
        self.assertEqual(row['Created On Month'], '2026 - M11 (Nov 26)')
        self.assertEqual(store.query('master', q='Manual - 1')['total'], 1)

    def test_atomic_invalid_import(self):
        source = self.export('bad.csv', [
            {'Lead Number':'1','Created On':'Nov 05, 2026'},
            {'Lead Number':'2','Created On':'invalid date'},
        ])
        with self.assertRaises(ValueError):
            store.import_file(source)
        self.assertEqual(store.summary()['master_rows'], 0)
        self.assertEqual(store.summary()['batches'], [])

    def test_workbook_status_and_location_rules(self):
        row = {header:'' for header in store.HEADERS}
        row.update({'Lead Number':12,'Status8':'Won','Source Campaign':'badmiton camp','Training Centre':'Raw location','Modified On':'2026-11-05T12:00:00'})
        result = store.unique_row(row, False, {'raw location':'Mapped centre'})
        self.assertEqual(result['Sports'], 'Badminton')
        self.assertEqual(result['Location (Mapped)'], 'Mapped centre')
        self.assertEqual(result['Lead Outcome'], 'Connected')
        self.assertEqual(result['Registration Status'], 'Registration Done')
        row.update({'Status8':'Lost','Book Trail Date Time':'2026-11-05T12:00:00'})
        self.assertEqual(store.unique_row(row,True,{})['Trail Status'], 'Not Interested')


if __name__ == '__main__':
    unittest.main()
