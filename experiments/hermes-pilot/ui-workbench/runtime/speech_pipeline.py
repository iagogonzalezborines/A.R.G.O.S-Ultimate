"""Continuous PCM speech: one native generation per completed public message."""
import asyncio
import base64
import re
import time
from .speech_text import normalize,semantic_boundary

def spoken(text,language='en'):
 # Source-only footnotes belong in the workspace, not in the spoken sentence.
 if re.fullmatch(r'\s*(?:(?:Sources?|Fuentes?):?\s*)?(?:\[[^\]]+\]\(https?://[^)]+\)[\s·,;]*)+',text,re.I):return ''
 text=re.sub(r'[^]*','',text)
 text=re.sub(r'\[([^\]]+)\]\(https?://[^)]+\)',r'\1',text)
 text=re.sub(r'https?://\S+','',text)
 text=re.sub(r'[*`#]','',text)
 return normalize(re.sub(r'\s+',' ',text).strip(),language)

class SpeechPipeline:
 def __init__(self,host,generation,language,*,event_type='voice.delta'):
  self.host=host;self.generation=generation;self.language=language;self.buffer='';self.raw='';self.closed=False;self.texts=asyncio.Queue(maxsize=8);self.audio=asyncio.Queue(maxsize=6);self.start=time.monotonic();self.first_text=None;self.audio_failed=False
  self.metrics={'chunks':[],'audio_packets':[],'first_audio_ready_seconds':None,'first_playback_start_seconds':None,'streamed_characters':0,'continuous_pcm':True,'first_substantive_audio_ready_seconds':None,'first_substantive_playback_start_seconds':None}
  self.synthesis=asyncio.create_task(self.synthesize());self.playback=asyncio.create_task(self.play())
  self.public_speech=True;self.conclusion=None;self.receipt=None;self.event_type=event_type
  self.active_speech_worker=None;self.local_voice=None
  self.answer_queued=False
  request=getattr(host,'input_requests',{}).get(host.status.get('request_id'),{})
  self.audio_enabled=not (request.get('channel')=='voice' and not host.status.get('listening') and not getattr(host,'no_capture',False))
  if not hasattr(host,'speech_pipelines'):host.speech_pipelines=set()
  host.speech_pipelines.add(self)
  self.playback.add_done_callback(self.playback_stopped)
 def playback_stopped(self,task):
  # A failed/exited consumer must release an already blocked PCM producer.
  if not self.synthesis.done():
   self.audio_failed=True
   while not self.audio.empty():self.audio.get_nowait()
 def valid(self):return not self.closed and self.generation==self.host.generation
 async def feed(self,text):
  if not self.valid() or not isinstance(text,str) or not text:return
  if self.first_text is None:self.first_text=time.monotonic()-self.start
  self.raw+=text;self.buffer+=text;self.host.emit({'type':self.event_type,'text':text})
  # Start speech on the first complete sentence for any public answer.
  # Continue long replies in larger chunks to keep the delivery natural.
  if self.public_speech and (not self.answer_queued or len(self.buffer)>=240):
   cut=semantic_boundary(self.buffer,100 if self.answer_queued else 1)
   if cut:
    first=spoken(self.buffer[:cut],self.language)
    self.buffer=self.buffer[cut:]
    if first:
     self.answer_queued=True
     await self.texts.put((first,'answer'))
 async def boundary(self):
  if not self.valid():return
  clean=spoken(self.buffer,self.language);self.buffer=''
  if clean and self.public_speech:
   self.answer_queued=True
   await self.texts.put((clean,'answer'))
 async def status(self,text):
  if not self.valid():return
  # A newer stage replaces an unspoken older stage; never queue stale narration.
  self.drop_statuses()
  await self.texts.put((spoken(text,self.language),'progress'))
 async def schedule_acknowledgment(self):
  async def delayed():
   await asyncio.sleep(.65)
   if self.valid() and not self.raw:await self.acknowledge()
  self.receipt=asyncio.create_task(delayed())
 async def acknowledge(self):
  counters=getattr(self.host,'receipt_index',{});index=counters.get(self.language,0);counters[self.language]=index+1;self.host.receipt_index=counters
  text=(['Enseguida.','De acuerdo.','Un momento.'] if self.language=='es' else ['Certainly.','Very well.','One moment.'])[index%3]
  self.metrics['acknowledgment_seconds']=time.monotonic()-self.start
  self.host.emit({'type':'voice.acknowledgment','text':text,'language':self.language})
  await self.texts.put((text,'acknowledgment'))
 def drop_statuses(self):
  keep=[]
  while not self.texts.empty():
   entry=self.texts.get_nowait()
   if entry is None or entry[1]!='progress':keep.append(entry)
  for entry in keep:self.texts.put_nowait(entry)
 async def result(self,text):
  if not self.valid() or self.conclusion is not None:return
  self.conclusion=text;self.drop_statuses()
  clean=spoken(text,self.language)
  if clean:
   self.answer_queued=True
   await self.texts.put((clean,'conclusion'))
 async def finish(self,final,*,speak_final=True):
  if not speak_final:self.public_speech=False
  if self.receipt and not self.receipt.done():self.receipt.cancel();await asyncio.gather(self.receipt,return_exceptions=True)
  if not self.raw:await self.feed(final)
  elif final and final not in self.raw:
   normal=lambda text:re.sub(r'\s+',' ',text).strip()
   if normal(final).startswith(normal(self.raw)):await self.feed(final[len(self.raw):])
  await self.boundary()
  if speak_final and not self.public_speech and self.conclusion is None:await self.result(final)
  self.metrics['streamed_characters']=len(self.raw);self.metrics['first_text_seconds']=self.first_text
  try:
   if not self.closed:await self.texts.put(None)
   results=await asyncio.gather(self.synthesis,self.playback,return_exceptions=True)
   for result in results:
    # Interrupting speech cancels these children, never the conversation worker.
    if isinstance(result,asyncio.CancelledError) and self.closed:continue
    if isinstance(result,BaseException):raise result
   return self.metrics
  finally:self.host.speech_pipelines.discard(self)
 async def synthesize(self):
  try:
   while True:
    entry=await self.texts.get()
    if entry is None:break
    text,kind=entry
    if not text or self.audio_failed or not self.valid() or not self.audio_enabled or self.host.status['output_muted'] or not self.host.status.get('speech_ready',True):continue
    metric={'ordinal':len(self.metrics['chunks'])+1,'kind':kind,'characters':len(text),'synthesis_start_seconds':time.monotonic()-self.start,'duration_seconds':0,'cache_hit':False};self.metrics['chunks'].append(metric)
    if not self.host.speaking:self.host.state('acknowledging' if kind=='acknowledgment' else 'synthesizing')
    async def packet(event):
     if event.get('event')!='audio.chunk' or self.audio_failed or not self.valid() or self.host.status['output_muted']:return
     pcm=base64.b64decode(event['pcm'],validate=True);rate=event['rate']
     if rate!=24000 or not pcm or len(pcm)%2 or len(pcm)>24000*2*5:raise ValueError('Invalid audio packet')
     now=time.monotonic()-self.start
     if self.metrics['first_audio_ready_seconds'] is None:self.metrics['first_audio_ready_seconds']=now
     if kind in {'answer','conclusion'} and self.metrics['first_substantive_audio_ready_seconds'] is None:self.metrics['first_substantive_audio_ready_seconds']=now
     seconds=len(pcm)/(rate*2)
     self.metrics['audio_packets'].append({'ready_seconds':now,'duration_seconds':seconds});metric['cache_hit']=event.get('cache_hit',False);metric['duration_seconds']+=seconds
     await self.audio.put((pcm,rate,metric))
    await self.generate(text,metric,packet)
  finally:
   if not asyncio.current_task().cancelling() and not self.playback.done():await self.audio.put(None)
 async def generate(self,text,metric,packet):
  first_answer=metric['kind'] in {'answer','conclusion'} and self.metrics['first_substantive_audio_ready_seconds'] is None
  pocket=getattr(self.host,'pocket_worker',None)
  pocket_process=getattr(pocket,'process',None)
  pocket_ready=getattr(self.host,'pocket_ready',None) and pocket_process is not None and pocket_process.returncode is None
  timeout=min(180,max(12,len(text.split())*1.5+8))
  for attempt in range(2):
   provider='pocket' if self.local_voice is not None else getattr(self.host,'speech_provider',None)
   worker=self.local_voice if self.local_voice is not None else self.host.tts
   request={'text':text,'language':self.language,'stream':True}
   if first_answer:request['quick_start']=True
   if first_answer and provider=='fish' and pocket_ready:request['fast_fallback']=True
   error=None;self.host.tts_active=True;self.active_speech_worker=worker
   try:
    async with asyncio.timeout(timeout):result=await worker.call(request,on_event=packet)
   except Exception as failure:
    error=failure;result={'ok':False,'code':'speech_unavailable'}
   finally:
    self.host.tts_active=False;self.active_speech_worker=None
    metric['synthesis_end_seconds']=time.monotonic()-self.start
   if not self.valid() or self.host.status['output_muted'] or result.get('interrupted'):return
   if result.get('ok'):
    metric['provider']=result.get('provider') or provider
    if metric['provider']=='fish':self.host.state(audio_error=None,speech_service_available=True,fish_service_available=True)
    elif self.host.status.get('speech_service_available'):self.host.state(audio_error=None)
    return
   code=result.get('code') or 'speech_unavailable'
   if code=='speech_guard':
    metric['stop_reason']=result.get('reason','speech_guard')
    await self.fail_audio(code)
    self.host.state(audio_error='Voice synthesis stopped at its audio limit. The written response is available.')
    return
   status=result.get('status')
   if code=='speech_provider' and status=='first_audio_timeout':
    if not attempt and pocket_ready and not metric['duration_seconds'] and not self.audio_failed:
     # Keep one voice for this reply. The next reply can use Fish again.
     self.local_voice=pocket
     metric['fallback']=status
     metric['fish_first_audio_wait_seconds']=metric['synthesis_end_seconds']-metric['synthesis_start_seconds']
     continue
    metric['stop_reason']='partial_speech' if metric['duration_seconds'] else status
    await self.fail_audio(code)
    self.host.state(audio_error='The voice stream was interrupted. The written response is available.')
    return
   if self.local_voice is not None:
    await self.fail_audio(code)
    self.host.state(audio_error='Local voice was unavailable. The written response is available.')
    return
   fallback=getattr(self.host,'local_speech_fallback',None)
   if code=='speech_provider' or provider in {'fish','pocket'}:
    reason=result.get('status') or ('connection' if error else 'unavailable')
    if fallback and fallback(reason):
     metric['fallback']=reason
     # Retry just the pristine speech segment. Earlier audio and written
     # output may already exist, so never restart the turn or replay PCM.
     if not attempt and not metric['duration_seconds'] and self.host.status.get('speech_ready') and not self.audio_failed:
      continue
     metric['stop_reason']='partial_speech' if metric['duration_seconds'] else 'local_speech_preparing'
     await self.fail_audio(code)
     if metric['duration_seconds'] and self.valid() and self.host.status.get('speech_ready'):
      self.host.state(audio_error='The voice stream was interrupted. Local voice is ready for the next response.')
     return
   await self.fail_audio(code)
   if code=='speech_provider':
    self.host.state(audio_error='The voice service is unavailable. The written response is available.',speech_service_available=False,fish_service_available=False)
    return
   failures=list(dict.fromkeys(self.host.status.get('startup_failures',[])+['speech']))
   self.host.state(audio_error='Voice synthesis failed. Use the speaker control to retry.',speech_ready=False,voice_ready=False,speech_service_available=False,startup_failures=failures)
   if error:raise error
   raise RuntimeError('Speech synthesis failed')
 async def fail_audio(self,reason):
  self.audio_failed=True;self.metrics['audio_error']=reason
  while not self.audio.empty():self.audio.get_nowait()
  if self.valid():await self.host.stop_player()
 async def play(self):
  stream=None
  try:
   while True:
    entry=await self.audio.get()
    if entry is None:break
    pcm,rate,metric=entry
    if self.audio_failed or not self.valid() or self.host.status['output_muted']:continue
    if not self.host.mute and stream is None:
     stream=await self.host.start_pcm(rate,self.generation)
     if self.audio_failed or not self.valid() or self.host.status['output_muted']:
      await self.host.stop_player();break
    if 'playback_start_seconds' not in metric:
     metric['playback_start_seconds']=time.monotonic()-self.start
     if self.metrics['first_playback_start_seconds'] is None:self.metrics['first_playback_start_seconds']=metric['playback_start_seconds']
     if metric['kind'] in {'answer','conclusion'} and self.metrics['first_substantive_playback_start_seconds'] is None:self.metrics['first_substantive_playback_start_seconds']=metric['playback_start_seconds']
    if self.host.mute:
     await asyncio.sleep(len(pcm)/(rate*2))
    else:
     await self.host.write_pcm(stream,pcm)
    metric['playback_end_seconds']=time.monotonic()-self.start
  except (BrokenPipeError,ConnectionResetError):
   if not self.audio_failed and self.valid() and not self.host.status['output_muted']:raise
  finally:
   if stream is not None:
    await self.host.finish_pcm(stream,self.generation)
    if self.metrics['chunks']:self.metrics['chunks'][-1]['playback_end_seconds']=time.monotonic()-self.start
  if self.valid():self.host.state('thinking' if getattr(self.host,'turn_running',False) else 'listening' if self.host.status['listening'] and self.host.status['dialogue_open'] else 'standby' if self.host.status['listening'] else 'off')
 async def cancel(self):
  if self.receipt and not self.receipt.done():self.receipt.cancel();await asyncio.gather(self.receipt,return_exceptions=True)
  self.closed=True
  self.metrics['speech_interrupted']=True
  for queue in (self.texts,self.audio):
   while not queue.empty():queue.get_nowait()
  if self.active_speech_worker is not None:self.active_speech_worker.interrupt()
  self.synthesis.cancel();self.playback.cancel()
  if self.generation==self.host.generation:await self.host.stop_player()
  await asyncio.gather(self.synthesis,self.playback,return_exceptions=True)
  self.host.speech_pipelines.discard(self)
