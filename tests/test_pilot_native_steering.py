"""Native live input delivery: no speaker, provider or real project effects."""
import ast,asyncio,importlib,json,sys,tempfile,threading,time,types,unittest
from pathlib import Path
from unittest.mock import patch
P=Path(__file__).resolve().parents[1]/'experiments/hermes-pilot'
sys.path.insert(0,str(P));pkg=types.ModuleType('native_steering_test');pkg.__path__=[str(P/'ui-workbench/runtime')];sys.modules[pkg.__name__]=pkg
m=importlib.import_module(pkg.__name__+'.conversation')
class NativeControlTests(unittest.TestCase):
 def test_redirect_uses_native_admission_and_deduplicates_a_control_identity(self):
  events=[];calls=[];agent=types.SimpleNamespace(_codex_session=types.SimpleNamespace(_active_turn_id='turn'),redirect=lambda text:calls.append(text) or True)
  node=next(n for n in ast.parse((P/'checks/desktop_runtime.py').read_text()).body if isinstance(n,ast.FunctionDef) and n.name=='steer')
  ns={'agent':agent,'steering_lock':threading.RLock(),'steering_receipts':{},'turn_executing':True,'current_request':'a'*32,'emit':events.append}
  exec(compile(ast.Module(body=[node],type_ignores=[]),'desktop_runtime.py','exec'),ns)
  request={'op':'steer','text':'New question','request_id':'b'*32,'active_request_id':'a'*32}
  ns['steer'](request);ns['steer'](request);self.assertEqual(calls,['New question']);self.assertTrue(all(e['accepted'] for e in events))
  ns['steer']({**request,'text':'Conflicting delivery'});self.assertEqual(events[-1]['status'],'identity_conflict');self.assertEqual(len(calls),1)
  ns['steer']({**request,'request_id':'c'*32,'active_request_id':'d'*32});self.assertEqual(events[-1]['status'],'not_active');self.assertEqual(len(calls),1)
 def test_native_false_is_uncertain_not_permission_to_replay(self):
  node=next(n for n in ast.parse((P/'checks/desktop_runtime.py').read_text()).body if isinstance(n,ast.FunctionDef) and n.name=='steer');events=[]
  ns={'agent':types.SimpleNamespace(_codex_session=types.SimpleNamespace(_active_turn_id='turn'),redirect=lambda text:False),'steering_lock':threading.RLock(),'steering_receipts':{},'turn_executing':True,'current_request':'a'*32,'emit':events.append}
  exec(compile(ast.Module(body=[node],type_ignores=[]),'desktop_runtime.py','exec'),ns);ns['steer']({'text':'Question','request_id':'b'*32,'active_request_id':'a'*32})
  self.assertIsNone(events[-1]['accepted']);self.assertEqual(events[-1]['status'],'unconfirmed')

 def test_startup_boundary_waits_for_native_admission_without_replaying_input(self):
  node=next(n for n in ast.parse((P/'checks/desktop_runtime.py').read_text()).body if isinstance(n,ast.FunctionDef) and n.name=='steer');events=[];calls=[]
  session=types.SimpleNamespace(_active_turn_id=None)
  ns={'agent':types.SimpleNamespace(_codex_session=session,redirect=lambda text:calls.append(text) or True),'steering_lock':threading.RLock(),'steering_receipts':{},'turn_executing':True,'current_request':'a'*32,'emit':events.append,'time':time}
  exec(compile(ast.Module(body=[node],type_ignores=[]),'desktop_runtime.py','exec'),ns)
  ready=threading.Timer(.1,lambda:setattr(session,'_active_turn_id','turn'));ready.start()
  try:ns['steer']({'text':'Question','request_id':'b'*32,'active_request_id':'a'*32})
  finally:ready.join()
  self.assertEqual(calls,['Question']);self.assertTrue(events[-1]['accepted'])

class SteeringWorkerTests(unittest.IsolatedAsyncioTestCase):
 async def test_live_control_bypasses_call_lock_and_drains_ack_after_final_response(self):
  # A real JSON subprocess, deliberately emitting its final result before the ACK.
  code='''import sys,json
for line in sys.stdin:
 v=json.loads(line)
 if v.get('op')=='steer':
  print(json.dumps({'ok':True,'speech':'Final result'}),flush=True)
  print(json.dumps({'event':'input.steer','accepted':True,'status':'accepted','steering_request_id':v['request_id']}),flush=True)
 else:print(json.dumps({'event':'started'}),flush=True)
'''
  worker=m.Worker([sys.executable,'-c',code],name='codex');worker.process=await asyncio.create_subprocess_exec(sys.executable,'-c',code,stdin=asyncio.subprocess.PIPE,stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.PIPE)
  started=asyncio.Event()
  async def event(v):
   if v['event']=='started':started.set()
  task=asyncio.create_task(worker.call({'text':'Original'},on_event=event))
  try:
   await asyncio.wait_for(started.wait(),1);ack=await asyncio.wait_for(worker.steer('New input','b'*32,'a'*32),1)
   self.assertTrue(ack['accepted']);self.assertEqual((await task)['speech'],'Final result');self.assertFalse(worker.controls)
  finally:await worker.close();await asyncio.gather(task,return_exceptions=True)

class ConversationSteeringTests(unittest.IsolatedAsyncioTestCase):
 async def asyncSetUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=patch.object(m,'ROOT',Path(self.tmp.name));self.root.start();self.addCleanup(self.root.stop)
  self.events=[];self.h=m.Conversation(self.events.append,text_only=True,session_id='steering-test');self.h.status.update(ready=True,dialogue_open=True,listening=True,output_muted=True);self.h.queue=asyncio.Queue(maxsize=16);self.h.recognized=asyncio.Queue(maxsize=16);self.tasks=[]
 async def asyncTearDown(self):
  for task in self.tasks:task.cancel()
  await asyncio.gather(*self.tasks,return_exceptions=True);self.h.loop.close()
 def start(self):self.tasks=[asyncio.create_task(self.h.recognize_inputs()),asyncio.create_task(self.h.turns())]
 async def test_multiple_new_inputs_join_one_native_turn_without_late_fifo_answers(self):
  started=asyncio.Event();finish=asyncio.Event();calls=[];callback=None;steers=[]
  async def call(value,on_event):
   nonlocal callback
   calls.append(value);callback=on_event;started.set();await finish.wait()
   return {'ok':True,'speech':'Background result stays visual.','seconds':.02}
  async def steer(text,ident,parent):
   steers.append((text,ident));await callback({'event':'input.steer','steering_request_id':ident,'accepted':True})
   if len(steers)==2:
    await callback({'event':'text.delta','text':'81'});await callback({'event':'text.boundary'})
   return {'status':'accepted','accepted':True}
  speech=[]
  class TTS:
   def interrupt(self):pass
   async def call(self,value,on_event):speech.append(value['text']);return {'ok':True}
  self.h.tts=TTS();self.h.status.update(output_muted=False,speech_ready=True)
  self.h.model=types.SimpleNamespace(call=call,steer=steer);self.start()
  root=await self.h.command('text',text='An authorized original enquiry');await started.wait()
  first=await self.h.command('text',text='What is seven times eight?');await asyncio.wait_for(self.h.queue.join(),1)
  second=await self.h.command('text',text='Actually, nine times nine; just that.');await asyncio.wait_for(self.h.queue.join(),1)
  self.assertEqual(len(calls),1);self.assertEqual(len(steers),2);self.assertTrue(self.h.turn_running);self.assertEqual(self.h.recognized.qsize(),0)
  self.assertEqual(self.h.request_receipts[second['request_id']]['state'],'completed')
  self.assertTrue(any(e['type']=='voice.delta' and e.get('text')=='81' for e in self.events))
  finish.set();await asyncio.wait_for(self.h.recognized.join(),1)
  self.assertEqual(len(calls),1);self.assertEqual(self.h.request_receipts[first['request_id']]['state'],'completed');self.assertFalse(self.h.input_requests);self.assertIn('eighty one',speech);self.assertFalse(any('Background result' in text for text in speech))
 async def test_unconfirmed_native_delivery_is_not_queued_or_replayed(self):
  started=asyncio.Event();release=asyncio.Event();calls=[]
  async def call(value,on_event):calls.append(value);started.set();await release.wait();return {'ok':True,'speech':'Original result','seconds':.01}
  async def steer(*args):return {'status':'unconfirmed','accepted':None}
  speech=[]
  class TTS:
   def interrupt(self):pass
   async def call(self,value,on_event):speech.append(value['text']);return {'ok':True}
  self.h.tts=TTS();self.h.status.update(output_muted=False,speech_ready=True)
  self.h.model=types.SimpleNamespace(call=call,steer=steer);self.start();await self.h.command('text',text='Original');await started.wait()
  later=await self.h.command('text',text='A new question');await asyncio.wait_for(self.h.queue.join(),1)
  self.assertEqual(self.h.recognized.qsize(),0);self.assertEqual(self.h.request_receipts[later['request_id']]['state'],'awaiting_input')
  release.set();await asyncio.wait_for(self.h.recognized.join(),1);self.assertEqual(len(calls),1)
if __name__=='__main__':unittest.main()
