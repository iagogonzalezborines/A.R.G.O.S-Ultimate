"""Offline media transcription using the existing pinned model, outside conversational ownership."""
import json, os, sys
os.environ['HF_HUB_OFFLINE']='1';os.environ['HF_HUB_DISABLE_TELEMETRY']='1'
from faster_whisper import WhisperModel
model=WhisperModel(sys.argv[2],device='cpu',compute_type='int8',cpu_threads=2,num_workers=1,local_files_only=True)
segments,info=model.transcribe(sys.argv[1],beam_size=1,temperature=0,vad_filter=True,condition_on_previous_text=False)
result=[]
for s in segments:
 if s.end>1201:raise ValueError('Transcription exceeds its media duration bound')
 if s.no_speech_prob<.7 and s.text.strip():result.append({'start':round(s.start,3),'end':round(s.end,3),'text':s.text.strip()[:2000]})
 if len(result)>3000:raise ValueError('Transcription exceeds its segment bound')
print(json.dumps({'segments':result,'language':info.language,'model':'existing large-v3-turbo','device':'cpu','generated':True},ensure_ascii=False))
