"""Mechanical states are read-only projections, with measured audio foreground."""
import hashlib
import importlib.util
import json
from pathlib import Path
import shutil
import subprocess
import unittest
from types import SimpleNamespace

P=Path(__file__).resolve().parents[1]/'experiments/hermes-pilot/ui-workbench'
spec=importlib.util.spec_from_file_location('mechanical_activity',P/'runtime/activity.py')
module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
class MechanicalProjectionTests(unittest.TestCase):
 def setUp(self):
  self.events=[];self.a=module.Activity(self.events.append,SimpleNamespace(enabled=False));self.addCleanup(self.a.close)
 def test_native_execution_priority_stays_stable_during_general_and_broker_work(self):
  self.a.native([{'id':'t1','project_id':'p1','title':'Architecture','status':'running','run_id':1,'capability':'diagram.architecture'},{'id':'t2','project_id':'p1','title':'CAD','status':'running','run_id':2,'capability':'cad'}])
  original=self.a.presentation();self.assertEqual(original['mode'],'engineering')
  self.a.consume({'type':'voice.accepted','id':'one'});self.a.consume({'type':'voice.model_started','id':'one'})
  ident=self.a.begin('files',{'action':'preview'});self.assertEqual(self.a.presentation(),original)
  self.a.finish(ident,'files',{},result={'ok':True});self.a.consume({'type':'voice.answer','text':'Public'})
  self.assertEqual(self.a.presentation(),original)
  self.a.native([{'id':'t1','project_id':'p1','title':'Architecture','status':'review','run_id':1}]);self.assertEqual(self.a.presentation()['id'],'task-p1-t2')
  self.a.native([{'id':'t2','project_id':'p1','title':'CAD','status':'archived','run_id':2}]);self.assertEqual(self.a.presentation()['mode'],'waiting')
 def test_research_writing_failure_and_completed_are_actual_lifecycle_projections(self):
  self.a.consume({'type':'process.started','id':'web-research','title':'Research'})
  self.assertEqual(self.a.presentation()['mode'],'research')
  self.a.consume({'type':'process.completed','id':'web-research'})
  self.assertEqual(self.a.presentation()['mode'],'idle')
  ident=self.a.begin('notes',{'action':'append'});self.assertEqual(self.a.presentation()['mode'],'writing')
  self.a.finish(ident,'notes',{},error=PermissionError('Denied'));self.assertEqual(self.a.presentation()['mode'],'idle')
  ident=self.a.begin('projects',{'action':'lifecycle','operation':'verify'});self.assertEqual(self.a.presentation()['mode'],'verifying')
  self.a.finish(ident,'projects',{},result={'ok':True});self.assertEqual(self.a.snapshot()['presence']['mode'],'idle')
  self.assertIn('presence',self.events[-1])
 def test_source_delivery_does_not_invent_a_running_search_or_reactivate_completion(self):
  self.a.consume({'type':'process.source','id':'web-research','stage':'selected','selected_sources':1})
  self.assertEqual(self.a.presentation()['mode'],'idle')
  self.a.consume({'type':'process.started','id':'web-research'});self.assertEqual(self.a.presentation()['mode'],'research')
  self.a.consume({'type':'process.completed','id':'web-research'})
  self.a.consume({'type':'process.source','id':'web-research','stage':'selected','selected_sources':2})
  self.assertEqual(self.a.presentation()['mode'],'idle')
 def test_model_alone_never_creates_engineering_or_research(self):
  self.a.consume({'type':'voice.accepted','id':'one'});self.a.consume({'type':'voice.model_started','id':'one'})
  self.assertEqual(self.a.presentation()['mode'],'idle') # Foreground inference comes from voice state.
 def test_bundle_matches_reviewed_existing_toolchain(self):
  pin=json.loads((P/'presence/pin.json').read_text());vendor=json.loads((P/'viewer/pin.json').read_text())
  self.assertEqual(pin['three'],vendor['three']);self.assertEqual(pin['esbuild'],vendor['esbuild'])
  self.assertEqual(hashlib.sha256((P/'dist/mechanism.bundle.js').read_bytes()).hexdigest(),pin['sha256'])
 @unittest.skipUnless(shutil.which('node'),'Node required for pure presentation controller')
 def test_voice_foreground_returns_to_same_native_work_and_short_actions_do_not_deploy(self):
  script="""import {PresenceState} from MODULE;import assert from 'node:assert/strict';
const c=new PresenceState();c.setBackground({mode:'engineering',id:'native-one'},0);assert.equal(c.selected(100),'idle');assert.equal(c.selected(200),'engineering');
c.setPhase('thinking');assert.equal(c.selected(300),'engineering');c.setPhase('speaking');assert.equal(c.selected(400),'engineering');c.setPhase('standby');assert.equal(c.selected(500,.5,true),'engineering');assert.equal(c.selected(600,0,true),'engineering');
c.interrupt(700);assert.equal(c.selected(710),'engineering');assert.equal(c.selected(900),'engineering');
c.setBackground({mode:'writing',id:'short'},1000);c.setBackground({mode:'idle',id:null},1100);assert.equal(c.selected(1200),'idle');
c.setBackground({mode:'untrusted',id:'fake'},1300);assert.equal(c.selected(1500),'idle');c.setBackground({mode:'waiting',id:'approval'},1600);assert.equal(c.selected(1700),'waiting');c.setPhase('thinking');assert.equal(c.selected(1800),'processing');
""".replace('MODULE',json.dumps((P/'dist/presence-state.js').as_uri()))
  subprocess.run([shutil.which('node'),'--input-type=module','-e',script],capture_output=True,text=True,check=True,timeout=10)
if __name__=='__main__':unittest.main()
