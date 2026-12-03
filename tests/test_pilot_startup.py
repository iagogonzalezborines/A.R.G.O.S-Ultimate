"""Real child failure diagnostics and independent audio readiness, without audio/model use."""
import asyncio
import importlib
import json
from pathlib import Path
import sys
import tempfile
import types
import unittest
from unittest.mock import patch
from types import SimpleNamespace

ROOT=Path(__file__).resolve().parents[1]/'experiments/hermes-pilot'
sys.path.insert(0,str(ROOT))
package=types.ModuleType('argos_startup_tests');package.__path__=[str(ROOT/'ui-workbench/runtime')]
sys.modules[package.__name__]=package
runtime=importlib.import_module('argos_startup_tests.conversation')
from argos_startup_tests.startup import StartupTrace,release_ready,stderr_summary


class StartupTests(unittest.IsolatedAsyncioTestCase):
    def test_temporary_recognition_cpu_expires_with_boot(self):
        from argos_startup_tests.machine import recognition_device
        with tempfile.TemporaryDirectory() as temp:
            marker=Path(temp)/'override';boot=Path(temp)/'boot'
            boot.write_text('first-boot')
            self.assertEqual(recognition_device('cuda',marker,boot),'cuda')
            marker.write_text('first-boot')
            self.assertEqual(recognition_device('cuda',marker,boot),'cpu')
            boot.write_text('another-boot')
            self.assertEqual(recognition_device('cuda',marker,boot),'cuda')

    async def test_remote_voice_fallback_is_one_background_load_without_replaying_speech(self):
        loading=asyncio.Event();release=asyncio.Event();closed=[];calls=[]
        class Local:
            def __init__(self,*a,**kw):pass
            async def start(self):loading.set();await release.wait();return {'ready':True,'streaming':True,'engine_pin':'local'}
            async def close(self):pass
            async def call(self,*args,**kwargs):calls.append(args)
        class Remote:
            async def close(self):closed.append('remote')
        with tempfile.TemporaryDirectory() as directory,patch.object(runtime,'ROOT',Path(directory)),patch.object(runtime,'USER_HOME',Path(directory)),patch.object(runtime,'Worker',Local),patch.object(runtime,'SPEECH_LOCAL_FALLBACK',True):
            host=runtime.Conversation(lambda e:None,session_id='fallback-test');host.speech_provider='fish';host.speech_env={};host.tts=Remote();host.status['recognition_ready']=True
            try:
                self.assertTrue(host.local_speech_fallback(402));self.assertFalse(host.status['speech_ready']);self.assertTrue(host.status['audio_preparing'])
                self.assertFalse(host.local_speech_fallback(402));await loading.wait();self.assertEqual(closed,['remote'])
                host.status['output_muted']=True;release.set();await asyncio.gather(*host.tasks)
                self.assertTrue(host.status['speech_ready']);self.assertTrue(host.status['voice_ready']);self.assertFalse(host.status['audio_preparing']);self.assertTrue(host.status['output_muted'])
                self.assertEqual(host.status['speech_provider'],'qwen');self.assertEqual(calls,[])
            finally:
                for task in host.tasks:task.cancel()
                await asyncio.gather(*host.tasks,return_exceptions=True);host.loop.close()
    async def test_missing_fish_credential_starts_local_voice_and_preserves_recognition(self):
        class Recognition:
            name='recognition'
            async def start(self,stage):return {'startup_seconds':.01}
        class Fish:
            name='speech'
            async def start(self,stage):
                raise runtime.WorkerStartupError('speech','unavailable',{'code':'speech_credential'})
            async def close(self):pass
        class Pocket:
            async def start(self):return {'streaming':True,'engine_pin':'pocket'}
            async def close(self):pass
        with tempfile.TemporaryDirectory() as directory,patch.object(runtime,'ROOT',Path(directory)),patch.object(runtime,'SPEECH_LOCAL_FALLBACK',True):
            host=runtime.Conversation(lambda event:None,no_capture=True,session_id='fish-startup-fallback')
            pocket=Pocket();host.speech_provider='fish';host.tts=Fish();host.stt=Recognition()
            host.make_speech_worker=lambda provider: pocket
            async def stage(name,value):pass
            try:
                await host.prepare_audio(stage)
                await host.speech_recovery
                self.assertIs(host.tts,pocket)
                self.assertTrue(host.status['recognition_ready'])
                self.assertTrue(host.status['voice_ready'])
                self.assertFalse(host.status['fish_service_available'])
                self.assertEqual(host.status['speech_fallback_reason'],'credentials')
                self.assertEqual(host.status['speech_provider'],'pocket')
                self.assertEqual(host.status['startup_failures'],[])
            finally:
                tasks=tuple(host.tasks)
                for task in tasks:task.cancel()
                await asyncio.gather(*tasks,return_exceptions=True)
                host.loop.close()
    async def test_recognition_opens_capture_before_speech_load_and_respects_later_mute(self):
        speech_loading=asyncio.Event();finish_speech=asyncio.Event();order=[]
        class FakeWorker:
            def __init__(self,*a,name='worker',**kw):self.name=name
            async def start(self,stage):
                order.append(self.name)
                if self.name=='speech':speech_loading.set();await finish_speech.wait()
                return {'ready':True,'codex_ready':True,'startup_seconds':.01}
            async def close(self):pass
        with tempfile.TemporaryDirectory() as directory,patch.object(runtime,'ROOT',Path(directory)),patch.object(runtime,'Worker',FakeWorker):
            host=runtime.Conversation(lambda e:None,session_id='early-capture-test')
            async def listen(enabled):host.capture_requested=enabled;host.status.update(listening=enabled,phase='standby' if enabled else 'off');order.append('capture-on' if enabled else 'capture-off')
            host.listen=listen;task=asyncio.create_task(host.prepare())
            try:
                await speech_loading.wait();self.assertTrue(host.status['ready']);self.assertTrue(host.status['recognition_ready']);self.assertTrue(host.status['listening']);self.assertFalse(host.status['speech_ready'])
                self.assertEqual(order,['codex','recognition','capture-on','speech'])
                await host.listen(False);finish_speech.set();await task
                self.assertFalse(host.status['listening']);self.assertEqual(host.status['phase'],'off');self.assertEqual(order.count('capture-on'),1)
            finally:
                task.cancel();await asyncio.gather(task,return_exceptions=True)
                for consumer in host.tasks:consumer.cancel()
                await asyncio.gather(*host.tasks,return_exceptions=True);host.loop.close()
    async def test_structured_startup_failure_retains_category_without_raw_output(self):
        script="import json;print(json.dumps({'ready':False,'code':'codex_startup_failed','category':'TimeoutError'}),flush=True)"
        worker=runtime.Worker([sys.executable,'-c',script],name='codex')
        with self.assertRaises(runtime.WorkerStartupError) as raised:await worker.start()
        self.assertEqual(raised.exception.diagnostics['category'],'TimeoutError')
        self.assertEqual(raised.exception.diagnostics['code'],'codex_startup_failed')
        await worker.close()
    async def test_stalled_reply_is_retired_and_explicit_restart_does_not_replay(self):
        with tempfile.TemporaryDirectory() as directory:
            counter=str(Path(directory)/'count')
            script="""import json,pathlib,sys,time
p=pathlib.Path(sys.argv[1]);print(json.dumps({'ready':True}),flush=True)
for line in sys.stdin:
 value=json.loads(line)
 if value.get('op')=='interrupt':continue
 n=int(p.read_text()) if p.exists() else 0;p.write_text(str(n+1))
 if n==0:time.sleep(20)
 print(json.dumps({'ok':True,'echo':value['text']}),flush=True)
"""
            worker=runtime.Worker([sys.executable,'-c',script,counter],name='speech',reply_timeout=.03)
            try:
                await worker.start()
                with self.assertRaises(runtime.WorkerConnectionError):await worker.call({'text':'first'})
                self.assertIsNotNone(worker.process.returncode);self.assertEqual(Path(counter).read_text(),'1')
                await worker.start();self.assertEqual(Path(counter).read_text(),'1')
                self.assertEqual((await worker.call({'text':'second'}))['echo'],'second')
                self.assertEqual(Path(counter).read_text(),'2')
            finally:await worker.close()
    async def test_start_and_call_share_one_reader_and_cancel_drains_its_response(self):
        script='''import json,sys,time,threading,queue
requests=queue.Queue();cancelled=threading.Event()
def receive():
 for line in sys.stdin:
  value=json.loads(line)
  if value.get('op')=='interrupt':cancelled.set()
  else:requests.put(value)
threading.Thread(target=receive,daemon=True).start()
time.sleep(.05);print(json.dumps({'ready':True}),flush=True)
while True:
 value=requests.get();cancelled.clear()
 if value['text']=='first':
  print(json.dumps({'event':'chunk'}),flush=True);cancelled.wait(1)
 print(json.dumps({'ok':True,'echo':value['text']}),flush=True)
'''
        worker=runtime.Worker([sys.executable,'-c',script],name='speech')
        try:
            startup=asyncio.create_task(worker.start());await asyncio.sleep(.01)
            seen=asyncio.Event()
            async def chunk(event):seen.set()
            first=asyncio.create_task(worker.call({'text':'first'},on_event=chunk))
            await startup;await seen.wait();first.cancel()
            with self.assertRaises(asyncio.CancelledError):await first
            self.assertEqual((await worker.call({'text':'second'}))['echo'],'second')
        finally:await worker.close()
    async def test_runtime_disconnect_retains_only_sanitized_frames_and_never_replays(self):
        script="import json,sys;print(json.dumps({'ready':True}),flush=True);sys.stdin.readline();print('Traceback:\\n  File \\\"/private/runtime.py\\\", line 17, in execute\\nRuntimeError: DO_NOT_STORE secret utterance',file=sys.stderr,flush=True)"
        worker=runtime.Worker([sys.executable,'-c',script],name='codex')
        try:
            await worker.start()
            with self.assertRaises(runtime.WorkerConnectionError) as raised:await worker.call({'text':'once'})
            diagnostics=raised.exception.diagnostics
            self.assertIn('RuntimeError',diagnostics['exception_types'])
            self.assertNotIn('DO_NOT_STORE',json.dumps(diagnostics));self.assertNotIn('secret utterance',json.dumps(diagnostics))
            with self.assertRaises(runtime.WorkerConnectionError):await worker.call({'text':'must not restart'})
        finally:await worker.close()
    async def test_synthesis_failure_is_visible_and_keeps_public_text(self):
        class BrokenVoice:
            async def call(self,*args,**kwargs):raise RuntimeError('synthetic speech failure')
            def interrupt(self):pass
        events=[]
        with tempfile.TemporaryDirectory() as directory,patch.object(runtime,'ROOT',Path(directory)):
            host=runtime.Conversation(events.append,no_capture=True,session_id='tts-visible-failure');host.tts=BrokenVoice();host.status.update(speech_ready=True,output_muted=False)
            pipeline=runtime.SpeechPipeline(host,host.generation,'en')
            try:
                with self.assertRaises(RuntimeError):await pipeline.finish('The operation completed.')
                self.assertFalse(host.status['speech_ready']);self.assertTrue(host.status['audio_error'])
                self.assertEqual(next(e['text'] for e in events if e['type']=='voice.delta'),'The operation completed.')
            finally:await pipeline.cancel();host.loop.close()

    async def test_closed_worker_reports_disconnect_without_replay(self):
        worker=runtime.Worker([sys.executable,'-c','import json;print(json.dumps({"ready":True}),flush=True)'],name='codex')
        try:
            await worker.start();await worker.process.wait()
            with self.assertRaises(runtime.WorkerConnectionError) as error:await worker.call({'text':'must not replay'})
            self.assertEqual(error.exception.component,'codex')
        finally:await worker.close()

    def test_new_conversation_selects_native_session_without_deleting_history(self):
        import importlib.util
        sys.path.insert(0,str(ROOT/'ui-workbench'))
        try:
            spec=importlib.util.spec_from_file_location('argos_launch_session_tests',ROOT/'ui-workbench/launch.py');launch=importlib.util.module_from_spec(spec);spec.loader.exec_module(launch)
        finally:sys.path.remove(str(ROOT/'ui-workbench'))
        with tempfile.TemporaryDirectory() as directory:
            private=Path(directory);history=private/'untouched-history';history.write_text('original')
            self.assertEqual(launch.conversation_session(private),'argos-workspace-default')
            first=launch.conversation_session(private,fresh=True);self.assertNotEqual(first,'argos-workspace-default')
            self.assertEqual(launch.conversation_session(private),first)
            self.assertNotEqual(launch.conversation_session(private,fresh=True),first)
            self.assertEqual(history.read_text(),'original');self.assertEqual((private/'conversation-session.json').stat().st_mode&0o777,0o600)
            (private/'conversation-session.json').write_text('{"session_id":"../../another-profile"}')
            with self.assertRaises(ValueError):launch.conversation_session(private)

    async def test_polite_clear_and_displays_dispatch_without_model_or_completion_announcement(self):
        for text,operation in [('Could you clear the workspace real quick?','clear'),('Could you use all displays please?','distribute'),('Maximiza Argos','fullscreen')]:
            events=[];calls=[]
            class Workspace:
                visual={'main':{'id':'main','display':'a'*20},'displays':[{'key':'a'*20}]}
                windows=[]
                def request(self,value):calls.append(value);return {'ok':True}
            with tempfile.TemporaryDirectory() as directory,patch.object(runtime,'ROOT',Path(directory)):
                host=runtime.Conversation(events.append,no_capture=True,session_id='fast-operation-test');host.status.update(ready=True,output_muted=True);host.workspace=Workspace()
                try:
                    await host.accept(text,direct=True)
                    self.assertEqual(len(calls),1);self.assertEqual(calls[0]['arguments'].get('operation',calls[0]['arguments']['action']),operation)
                    self.assertFalse(any(e.get('type')=='voice.acknowledgment' for e in events))
                    self.assertFalse(any(e.get('type') in {'voice.answer','voice.delta'} for e in events))
                    receipt=json.loads((Path(directory)/'reports/voice-latency.jsonl').read_text());self.assertEqual(receipt['model_calls'],0);self.assertTrue(receipt['ok'])
                finally:host.loop.close()

    async def test_clarification_does_not_acknowledge_unadmitted_work(self):
        events=[];calls=[]
        class Model:
            async def call(self,value,on_event):calls.append(value);await asyncio.sleep(.75);return {'ok':True,'speech':'What budget and location should I use?','seconds':.75}
        with tempfile.TemporaryDirectory() as directory,patch.object(runtime,'ROOT',Path(directory)):
            (Path(directory)/'reports').mkdir();host=runtime.Conversation(events.append,no_capture=True,session_id='acknowledgment-test');host.model=Model();host.status.update(ready=True,output_muted=True)
            try:
                await host.accept('Search for a BMW to buy.',direct=True)
                self.assertEqual(len(calls),1)
                types=[e['type'] for e in events];self.assertNotIn('voice.acknowledgment',types);self.assertIn('voice.answer',types)
                self.assertEqual(next(e['text'] for e in events if e['type']=='voice.answer'),'What budget and location should I use?')
            finally:host.loop.close()

    def test_faulthandler_frames_are_kept_without_source_or_error_content(self):
        diagnostic='Timeout (0:00:15)!\nThread 0x123 (most recent call first):\n  File "/private/loader.py", line 42 in load\n  File "/private/entry.py", line 9 in <module>\nSECRET=DO_NOT_STORE\n'
        summary=stderr_summary(diagnostic)
        self.assertEqual(summary['frames'],[{'file':'loader.py','line':42,'function':'load'},{'file':'entry.py','line':9,'function':'<module>'}])
        self.assertNotIn('DO_NOT_STORE',json.dumps(summary));self.assertNotIn('/private',json.dumps(summary))

    async def test_import_timeout_retries_once_only_after_previous_child_is_reaped(self):
        with tempfile.TemporaryDirectory() as directory:
            marker=Path(directory)/'attempt'
            script="import json,sys,time;from pathlib import Path;p=Path(sys.argv[1]);print(json.dumps({'event':'startup.stage','stage':'import_agent'}),flush=True);first=not p.exists();p.write_text('attempt');time.sleep(10) if first else None;print(json.dumps({'ready':True}),flush=True);sys.stdin.read()"
            worker=runtime.Worker([sys.executable,'-c',script,str(marker)],name='codex',startup_timeout=.3)
            with self.assertRaises(runtime.WorkerStartupError) as raised:await worker.start()
            self.assertTrue(raised.exception.retryable);first=worker.process
            self.assertIsNotNone(first.returncode)
            ready=await worker.start();self.assertTrue(ready['ready']);self.assertNotEqual(first.pid,worker.process.pid)
            await worker.close()

    async def test_audio_loading_starts_after_codex_ready_and_import_recovery_is_bounded(self):
        for failures in [0,1,2]:
            events=[];workers=[];calls=[];model_ready=False
            class FakeWorker:
                def __init__(self,*args,name='worker',**kw):self.name=name;self.closed=False;workers.append(self)
                async def start(self,stage):
                    nonlocal model_ready
                    calls.append(self.name)
                    if self.name=='codex':
                        if calls.count('codex')<=failures:raise runtime.WorkerStartupError('codex','synthetic import timeout',{'last_stage':'import_agent'},retryable=True)
                        await stage(self.name,'ready');model_ready=True
                    else:self_outer.assertTrue(model_ready)
                    return {'ready':True,'codex_ready':True,'startup_seconds':.01}
                async def close(self):self.closed=True
            self_outer=self
            with tempfile.TemporaryDirectory() as directory,patch.object(runtime,'ROOT',Path(directory)),patch.object(runtime,'Worker',FakeWorker):
                host=runtime.Conversation(events.append,no_capture=True,session_id='ordered-start-test')
                try:
                    await host.prepare()
                    self.assertEqual(calls.count('codex'),min(failures+1,2))
                    if failures<2:
                        self.assertTrue(host.status['ready']);self.assertEqual(calls[-2:],['recognition','speech'])
                    else:
                        self.assertEqual(calls,['codex','codex']);self.assertFalse(host.status['ready']);self.assertTrue(all(w.closed for w in workers))
                    self.assertEqual(host.status['startup_retries'],int(failures>0))
                    self.assertFalse(any(e.get('type')=='voice.answer' for e in events))
                finally:
                    for task in host.tasks:task.cancel()
                    await asyncio.gather(*host.tasks,return_exceptions=True);host.loop.close()

    async def test_manual_startup_retry_is_single_and_never_replays_text(self):
        with tempfile.TemporaryDirectory() as directory,patch.object(runtime,'ROOT',Path(directory)):
            host=runtime.Conversation(lambda e:None,no_capture=True,session_id='manual-retry-test');calls=[]
            async def prepare():calls.append('prepare');await asyncio.sleep(10)
            host.prepare=prepare
            try:
                self.assertEqual((await host.command('retry'))['error'],'startup_retry_unavailable')
                host.status.update(ready=False,phase='error',startup_error_component='codex')
                self.assertTrue((await host.command('retry'))['ok'])
                self.assertEqual((await host.command('retry'))['error'],'startup_in_progress')
                await asyncio.sleep(0);self.assertEqual(calls,['prepare'])
                host.prepare_task.cancel();await asyncio.gather(host.prepare_task,return_exceptions=True)
                host.status['ready']=True
                self.assertEqual((await host.command('retry'))['error'],'startup_retry_unavailable')
                host.closed=True
                with self.assertRaises(ValueError):await host.command('retry')
            finally:host.loop.close()

    async def test_cancelled_audio_startup_leaves_no_old_conversation_consumer(self):
        audio_started=asyncio.Event();workers=[]
        class FakeWorker:
            def __init__(self,*args,name='worker',**kw):self.name=name;self.closed=False;workers.append(self)
            async def start(self,stage):
                if self.name=='codex':return {'ready':True,'codex_ready':True,'startup_seconds':.01}
                audio_started.set();await asyncio.sleep(10)
            async def close(self):self.closed=True
        with tempfile.TemporaryDirectory() as directory,patch.object(runtime,'ROOT',Path(directory)),patch.object(runtime,'Worker',FakeWorker):
            host=runtime.Conversation(lambda e:None,no_capture=True,session_id='cancel-ready-model-test')
            task=asyncio.create_task(host.prepare())
            try:
                await audio_started.wait();self.assertEqual({t.get_coro().__name__ for t in host.tasks},{'turns','recognize_inputs'})
                consumers=list(host.tasks);task.cancel();await asyncio.gather(task,return_exceptions=True)
                self.assertTrue(all(t.done() for t in consumers));self.assertEqual(host.tasks,[]);self.assertTrue(all(w.closed for w in workers))
            finally:
                task.cancel();await asyncio.gather(task,return_exceptions=True);host.loop.close()

    async def test_new_addressed_turn_clears_stale_error_but_standby_audio_does_not(self):
        events=[]
        class Model:
            async def call(self,value,on_event):
                return {'ok':True,'speech':'Ready.','seconds':.01}
        with tempfile.TemporaryDirectory() as directory,patch.object(runtime,'ROOT',Path(directory)):
            (Path(directory)/'reports').mkdir()
            host=runtime.Conversation(events.append,no_capture=True,session_id='stale-error-test')
            host.model=Model();host.status.update(ready=True,output_muted=True,error='Previous request failed')
            try:
                await host.accept('background speech',direct=False)
                self.assertEqual(host.status['error'],'Previous request failed')
                self.assertEqual(events,[])
                await host.accept('Hello',direct=True)
                self.assertTrue(any(e.get('phase')=='thinking' and e.get('error') is None for e in events))
                self.assertTrue(any(e.get('type')=='voice.answer' and e.get('text')=='Ready.' for e in events))
                self.assertIsNone(host.status['error'])
            finally:host.loop.close()

    async def test_bare_wake_recovers_from_prior_error(self):
        host=runtime.Conversation(lambda e:None,no_capture=True,session_id='wake-error-test')
        host.status['error']='Previous request failed'
        try:
            await host.accept('Argos')
            self.assertTrue(host.status['dialogue_open'])
            self.assertEqual(host.status['phase'],'listening')
            self.assertIsNone(host.status['error'])
        finally:host.loop.close()

    def test_voice_update_is_not_accepted_when_only_text_has_started(self):
        state={'agent_connected':True,'renderer_connected':True,'voice_ready':False}
        self.assertFalse(release_ready(state))
        self.assertTrue(release_ready(state,text_only=True))
        self.assertTrue(release_ready({**state,'voice_ready':True}))
        self.assertFalse(release_ready({**state,'voice_ready':True,'renderer_connected':False}))

    async def test_real_timeout_keeps_stage_and_error_type_without_stderr_content(self):
        script="import json,sys,time;print(json.dumps({'event':'startup.stage','stage':'authentication'}),flush=True);print('RuntimeError: token=DO_NOT_STORE private conversation',file=sys.stderr,flush=True);time.sleep(10)"
        worker=runtime.Worker([sys.executable,'-c',script],name='codex',startup_timeout=.2)
        with self.assertRaises(runtime.WorkerStartupError) as raised:await worker.start()
        error=raised.exception
        self.assertEqual(error.diagnostics['last_stage'],'authentication')
        self.assertFalse(error.retryable)
        self.assertIn('RuntimeError',error.diagnostics['exception_types'])
        self.assertIsNotNone(worker.process.returncode)
        with tempfile.TemporaryDirectory() as directory:
            trace=StartupTrace(Path(directory)/'latest.json')
            trace.record('codex','failed',error=error,diagnostics=error.diagnostics)
            text=trace.path.read_text()
            self.assertNotIn('DO_NOT_STORE',text);self.assertNotIn('private conversation',text)
            self.assertIn('authentication',text)

    async def test_audio_failure_does_not_destroy_ready_text_conversation(self):
        events=[];workers=[]
        class FakeWorker:
            def __init__(self,*args,name='worker',**kw):self.name=name;self.closed=False;workers.append(self)
            async def start(self,stage):
                await stage(self.name,'starting')
                if self.name=='speech':raise runtime.WorkerStartupError('speech','synthetic unavailable device')
                await stage(self.name,'ready')
                return {'ready':True,'codex_ready':True,'startup_seconds':.01,'device':'synthetic'}
            async def close(self):self.closed=True
            def interrupt(self):pass
        with tempfile.TemporaryDirectory() as directory,patch.object(runtime,'ROOT',Path(directory)),patch.object(runtime,'Worker',FakeWorker):
            host=runtime.Conversation(events.append,no_capture=True,session_id='audio-failure-test')
            try:
                await host.prepare()
                self.assertTrue(host.status['ready']);self.assertTrue(host.status['codex_ready'])
                self.assertFalse(host.status['speech_ready']);self.assertFalse(host.status['voice_ready'])
                self.assertEqual(host.status['startup_failures'],['speech'])
                self.assertTrue(any(e.get('ready') for e in events))
            finally:
                for task in host.tasks:task.cancel()
                await asyncio.gather(*host.tasks,return_exceptions=True);host.loop.close()

    async def test_microphone_visual_energy_is_measured_pcm_without_storing_audio(self):
        events=[]
        with tempfile.TemporaryDirectory() as directory,patch.object(runtime,'ROOT',Path(directory)):
            host=runtime.Conversation(events.append,no_capture=True,session_id='input-meter-test');host.status['listening']=True;host.queue=asyncio.Queue()
            class Frames:
                count=0
                async def readexactly(self,n):
                    self.count+=1
                    if self.count==16:host.record.returncode=0
                    return runtime.struct.pack('<320h',*([1000 if self.count<9 else 0]*320))
            host.record=SimpleNamespace(returncode=None,stdout=Frames())
            try:
                await host.capture();levels=[e for e in events if e['type']=='voice.input_level']
                self.assertEqual(len(levels),4);self.assertTrue(levels[0]['level']>0);self.assertEqual(levels[-1]['level'],0)
                self.assertTrue(all(e['source']=='microphone_pcm' for e in levels));self.assertEqual(list(Path(directory).rglob('*.wav')),[])
            finally:host.loop.close()

    async def test_failed_speech_retries_without_reloading_codex_or_recognition(self):
        counts={};incidents=[]
        class FakeWorker:
            def __init__(self,*args,name='worker',**kw):self.name=name
            async def start(self,stage):
                counts[self.name]=counts.get(self.name,0)+1
                await stage(self.name,'starting')
                if self.name=='speech' and counts[self.name]==1:raise runtime.WorkerStartupError('speech','cold startup deadline')
                await stage(self.name,'ready');return {'ready':True,'codex_ready':True,'startup_seconds':.01}
            async def close(self):pass
        with tempfile.TemporaryDirectory() as directory,patch.object(runtime,'ROOT',Path(directory)),patch.object(runtime,'Worker',FakeWorker):
            host=runtime.Conversation(lambda e:None,no_capture=True,session_id='audio-retry-isolated')
            host.workspace=SimpleNamespace(development=SimpleNamespace(incident=lambda *args,**kw:incidents.append(kw)))
            try:
                await host.prepare();self.assertEqual(incidents,[{'notify':False}]);self.assertFalse(host.status['voice_ready'])
                self.assertTrue((await host.command('retry_audio'))['ok'])
                self.assertEqual((await host.command('retry_audio'))['error'],'audio_startup_in_progress')
                await host.tasks[-1]
                self.assertEqual(counts,{'codex':1,'recognition':1,'speech':2});self.assertTrue(host.status['voice_ready']);self.assertIsNone(host.status['audio_error'])
            finally:
                for task in host.tasks:task.cancel()
                await asyncio.gather(*host.tasks,return_exceptions=True);host.loop.close()

    async def test_codex_failure_reaps_siblings_and_never_reports_conversation_ready(self):
        workers=[]
        class FakeWorker:
            def __init__(self,*args,name='worker',**kw):self.name=name;self.closed=False;workers.append(self)
            async def start(self,stage):
                if self.name=='codex':raise runtime.WorkerStartupError('codex','synthetic handshake failure')
                await asyncio.sleep(10)
            async def close(self):self.closed=True
        with tempfile.TemporaryDirectory() as directory,patch.object(runtime,'ROOT',Path(directory)),patch.object(runtime,'Worker',FakeWorker):
            host=runtime.Conversation(lambda e:None,no_capture=True,session_id='codex-failure-test')
            try:
                await host.prepare()
                self.assertFalse(host.status['ready']);self.assertFalse(host.status['codex_ready'])
                self.assertTrue(all(w.closed for w in workers))
            finally:host.loop.close()
