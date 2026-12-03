"""Bounded read-only discovery retry; required tools still fail closed, no turn replay."""
import importlib.util,os,sys,tempfile,types,unittest
from pathlib import Path
from unittest.mock import patch
p=Path(__file__).resolve().parents[1]/'experiments/hermes-pilot/checks/codex_startup.py'
spec=importlib.util.spec_from_file_location('codex_registration_test',p);m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)
class RegistrationTests(unittest.TestCase):
 def run_case(self,outcome):
  calls=[];starts=[];stages=[]
  def request(method,args,timeout):
   calls.append((method,timeout))
   if method=='account/read':return {'account':{'type':'chatgpt'}}
   if len([v for v in calls if v[0]=='mcpServerStatus/list'])==1:raise TimeoutError('discovery pending')
   if outcome=='timeout':raise TimeoutError('still pending')
   return {'data':[{'name':'argos-workspace','tools':{key:{} for key in (['workspace','files'] if outcome=='ready' else ['workspace'])}}]}
  agent=types.SimpleNamespace(_cached_system_prompt='cached',_ensure_db_session=lambda:None,_codex_session=types.SimpleNamespace(_client=types.SimpleNamespace(request=request)))
  db=types.SimpleNamespace(get_messages_as_conversation=lambda sid:[])
  modules={'agent':types.ModuleType('agent'),'agent.conversation_loop':types.SimpleNamespace(_restore_or_build_system_prompt=lambda *a:None),'agent.codex_runtime':types.SimpleNamespace(_ensure_codex_session=lambda *a:None,_start_codex_thread=lambda *a:starts.append('thread') or 'thread-id')}
  with tempfile.TemporaryDirectory() as d:
   Path(d,'config.toml').write_text('[mcp_servers.argos-workspace]\nenabled_tools=["workspace","files"]\n')
   with patch.dict(sys.modules,modules),patch.dict(os.environ,{'CODEX_HOME':d}):
    try:result=m.prepare_codex(agent,db,'qa',on_stage=stages.append)
    except (RuntimeError,TimeoutError) as error:result=error
  self.assertEqual(starts,['thread']);self.assertEqual(calls,[('account/read',10),('mcpServerStatus/list',10),('mcpServerStatus/list',15)])
  self.assertIn('capability_registration_retry',stages)
  return result
 def test_late_registration_is_read_again_without_recreating_thread(self):
  result=self.run_case('ready');self.assertTrue(result['codex_ready']);self.assertEqual(result['model_turns_during_startup'],0)
 def test_missing_required_tools_are_still_denied(self):self.assertIsInstance(self.run_case('missing'),RuntimeError)
 def test_second_timeout_is_not_an_unbounded_retry(self):self.assertIsInstance(self.run_case('timeout'),TimeoutError)
if __name__=='__main__':unittest.main()
