import unittest
from rice_scope import rice_category
class RiceTests(unittest.TestCase):
 def test_exclusions(self):
  for s in ['Milled food grains except rice','Cereals excluding rice','Wild rice','Rice beans','Wheat']:
   self.assertEqual(rice_category(s),'',s)
 def test_forms(self):
  self.assertEqual(rice_category('Rice'),'Rice')
  self.assertEqual(rice_category('Rice bran, processed'),'Derived / specific form')
  self.assertEqual(rice_category('Rice and wheat'),'Other rice mention — review')
