"""Native event observer rebinding and public source projection; no inference."""
import ast,importlib,sys,types,unittest
from pathlib import Path
P=Path(__file__).resolve().parents[1]/'experiments/hermes-pilot';sys.path.insert(0,str(P))
from checks.desktop_observer import observe_session
class DesktopObserverTests(unittest.TestCase):
 def test_recovered_transport_is_observed_when_actual_tool_starts(self):
  emitted=[];original=[];first=types.SimpleNamespace(_on_event=original.append);agent=types.SimpleNamespace(_codex_session=first)
  observe_session(agent,emitted.append)
  current=types.SimpleNamespace(_on_event=original.append);agent._codex_session=current
  # Execute the actual thin-adapter callback without importing its startup loop.
  source=ast.parse((P/'checks/desktop_runtime.py').read_text());node=next(n for n in source.body if isinstance(n,ast.FunctionDef) and n.name=='tool')
  ns={'agent':agent,'observe_session':observe_session,'emit':emitted.append};exec(compile(ast.Module(body=[node],type_ignores=[]),'desktop_runtime.py','exec'),ns)
  ns['tool']('tool.started','web_search',arguments={'query':'fixture'})
  note={'method':'item/completed','params':{'item':{'type':'Extension','kind':'web.search','results':[{'url':'https://example.com/car','title':'Real result'}]}}}
  current._on_event(note)
  self.assertEqual(original,[note]);self.assertEqual([e['sources'] for e in emitted if e.get('event')=='web.sources'],[[{'url':'https://example.com/car','title':'Real result'}]])
  ns['tool']('tool.completed','web_search');current._on_event(note)
  self.assertEqual(original,[note,note]);self.assertEqual(sum(e.get('event')=='web.sources' for e in emitted),2)
if __name__=='__main__':unittest.main()
