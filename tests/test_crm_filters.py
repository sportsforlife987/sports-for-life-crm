import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from fastapi.testclient import TestClient
from backend import app
from backend import crm_store
from backend import live_crm


class CRMFilterTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db = Path(self.tmp.name) / 'crm.sqlite3'
        replacement = patch.object(live_crm, 'DB', self.db)
        replacement.start()
        self.addCleanup(replacement.stop)
        live_crm.initialize()
        with crm_store.connect(self.db) as con:
            for i in range(1, 107):
                row = {h: '' for h in crm_store.HEADERS}
                row.update({'Lead Number':str(i),'Sports':'TableTennis' if i<=103 else 'Badminton',
                            'Lead Outcome':'Connected' if i<=105 else '',
                            'Created On':'2026-10-01T12:00:00','Modified On':'2026-11-12T23:59:59',
                            'Lead Follow Up Date Time':'2026-11-13T00:00:00'})
                raw = con.execute('INSERT INTO raw(lead_key,created,modified,payload)VALUES(?,?,?,?)',
                                  (str(i),row['Created On'],row['Modified On'],json.dumps(row))).lastrowid
                con.execute('INSERT INTO current(lead_key,raw_id)VALUES(?,?)',(str(i),raw))
        self.client = TestClient(app.app)

    def test_full_dataset_multi_sport_and_pagination(self):
        url='/api/crm/rows?view=unique&sport=Table+Tennis&sport=Badminton&outcome=Connected&basis=created&start=2026-10-01&end=2026-10-01'
        first=self.client.get(url).json()
        second=self.client.get(url+'&page=2').json()
        self.assertEqual((first['total'], first['pages']), (105,2))
        self.assertEqual((len(first['rows']),len(second['rows'])),(100,5))
        self.assertTrue(all(r['Lead Outcome']=='Connected' for r in first['rows']+second['rows']))

    def test_dates_and_blanks(self):
        self.assertEqual(self.client.get('/api/crm/rows?basis=modified&end=2026-11-12').json()['total'],106)
        self.assertEqual(self.client.get('/api/crm/rows?basis=phone_followup&end=2026-11-12').json()['total'],0)
        self.assertEqual(self.client.get('/api/crm/rows?basis=phone_followup&start=2026-11-13').json()['total'],106)
        self.assertEqual(self.client.get('/api/crm/rows?outcome=__blank__').json()['total'],1)
        self.assertEqual(self.client.get('/api/crm/rows?start=2026-11-12&end=2026-10-01').status_code,400)
        self.assertEqual(self.client.get('/api/crm/rows?basis=invalid').status_code,400)

    def test_options_and_master_projection_consistency(self):
        unique=self.client.get('/api/crm/filter-options?view=unique').json()
        master=self.client.get('/api/crm/filter-options?view=master').json()
        self.assertIn('Table Tennis',unique['sports'])
        self.assertIn('TableTennis',master['sports'])
        self.assertEqual(self.client.get('/api/crm/rows?view=master&sport=TableTennis').json()['total'],103)
        self.assertIn('',unique['outcomes'])

    def test_column_filters_and_dynamic_choices(self):
        filters={'Sports':{'values':['Badminton']},'Lead Outcome':{'values':['Connected']}}
        rows=self.client.get('/api/crm/rows',params={'filters':json.dumps(filters)}).json()
        self.assertEqual(rows['total'],2)
        choices=self.client.get('/api/crm/filter-options',params={'column':'Sports','filters':json.dumps(filters)}).json()
        self.assertEqual(choices['values'],['Badminton','Table Tennis'])
        choices=self.client.get('/api/crm/filter-options',params={'column':'Lead Outcome','filters':json.dumps(filters)}).json()
        self.assertEqual(choices['values'],['','Connected'])
        choices=self.client.get('/api/crm/filter-options',params={'column':'Sports','search':'bad'}).json()
        self.assertEqual(choices['values'],['Badminton'])

    def test_multiple_date_columns_empty_selection_and_validation(self):
        filters={'Created On':{'from':'2026-10-01','through':'2026-10-01'},'Modified On':{'through':'2026-11-12'}}
        self.assertEqual(self.client.get('/api/crm/rows',params={'filters':json.dumps(filters)}).json()['total'],106)
        filters['Lead Follow Up Date Time']={'through':'2026-11-12'}
        self.assertEqual(self.client.get('/api/crm/rows',params={'filters':json.dumps(filters)}).json()['total'],0)
        self.assertEqual(self.client.get('/api/crm/rows',params={'filters':json.dumps({'Sports':{'values':[]}})}).json()['total'],0)
        self.assertEqual(self.client.get('/api/crm/rows',params={'filters':json.dumps({'unknown':{'values':['x']}})}).status_code,400)
        self.assertEqual(self.client.get('/api/crm/rows',params={'filters':json.dumps({'Created On':{'from':4}})}).status_code,400)
        self.assertEqual(self.client.get('/api/crm/filter-options?column=unknown').status_code,400)
        unavailable=self.client.get('/api/crm/filter-options',params={'column':'ActivityDate'}).json()
        self.assertIn('backfill is still pending',unavailable['api_unavailable_reason'])
        self.assertNotIn('api_unavailable_reason',self.client.get('/api/crm/filter-options',params={'column':'Created On'}).json())


if __name__=='__main__':unittest.main()
