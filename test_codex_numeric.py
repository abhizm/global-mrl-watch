import unittest
from codex_numeric import *
from copy import deepcopy
from tempfile import TemporaryDirectory
from unittest.mock import patch
URL=BASE+'/pesticide-details?pestId=test'
HTML='''<h1>177 - Abamectin</h1><table><tr><th></th><th>Commodities</th><th>MRL</th><th>Year</th><th>Symbols</th><th>Notes</th></tr><tr><td></td><td><a href="https://codex.fao.org/commodity?commodityId=rice">Rice, husked</a></td><td>0.002 mg/Kg</td><td>2016</td><td></td><td></td></tr></table><p>Residue definition: Avermectin B1a.</p>'''
class TestCodex(unittest.TestCase):
 def test_index(self): self.assertEqual(index(f'<a href="{URL}">Abamectin (177)</a>')['177'][0],'Abamectin')
 def test_parse(self): self.assertEqual(parse_detail(HTML,'177','Abamectin',URL)[0]['mrl'],'0.002')
 def test_blank(self): self.assertEqual(parse_detail(HTML.replace('0.002 mg/Kg',''),'177','Abamectin',URL)[0]['mrl'],'')
 def test_invalid(self):
  with self.assertRaises(ValueError): parse_detail(HTML.replace('mg/Kg','ppm'),'177','Abamectin',URL)
 def test_compare(self):
  r=parse_detail(HTML,'177','Abamectin',URL); n=deepcopy(r); n[0]['mrl']='0.001'; c=compare(groups(r),groups(n))[0]; self.assertEqual(c['classification'],'Stricter'); self.assertFalse(c['alert_eligible']); self.assertEqual(compare(groups(n),groups(r))[0]['classification'],'Relaxed'); self.assertEqual(compare(groups(r),{})[0]['classification'],'Missing candidate'); self.assertEqual(compare({},groups(r))[0]['classification'],'New candidate')
 def test_coverage(self):
  with self.assertRaises(ValueError): validate([], {})
 def test_failure_retains(self):
  with TemporaryDirectory() as d:
   root=Path(d); p=root/'snapshots/codex_numeric/reference.json'; old={'x':[]}; save(p,{'records':old,'sha256':digest(old)}); before=p.read_bytes()
   with patch('requests.Session.get',side_effect=requests.ConnectionError('offline')): status=run(root)
   self.assertEqual(p.read_bytes(),before); self.assertIsNone(status['candidate_changes'])
class TestQuality(unittest.TestCase):
 def test_duplicate_year(self):
  r=parse_detail(HTML,'177','Abamectin',URL)[0]; n=dict(r,year='2022'); v,d,b,c=quality([r,n]); self.assertEqual(len(v),1); self.assertEqual(len(d),2); self.assertFalse(c); self.assertEqual(compare(groups([r]),groups([r,n]))[0]['classification'],'Adoption year changed')
 def test_conflict(self):
  r=parse_detail(HTML,'177','Abamectin',URL)[0]; self.assertEqual(len(quality([r,dict(r,mrl='2')])[3]),2)
 def test_blank_quality(self):
  r=parse_detail(HTML,'177','Abamectin',URL)[0]; self.assertEqual(len(quality([dict(r,mrl='')])[2]),1)
 def test_emrl(self):
  r=parse_detail(HTML,'177','Abamectin',URL)[0]; self.assertEqual(quality([dict(r,symbols='(fat) E')])[0][0]['limit_type'],'EMRL')
 def test_history(self):
  r=parse_detail(HTML,'177','Abamectin',URL)[0]; changes=compare(groups([r]),groups([dict(r,mrl='0.001')]))
  with TemporaryDirectory() as d:
   p=Path(d); publish_quality(p/'out',p/'hist',[r],changes,'first'); q=publish_quality(p/'out',p/'hist',[r],changes,'second'); self.assertEqual(q['historical_changes'],1)
class TestVerification(unittest.TestCase):
 def test_pending_and_release(self):
  r=parse_detail(HTML,'177','Abamectin',URL)[0]; g=groups([r]); now='2026-12-02T00:00:00+00:00'
  with TemporaryDirectory() as d:
   root=Path(d); out=root/'docs/data'; inp=root/'inputs'; inp.mkdir()
   regulatory_review(root,[r],g,None,[],now)
   q=json.loads((out/'codex_verification_status.json').read_text()); self.assertEqual(q['approved_keys'],0)
   with (out/'codex_approval_template.csv').open(encoding='utf-8-sig') as f: a=list(csv.DictReader(f))
   a[0].update(decision='Approve',reviewer_id='test',review_date='2026-12-01',official_reference=BASE,review_note='Synthetic evidence')
   write_csv(inp/'codex_approvals.csv',a,list(a[0])); regulatory_review(root,[r],g,None,[],now)
   q=json.loads((out/'codex_verification_status.json').read_text()); self.assertEqual(q['approved_keys'],1)
   save(inp/'codex_release.json',dict(observed_sha256=q['observed_sha256'],approved_sha256=q['approved_sha256'],previous_verified_sha256=None,reviewer_id='test',review_note='Synthetic release',review_date='2026-12-01'))
   regulatory_review(root,[r],g,None,[],now); q=json.loads((out/'codex_verification_status.json').read_text()); self.assertTrue(q['release_applied']); self.assertEqual(q['protected_keys'],1)
   a[0]['official_reference']='https://example.com/fake'; write_csv(inp/'codex_approvals.csv',a,list(a[0])); regulatory_review(root,[r],g,None,[],now); q=json.loads((out/'codex_verification_status.json').read_text()); self.assertEqual(q['approved_keys'],0); self.assertTrue(q['approval_errors']); self.assertEqual(q['protected_keys'],1)
if __name__=='__main__': unittest.main()
