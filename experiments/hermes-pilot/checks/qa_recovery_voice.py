"""Real pinned Qwen pairs; synthesized text only, PCM files/null sink, never speakers."""
import asyncio,base64,importlib,json,os,sys,time,wave,subprocess
from pathlib import Path
P=Path(__file__).resolve().parents[1]
assert str(P).startswith('/tmp/argos-desktop-qa/')
sys.path[:0]=[str(P),str(P/'ui-workbench')]
from runtime.conversation import Worker,Conversation,VOICE
from runtime.speech_text import normalize
from runtime.speech_pipeline import SpeechPipeline
from runtime.machine import SPEECH_DEVICE
out=P/'reports/recovery-voice';out.mkdir(exist_ok=True);report={'device':SPEECH_DEVICE,'engine':'Qwen/Peter existing pin','speakers':False,'microphone':False,'pairs':[]};module=None
async def main():
 global module
 env={'HOME':str(VOICE/'home'),'PATH':'/usr/bin:/bin','HF_HOME':str(VOICE/'hf'),'HF_HUB_OFFLINE':'1','TRANSFORMERS_OFFLINE':'1','HF_HUB_DISABLE_IMPLICIT_TOKEN':'1','TOKENIZERS_PARALLELISM':'false','ARGOS_STARTUP_EVENTS':'1','PYTHONDONTWRITEBYTECODE':'1','TORCHINDUCTOR_CACHE_DIR':str(P/'cache/torch-streaming')}
 worker=Worker([VOICE/'qwen-env/bin/python',P/'ui-workbench/runtime/tts_worker.py','argos-voice-recovery'],env,name='speech',startup_timeout=360,reply_timeout=8)
 try:
  report['ready']=await worker.start();print('speech ready',report['ready'].get('device'),flush=True)
  pairs=[('en','Budget: €1,234.50. Version 1.2.3. Ready at 19:05.'),('es','Presupuesto: 1.234,50 euros. Versión 1.2.3. Listo a las 19:05.'),('en','The change is 3.05 percent. Task t_09de7aa9 is still under review.'),('es','El cambio es del 3,05 por ciento. La tarea t_09de7aa9 sigue en revisión.')]
  for index,(language,text) in enumerate(pairs):
   for mode,spoken in [('raw',text),('normalized',normalize(text,language))]:
    packets=[];pcm=[];start=time.monotonic()
    async def packet(event):
     if event.get('event')=='audio.chunk':packets.append({'at':time.monotonic()-start,'duration':event['seconds']});pcm.append(base64.b64decode(event['pcm']))
    result=await worker.call({'text':spoken,'language':language,'stream':True},on_event=packet)
    row={'language':language,'mode':mode,'input':text,'speech_text':spoken,'first_pcm_seconds':packets[0]['at'] if packets else None,'generation_seconds':time.monotonic()-start,'audio_seconds':sum(p['duration'] for p in packets),'packet_count':len(packets),'result':result}
    gaps=[];head=0
    for p in packets:
     if head:gaps.append(max(0,p['at']-head))
     head=max(head,p['at'])+p['duration']
    row['max_simulated_underrun']=max(gaps,default=0)
    if pcm:
     with wave.open(str(out/f'{index}-{mode}.wav'),'wb') as wav:wav.setnchannels(1);wav.setsampwidth(2);wav.setframerate(24000);wav.writeframes(b''.join(pcm))
    report['pairs'].append(row);print(language,mode,result.get('ok'),row['first_pcm_seconds'],flush=True)
  started=asyncio.Event()
  async def first(event):
   if event.get('event')=='audio.chunk':started.set()
  call=asyncio.create_task(worker.call({'text':'This is a long interruption check. '*18,'language':'en','stream':True},on_event=first));await asyncio.wait_for(started.wait(),15);call.cancel()
  try:await call
  except asyncio.CancelledError:pass
  follow=await worker.call({'text':'Ready for the next request.','language':'en','stream':True},on_event=first);report['interruption_recovery']=follow
  # Actual existing PCM output/drain path, routed only to a controller-owned null sink.
  sink='argos_recovery_null_'+str(os.getpid());module=subprocess.check_output(['pactl','load-module','module-null-sink','sink_name='+sink,'rate=24000','channels=1'],text=True).strip()
  assert sink in subprocess.check_output(['pactl','list','short','sinks'],text=True)
  events=[];host=Conversation(events.append,no_capture=True,mute=False,session_id='argos-null-recovery')
  host.tts=worker;host.status.update(listening=True,dialogue_open=True,speech_ready=True,output_muted=False);host.echo.active=True;host.echo.sink=sink
  try:
   for language,text in [('en','The total is €1,234.50. Version 1.2.3 remains unchanged.'),('es','El total es 1.234,50 euros. La versión 1.2.3 sigue igual.')]:
    pipeline=SpeechPipeline(host,host.generation,language);metrics=await pipeline.finish(text);report.setdefault('null_sink',[]).append({'language':language,'metrics':metrics,'player_drained':host.player is None,'audio_levels':sum(e.get('type')=='voice.level' and e.get('level',0)>0 for e in events)})
   report['passed']=all(r['result'].get('ok') for r in report['pairs']) and follow.get('ok') and all(r['player_drained'] and r['audio_levels'] for r in report['null_sink'])
  finally:
   await host.stop_player();host.echo.active=False
   for t in host.tasks:t.cancel()
   await asyncio.gather(*host.tasks,return_exceptions=True);host.loop.close()
 except BaseException as error:
  report['failure']={'category':type(error).__name__,'diagnostics':worker.diagnostics()};print('voice QA failed',type(error).__name__,flush=True)
 finally:
  await worker.close()
  if module:subprocess.run(['pactl','unload-module',module],check=True)
  (out/'report.json').write_text(json.dumps(report,indent=2)+'\n');print('passed',report.get('passed',False),flush=True)
asyncio.run(main())
