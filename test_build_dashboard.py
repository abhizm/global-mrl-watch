import unittest,tempfile,csv,gzip,json
from pathlib import Path
from build_dashboard import build,FIELDS,bucket,norm
class TestDashboard(unittest.TestCase):
 def test_index_and_failure(self):
  with tempfile.TemporaryDirectory() as tmp:
   root=Path(tmp); d=root/'docs/data'; d.mkdir(parents=True); counts=dict(EU=1,FSSAI=1,Codex=1)
   for name,obj in [('unified_status',dict(status='Research export; no legal equivalence established',counts=counts)),('excel_status',dict(status='Research workbook generated; no legal approval or alerts',counts=counts)),('mapping_status',dict(source_counts=counts))]: (d/(name+'.json')).write_text(json.dumps(obj))
   for a in counts:
    with gzip.open(d/f'unified_{a.lower()}.csv.gz','wt',encoding='utf-8') as f:
     w=csv.DictWriter(f,fieldnames=FIELDS);w.writeheader();w.writerow(dict(authority=a,pesticide='Test',commodity='Rice',mrl='0.1'))
   for n in ('mapping_review','unified_history','unified_review'): (d/(n+'.csv')).write_text('id\n1\n')
   self.assertEqual(build(root),counts); p=d/'web_index'; self.assertEqual(json.loads((p/'commodity.json').read_text()),['rice']); self.assertEqual(len((p/f'commodity-{bucket(norm("Rice"))}.jsonl').read_text().splitlines()),3)
   old=(p/'manifest.json').read_bytes(); (d/'unified_eu.csv.gz').unlink()
   with self.assertRaises(FileNotFoundError): build(root)
   self.assertEqual((p/'manifest.json').read_bytes(),old)
if __name__=='__main__': unittest.main()
