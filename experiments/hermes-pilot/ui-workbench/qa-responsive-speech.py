"""Actual pinned voice/PCM receipt, answer and interruption test through a null sink only."""
import asyncio,json,os,subprocess,sys,time
from pathlib import Path
from types import SimpleNamespace
P=Path(__file__).resolve().parents[1];U=P/'ui-workbench';V=P/'voice-tests/2026-11-05'
sys.path.insert(0,str(U))
from runtime.conversation import Conversation,Worker
from runtime.speech_pipeline import SpeechPipeline
OUT=P/'reports/desktop-autonomy-2026-11-09';OUT.mkdir(parents=True,exist_ok=True)
async def main(sink):
 events=[];host=Conversation(events.append,no_capture=True,session_id='argos-ux-audio-check');host.echo=SimpleNamespace(active=True,sink=sink)
 env={'HOME':str(V/'home'),'PATH':'/usr/bin:/bin','HF_HOME':str(V/'hf'),'HF_HUB_OFFLINE':'1','TRANSFORMERS_OFFLINE':'1','HF_HUB_DISABLE_IMPLICIT_TOKEN':'1','TOKENIZERS_PARALLELISM':'false','PYTHONDONTWRITEBYTECODE':'1','TORCHINDUCTOR_CACHE_DIR':str(P/'cache/torch-streaming')}
 host.tts=Worker([V/'qwen-env/bin/python',U/'runtime/tts_worker.py',host.sid],env,name='speech',startup_timeout=180)
 report={'speakers_used':False,'microphone_used':False,'voice_changed':False,'turns':[]}
 try:
  report['ready']=await host.tts.start();host.status.update(speech_ready=True,output_muted=False)
  for lang,text in [('en','The workspace is ready. Your projects are unchanged.'),('es','El espacio está listo. Tus proyectos siguen intactos.')]:
   host.turn_running=True;host.status.update(dialogue_open=True,listening=True);events.clear();pipeline=SpeechPipeline(host,host.generation,lang)
   await pipeline.schedule_acknowledgment();await asyncio.sleep(.8);await pipeline.feed(text);await pipeline.boundary();metrics=await pipeline.finish(text)
   metrics['language']=lang;metrics['nonzero_level_events']=sum(e.get('type')=='voice.level' and e.get('level',0)>0 for e in events)
   assert metrics['chunks'][0]['cache_hit'] and metrics['nonzero_level_events']>0
   assert .6<metrics['first_playback_start_seconds']<1.2 and not host.speaking
   report['turns'].append(metrics)
  events.clear();fast=SpeechPipeline(host,host.generation,'en');await fast.schedule_acknowledgment();await fast.feed('Ready.');metrics=await fast.finish('Ready.')
  assert not any(e.get('type')=='voice.acknowledgment' for e in events)
  report['fast_answer_without_receipt']=metrics
  pipeline=SpeechPipeline(host,host.generation,'en');await pipeline.acknowledge()
  for _ in range(100):
   if host.speaking:break
   await asyncio.sleep(.01)
  assert host.speaking;began=time.monotonic();host.generation+=1;await host.stop_player();await pipeline.cancel()
  report['interruption_seconds']=time.monotonic()-began;assert not host.speaking
  report['all_passed']=True
 finally:
  await host.tts.close();host.loop.close();(OUT/'voice-null-sink.json').write_text(json.dumps(report,indent=2)+'\n');print(json.dumps(report),flush=True)
sink='argos-ux-audio-check';module=subprocess.check_output(['pactl','load-module','module-null-sink','sink_name='+sink,'rate=24000','channels=1','channel_map=mono'],text=True).strip()
try:asyncio.run(main(sink))
finally:subprocess.run(['pactl','unload-module',module],check=True)
