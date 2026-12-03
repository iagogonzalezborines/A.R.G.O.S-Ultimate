"""Found-source observations must not block the model reader on renderer receipt."""
import importlib,sys,types,threading,time,unittest
from pathlib import Path
P=Path(__file__).resolve().parents[1]/'experiments/hermes-pilot/ui-workbench/runtime'
pkg=types.ModuleType('pilot_research_stream');pkg.__path__=[str(P)];sys.modules[pkg.__name__]=pkg
m=importlib.import_module(pkg.__name__+'.workspace_broker')

class ResearchStreamTests(unittest.TestCase):
 def broker(self):
  b=object.__new__(m.WorkspaceBroker);b.research_lock=threading.RLock();b.condition=threading.Condition()
  b.epoch=b.research_epoch=0;b.panel_versions={};b.turn_panel_versions={};b.scope_versions={};b.turn_scope_versions={}
  b.research_found={};b.pending={};b.pending_epochs={};events=[];b.publish=events.append
  b.validate=lambda value:value
  return b,events
 def test_missing_ui_does_not_hold_source_observations(self):
  b,events=self.broker();started=time.monotonic()
  r=b.observe_sources([{'url':'https://example.com/one','title':'First source'}])
  self.assertLess(time.monotonic()-started,.2);self.assertEqual(len(b.pending),0)
  self.assertEqual(r['presentation'],'requested');self.assertFalse(r['displayed'])
  self.assertEqual([e['type'] for e in events],['process.source','presentation'])
  self.assertEqual(events[-1]['intent']['kind'],'sources')
  n=len(events);b.observe_sources([{'url':'https://example.com/one','title':'First source'}]);self.assertEqual(len(events),n)
 def test_clear_and_individual_close_fence_late_source_panels(self):
  b,events=self.broker();b.epoch=1
  self.assertFalse(b.observe_sources([{'url':'https://example.com','title':'Late'}])['ok']);self.assertEqual(events,[])
  b.research_epoch=1;b.panel_versions['sources']=1
  b.observe_sources([{'url':'https://example.org','title':'Found but closed'}])
  self.assertFalse(any(e['type']=='presentation' for e in events))
 def test_scope_fence_is_carried_to_renderer_and_url_validation_stays_active(self):
  b,events=self.broker();b.scope_versions={'DP-2':1}
  def validate(value):
   if value.get('url','').startswith('file:'):raise ValueError('Not public HTTPS')
   return value
  b.validate=validate;b.observe_sources([{'url':'file:///private','title':'Bad'},{'url':'https://example.com','title':'Good'}])
  self.assertEqual(len(b.research_found),1);self.assertEqual(events[-1]['blocked_scopes'],['DP-2'])
