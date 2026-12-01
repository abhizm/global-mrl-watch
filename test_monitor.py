import unittest
from monitor import compare, teams_payload, send_teams
from unittest.mock import patch
class TestCompare(unittest.TestCase):
 def test_revision(self): self.assertEqual(compare({'a':1},{'a':2}),[('a',1,2)])
 def test_add_remove(self): self.assertEqual(compare({'a':1},{'b':2}),[('a',1,None),('b',None,2)])
 def test_same(self): self.assertEqual(compare({'a':1},{'a':1}),[])

class TestTeams(unittest.TestCase):
 def test_card(self):
  card=teams_payload(['test'])['attachments'][0]
  self.assertEqual(card['contentType'],'application/vnd.microsoft.card.adaptive')
  self.assertIn('test',card['content']['body'][2]['text'])
 @patch('monitor.requests.post')
 def test_send(self,post):
  post.return_value.status_code=202
  self.assertTrue(send_teams('https://example.com/hook',['test']))
  post.return_value.status_code=403
  self.assertFalse(send_teams('https://example.com/hook',['test']))
