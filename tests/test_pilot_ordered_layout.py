"""Ordered effects retain private continuation without reviving stale research."""
import importlib,sys,tempfile,types,unittest
from pathlib import Path
from unittest.mock import patch
P=Path(__file__).resolve().parents[1]/'experiments/hermes-pilot'
sys.path.insert(0,str(P));pkg=types.ModuleType('ordered_layout_test');pkg.__path__=[str(P/'ui-workbench/runtime')];sys.modules[pkg.__name__]=pkg
m=importlib.import_module(pkg.__name__+'.workspace_broker')
v=importlib.import_module(pkg.__name__+'.visual_workspace')

class OrderedLayoutTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);root=Path(self.tmp.name)
  (root/'workspaces').mkdir();p=patch.object(m,'ROOT',root/'ui-workbench');p.start();self.addCleanup(p.stop)
  self.b=m.WorkspaceBroker(lambda e:None,lambda v:v,files=m.Files({'Fixture':root}),socket_path=root/'broker.sock');self.addCleanup(self.b.close)
  self.visual={'main':{'id':'main','display':'a'*20,'workspace':1,'fullscreen':False},'displays':[{'key':'a'*20,'name':'DP-1','primary':True},{'key':'b'*20,'name':'DP-2'}], 'surfaces':[{'id':'b'*16,'display':'b'*20,'compositor_workspace':4}],'compositor_workspaces':[{'id':4,'monitor':'DP-2'}]}
  self.rows=[{'id':'left','kind':'note','surface':'main'},{'id':'right','kind':'note','surface':'b'*16},{'id':'pinned','kind':'note','surface':'b'*16,'pinned':True}]
  self.b.state(self.rows,visual=self.visual);self.b.begin_turn('request');self.events=[];self.hook=None
  def publish(e):
   self.events.append(e);intent=e['intent'];error=None
   if intent['type']=='workspace.clear':rows=[r for r in self.b.windows if r['id'] not in intent['ids']]
   else:rows=list(self.b.windows)
   if self.hook:error=self.hook(e)
   if intent['type']=='workspace.visual' and not error:
    operation=intent['command']['operation']
    if operation=='fullscreen':self.visual['main']['fullscreen']=intent['command']['enabled']
    elif operation=='primary':
     self.visual['main']['display']=next(d['key'] for d in self.visual['displays'] if d.get('primary'))
     self.visual['surfaces']=[]
     rows=[{**r,'surface':'main'} for r in rows]
   self.b.state(rows,ack=e['request_id'],visual=self.visual,error=error)
  self.b.publish=publish
 def run_layout(self,ops,model=True):return self.b.request({'tool':'workspace','arguments':{'action':'layout','operations':ops}},model=model)
 def operations(self,**scope):return [{'action':'clear',**scope},{'action':'visual','operation':'fullscreen','id':'main','enabled':True}]
 def test_global_clear_and_fullscreen_keep_old_turn_fenced(self):
  r=self.run_layout(self.operations());self.assertTrue(r['ok']);self.assertEqual(len(r['steps']),2)
  self.assertTrue(r['steps'][1]['receipt']['main']['fullscreen']);self.assertEqual([w['id'] for w in self.b.windows],['pinned'])
  self.assertEqual(self.b.research_epoch,0);self.assertEqual(self.b.epoch,1)
  before=len(self.events)
  self.assertFalse(self.b.request({'tool':'workspace','arguments':{'action':'open','id':'late','kind':'summary','text':'stale'}},model=True)['ok'])
  self.assertFalse(self.run_layout(self.operations())['ok']);self.assertEqual(len(self.events),before)
 def test_clear_and_keep_one_screen_uses_the_same_validated_layout(self):
  args=v.direct('Clear all workspaces and keep only one.',self.visual)
  self.assertEqual(args,v.direct('Limpia todos los espacios y conserva uno.',self.visual))
  self.visual['main']['display']='b'*20
  result=self.run_layout(args['operations'])
  self.assertTrue(result['ok'])
  self.assertEqual(result['steps'][0]['receipt']['cleared'],['left','right'])
  self.assertEqual(result['steps'][1]['operation'],'primary')
  self.assertEqual(result['steps'][1]['receipt']['main']['display'],'a'*20)
  self.assertEqual([w['id'] for w in self.b.windows],['pinned'])
  self.assertEqual(self.b.windows[0]['surface'],'main')
 def test_scoped_clear_preserves_other_surface_and_old_source_fence(self):
  r=self.run_layout(self.operations(display='b'*20));self.assertTrue(r['ok'])
  self.assertEqual({w['id'] for w in self.b.windows},{'left','pinned'});self.assertEqual(self.b.epoch,0)
  self.assertEqual(self.b.turn_scope_versions,{});self.assertEqual(self.b.scope_versions,{'b'*20+':4':1})
  self.assertEqual(self.b.intent({'type':'window.open','id':'right','kind':'note'},expected_epoch=0)['status'],'workspace_cleared')
 def test_later_invalid_target_and_repeated_clear_have_no_effect(self):
  for ops in [self.operations()+[{'action':'focus','id':'left'}],[{'action':'clear'},{'action':'clear'}],[{'action':'close','id':'left'},{'action':'focus','id':'left'}]]:
   with self.subTest(ops=ops),self.assertRaises(ValueError):self.run_layout(ops)
  self.assertEqual(self.events,[]);self.assertEqual(self.b.epoch,0)
 def test_preflight_preserves_pin_and_move_before_clear_semantics(self):
  v.workspace_arguments({'action':'layout','operations':[{'action':'pin','id':'left'},{'action':'clear'},{'action':'focus','id':'left'}]},self.visual,self.rows)
  v.workspace_arguments({'action':'layout','operations':[{'action':'visual','operation':'panel_move','panel':'right','display':'a'*20},{'action':'clear','display':'b'*20},{'action':'focus','id':'right'}]},self.visual,self.rows)
  with self.assertRaises(ValueError):v.workspace_arguments({'action':'layout','operations':[{'action':'unpin','id':'pinned'},{'action':'clear'},{'action':'focus','id':'pinned'}]},self.visual,self.rows)
 def test_partial_failure_retains_receipts_and_stops_suffix(self):
  self.hook=lambda e:'Compositor refused fullscreen' if e['intent']['type']=='workspace.visual' else None
  r=self.run_layout(self.operations()+[{'action':'focus','id':'pinned'}]);self.assertFalse(r['ok']);self.assertFalse(r['replay_allowed'])
  self.assertEqual(r['failed_index'],1);self.assertEqual(len(r['completed']),1);self.assertEqual(len(self.events),2)
  self.assertEqual(r['steps'][0]['receipt']['cleared'],['left','right'])
 def test_external_global_or_scoped_clear_stops_continuation(self):
  for scoped in (False,True):
   with self.subTest(scoped=scoped):
    self.b.epoch=0;self.b.scope_versions={};self.b.state(self.rows,visual=self.visual);self.b.begin_turn('new');self.events.clear()
    def interfere(e):
     if e['intent']['type']=='workspace.clear':
      if scoped:self.b.scope_versions['external:3']=1
      else:self.b.epoch+=1
    self.hook=interfere;r=self.run_layout(self.operations());self.assertFalse(r['ok']);self.assertEqual(r['failed_index'],0);self.assertEqual(len(self.events),1)
 def test_changed_panel_identity_cannot_be_reused_by_suffix(self):
  def close_and_reopen(e):
   if e['intent']['type']=='workspace.clear':self.b.panel_versions['pinned']=self.b.panel_versions.get('pinned',0)+1
  self.hook=close_and_reopen
  r=self.run_layout([{'action':'clear'},{'action':'focus','id':'pinned'}]);self.assertFalse(r['ok']);self.assertEqual(r['failed_index'],1);self.assertEqual(len(self.events),1)
 def test_existing_focus_then_clear_and_direct_compound_remain_supported(self):
  self.assertTrue(self.run_layout([{'action':'focus','id':'left'},{'action':'clear'}])['ok'])
  for text in ['Clear the workspace and maximize.','Could you clear workspace and then maximize it please?','limpia el workspace y maximizalo']:
   with self.subTest(text=text):self.assertEqual(v.direct(text,self.visual),{'action':'layout','operations':self.operations(display='a'*20,compositor_workspace=1)})
  with self.assertRaises(ValueError):v.direct('clear workspace and maximize',{})
  for text in ['do not clear workspace and maximize','clear workspace and maximize and delete the files','could we clear workspace and maximize?']:
   with self.subTest(text=text):self.assertIsNone(v.direct(text,self.visual))
if __name__=='__main__':unittest.main()
