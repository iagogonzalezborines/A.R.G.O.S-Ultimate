"""Concurrent foreground ingress, with no microphone, inference or speaker access."""
import asyncio
import base64
import importlib
import json
from pathlib import Path
import sys
import tempfile
import types
import unittest
from unittest.mock import patch

P=Path(__file__).resolve().parents[1]/'experiments/hermes-pilot'
sys.path.insert(0,str(P));package=types.ModuleType('argos_input_tests');package.__path__=[str(P/'ui-workbench/runtime')];sys.modules[package.__name__]=package
m=importlib.import_module(package.__name__+'.conversation')

class InputRetentionTests(unittest.IsolatedAsyncioTestCase):
 async def asyncSetUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
  self.patcher=patch.object(m,'ROOT',Path(self.tmp.name));self.patcher.start();self.addCleanup(self.patcher.stop)
  self.events=[];self.host=m.Conversation(self.events.append,text_only=True,session_id='input-retention-test')
  self.host.queue=asyncio.Queue(maxsize=16);self.host.recognized=asyncio.Queue(maxsize=16);self.host.status.update(ready=True,dialogue_open=True)
  self.tasks=[]
 async def asyncTearDown(self):
  for t in self.tasks:t.cancel()
  await asyncio.gather(*self.tasks,return_exceptions=True);self.host.loop.close()
 def start(self,*coros):
  self.tasks.extend(asyncio.create_task(c) for c in coros)
 async def drain(self):
  await asyncio.wait_for(self.host.queue.join(),3);await asyncio.wait_for(self.host.recognized.join(),3)
 async def test_rapid_voice_and_typed_requests_are_not_evicted_or_generation_filtered(self):
  h=self.host;seen=[];first=asyncio.Event();release=asyncio.Event()
  class STT:
   async def call(self,value):return {'text':'Argos '+base64.b64decode(value['pcm']).decode(),'language':'en','language_probability':1}
  h.stt=STT()
  async def accept(text,*args,**kwargs):
   seen.append((text,kwargs['request_id']));h.turn_running=True;first.set()
   if len(seen)==1:await release.wait()
   h.turn_running=False
  h.accept=accept;self.start(h.recognize_inputs(),h.turns())
  initial=await h.command('text',text='first');await first.wait()
  for i in range(15):
   if i%2:h.admit_input(('voice '+str(i)).encode(),'voice')
   else:await h.command('text',text='typed '+str(i))
  h.generation+=50
  with self.assertRaises(ValueError):await h.command('text',text='must not displace an earlier input')
  release.set();await self.drain()
  self.assertEqual(len(seen),16);self.assertEqual(seen[0][1],initial['request_id']);self.assertEqual(len({i for _,i in seen}),16)
  self.assertTrue(all(h.request_receipts[i]['state']=='completed' for _,i in seen))
  log=(Path(self.tmp.name)/'reports/voice-latency.jsonl').read_text();self.assertNotIn('voice 1',log);self.assertNotIn('typed 2',log)
 async def test_literal_music_uses_broker_once_without_general_and_failure_is_visible(self):
  h=self.host;calls=[];h.status['output_muted']=True
  def request(value):calls.append(value);return {'ok':True,'status':'playing','title':'Thunderstruck'}
  h.workspace=types.SimpleNamespace(request=request)
  await h.accept('Please play AC/DC Thunderstruck through Firefox',direct=True)
  self.assertEqual(calls,[{'tool':'media','arguments':{'action':'play','query':'ac/dc thunderstruck'}}])
  self.assertEqual(sum(e['type']=='voice.acknowledgment' for e in self.events),1)
  h.workspace.request=lambda value:{'ok':False,'message':'Firefox blocked autoplay.'}
  await h.accept('play Thunderstruck',direct=True)
  self.assertTrue(any(e['type']=='voice.answer' and e.get('text')=='Firefox blocked autoplay.' for e in self.events))
 async def test_speech_interruption_keeps_sources_and_closes_research_before_next_turn(self):
  (Path(self.tmp.name)/'reports').mkdir(exist_ok=True);h=self.host;h.status.update(listening=True,output_muted=True);h.status['request_id']='a'*32
  sources=[];presented=[]
  def present(intent,**kwargs):presented.append((intent,kwargs));return {'ok':True}
  h.workspace=types.SimpleNamespace(begin_turn=lambda *a,**k:None,windows=[],epoch=0,observe_sources=lambda rows:sources.extend(rows) or {'ok':True},intent=present,development=None)
  async def call(value,on_event):
   await on_event({'event':'web.tool','stage':'tool.started'})
   await h.interrupt_speech()
   await on_event({'event':'web.sources','sources':[{'url':'https://example.com/car','title':'Actual found result'}]})
   await on_event({'event':'text.delta','text':'Do not speak this old answer.'})
   return {'ok':True,'speech':'A completed visual report with a real result.','seconds':.02}
  h.model=types.SimpleNamespace(call=call)
  await h.accept('Find the requested cars.',direct=True,request_id='a'*32)
  self.assertEqual(len(sources),1);self.assertEqual(len(presented),1)
  self.assertEqual(presented[0][1],{'expected_epoch':0,'wait':False})
  self.assertTrue(any(e['type']=='process.completed' for e in self.events))
  self.assertFalse(any(e['type']=='voice.answer' for e in self.events))
  self.assertEqual(h.request_receipts['a'*32]['state'],'completed')
  rows=[json.loads(l) for l in (Path(self.tmp.name)/'reports/voice-latency.jsonl').read_text().splitlines()]
  self.assertTrue(any(r.get('record_type')=='turn' and r.get('speech_suppressed') for r in rows))
 async def test_clear_during_interrupted_search_prevents_late_report_reopen(self):
  (Path(self.tmp.name)/'reports').mkdir(exist_ok=True);h=self.host;h.status['request_id']='b'*32;presented=[]
  h.workspace=types.SimpleNamespace(begin_turn=lambda *a,**k:None,windows=[],epoch=0,intent=lambda *a,**k:presented.append(a),development=None)
  async def call(value,on_event):
   await on_event({'event':'web.tool','stage':'tool.started'});await h.interrupt_speech();h.workspace.epoch+=1
   return {'ok':True,'speech':'Retained in history, not reopened.','seconds':.02}
  h.model=types.SimpleNamespace(call=call)
  await h.accept('Find the requested cars.',direct=True,request_id='b'*32)
  self.assertEqual(presented,[]);self.assertTrue(any(e['type']=='process.completed' for e in self.events))
 async def test_local_workspace_control_can_complete_while_general_is_occupied(self):
  h=self.host;started=asyncio.Event();release=asyncio.Event();effects=[]
  h.workspace=types.SimpleNamespace(visual={'displays':[{'key':'a'*20,'name':'DP-2'}],'panels':[{'id':'files','kind':'files'}]})
  async def accept(*a,**k):h.turn_running=True;started.set();await release.wait();h.turn_running=False
  async def operation(tool,args,generation,message):effects.append(args)
  h.accept=accept;h.direct_operation=operation;self.start(h.recognize_inputs(),h.turns())
  await h.command('text',text='a slow conversation');await started.wait()
  request=await h.command('text',text='move the files to DP2');await asyncio.wait_for(h.queue.join(),1)
  self.assertEqual(effects,[{'action':'visual','operation':'panel_move','panel':'files','display':'a'*20}]);self.assertTrue(h.turn_running)
  self.assertEqual(h.request_receipts[request['request_id']]['state'],'completed')
  release.set();await self.drain()
 async def test_presence_check_answers_without_waiting_for_or_cancelling_general(self):
  h=self.host;h.status.update(output_muted=True,listening=True);started=asyncio.Event();release=asyncio.Event();seen=[]
  async def accept(text,*a,**k):seen.append(text);h.turn_running=True;started.set();await release.wait();h.turn_running=False
  h.accept=accept;self.start(h.recognize_inputs(),h.turns())
  await h.command('text',text='A long enquiry');await started.wait()
  response=await h.command('text',text='Are you there?');await asyncio.wait_for(h.queue.join(),1)
  self.assertEqual(seen,['A long enquiry']);self.assertTrue(h.turn_running)
  self.assertEqual(h.request_receipts[response['request_id']]['state'],'completed')
  self.assertTrue(any(e['type']=='voice.answer' and e.get('id')==response['request_id'] for e in self.events))
  release.set();await self.drain()
 async def test_general_media_success_is_quiet_but_blocked_playback_and_complex_work_are_not(self):
  (Path(self.tmp.name)/'reports').mkdir()
  for success,other in [(True,False),(False,False),(True,True)]:
   h=self.host;h.status['output_muted']=True;h.workspace=types.SimpleNamespace(begin_turn=lambda ident,**kw:None,windows=[],epoch=0,development=None)
   async def call(value,on_event):
    await on_event({'event':'capability','stage':'tool.started','tool':'mcp.argos-workspace.media','action':'play'})
    await on_event({'event':'capability.result','tool':'mcp.argos-workspace.media','ok':success,'status':'playing' if success else 'autoplay_blocked'})
    if other:await on_event({'event':'capability','stage':'tool.started','tool':'mcp.argos-workspace.projects','action':'task_create'})
    return {'ok':True,'speech':'Done.' if success else 'Firefox blocked autoplay.','seconds':.01}
   h.model=types.SimpleNamespace(call=call);flags=[];original=m.SpeechPipeline
   class Pipeline(original):
    async def finish(self,final,**kwargs):flags.append(kwargs.get('speak_final',True));return await super().finish(final,**kwargs)
   with patch.object(m,'SpeechPipeline',Pipeline):await h.accept('Could you play it again?',direct=True)
   self.assertEqual(flags,[not(success and not other)])
 async def test_general_workspace_success_has_no_completion_caption_or_speech(self):
  (Path(self.tmp.name)/'reports').mkdir()
  for success,explanation in [(True,False),(False,False),(True,True)]:
   h=self.host;h.status['output_muted']=True;h.workspace=types.SimpleNamespace(begin_turn=lambda ident,**kw:None,windows=[],epoch=0,development=None)
   async def call(value,on_event):
    await on_event({'event':'capability','stage':'tool.started','tool':'mcp.argos-workspace.workspace','action':'clear'})
    await on_event({'event':'capability.result','tool':'mcp.argos-workspace.workspace','action':'clear','ok':success})
    await on_event({'event':'text.delta','text':'Workspace cleared.' if success else 'Could not clear the selected display.'})
    await on_event({'event':'text.boundary'})
    return {'ok':True,'speech':'Workspace cleared.' if success else 'Could not clear the selected display.','seconds':.01}
   h.model=types.SimpleNamespace(call=call);flags=[];original=m.SpeechPipeline;self.events.clear()
   class Pipeline(original):
    async def finish(self,final,**kwargs):flags.append(kwargs.get('speak_final',True));return await super().finish(final,**kwargs)
   with patch.object(m,'SpeechPipeline',Pipeline):await h.accept('Would you be so kind as to clear the workspace'+(' and explain why' if explanation else ''),direct=True)
   self.assertEqual(flags,[not(success and not explanation)])
   if success and not explanation:self.assertFalse(any(e['type'] in ['voice.answer','voice.delta'] for e in self.events))
 async def test_ignored_standby_noise_releases_transcribing_and_pure_wake_enters_listening(self):
  h=self.host;h.status.update(listening=True,dialogue_open=False,phase='standby')
  class STT:
   text='background noise'
   async def call(self,value):return {'text':self.text,'language':'en','language_probability':1}
  stt=STT();h.stt=stt;self.start(h.recognize_inputs())
  h.admit_input(b'fixture-one','voice');await asyncio.wait_for(h.queue.join(),1)
  self.assertEqual(h.status['phase'],'standby');self.assertFalse(h.status['dialogue_open']);self.assertEqual(h.recognized.qsize(),0)
  stt.text='Argos';h.admit_input(b'fixture-two','voice');await asyncio.wait_for(h.queue.join(),1)
  self.assertEqual(h.status['phase'],'listening');self.assertTrue(h.status['dialogue_open']);self.assertEqual(h.recognized.qsize(),0)
  self.assertEqual(sum(e['type']=='voice.wake' for e in self.events),1)
 async def test_speech_interruption_does_not_interrupt_model_or_tasks(self):
  h=self.host;interrupts=[];h.turn_running=True;h.model=types.SimpleNamespace(interrupt=lambda:interrupts.append('model'))
  self.start(h.recognize_inputs())
  await h.command('text',text='stop');await h.queue.join();self.assertEqual(interrupts,[])
  await h.command('text',text='cancel the current response');await h.queue.join();self.assertEqual(interrupts,['model'])
  self.assertFalse(any(e['type']=='voice.interrupted' for e in self.events))
 async def test_microphone_mute_suppresses_audio_without_cancelling_accepted_work(self):
  h=self.host;interrupts=[];h.turn_running=True;h.model=types.SimpleNamespace(interrupt=lambda:interrupts.append('model'))
  await h.listen(False)
  self.assertFalse(h.status['listening']);self.assertEqual(interrupts,[]);self.assertTrue(h.turn_running)
 async def test_transport_redelivery_is_distinct_from_another_human_request(self):
  h=self.host;ident='a'*32
  first=await h.command('text',text='open files',request_id=ident,request_epoch=h.status['input_epoch']);repeat=await h.command('text',text='open files',request_id=ident,request_epoch=h.status['input_epoch'])
  self.assertEqual(first,repeat);self.assertEqual(h.queue.qsize(),1)
  with self.assertRaises(ValueError):await h.command('text',text='close files',request_id=ident,request_epoch=h.status['input_epoch'])
  other=await h.command('text',text='open files');self.assertNotEqual(first['request_id'],other['request_id']);self.assertEqual(h.queue.qsize(),2)
 async def test_restart_reports_unfinished_foreground_delivery_without_replay(self):
  h=self.host;request=await h.command('text',text='private test content')
  restored=m.Conversation(self.events.append,text_only=True,session_id=h.sid)
  try:
   self.assertEqual(restored.request_receipts[request['request_id']]['state'],'interrupted')
   self.assertFalse(restored.request_receipts[request['request_id']]['effects_replayed'])
   self.assertFalse(hasattr(restored,'model'));self.assertFalse(restored.input_requests)
   restored.status['ready']=True;restored.queue=asyncio.Queue(maxsize=16)
   with self.assertRaises(ValueError):await restored.command('text',text='old delivery beyond receipt cache',request_id='b'*32,request_epoch=h.status['input_epoch'])
  finally:restored.loop.close()

 async def test_background_notice_waits_for_foreground_and_respects_mute(self):
  h=self.host;owned_loop=h.loop;h.loop=asyncio.get_running_loop()
  try:
   h.status.update(listening=True,output_muted=False,speech_ready=True);h.turn_running=True
   value={'project':'p_test','task_id':'t_test','run_id':1,'artifacts':[{'path':'model.glb'}],'capability':'design.blender','task_status':'review'}
   h.notify_native(value);h.notify_native(value);await asyncio.sleep(0)
   self.assertEqual(len(h.notices),1);self.assertIsNone(h.notice_task)
   spoken=[]
   class Pipeline:
    def __init__(self,host,generation,language,**kwargs):self.kwargs=kwargs
    async def finish(self,text):spoken.append((text,self.kwargs));return {}
    async def cancel(self):pass
   (Path(self.tmp.name)/'reports').mkdir(exist_ok=True)
   with patch.object(m,'SpeechPipeline',Pipeline):
    h.turn_running=False;h.schedule_notice();await h.notice_task
   self.assertEqual(spoken,[('Your model is ready for review.',{'event_type':'voice.notice.delta'})])
   h.status['output_muted']=True;h.notify_native(value);await asyncio.sleep(0)
   self.assertFalse(h.notices);self.assertEqual(len(spoken),1)
  finally:h.loop=owned_loop

if __name__=='__main__':unittest.main()
