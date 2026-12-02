import unittest,tempfile,csv,gzip,json
from pathlib import Path
from openpyxl import load_workbook
from mrl_excel import run,official,rice,FIELDS
class TestExcel(unittest.TestCase):
    def test_urls(self):
        self.assertTrue(official('https://fao.org/a')); self.assertFalse(official('https://fao.org.evil.test/a'))
    def test_rice(self):
        self.assertTrue(rice({'commodity':'Rice bran'})); self.assertFalse(rice({'commodity':'Licorice'}))
    def test_integration(self):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t); out=root/'docs/data'; out.mkdir(parents=True)
            def write(name,fields,records):
                op=gzip.open if name.endswith('.gz') else open
                with op(out/name,'wt',encoding='utf-8',newline='') as f:
                    w=csv.DictWriter(f,fieldnames=fields); w.writeheader(); w.writerows(records)
            counts=dict(EU=1,FSSAI=1,Codex=1)
            for a in counts:
                r=dict.fromkeys(FIELDS,''); r.update(authority=a,pesticide='=1+1',commodity='Rice',mrl='0.1',scope='historical' if a=='EU' else 'observed',source='https://fao.org/a')
                write(f'unified_{a.lower()}.csv.gz',FIELDS,[r])
            u=dict(status='Research export; no legal equivalence established',counts=counts,source_status={a:'Unconfirmed' for a in counts},checked_at='test',name_match_groups=0,history_rows=0,review_rows=0)
            m=dict(status='Research mapping only; no legal equivalence or alerts',source_counts=counts,pairs=0)
            for name,v in [('unified_status',u),('mapping_status',m)]: (out/(name+'.json')).write_text(json.dumps(v))
            for name in ['mapping_review','unified_comparison','unified_history','unified_review','fssai_approval_template','codex_approval_template']: write(name+'.csv',['review_status'],[])
            result=run(root); self.assertEqual(result['total'],3); self.assertEqual(result['rice_rows'],3)
            p=out/'Global_MRL_Master.xlsx'; old=p.read_bytes(); wb=load_workbook(p,read_only=True); row=list(wb['Master MRL Database'].iter_rows())[1]; self.assertEqual(row[2].data_type,'s'); self.assertEqual(row[6].value,0.1); wb.close()
            (out/'unified_eu.csv.gz').unlink()
            with self.assertRaises(FileNotFoundError): run(root)
            self.assertEqual(p.read_bytes(),old)
if __name__=='__main__': unittest.main()
