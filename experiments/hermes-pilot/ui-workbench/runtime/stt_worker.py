"""Pinned multilingual recognition. PCM remains in memory, never on disk."""
import base64,contextlib,faulthandler,json,os,sys,time
from pathlib import Path
output=sys.stdout;ROOT=Path(__file__).resolve().parents[1];PILOT=ROOT.parent
os.environ['HF_HUB_OFFLINE']='1'
def stage(name):
 if os.environ.get('ARGOS_STARTUP_EVENTS')=='1':print(json.dumps({'event':'startup.stage','stage':name,'component':'recognition'}),file=output,flush=True)
stage('loading');faulthandler.dump_traceback_later(20,repeat=True)
with contextlib.redirect_stdout(sys.stderr):
 stage('numpy_import')
 import numpy as np
 stage('whisper_import')
 from faster_whisper import WhisperModel
 from faster_whisper.vad import VadOptions,get_speech_timestamps
 from machine import ARGOS_SRC, SPEECH_DEVICE, SPEECH_NAME_HINTS, confirmed_speech_names, recognition_device
 sys.path.insert(0,str(ARGOS_SRC))
 from argos.language import choose_language
 stage('model_loading')
 device=recognition_device(SPEECH_DEVICE)
 directory=PILOT/'models/stt'
 model_name='small' if device=='cpu' and (directory/'small/model.bin').is_file() else 'turbo'
 pin=next(p for p in json.loads((directory/'pins.json').read_text()) if p['model']==model_name)
 compute_type='int8_float16' if device=='cuda' else 'int8'
 vad=VadOptions(min_speech_duration_ms=80,min_silence_duration_ms=400,speech_pad_ms=200)
 class ResponsiveWhisper(WhisperModel):
  encoder_frames=None
  def encode(self,features):
   # Faster Whisper pads every segment to 30 seconds. On CPU Small, give
   # short clips a full eight-second window instead of encoding the padding.
   if self.encoder_frames is not None:features=np.ascontiguousarray(features[...,:self.encoder_frames])
   return super().encode(features)
 model=ResponsiveWhisper(str(directory/model_name),device=device,compute_type=compute_type,cpu_threads=4,local_files_only=True)
 # Warm before enabling capture; do not spend a user's first turn initializing CUDA.
 stage('warming');list(model.transcribe(np.zeros(16000,dtype=np.float32),language='en',beam_size=1,temperature=0,vad_filter=False)[0])
faulthandler.cancel_dump_traceback_later()
print(json.dumps({'ready':True,'model':'small' if model_name=='small' else 'large-v3-turbo','device':device,'compute_type':compute_type,'revision':pin['revision']}),file=output,flush=True)
for line in sys.stdin:
 try:
  request=json.loads(line);raw=base64.b64decode(request['pcm'],validate=True)
  if len(raw)>16000*2*25 or len(raw)%2:raise ValueError()
  previous=request.get('previous_language')
  if previous not in {'en','es'}:previous='en'
  start=time.monotonic()
  with contextlib.redirect_stdout(sys.stderr):
   samples=np.frombuffer(raw,dtype='<i2').astype(np.float32)/32768
   # Use the eight-second encoder window for short clips. Medium clips still
   # use ordinary timestamps and VAD trimming, with 20 seconds of context.
   short_clip=model_name=='small' and len(samples)<=4*16000
   model.encoder_frames=None
   if short_clip:model.encoder_frames=800
   elif model_name=='small' and len(samples)<=6*16000:model.encoder_frames=2000
   wake_candidate=request.get('waiting_for_wake') is True or (short_clip and len(samples)<=2*16000)
   names=['ARGOS'] if wake_candidate else ['ARGOS','Codex','Hermes','Firefox','Bambu Studio',*SPEECH_NAME_HINTS]
   # Gate short clips on speech presence without trimming the first or last
   # syllable. This also prevents the wake hotword from surfacing in silence.
   kept=[];decode_passes=0
   if not short_clip or get_speech_timestamps(samples,vad):
    decode_passes=1
    if short_clip and wake_candidate and len(samples)<24000:
     # Supply trailing context in memory instead of waiting for the microphone.
     samples=np.pad(samples,(0,24000-len(samples)))
    # Detect language in the same encoder pass used for transcription.
    segments,_=model.transcribe(samples,language=previous,multilingual=True,beam_size=1,temperature=0,
        vad_filter=not short_clip,without_timestamps=short_clip,vad_parameters=vad,
        condition_on_previous_text=False,max_new_tokens=96 if short_clip else None,
        hotwords=', '.join(names)+'.')
    kept=[s for s in segments if s.no_speech_prob<.7]
   text=' '.join(s.text.strip() for s in kept).strip()
   # Apply only the user's confirmed proper-name spellings, never guessed
   # phonetic substitutions. No language primer or extra decoding pass.
   text,name_corrections=confirmed_speech_names(text)
   # Whisper reports the seed language here. Select the reply language from words,
   # leaving the confidence unset instead of reporting that seed as a detection.
   language=choose_language(text,previous)
   result={'ok':bool(text),'text':text,'language':language,'language_probability':0,
           'detected_language':None,'seconds':time.monotonic()-start,'decode_passes':decode_passes,'audio_seconds':len(raw)/32000,'confirmed_name_corrections':name_corrections}
 except Exception as error:result={'ok':False,'text':'','code':'recognition_failed','category':type(error).__name__}
 print(json.dumps(result,ensure_ascii=False),file=output,flush=True)
