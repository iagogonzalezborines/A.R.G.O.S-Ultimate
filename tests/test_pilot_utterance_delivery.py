"""Voice ingress regressions without microphone, inference, GPU or speaker access."""
import asyncio
import base64
import importlib
from pathlib import Path
import signal
import struct
import sys
import tempfile
import types
import unittest
from unittest.mock import patch

P=Path(__file__).resolve().parents[1]/'experiments/hermes-pilot'
sys.path.insert(0,str(P))
pkg=types.ModuleType('utterance_delivery_test');pkg.__path__=[str(P/'ui-workbench/runtime')];sys.modules[pkg.__name__]=pkg
m=importlib.import_module(pkg.__name__+'.conversation')
from argos.wake import Endpoint

class UtteranceDeliveryTests(unittest.IsolatedAsyncioTestCase):
 async def asyncSetUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
  self.root=patch.object(m,'ROOT',Path(self.tmp.name));self.root.start();self.addCleanup(self.root.stop)
  self.events=[];self.h=m.Conversation(self.events.append,text_only=True,session_id='utterance-delivery-test')
  self.h.queue=asyncio.Queue(maxsize=16);self.h.recognized=asyncio.Queue(maxsize=16)
  self.h.status.update(ready=True,listening=True,dialogue_open=True,output_muted=True)
  self.tasks=[]
 async def asyncTearDown(self):
  for task in self.tasks+self.h.tasks:task.cancel()
  await asyncio.gather(*(self.tasks+self.h.tasks),return_exceptions=True)
  await self.h.stop_player();self.h.loop.close()
 def ingress(self):self.tasks.append(asyncio.create_task(self.h.recognize_inputs()))
 async def test_simple_compound_executes_without_model_or_tts_success_receipt(self):
  calls=[];speech=[]
  async def tts(value,on_event):speech.append(value['text']);return {'ok':True}
  async def model(*args,**kwargs):raise AssertionError('Routine command must not call General')
  self.h.tts=types.SimpleNamespace(call=tts);self.h.model=types.SimpleNamespace(call=model)
  self.h.status.update(output_muted=False,speech_ready=True)
  self.h.workspace=types.SimpleNamespace(visual={'main':{'id':'main','display':'a'*20}},windows=[],request=lambda request:calls.append(request) or {'ok':True})
  await self.h.accept('clear workspace and maximize',direct=True,generation=self.h.generation)
  self.assertEqual(len(calls),1);self.assertEqual(calls[0]['arguments']['action'],'layout')
  self.assertEqual(speech,[]);self.assertFalse(any(e['type']=='voice.answer' for e in self.events))
 async def test_general_layout_success_is_silent_but_failure_and_requested_explanation_are_spoken(self):
  (Path(self.tmp.name)/'reports').mkdir()
  speech=[]
  async def tts(value,on_event):speech.append(value['text']);return {'ok':True}
  self.h.tts=types.SimpleNamespace(call=tts);self.h.status.update(output_muted=False,speech_ready=True)
  self.h.workspace=types.SimpleNamespace(visual={},windows=[],epoch=0,begin_turn=lambda *a,**k:None,end_turn=lambda *a:None)
  for ok,explain in [(True,False),(False,False),(True,True)]:
   with self.subTest(ok=ok,explain=explain):
    speech.clear();self.events.clear()
    async def model(value,on_event):
     await on_event({'event':'capability','stage':'tool.started','tool':'mcp.argos-workspace.workspace','action':'layout'})
     await on_event({'event':'capability.result','tool':'mcp.argos-workspace.workspace','action':'layout','ok':ok})
     answer='The compositor rejected the second step.' if not ok else 'The selected panels are closed and the main window is fullscreen.'
     await on_event({'event':'text.delta','text':answer});await on_event({'event':'text.boundary'})
     return {'ok':True,'speech':answer,'seconds':.01}
    self.h.model=types.SimpleNamespace(call=model)
    await self.h.accept('Tidy the selected panels and expand the main window'+(' and explain the result' if explain else ''),direct=True,generation=self.h.generation)
    self.assertEqual(bool(speech),not ok or explain)
    self.assertEqual(any(e['type']=='voice.answer' for e in self.events),not ok or explain)
 async def test_duration_segments_form_one_request_and_independent_utterances_stay_separate(self):
  calls=[]
  async def stt(value):
   part=base64.b64decode(value['pcm']).decode();calls.append(part)
   return {'text':{'first':'Argos implement a small','second':'application with search','third':'and retain the data','next':'Argos how are you doing'}[part],'seconds':.01,'language':'en','language_probability':1}
  self.h.stt=types.SimpleNamespace(call=stt);self.ingress()
  first=self.h.admit_voice_segment(b'first','one')
  self.h.admit_voice_segment(b'second','one');await self.h.queue.join()
  self.assertTrue(self.h.recognized.empty())
  self.h.admit_voice_segment(b'third','one');self.h.end_voice_group('one')
  row=await asyncio.wait_for(self.h.recognized.get(),1)
  self.assertEqual(row[0],'implement a small application with search and retain the data');self.assertEqual(row[1],first)
  self.assertEqual(row[-1]['segments'],3);self.h.recognized.task_done()
  self.h.admit_voice_segment(b'next','two');self.h.end_voice_group('two')
  row=await asyncio.wait_for(self.h.recognized.get(),1);self.h.recognized.task_done()
  self.assertEqual(row[0],'how are you doing');self.assertEqual(calls,['first','second','third','next'])
 async def test_failed_segment_rejects_whole_utterance_without_dispatching_partial_text(self):
  async def stt(value):
   if base64.b64decode(value['pcm'])==b'bad':raise RuntimeError('fixture recognizer failure')
   return {'text':'Argos change the plan'}
  self.h.stt=types.SimpleNamespace(call=stt);self.ingress()
  first=self.h.admit_voice_segment(b'good','one');self.h.admit_voice_segment(b'bad','one');self.h.admit_voice_segment(b'also','one');self.h.end_voice_group('one')
  await self.h.queue.join()
  self.assertTrue(self.h.recognized.empty());self.assertFalse(self.h.input_requests);self.assertFalse(self.h.voice_groups)
  self.assertIn(self.h.request_receipts[first]['state'],{'rejected','failed'})
  self.assertTrue(any(e.get('error') and e['type']=='voice.caption' for e in self.events))
 async def test_bare_wake_plays_local_ack_without_queuing_a_turn(self):
  self.h.status.update(dialogue_open=False,phase='standby',output_muted=False)
  self.h.wake_reply_pcm=b'private-ack-fixture'
  acknowledgments=[]
  async def acknowledge(host,pcm,generation):
   acknowledgments.append((host,pcm,generation))
  async def stt(value):
   text={'wake':'Argos.','inline':'Argos, show my projects.'}[base64.b64decode(value['pcm']).decode()]
   return {'text':text,'language':'en','seconds':.01}
  self.h.stt=types.SimpleNamespace(call=stt)
  with patch.object(m,'play_wake_reply',acknowledge):
   self.ingress()
   self.h.admit_voice_segment(b'wake','wake');self.h.end_voice_group('wake')
   await asyncio.wait_for(self.h.queue.join(),1)
   await self.h.wake_reply_task
   self.assertEqual(acknowledgments,[(self.h,self.h.wake_reply_pcm,0)])
   self.assertTrue(self.h.recognized.empty())
   self.assertTrue(self.h.status['dialogue_open'])
   self.assertEqual([e.get('reply') for e in self.events if e['type']=='voice.wake'],['Sir.'])
   self.assertFalse(any(e.get('phase')=='transcribing' for e in self.events))
   self.h.status['dialogue_open']=False
   self.h.admit_voice_segment(b'inline','inline');self.h.end_voice_group('inline')
   row=await asyncio.wait_for(self.h.recognized.get(),1)
   self.h.recognized.task_done()
   self.assertEqual(row[0],'show my projects.')
   self.assertEqual(len(acknowledgments),1)
 async def test_disconnected_recognizer_recovers_without_replaying_audio(self):
  self.h.status.update(recognition_ready=True,listening=True,dialogue_open=True)
  decoded=[];recovery=asyncio.Event();resume=asyncio.Event()
  async def stt(value):
   decoded.append(base64.b64decode(value['pcm']))
   raise m.WorkerConnectionError('recognition')
  async def retry_audio():recovery.set();await resume.wait()
  self.h.stt=types.SimpleNamespace(call=stt);self.h.retry_audio=retry_audio
  self.ingress()
  self.h.admit_voice_segment(b'first','one');self.h.end_voice_group('one')
  await asyncio.wait_for(recovery.wait(),1)
  self.assertFalse(self.h.status['recognition_ready'])
  self.h.admit_voice_segment(b'stale','two');self.h.end_voice_group('two')
  await asyncio.wait_for(self.h.queue.join(),1)
  self.assertEqual(decoded,[b'first']);self.assertTrue(self.h.recognized.empty())
  resume.set()
 async def test_capture_cap_joins_segments_but_short_pause_does_not_end_intervention(self):
  voice=struct.pack('<320h',*([900]*320));silence=bytes(640)
  frames=iter([voice]*700+[silence]*45+[voice]*1350+[silence]*55)
  record=types.SimpleNamespace(returncode=None)
  async def readexactly(size):
   try:return next(frames)
   except StopIteration:record.returncode=0;raise asyncio.IncompleteReadError(b'',size)
  record.stdout=types.SimpleNamespace(readexactly=readexactly);self.h.record=record
  chunks=[]
  async def stt(value):
   chunks.append(len(base64.b64decode(value['pcm'])));return {'text':'Argos plan' if len(chunks)==1 else 'additional requirements','language':'en'}
  self.h.stt=types.SimpleNamespace(call=stt);self.ingress();await self.h.capture()
  row=await asyncio.wait_for(self.h.recognized.get(),1);self.h.recognized.task_done()
  self.assertEqual(row[-1]['segments'],3);self.assertEqual(len(chunks),3);self.assertTrue(self.h.recognized.empty())
  self.assertTrue(all(n<=640000 for n in chunks))
 async def test_unconfirmed_voice_pauses_owned_player_without_cancelling_model_result(self):
  signals=[];self.h.player=types.SimpleNamespace(returncode=None,send_signal=signals.append)
  self.h.speaking=True;self.h.pause_player();self.h.pause_player()
  self.assertEqual(signals,[signal.SIGSTOP]);self.assertEqual(self.h.generation,0)
  self.h.resume_player();self.assertEqual(signals,[signal.SIGSTOP,signal.SIGCONT]);self.assertEqual(self.h.generation,0)
  self.h.player=None;self.h.speaking=False
 async def test_empty_recognition_resumes_paused_player_without_invalidating_answer(self):
  signals=[];self.h.player=types.SimpleNamespace(returncode=None,send_signal=signals.append)
  self.h.speaking=True;self.h.pause_player()
  async def stt(value):return {'text':'','language':'en'}
  self.h.stt=types.SimpleNamespace(call=stt);self.ingress()
  self.h.admit_voice_segment(b'noise','noise');self.h.end_voice_group('noise')
  for _ in range(12):await asyncio.sleep(0)
  self.assertEqual(signals,[signal.SIGSTOP,signal.SIGCONT]);self.assertEqual(self.h.generation,0)
  self.assertTrue(self.h.recognized.empty());self.h.player=None;self.h.speaking=False
 @unittest.skipUnless(sys.platform.startswith('linux'),'Linux process lifecycle')
 async def test_capture_cannot_repause_owned_child_during_termination(self):
  code='import signal,time,sys\ndef stop(*a):\n print("terminating",flush=True);time.sleep(.15);sys.exit(0)\nsignal.signal(signal.SIGTERM,stop)\nprint("ready",flush=True)\nwhile True:time.sleep(1)\n'
  process=await asyncio.create_subprocess_exec(sys.executable,'-c',code,stdout=asyncio.subprocess.PIPE)
  await process.stdout.readline();self.h.player=process;self.h.speaking=True
  task=asyncio.create_task(self.h.stop_player())
  try:
   await asyncio.wait_for(process.stdout.readline(),1)
   self.h.pause_player()  # Capture starts while the termination handler drains.
   await asyncio.wait_for(asyncio.shield(task),.7)
   self.assertIsNone(self.h.player);self.assertIsNone(self.h.paused_player);self.assertFalse(self.h.speaking)
  finally:
   if process.returncode is None:process.send_signal(signal.SIGCONT);process.kill()
   await process.wait();await asyncio.gather(task,return_exceptions=True)
 @unittest.skipUnless(sys.platform.startswith('linux'),'Linux process lifecycle')
 async def test_paused_owned_child_resumes_and_terminates_without_touching_other_processes(self):
  process=await asyncio.create_subprocess_exec(sys.executable,'-c','import time;time.sleep(30)')
  self.h.player=process;self.h.speaking=True
  try:
   self.h.pause_player()
   for _ in range(50):
    if Path(f'/proc/{process.pid}/stat').read_text().split(') ',1)[1].startswith('T'):break
    await asyncio.sleep(.002)
   self.assertTrue(Path(f'/proc/{process.pid}/stat').read_text().split(') ',1)[1].startswith('T'))
   await asyncio.wait_for(self.h.stop_player(),1)
   self.assertIsNotNone(process.returncode);self.assertIsNone(self.h.paused_player)
  finally:
   if process.returncode is None:process.kill();await process.wait()
 async def test_slow_media_io_does_not_hold_general_and_failure_is_reported_once(self):
  import threading
  release=threading.Event();calls=[];answered=asyncio.Event()
  def request(value):calls.append(value);release.wait(2);return {'ok':False,'status':'autoplay_blocked','message':'Firefox blocked autoplay.'}
  self.h.workspace=types.SimpleNamespace(request=request,visual={})
  async def accept(text,*args,**kwargs):answered.set()
  self.h.accept=accept;self.ingress();self.tasks.append(asyncio.create_task(self.h.turns()))
  try:
   media=await self.h.command('text',text='Also, while you do that, play Back in Black by AC-DC, please.')
   await asyncio.wait_for(self.h.queue.join(),1)
   await self.h.command('text',text='How are you?');await asyncio.wait_for(answered.wait(),1)
   self.assertFalse(self.h.media_task.done());self.assertEqual(len(calls),1)
   release.set();await self.h.media_task
   self.assertEqual(self.h.request_receipts[media['request_id']]['state'],'failed')
   self.assertEqual(sum(e.get('error') is True and e.get('id')==media['request_id'] for e in self.events),1)
  finally:release.set()
 def test_endpoint_preserves_legacy_defaults_and_explicit_end_reason(self):
  v=struct.pack('<320h',*([900]*320));e=Endpoint()
  for _ in range(8):e.feed(v)
  for _ in range(39):self.assertIsNone(e.feed(bytes(640)))
  self.assertIsNotNone(e.feed(bytes(640)));self.assertEqual(e.last_end,'silence')
  e=Endpoint(max_frames=50)
  for _ in range(49):self.assertIsNone(e.feed(v))
  self.assertIsNotNone(e.feed(v));self.assertEqual(e.last_end,'limit')

if __name__=='__main__':unittest.main()
