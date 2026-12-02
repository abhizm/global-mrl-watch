import unittest, tempfile, gzip, json, csv
from pathlib import Path
from unified_mrl import norm, number, safe, comparison, impact, run
from openpyxl import load_workbook
class TestUnified(unittest.TestCase):
    def test_normalization(self): self.assertEqual(norm('  RICE  '),'rice')
    def test_numeric(self):
        for v in ('','NaN','Infinity','-1','1 | 2'): self.assertIsNone(number(v))
    def test_formula(self): self.assertEqual(safe('=1+1'),"'=1+1")
    def test_match(self):
        x=list(comparison({('a','rice'):{'EU':{('1','mg/kg')},'Codex':{('2','mg/kg')}}})); self.assertIn('Name match only',x[0]['status'])
    def test_missing(self): self.assertIn('do not remove',impact('Missing candidate'))
    def test_integration(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d); out=root/'docs/data'; out.mkdir(parents=True); s=root/'snapshots'; s.mkdir()
            v=dict(pesticide_residue_name='A',product_name='Rice',mrl='1',application_date='',regulation_number='',regulation_url='')
            with gzip.open(s/'EU_numeric_v114_api.json.gz','wt') as f: json.dump({'k':dict(variants=[v],unit='mg/kg',scope='applicable',source='official')},f)
            def put(name,r):
                with (out/name).open('w',newline='') as f: w=csv.DictWriter(f,fieldnames=list(r)); w.writeheader(); w.writerow(r)
            put('fssai_compendium_candidates.csv',dict(pesticide='A',commodity='Rice',mrl='2',unit='mg/kg',qualifier='',reference='',source='official'))
            put('codex_numeric_current.csv',dict(pesticide='A',commodity='Rice',mrl='3',unit='mg/kg',symbols='E',residue_definition='A',year='2022',source='official',pesticide_id='1',commodity_id='2'))
            status=run(root); self.assertEqual(status['counts'],{'EU':1,'FSSAI':1,'Codex':1}); self.assertEqual(status['name_match_groups'],1); self.assertEqual(status['alerts_sent'],0)
            wb=load_workbook(out/'unified_mrl.xlsx',read_only=True); self.assertIn('Verification queue',wb.sheetnames); wb.close()
            (out/'codex_numeric_current.csv').unlink(); self.assertIn('Codex',run(root)['errors']); self.assertTrue((out/'unified_mrl.xlsx').exists())
if __name__=='__main__': unittest.main()
