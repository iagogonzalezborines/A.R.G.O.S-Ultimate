"""Context reduction preserves canonical identities, errors, source URLs and explicit reads."""
import importlib.util,json,unittest
from pathlib import Path
P=Path(__file__).resolve().parents[1]/'experiments/hermes-pilot'
spec=importlib.util.spec_from_file_location('pilot_receipts',P/'checks/receipts.py');m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)
class ContextReceiptsTests(unittest.TestCase):
 def test_mutation_receipt_omits_brief_and_repeated_evidence_but_keeps_state(self):
  value={'id':'t_1','project_id':'p_1','revision':'r1','status':'running','current_run_id':7,'body':'x'*10000,'comments':['x'*4000]*10,'events':[{}]*20,'controller_evidence':[],'runs':[{'id':7,'status':'running','metadata':{'command':'x'*8000}}],'admission':{'state':'waiting_capacity'}}
  after=m.compact('projects',{'action':'dispatch'},value)
  self.assertLess(len(json.dumps(after)),len(json.dumps(value))*.05)
  for key in ('id','project_id','revision','status','current_run_id','admission'):self.assertEqual(after[key],value[key])
  self.assertEqual(m.compact('projects',{'action':'task'},value),value);self.assertIn('body',value)
 def test_inspection_and_source_detail_urls_are_unchanged(self):
  value={'ok':True,'visual':{'panels':[{'text':'untrusted full report'}]},'windows':[{'id':'a','kind':'sources','text':'full'}]}
  self.assertEqual(m.compact('workspace',{'action':'inspect'},value),value)
  receipt=m.compact('workspace',{'action':'move'},value);self.assertNotIn('panels',receipt['visual']);self.assertEqual(receipt['windows'],[{'id':'a','kind':'sources'}])
  url='https://example.org/listings/vehicle-783?variant=TSI'
  source={'ok':True,'sources':[{'title':'Exact listing','url':url}],'page_load_verified':False}
  self.assertEqual(m.compact('workspace',{'action':'research_sources'},source),source)
  self.assertEqual(m.compact('projects',{'action':'dispatch'},{'error':'Scope revoked'}),{'error':'Scope revoked'})
if __name__=='__main__':unittest.main()
