import tempfile
import threading
import unittest
from pathlib import Path
from datetime import datetime, timezone
from unittest.mock import patch
from backend import crm_enrichment as enrichment
from backend import crm_store
from backend import live_crm
from backend import sports_flow


class EnrichmentTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        replacement = patch.object(live_crm, 'DB', Path(directory.name)/'test.sqlite3')
        replacement.start();self.addCleanup(replacement.stop)
        live_crm.initialize();live_crm.STOP.clear()
        self.started = datetime(2026,11,12,tzinfo=timezone.utc)
        self.sources = [dict(ProspectAutoId=str(n),ProspectID='lead-'+str(n),CreatedOn='2026-10-01 01:00:00',ModifiedOn='2026-11-10 01:00:00',mx_Location='Centre A')for n in (1,2)]
        with live_crm.connect() as con:
            batch=con.execute("INSERT INTO batches(name,rows) VALUES('Initial',0)").lastrowid
        live_crm.ingest(self.sources,batch)

    def rows(self):
        return {str(r['Lead Number']):r for r in live_crm.query('unique',1,'','','')['rows']}

    def test_complete_snapshot_counts_zero_latest_status_and_activity_outcomes(self):
        with live_crm.connect() as con:
            con.execute("INSERT INTO phone_latest VALUES('lead-1','2026|call-id',?)", ('{"Lead Outcome":"Not Connected"}',))
        tasks=[('t1','lead-1','Phone Call',1),('t2','lead-1','Lead Phone Call Follow Up',0),('t3','lead-1','Lead Phone Call Follow Up',1),('standalone','','Phone Call',0)]
        opportunities=[('o1','lead-1','2026-01-01|2026-11-11|o1','Lost'),('o2','lead-1','2026-10-01|2026-10-01|o2','Won')]
        enrichment.publish(live_crm,tasks,opportunities,self.started)
        rows=self.rows()
        self.assertEqual((rows['1']['Phone Call Count'],rows['1']['Lead Phone Follow UpTask Count'],rows['1']['Counter']),(1,2,3))
        self.assertEqual(rows['1']['Status8'],'Won')
        self.assertEqual(rows['1']['Lead Outcome'],'Not Connected')
        self.assertEqual(rows['1']['Location9'],'Centre A')
        self.assertEqual(rows['2']['Counter'],0)
        self.assertEqual(rows['2']['Status8'],'')
        filters={'Counter':{'values':['3.0']}}
        self.assertEqual(live_crm.query('unique',1,'','','',filters=filters)['total'],1)
        pivot=sports_flow.pivot('calls',source='api')
        self.assertEqual(pivot['summary']['connected'],0)
        # Full snapshots reconcile removed tasks; old raw history is retained.
        old=live_crm.summary()['master_rows']
        enrichment.publish(live_crm,[],opportunities,self.started)
        self.assertEqual(self.rows()['1']['Counter'],0)
        self.assertGreater(live_crm.summary()['master_rows'],old)

    def test_no_zero_for_unscanned_new_lead_and_unknown_before_backfill(self):
        self.assertEqual(self.rows()['1']['Counter'],'')
        enrichment.publish(live_crm,[],[],self.started)
        new=dict(self.sources[0],ProspectAutoId='3',ProspectID='lead-3',CreatedOn='2026-11-13 00:00:00')
        with live_crm.connect() as con:
            batch=con.execute("INSERT INTO batches(name,rows) VALUES('New lead',0)").lastrowid
        live_crm.ingest([new],batch)
        self.assertEqual(self.rows()['3']['Counter'],'')

    def test_incomplete_or_duplicate_pagination_rejected(self):
        for responses in ([{'RecordCount':2,'List':[{'id':'a'}]},{'RecordCount':2,'List':[]}],
                          [{'RecordCount':2,'List':[{'id':'a'}]},{'RecordCount':2,'List':[{'id':'a'}]}]):
            replies=iter(responses)
            with self.assertRaises(ValueError):
                enrichment.fetch_pages(None,lambda *args:next(replies),lambda offset:('read',{}),lambda r:(r['id'],),threading.Event(),lambda message:None,'tasks')
        self.assertIsNone(live_crm.metadata_value('enrichment_completed_at'))
        self.assertEqual(self.rows()['1']['Counter'],'')

    def test_wrong_type_or_association_and_pause_rejected(self):
        self.assertEqual(enrichment.task_record({'TaskType':{'Id':'expected'},'UserTaskId':'standalone','RelatedEntity':0,'StatusCode':0},'expected'),('standalone','',0))
        with self.assertRaises(ValueError):enrichment.task_record({'TaskType':{'Id':'wrong'}},'expected')
        with self.assertRaises(ValueError):enrichment.task_record({'TaskType':{'Id':'expected'},'UserTaskId':'t','RelatedEntityId':'lead-1','RelatedEntity':5,'StatusCode':1},'expected')
        stop=threading.Event();stop.set()
        self.assertIsNone(enrichment.fetch_pages(None,lambda *args:self.fail('paused request'),lambda offset:('read',{}),lambda r:r,stop,lambda message:None,'tasks'))

    def test_atomic_publish_failure_keeps_previous_counts(self):
        enrichment.publish(live_crm,[('t1','lead-1','Phone Call',1)],[],self.started)
        with patch.object(live_crm,'ingest',side_effect=ValueError('projection failed')):
            with self.assertRaises(ValueError):enrichment.publish(live_crm,[],[],self.started)
        with live_crm.connect() as con:self.assertEqual(con.execute('SELECT phone FROM task_counts WHERE prospect_id=?',('lead-1',)).fetchone()[0],1)
        self.assertEqual(self.rows()['1']['Counter'],1)
