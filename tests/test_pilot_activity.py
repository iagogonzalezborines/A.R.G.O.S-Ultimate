"""Public activity projections must follow evidence, not claim task authority."""
import importlib.util
from pathlib import Path
from types import SimpleNamespace
import unittest
P=Path(__file__).resolve().parents[1]/'experiments/hermes-pilot/ui-workbench/runtime/activity.py'
spec=importlib.util.spec_from_file_location('argos_activity_test',P);m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)
class ActivityTests(unittest.TestCase):
 def setUp(self):
  self.events=[];self.a=m.Activity(self.events.append,SimpleNamespace(enabled=False));self.addCleanup(self.a.close)
 def test_idle_and_queued_input_do_not_claim_reasoning(self):
  self.a.consume({'type':'voice.state','phase':'standby','ready':True})
  self.assertEqual(self.a.snapshot()['items'],[])
  self.a.consume({'type':'voice.accepted','id':'one'})
  self.assertEqual(self.a.rows['request-one']['state'],'queued')
  self.a.consume({'type':'voice.model_started','id':'one'})
  self.assertEqual(self.a.rows['request-one']['source'],'native Hermes / Codex App Server')
  self.a.consume({'type':'voice.answer','text':'Public answer'})
  self.assertEqual(self.a.rows['request-one']['source'],'native Hermes / Codex App Server')
  self.assertEqual(self.a.rows['request-one']['state'],'completed')
  self.a.consume({'type':'voice.interrupted'})
  self.assertEqual(self.a.rows['request-one']['state'],'cancelled')
 def test_queued_requests_and_suppressed_audio_results_keep_independent_identities(self):
  for ident in ['one','two']:self.a.consume({'type':'voice.request','id':ident,'state':'queued','channel':'text'})
  self.a.consume({'type':'voice.accepted','id':'one'});self.a.consume({'type':'voice.model_started','id':'one'})
  self.a.consume({'type':'voice.speech_interrupted','id':'one'})
  self.assertEqual(self.a.rows['request-one']['state'],'running')
  self.a.consume({'type':'voice.result','id':'one','text':'The requested result.','ok':True,'spoken':False})
  self.a.consume({'type':'voice.request','id':'one','state':'completed','channel':'text'})
  self.assertEqual(self.a.rows['request-one']['public_result'],'The requested result.')
  self.assertEqual(self.a.rows['request-two']['state'],'queued')
 def test_native_review_is_waiting_and_concurrent_runs_keep_separate_ids(self):
  self.a.native([{'id':'t1','project_id':'p1','title':'CAD','status':'running','run_id':1},{'id':'t2','project_id':'p1','title':'Research','status':'review','run_id':2}])
  rows=self.a.snapshot()['items'];self.assertEqual(len(rows),2);self.assertEqual({r['state'] for r in rows},{'running','waiting'})
  self.a.native([{'id':'t1','project_id':'p1','title':'CAD','status':'done','run_id':1}]);self.assertEqual(self.a.rows['task-p1-t1']['state'],'completed')
 def test_ready_record_does_not_claim_automatic_queue_progress_or_execution(self):
  self.a.native([{'id':'ready','project_id':'p1','title':'Follow-up','status':'ready','run_id':None}])
  row=self.a.rows['task-p1-ready'];self.assertEqual(row['state'],'waiting');self.assertIn('manual',row['detail']);self.assertEqual(row['native_status'],'ready')
 def test_user_approval_resolves_same_activity_without_executing_it(self):
  ident=self.a.begin('files',{'action':'propose'});self.a.finish(ident,'files',{},result={'status':'awaiting_user_review','id':'proposal'})
  self.assertEqual(self.a.rows[ident]['state'],'waiting')
  continued=self.a.begin('files',{'action':'confirm','proposal_id':'proposal'});self.assertEqual(ident,continued)
  self.a.finish(continued,'files',{},result={'status':'cancelled'});self.assertEqual(self.a.rows[ident]['state'],'cancelled')
 def test_viewer_is_not_ready_before_ack_and_clear_cancels_loading(self):
  w={'id':'v','kind':'artifact','title':'STL','viewer_state':'loading'};self.a.viewers([w]);self.assertEqual(self.a.rows['viewer-v']['state'],'running')
  self.a.viewers([{**w,'viewer_state':'ready'}]);self.assertEqual(self.a.rows['viewer-v']['state'],'completed')
  self.a.viewers([{**w,'id':'second'}]);self.a.viewers([]);self.assertEqual(self.a.rows['viewer-second']['state'],'cancelled')
 def test_native_review_delivery_is_once_and_never_changes_task_ownership(self):
  calls=[];self.a.deliver=lambda row,token:calls.append((row['id'],token)) or {'loaded':True,'panel':'preview'}
  self.a.targets[('p1','t1')]={'epoch':0,'scopes':{}}
  row={'id':'t1','project_id':'p1','title':'Model','status':'review','run_id':7,'artifacts':['model.glb'],'presentation_requested':True}
  self.a.native([row],allow_delivery=True)
  self.assertEqual(calls,[('t1',{'epoch':0,'scopes':{}})])
  self.assertEqual(self.a.rows['task-p1-t1']['state'],'waiting')
  self.assertEqual(self.a.rows['task-p1-t1']['native_status'],'review')
  self.assertNotIn(('p1','t1'),self.a.targets)
  self.a.native([row],allow_delivery=True);self.assertEqual(len(calls),1)
 def test_projection_is_bounded_and_silent_read_operations_do_not_invent_work(self):
  self.assertIsNone(self.a.begin('projects',{'action':'availability'}));self.assertIsNone(self.a.begin('workspace',{'action':'inspect'}))
  for i in range(100):self.a.update({'id':str(i),'state':'completed','title':'Result'})
  self.assertEqual(len(self.a.rows),64);self.assertFalse(any('percent' in r for r in self.a.rows.values()))
 def test_verification_uses_broker_evidence_and_invalid_tools_add_nothing(self):
  self.assertIsNone(self.a.begin(['untrusted'],{}))
  ident=self.a.begin('projects',{'action':'lifecycle','operation':'verify'})
  self.assertEqual(self.a.rows[ident]['state'],'verifying')
  self.a.finish(ident,'projects',{},error=PermissionError('Scope is unavailable'))
  self.assertEqual(self.a.rows[ident]['state'],'failed')
  self.assertIsNone(self.a.begin('workspace',{'action':'visual','operation':'inspect'}))
if __name__=='__main__':unittest.main()
