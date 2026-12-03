import json
import csv
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

from backend import app
from backend import live_crm


class LiveCRMTests(unittest.TestCase):
    def test_hosted_sync_resumes_after_a_failed_page(self):
        original_connect = live_crm.connect

        @contextmanager
        def connect_with_lock():
            with original_connect() as con:
                if getattr(con, 'dialect', 'sqlite') == 'sqlite':
                    con.create_function('pg_try_advisory_xact_lock', 2, lambda *_: True)
                yield con

        requested = []

        def remote(keys, endpoint, payload):
            page = payload['Paging']['PageIndex']
            requested.append(page)
            if requested == [1, 2]:
                raise RuntimeError('Transient upstream failure')
            return ([self.lead(100), self.lead(101)] if page == 1 else [self.lead(102)], 3)

        with patch.object(live_crm, 'connect', connect_with_lock), patch.object(live_crm, 'HOSTED_PAGE_SIZE', 2):
            def step():
                return live_crm.hosted_step(('fake', 'fake'), remote, lambda value: value)

            self.assertEqual(step()['state'], 'running')
            with self.assertRaises(RuntimeError):
                step()
            self.assertEqual(step()['state'], 'complete')
            self.assertEqual(step()['state'], 'complete')

        self.assertEqual(requested, [1, 2, 2])
        self.assertIsNone(live_crm.metadata_value('hosted_sync_cursor'))
        with original_connect() as con:
            self.assertEqual(con.execute('SELECT count(*) FROM api_records').fetchone()[0], 3)

    def test_hosted_phone_sync_updates_tasks_only_after_valid_response(self):
        original_connect = live_crm.connect

        @contextmanager
        def locked_connection():
            with original_connect() as con:
                con.create_function('pg_try_advisory_xact_lock', 2, lambda *_: True)
                yield con

        activity = {
            'ActivityEvent': 200, 'RelatedProspectId': 'P1', 'ProspectActivityId': 'call-1',
            'CreatedOn': '2026-11-01 09:30:00', 'ModifiedOn': '2026-12-02 09:30:00',
            'mx_Custom_18': 'Connected',
        }

        def remote(response):
            return lambda *_: response

        with patch.object(live_crm, 'connect', locked_connection):
            with self.assertRaises(ValueError):
                live_crm.hosted_activity_step(('fake', 'fake'), remote({'RecordCount': 1, 'List': []}), 'phone')
            self.assertIsNone(live_crm.metadata_value('phone_completed_at'))
            self.assertTrue(live_crm.hosted_activity_step(
                ('fake', 'fake'), remote({'RecordCount': 1, 'List': [activity]}), 'phone'))
        with original_connect() as con:
            row = con.execute("SELECT rank,payload FROM phone_latest WHERE prospect_id='p1'").fetchone()
        self.assertEqual(row['rank'].split('|')[1], activity['ModifiedOn'])
        self.assertEqual(json.loads(row['payload'])['Lead Outcome'], 'Connected')
        self.assertIsNotNone(live_crm.metadata_value('phone_completed_at'))

    def test_core_sync_does_not_call_activity_endpoints(self):
        live_crm.initialize();live_crm.STOP.clear()
        endpoints=[]
        def remote(keys,endpoint,body=None):
            endpoints.append(endpoint)
            return []
        live_crm._run(('fake','fake'),remote,lambda value:([],0))
        self.assertEqual(endpoints,['LeadManagement.svc/Leads.Get'])
        self.assertEqual(live_crm.STATE['state'],'complete')
        self.assertIsNotNone(live_crm.metadata_value('lead_sync_completed_at'))

    def test_hosted_date_and_opportunity_feeds_refresh_workbook_inputs(self):
        original_connect = live_crm.connect

        @contextmanager
        def locked_connection():
            with original_connect() as con:
                con.create_function('pg_try_advisory_xact_lock', 2, lambda *_: True)
                yield con

        def remote(keys, endpoint, payload):
            if endpoint.endswith('/RetrieveActivityChange'):
                return {'RecordCount': 1, 'Activities': [{'Activity': {
                    'ActivityEvent': 200, 'RelatedProspectId': 'P1', 'ProspectActivityId': 'call-1',
                    'ActivityDate': '2026-12-01 22:00:00',
                }}]}
            return {'RecordCount': 1, 'List': [{
                'ActivityEvent': 12000, 'RelatedProspectId': 'P1', 'ProspectActivityId': 'opp-1',
                'CreatedOn': '2026-11-01 09:30:00', 'ModifiedOn': '2026-12-02 09:30:00', 'Status': 'Won',
            }]}

        with patch.object(live_crm, 'connect', locked_connection):
            self.assertTrue(live_crm.hosted_activity_step(('fake', 'fake'), remote, 'activity_dates'))
            self.assertTrue(live_crm.hosted_activity_step(('fake', 'fake'), remote, 'opportunity'))
        with original_connect() as con:
            self.assertEqual(con.execute("SELECT activity_date FROM activity_dates WHERE activity_id='call-1'").fetchone()[0], '2026-12-02T03:30:00')
            self.assertEqual(con.execute("SELECT status FROM opportunity_latest WHERE prospect_id='p1'").fetchone()[0], 'Won')

    def test_empty_activity_null_list_requires_explicit_zero_count(self):
        live_crm.initialize();live_crm.STOP.clear()
        def remote_for(response):
            return lambda keys,endpoint,body=None: [{'ActivityEvent':207,'ActivityProperties':'{}'}] if body is None else response
        with patch.object(live_crm,'ingest'):
            self.assertTrue(live_crm.sync_activities(('fake','fake'),remote_for({'RecordCount':0,'List':None}),live_crm.datetime.now(live_crm.timezone.utc),'payment',207,'Payment',{}, {},set()))
            for response in ({'RecordCount':1,'List':None},{'List':None},{'RecordCount':0}):
                with self.assertRaises(ValueError):
                    live_crm.sync_activities(('fake','fake'),remote_for(response),live_crm.datetime.now(live_crm.timezone.utc),'payment',207,'Payment',{}, {},set())

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.db = patch.object(live_crm, 'DB', Path(self.directory.name)/'api.sqlite3')
        self.db.start()
        self.addCleanup(self.db.stop)
        live_crm.STOP.clear()
        live_crm.initialize()
        self.phone_sync = patch.object(live_crm, 'sync_phone_calls', return_value=True)
        self.phone_sync.start()
        self.addCleanup(self.phone_sync.stop)
        self.trial_sync = patch.object(live_crm, 'sync_trials', return_value=True)
        self.trial_sync.start()
        self.addCleanup(self.trial_sync.stop)
        for name in ('sync_registrations', 'sync_payments', 'sync_activity_dates', 'repair_activity_date_coverage', 'sync_enrichment'):
            mock = patch.object(live_crm, name, return_value=True)
            mock.start()
            self.addCleanup(mock.stop)

    def lead(self, number, modified='2026-11-05 05:00:00'):
        return {'ProspectAutoId': str(number), 'ProspectID': 'id-'+str(number),
                'CreatedOn': '2026-11-04 19:00:00', 'ModifiedOn': modified,
                'FirstName': 'Example', 'mx_Sport': 'Tennis'}

    def test_isolated_live_history_and_dates(self):
        with live_crm.connect() as con:
            batch = con.execute("INSERT INTO batches(name,rows) VALUES('API',0)").lastrowid
        live_crm.ingest([self.lead(1), self.lead(1), self.lead(2)], batch)
        live_crm.ingest([self.lead(1, '2026-11-05 06:00:00')], batch)
        summary = live_crm.summary()
        self.assertEqual(summary['total_unique'], 2)
        self.assertEqual(summary['master_rows'], 3)
        data = live_crm.query('unique', 1, '', '', '')
        self.assertEqual(len(data['rows']), 2)
        self.assertEqual(data['rows'][0]['Created On'], '2026-11-05T00:30:00')
        self.assertEqual(data['rows'][0]['Counter'], '')
        self.assertEqual(data['rows'][0]['Trail Status'], '')

    def test_all_pages_and_incremental_watermark(self):
        responses = [[self.lead(1), self.lead(2)], [self.lead(3)]]
        calls = []
        def remote(keys, endpoint, body):
            calls.append(body)
            return responses.pop(0)
        with patch.object(live_crm, 'PAGE_SIZE', 2):
            live_crm.LOCK.acquire()
            live_crm.STATE.update(fetched=0)
            live_crm.run(('fake','fake'), remote, app.normalize_leads)
        self.assertEqual(live_crm.summary()['total_unique'], 3)
        self.assertEqual([x['Paging']['PageIndex'] for x in calls], [1,2])
        self.assertEqual(live_crm.STATE['state'], 'complete')
        self.assertIsNotNone(live_crm.metadata_value('completed_at'))
        calls.clear()
        def incremental(keys, endpoint, body):
            calls.append(body)
            return []
        live_crm.LOCK.acquire()
        live_crm.run(('fake','fake'), incremental, app.normalize_leads)
        self.assertEqual(calls[0]['Parameter']['LookupName'], 'ModifiedOn')

    def test_unique_table_uses_sports_reference_centres_without_rewriting_source(self):
        with live_crm.connect() as con:
            batch=con.execute("INSERT INTO batches(name,rows) VALUES('API',0)").lastrowid
        source=self.lead(51894);source['mx_Location']='Online'
        live_crm.ingest([source],batch)
        with live_crm.connect() as con:
            con.execute('CREATE TABLE sports_reference_centres(lead_key TEXT PRIMARY KEY,centre TEXT)')
            con.execute('CREATE TABLE sports_locations(source TEXT PRIMARY KEY,target TEXT)')
            con.execute('INSERT INTO sports_reference_centres VALUES (?,?)',('51894','Nahar International School, Powai'))
        row=live_crm.query('unique',1,'','','')['rows'][0]
        self.assertEqual(row['Location (Mapped)'],'Nahar International School, Powai')
        self.assertEqual(row['Location'],'Online')
        with live_crm.connect() as con:
            stored=json.loads(con.execute('SELECT payload FROM raw').fetchone()[0])
        self.assertEqual(stored['Location'],'Online')

    def test_manual_import_preserves_every_field_and_survives_sync(self):
        row = {h: '' for h in app.crm_store.HEADERS + app.crm_store.DERIVED}
        row.update({'Lead Number': 'Manual - 179589', 'First Name': ' Original ',
                    'Modified On': '27-10-2026', 'Created On': '01-08-2026',
                    'Counter': '007', 'Trail Status': 'Original status',
                    'Status8': 'Won', 'Location (Mapped)': 'Original mapping'})
        path = Path(self.directory.name) / 'manual.tsv'
        with path.open('w', encoding='utf-8', newline='') as handle:
            writer = csv.DictWriter(handle, fieldnames=list(row), delimiter='\t')
            writer.writeheader()
            writer.writerow(row)
        self.assertEqual(live_crm.import_manual_tsv(path)['added'], 1)
        self.assertEqual(live_crm.import_manual_tsv(path)['added'], 0)
        with live_crm.connect() as con:
            batch = con.execute("INSERT INTO batches(name,rows) VALUES('API',0)").lastrowid
        live_crm.ingest([self.lead(1)], batch)
        for view in ('master', 'unique'):
            actual = live_crm.query(view, 1, 'Manual - 179589', '2026-08-01', '2026-11-10')
            self.assertEqual(actual['total'], 1)
            self.assertEqual(actual['rows'][0], row)

    def test_pause_discards_inflight_page_and_does_not_mark_complete(self):
        def remote(*args):
            live_crm.STOP.set()
            return [self.lead(1)]
        live_crm.LOCK.acquire()
        live_crm.run(('fake','fake'), remote, app.normalize_leads)
        self.assertEqual(live_crm.summary()['master_rows'], 0)
        self.assertIsNone(live_crm.metadata_value('completed_at'))
        self.assertEqual(live_crm.STATE['state'], 'paused')

    def test_selected_range_counts_creation_separately_from_modification(self):
        with live_crm.connect() as con:
            batch = con.execute("INSERT INTO batches(name,rows) VALUES('API',0)").lastrowid
        yesterday = self.lead(2)
        yesterday['CreatedOn'] = '2026-11-04 05:00:00'
        live_crm.ingest([self.lead(1), yesterday], batch)
        today = live_crm.summary('2026-11-05', '2026-11-05')['range']
        self.assertEqual(today['new_unique'], 1)
        self.assertEqual(today['previous_new_unique'], 1)
        self.assertEqual(today['modified_unique'], 2)
        self.assertEqual(today['master_rows'], 2)
        previous = live_crm.summary('2026-11-04', '2026-11-04')['range']
        self.assertEqual(previous['new_unique'], 1)
        self.assertEqual(previous['modified_unique'], 0)

    def test_phone_mapping_selects_same_latest_call_and_keeps_blank_values(self):
        self.phone_sync.stop()
        with live_crm.connect() as con:
            batch = con.execute("INSERT INTO batches(name,rows) VALUES('API',0)").lastrowid
        live_crm.ingest([self.lead(1)], batch)
        metadata = [{'ActivityEvent': 200, 'ActivityProperties': json.dumps({'FormMetaData':[
            {'SchemaName': s, 'DisplayName': h} for h,s in {**live_crm.PHONE_MAP, 'Sport': live_crm.PHONE_SPORT_FIELD}.items()]})}]
        def activity(id, created, outcome, connected):
            return {'ProspectActivityId': id, 'RelatedProspectId':'ID-1', 'ActivityEvent':'200',
                    'CreatedOn':created, 'ModifiedOn':'2026-11-10 08:00:00',
                    'mx_Custom_18':outcome,'mx_Custom_21':connected,'mx_Custom_22':'No Answer'}
        old = activity('old','2026-11-01 00:00:00','Connected','Interested')
        new = activity('new','2026-11-09 00:00:00','Not Connected','')
        old['mx_Custom_15']='No'
        new['mx_Custom_15']='Yes'
        new[live_crm.PHONE_SPORT_FIELD]='Football'
        with live_crm.connect() as con:
            con.execute("INSERT OR REPLACE INTO sync_meta VALUES('phone_completed_at','2026-11-10T00:00:00+00:00')")
        calls=[]
        def remote(keys, endpoint, body=None):
            if body is None: return metadata
            calls.append(body)
            return {'RecordCount':2,'List':[new,old]}
        now=live_crm.datetime.now(live_crm.timezone.utc)
        self.assertTrue(live_crm.sync_phone_calls(('fake','fake'),remote,now))
        row=live_crm.query('master',1,'','','')['rows'][0]
        self.assertEqual(row['Lead Outcome'],'Not Connected')
        self.assertEqual(row['Lead Connected Outcome'],'')
        self.assertEqual(row['Lead Not Connected Outcome'],'No Answer')
        self.assertEqual(row['Serviceable'],'Yes')
        self.assertEqual(row['Sports'],'Football')
        self.assertEqual(calls[0]['Parameter']['FromDate'],'1900-01-01 00:00:00')
        self.assertEqual(live_crm.metadata_value('phone_mapping_version'),live_crm.PHONE_MAPPING_VERSION)
        count=live_crm.summary()['master_rows']
        live_crm.ingest([self.lead(1)],batch)
        self.assertEqual(live_crm.summary()['master_rows'],count)

    def test_failed_activity_sync_does_not_publish_partial_outcomes(self):
        self.phone_sync.stop()
        metadata=[{'ActivityEvent':200,'ActivityProperties':json.dumps({'FormMetaData':[
            {'SchemaName':s,'DisplayName':h} for h,s in {**live_crm.PHONE_MAP, 'Sport': live_crm.PHONE_SPORT_FIELD}.items()]})}]
        def remote(keys,endpoint,body=None):
            if body is None:return metadata
            if body['Paging']['PageIndex']==2:raise ValueError('Page failed')
            return {'RecordCount':2,'List':[{'ProspectActivityId':'a','RelatedProspectId':'id-1',
                'ActivityEvent':200,'CreatedOn':'2026-11-01 00:00:00','mx_Custom_18':'Connected'}]}
        with patch.object(live_crm,'PAGE_SIZE',1):
            with self.assertRaises(ValueError):
                live_crm.sync_phone_calls(('fake','fake'),remote,live_crm.datetime.now(live_crm.timezone.utc))
        with live_crm.connect() as con:
            self.assertEqual(con.execute('SELECT COUNT(*) FROM phone_latest').fetchone()[0],0)

    def test_trial_latest_details_and_historical_done_rule(self):
        self.trial_sync.stop()
        with live_crm.connect() as con:
            batch=con.execute("INSERT INTO batches(name,rows) VALUES('API',0)").lastrowid
        live_crm.ingest([self.lead(1)],batch)
        labels=dict(live_crm.TRIAL_MAP);labels.pop('Notes3');labels['Notes']='ActivityEvent_Note'
        metadata=[{'ActivityEvent':202,'ActivityProperties':json.dumps({'FormMetaData':[
            {'SchemaName':s,'DisplayName':h} for h,s in labels.items()]})}]
        old={'ProspectActivityId':'old','RelatedProspectId':'id-1','ActivityEvent':202,
             'CreatedOn':'2026-10-01 00:00:00','Status':'Trail Done','mx_Custom_1':'Positive Feedback'}
        new={'ProspectActivityId':'new','RelatedProspectId':'id-1','ActivityEvent':202,
             'CreatedOn':'2026-11-01 00:00:00','Status':'Trial Follow-up','mx_Custom_1':'',
             'mx_Custom_2':'Latest feedback','mx_Custom_4':'2026-11-10 19:00:00',
             'ActivityEvent_Note':'Latest notes'}
        def remote(keys,endpoint,body=None):
            return metadata if body is None else {'RecordCount':2,'List':[new,old]}
        now=live_crm.datetime.now(live_crm.timezone.utc)
        self.assertTrue(live_crm.sync_trials(('fake','fake'),remote,now))
        master=live_crm.query('master',1,'','','')['rows'][0]
        self.assertEqual(master['Trail Status'],'Trial Follow-up')
        self.assertEqual(master['Feedback'],'')
        self.assertEqual(master['Feedback Remarks'],'Latest feedback')
        self.assertEqual(master['Notes3'],'Latest notes')
        self.assertEqual(master['Trail Followup Date Time'],'2026-11-11T00:30:00')
        unique=live_crm.query('unique',1,'','','')['rows'][0]
        self.assertEqual(unique['Trail Status'],'Trail Done')
        count=live_crm.summary()['master_rows']
        live_crm.sync_trials(('fake','fake'),remote,now)
        self.assertEqual(live_crm.summary()['master_rows'],count)

    def test_registration_payment_mapping_and_amount_priority(self):
        with live_crm.connect() as con:
            batch=con.execute("INSERT INTO batches(name,rows) VALUES('API',0)").lastrowid
        live_crm.ingest([self.lead(1),self.lead(2)],batch)
        registration={'ProspectActivityId':'reg','RelatedProspectId':'id-1','ActivityEvent':201,
            'CreatedOn':'2026-11-01 00:00:00','Status':'Registration Done',
            'mx_Custom_1':'Paid','mx_Custom_2':'2026-11-10 19:00:00',
            'mx_Custom_3':'0','mx_Custom_4':'2026-11-11 05:00:00',
            'mx_Custom_5':'','ActivityEvent_Note':'Registration notes'}
        payment={'ProspectActivityId':'pay','RelatedProspectId':'id-1','ActivityEvent':207,
            'CreatedOn':'2026-11-02 00:00:00','Status':'Paid','mx_Custom_1':'2500.50',
            'mx_Custom_2':'2026-11-12 05:00:00','ActivityEvent_Note':'Payment notes'}
        def run(prefix,event,mapping,dates,rows):
            labels={('Notes' if h in ('Notes5','Notes7') else h):s for h,s in mapping.items()}
            metadata=[{'ActivityEvent':event,'ActivityProperties':json.dumps({'FormMetaData':[
                {'SchemaName':s,'DisplayName':h} for h,s in labels.items()]})}]
            def remote(keys,endpoint,body=None):
                return metadata if body is None else {'RecordCount':len(rows),'List':rows}
            return live_crm.sync_activities(('fake','fake'),remote,live_crm.datetime.now(live_crm.timezone.utc),
                prefix,event,prefix,mapping,labels,dates)
        dates={'Registration Follow Up Date','Payment Follow Up Date Time'}
        run('registration',201,live_crm.REGISTRATION_MAP,dates,[registration])
        run('payment',207,live_crm.PAYMENT_MAP,{'Payment Follow Up'},[payment])
        row=live_crm.query('master',1,'Example','','')['rows'][0]
        self.assertEqual(row['Total Amount Paid'],0)
        self.assertEqual(row['Registration Status'],'Registration Done')
        self.assertEqual(row['Payment Status'],'Paid')
        self.assertEqual(row['Status'],'Paid')
        self.assertEqual(row['Notes5'],'Registration notes')
        self.assertEqual(row['Notes7'],'Payment notes')
        self.assertEqual(row['Payment Follow Up Date Time'],'2026-11-11T00:30:00')
        self.assertEqual(row['Payment Follow Up'],'2026-11-12T10:30:00')
        count=live_crm.summary()['master_rows']
        run('payment',207,live_crm.PAYMENT_MAP,{'Payment Follow Up'},[payment])
        self.assertEqual(live_crm.summary()['master_rows'],count)
        registration['mx_Custom_3']=''
        registration['ModifiedOn']='2026-11-10 12:00:00'
        run('registration',201,live_crm.REGISTRATION_MAP,dates,[registration])
        rows=live_crm.query('unique',1,'','','')['rows']
        self.assertEqual(next(r for r in rows if r['Lead Number']==1)['Total Amount Paid'],2500.5)
        self.assertEqual(next(r for r in rows if r['Lead Number']==2)['Total Amount Paid'],'')

    def test_invalid_payment_amount_rejected(self):
        for value in ('not money','NaN','Infinity'):
            with self.assertRaises(ValueError):live_crm.activity_value('Total Amount Paid',value,set())
        self.assertEqual(live_crm.activity_value('Total Amount Paid','1,234.50',set()),1234.5)


if __name__ == '__main__':
    unittest.main()
