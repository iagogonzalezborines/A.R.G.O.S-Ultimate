"""Voice/presentation I/O host. Native Hermes owns conversation and model execution."""
import asyncio
import base64
import collections
import contextlib
import hashlib
import json
import math
import os
from pathlib import Path
import re
import signal
import struct
import sys
import threading
import time
import wave

ROOT=Path(__file__).resolve().parents[1]
PILOT=ROOT.parent
VOICE=PILOT/'voice-tests/2026-11-05'
sys.path.insert(0,str(PILOT))
from .machine import ARGOS_SRC, STT_PYTHON, USER_HOME, MICROPHONE, SPEECH_DEVICE, SPEECH_PROVIDER, SPEECH_LOCAL_FALLBACK, SPEECH_SPELLINGS
sys.path.insert(0,str(ARGOS_SRC))
from pilot import sandbox,PYTHON,CONVERSATION_MODES,DEFAULT_CONVERSATION_MODE,conversation_profile
from argos.wake import Endpoint
from argos.echo import EchoCancellation
from argos.language import voice_invocation,normalized,choose_language
from .speech_pipeline import SpeechPipeline
from .speech_settings import SpeechSettings
from .startup import StartupTrace,stderr_summary
from .owner_context import read_owner_profile
from .wake_reply import cancel_wake_reply,load_wake_reply,play_wake_reply,prepare_fish_wake_reply
from .foreground_profile import quick_dialogue,runtime_observation,select_profile
from .workspace_observation import chosen_source, requested_scope, visual_intent

from checks.review_corrections import FEEDBACK_VERSION, explicit_feedback

def input_elapsed(request,now):
 if request.get('channel')=='voice':
  origin=request.get('endpoint_at');kind='vad_endpoint'
 else:
  origin=request.get('received_at');kind='text_admission'
 return {} if origin is None else {'input_origin':kind,'elapsed_since_input_seconds':max(0,now-origin)}

_CHECK_PREFIX={'can you check','could you check','can you look','puedes mirar','puedes comprobar','puedes revisar'}
_VISUAL_CHOICE_PROMPT={
 'en':'Do you mean the webcam, the ARGOS workspace, or your screen?',
 'es':'¿Te refieres a la cámara, al workspace de ARGOS o a tu pantalla?',
}

def run_direct_request(workspace,ident,payload):
 from .workspace_broker import current_capability_request
 token=current_capability_request.set(ident)
 try:return workspace.request(payload)
 finally:current_capability_request.reset(token)

def presentation_context(windows):
 focus=[w for w in windows if w.get('focused')][:1]
 selected=focus+[w for w in windows if w.get('selected_path') and w not in focus]
 return [{k:w[k] for k in ('id','kind','title','path','selected_path','url','focused','project','task_id','surface','artifact','viewer') if k in w} for w in selected[:2]]

def workspace_shortcut(text):
 match=re.fullmatch(
    r'(?:(?:can you|could you|puedes|por favor|please) )?(?:show me|show|open|muestrame|muestra|abre)'
    r'(?: (?:the|your|my|el|la|los|las|tus|mis))? '
    r'(projects|project map|mapa de proyectos|proyectos|agents|agentes|notes|persistent notes|notas|files|archivos|terminal|console|consola|workspace browser|navegador del workspace)',
    text,
 )
 if not match:
  library=re.fullmatch(r'(?:(?:can you|could you|puedes|please) )?(?:show me|show|open|browse|muestrame|muestra|abre)(?: (?:the|your|my|el|la|los|las|tus|mis))? (?:saved )?(diagrams|3d models|models|diagramas|modelos 3d|modelos)(?: guardados)?',text)
  if not library:return None
  return {'type':'artifact.library','kind':'diagram' if library[1] in {'diagrams','diagramas'} else 'model'}
 kind,title={
    'projects':('project','Projects'),'project map':('project','Projects'),'mapa de proyectos':('project','Projects'),'proyectos':('project','Projects'),
    'agents':('agents','Agents'),'agentes':('agents','Agents'),
    'notes':('notes','Notes'),'persistent notes':('notes','Notes'),'notas':('notes','Notes'),
    'files':('files','Files'),'archivos':('files','Files'),
    'terminal':('terminal','Terminal'),'console':('terminal','Terminal'),'consola':('terminal','Terminal'),
    'workspace browser':('browser','Browser'),'navegador del workspace':('browser','Browser'),
 }[match[1]]
 ident='project-map' if kind=='project' else kind
 if match[1] in {'notes','notas'}:ident,title='obsidian-vault','Obsidian'
 return {'type':'presentation','actor':'argos','intent':{'type':'window.open','id':ident,'kind':kind,'title':title}}


class WorkerStartupError(RuntimeError):
 def __init__(self,component,detail,diagnostics=None,*,retryable=False):
  self.component=component;self.diagnostics=diagnostics or {};self.retryable=retryable;super().__init__(component+': '+detail)

class WorkerConnectionError(RuntimeError):
 def __init__(self,component,diagnostics=None):self.component=component;self.diagnostics=diagnostics or {};super().__init__(component+' worker disconnected')

class Worker:
 def __init__(self,command,env=None,prefix=b'',*,name='worker',startup_timeout=90,reply_timeout=240):self.reply_timeout=reply_timeout;self.command=command;self.env=env;self.prefix=prefix;self.process=None;self.lock=asyncio.Lock();self.name=name;self.startup_timeout=startup_timeout;self.controls={}
 def diagnostics(self):
  return {'last_stage':getattr(self,'last_stage','unknown'),'exit_code':self.process.returncode if self.process else None,**stderr_summary(getattr(self,'stderr_tail',b''))}
 async def read(self,process=None):
  process=process or self.process
  while True:
   line=await asyncio.wait_for(process.stdout.readline(),240)
   if not line:
    if getattr(self,'stderr_task',None):await asyncio.wait_for(asyncio.shield(self.stderr_task),.5)
    raise WorkerConnectionError(self.name,self.diagnostics())
   if self.prefix:
    if not line.startswith(self.prefix):continue
    line=line[len(self.prefix):]
   return json.loads(line)
 async def start(self,on_stage=None):
  async with self.lock:return await self._start(on_stage)
 async def _start(self,on_stage=None):
  if self.process and self.process.returncode is None:await self.close()
  started=time.monotonic();self.last_stage='starting';self.stderr_tail=bytearray();self.starting=True;self.stderr_task=None
  async def drain():
   while True:
    chunk=await process.stderr.read(4096)
    if not chunk:break
    self.stderr_tail.extend(chunk);self.stderr_tail[:]=self.stderr_tail[-16000:]
  try:
   if on_stage:await on_stage(self.name,'starting')
   self.process=await asyncio.create_subprocess_exec(*map(str,self.command),env=self.env,
       stdin=asyncio.subprocess.PIPE,stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.PIPE,start_new_session=True,limit=2**20)
   process=self.process
   self.stderr_task=asyncio.create_task(drain())
   async with asyncio.timeout(self.startup_timeout):
    while True:
     ready=await self.read(process)
     if ready.get('event'):
      if ready['event']=='startup.stage':
       self.last_stage=ready.get('stage','starting')
       if on_stage:await on_stage(self.name,self.last_stage)
      continue
     if not ready.get('ready'):
      metadata={k:ready[k] for k in ('code','category') if isinstance(ready.get(k),str) and re.fullmatch('[A-Za-z0-9_.-]{1,80}',ready[k])}
      raise WorkerStartupError(self.name,metadata.get('code','initialization_failed')+' ('+metadata.get('category','unknown')+')',metadata)
     ready['startup_seconds']=time.monotonic()-started
     self.starting=False;self.stderr_tail.clear()
     if on_stage:await on_stage(self.name,'ready')
     return ready
  except TimeoutError as error:
   await self.close()
   diagnostics={'last_stage':self.last_stage,**stderr_summary(self.stderr_tail)}
   retryable=self.name=='codex' and self.last_stage in {'runtime_import','import_agent','import_state','import_provider'}
   raise WorkerStartupError(self.name,'readiness timed out after '+str(self.startup_timeout)+' seconds at '+self.last_stage,diagnostics,retryable=retryable) from error
  except BaseException as error:
   diagnostics={'last_stage':self.last_stage,**stderr_summary(self.stderr_tail)}
   if isinstance(error,WorkerStartupError):error.diagnostics={**error.diagnostics,**diagnostics}
   await self.close()
   if isinstance(error,(asyncio.CancelledError,WorkerStartupError)):raise
   raise WorkerStartupError(self.name,type(error).__name__+' during initialization at '+self.last_stage,diagnostics) from error
 async def call(self,value,on_event=None):
  async with self.lock:
   process=self.process
   if not process or process.returncode is not None:raise WorkerConnectionError(self.name,self.diagnostics())
   try:
    process.stdin.write((json.dumps(value,ensure_ascii=False)+'\n').encode());await process.stdin.drain()
    final=None
    while True:
     try:response=await asyncio.wait_for(self.read(process),12 if final is not None else self.reply_timeout)
     except TimeoutError:
      if final is None:raise
      for future in self.controls.values():
       if not future.done():future.set_result({'status':'unconfirmed','accepted':None})
      self.controls.clear();return final
     if process is not self.process:raise WorkerConnectionError(self.name,self.diagnostics())
     if response.get('event'):
      if on_event:await on_event(response)
      if response['event']=='input.steer':
       future=self.controls.pop(response.get('steering_request_id'),None)
       if future and not future.done():future.set_result(response)
      if final is not None and not self.controls:return final
      continue
     final=response
     if not self.controls:return final
   except asyncio.CancelledError:
    # Retire or drain this exact request before another caller uses the stream.
    self.interrupt()
    try:
     async with asyncio.timeout(2):
      while (await self.read(process)).get('event'):pass
    except BaseException:await self.close()
    raise
   except (TimeoutError,ConnectionError,ValueError) as error:
    await self.close()
    raise WorkerConnectionError(self.name,self.diagnostics()) from error
 async def steer(self,text,ident,parent,*,camera_observation=False,workspace_observation=False,visual_reference=None):
  """Control frame beside the active call; its ONE reader owns all replies."""
  process=self.process
  if not process or process.returncode is not None:return {'status':'not_active','accepted':False}
  future=self.controls.get(ident)
  if future is None:
   future=asyncio.get_running_loop().create_future();self.controls[ident]=future
   try:
    process.stdin.write((json.dumps({'op':'steer','text':text,'request_id':ident,'active_request_id':parent,**({'camera_observation':True} if camera_observation else {}),**({'workspace_observation':True} if workspace_observation else {}),**({'visual_reference':visual_reference[:600]} if visual_reference else {})},ensure_ascii=False)+'\n').encode())
    await process.stdin.drain()
   except (ConnectionError,RuntimeError):
    self.controls.pop(ident,None);return {'status':'unconfirmed','accepted':None}
  # Do not hold microphone admission for the native RPC's ten-second timeout.
  # A late ACK is still consumed by call(); uncertainty never authorizes replay.
  try:return await asyncio.wait_for(asyncio.shield(future),2)
  except TimeoutError:return {'status':'unconfirmed','accepted':None}
 def interrupt(self):
  if self.process and self.process.returncode is None:
   with contextlib.suppress(ConnectionError,RuntimeError):self.process.stdin.write(b'{"op":"interrupt"}\n')
 async def close(self):
  for future in self.controls.values():
   if not future.done():future.set_result({'status':'unconfirmed','accepted':None})
  self.controls.clear()
  process=self.process
  if process and process.returncode is None:
   process.stdin.close()
   try:await asyncio.wait_for(process.wait(),2)
   except TimeoutError:
    with contextlib.suppress(ProcessLookupError):os.killpg(process.pid,signal.SIGTERM)
    try:await asyncio.wait_for(process.wait(),3)
    except TimeoutError:
     with contextlib.suppress(ProcessLookupError):os.killpg(process.pid,signal.SIGKILL)
     await process.wait()
  if getattr(self,'stderr_task',None):
   try:await asyncio.wait_for(asyncio.shield(self.stderr_task),.5)
   except TimeoutError:
    self.stderr_task.cancel();await asyncio.gather(self.stderr_task,return_exceptions=True)

class Conversation:
 def __init__(self,emit,*,no_capture=False,mute=False,text_only=False,session_id='argos-workspace-default',workspace=None):
  self.text_only=text_only;no_capture=no_capture or text_only
  self.capture_requested=not no_capture
  self.emit=lambda event:emit({**({'id':self.status.get('request_id')} if event.get('type') in {'voice.answer','voice.delta','voice.model_started'} else {}),**event});self.no_capture=no_capture;self.mute=mute;self.sid=session_id;self.workspace=workspace
  if not re.fullmatch(r'[a-zA-Z0-9-]{1,80}',session_id):raise ValueError('Invalid native session ID')
  self.audio_root=ROOT/'state/audio'/session_id
  self.speech_settings=SpeechSettings(ROOT/'private'/('voice-settings.json' if not no_capture else 'qa-voice-settings-'+session_id+'.json'))
  model,effort=conversation_profile(DEFAULT_CONVERSATION_MODE)
  self.status={'input_epoch':__import__('uuid').uuid4().hex,'phase':'preparing','ready':False,'listening':False,'dialogue_open':False,'microphone':MICROPHONE,'model':model,'reasoning_effort':effort,'voice':'Jarvis · Fish · balanced' if SPEECH_PROVIDER=='fish' else 'Qwen + Peter · Referencia','speech_provider':SPEECH_PROVIDER,'session_id':session_id,'echo_cancellation':False,'output_muted':False}
  self.status['output_muted']=text_only or not self.speech_settings.enabled()
  self.status['text_only']=text_only
  self.status['conversation_mode']=DEFAULT_CONVERSATION_MODE
  self.status['codex_availability']='connecting'
  self.owner_context=read_owner_profile(ROOT/'private/owner-profile.json')
  self.wake_reply_path=ROOT/'private/wake-sir.pcm'
  self.wake_reply_pcm=load_wake_reply(self.wake_reply_path)
  self.wake_reply_task=None
  self.status['wake_reply_cached']=bool(self.wake_reply_pcm)
  self.status.update(playback_simulated=bool(mute),microphone_capture_disabled=bool(no_capture))
  self.status.update(speech_ready=False,recognition_ready=False)
  self.speech_provider=SPEECH_PROVIDER
  self.pocket_worker=None;self.pocket_warmup=None;self.pocket_ready=None;self.speech_recovery=None;self.recognition_recovery=None
  self.startup_trace=StartupTrace(ROOT/'private/startup'/session_id/'latest.json')
  self.loop=asyncio.new_event_loop();self.thread=threading.Thread(target=self.run,daemon=True)
  self.generation=0;self.language='en';self.record=None;self.player=None;self.echo=EchoCancellation();self.closed=False;self.last_answer='';self.speaking=False;self.turn_running=False;self.tasks=[];self.input_requests=collections.OrderedDict();self.request_receipts=collections.OrderedDict();self.input_digests={};self.notices=collections.OrderedDict();self.notice_task=None;self.input_active=False
  self.restore_request_receipts()
  self.voice_groups={};self.rejected_voice_groups=set();self.paused_player=None;self.media_task=None;self.discord_task=None;self.active_request_id=None;self.visual_choice_expires=0;self.input_reply=None
  self.visual_choice_text=None;self.recent_visual=None
 def start(self):self.thread.start()
 def run(self):
  asyncio.set_event_loop(self.loop)
  def unhandled(loop,context):
   if self.workspace and self.workspace.development:self.workspace.development.incident('voice.loop',context.get('exception') or RuntimeError(context.get('message','Asynchronous voice failure')))
  self.loop.set_exception_handler(unhandled);self.prepare_task=self.loop.create_task(self.prepare());self.loop.run_forever()
 def state(self,phase=None,**values):
  self.status.update(values)
  if phase:self.status['phase']=phase
  self.emit({'type':'voice.state',**self.status})
 def post(self,op,**values):
  return asyncio.run_coroutine_threadsafe(self.command(op,**values),self.loop)
 async def prepare(self):
  self.state('preparing',ready=False,codex_ready=False,voice_ready=False,speech_ready=False,recognition_ready=False,audio_preparing=not self.text_only,audio_error=None,startup_failures=[],error=None,startup_error_component=None,startup_retries=0,components={})
  self.queue=asyncio.Queue(maxsize=16);self.recognized=asyncio.Queue(maxsize=16)
  env={'HOME':str(VOICE/'home'),'PATH':'/usr/bin:/bin','HF_HOME':str(VOICE/'hf'),'HF_HUB_OFFLINE':'1','TRANSFORMERS_OFFLINE':'1','HF_HUB_DISABLE_IMPLICIT_TOKEN':'1','TOKENIZERS_PARALLELISM':'false','ARGOS_STARTUP_EVENTS':'1','PYTHONDONTWRITEBYTECODE':'1','TORCHINDUCTOR_CACHE_DIR':str(PILOT/'cache/torch-streaming')}
  libraries=VOICE/'qwen-env/lib/python3.12/site-packages/nvidia'
  stt_env={**env,'LD_LIBRARY_PATH':':'.join(str(libraries/name/'lib') for name in ['cublas','cudnn','cuda_runtime'])}
  self.stt=Worker([STT_PYTHON,ROOT/'runtime/stt_worker.py'],stt_env,name='recognition',startup_timeout=60,reply_timeout=8)
  self.speech_env=env;self.tts=self.make_speech_worker(self.speech_provider)
  cmd=sandbox([PYTHON,PILOT/'checks/desktop_runtime.py',self.sid,self.status['conversation_mode']],network=True,recent_codex=True)
  cmd[cmd.index('--chdir'):cmd.index('--chdir')]=['--ro-bind',str(PILOT/'private/workspace.sock'),'/run/argos-workspace.sock']
  # Native permission profile + existing read-only fixture and controller deny policy.
  cmd[cmd.index('--chdir'):cmd.index('--chdir')]=['--setenv','HERMES_TERMINAL_SECURITY_MODE','approval-required']
  cmd[cmd.index('--chdir'):cmd.index('--chdir')]=['--setenv','ARGOS_STARTUP_EVENTS','1']
  self.model=Worker(cmd,prefix=b'ARGOS_JSON ',name='codex',startup_timeout=45)
  async def stage(name,value):
   self.startup_trace.record(name,value)
   self.state(components={**self.status.get('components',{}),name:value},**({'codex_ready':value=='ready'} if name=='codex' else {}))
   labels={'codex':'Codex','recognition':'reconocimiento','speech':'voz'}
   if value!='ready':self.emit({'type':'voice.caption','startup':True,'text':'Preparando '+labels[name]+(' · compilando audio local' if value=='compiling' else '…')})
  # Establish native conversation before competing with multi-GB audio model
  # loads. This changes startup ordering only; ordinary turns remain unchanged.
  initializers=[];turn_task=None
  try:
   for attempt in range(2):
    task=asyncio.create_task(self.model.start(stage));initializers.append(task)
    try:
     model_ready=await task;break
    except WorkerStartupError as error:
     if attempt or not error.retryable:raise
     self.startup_trace.record('codex','retrying_import',error=error,diagnostics=error.diagnostics)
     self.state(startup_retries=1)
     self.emit({'type':'voice.caption','startup':True,'text':'Recuperando el inicio de Codex…'})
   self.status['reasoning_effort']=model_ready.get('reasoning_effort')
   self.status['registered_mcp_tools']=model_ready.get('registered_mcp_tools',{});self.status['api_mode']=model_ready.get('api_mode');self.status['codex_ready']=model_ready.get('codex_ready',False)
   if self.workspace:self.workspace.registered_tools=tuple(model_ready.get('registered_tools',()))
   self.status['startup_seconds']={'codex':model_ready['startup_seconds']}
   self.state('preparing' if not self.text_only else 'standby',ready=True,codex_availability='ready',codex_retry_at=None,codex_reset_credits=None)
   turn_task=asyncio.create_task(self.turns());self.tasks.append(turn_task)
   ingress_task=asyncio.create_task(self.recognize_inputs());self.tasks.append(ingress_task)
   if not self.text_only:
    await self.prepare_audio(stage)
   phase=self.status.get('phase') if self.turn_running or self.speaking or self.status.get('error') else 'listening' if self.status.get('listening') and self.status.get('dialogue_open') else 'standby' if self.capture_requested else 'off'
   self.state(phase,ready=True,voice_ready=self.status['speech_ready'] and self.status['recognition_ready'])
   self.startup_trace.record('application','ready' if self.text_only or self.status.get('voice_ready') else 'degraded')
  except BaseException as error:
   ingress=locals().get('ingress_task')
   if ingress:
    ingress.cancel();await asyncio.gather(ingress,return_exceptions=True)
    if ingress in self.tasks:self.tasks.remove(ingress)
   if turn_task:
    turn_task.cancel();await asyncio.gather(turn_task,return_exceptions=True)
    if turn_task in self.tasks:self.tasks.remove(turn_task)
   for task in initializers:
    if not task.done():task.cancel()
   await asyncio.gather(*initializers,return_exceptions=True)
   await asyncio.gather(self.stt.close(),self.tts.close(),self.model.close(),return_exceptions=True)
   if isinstance(error,asyncio.CancelledError) or self.closed:raise
   component=getattr(error,'component','startup')
   self.startup_trace.record(component,'failed',error=error,diagnostics=getattr(error,'diagnostics',None))
   if self.workspace and self.workspace.development:self.workspace.development.incident('voice.prepare',error)
   self.state('error',ready=False,codex_ready=False,codex_availability='disconnected',components={name:('failed' if name==component else 'stopped') for name in ('codex','recognition','speech')},startup_error_component=component,error='ARGOS could not start '+{'codex':'Codex','recognition':'recognition','speech':'speech'}.get(component,'conversation')+'. Select the microphone to retry.')
 def make_speech_worker(self,provider):
  if provider=='fish':return Worker([sys.executable,ROOT/'runtime/fish_tts_worker.py'],self.speech_env,name='speech',startup_timeout=10,reply_timeout=12)
  if provider=='pocket':
   voice_root=USER_HOME/'.local/share/argos'
   python=voice_root/'voice-env/bin/python';models=voice_root/'models'
   if not python.is_file() or not all((models/f'peter-{tag}.safetensors').is_file() for tag in ('en','es')):return None
   env={**self.speech_env,'HF_HOME':str(USER_HOME/'.cache/huggingface'),'HF_TOKEN_PATH':os.devnull}
   return Worker([python,ROOT/'runtime/pocket_tts_worker.py',models],env,name='speech',startup_timeout=45,reply_timeout=12)
  return Worker([VOICE/'qwen-env/bin/python',ROOT/'runtime/tts_worker.py',self.sid],self.speech_env,name='speech',startup_timeout=360 if SPEECH_DEVICE=='cuda' else 600,reply_timeout=8 if SPEECH_DEVICE=='cuda' else 30)
 def warm_pocket(self):
  if self.pocket_warmup is not None:return
  self.pocket_worker=self.make_speech_worker('pocket')
  if not self.pocket_worker:return
  async def prepare():
   try:self.pocket_ready=await self.pocket_worker.start()
   except asyncio.CancelledError:raise
   except Exception as error:self.startup_trace.record('speech_fallback','failed',error=error)
  self.pocket_warmup=self.track_io(asyncio.create_task(prepare()))
 def speech_recovered(self,result,**voice):
  self.state(speech_ready=True,voice_ready=self.status.get('recognition_ready',False),audio_preparing=False,audio_error=None,speech_service_available=True,voice_streaming=result.get('streaming',False),speech_engine_pin=result.get('engine_pin'),startup_failures=[v for v in self.status.get('startup_failures',[]) if v!='speech'],components={**self.status.get('components',{}),'speech':'ready'},**voice)
 def local_speech_fallback(self,reason=None):
  if not SPEECH_LOCAL_FALLBACK or self.speech_provider not in {'fish','pocket'} or self.closed:return False
  previous=self.tts;from_fish=self.speech_provider=='fish'
  if from_fish:self.warm_pocket()
  pocket=from_fish and self.pocket_worker is not None
  provider='pocket' if pocket else 'qwen'
  self.speech_provider=provider;self.tts=self.pocket_worker if pocket else self.make_speech_worker(provider)
  ready=self.pocket_ready if pocket else None
  fallback_reason={402:'quota',429:'rate_limit',401:'credentials',403:'credentials'}.get(reason,reason if isinstance(reason,str) else 'unavailable')
  source={'fish_service_available':False,'speech_fallback_reason':fallback_reason,'fish_status':reason if type(reason) is int else None} if from_fish else {}
  voice={'speech_provider':provider,'voice':'Pocket TTS · Peter · local' if pocket else 'Qwen · Peter · local',**source}
  if ready:self.speech_recovered(ready,**voice)
  else:self.state(speech_ready=False,voice_ready=False,audio_preparing=True,speech_service_available=False,voice_streaming=False,speech_engine_pin=None,audio_error='Preparing local voice. The written response is available.',**voice)
  async def prepare():
   try:
    try:await previous.close()
    except Exception as error:self.startup_trace.record('speech','retire_failed',error=error)
    if ready:return
    if pocket:
     await asyncio.shield(self.pocket_warmup)
     if self.pocket_ready:
      self.speech_recovered(self.pocket_ready);return
     self.speech_provider='qwen';self.tts=self.make_speech_worker('qwen')
     self.state(speech_provider='qwen',voice='Qwen · Peter · local')
    self.speech_recovered(await self.tts.start())
   except asyncio.CancelledError:raise
   except Exception as error:
    self.startup_trace.record('speech','failed',error=error)
    self.state(speech_ready=False,voice_ready=False,audio_preparing=False,audio_error='Local voice could not start. Use the speaker control to retry.',startup_failures=list(dict.fromkeys(self.status.get('startup_failures',[])+['speech'])),components={**self.status.get('components',{}),'speech':'failed'})
  self.speech_recovery=self.track_io(asyncio.create_task(prepare()));return True
 async def prepare_audio(self,stage,*,failed_only=False):
  self.state(audio_preparing=True,audio_error=None)
  workers=[w for w,flag in [(self.stt,'recognition_ready'),(self.tts,'speech_ready')] if not failed_only or not self.status.get(flag)]
  async def start(worker):
   try:
    if failed_only:await worker.close()
    result=await worker.start(stage)
    self.status.setdefault('startup_seconds',{})[worker.name]=result['startup_seconds']
    values={'recognition_ready':True,'recognition_model':result.get('model'),'recognition_device':result.get('device')} if worker.name=='recognition' else {'speech_ready':True,'voice_streaming':result.get('streaming',False),'speech_engine_pin':result.get('engine_pin')}
    if worker.name=='speech':
     fish=self.speech_provider=='fish'
     values['speech_service_available']=None if fish else True
     if fish and SPEECH_LOCAL_FALLBACK:self.warm_pocket()
     if fish and not self.wake_reply_pcm and self.capture_requested and not self.status['output_muted']:
      self.track_io(asyncio.create_task(self.warm_wake_reply()))
    self.state(**values);return None
   except asyncio.CancelledError:raise
   except Exception as error:
    self.startup_trace.record(worker.name,'failed',error=error,diagnostics=getattr(error,'diagnostics',None))
    self.state(components={**self.status.get('components',{}),worker.name:'failed'})
    if worker.name=='speech' and self.speech_provider=='fish':
     reason='credentials' if getattr(error,'diagnostics',{}).get('code')=='speech_credential' else 'startup'
     if self.local_speech_fallback(reason):return None
    # Keep evidence accessible, without opening a repair panel or starting a
    # coding job while the foreground voice is still initializing.
    if self.workspace and self.workspace.development:self.workspace.development.incident('voice.prepare',error,notify=False)
    return worker.name
  # Recognition gets the first loading slot. Starting two large local model
  # imports simultaneously can starve cold boot; ordinary turns are unchanged.
  results=[]
  for worker in workers:
   results.append(await start(worker))
   if worker.name=='recognition' and self.status.get('recognition_ready') and self.capture_requested and not self.status.get('listening'):
    try:await self.listen(True)
    except Exception as error:
     self.state('error',listening=False,error='No se pudo abrir el micrófono configurado; la conversación por texto sigue disponible.')
     if self.workspace and self.workspace.development:self.workspace.development.incident('voice.capture',error,notify=False)
  failures=[name for name in results if name]
  if self.speech_recovery and not self.speech_recovery.done():
   self.state(startup_failures=failures)
   return
  self.state(audio_preparing=False,startup_failures=failures,voice_ready=self.status.get('speech_ready',False) and self.status.get('recognition_ready',False),audio_error=('No se pudo preparar el audio. Pulsa el altavoz para reintentar sin reiniciar la conversación.' if failures else None))
 async def retry_audio(self):
  async def stage(name,value):
   self.startup_trace.record(name,value);self.state(components={**self.status.get('components',{}),name:value})
  await self.prepare_audio(stage,failed_only=True)
  if self.capture_requested and self.status.get('recognition_ready') and not self.record:await self.listen(True)
 async def warm_wake_reply(self):
  try:
   self.wake_reply_pcm=await asyncio.to_thread(prepare_fish_wake_reply,self.wake_reply_path,PILOT/'private/credentials/fish-api.key')
   self.state(wake_reply_cached=bool(self.wake_reply_pcm))
  except Exception as error:self.startup_trace.record('wake_reply','unavailable',error=error)
 def recover_recognition(self):
  if self.closed or self.status.get('audio_preparing'):return
  self.state(recognition_ready=False,voice_ready=False,audio_preparing=True,audio_error='Reconnecting speech recognition.')
  self.recognition_recovery=self.track_io(asyncio.create_task(self.retry_audio()))
 async def listen(self,enabled):
  self.visual_choice_expires=0
  self.capture_requested=bool(enabled) and not self.no_capture
  self.input_active=False
  for group in list(self.voice_groups):self.reject_voice_group(group,'capture_stopped')
  self.rejected_voice_groups.clear()
  self.generation+=1
  await cancel_wake_reply(self)
  if getattr(self,'tts_active',False):self.tts.interrupt()
  await self.stop_player()
  await asyncio.gather(*(p.cancel() for p in tuple(getattr(self,'speech_pipelines',()))))
  if self.record and self.record.returncode is None:
   self.record.terminate();await self.record.wait()
  self.record=None
  if getattr(self,'capture_task',None):self.capture_task.cancel()
  await self.echo.stop()
  self.status['dialogue_open']=False
  self.emit({'type':'voice.input_level','level':0,'source':'capture_stopped'})
  if not enabled:
   self.state('off',listening=False,echo_cancellation=False)
   self.emit({'type':'voice.caption','text':'Microphone off.' if self.language=='en' else 'Micrófono apagado.'});return
  if self.no_capture:self.state('standby',listening=False);return
  target=MICROPHONE
  probe=await asyncio.create_subprocess_exec('pactl','-f','json','list','sources','short',stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.DEVNULL)
  data,_=await probe.communicate()
  if target not in {s['name'] for s in json.loads(data)}:
   self.state('error',listening=False,error='El micrófono configurado no está conectado.');return
  await self.echo.start(target)
  source=self.echo.source if self.echo.active else target
  self.record=await asyncio.create_subprocess_exec('pw-record','--target',source,'--raw','--rate=16000','--channels=1','--format=s16','-',stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.DEVNULL)
  self.capture_task=asyncio.create_task(self.capture())
  self.state('standby',listening=True,echo_cancellation=self.echo.active,error=None)
 async def capture(self):
  endpoint=Endpoint();claimed=False;meter_frames=0;group=None;utterance_frames=0
  try:
   while self.record and self.record.returncode is None:
    frame=await self.record.stdout.readexactly(640)
    meter_frames+=1
    if meter_frames%4==0:
     samples=struct.unpack('<320h',frame);rms=math.sqrt(sum(v*v for v in samples)/320)/32768
     self.emit({'type':'voice.input_level','level':min(1,rms*8),'source':'microphone_pcm'})
    if self.speaking and not self.echo.active:
     endpoint.reset();claimed=False;continue
    # End a bare name quickly. Give a normal sentence and a long dictation
    # progressively more room to breathe.
    waiting_for_name=not self.status['dialogue_open'] and utterance_frames<60
    endpoint.silence_frames=18 if waiting_for_name else 55 if utterance_frames>=300 else 30 if utterance_frames>=175 else 24
    audio=endpoint.feed(frame)
    if group is None and (endpoint.frames or audio):group=__import__('uuid').uuid4().hex;utterance_frames=0
    if group:utterance_frames+=1
    if endpoint.consecutive>=8 and not claimed:
     claimed=True;self.input_active=True
     if self.wake_reply_task is not None and not self.wake_reply_task.done():self.wake_reply_task.cancel()
     if self.status['dialogue_open'] and self.speaking:
      self.pause_player()
      self.state('thinking' if self.turn_running else 'listening')
    if audio:
     claimed=False;self.input_active=endpoint.last_end=='limit'
     if self.recognition_recovery is None or self.recognition_recovery.done():self.admit_voice_segment(audio,group)
    elif not endpoint.frames:
     claimed=False;self.input_active=False
     if not any(v.get('channel')=='voice' and not v.get('accepted') for v in self.input_requests.values()):self.resume_player()
    if endpoint.last_end=='silence' and group:
     self.end_voice_group(group);group=None;utterance_frames=0
  except asyncio.CancelledError:pass
  except asyncio.IncompleteReadError:
   if self.status['listening'] and not self.closed:self.state('error',listening=False,error='El micrófono dejó de enviar audio.')
  except Exception:self.state('error',listening=False,error='Se interrumpió la captura del micrófono.')
  finally:
   self.input_active=False
   if group and group in self.voice_groups:self.reject_voice_group(group,'capture_stopped')
   self.resume_player()
 def notify_native(self,value):
  if not self.loop.is_running():return
  def receive():
   if self.closed or not self.status['listening'] or self.status['output_muted'] or not self.status.get('speech_ready') or not value.get('artifacts'):return
   key=(value['project'],value['task_id'],value.get('run_id'));self.notices[key]=value
   while len(self.notices)>8:self.notices.popitem(last=False)
   self.schedule_notice()
  self.loop.call_soon_threadsafe(receive)
 def schedule_notice(self):
  if not self.notices or self.closed or self.input_active or self.input_requests or self.turn_running or self.speaking or getattr(self,'tts_active',False):return
  if not self.status['listening'] or self.status['output_muted'] or not self.status.get('speech_ready'):self.notices.clear();return
  if self.notice_task and not self.notice_task.done():return
  self.notice_task=asyncio.create_task(self.speak_notice());self.tasks.append(self.notice_task)
 async def speak_notice(self):
  _,value=self.notices.popitem(last=False);cap=value.get('capability') or '';language=self.language
  noun=('modelo' if cap.startswith(('design.','cad.')) else 'diagrama' if cap.startswith('diagram.') else 'resultado') if language=='es' else ('model' if cap.startswith(('design.','cad.')) else 'diagram' if cap.startswith('diagram.') else 'result')
  text=(f'El {noun} está listo para revisión.' if language=='es' else f'Your {noun} is ready for review.') if value.get('task_status')=='review' else (f'El {noun} está disponible.' if language=='es' else f'Your {noun} is available.')
  if value.get('loaded') and self.workspace and any(w['id']==value.get('panel') for w in self.workspace.windows):text+=(' La vista está abierta.' if language=='es' else ' The preview is open.')
  pipeline=SpeechPipeline(self,self.generation,language,event_type='voice.notice.delta')
  try:
   metrics=await pipeline.finish(text);metrics.update(record_type='notice',session_id=self.sid,task_id=value['task_id'],run_id=value.get('run_id'),model_calls=0,time=time.time())
   with (ROOT/'reports/voice-latency.jsonl').open('a') as output:output.write(json.dumps(metrics)+'\n')
  except BaseException:
   await pipeline.cancel()
  finally:self.loop.call_soon(self.schedule_notice)
 def restore_request_receipts(self):
  # Bounded diagnostic recovery, never a persistent action queue or effect replay.
  try:
   with (ROOT/'reports/voice-latency.jsonl').open('rb') as stream:
    stream.seek(0,2);size=stream.tell();stream.seek(max(0,size-65536));tail=stream.read().decode('utf-8',errors='replace')
   for line in tail.splitlines():
    try:row=json.loads(line)
    except ValueError:continue
    if row.get('record_type')=='request' and row.get('session_id')==self.sid and re.fullmatch('[a-f0-9]{32}',str(row.get('id',''))):self.request_receipts[row['id']]=row
   self.request_receipts=collections.OrderedDict(list(self.request_receipts.items())[-128:])
   for ident,row in list(self.request_receipts.items()):
    if row.get('state') in {'queued','running'}:self.request_event(ident,'interrupted',row.get('channel','voice'),reason='previous_process_ended',effects_replayed=False,tasks_cancelled=False)
  except OSError:pass
 def append_latency(self,record):
  try:
   reports=ROOT/'reports';reports.mkdir(parents=True,exist_ok=True)
   with (reports/'voice-latency.jsonl').open('a') as output:output.write(json.dumps(record)+'\n')
  except OSError:self.emit({'type':'voice.telemetry_error','code':'request_receipt_unavailable','id':record.get('id') or record.get('request_id')})
 def request_event(self,ident,state,channel='voice',**values):
  request=self.input_requests.get(ident,{})
  record={'record_type':'request','time':time.time(),'session_id':self.sid,'id':ident,'state':state,'channel':channel,**input_elapsed(request,time.monotonic()),**values}
  if 'user_feedback_cue' in request:
   record['feedback_checked']=True
   record['feedback_version']=FEEDBACK_VERSION
   if request['user_feedback_cue']:
    record['user_feedback_cue']=request['user_feedback_cue']
    if request['user_feedback_cue']=='correction':record['user_correction_cue']=True
  self.request_receipts[ident]=record;self.request_receipts.move_to_end(ident)
  while len(self.request_receipts)>128:
   old,_=self.request_receipts.popitem(last=False)
   if old not in self.input_requests:self.input_digests.pop(old,None)
  self.emit({'type':'voice.request',**record})
  self.append_latency(record)
 def admit_input(self,payload,channel,ident=None):
  ident=ident or __import__('uuid').uuid4().hex
  if not re.fullmatch('[a-f0-9]{32}',ident):raise ValueError('Invalid request identity')
  digest=hashlib.sha256(payload.encode() if isinstance(payload,str) else payload).hexdigest()
  if ident in self.input_requests or ident in self.request_receipts:
   if ident in self.input_digests and self.input_digests[ident]!=digest:raise ValueError('Request identity already belongs to another input')
   return ident
  if len(self.input_requests)>=16 or self.queue.full():
   self.request_event(ident,'rejected',channel,reason='input_capacity',accepted=False)
   self.emit({'type':'voice.caption','text':'Please slow down; that request was not accepted. Pending requests are retained.' if self.language=='en' else 'Más despacio; esa petición no se ha aceptado. Las pendientes siguen guardadas.'})
   return None
  self.input_requests[ident]={'channel':channel,'accepted':channel=='text','received_at':time.monotonic()}
  if channel=='text':self.input_requests[ident]['user_feedback_cue']=explicit_feedback(payload)
  self.input_digests[ident]=digest
  self.queue.put_nowait((payload,ident))
  if channel=='text':self.request_event(ident,'queued',channel,accepted=True)
  return ident
 async def interrupt_speech(self):
  self.generation+=1
  await cancel_wake_reply(self)
  self.emit({'type':'voice.speech_interrupted','id':self.status.get('request_id')})
  if getattr(self,'tts_active',False):self.tts.interrupt()
  await self.stop_player()
  await asyncio.gather(*(p.cancel() for p in tuple(getattr(self,'speech_pipelines',()))))
 def pause_player(self):
  player=self.player
  if player and player.returncode is None and self.paused_player is not player and hasattr(signal,'SIGSTOP'):
   with contextlib.suppress(ProcessLookupError):player.send_signal(signal.SIGSTOP);self.paused_player=player;self.emit({'type':'voice.level','level':0})
 def resume_player(self):
  player=self.paused_player;self.paused_player=None
  if player and player.returncode is None:
   with contextlib.suppress(ProcessLookupError):player.send_signal(signal.SIGCONT)
 def track_io(self,task):
  self.tasks.append(task)
  def finished(value):
   if value in self.tasks:self.tasks.remove(value)
  task.add_done_callback(finished)
  return task
 def infer_visual(self,text):
  if not self.workspace:return None,False
  visible=[w for w in getattr(self.workspace,'windows',()) if not w.get('minimized')]
  focused=len(visible)==1 or any(w.get('focused') for w in visible)
  recent=self.recent_visual
  scope=recent[0] if recent and recent[1]>time.monotonic() else None
  return visual_intent(text,recent=scope,focused=focused)
 def speak_input_reply(self,text,language):
  # Recognition must be able to hear the answer while this question plays.
  # Register synchronously so even immediately queued input can interrupt it.
  receipt=SpeechPipeline(self,self.generation,language,event_type='voice.notice.delta')
  self.input_reply=receipt
  async def deliver():
   try:
    if receipt.valid():await receipt.finish(text)
   except Exception as error:
    if receipt.valid():await receipt.cancel()
    if self.workspace and self.workspace.development:self.workspace.development.incident('voice.input_reply',error)
   finally:
    if self.input_reply is receipt:self.input_reply=None
  self.track_io(asyncio.create_task(deliver()))
 def admit_voice_segment(self,audio,group):
  if group in self.rejected_voice_groups:return None
  ident=self.admit_input(audio,'voice')
  if ident is None:self.reject_voice_group(group,'input_capacity');return None
  state=self.voice_groups.setdefault(group,{'ids':[],'parts':[],'pending':0,'closed':False,'seconds':0})
  state['ids'].append(ident);state['pending']+=1;self.input_requests[ident]['voice_group']=group
  return ident
 def reject_voice_group(self,group,reason):
  state=self.voice_groups.pop(group,None)
  if state:
   for ident in state['ids']:self.input_requests.pop(ident,None);self.input_digests.pop(ident,None)
   self.request_event(state['ids'][0],'rejected','voice',accepted=False,reason=reason)
  if not state or not state['closed']:self.rejected_voice_groups.add(group)
  if reason=='utterance_too_long':self.emit({'type':'voice.caption','text':'That intervention is too long; please split it up.' if self.language=='en' else 'La intervención es demasiado larga; divídela en partes.'})
  elif reason=='recognition_failed' and self.status.get('dialogue_open'):self.emit({'type':'voice.caption','text':"I couldn't recognize that intervention. Please repeat it." if self.language=='en' else 'No he podido reconocer esa intervención. Repítela, por favor.','error':True})
 def end_voice_group(self,group):
  if group in self.rejected_voice_groups:self.rejected_voice_groups.discard(group);return
  if group in self.voice_groups:
   state=self.voice_groups[group];state['closed']=True
   request=self.input_requests.get(state['ids'][0])
   if request is not None:request['endpoint_at']=time.monotonic()
   self.flush_voice_group(group)
 def flush_voice_group(self,group):
  state=self.voice_groups.get(group)
  if not state or not state['closed'] or state['pending']:return
  self.voice_groups.pop(group);ident=state['ids'][0];parts=state['parts'];text=' '.join(p.get('text','').strip() for p in parts).strip()
  if len(text)>12000:
   for entry in state['ids']:self.input_requests.pop(entry,None);self.input_digests.pop(entry,None)
   self.request_event(ident,'rejected','voice',accepted=False,reason='utterance_too_long');self.emit({'type':'voice.caption','text':'That intervention is too long; please split it up.' if self.language=='en' else 'La intervención es demasiado larga; divídela en partes.'});return
  result={**(parts[-1] if parts else {}),'text':text,'seconds':sum(p.get('seconds',0) for p in parts),'audio_seconds':state['seconds'],'decode_passes':sum(p.get('decode_passes',1) for p in parts),'segments':len(parts)}
  for entry in state['ids'][1:]:self.input_requests.pop(entry,None);self.input_digests.pop(entry,None)
  if ident in self.input_requests:self.input_requests[ident].pop('voice_group',None)
  complete=({'recognized_voice':result},ident)
  try:self.queue.put_nowait(complete)
  except asyncio.QueueFull:self.track_io(asyncio.create_task(self.queue.put(complete)))
 async def recognize_inputs(self):
  while not self.closed:
   payload,ident=await self.queue.get();channel='text' if isinstance(payload,str) else 'voice'
   try:
    if ident not in self.input_requests:continue  # A rejected/stopped utterance is not a new request.
    detected=None;probability=0;recognition=None;text=payload
    if channel=='voice':
     if not self.status['listening'] and not self.no_capture:
      self.request_event(ident,'rejected',channel,accepted=False,reason='capture_stopped');self.input_requests.pop(ident,None);self.input_digests.pop(ident,None);continue
     if not self.turn_running and self.status['dialogue_open'] and isinstance(payload,bytes) and len(payload)>4*32000:self.state('transcribing')
     group=self.input_requests.get(ident,{}).get('voice_group')
     if group in self.rejected_voice_groups:self.input_requests.pop(ident,None);self.input_digests.pop(ident,None);continue
     if not isinstance(payload,dict) and self.recognition_recovery is not None and not self.recognition_recovery.done():
      if group:self.reject_voice_group(group,'recognition_recovering')
      else:self.input_requests.pop(ident,None);self.input_digests.pop(ident,None)
      continue
     result=payload['recognized_voice'] if isinstance(payload,dict) else await self.stt.call({
      'pcm':base64.b64encode(payload).decode(),'previous_language':self.language,
      'waiting_for_wake':not self.status['dialogue_open']})
     if result.get('code')=='recognition_failed':raise RuntimeError('Local speech recognition failed')
     if group:
      state=self.voice_groups.get(group)
      if state:
       state['pending']-=1;state['parts'].append(result);state['seconds']+=len(payload)/32000 if isinstance(payload,bytes) else result.get('audio_seconds',0)
       if state['seconds']>90:self.reject_voice_group(group,'utterance_too_long')
       else:self.flush_voice_group(group)
      continue
     if not self.status['listening'] and not self.no_capture:
      self.request_event(ident,'rejected',channel,accepted=False,reason='capture_stopped');self.input_requests.pop(ident,None);self.input_digests.pop(ident,None);continue
     text=result.get('text','');detected=result.get('language');probability=result.get('language_probability',0);recognition={k:result[k] for k in ('seconds','decode_passes','audio_seconds','segments') if k in result}
     from maintenance.controller import clean
     if clean(text)!=text:raise ValueError('Sensitive speech input was not admitted')
     invocation=voice_invocation(text)
     if invocation is not None:self.status['dialogue_open']=True;text=invocation
     if not self.status['dialogue_open']:
      self.input_requests.pop(ident,None);self.input_digests.pop(ident,None);continue  # Standby noise was never accepted.
     if not text.strip():
      request=self.input_requests.pop(ident,{})
      self.input_digests.pop(ident,None)
      if invocation is not None:
       if self.speaking or getattr(self,'tts_active',False):await self.interrupt_speech()
       self.state('thinking' if self.turn_running else 'listening',dialogue_open=True,error=None)
       self.emit({'type':'voice.wake','reply':'Sir.'})
       if self.wake_reply_pcm and not self.input_active:
        self.wake_reply_task=self.track_io(asyncio.create_task(play_wake_reply(self,self.wake_reply_pcm,self.generation)))
       self.append_latency({'record_type':'wake','time':time.time(),'recognition':recognition,'model_calls':0,
                            'local_reply_cached':bool(self.wake_reply_pcm),**input_elapsed(request,time.monotonic())})
      continue
     self.input_requests[ident]['user_feedback_cue']=explicit_feedback(text)
     self.input_requests[ident]['accepted']=True;self.request_event(ident,'queued',channel,accepted=True)
    language=choose_language(text,self.language,detected,probability);norm=normalized(text)
    await cancel_wake_reply(self)
    if self.input_reply is not None:await self.interrupt_speech()
    modes={'modo ultra':'ultra','activa el modo ultra':'ultra','activa modo ultra':'ultra','switch to ultra mode':'ultra','ultra mode':'ultra',
           'modo rapido':'fast','activa el modo rapido':'fast','vuelve al modo rapido':'fast','switch to fast mode':'fast','fast mode':'fast',
           'modo automatico':'auto','activa el modo automatico':'auto','switch to automatic mode':'auto','auto mode':'auto'}
    if norm in modes:
     await self.command('mode',mode=modes[norm])
     self.request_event(ident,'completed',channel,route='conversation_mode',model_calls=0)
     self.input_requests.pop(ident,None);continue
    pending_visual=self.visual_choice_expires>time.monotonic()
    prior_visual_text=self.visual_choice_text
    self.visual_choice_expires=0
    self.visual_choice_text=None
    source=chosen_source(norm) if pending_visual else None
    ambiguous=False
    if source is not None:
     self.input_requests[ident]['visual_reference']=prior_visual_text
    else:
     source,ambiguous=self.infer_visual(text)
    if source is not None:
     self.input_requests[ident]['visual_source']=source
    if norm in _CHECK_PREFIX and getattr(self.workspace,'camera',None):
     # A source spoken separately can complete the user's unfinished question.
     self.visual_choice_expires=time.monotonic()+8
     self.visual_choice_text=text
    # Revoke a pending image as soon as newer user input arrives.
    workspace_vision=getattr(self.workspace,'workspace_observation',None)
    if self.active_request_id:
     for observation in (getattr(self.workspace,'camera',None),workspace_vision):
      if observation:observation.revoke(self.active_request_id,ident)
    clarify=_VISUAL_CHOICE_PROMPT[language] if ambiguous else None
    if clarify:
     self.visual_choice_expires=time.monotonic()+45
     self.visual_choice_text=text
     await self.interrupt_speech()
     self.emit({'type':'voice.answer','id':ident,'text':clarify,'language':language})
     self.request_event(ident,'awaiting_input',channel,route='visual_reference',reason='choose_camera_or_workspace',model_calls=0)
     self.speak_input_reply(clarify,language)
     self.input_requests.pop(ident,None);continue
    from .discord import command as discord_command
    discord=discord_command(text) if self.workspace else None
    if discord:
     await self.start_discord(discord,ident,channel,language,text);continue
    if norm in {'are you there','are you still there','can you hear me','are you listening','me escuchas','estas ahi','sigues ahi'}:
     # Complete presence checks need no second model or search cancellation.
     await self.interrupt_speech();self.request_event(ident,'running',channel,route='foreground_status',model_calls=0)
     message='Aquí estoy.' if language=='es' else "I'm here, sir."
     if self.turn_running:message+=' La consulta anterior sigue en curso.' if language=='es' else ' The previous enquiry is still running.'
     self.emit({'type':'voice.answer','id':ident,'text':message,'language':language})
     self.request_event(ident,'completed',channel,route='foreground_status',model_calls=0)
     self.speak_input_reply(message,language)
     self.input_requests.pop(ident,None);continue
    if norm in {'stop listening','turn off the microphone','deja de escuchar','apaga el microfono','no escuches','stop','silence','silencio','basta','para de hablar','cancel the current response','cancel the answer','cancela la respuesta'}:
     await self.interrupt_speech()
     if norm in {'cancel the current response','cancel the answer','cancela la respuesta'} and self.turn_running:self.model.interrupt()
     if norm in {'stop listening','turn off the microphone','deja de escuchar','apaga el microfono','no escuches'}:await self.listen(False)
     self.request_event(ident,'completed',channel,operation='input_or_speech_control',tasks_cancelled=False);self.input_requests.pop(ident,None);continue
    panel=workspace_shortcut(norm) if self.workspace else None
    if panel:
     self.emit(panel)
     self.request_event(ident,'completed',channel,route='workspace_shortcut',status='presentation_requested',model_calls=0)
     self.input_requests.pop(ident,None);continue
    # A slow Firefox acknowledgement is I/O, not a General inference turn.
    from .media import command as media_command
    music=media_command(norm) if self.workspace else None
    if music and (not self.media_task or self.media_task.done()):
     await self.start_media(music,ident,channel,language,text);continue
    # Local presentation is independent of the busy General turn, using the same Broker.
    from .visual_workspace import direct as visual_direct
    try:local=visual_direct(text,getattr(self.workspace,'visual',{})) if self.workspace else None
    except ValueError as error:
     self.request_event(ident,'awaiting_input',channel,reason='ambiguous_presentation');self.emit({'type':'voice.caption','text':str(error)});self.input_requests.pop(ident,None);continue
    if local and self.turn_running:
     await self.interrupt_speech();previous=self.status.get('request_id');previous_language=self.language
     self.status['request_id']=ident;self.language=language;self.status['error']=None;self.request_event(ident,'running',channel)
     await self.direct_operation('workspace',local,self.generation,'Workspace updated.' if language=='en' else 'Espacio actualizado.')
     self.request_event(ident,'failed' if self.request_receipts.get(ident,{}).get('state')=='failed' else 'completed',channel,route='direct_capability')
     self.status['request_id']=previous;self.language=previous_language;self.input_requests.pop(ident,None);continue
    if self.turn_running or self.speaking or getattr(self,'tts_active',False):await self.interrupt_speech()
    self.input_requests[ident]['ready_at']=time.monotonic()
    steering=getattr(getattr(self,'model',None),'steer',None)
    if self.turn_running and callable(steering):
     parent=self.active_request_id
     self.input_requests[ident].update(steering_parent=parent,speech_generation=self.generation,language=language,steering_text=text)
     camera=getattr(self.workspace,'camera',None)
     source=self.input_requests[ident].get('visual_source')
     camera_scope={'scope':True} if source=='camera' else {}
     workspace_scope={'scope':source} if source is not None and source!='camera' else {}
     hint={'camera_observation':True} if camera and camera.would_authorize_steer(parent,ident,text,**camera_scope) else {}
     if workspace_vision and workspace_vision.would_authorize_steer(parent,ident,text,**workspace_scope):hint['workspace_observation']=True
     if hint and self.input_requests[ident].get('visual_reference'):hint['visual_reference']=self.input_requests[ident]['visual_reference']
     admission=await steering(text,ident,parent,**hint)
     if admission.get('status')=='not_active' and self.turn_running and parent==self.active_request_id:
      # One bounded startup-boundary retry, never another model turn/effect.
      await asyncio.sleep(.08);admission=await steering(text,ident,parent,**hint)
     if admission.get('accepted') is True:continue
     if admission.get('status')!='not_active':
      self.request_event(ident,'awaiting_input',channel,route='native_steer',reason='steer_unconfirmed',effects_replayed=False)
      self.emit({'type':'voice.caption','id':ident,'text':'No puedo confirmar la entrega de esa intervención; no la repetiré automáticamente.' if language=='es' else "I couldn't confirm delivery of that intervention; I won't replay it automatically."})
      if parent!=self.active_request_id:self.input_requests.pop(ident,None)
      continue
    if self.turn_running:
     self.request_event(ident,'queued',channel,accepted=True,waiting_for='current_conversation',pending_requests=self.recognized.qsize()+1,**({'steer_fallback':admission} if callable(steering) else {}))
     self.state('thinking')
     self.emit({'type':'voice.caption','id':ident,'text':'He recibido tu pregunta; la consulta actual sigue en curso.' if language=='es' else 'Your question is retained; the current enquiry is still running.'})
    await self.recognized.put((text,ident,channel,detected,probability,recognition))
   except Exception as error:
    group=self.input_requests.get(ident,{}).get('voice_group')
    if group:self.reject_voice_group(group,'recognition_failed')
    self.request_event(ident,'failed',channel,reason=type(error).__name__);self.input_requests.pop(ident,None)
    if isinstance(error,WorkerConnectionError) and error.component=='recognition':self.recover_recognition()
    if self.workspace and self.workspace.development:self.workspace.development.incident('voice.ingress',error,notify=False)
   finally:
    self.queue.task_done()
    if not self.input_active and not any(v.get('channel')=='voice' and not v.get('accepted') for v in self.input_requests.values()):self.resume_player()
    if self.status.get('phase')=='transcribing' and not self.turn_running and not self.speaking and not getattr(self,'tts_active',False):
     self.state('listening' if self.status.get('dialogue_open') else 'standby')
 async def turns(self):
  while not self.closed:
   text,ident,channel,detected,probability,recognition=await self.recognized.get()
   try:
    self.request_event(ident,'running',channel,queue_wait_seconds=max(0,time.monotonic()-self.input_requests.get(ident,{}).get('ready_at',time.monotonic())))
    await self.accept(text,detected,probability,self.generation,direct=True,recognition=recognition,request_id=ident,channel=channel)
    outcome=self.request_receipts.get(ident,{}).get('state')
    if outcome not in {'interrupted','failed','completed'}:self.request_event(ident,'completed',channel)
   except Exception as error:
    self.request_event(ident,'failed',channel,reason=type(error).__name__,diagnostics=getattr(error,'diagnostics',{}))
    if self.workspace and self.workspace.development:self.workspace.development.incident('voice.turn',error)
    if isinstance(error,WorkerConnectionError) and error.component=='codex':
     self.state('error',ready=False,codex_ready=False,codex_availability='disconnected',startup_error_component='codex',error='Codex lost its connection. Select the microphone to reconnect.' if self.language=='en' else 'Se perdió la conexión con Codex. Pulsa el micrófono para reconectar.')
    else:self.state('error',error='La petición no pudo completarse. Puedes volver a hablar.')
   finally:
    self.input_requests.pop(ident,None);self.recognized.task_done();self.schedule_notice()
    if self.status['listening'] and not self.speaking and self.status['ready']:self.state('listening' if self.status['dialogue_open'] else 'standby')
 async def accept(self,text,detected=None,probability=0,generation=None,*,direct=False,recognition=None,request_id=None,channel=None):
  if not text.strip():return
  generation=self.generation if generation is None else generation
  invocation=voice_invocation(text)
  if invocation is not None:self.status['dialogue_open']=True;text=invocation
  norm=normalized(text)
  if norm in {'stop listening','turn off the microphone','deja de escuchar','apaga el microfono','no escuches'}:
   self.language=choose_language(text,self.language,detected,probability);await self.listen(False);return
  if not self.status['dialogue_open'] and not direct:return
  if not text.strip():self.emit({'type':'voice.wake'});self.state('listening',dialogue_open=True,error=None);return
  # A recorded failure belongs to the previous request. Clear it only after
  # accepting a new addressed turn; passive standby audio must not erase it.
  self.status['error']=None
  self.language=choose_language(text,self.language,detected,probability)
  self.status['request_id']=request_id or __import__('uuid').uuid4().hex
  self.emit({'type':'voice.accepted','id':self.status['request_id'],'channel':channel or ('text' if direct else 'voice')})
  self.emit({'type':'voice.transcript','text':text,'language':self.language})
  simple=re.sub(r'^(?:(?:can|could|would) you (?:please )?|puedes |podrias |por favor |please )','',norm)
  simple=re.sub(r'(?: por favor| please| real quick)$','',simple).strip(' .!?')
  if norm in {'eso es todo','hasta luego',"that's all",'that is all','goodbye'}:
   self.status['dialogue_open']=False
   await self.reply('Goodbye.' if self.language=='en' else 'Hasta luego.',generation)
   return
  if norm in {'stop','silence','silencio','basta','para de hablar'}:
   await self.interrupt_speech();self.state('listening');return
  if norm in {'unmute your voice','turn your voice on','enable speech','activa la voz','activa tu voz'}:
   await self.command('output',enabled=True)
   await self.reply('Voice enabled.' if self.language=='en' else 'Voz activada.',generation);return
  if self.workspace and re.fullmatch(r'(?:open|show|show me|abre|muestra|muestrame) (?:obsidian|(?:the )?obsidian vault)',simple):
   await self.direct_operation('notes',{'action':'vault_show'},generation,'');return
  if self.workspace and simple in {'clear workspace','clear the workspace','clear the screen','close all windows','close all workspace windows','limpia el workspace','limpia el espacio de trabajo','limpiar el espacio de trabajo','cierra todas las ventanas','cierra todas las ventanas del workspace'}:
   from .visual_workspace import current_scope
   try:scope={} if 'all ' in simple or 'todas ' in simple else current_scope(self.workspace.visual,self.workspace.windows)
   except ValueError as error:await self.reply(str(error),generation);return
   await self.direct_operation('workspace',{'action':'clear',**scope},generation,'Workspace cleared.' if self.language=='en' else 'Espacio de trabajo despejado.');return
  if self.workspace:
   from .visual_workspace import direct as visual_direct
   try:visual=visual_direct(simple,getattr(self.workspace,'visual',{}))
   except ValueError as error:
    await self.reply(str(error),generation);return
   if visual:
    await self.direct_operation('workspace',visual,generation,'Display updated.' if self.language=='en' else 'Pantallas actualizadas.');return
  if self.workspace:
   from .media import command as media_command
   music=media_command(simple)
   if music:
    if self.media_task and not self.media_task.done():await asyncio.shield(self.media_task)
    await self.direct_operation('media',music,generation,'Enseguida.' if self.language=='es' else 'Certainly.');return
  install=re.fullmatch(r'(?:install|instala|instalar) ([a-z0-9-]+)',simple)
  if self.workspace and install:
   from .app_install import installable
   app={'calculadora':'calculator'}.get(install[1],install[1])
   if app in installable():
    await self.direct_operation('apps',{'action':'install','id':app},generation,'');return
  launch=re.fullmatch(r'(?:open|launch|start|abre|abrir|inicia)(?: (?:the|el|la))? (firefox|browser|navegador|calculadora|calculator|dolphin|discord|steam|obsidian|krita|blender|vlc|vs code|visual studio code|code oss)',simple)
  if self.workspace and launch:
   app={'browser':'firefox','navegador':'firefox','calculadora':'calculator','vs code':'code','visual studio code':'code','code oss':'code-oss'}.get(launch[1],launch[1])
   await self.direct_operation('apps',{'action':'open','id':app},generation,'Launch requested.' if self.language=='en' else 'Apertura solicitada.')
   return
  camera={'show me the back of the model':'back','rotate the model so i can see the back':'back','rotate the model to the back':'back','muestra la parte trasera del modelo':'back','zoom in':'zoom_in','acerca el modelo':'zoom_in','zoom out':'zoom_out','aleja el modelo':'zoom_out','reset the camera':'reset','restablece la camara':'reset','fit the model':'fit','ajusta el modelo':'fit','show the dimensions':'dimensions','muestra las dimensiones':'dimensions','show the grid':'grid','muestra la rejilla':'grid','orthographic view':'orthographic','vista ortografica':'orthographic','perspective view':'perspective','vista perspectiva':'perspective'}
  if self.workspace and simple in camera:
   candidates=[w for w in self.workspace.windows if w.get('kind')=='artifact' and (w.get('viewer',{}).get('position') or __import__('pathlib').Path((w.get('artifact') or {}).get('path') or (w.get('artifact') or {}).get('file','')).suffix.lower() in {'.stl','.glb','.step','.stp'})];focused=[w for w in candidates if w.get('focused')]
   if len(focused)==1 or len(candidates)==1:
    w=(focused or candidates)[0];await self.direct_operation('workspace',{'action':'visual','operation':'viewer','panel':w['id'],'viewer_operation':camera[simple]},generation,'View updated.' if self.language=='en' else 'Vista actualizada.');return
  if self.workspace and simple in {'start taking notes','take notes','empieza a tomar notas','toma notas'}:
   self.workspace.notes.turn=__import__('uuid').uuid4().hex
   await self.direct_operation('notes',{'action':'start','title':'Notas'},generation,'Ready for your notes.' if self.language=='en' else 'Listo para tomar notas.');return
  panel=workspace_shortcut(simple) if self.workspace else None
  if panel:
   self.emit(panel);return
  note=re.fullmatch(r'(?:anota(?: que)?|apunta(?: que)?|note(?: that)?|add a note) (.+)',text,re.I)
  if self.workspace and note:
   self.workspace.notes.turn=__import__('uuid').uuid4().hex
   await self.direct_operation('notes',{'action':'append','text':note[1]},generation,'Noted.' if self.language=='en' else 'Anotado.');return
  saved_diagram=re.fullmatch(r'(?:show(?: me)?|open|reopen|muestrame|muestra|abre)(?: the| a| el| un)?(?: existing| saved| guardado)? (?:diagram|diagrama|diagram of how (?:you work|argos works)|argos architecture diagram|diagrama de (?:como (?:funcionas|funciona argos)|argos))',simple)
  named_artifact=re.fullmatch(r'(?:open|show|reopen|abre|muestra)(?: the| el)?(?: saved| existing| guardado)? ([a-z0-9][a-z0-9_ .-]{0,100}\.(?:html|glb|stl|step|stp))',simple)
  if (saved_diagram or named_artifact) and self.workspace and self.workspace.projects.enabled:
   query=named_artifact[1] if named_artifact else 'argos' if 'argos' in simple or 'you work' in simple or 'funcionas' in simple else ''
   result=await asyncio.to_thread(run_direct_request,self.workspace,self.status.get('request_id'),{'tool':'projects','arguments':{'action':'artifact_find','query':query,'kind':'model' if named_artifact and not query.endswith('.html') else 'diagram'}})
   found=result.get('artifacts',[])
   if named_artifact:found=[r for r in found if Path(r['ref']['path']).name.casefold()==query]
   architecture=[r for r in found if r.get('capability')=='diagram.architecture']
   if not named_artifact and len(architecture)==1:found=architecture
   if len(found)==1:
    await self.direct_operation('workspace',{'action':'visual','operation':'present','ref':found[0]['ref']},generation,'Diagram reopened.' if self.language=='en' else 'Diagrama abierto.');return
   if found:
    await self.reply(('Which saved diagram: ' if self.language=='en' else '¿Qué diagrama guardado: ')+', '.join(r['ref']['path'][:60] for r in found[:3])+'?',generation);return
  panels={'agentes':'agents','agents':'agents','fuentes':'sources','sources':'sources','navegador':'browser','browser':'browser','ultima respuesta':'summary','last answer':'summary','resumen':'summary','wikipedia':'browser'}
  match=re.fullmatch(r'(?:(?:can you|could you|puedes|por favor|please) )?(?:show me|show|open|muestrame|muestra|abre)(?: (?:the|your|el|los|las|tus|mis|un|una))? (agents|agentes|fuentes|sources|navegador|browser|ultima respuesta|last answer|resumen|wikipedia)',norm)
  if match:
   selected=match[1]
   for term,kind in panels.items():
    if term==selected:
     intent={'type':'window.open','id':kind,'kind':kind,'title':{'agents':'Agentes','sources':'Fuentes','browser':'Navegador','summary':'Última respuesta'}[kind]}
     if kind=='summary':intent['id']='last-answer-'+hashlib.sha256(self.last_answer.encode()).hexdigest()[:12];intent['text']=self.last_answer or ('No previous answer yet.' if self.language=='en' else 'Todavía no hay una respuesta anterior.')
     if term=='wikipedia':intent['url']='https://es.wikipedia.org/'
     self.emit({'type':'presentation','actor':'argos','intent':intent});self.state('listening');return
  if norm in {'organiza las ventanas','ordena las ventanas','arrange the windows','arrange windows'}:
   self.emit({'type':'presentation','actor':'argos','intent':{'type':'workspace.arrange'}});return
  if norm in {'cierra argos','cerrar argos','close argos','quit argos'}:
   self.emit({'type':'app.close'});return
  if simple in {'retry codex','check codex','reintenta codex','comprueba codex'}:
   await self.command('retry_codex');return
  if simple in {'open chatgpt','open chatgpt in the browser','abre chatgpt','abre chatgpt en el navegador'}:
   try:await self.command('open_chatgpt')
   except (OSError,ValueError) as error:
    self.request_event(request_id,'failed',channel or 'voice',reason='browser_unavailable',model_calls=0)
    await self.reply(str(error)[:180],generation)
   return
  if self.status.get('codex_availability')=='limited' or getattr(self,'checking_codex',False):
   reason='codex_usage_check' if getattr(self,'checking_codex',False) else 'codex_usage_limit'
   self.request_event(request_id,'failed',channel or 'voice',reason=reason,model_calls=0)
   if reason=='codex_usage_check':
    message='Checking Codex availability.' if self.language=='en' else 'Estoy comprobando si Codex está disponible.'
   else:message=self.codex_quota_message()
   await self.reply(message,generation);return
  self.state('thinking');self.turn_running=True
  self.active_request_id=request_id or self.status.get('request_id')
  request_id=self.active_request_id
  request=self.input_requests.get(request_id,{})
  source=request.get('visual_source')
  if source is None:source,_=self.infer_visual(text)
  scope={'visual_source':source} if source is not None else {}
  if self.workspace:self.workspace.begin_turn(request_id,text=text,**scope)
  camera=getattr(self.workspace,'camera',None)
  workspace_vision=getattr(self.workspace,'workspace_observation',None)
  camera_expected=bool(camera and camera.authorized_for(request_id,request_id))
  workspace_expected=bool(workspace_vision and workspace_vision.authorized_for(request_id,request_id))
  image_action='camera_observe' if camera_expected else 'workspace_observe' if workspace_expected else None
  if image_action:self.request_event(request_id,'running',channel or ('text' if direct else 'voice'),expected_capability='workspace.'+image_action)
  else:self.recent_visual=None
  pipeline=SpeechPipeline(self,generation,self.language);web_calls=0;started=time.monotonic()
  ingress={'foreground_queue_seconds':max(0,started-request.get('ready_at',started)),'input_to_model_seconds':max(0,started-request.get('received_at',started))}
  origin=input_elapsed(request,started)
  if origin:ingress.update(input_origin=origin['input_origin'],input_to_turn_seconds=origin['elapsed_since_input_seconds'])
  presentation_epoch=self.workspace.epoch if self.workspace else 0
  # Native capability transitions provide real progress. A verb anywhere in an
  # exploratory sentence is not admission and must not trigger "Certainly".
  # Presentation hint only: native Hermes still interprets the request and owns tools.
  explicit=bool(re.match(r'^(?:(?:can|could|would) you |please |puedes |podrias |por favor )?(?:research|investigate|investiga|investigar|busca informacion|investiga informacion)\b',norm))
  delivered=False;seen_deliveries=set();stage_times={};selected_urls=set();compactions=0;last_source_speech=-10;process_started=False;spoken_groups=set();routine_success=False;routine_failed=False;other_work=False;steered=set();foreground_steered=False;focus_request=None
  def start_process():
   nonlocal process_started
   if process_started:return
   process_started=True;self.emit({'type':'process.started','id':'web-research','title':'Research' if self.language=='en' else 'Investigación web','language':self.language,'status':'Searching sources…' if self.language=='en' else 'Buscando fuentes…'})
  if explicit:
   pipeline.public_speech=False;start_process()
   await pipeline.status("I'll look into it." if self.language=='en' else 'Lo investigo.')
  workspace_actions={'clear','arrange','close','focus','minimize','restore','maximize','move','pin','unpin','layout'}
  visual_actions={'hide','show','distribute','primary','move','swap','only','return','close','fullscreen','fullscreen_all','panel_move','resize'}
  requested_information=bool(re.search(r'\b(?:why|explain|what|how|which|compare|recommend|tell me|let me know|explica|por que|que es|cual|compara|recomienda|dime|avisame|confirmame)\b',simple))
  def quiet_result():return routine_success and not routine_failed and not other_work and not requested_information
  async def event(packet):
   nonlocal web_calls,delivered,compactions,last_source_speech,routine_success,routine_failed,other_work,pipeline,generation,foreground_steered,focus_request
   if packet.get('event')=='input.steer':
    ident=packet.get('steering_request_id');pending=self.input_requests.get(ident,{})
    if packet.get('accepted') is True and pending.get('steering_parent')==request_id:
     steered.add(ident)
     source_for_steer=pending.get('visual_source')
     steer_scope={'visual_source':source_for_steer} if source_for_steer is not None else {}
     if self.workspace and hasattr(self.workspace,'steer_turn'):self.workspace.steer_turn(request_id,ident,pending.get('steering_text',''),**steer_scope)
     self.emit({'type':'voice.accepted','id':ident,'channel':pending['channel']})
     expectation={'expected_capability':'workspace.camera_observe'} if camera and camera.authorized_for(request_id,ident) else {}
     if workspace_vision and workspace_vision.authorized_for(request_id,ident):expectation={'expected_capability':'workspace.workspace_observe'}
     self.request_event(ident,'running',pending['channel'],route='native_steer',parent_request_id=request_id,separate_turn_queued=False,steer_admission_seconds=max(0,time.monotonic()-pending.get('ready_at',time.monotonic())),**expectation)
     if pending.get('speech_generation')==self.generation:
      await pipeline.cancel();generation=self.generation;self.language=pending['language'];self.status['request_id']=ident
      self.emit({'type':'voice.transcript','id':ident,'text':pending.get('steering_text',''),'language':self.language})
      pipeline=SpeechPipeline(self,generation,self.language);foreground_steered=True;focus_request=ident
      stage_times['speech_focus_request_id']=ident;stage_times['speech_focus_start_seconds']=time.monotonic()-started
      focus_origin=input_elapsed(pending,pipeline.start)
      if focus_origin:stage_times['speech_focus_input_to_pipeline_seconds']=focus_origin['elapsed_since_input_seconds']
      else:stage_times.pop('speech_focus_input_to_pipeline_seconds',None)
    return
   # Speech interruption silences narration, not search evidence or task state.
   # Presentation continues to use the existing global/scoped delivery fences.
   if generation!=self.generation and packet.get('event') in {'text.delta','text.boundary'}:return
   if packet.get('event')=='text.delta':
    if not quiet_result():await pipeline.feed(packet['text'])
   elif packet.get('event')=='text.boundary':
    await pipeline.boundary()
    if foreground_steered and pipeline.raw.strip():
     pipeline.public_speech=False;pending=self.input_requests.pop(focus_request,None)
     if pending:self.request_event(focus_request,'completed',pending['channel'],route='native_steer',parent_request_id=request_id,public_reply_delivered=True,native_work_continues=True,individual_answer_verified=False)
   elif packet.get('event')=='capability':
    action=packet.get('action','');name=packet.get('tool','')
    if packet['stage']=='tool.started':
     if not(name=='mcp.argos-workspace.media' or name=='mcp.argos-workspace.workspace' and (action in workspace_actions|{'inspect'} or action=='visual' and packet.get('operation') in visual_actions|{'inspect'})):other_work=True
     stage_times.setdefault('first_tool_start_seconds',time.monotonic()-started)
     self.state('executing',active_capability=name,active_action=action)
    elif packet['stage']=='tool.completed':
     stage_times.setdefault('first_tool_completed_seconds',time.monotonic()-started)
     self.state('thinking',active_capability=None,active_action=None)
    self.emit({'type':'capability.state','tool':name,'action':action,'stage':packet['stage'],'seconds':packet.get('seconds'),'is_error':packet.get('is_error',False)})
   elif packet.get('event')=='capability.result':
    if packet.get('ok') and packet.get('status')=='captured' and generation==self.generation:
     if packet.get('action')=='camera_observe':self.recent_visual=('camera',time.monotonic()+90)
     if packet.get('action')=='workspace_observe':
      pending=self.input_requests.get(focus_request,{})
      sight=pending.get('visual_source') or requested_scope(pending.get('steering_text',''))
      if sight is not None:self.recent_visual=(sight,time.monotonic()+90)
    is_media=packet.get('tool')=='mcp.argos-workspace.media'
    is_workspace=packet.get('tool')=='mcp.argos-workspace.workspace' and (packet.get('action') in workspace_actions or packet.get('action')=='visual' and packet.get('operation') in visual_actions)
    if is_media or is_workspace:
     if packet.get('ok') is True and (not is_media or packet.get('status')=='playing'):routine_success=True
     else:routine_failed=True
     if quiet_result():pipeline.public_speech=False
    if packet.get('status') in {'needs_approval','awaiting_user_scope','awaiting_user_review'}:
     self.state('waiting_approval');await pipeline.status('Your approval is needed.' if self.language=='en' else 'Necesito tu autorización.')
    elif packet.get('dispatch')=='native_claimed' and 'engineering' not in spoken_groups:
     spoken_groups.add('engineering');stage_times['engineering_started_seconds']=time.monotonic()-started
     await pipeline.status('Engineering has started.' if self.language=='en' else 'Engineering ya está trabajando.')
   elif packet.get('event')=='web.tool':
    other_work=True
    if self.workspace and presentation_epoch!=self.workspace.epoch:return
    if packet['stage']=='tool.started':
     web_calls+=1
     if web_calls==1:
      if not foreground_steered:pipeline.public_speech=False
      stage_times['search_started_seconds']=time.monotonic()-started
      start_process()
      if not foreground_steered and (not explicit or time.monotonic()-started>3):await pipeline.status('Searching sources.' if self.language=='en' else 'Buscando fuentes.')
    self.emit({'type':'process.update','id':'web-research','title':'Research' if self.language=='en' else 'Investigación web','status':('Consulting sources' if self.language=='en' else 'Consultando fuentes') if packet['stage']=='tool.started' else ('Search step finished' if self.language=='en' else 'Consulta procesada'),'web_calls':web_calls})
   elif packet.get('event')=='context.compaction':
    if packet['stage']=='started':compactions+=1
    self.emit({'type':'context.compaction','stage':packet['stage'],'language':self.language})
   elif packet.get('event')=='context.usage':
    stage_times['context_usage']=packet.get('last');stage_times['context_window']=packet.get('modelContextWindow')
   elif packet.get('event')=='codex.turn_rpc':
    key={'prepared':'native_setup_seconds','submitted':'codex_submit_seconds','acknowledged':'codex_ack_seconds'}.get(packet.get('stage'))
    if key:stage_times.setdefault(key,time.monotonic()-started)
   elif packet.get('event')=='web.sources' and self.workspace and presentation_epoch==self.workspace.epoch:
    delivery=await asyncio.to_thread(self.workspace.observe_sources,packet['sources'])
    if delivery.get('ok'):stage_times.setdefault('first_found_source_seconds',time.monotonic()-started)
   elif packet.get('event')=='web.source' and self.workspace and presentation_epoch==self.workspace.epoch:
    url=packet['url']
    if url in selected_urls or len(selected_urls)>=12:return
    try:
     # A native page observation is a found source, not an acknowledged model
     # citation delivery. Keep consuming text/tool events while the UI updates.
     delivery=await asyncio.to_thread(self.workspace.observe_sources,[{'url':url,'title':packet['title']}])
    except (ValueError,PermissionError):return
    if delivery.get('ok'):
     selected_urls.add(url);stage_times.setdefault('first_found_source_seconds',time.monotonic()-started)
   elif packet.get('event')=='workspace.research':
    if not packet.get('ok') or not packet.get('displayed') or (self.workspace and presentation_epoch!=self.workspace.epoch):return
    ident=packet.get('call_id')
    if ident in seen_deliveries:return
    seen_deliveries.add(ident)
    if not foreground_steered:pipeline.public_speech=False
    if packet['delivery']=='research_sources':
     n=packet['selected_sources'];windows=packet.get('total_opened_windows',packet['opened_windows']);stage_times['sources_displayed_seconds']=time.monotonic()-started;stage_times.setdefault('first_source_displayed_seconds',time.monotonic()-started)
     message=(f'{n} sources selected.'+(f' {windows} source windows opened.' if windows else '')) if self.language=='en' else (f'{n} fuentes seleccionadas.'+(f' {windows} ventanas de fuentes abiertas.' if windows else ''))
     self.emit({'type':'process.update','id':'web-research','status':message,'selected_sources':n,'opened_windows':windows});
     if not foreground_steered and time.monotonic()-started-last_source_speech>=3:
      await pipeline.status(message);last_source_speech=time.monotonic()-started
    elif packet['delivery']=='research_result':
     delivered=True;stage_times['report_displayed_seconds']=time.monotonic()-started
     if not foreground_steered:await pipeline.result(packet['speech'])
  result={};outcome='failed';speech_suppressed=False
  try:
   snapshot=presentation_context(self.workspace.windows if self.workspace else [])
   mode=self.status.get('conversation_mode',DEFAULT_CONVERSATION_MODE)
   model,effort=select_profile(mode,norm,observation=workspace_expected or camera_expected)
   self.state(model=model,reasoning_effort=effort)
   model_input={'mode':mode,'text':text,'workspace':snapshot,'language':self.language,'request_id':request_id,'confirmed_name_spellings':SPEECH_SPELLINGS}
   if image_action and request.get('visual_reference'):model_input['visual_reference']=request['visual_reference'][:600]
   if mode=='auto':model_input['turn_effort']=effort
   if quick_dialogue(norm) or workspace_expected or camera_expected:model_input['quick_reply']=True
   if getattr(self,'owner_context',None):model_input['owner_context']=self.owner_context
   if image_action:
    try:
     capture_identity={'camera_request_id' if camera_expected else 'workspace_request_id':request_id}
     frame=await asyncio.to_thread(self.workspace.request,{'tool':'workspace','arguments':{'action':image_action}},model=True,**capture_identity)
     if frame.get('status')!='captured' or not isinstance(frame.get('data_url'),str):raise ValueError('The requested source did not return an image.')
     if generation!=self.generation:
      outcome='interrupted'
      self.request_event(request_id,'interrupted',channel or ('text' if direct else 'voice'),reason='visual_request_changed',model_calls=0)
      await pipeline.cancel()
      return
     if camera_expected:
      model_input['camera_frame']=frame['data_url'];sight='camera'
     else:
      model_input['workspace_frame']={'data_url':frame['data_url'],'source':frame.get('source')}
      sight=source or requested_scope(text)
      outputs=frame.get('outputs') or []
      if len(outputs)==1 and outputs[0].get('name'):sight=outputs[0]['name']
     if sight is not None:self.recent_visual=(sight,time.monotonic()+90)
    except (ValueError,OSError,RuntimeError) as error:
     self.recent_visual=None
     self.request_event(request_id,'failed',channel or ('text' if direct else 'voice'),reason='camera_capture_failed' if camera_expected else 'workspace_capture_failed',model_calls=0)
     await pipeline.cancel()
     if generation==self.generation:await self.reply(str(error)[:220],generation)
     return
   model_input['runtime_observation']=runtime_observation(self,model,effort,bool(image_action))
   self.emit({'type':'voice.model_started','id':self.status.get('request_id')})
   result=await self.model.call(model_input,on_event=event)
   self.turn_running=False
   quota=result.get('code')=='codex_usage_limit'
   if quota:self.set_codex_usage('limited',result)
   elif result.get('ok') and self.status.get('codex_availability')=='unverified':self.set_codex_usage('ready',{})
   if generation!=self.generation:
    if process_started:
     self.emit({'type':'process.completed' if result.get('ok') else 'process.failed','id':'web-research','status':'Consulta finalizada' if result.get('ok') else 'La búsqueda no pudo completarse','web_calls':web_calls})
     if result.get('ok') and not delivered and (not self.workspace or presentation_epoch==self.workspace.epoch):
      intent={'type':'window.open','id':'research-summary-'+(request_id or self.status['request_id'])[:12],'kind':'summary','title':'Resultado de investigación','text':result.get('speech','')[:12000]}
      if self.workspace:await asyncio.to_thread(self.workspace.intent,intent,expected_epoch=presentation_epoch,wait=False)
      else:self.emit({'type':'presentation','actor':'argos','intent':intent})
    speech_suppressed=True
    outcome='completed' if result.get('ok') else 'interrupted' if result.get('interrupted') else 'failed'
    self.request_event(request_id,outcome,channel or 'voice',public_result_saved=bool(result.get('ok')),speech_suppressed=True,model_seconds=result.get('seconds'),effects_replayed=False,**ingress)
    self.emit({'type':'voice.result','id':request_id or self.status.get('request_id'),'text':result.get('speech',''),'spoken':False,'ok':bool(result.get('ok'))})
    await pipeline.cancel();return
   if not result.get('ok'):
    outcome='interrupted' if result.get('interrupted') else 'failed'
    if request_id:self.request_event(request_id,outcome,channel or 'voice',reason=result.get('code') or 'native_conversation_incomplete',diagnostics=getattr(self.model,'diagnostics',lambda:{})())
    if not quota and self.workspace and self.workspace.development:self.workspace.development.incident('conversation',RuntimeError(result.get('code') or 'Native conversation did not complete'))
    if process_started:self.emit({'type':'process.failed','id':'web-research','status':'The search did not complete' if self.language=='en' else 'La búsqueda no pudo completarse'})
    await pipeline.cancel()
    if quota:await self.reply(self.codex_quota_message(),generation)
    else:self.state('error',error='Codex did not complete the request.' if self.language=='en' else 'Codex no completó la petición.')
    return
   self.last_answer=result['speech']
   if not quiet_result():self.emit({'type':'voice.answer','text':result['speech'],'language':self.language})
   if process_started and (not self.workspace or presentation_epoch==self.workspace.epoch):
    self.emit({'type':'process.completed','id':'web-research','status':'Consulta finalizada','web_calls':web_calls})
    if not delivered:self.emit({'type':'presentation','actor':'argos','intent':{'type':'window.open','id':'research-summary-'+self.status['request_id'][:12],'kind':'summary','title':'Resultado de investigación','text':result['speech'][:12000]}})
    urls=list(dict.fromkeys(re.findall(r'https://[^\s)>\]"\uE000-\uF8FF]+',result['speech'])))
    if urls and not delivered:self.emit({'type':'presentation','actor':'argos','intent':{'type':'window.open','id':'sources','kind':'sources','title':'Fuentes citadas','text':'\n'.join(urls[:20])}})
   if foreground_steered and pipeline.public_speech:await pipeline.boundary()
   await pipeline.finish('' if quiet_result() or foreground_steered else result['speech'],speak_final=not quiet_result() and not foreground_steered)
   outcome='completed'
  except asyncio.CancelledError:
   outcome='interrupted';await pipeline.cancel();raise
  except BaseException:
   await pipeline.cancel();raise
  finally:
   self.append_latency({**pipeline.metrics,'record_type':'turn','route':'general','request_id':request_id,'session_id':self.sid,'time':time.time(),
    'outcome':outcome,'total_seconds':time.monotonic()-started,'first_text_seconds':pipeline.first_text,'web_calls':web_calls,
    'model':result.get('model'),'reasoning_effort':result.get('reasoning_effort'),'model_seconds':result.get('seconds'),'native_compactions':compactions,'provider_usage':result.get('usage'),'playback_simulated':self.mute,
    'speech_suppressed':speech_suppressed,'research_delivery':delivered,'recognition':recognition,'steered_requests':sorted(steered),**ingress,**stage_times})
   if self.workspace and hasattr(self.workspace,'end_turn'):self.workspace.end_turn(request_id)
   for ident in steered:
    pending=self.input_requests.pop(ident,None)
    if pending:self.request_event(ident,'completed' if locals().get('result',{}).get('ok') else 'interrupted',pending['channel'],route='native_steer',parent_request_id=request_id,native_turn_finished=True,individual_answer_verified=False,effects_replayed=False)
   for ident,pending in list(self.input_requests.items()):
    if pending.get('steering_parent')==request_id:self.input_requests.pop(ident,None)
   self.turn_running=False;self.active_request_id=None
   configured_effort=conversation_profile(self.status.get('conversation_mode',DEFAULT_CONVERSATION_MODE))[1]
   if self.status.get('reasoning_effort')!=configured_effort:self.state(reasoning_effort=configured_effort)
 async def start_discord(self,arguments,ident,channel,language,text):
  # Direct literal user instruction: no model call, no backlog behind research.
  self.emit({'type':'voice.accepted','id':ident,'channel':channel})
  self.emit({'type':'voice.transcript','id':ident,'text':text,'language':language})
  async def operation():
   self.request_event(ident,'running',channel,route='direct_capability',tool='desktop',action=arguments['action'],model_calls=0)
   job=None
   try:
    authority={'origin':'user_conversation','request_id':ident,'allow_send':True}
    value=await asyncio.to_thread(self.workspace.desktop.request,arguments,discord_authority=authority)
    job=value.get('id')
    if not job:
     raise RuntimeError('This message request already has a retained outcome; inspect Discord instead of resending.')
    while value.get('state')=='running':
     await asyncio.sleep(.06)
     value=await asyncio.to_thread(self.workspace.desktop.request,{'action':'status','job':job})
    result=value.get('result') or {}
    if value.get('state')!='completed' or result.get('ok') is not True:
     raise RuntimeError(result.get('error') or 'Discord did not confirm this operation; nothing will be replayed.')
    self.request_event(ident,'completed',channel,route='direct_capability',tool='desktop',action=arguments['action'],model_calls=0,verification=result.get('status'))
   except asyncio.CancelledError:
    if job:
     try:self.workspace.desktop.request({'action':'cancel','job':job})
     except Exception:pass
    self.request_event(ident,'interrupted',channel,effects_replayed=False);raise
   except Exception as error:
    self.request_event(ident,'failed',channel,tool='desktop',reason=type(error).__name__)
    self.emit({'type':'voice.caption','id':ident,'text':str(error)[:220],'error':True})
   finally:self.input_requests.pop(ident,None)
  self.discord_task=self.track_io(asyncio.create_task(operation()))
 async def start_media(self,arguments,ident,channel,language,text):
  # One finite capability call tracked by the existing application lifecycle.
  # No native project/task is promised, no independent agent or effect replay.
  self.emit({'type':'voice.accepted','id':ident,'channel':channel})
  self.emit({'type':'voice.transcript','id':ident,'text':text,'language':language})
  async def operation():
   started=time.monotonic();self.request_event(ident,'running',channel,route='direct_capability',tool='media')
   try:
    result=await asyncio.to_thread(run_direct_request,self.workspace,ident,{'tool':'media','arguments':arguments})
    if result.get('ok') is not True or result.get('status')!='playing':
     messages={'autoplay_blocked':'Firefox ha bloqueado la reproducción automática.','page_blocked':'YouTube necesita tu atención en Firefox.','no_match':'No he encontrado esa canción.','timeout':'No he podido confirmar la reproducción.','busy':'Firefox ya está atendiendo otra petición de música.'} if language=='es' else {}
     raise RuntimeError(messages.get(result.get('status')) or result.get('message') or 'Firefox did not confirm playback.')
    self.request_event(ident,'completed',channel,route='direct_capability',tool='media',seconds=time.monotonic()-started)
   except asyncio.CancelledError:
    self.request_event(ident,'interrupted',channel,effects_replayed=False);raise
   except Exception as error:
    self.request_event(ident,'failed',channel,tool='media',reason=type(error).__name__)
    self.emit({'type':'voice.caption','id':ident,'text':str(error)[:180],'error':True})
   finally:self.input_requests.pop(ident,None)
  self.media_task=self.track_io(asyncio.create_task(operation()))
  if self.turn_running or self.speaking or getattr(self,'tts_active',False) or not self.recognized.empty():
   self.emit({'type':'voice.acknowledgment','id':ident,'text':'Enseguida.' if language=='es' else 'Certainly.','language':language});return
  # Drain the short cached receipt before admitting another speech producer.
  previous=self.status.get('request_id');self.status['request_id']=ident
  pipeline=SpeechPipeline(self,self.generation,language)
  try:await pipeline.acknowledge();await pipeline.finish('',speak_final=False)
  except asyncio.CancelledError:
   await pipeline.cancel();raise
  except Exception:
   await pipeline.cancel();self.emit({'type':'voice.caption','id':ident,'text':'Audio unavailable; playback request retained.','error':True})
  finally:self.status['request_id']=previous
 async def direct_operation(self,tool,arguments,generation,message):
  started=time.monotonic();ident=self.status.get('request_id');pipeline=SpeechPipeline(self,generation,self.language)
  # Visible routine effects need no spoken completion; music gets one initial
  # receipt while the same authorized Broker does the work asynchronously.
  quiet=(tool in {'workspace','apps'} and arguments.get('viewer_operation')!='dimensions'
         or tool=='notes' and arguments.get('action')=='vault_show')
  if tool=='media':await pipeline.acknowledge()
  self.state('executing',active_capability=tool)
  metrics={'record_type':'turn','request_id':ident,'route':'direct_capability','model_calls':0,'tool':tool,'action':arguments.get('operation',arguments.get('action')),'outcome':'interrupted','playback_simulated':self.mute}
  origin=input_elapsed(self.input_requests.get(ident,{}),started)
  if origin:metrics.update(input_origin=origin['input_origin'],input_to_turn_seconds=origin['elapsed_since_input_seconds'])
  try:
   result=await asyncio.to_thread(run_direct_request,self.workspace,ident,{'tool':tool,'arguments':arguments})
   metrics['first_tool_completed_seconds']=time.monotonic()-started
   if result.get('ok') is False:
    failures={'autoplay_blocked':'Firefox ha bloqueado la reproducción automática.','page_blocked':'YouTube necesita tu atención en Firefox.','no_match':'No he encontrado un vídeo que coincida con la canción y el artista.','timeout':'No he podido confirmar la reproducción.','busy':'Firefox ya está atendiendo otra petición de música.'} if tool=='media' and self.language=='es' else {}
    raise RuntimeError(failures.get(result.get('status')) or result.get('error') or result.get('message') or 'Desktop did not confirm the action')
   if tool=='workspace' and result.get('ok') is True and result.get('result',{}).get('ok') is True and arguments.get('viewer_operation')!='dimensions':
    metrics['first_effect_ack_seconds']=metrics['first_tool_completed_seconds']
   if arguments.get('viewer_operation')=='dimensions' and (result.get('dimensions') or result.get('result',{}).get('dimensions')):message=result.get('dimensions') or result['result']['dimensions']
   if tool=='apps':
    if arguments.get('action')=='install':
     message={'needs_approval':'Review the installation in ARGOS.' if self.language=='en' else 'Revisa la instalación en ARGOS.','installed':'Already installed.' if self.language=='en' else 'Ya está instalada.'}.get(result.get('status'),'')
     if result.get('status')=='package_manager_busy':message='The package manager is busy.' if self.language=='en' else 'El gestor de paquetes está ocupado.'
     quiet=result.get('status') not in {'needs_approval','package_manager_busy'}
    elif result.get('status')=='existing_window_reused':
     quiet=bool(result.get('focus_confirmed'));message=(result['name']+' is ready.' if result.get('focus_confirmed') else result['name']+' is running; focus was not confirmed.') if self.language=='en' else (result['name']+' está listo.' if result.get('focus_confirmed') else result['name']+' está abierto; no he confirmado el foco.')
    else:message=('Opening '+result['name']+'.') if self.language=='en' else ('Abriendo '+result['name']+'.')
   if generation!=self.generation:await pipeline.cancel();return
   self.last_answer=message
   if not quiet and tool!='media':self.emit({'type':'voice.answer','text':message,'language':self.language})
   await pipeline.finish('' if quiet or tool=='media' else message,speak_final=not quiet and tool!='media')
   metrics.update(ok=True,outcome='completed')
  except Exception as error:
   await pipeline.cancel();metrics.update(ok=False,outcome='failed',error_type=type(error).__name__)
   if ident in self.input_requests:self.request_event(ident,'failed',self.input_requests[ident]['channel'],reason=type(error).__name__)
   if generation==self.generation:await self.reply(str(error)[:180],generation)
   self.state('error',error=str(error)[:180])
  finally:
   self.append_latency({**pipeline.metrics,**metrics,'time':time.time(),'total_seconds':time.monotonic()-started,'session_id':self.sid})
 async def reply(self,text,generation):
  if generation!=self.generation:return
  self.last_answer=text;self.emit({'type':'voice.answer','text':text,'language':self.language});self.state('synthesizing')
  if self.status['output_muted']:
   self.state('listening' if self.status['listening'] else 'off');return
  pipeline=SpeechPipeline(self,generation,self.language)
  try:await pipeline.finish(text)
  except BaseException:await pipeline.cancel();raise
 async def start_pcm(self,rate,generation):
  await self.stop_player()
  command=['pw-play','--raw','--rate='+str(rate),'--channels=1','--format=s16']
  if self.echo.active:command+=['--target',self.echo.sink]
  player=await asyncio.create_subprocess_exec(*command,'-',stdin=asyncio.subprocess.PIPE,stdout=asyncio.subprocess.DEVNULL,stderr=asyncio.subprocess.DEVNULL)
  self.tasks=[task for task in self.tasks if not task.done()]
  self.player=player;self.speaking=True;self.state('speaking');meter=asyncio.Queue();task=asyncio.create_task(self.meter_pcm(meter,player,rate));self.tasks.append(task)
  if self.input_active or any(v.get('channel')=='voice' and not v.get('accepted') for v in self.input_requests.values()):self.pause_player()
  return player,meter,task
 async def write_pcm(self,stream,pcm):
  player,meter,_=stream;player.stdin.write(pcm);await player.stdin.drain();await meter.put(pcm)
 async def finish_pcm(self,stream,generation):
  player,meter,task=stream
  if not player.stdin.is_closing():player.stdin.close()
  await player.wait();task.cancel();await asyncio.gather(task,return_exceptions=True)
  if self.paused_player is player:self.paused_player=None
  completed=self.player is player
  if completed:self.player=None;self.speaking=False
  self.emit({'type':'voice.level','level':0})
  if completed and generation==self.generation and player.returncode and not self.status['output_muted']:raise RuntimeError('Audio output failed')
 async def meter_pcm(self,queue,player,rate):
  try:
   while player.returncode is None:
    pcm=await queue.get()
    for start in range(0,len(pcm),int(rate*.08)*2):
     if player.returncode is not None:return
     frame=pcm[start:start+int(rate*.08)*2];values=struct.unpack('<'+'h'*(len(frame)//2),frame);rms=math.sqrt(sum(v*v for v in values)/max(1,len(values)))/32768
     self.emit({'type':'voice.level','level':0 if self.paused_player is player else min(1,rms*5)});await asyncio.sleep(len(frame)/(rate*2))
  except asyncio.CancelledError:pass
 async def play(self,ident,generation,pipeline=False):
  file=self.audio_root/f'{ident}.wav'
  if self.mute:
   self.emit({'type':'voice.audio-ready','audio_id':ident})
   if pipeline:
    with wave.open(str(file),'rb') as audio:await asyncio.sleep(audio.getnframes()/audio.getframerate())
   else:self.state('standby')
   return
  await self.stop_player();self.speaking=True;self.state('speaking')
  command=['pw-play']
  if self.echo.active:command+=['--target',self.echo.sink]
  self.player=await asyncio.create_subprocess_exec(*command,str(file),stdout=asyncio.subprocess.DEVNULL,stderr=asyncio.subprocess.DEVNULL)
  self.tasks=[task for task in self.tasks if not task.done()]
  self.tasks.append(asyncio.create_task(self.meter(file,self.player)))
  await self.player.wait();self.speaking=False
  if generation==self.generation and not pipeline:
   await asyncio.sleep(.3)
   self.state('listening' if self.status['dialogue_open'] else 'standby')
  self.emit({'type':'voice.level','level':0});file.unlink(missing_ok=True)
 async def meter(self,file,player):
  with wave.open(str(file),'rb') as audio:
   rate=audio.getframerate()
   while player.returncode is None:
    raw=audio.readframes(max(1,int(rate*.08)))
    if not raw:break
    values=struct.unpack('<'+'h'*(len(raw)//2),raw)
    rms=math.sqrt(sum(x*x for x in values)/max(1,len(values)))/32768
    self.emit({'type':'voice.level','level':min(1,rms*5)})
    await asyncio.sleep(.08)
 async def stop_player(self):
  # Detach BEFORE yielding: capture must not SIGSTOP a terminating child.
  player=self.player;self.player=None
  if self.paused_player is player:self.paused_player=None
  if player and player.returncode is None:
   with contextlib.suppress(ProcessLookupError):
    player.terminate()
    if hasattr(signal,'SIGCONT'):player.send_signal(signal.SIGCONT)
   await player.wait()
  self.speaking=bool(self.player and self.player.returncode is None)
  if not self.speaking:self.emit({'type':'voice.level','level':0})
 async def command(self,op,**values):
  if self.closed:raise ValueError('La aplicación se está cerrando')
  if op=='mode':
   mode=values.get('mode')
   if set(values)!={'mode'} or mode not in CONVERSATION_MODES:raise ValueError('Unknown conversation profile')
   model,effort=conversation_profile(mode)
   self.state(conversation_mode=mode,model=model,reasoning_effort=effort)
   return {'ok':True,'mode':mode}
  if op=='open_chatgpt':
   if values or not self.workspace:raise ValueError('Browser unavailable.')
   return await asyncio.to_thread(self.workspace.request,{'tool':'apps','arguments':{'action':'open','id':'firefox','url':'https://chatgpt.com/'}},user=True)
  if op=='retry_codex':
   if values:raise ValueError('Retry Codex accepts no arguments.')
   if not self.status.get('codex_ready'):return await self.command('retry')
   if self.turn_running or getattr(self,'checking_codex',False):return {'ok':False,'error':'codex_busy'}
   return await self.check_codex_usage()
  if op=='retry_audio':
   if self.closed or self.text_only or not self.status.get('codex_ready'):return {'ok':False,'error':'audio_retry_unavailable'}
   if self.status.get('audio_preparing'):return {'ok':False,'error':'audio_startup_in_progress'}
   if getattr(self,'tts_active',False) or self.speaking:return {'ok':False,'error':'audio_busy'}
   if self.status.get('voice_ready'):return {'ok':True,'status':'audio_already_ready'}
   self.status['audio_preparing']=True
   task=asyncio.create_task(self.retry_audio());self.tasks.append(task)
   return {'ok':True,'status':'audio_startup_requested'}
  if op=='retry':
   if self.closed:raise ValueError('La aplicación se está cerrando')
   if getattr(self,'prepare_task',None) and not self.prepare_task.done():return {'ok':False,'error':'startup_in_progress'}
   if self.status['ready'] or not self.status.get('startup_error_component'):return {'ok':False,'error':'startup_retry_unavailable'}
   audio_alive=all(getattr(getattr(self,name,None),'process',None) is not None and getattr(self,name).process.returncode is None for name in ['stt','tts'])
   self.prepare_task=asyncio.create_task(self.reconnect_codex() if audio_alive else self.prepare())
   return {'ok':True,'status':'startup_requested'}
  elif op=='listen':
   if not self.status['ready']:return {'ok':False,'error':'preparing'}
   if values.get('enabled') and not self.status.get('recognition_ready'):return {'ok':False,'error':'recognition_unavailable'}
   await self.listen(bool(values.get('enabled')))
  elif op=='interrupt':
   await self.interrupt_speech();self.state('listening' if self.status['listening'] else 'off')
  elif op=='text':
   if not self.status['ready']:raise ValueError('La conversación todavía se está preparando')
   text=values.get('text')
   if not isinstance(text,str) or not 0<len(text.strip())<=12000:raise ValueError('Invalid text')
   from maintenance.controller import clean
   if clean(text)!=text:raise ValueError('No envíes credenciales en la conversación')
   supplied=values.get('request_id')
   if supplied is not None and values.get('request_epoch')!=self.status['input_epoch'] and supplied not in self.request_receipts:raise ValueError('Previous-process input cannot be replayed; inspect its effects first')
   ident=self.admit_input(text,'text',supplied)
   if ident is None:raise ValueError('Input capacity reached; this request was not accepted')
   return {'ok':True,'request_id':ident,'status':self.request_receipts.get(ident,{}).get('state','queued')}
  elif op=='output':
   if self.text_only and values.get('enabled'):raise ValueError('La voz no está iniciada en esta sesión de texto')
   self.speech_settings.save(bool(values.get('enabled')))
   self.status['output_muted']=not bool(values.get('enabled'))
   if self.status['output_muted']:
    await cancel_wake_reply(self)
    if getattr(self,'tts_active',False):self.tts.interrupt()
    for pipeline in getattr(self,'speech_pipelines',()):
     worker=pipeline.active_speech_worker
     if worker is not None and worker is not self.tts:worker.interrupt()
    await self.stop_player()
   self.state()
  elif op=='test-text' and self.no_capture:
   await self.accept(values['text'],direct=True)
  elif op=='test-speech' and self.no_capture:
   fixture=await self.tts.call({'text':values['text'],'language':values.get('language','en')})
   file=self.audio_root/f"{fixture['audio_id']}.wav"
   converter=await asyncio.create_subprocess_exec('ffmpeg','-v','error','-i',str(file),'-f','s16le','-ar','16000','-ac','1','pipe:1',stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.DEVNULL)
   pcm,_=await converter.communicate();file.unlink(missing_ok=True)
   recognized=await self.stt.call({'pcm':base64.b64encode(pcm).decode(),'previous_language':self.language})
   # Test speech is synthetic and explicitly opted in; never retain microphone standby transcripts.
   recognition={k:recognized[k] for k in ('seconds','decode_passes','audio_seconds') if k in recognized}
   self.emit({'type':'test.recognition','text':recognized.get('text',''),'language':recognized.get('language'),**recognition})
   await self.accept(recognized.get('text',''),recognized.get('language'),recognized.get('language_probability',0),recognition=recognition)
  elif op=='test-tts' and self.no_capture:
   result=await self.tts.call({'text':values['text'],'language':values.get('language','en')})
   if result.get('audio_id'):(self.audio_root/f"{result['audio_id']}.wav").unlink(missing_ok=True)
   return result
  else:raise ValueError('Unsupported voice command')
  return {'ok':True,**self.status}
 def set_codex_usage(self,status,usage):
  self.state(codex_availability=status,codex_retry_at=usage.get('retry_at'),codex_reset_credits=usage.get('reset_credits'))
 def codex_quota_message(self):
  if self.language=='es':
   message='Codex ha alcanzado su límite de uso. Puedes comprobarlo de nuevo o abrir ChatGPT en Firefox.'
   return message+(' Tienes un reinicio disponible en Codex.' if self.status.get('codex_reset_credits') else '')
  message='Codex has reached its usage limit. You can check it again or open ChatGPT in Firefox.'
  return message+(' A reset is available in Codex.' if self.status.get('codex_reset_credits') else '')
 async def check_codex_usage(self):
  self.checking_codex=True
  try:
   result=await self.model.call({'op':'check_usage'})
  except WorkerConnectionError:
   self.state('error',ready=False,codex_ready=False,codex_availability='disconnected',startup_error_component='codex',error='Codex lost its connection. Select the microphone to reconnect.')
   return {'ok':False,'error':'codex_disconnected'}
  finally:self.checking_codex=False
  allowed=result.get('ordinary_usage_allowed')
  retry_at=result.get('retry_at')
  status='ready' if allowed is True else 'limited' if allowed is False or retry_at else 'unverified'
  self.set_codex_usage(status,result)
  message=(self.codex_quota_message() if status=='limited' else
           ('Codex is available for a new request.' if self.language=='en' else 'Codex está disponible para una nueva petición.') if status=='ready' else
           ('Codex did not confirm its quota. You can try a new request.' if self.language=='en' else 'Codex no confirmó la cuota. Puedes probar con una nueva petición.'))
  self.emit({'type':'voice.caption','text':message})
  return {'ok':True,'status':status}
 async def reconnect_codex(self):
  if self.active_request_id and getattr(self.workspace,'camera',None):self.workspace.camera.end(self.active_request_id)
  self.generation+=1;self.turn_running=False;self.state('preparing',error=None,codex_availability='connecting')
  async def stage(name,value):
   self.startup_trace.record(name,value);self.state(components={**self.status.get('components',{}),name:value})
  try:
   self.model.command[-1]=self.status['conversation_mode']
   await self.model.close();ready=await self.model.start(stage)
   self.status['registered_mcp_tools']=ready.get('registered_mcp_tools',{})
   if self.workspace:self.workspace.registered_tools=tuple(ready.get('registered_tools',()))
   self.state('listening' if self.status['listening'] else 'standby',ready=True,codex_ready=True,codex_availability='ready',startup_error_component=None,error=None)
  except Exception as error:
   self.startup_trace.record('codex','failed',error=error,diagnostics=getattr(error,'diagnostics',None))
   self.state('error',ready=False,codex_ready=False,codex_availability='disconnected',startup_error_component='codex',error='ARGOS could not reconnect to Codex. Check the connection and try again.')
 async def shutdown(self):
  if self.active_request_id:
   for observation in (getattr(self.workspace,'camera',None),getattr(self.workspace,'workspace_observation',None)):
    if observation:observation.end(self.active_request_id)
  for ident,request in list(self.input_requests.items()):
   if request.get('accepted'):self.request_event(ident,'interrupted',request['channel'],reason='application_closed',effects_replayed=False,tasks_cancelled=False)
  self.input_requests.clear();self.notices.clear()
  self.closed=True
  if getattr(self,'prepare_task',None) and not self.prepare_task.done():
   self.prepare_task.cancel();await asyncio.gather(self.prepare_task,return_exceptions=True)
  with contextlib.suppress(Exception):await self.listen(False)
  for task in self.tasks:task.cancel()
  workers=dict.fromkeys(getattr(self,name,None) for name in ('model','stt','tts','pocket_worker'))
  await asyncio.gather(*(w.close() for w in workers if w),return_exceptions=True)
  await asyncio.gather(*self.tasks,return_exceptions=True)
  for file in self.audio_root.glob('*.wav'):file.unlink(missing_ok=True)
 def close(self):
  if not self.loop.is_running():return
  with contextlib.suppress(Exception):asyncio.run_coroutine_threadsafe(self.shutdown(),self.loop).result(timeout=12)
  self.loop.call_soon_threadsafe(self.loop.stop)
