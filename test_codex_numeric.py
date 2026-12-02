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
if __name__=='__main__': unittest.main()
