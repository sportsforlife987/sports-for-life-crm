import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from backend import live_crm
from backend import sports_centres


class CentreReferenceTests(unittest.TestCase):
    def test_id_assignment_is_authoritative_and_blank_zero_stay_distinct(self):
        refs={'51894':'Nahar Powai','2':'','3':'0'}
        aliases={'online':'0','a':'Centre A'}
        self.assertEqual(sports_centres.resolve('51894','',refs,aliases),('Nahar Powai','reference_lead'))
        self.assertEqual(sports_centres.resolve('2','a',refs,aliases),('Centre not recorded','reference_lead'))
        self.assertEqual(sports_centres.resolve('3','a',refs,aliases),('0','reference_lead'))
        self.assertEqual(sports_centres.resolve('new','ONLINE',refs,aliases),('0','reference_alias'))
        self.assertEqual(sports_centres.resolve('new','unknown',refs,aliases),('Unmapped centre','unmapped'))

    def test_import_keeps_first_alias_last_id_and_rejects_ambiguous_inference(self):
        with tempfile.TemporaryDirectory() as directory:
            reference=Path(directory)/'reference.xlsx';reference.write_bytes(b'reference fixture')
            def rows(path,sheet):
                if sheet=='Location mapping':
                    yield ['a','Centre A'],False
                    yield ['A','Conflicting centre'],False
                else:
                    yield ['Lead Number','Location','Location (Mapped)'],False
                    yield [1,'a','Centre A'],False
                    yield [1,'a','Centre B'],False
                    yield [2,'new alias','Centre C'],False
                    yield [3,'ambiguous','Centre A'],False
                    yield [4,'ambiguous','Centre B'],False
                    yield [5,'Online',0],False
            with patch.object(live_crm,'DB',Path(directory)/'live.sqlite3'), patch.object(sports_centres.crm_store,'workbook_rows',rows):
                manifest=sports_centres.install(reference)
                with live_crm.connect() as con:
                    aliases=dict(con.execute('SELECT source,target FROM sports_locations'))
                    refs=dict(con.execute('SELECT lead_key,centre FROM sports_reference_centres'))
                self.assertEqual(aliases['a'],'Centre A')
                self.assertEqual(refs['1'],'Centre B')
                self.assertEqual(aliases['new alias'],'Centre C')
                self.assertEqual(aliases['online'],'0')
                self.assertNotIn('ambiguous',aliases)
                self.assertEqual(len(manifest['alias_conflicts']),1)
                self.assertEqual(len(manifest['lead_conflicts']),1)


if __name__=='__main__':unittest.main()
