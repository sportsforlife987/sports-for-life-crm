import csv
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from backend import enrollments
from backend import live_crm


class EnrollmentTests(unittest.TestCase):
    def setUp(self):
        self.folder=tempfile.TemporaryDirectory();self.addCleanup(self.folder.cleanup)
        self.root=Path(self.folder.name)
        replacement=patch.object(live_crm,'DB',self.root/'test.sqlite3');replacement.start();self.addCleanup(replacement.stop)

    def export(self,rows,name='export.csv'):
        path=self.root/name
        with path.open('w',encoding='utf-8-sig',newline='')as stream:
            writer=csv.DictWriter(stream,fieldnames=enrollments.HEADERS[:-1]);writer.writeheader();writer.writerows(rows)
        return path

    def row(self,key='one',**extra):
        return {'Enrollment ID':key,'Player Name':'Student','Sports':'Tennis','Coaching Center Location':'Centre',
                'Paid At':'2026-10-31','Payment Amount':'0',**extra}

    def test_xlsx_upload_closes_file_on_success_and_validation_error(self):
        from openpyxl import Workbook
        from fastapi.testclient import TestClient
        from backend import app
        import gc
        client=TestClient(app.app)
        for valid in (True,False):
            workbook=Workbook();sheet=workbook.active
            sheet.append(enrollments.HEADERS[:-1] if valid else ['Wrong header'])
            if valid: sheet.append([self.row().get(h,'') for h in enrollments.HEADERS[:-1]])
            path=self.root/'upload.xlsx';workbook.save(path);workbook.close()
            # Keep cycles alive to expose leaked XML/ZIP handles on Windows.
            enabled=gc.isenabled();gc.disable()
            try:
                response=client.post('/api/enrollments/import?filename=upload.xlsx',content=path.read_bytes(),headers={'Origin':'http://testserver'})
                self.assertEqual(response.status_code,200 if valid else 400,response.text)
                self.assertIsInstance(response.json(),dict)
            finally:
                if enabled: gc.enable()

    def test_date_sort_before_pagination_and_blanks_last(self):
        rows=[self.row(str(i),**{'Start Date':f'2026-10-{i%28+1:02d}'}) for i in range(115)]
        rows.append(self.row('blank'))
        enrollments.import_file(self.export(rows))
        for direction in ('asc','desc'):
            data=[]
            for page in (1,2): data+=enrollments.query(page=page,sort='Start Date',direction=direction)['rows']
            dates=[r['Start Date'] for r in data[:-1]]
            self.assertEqual(dates,sorted(dates,reverse=direction=='desc'))
            self.assertEqual(data[-1]['Start Date'],'')
        with self.assertRaises(ValueError): enrollments.query(sort='Player Name')

    def test_exports_include_all_filtered_rows_and_safe_text(self):
        import io
        from openpyxl import load_workbook
        from fastapi.testclient import TestClient
        from backend import app
        enrollments.import_file(self.export([self.row(str(i),**{'Player Name':'=SUM(1,2)'}) for i in range(105)]))
        client=TestClient(app.app)
        params={'sport':'Tennis','direction':'asc','sort':'Enrollment Date'}
        response=client.get('/api/enrollments/export',params={**params,'format':'csv'})
        records=list(csv.reader(io.StringIO(response.content.decode('utf-8-sig'))))
        self.assertEqual(len(records),106)
        self.assertTrue(records[1][1].startswith("'="))
        response=client.get('/api/enrollments/export',params={**params,'format':'xlsx'})
        workbook=load_workbook(io.BytesIO(response.content))
        self.assertEqual(workbook['Report'].max_row,106)
        self.assertEqual(workbook['Report']['B2'].data_type,'s')
        self.assertIn('Filters',workbook.sheetnames)
        workbook.close()
        self.assertEqual(client.get('/api/enrollments/export?format=bad').status_code,400)

    def test_report_counts_follow_filters_across_pages(self):
        enrollments.import_file(self.export([self.row(str(i),**{'Sports':'Tennis' if i%2 else 'Cricket','Coaching Center Location':'A' if i%3 else 'B'}) for i in range(105)]))
        for options in ({},{'sport':'Tennis'},{'filters':{'Coaching Center Location':{'values':['B']}}},{'start':'2026-11-01','end':'2026-11-30'}):
            data=enrollments.query(**options)
            for view in ('sports','centres','pivot'):
                self.assertEqual(sum(r['count'] for r in data['reports'][view]),data['total'])
            for sport in data['reports']['pivot']:
                self.assertEqual(sum(r['count'] for r in sport['centres']),sport['count'])
        self.assertEqual(enrollments.query()['total'],105)

    def test_csv_repeat_update_and_no_deletion(self):
        path=self.export([self.row(),self.row('two')])
        self.assertEqual(enrollments.import_file(path)['added'],2)
        self.assertTrue(enrollments.import_file(path)['already_imported'])
        self.export([self.row(**{'Payment Amount':'2500.50'})])
        self.assertEqual(enrollments.import_file(path)['updated'],1)
        data=enrollments.query();self.assertEqual(data['total'],2)
        self.assertEqual(next(r for r in data['rows']if r['Enrollment ID']=='one')['Payment Amount'],2500.5)
        self.assertEqual(next(r for r in data['rows']if r['Enrollment ID']=='two')['Payment Amount'],0)

    def test_manual_all_sports_edit_and_dynamic_choices(self):
        result=enrollments.save_manual({'Player Name':'New student','Sports':'Pickleball','Coaching Center Location':'New centre','Enrollment Date':'2026-10-02'})
        data=enrollments.query();self.assertEqual(data['without_id'],1);self.assertIn('Pickleball',data['sports'])
        enrollments.save_manual({'Sports':'Swimming','Player Name':'Changed student'},result['key'])
        data=enrollments.query(sport='Swimming');self.assertEqual(data['total'],1);self.assertEqual(data['rows'][0]['Enrollment ID'],'')

    def test_bad_file_rolls_back_and_does_not_invent_ids(self):
        path=self.export([self.row(),self.row('')])
        with self.assertRaises(ValueError):enrollments.import_file(path)
        self.assertEqual(enrollments.query()['total'],0)

    def test_duplicate_ids_rejected(self):
        with self.assertRaises(ValueError):enrollments.import_file(self.export([self.row(),self.row()]))

    def test_column_values_dates_and_pagination(self):
        path=self.export([self.row(str(i),Sports='Tennis'if i<103 else'Badminton')for i in range(106)])
        enrollments.import_file(path)
        filters={'Sports':{'values':['Tennis']},'Paid At':{'from':'2026-10-31','through':'2026-10-31'}}
        data=enrollments.query(filters=filters,page=2)
        self.assertEqual((data['total'],len(data['rows'])),(103,3))
        choices=enrollments.query(filters=filters,column='Sports');self.assertEqual(choices['values'],['Badminton','Tennis'])
        self.assertEqual(enrollments.query(filters={'Sports':{'values':[]}})['total'],0)
        self.assertEqual(enrollments.query(filters={'Paid At':{'through':'2026-10-30'}})['total'],0)

    def test_october_baseline_keeps_blank_id_and_preserves_manual_edit(self):
        path=self.root/'baseline.xlsx';path.write_bytes(b'first')
        values=[self.row(''),self.row('identified')]
        def source(*args):
            yield enrollments.HEADERS,False
            for row in values:yield[row.get(h,'')for h in enrollments.HEADERS],False
        with patch.object(enrollments.crm_store,'workbook_rows',source):
            self.assertEqual(enrollments.import_workbook(path)['rows'],2)
            manual=next(r for r in enrollments.query()['rows']if r['_manual'])
            enrollments.save_manual({'Player Name':'Edited'},manual['_key'])
            path.write_bytes(b'second')
            result=enrollments.import_workbook(path)
            self.assertEqual(result['manual_preserved'],1)
        self.assertEqual(next(r for r in enrollments.query()['rows']if r['_manual'])['Player Name'],'Edited')

    def test_export_record_cannot_be_changed_via_manual_editor(self):
        enrollments.import_file(self.export([self.row()]))
        with self.assertRaises(ValueError):enrollments.save_manual({'Player Name':'Override'},'enrollment:one')

    def test_invalid_dates_and_amounts(self):
        with self.assertRaises(ValueError):enrollments.import_file(self.export([self.row(**{'Paid At':'invalid'})]))
        with self.assertRaises(ValueError):enrollments.import_file(self.export([self.row(**{'Payment Amount':'NaN'})]))
        with self.assertRaises(ValueError):enrollments.query(filters={'Paid At':{'from':12}})

    def test_unavailable_optional_date_is_preserved_and_excluded_from_date_filter(self):
        enrollments.import_file(self.export([self.row(DOB='NA')]))
        self.assertEqual(enrollments.query()['rows'][0]['DOB'],'NA')
        self.assertEqual(enrollments.query(filters={'DOB':{'from':'2000-01-01'}})['total'],0)

    def test_http_upload_manual_and_header_filter(self):
        from fastapi.testclient import TestClient
        from backend import app
        client=TestClient(app.app);headers={'Origin':'http://testserver','Content-Type':'application/octet-stream'}
        path=self.export([self.row()])
        response=client.post('/api/enrollments/import?filename=metabase.csv',content=path.read_bytes(),headers=headers)
        self.assertEqual(response.status_code,200);self.assertEqual(response.json()['added'],1)
        self.assertTrue(client.post('/api/enrollments/import?filename=metabase.csv',content=path.read_bytes(),headers=headers).json()['already_imported'])
        value={'Player Name':'Manual student','Sports':'New sport','Coaching Center Location':'New centre','Enrollment Date':'2026-10-05'}
        self.assertEqual(client.post('/api/enrollments/manual',json=value,headers={'Origin':'http://testserver'}).status_code,200)
        choices=client.get('/api/enrollments/filter-options',params={'column':'Sports'}).json()['values']
        self.assertIn('New sport',choices)
        self.assertEqual(client.get('/api/enrollments',params={'filters':'{"Sports":{"values":["New sport"]}}'}).json()['total'],1)
        self.assertEqual(client.post('/api/enrollments/import?filename=bad.xlsx',content=b'bad',headers=headers).status_code,400)


if __name__=='__main__':unittest.main()
