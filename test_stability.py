import unittest,tempfile,os
from pathlib import Path
from unittest.mock import patch,Mock
import stability as s
class Tests(unittest.TestCase):
 def test_delivery(self):
  with tempfile.TemporaryDirectory() as d:
   root=Path(d); p=root/'snapshots/stability/outbox.json'; s.save(p,{'messages':{'a':{'kind':'test','body':{},'state':'pending'}},'problems':{}})
   commit=Mock(); post=Mock(return_value=Mock(status_code=200))
   with patch.dict(os.environ,{'TEAMS_WEBHOOK_URL':'https://example.com/hook'}):
    self.assertEqual(s.deliver(root,commit,post)['accepted'],1); s.deliver(root,commit,post)
   self.assertEqual(post.call_count,1); self.assertEqual(commit.call_count,2)
 def test_uncertain(self):
  with tempfile.TemporaryDirectory() as d:
   root=Path(d); p=root/'snapshots/stability/outbox.json'; s.save(p,{'messages':{'a':{'kind':'test','body':{},'state':'pending'}},'problems':{}})
   post=Mock(side_effect=s.requests.Timeout()); commit=Mock()
   with patch.dict(os.environ,{'TEAMS_WEBHOOK_URL':'https://example.com/hook'}):
    self.assertEqual(s.deliver(root,commit,post)['uncertain'],1); s.deliver(root,commit,post)
   self.assertEqual(post.call_count,1)
 def test_health_dedup(self):
  with tempfile.TemporaryDirectory() as d:
   root=Path(d); a=s.prepare(root); b=s.prepare(root); self.assertGreater(a['pending'],0); self.assertEqual(a['pending'],b['pending'])
 def test_claim_failure(self):
  with tempfile.TemporaryDirectory() as d:
   root=Path(d); s.save(root/'snapshots/stability/outbox.json',{'messages':{'a':{'kind':'test','body':{},'state':'pending'}},'problems':{}}); post=Mock()
   with patch.dict(os.environ,{'TEAMS_WEBHOOK_URL':'https://example.com/hook'}):
    with self.assertRaises(RuntimeError): s.deliver(root,Mock(side_effect=RuntimeError()),post)
   post.assert_not_called()
if __name__=='__main__': unittest.main()
