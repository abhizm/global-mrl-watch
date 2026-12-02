import unittest
from unittest.mock import patch, Mock
from tempfile import TemporaryDirectory
from codex_teams import *
class TeamsTests(unittest.TestCase):
 def test_card(self):
  s=json.dumps(card()); self.assertIn('TEST ONLY',s); self.assertIn('-80.00%',s)
 def test_retry(self):
  with patch('requests.post',side_effect=[Mock(status_code=429,headers={}),Mock(status_code=202)]),patch('time.sleep'):
   self.assertEqual(post('https://example.com',card()),'accepted')
 def test_uncertain(self):
  with patch('requests.post',side_effect=requests.Timeout) as p:
   self.assertEqual(post('https://example.com',card()),'uncertain'); self.assertEqual(p.call_count,1)
 def test_disabled(self):
  with TemporaryDirectory() as d,patch.dict(os.environ,{'TEAMS_WEBHOOK_URL':'https://example.com','CODEX_TEAMS_ENABLED':'false','CODEX_TEAMS_TEST':'false'}),patch('requests.post') as p:
   self.assertEqual(run(Path(d))['status'],'Regulatory delivery disabled'); p.assert_not_called()
 def test_test_mode(self):
  with TemporaryDirectory() as d,patch.dict(os.environ,{'TEAMS_WEBHOOK_URL':'https://example.com','CODEX_TEAMS_TEST':'true'}),patch('requests.post',return_value=Mock(status_code=202)):
   self.assertEqual(run(Path(d))['test_result'],'accepted')
 def test_approved_and_dedup(self):
  a=dict(pesticide='Example',commodity='Rice',mrl='0.5',unit='mg/kg',symbols='',notes='',residue_definition='Example'); b=dict(a,mrl='0.1'); k='1|2'; old={k:[a]}; new={k:[b]}; e=digest(['change',k,[a],[b]]); rid=digest(['change',k,e]); item=dict(kind='change',key=k,previous=[a],revised=[b],classification='Stricter',impact='Review LOQ',approval_status='Approved',alert_eligible=True,review_id=rid,evidence_sha256=e,attestation=dict(decision='Approve',review_id=rid,evidence_sha256=e,official_reference='https://codex.fao.org/example',reviewer_id='test',review_note='synthetic'))
  with TemporaryDirectory() as d,patch.dict(os.environ,{'TEAMS_WEBHOOK_URL':'https://example.com','CODEX_TEAMS_TEST':'false','CODEX_TEAMS_ENABLED':'true'}),patch('requests.post',return_value=Mock(status_code=202)) as p:
   root=Path(d); out=root/'docs/data'; h=root/'snapshots/codex_numeric'; t=now(); sha=digest(new); prev=digest(old)
   save(out/'codex_verification_status.json',dict(checked_at=t,approval_errors=[],release_error='',orphan_decisions=[],eligible=1,observed_sha256=sha,protected_sha256=prev)); save(out/'codex_numeric_status.json',dict(checked_at=t,status='Compared; review required',snapshot_sha256=sha)); save(out/'codex_eligible_alerts.json',[item]); save(h/(sha+'.json'),dict(records=new)); save(h/'verified_reference.json',dict(records=old,sha256=prev))
   self.assertEqual(run(root)['accepted'],1); self.assertEqual(run(root)['skipped'],1); self.assertEqual(p.call_count,1)
   item['attestation']['official_reference']='https://example.com/fake'; save(out/'codex_eligible_alerts.json',[item]); self.assertEqual(run(root)['status'],'Blocked')
if __name__=='__main__': unittest.main()
