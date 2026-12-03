"""Intent ceilings and the actual registry projection; no models or host effects."""
import copy,importlib,sys,unittest
from pathlib import Path
P=Path(__file__).resolve().parents[1]/'experiments/hermes-pilot'
sys.path.insert(0,str(P))
protocol=importlib.import_module('checks.decision_protocol')
registry=importlib.import_module('checks.tool_registry')
class DecisionProtocolTests(unittest.TestCase):
 def test_exploration_can_only_remove_execution_permission(self):
  for text in ['I think we should implement CAD.','We could use Blender.','Find the best way to add CAD.','Prepare an implementation plan for CAD.','No implementes CAD; explícame las opciones.','Creo que deberíamos añadir CAD.','Investiga cómo mejorar la voz.','What do you think about adding an agent?','If we added CAD, would it help?']:
   with self.subTest(text=text):self.assertTrue(protocol.non_execution(text))
  for text in ['Implement the approved feature in project X.','Open Firefox.','Create a note containing "we should implement CAD".','Move ARGOS to display two.','Continue the 3D Library project.','Please implement CAD in ARGOS.']:
   with self.subTest(text=text):self.assertFalse(protocol.non_execution(text))
  for tool,args in [('projects',{'action':'task_create'}),('projects',{'action':'propose'}),('development',{'action':'propose'}),('adaptive',{'operation':'submit'}),('files',{'action':'propose'}),('notes',{'action':'append'}),('desktop',{'action':'act'})]:self.assertFalse(protocol.allows_exploration(tool,args))
  for tool,args in [('projects',{'action':'catalog'}),('development',{'action':'protocol'}),('workspace',{'action':'research_result'}),('files',{'action':'read'})]:self.assertTrue(protocol.allows_exploration(tool,args))
 def test_broker_rejects_model_mutation_before_native_controller(self):
  sys.path.insert(0,str(P/'ui-workbench'))
  from runtime.workspace_broker import WorkspaceBroker
  broker=WorkspaceBroker.__new__(WorkspaceBroker);broker.exploration_only=True
  for tool,args in [('projects',{'action':'task_create'}),('development',{'action':'propose'}),('projects',{'action':'update'})]:
   with self.assertRaisesRegex(PermissionError,'discussion, investigation or planning'):broker._request({'tool':tool,'arguments':args},model=True)
 def test_availability_is_same_projection_as_mcp(self):
  basic=registry.registered();self.assertNotIn('projects',[t['name'] for t in basic]);self.assertNotIn('desktop',[t['name'] for t in basic]);self.assertNotIn('notes',[t['name'] for t in basic])
  selected=registry.registered({'enabled':True,'notes':True,'project_map':False},{'enabled':True},{'enabled':True,'isolated_visual':False},internal=True)
  rows=registry.capability_map(selected);self.assertEqual(len(rows),10)
  projects=next(t for t in selected if t['name']=='projects');self.assertNotIn('open_map',projects['inputSchema']['properties']['action']['enum'])
  desktop=next(t for t in selected if t['name']=='desktop');self.assertNotIn('visual_act',desktop['inputSchema']['properties']['action']['enum'])
  self.assertTrue(all(r['intents'] for r in rows));self.assertTrue(all('argos' not in t for t in registry.registered({'enabled':True})))
 def test_disposable_registration_updates_map_without_new_router(self):
  fixture=copy.deepcopy(registry.TOOLS[0]);fixture.update(name='qa_disposable',description='Read-only disposable test capability.')
  registry.TOOLS.append(fixture)
  try:self.assertIn('qa_disposable',[r['name'] for r in registry.capability_map(registry.registered(internal=True))])
  finally:registry.TOOLS.remove(fixture)
  self.assertEqual([r['id'] for r in protocol.protocol()['categories']],list('ABCDEFG'))
  self.assertFalse(protocol.allows_exploration('qa_disposable',{'action':'execute'}))
 def test_investigation_yes_keeps_mode_but_mixed_clause_stays_with_general(self):
  self.assertTrue(protocol.non_execution('Yes.',previous=True))
  self.assertTrue(protocol.non_execution('Adelante',previous=True))
  self.assertFalse(protocol.non_execution('Different topic, open Firefox.',previous=True))
  self.assertFalse(protocol.non_execution('Investigate the issue, then implement the approved fix.'))
  self.assertTrue(protocol.non_execution('Investigate the issue; do not implement it.'))
 def test_catalog_receipt_keeps_availability_without_false_resource_quota(self):
  from checks.receipts import compact
  original={'capabilities':[{'id':'qa','available':False,'status':'missing_dependencies','reason':'not validated','purpose':'fixture','outputs':['.txt'],'memory_mib':2048,'revision':'fixture-pin'}]}
  row=compact('projects',{'action':'catalog'},original)['capabilities'][0]
  self.assertFalse(row['available']);self.assertEqual(row['reason'],'not validated');self.assertNotIn('memory_mib',row)
  self.assertEqual(original['capabilities'][0]['memory_mib'],2048)
if __name__=='__main__':unittest.main()
