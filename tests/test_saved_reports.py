import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from fastapi.testclient import TestClient
from backend import app
from backend import saved_reports


class SavedReportTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        replacement = patch.object(saved_reports, 'DB', Path(folder.name) / 'reports.sqlite3')
        replacement.start()
        self.addCleanup(replacement.stop)
        self.client = TestClient(app.app)
        self.headers = {'Origin': 'http://testserver'}
        self.payload = {'name': 'Football live', 'settings': dict(report='registrations', layout='month_status',
            basis='modified', source='api', start='', end='', sport='Football', centre='', trial_done_only=True, centre_basis='mapped'),
            'expanded': ['Football']}

    def test_persist_update_reopen_delete(self):
        response = self.client.post('/api/crm/sports-reports', json=self.payload, headers=self.headers)
        self.assertEqual(response.status_code, 200)
        report_id = response.json()['id']
        # A new client and database connection must still see the report.
        reopened = TestClient(app.app).get('/api/crm/sports-reports').json()['reports'][0]
        self.assertEqual(reopened['settings'], self.payload['settings'])
        self.assertEqual(reopened['expanded'], ['Football'])
        self.payload['name'] = 'Updated football'
        response = self.client.put('/api/crm/sports-reports/' + report_id, json=self.payload, headers=self.headers)
        self.assertEqual(response.json()['name'], 'Updated football')
        self.assertEqual(len(saved_reports.list_reports()), 1)
        self.assertEqual(self.client.delete('/api/crm/sports-reports/' + report_id, headers=self.headers).status_code, 200)
        self.assertEqual(saved_reports.list_reports(), [])
        self.assertEqual(self.client.put('/api/crm/sports-reports/' + report_id, json=self.payload, headers=self.headers).status_code, 404)

    def test_invalid_and_cross_origin_writes(self):
        self.assertEqual(self.client.post('/api/crm/sports-reports', json=self.payload).status_code, 403)
        self.payload['settings']['basis'] = 'bad'
        self.assertEqual(self.client.post('/api/crm/sports-reports', json=self.payload, headers=self.headers).status_code, 400)
        self.assertEqual(saved_reports.list_reports(), [])

    def test_rename_keeps_settings_and_identity(self):
        original=saved_reports.save(self.payload)
        url='/api/crm/sports-reports/'+original['id']
        response=self.client.patch(url,json={'name':'  New report name  ','settings':{}},headers=self.headers)
        self.assertEqual(response.status_code,200)
        renamed=response.json()
        self.assertEqual(renamed['name'],'New report name')
        self.assertEqual(renamed['id'],original['id'])
        self.assertEqual(renamed['settings'],original['settings'])
        self.assertEqual(renamed['expanded'],original['expanded'])
        self.assertEqual(len(saved_reports.list_reports()),1)
        self.assertEqual(self.client.patch(url,json={'name':' '},headers=self.headers).status_code,400)
        self.assertEqual(self.client.patch(url,json={'name':'Name'}).status_code,403)
        self.assertEqual(self.client.patch(url+'-missing',json={'name':'Name'},headers=self.headers).status_code,404)


if __name__ == '__main__':
    unittest.main()
