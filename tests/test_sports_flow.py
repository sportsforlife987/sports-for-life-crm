import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from fastapi.testclient import TestClient
from backend import app
from backend import live_crm
from backend import crm_store
from backend import sports_flow

class SportsFlowTests(unittest.TestCase):
    def api_pivot(self, **kwargs):
        kwargs.setdefault('source', 'api')
        return sports_flow.pivot(**kwargs)

    def test_default_includes_manual(self):
        self.assertEqual(sports_flow.pivot()['report_count'],5)

    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        patcher=patch.object(live_crm,'DB',Path(self.tmp.name)/'flow.sqlite3');patcher.start();self.addCleanup(patcher.stop)
        live_crm.initialize()
        self.put('1','Badminton','Centre A','2025-07-01T10:00:00','Connected','Interested','Trail Done','Registration Done')
        self.put('2','badminton','Centre B','2026-09-01T10:00:00','Not Connected','','Trial Follow-up','Registration Not Done')
        self.put('3','','','2026-09-30T23:59:59','','','','')
        self.put('4','TableTennis','Centre A','','Connected','Not Interested','','')
        self.put('Manual - 1','Badminton','Centre A','2026-09-01T00:00:00','','','Trail Done','Registration Done',status='Won')
        # A repeated older source row must not inflate unique pivots.
        with live_crm.connect() as con:
            con.execute('INSERT INTO raw(lead_key,created,modified,payload) SELECT lead_key,created,modified,payload FROM raw WHERE lead_key=?',('1',))
    def put(self,key,sport,centre,created,call,interest,trial,registration,status=''):
        row={h:'' for h in crm_store.HEADERS};row.update({'Lead Number':key,'Sports':sport,'Location':centre,'Created On':created,'Modified On':'2026-11-10T10:00:00','Lead Outcome':call,'Lead Connected Outcome':interest,'Trail Status':trial,'Registration Status':registration,'Status8':status})
        with live_crm.connect() as con:
            rid=con.execute('INSERT INTO raw(lead_key,created,modified,payload) VALUES(?,?,?,?)',(key.casefold(),created,row['Modified On'],json.dumps(row))).lastrowid
            con.execute('INSERT INTO current VALUES(?,?,0)',(key.casefold(),rid))
    def test_unique_counts_and_parent_child_reconciliation(self):
        result=self.api_pivot()
        self.assertEqual(result['report_count'],4)
        self.assertEqual(result['summary']['leads'],4)
        self.assertEqual(result['totals']['total'],4)
        self.assertIn('Unclassified sport',result['sports'])
        self.assertIn('Table Tennis',result['sports'])
        self.assertNotIn('badminton',result['sports'])
        self.assertEqual(next(r for r in result['rows'] if r['name']=='Badminton')['total'],2)
        for sport in result['rows']:
            self.assertEqual(sport['total'],sum(c['total'] for c in sport['centres']))
            for i,n in enumerate(sport['values']):self.assertEqual(n,sum(c['values'][i] for c in sport['centres']))
    def test_dates_sources_and_manual_values(self):
        all_data=self.api_pivot(source='all')
        self.assertEqual(all_data['report_count'],5)
        self.assertEqual(all_data['summary']['connected'],2) # Do not apply Won overrides to manual data.
        self.assertEqual(self.api_pivot(source='manual')['report_count'],1)
        data=self.api_pivot(layout='month',start='2026-09-01',end='2026-09-30')
        self.assertEqual(data['report_count'],2)
        self.assertEqual(data['columns'][0]['key'],'2026-09')
        self.assertEqual(self.api_pivot(basis='modified',start='2026-11-10',end='2026-11-10')['report_count'],4)
        self.assertEqual(self.api_pivot(sport='Badminton',centre='Centre B')['report_count'],1)
    def test_report_denominators_and_month_status_totals(self):
        self.assertEqual(self.api_pivot(report='calls')['report_count'],4)
        self.assertEqual(self.api_pivot(report='interest')['report_count'],2)
        self.assertEqual(self.api_pivot(report='trials')['report_count'],2)
        self.assertEqual(self.api_pivot(report='registrations',trial_done_only=True)['report_count'],1)
        data=self.api_pivot(report='calls',layout='month_status')
        self.assertEqual(sum(data['totals']['values']),4)
        self.assertTrue(any(c['group']=='Undated' for c in data['columns']))
        self.assertEqual(data['totals']['total'],4)

    def test_created_lead_reports_use_leadsquared_sport_instead_of_saved_classification(self):
        with live_crm.connect() as con:
            for key, sport in [('1', 'Football'), ('2', '')]:
                source = {'ProspectID': key, 'ProspectAutoId': key,
                          'CreatedOn': '2026-04-01T10:00:00Z', 'mx_Sport': sport}
                con.execute('INSERT INTO api_records VALUES(?,?,?)', (key, key, json.dumps(source)))
        for layout in ('month', 'status'):
            with self.subTest(layout=layout):
                result = sports_flow.pivot(report='leads', layout=layout, source='leadsquared',
                                           start='2026-04-01', end='2026-04-30')
                self.assertEqual({row['name']: row['total'] for row in result['rows']},
                                 {'Football': 1, 'Unclassified sport': 1})

    def test_modified_phone_report_uses_activity_date_then_lead_modified_date(self):
        with live_crm.connect() as con:
            raw_id, payload = con.execute(
                "SELECT r.id,r.payload FROM current c JOIN raw r ON r.id=c.raw_id WHERE c.lead_key='1'"
            ).fetchone()
            row = json.loads(payload)
            row.update(ActivityDate='2026-04-12T10:00:00', ActivityDate2='2026-05-12T10:00:00',
                       ActivityDate4='2026-06-12T10:00:00')
            con.execute('UPDATE raw SET payload=? WHERE id=?', (json.dumps(row), raw_id))
            con.execute('INSERT INTO api_records VALUES(?,?,?)', ('1', '', '{"ProspectID":"P1"}'))
            con.execute('INSERT INTO phone_latest VALUES(?,?,?)',
                        ('p1', '2026-03-01T10:00:00Z|2026-07-12T10:00:00Z|call-1', '{}'))
            con.execute('INSERT INTO activity_dates VALUES(?,?,?,?)',
                        ('call-1', 'p1', 200, '2026-04-20T10:00:00'))
            con.execute('INSERT INTO trial_latest VALUES(?,?,?)',
                        ('p1', '2026-02-01T10:00:00Z|2026-08-12T10:00:00Z|trial-1', '{"Trail Status":"Trail Done"}'))
        modified_trials = self.api_pivot(report='trials', layout='month_status', basis='modified')
        self.assertEqual(modified_trials['monthly_trial_outcomes']['months'], ['2026-05', '2026-11'])
        self.assertEqual(modified_trials['monthly_trial_outcomes']['totals']['total'], 2)
        for report, month in [('calls', '04'), ('interest', '04'), ('trials', '05'), ('registrations', '06')]:
            with self.subTest(report=report):
                data = self.api_pivot(report=report, layout='month', basis='modified',
                                      start=f'2026-{month}-01', end=f'2026-{month}-28')
                self.assertEqual(data['report_count'], 1)
                self.assertEqual(data['columns'][0]['key'], f'2026-{month}')
        self.assertEqual(self.api_pivot(report='calls', basis='modified', start='2026-11-10',
                                        end='2026-11-10')['report_count'], 3)
        self.assertEqual(self.api_pivot(report='calls', basis='modified')['report_count'], 4)
        explicit = self.api_pivot(report='calls', basis='modified', layout='month_status',
                                  start='2026-04-20', end='2026-04-20')
        self.assertEqual(explicit['monthly_phone_outcomes']['totals']['total'], 1)
        self.assertEqual(explicit['monthly_phone_connected']['totals']['total'], 1)
        self.assertEqual(self.api_pivot(report='interest', basis='modified', start='2026-11-10',
                                        end='2026-11-10')['report_count'], 1)

    def test_modified_registration_month_uses_unique_leads_rules(self):
        with live_crm.connect() as con:
            for key, status in [('1', 'Won'), ('3', 'Lost')]:
                payload = json.dumps({'ProspectID': 'P' + key})
                con.execute('INSERT INTO api_records VALUES(?,?,?)', (key, '', payload))
                con.execute('INSERT INTO opportunity_latest VALUES(?,?,?,?)',
                            ('p' + key, 'opportunity-' + key, '', status))
            raw_id, payload = con.execute(
                "SELECT r.id,r.payload FROM current c JOIN raw r ON r.id=c.raw_id WHERE c.lead_key='1'"
            ).fetchone()
            row = json.loads(payload)
            row['ActivityDate4'] = '2026-09-15T10:00:00'
            con.execute('UPDATE raw SET payload=? WHERE id=?', (json.dumps(row), raw_id))

        report = self.api_pivot(report='registrations', basis='modified', layout='month_status')
        breakdown = report['monthly_registration_outcomes']
        self.assertEqual(breakdown['months'], ['2026-09', '2026-11'])
        self.assertEqual(breakdown['outcomes'], ['Not Interested', 'Registration Done', 'Registration Not Done'])
        self.assertEqual(breakdown['totals']['values'], [[0, 1, 0], [1, 0, 1]])

    def test_created_leads_classify_activity_then_campaign_then_lead_sport(self):
        with live_crm.connect() as con:
            rid, payload = con.execute(
                "SELECT r.id,r.payload FROM current c JOIN raw r ON r.id=c.raw_id WHERE c.lead_key='2'"
            ).fetchone()
            row = json.loads(payload)
            row.update(Sports='Badminton', Sport='Badminton', **{'Source Campaign': 'Football campaign'})
            con.execute('UPDATE raw SET payload=? WHERE id=?', (json.dumps(row), rid))
            con.execute('INSERT INTO api_records VALUES(?,?,?)', ('2', '', '{"ProspectID":"P2"}'))
        filters = dict(report='leads', start='2026-09-01', end='2026-09-01')
        self.assertEqual(self.api_pivot(**filters)['rows'][0]['name'], 'Football')
        with live_crm.connect() as con:
            con.execute('INSERT INTO phone_latest VALUES(?,?,?)', ('p2', '', '{"Sports":"Tennis"}'))
        self.assertEqual(self.api_pivot(**filters)['rows'][0]['name'], 'Tennis')
    def test_endpoint_validation_and_empty_results(self):
        with TestClient(app.app) as client:
            self.assertEqual(client.get('/api/crm/sports-flow?report=wrong').status_code,400)
            self.assertEqual(client.get('/api/crm/sports-flow?start=2026-10-01&end=2026-09-01').status_code,400)
            data=client.get('/api/crm/sports-flow?sport=No%20such%20sport').json()
            self.assertEqual(data['report_count'],0)
            self.assertEqual(data['rows'],[])
            self.assertEqual(data['totals']['total'],0)

    def test_workbook_mapping_merges_aliases_without_changing_unique_total(self):
        self.put('5','Badminton','Centre A alias','2026-09-15T00:00:00','','','','')
        # Initialize the report mapping table, then install exact reference mappings.
        self.api_pivot()
        with live_crm.connect() as con:
            con.executemany('INSERT INTO sports_locations VALUES (?,?)', [('centre a','Canonical A'),('centre a alias','Canonical A')])
        result=self.api_pivot(report='leads',centre_basis='mapped')
        self.assertEqual(result['report_count'],5)
        self.assertEqual(result['totals']['values'],[5])
        badminton=next(r for r in result['rows'] if r['name']=='Badminton')
        self.assertEqual(next(c for c in badminton['centres'] if c['name']=='Canonical A')['total'],2)
        self.assertEqual(result['unmapped_centres'],2)
        self.assertEqual(self.api_pivot(report='leads',centre_basis='mapped',centre='Canonical A')['report_count'],3)
        with self.assertRaises(ValueError):self.api_pivot(centre_basis='unknown')

    def test_reference_centres_match_ids_and_survive_api_changes(self):
        self.api_pivot()
        with live_crm.connect() as con:
            con.execute('INSERT INTO sports_locations VALUES (?,?)',('centre a','Current centre'))
            con.executemany('INSERT INTO sports_reference_centres VALUES (?,?)', [('1','Historical centre'),('2','0'),('3','')])
        result=self.api_pivot(report='leads',centre_basis='mapped')
        centres={c['name']:c['total'] for row in result['rows'] for c in row['centres']}
        self.assertEqual(centres['Historical centre'],1)
        self.assertEqual(centres['0'],1)
        self.assertEqual(centres['Centre not recorded'],1)
        self.assertEqual(result['report_count'],4)
        self.assertEqual(result['reference_centres_used'],3)
        # Recorded mode retains the API value; the source record is untouched.
        raw=self.api_pivot(report='leads',sport='Badminton',centre='Centre A')
        self.assertEqual(raw['report_count'],1)

if __name__=='__main__':unittest.main()
