"""Speech transformations preserve numeric values and distinguish nonnumeric identities."""
import importlib.util,unittest
from pathlib import Path
p=Path(__file__).resolve().parents[1]/'experiments/hermes-pilot/ui-workbench/runtime/speech_text.py'
spec=importlib.util.spec_from_file_location('speech_text_test',p);m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)
class SpeechTextTests(unittest.TestCase):
 def test_english_prices_decimals_percent_times_and_versions(self):
  pairs={'€1,234.50':'one thousand two hundred thirty four euros and fifty cents','20,000 euros':'twenty thousand euros','3.05%':'three point zero five percent','-0.5':'minus zero point five','version 1.2.3':'version one dot two dot three','19:05':'nineteen oh five','0017':'zero zero one seven'}
  for value,expected in pairs.items():
   with self.subTest(value=value):self.assertEqual(m.normalize(value,'en'),expected)
 def test_spanish_prices_and_values(self):
  pairs={'1.234,50 euros':'mil doscientos treinta y cuatro euros con cincuenta céntimos','€1,05':'un euro con cinco céntimos','3,05 %':'tres coma cero cinco por ciento','-0,5':'menos cero coma cinco','versión 1.2.3':'versión uno punto dos punto tres','19:05':'diecinueve y cinco'}
  for value,expected in pairs.items():
   with self.subTest(value=value):self.assertEqual(m.normalize(value,'es'),expected)
 def test_ids_dates_and_malformed_sequences_are_not_misread_as_prices(self):
  for value in ('DP-2','t_09de7aa9','abc123','192.168.1.1','1.2.3','2026-99-99'):
   with self.subTest(value=value):self.assertEqual(m.normalize(value),value)
  self.assertEqual(m.normalize('2026-11-10','es'),'diez de noviembre de dos mil veintiséis')
  self.assertEqual(m.normalize('Value 20.'),'Value twenty.')
  self.assertEqual(m.normalize('€1.234,50','en'),'one thousand two hundred thirty four euros and fifty cents')
  self.assertEqual(m.normalize('€1,234.50','es'),'mil doscientos treinta y cuatro euros con cincuenta céntimos')
  self.assertEqual(m.normalize('9'*5000),'9'*5000)
 def test_generation_bounds_are_text_dependent_without_penalty_changes(self):
  self.assertEqual(m.duration_limit('Hello.'),6)
  self.assertGreater(m.duration_limit('word '*30),20);self.assertLessEqual(m.duration_limit('word '*1000),180)
if __name__=='__main__':unittest.main()
