import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from backend import live_crm


class ActivityDateTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        replacement=patch.object(live_crm,'DB',Path(self.tmp.name)/'dates.sqlite3');replacement.start();self.addCleanup(replacement.stop)
        live_crm.STOP.clear();live_crm.initialize()
        self.source={'ProspectAutoId':'1','ProspectID':'lead-1','CreatedOn':'2026-01-01 00:00:00','ModifiedOn':'2026-11-12 00:00:00'}
        with live_crm.connect()as con:
            self.batch=con.execute("INSERT INTO batches(name,rows)VALUES('Test',0)").lastrowid
            for prefix,event in (('phone',200),('trial',202),('registration',201),('payment',207)):
                payload={'Lead Outcome':'Connected'}if prefix=='phone'else {}
                con.execute(f'INSERT INTO {prefix}_latest VALUES(?,?,?)',('lead-1',f'2026-11-01 00:00:00|2026-11-01 00:00:00|id-{event}',json.dumps(payload)))
        live_crm.ingest([self.source],self.batch)

    def test_explicit_dates_join_exact_activity_and_filter(self):
        rows=[{'Activity':{'ProspectActivityId':f'id-{event}','RelatedProspectId':'LEAD-1','ActivityEvent':event,
                          'CreatedOn':'2026-11-01 00:00:00','ActivityDate':'2026-10-31 20:00:00'}}for event in (200,201,202,207)]
        rows.append({'Activity':{'ProspectActivityId':'older-call','RelatedProspectId':'lead-1','ActivityEvent':200,'ActivityDate':'2026-09-01 00:00:00'}})
        remote=lambda *args:{'RecordCount':len(rows),'Activities':rows}
        now=live_crm.datetime.now(live_crm.timezone.utc)
        self.assertTrue(live_crm.sync_activity_dates(('fake','fake'),remote,now))
        row=live_crm.query('unique',1,'','','')['rows'][0]
        for header in live_crm.ACTIVITY_DATE_MAP.values():self.assertEqual(row[header],'2026-11-01T01:30:00')
        self.assertEqual(live_crm.query('unique',1,'','','',filters={'ActivityDate':{'from':'2026-11-01','through':'2026-11-01'}})['total'],1)
        self.assertEqual(live_crm.query('unique',1,'','','',filters={'ActivityDate':{'through':'2026-10-31'}})['total'],0)

    def test_unexpected_event_and_missing_date_do_not_publish(self):
        for source in ({'ProspectActivityId':'id-200','RelatedProspectId':'lead-1','ActivityEvent':200},
                       {'ProspectActivityId':'id-200','RelatedProspectId':'lead-1','ActivityEvent':999,'ActivityDate':'2026-11-01 00:00:00'}):
            with self.assertRaises(ValueError):
                live_crm.sync_activity_dates(('fake','fake'),lambda *args:{'RecordCount':1,'Activities':[{'Activity':source}]},live_crm.datetime.now(live_crm.timezone.utc))
            with live_crm.connect()as con:self.assertEqual(con.execute('SELECT COUNT(*) FROM activity_dates').fetchone()[0],0)
            self.assertIsNone(live_crm.metadata_value('activity_dates_completed_at'))

    def test_parallel_pages_publish_only_after_all_pages_validate(self):
        calls=[]
        def remote(keys,endpoint,body):
            page=body['Paging']['PageIndex'];calls.append(page)
            activity={'ProspectActivityId':f'page-{page}','RelatedProspectId':'lead-1','ActivityEvent':200,'ActivityDate':'2026-11-01 00:00:00'}
            return {'RecordCount':3,'Activities':[{'Activity':activity}]}
        with patch.object(live_crm,'PAGE_SIZE',1):
            live_crm.sync_activity_dates(('fake','fake'),remote,live_crm.datetime.now(live_crm.timezone.utc))
        self.assertEqual(sorted(calls),[1,2,3])
        with live_crm.connect()as con:self.assertEqual(con.execute('SELECT COUNT(*) FROM activity_dates').fetchone()[0],3)

    def test_repair_fills_all_selected_ids_and_requires_complete_window(self):
        activities=[{'Activity':{'ProspectActivityId':f'id-{event}','RelatedProspectId':'lead-1','ActivityEvent':event,'ActivityDate':'2026-11-01 03:00:00'}}for event in(200,201,202,207)]
        def remote(keys,endpoint,body):
            if body['Parameter']['FromDate'].startswith('2026-11-01'):
                return {'RecordCount':4,'Activities':activities}
            return {}  # LeadSquared's observed empty-window response.
        self.assertTrue(live_crm.repair_activity_date_coverage(('fake','fake'),remote,live_crm.datetime.now(live_crm.timezone.utc)))
        row=live_crm.query('unique',1,'','','')['rows'][0]
        self.assertEqual(row['ActivityDate'],'2026-11-01T08:30:00')
        with live_crm.connect()as con:
            con.execute('DELETE FROM activity_dates')
        with self.assertRaises(ValueError):
            live_crm.repair_activity_date_coverage(('fake','fake'),lambda *args:{'RecordCount':5,'Activities':activities},live_crm.datetime.now(live_crm.timezone.utc))
        with live_crm.connect()as con:self.assertEqual(con.execute('SELECT COUNT(*)FROM activity_dates').fetchone()[0],0)


if __name__=='__main__':unittest.main()
