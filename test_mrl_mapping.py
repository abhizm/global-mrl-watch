import unittest
from mrl_mapping import *
from unified_mrl import record
class MappingTests(unittest.TestCase):
    def setUp(self):
        self.a=record('EU','1','Test','Rice',mrl='0.5',unit='mg/kg',residue_definition='Test',limit_type='MRL',scope='applicable')
        self.b=dict(self.a,authority='Codex',mrl='0.1',scope='observed')
    def test_cas(self): self.assertTrue(cas_valid('50-00-0')); self.assertFalse(cas_valid('50-00-1'))
    def test_alias(self): self.assertEqual(canonical('Chlorpyriphos',ALIASES),'chlorpyrifos')
    def test_pending(self): self.assertEqual(pair(self.a,self.b,'test','rice',{}, {})['numerical_difference'],'')
    def test_approval(self):
        r=pair(self.a,self.b,'test','rice',{},{}); ledger={r['mapping_id']:dict(decision='Approved',evidence_sha256=r['evidence_sha256'])}
        self.assertEqual(pair(self.a,self.b,'test','rice',{},ledger)['numerical_difference'],'-0.4')
        self.b['mrl']='0.2'; self.assertEqual(pair(self.a,self.b,'test','rice',{},ledger)['review_status'],'Pending')
    def test_unit(self):
        self.b['unit']='mg CS2/kg'; self.assertIn('unit',pair(self.a,self.b,'test','rice',{}, {})['blockers'])
    def test_emrl(self):
        self.b['limit_type']='EMRL'; self.assertIn('limit_type',pair(self.a,self.b,'test','rice',{}, {})['blockers'])
if __name__=='__main__': unittest.main()
