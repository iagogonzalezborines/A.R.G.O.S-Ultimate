"""PCM scheduling and semantic chunking without audio devices or model inference."""
import asyncio,base64,importlib,sys,types,unittest
from pathlib import Path
P=Path(__file__).resolve().parents[1]/'experiments/hermes-pilot/ui-workbench/runtime'
pkg=types.ModuleType('pilot_speech_flow');pkg.__path__=[str(P)];sys.modules[pkg.__name__]=pkg
m=importlib.import_module(pkg.__name__+'.speech_pipeline')
class SpeechFlowTests(unittest.IsolatedAsyncioTestCase):
 async def test_provider_failure_keeps_text_and_allows_next_utterance_without_replay(self):
  host,calls,packets,events=self.host()
  class Offline:
   async def call(self,value,on_event):return {'ok':False,'code':'speech_provider','provider':'fish','status':503}
  host.tts=Offline();p=m.SpeechPipeline(host,1,'en');metrics=await p.finish('Your requested action is complete.')
  self.assertEqual(metrics['audio_error'],'speech_provider');self.assertIn('action is complete',p.raw)
  self.assertTrue(host.status['speech_ready']);self.assertFalse(host.status['speech_service_available'])
  class Online:
   async def call(self,value,on_event):
    calls.append(value['text']);await on_event({'event':'audio.chunk','pcm':base64.b64encode(b'\x01\x00'*240).decode(),'rate':24000,'seconds':.01});return {'ok':True,'provider':'fish'}
  host.tts=Online();p=m.SpeechPipeline(host,1,'en');await p.finish('The next answer works.')
  self.assertEqual(calls,['The next answer works.']);self.assertTrue(host.status['speech_service_available']);self.assertIsNone(host.status['audio_error'])
 async def test_quota_uses_ready_local_voice_only_if_no_fish_audio_was_delivered(self):
  pcm=b'\x01\x00'*240
  for partial in (False,True):
   with self.subTest(partial=partial):
    host,calls,packets,_=self.host();remote_calls=[];received=asyncio.Event();fallbacks=[]
    local=host.tts
    async def write(stream,chunk):packets.append(chunk);received.set()
    async def stop():pass
    host.write_pcm=write;host.stop_player=stop
    class Quota:
     async def call(self,value,on_event):
      remote_calls.append(value['text'])
      if partial:
       await on_event({'event':'audio.chunk','pcm':base64.b64encode(pcm).decode(),'rate':24000,'seconds':.01})
       await received.wait()
      return {'ok':False,'code':'speech_provider','provider':'fish','status':402}
    def switch(reason):
     fallbacks.append(reason);host.tts=local;host.speech_provider='pocket';return True
    host.tts=Quota();host.speech_provider='fish';host.local_speech_fallback=switch
    first=m.SpeechPipeline(host,1,'en')
    metrics=await asyncio.wait_for(first.finish('This is the written answer.'),.5)
    self.assertEqual(remote_calls,['This is the written answer.'])
    self.assertEqual(first.raw,'This is the written answer.')
    self.assertEqual(fallbacks,[402])
    if partial:
     self.assertEqual(metrics['chunks'][0]['stop_reason'],'partial_speech')
     self.assertEqual(calls,[])
    else:
     self.assertEqual(metrics['chunks'][0]['provider'],'pocket')
     self.assertEqual(calls,['This is the written answer.'])
    fresh=m.SpeechPipeline(host,1,'en');await fresh.finish('This is the next answer.')
    self.assertEqual(calls.count('This is the next answer.'),1)
 async def test_slow_fish_uses_ready_pocket_for_one_reply_only(self):
  host,local_calls,packets,_=self.host();remote_calls=[]
  local=host.tts;local.process=types.SimpleNamespace(returncode=None)
  host.pocket_worker=local;host.pocket_ready={'ready':True};host.speech_provider='fish'
  class Fish:
   async def call(self,value,on_event):
    remote_calls.append(value)
    if len(remote_calls)==1:return {'ok':False,'code':'speech_provider','status':'first_audio_timeout'}
    await on_event({'event':'audio.chunk','pcm':base64.b64encode(b'\x02\x00'*240).decode(),'rate':24000})
    return {'ok':True,'provider':'fish'}
  host.tts=Fish();p=m.SpeechPipeline(host,1,'en')
  await p.feed('Yes, sir. The rest of the answer follows.')
  metrics=await p.finish('Yes, sir. The rest of the answer follows.')
  self.assertEqual(local_calls,['Yes, sir.','The rest of the answer follows.'])
  self.assertEqual([v['text'] for v in remote_calls],['Yes, sir.'])
  self.assertTrue(remote_calls[0]['fast_fallback']);self.assertTrue(remote_calls[0]['quick_start'])
  self.assertEqual([c['provider'] for c in metrics['chunks']],['pocket','pocket'])
  self.assertEqual(metrics['chunks'][0]['fallback'],'first_audio_timeout')
  self.assertEqual(host.speech_provider,'fish')
  self.assertEqual([p for p in packets if p!='drained'],[b'\x01\x00'*240]*2)
  p=m.SpeechPipeline(host,1,'en');metrics=await p.finish('Fish is back.')
  self.assertEqual(metrics['chunks'][0]['provider'],'fish')
  self.assertEqual([v['text'] for v in remote_calls],['Yes, sir.','Fish is back.'])
 async def test_no_latency_fallback_without_live_pocket_or_after_existing_pcm(self):
  for partial in (False,True):
   with self.subTest(partial=partial):
    host,local_calls,_,_=self.host();requests=[]
    host.pocket_worker=host.tts;host.pocket_worker.process=types.SimpleNamespace(returncode=None if partial else 1)
    host.pocket_ready={'ready':True};host.speech_provider='fish'
    class Fish:
     async def call(self,value,on_event):
      requests.append(value)
      if not partial:return {'ok':True,'provider':'fish'}
      await on_event({'event':'audio.chunk','pcm':base64.b64encode(b'\x02\x00'*240).decode(),'rate':24000})
      return {'ok':False,'code':'speech_provider','status':'first_audio_timeout'}
    host.tts=Fish();p=m.SpeechPipeline(host,1,'en');metrics=await p.finish('A written answer is available.')
    self.assertFalse(local_calls)
    if partial:self.assertEqual(metrics['chunks'][0]['stop_reason'],'partial_speech')
    else:self.assertNotIn('fast_fallback',requests[0])
 async def test_interrupt_stops_the_actual_local_fallback_worker(self):
  host,_,packets,_=self.host();started=asyncio.Event();interrupted=[]
  class Fish:
   async def call(self,value,on_event):return {'ok':False,'code':'speech_provider','status':'first_audio_timeout'}
   def interrupt(self):interrupted.append('fish')
  class Pocket:
   process=types.SimpleNamespace(returncode=None)
   async def call(self,value,on_event):
    started.set()
    await asyncio.sleep(10)
   def interrupt(self):interrupted.append('pocket')
  host.pocket_worker=Pocket();host.pocket_ready={'ready':True};host.speech_provider='fish';host.tts=Fish()
  p=m.SpeechPipeline(host,1,'en');finish=asyncio.create_task(p.finish('A written answer is available.'))
  await asyncio.wait_for(started.wait(),.5)
  await asyncio.wait_for(p.cancel(),.5)
  self.assertTrue((await asyncio.wait_for(finish,.5))['speech_interrupted'])
  self.assertEqual(interrupted,['pocket']);self.assertFalse(packets)
 def host(self):
  packets=[];calls=[];events=[]
  class TTS:
   async def call(self,value,on_event):
    calls.append(value['text']);await asyncio.sleep(.002)
    await on_event({'event':'audio.chunk','pcm':base64.b64encode(b'\x01\x00'*240).decode(),'rate':24000,'seconds':.01,'cache_hit':False});return {'ok':True}
  class Host:
   generation=1;mute=False;speaking=False;turn_running=False;tts=TTS();status={'output_muted':False,'speech_ready':True,'listening':True,'dialogue_open':True}
   def emit(self,event):events.append(event)
   def state(self,*args,**kwargs):self.status={**self.status,**kwargs}
   async def start_pcm(self,*args):return object()
   async def write_pcm(self,stream,pcm):packets.append(pcm)
   async def finish_pcm(self,*args):packets.append('drained')
   async def stop_player(self):pass
  return Host(),calls,packets,events
 async def test_first_complete_sentence_starts_without_waiting_for_240_characters(self):
  host,calls,packets,events=self.host();p=m.SpeechPipeline(host,1,'en')
  text='I found the requested comparison, and the original sources remain available for you to inspect in the workspace. '
  self.assertLess(len(text),240);await p.feed(text)
  for _ in range(20):
   if calls:break
   await asyncio.sleep(.001)
  self.assertEqual(calls,[text.strip()]);await p.finish(text)
 async def test_ordinary_reply_starts_on_a_short_complete_sentence(self):
  host,calls,packets,events=self.host();requests=[]
  synthesize=host.tts.call
  async def call(value,on_event):
   requests.append(value)
   return await synthesize(value,on_event)
  host.tts.call=call
  p=m.SpeechPipeline(host,1,'en')
  first='Yes, sir. '
  rest='The browser on the left shows the dashboard, with the navigation visible along the left side of the window. '
  await p.feed(first)
  await p.feed(rest)
  for _ in range(20):
   if calls:break
   await asyncio.sleep(.001)
  self.assertEqual(calls,[first.strip()])
  self.assertTrue(requests[0]['quick_start'])
  await p.finish(first+rest)
  self.assertEqual(calls,[first.strip(),rest.strip()])
  self.assertNotIn('quick_start',requests[1])
 async def test_guard_stops_bad_utterance_without_disabling_next_turn(self):
  host,calls,packets,events=self.host()
  class BadTTS:
   async def call(self,value,on_event):
    for _ in range(3):await on_event({'event':'audio.chunk','pcm':base64.b64encode(b'\x01\x00'*240).decode(),'rate':24000,'seconds':.01})
    return {'ok':False,'code':'speech_guard','reason':'duration_limit'}
  host.tts=BadTTS();p=m.SpeechPipeline(host,1,'en');metrics=await p.finish('An intact public answer.')
  self.assertEqual(metrics['audio_error'],'speech_guard');self.assertEqual(p.raw,'An intact public answer.')
  self.assertTrue(host.status['speech_ready']);self.assertEqual(metrics['chunks'][0]['stop_reason'],'duration_limit')
  host.tts=self.host()[0].tts;p=m.SpeechPipeline(host,1,'en');metrics=await p.finish('The next turn works.')
  self.assertIsNotNone(metrics['first_substantive_audio_ready_seconds'])
 async def test_cancel_with_full_audio_queue_has_no_deadlock(self):
  host,calls,packets,events=self.host();blocked=asyncio.Event();generated=[]
  async def write(*args):await blocked.wait()
  host.write_pcm=write
  class FastTTS:
   def interrupt(self):pass
   async def call(self,value,on_event):
    for i in range(100):
     generated.append(i);await on_event({'event':'audio.chunk','pcm':base64.b64encode(b'\x01\x00'*240).decode(),'rate':24000,'seconds':.01})
    return {'ok':True}
  host.tts=FastTTS();p=m.SpeechPipeline(host,1,'en');await p.feed('An ongoing answer.');await p.boundary();await asyncio.sleep(.02)
  self.assertLess(len(generated),15);self.assertLessEqual(p.audio.qsize(),6)
  await asyncio.wait_for(p.cancel(),.5)
 async def test_speech_interruption_releases_finish_and_preserves_next_turn(self):
  host,_,_,_=self.host();blocked=asyncio.Event()
  async def write(*args):await blocked.wait();raise BrokenPipeError()
  async def stop():blocked.set()
  host.write_pcm=write;host.stop_player=stop
  class FastTTS:
   def interrupt(self):pass
   async def call(self,value,on_event):
    for _ in range(100):await on_event({'event':'audio.chunk','pcm':base64.b64encode(b'\x01\x00'*240).decode(),'rate':24000,'seconds':.01})
    return {'ok':True}
  host.tts=FastTTS();p=m.SpeechPipeline(host,1,'en');finish=asyncio.create_task(p.finish('An ongoing reply.'))
  for _ in range(100):
   if p.audio.full():break
   await asyncio.sleep(.001)
  self.assertTrue(p.audio.full())
  conversation=importlib.import_module(pkg.__name__+'.conversation')
  await conversation.Conversation.interrupt_speech(host)
  metrics=await asyncio.wait_for(finish,.5)
  self.assertTrue(metrics['speech_interrupted']);self.assertFalse(host.speech_pipelines)
  fresh,_,_,_=self.host();p=m.SpeechPipeline(fresh,1,'en')
  self.assertIsNotNone((await p.finish('The next reply works.'))['first_substantive_audio_ready_seconds'])
 async def test_failed_playback_does_not_leave_synthesis_waiting_for_queue_space(self):
  host,_,_,_=self.host()
  async def write(*args):raise BrokenPipeError()
  host.write_pcm=write
  class FastTTS:
   async def call(self,value,on_event):
    for _ in range(100):await on_event({'event':'audio.chunk','pcm':base64.b64encode(b'\x01\x00'*240).decode(),'rate':24000,'seconds':.01})
    return {'ok':True}
  host.tts=FastTTS();p=m.SpeechPipeline(host,1,'en')
  with self.assertRaises(BrokenPipeError):await asyncio.wait_for(p.finish('Keep the written answer.'),.5)
  self.assertTrue(p.synthesis.done());self.assertIn('written answer',p.raw)
 async def test_long_reply_starts_at_complete_thought_before_message_end(self):
  host,calls,packets,events=self.host();p=m.SpeechPipeline(host,1,'en')
  first='The comparison is ready, with all the evidence kept in the workspace for inspection and the uncertain details labelled clearly. '
  rest='The next section contains the individual tradeoffs and the original references, so you can inspect the details at your own pace. '
  await p.feed(first+rest)
  for _ in range(20):
   if calls:break
   await asyncio.sleep(.001)
  self.assertTrue(calls);self.assertTrue(calls[0].endswith('.'));self.assertNotIn('next section',calls[0])
  final=' It costs €1,234.50.';await p.feed(final);metrics=await p.finish(first+rest+final)
  self.assertIn('one thousand two hundred thirty four euros and fifty cents',calls[-1]);self.assertEqual(p.raw,first+rest+final)
  self.assertIsNotNone(metrics['first_substantive_audio_ready_seconds']);self.assertEqual(packets[-1],'drained')
 async def test_acknowledgment_is_measured_separately_from_useful_audio(self):
  host,calls,packets,events=self.host();p=m.SpeechPipeline(host,1,'en');await p.acknowledge();await asyncio.sleep(.01)
  await p.feed('Your result is ready.');metrics=await p.finish('Your result is ready.')
  self.assertGreater(metrics['first_substantive_audio_ready_seconds'],metrics['first_audio_ready_seconds'])
  self.assertGreater(metrics['first_substantive_playback_start_seconds'],metrics['first_playback_start_seconds']);self.assertEqual(packets[-1],'drained')
 async def test_quiet_success_drains_initial_receipt_without_speaking_completion(self):
  host,calls,packets,events=self.host();p=m.SpeechPipeline(host,1,'en');await p.acknowledge()
  metrics=await p.finish('The song is now playing.',speak_final=False)
  self.assertEqual(calls,['Certainly.']);self.assertIsNone(metrics['first_substantive_audio_ready_seconds']);self.assertEqual(packets[-1],'drained')
  self.assertIn('The song is now playing.',p.raw)
if __name__=='__main__':unittest.main()
