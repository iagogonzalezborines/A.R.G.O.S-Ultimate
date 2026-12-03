"""Bounded public playback provider for independently running product jobs. No agent or job store."""
import json, os, re, resource, signal, subprocess, threading, time, uuid
from datetime import datetime,timezone
from pathlib import Path

class Capture:
 def __init__(self,data,*,sources,tool,authorize_clip=None):
  self.data=Path(data);self.sources=sources;self.tool=Path(tool);self.slot=threading.BoundedSemaphore(1);self.authorize_clip=authorize_clip
 def validate(self,payload):
  if not isinstance(payload,dict) or set(payload)-{'url','offset','duration','source_mode'}:raise ValueError('Invalid capture fields')
  url=payload.get('url');duration=payload.get('duration',60);offset=payload.get('offset',0)
  clip=isinstance(url,str) and re.fullmatch(r'https://(?:clips\.twitch\.tv/|www\.twitch\.tv/[A-Za-z0-9_]{1,25}/clip/)[A-Za-z0-9_-]{4,200}',url)
  vod=isinstance(url,str) and re.fullmatch(r'https://www\.twitch\.tv/videos/[0-9]{1,16}',url)
  if not (clip or vod):raise PermissionError('Use one public Twitch clip or VOD')
  if payload.get('source_mode','community_clip' if clip else 'vod')!=('community_clip' if clip else 'vod'):raise ValueError('Source mode does not match its public URL')
  if type(duration) is not int or not (1 if clip else 30)<=duration<=(120 if clip else 1200) or type(offset) is not int or not 0<=offset<=86400 or (clip and offset!=0):raise ValueError('Capture duration/offset exceeds its source bound')
  if url not in self.sources and not (clip and self.authorize_clip and self.authorize_clip(url)):raise PermissionError('This public source has no product capture grant')
  return url,offset,duration
 def run(self,payload):
  url,offset,duration=self.validate(payload)
  if not self.slot.acquire(blocking=False):raise RuntimeError('One capture is already active')
  inputs=self.data/'inputs';inputs.mkdir(mode=0o700,parents=True,exist_ok=True);ident='twitch-'+uuid.uuid4().hex;raw=inputs/(ident+'.part.ts');out=inputs/(ident+'.mp4');started=time.monotonic()
  def limits():
   os.nice(5);resource.setrlimit(resource.RLIMIT_CPU,(80,80));resource.setrlimit(resource.RLIMIT_FSIZE,(100*1024**2,100*1024**2));resource.setrlimit(resource.RLIMIT_CORE,(0,0))
  def execute(args,timeout):
   sandbox=['/usr/bin/bwrap','--die-with-parent','--new-session','--unshare-all']
   if args[0]==str(self.tool):sandbox+=['--share-net']
   for name in ['/usr','/bin','/lib','/lib64']:
    if Path(name).exists():sandbox+=['--ro-bind',name,name]
   sandbox+=['--proc','/proc','--dev','/dev','--tmpfs','/tmp','--dir','/etc','--bind',str(inputs),str(inputs)]
   for name in ['/etc/resolv.conf','/etc/hosts']:
    if Path(name).exists():sandbox+=['--ro-bind',name,name]
   if args[0]==str(self.tool):sandbox+=['--ro-bind',str(self.tool.parent.parent),str(self.tool.parent.parent)]
   sandbox+=['--clearenv','--setenv','HOME','/tmp','--setenv','PATH','/usr/bin:/bin','--setenv','LANG','C.UTF-8','--',*args]
   process=subprocess.Popen(sandbox,stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,start_new_session=True,env={'PATH':'/usr/bin:/bin','LANG':'C.UTF-8'},preexec_fn=limits)
   try:code=process.wait(timeout=timeout)
   except subprocess.TimeoutExpired:os.killpg(process.pid,signal.SIGKILL);process.wait();raise RuntimeError('Public capture exceeded its time bound') from None
   if code:raise RuntimeError('Public capture failed or source requires access; no login or restriction bypass was attempted')
  try:
   execute([str(self.tool),'--no-config','--loglevel','error','--stream-timeout','12','--http-timeout','12','--retry-max','1','--stream-segmented-duration',str(duration),'--hls-start-offset',str(offset),'--output',str(raw),url,('best' if '/clip/' in url or 'clips.twitch.tv/' in url else '360p30,480p30,worst')],120)
   execute(['/usr/bin/ffmpeg','-v','error','-i',str(raw),'-t',str(duration),'-map','0','-c','copy','-avoid_negative_ts','make_zero','-y',str(out)],30)
   info=json.loads(subprocess.check_output(['/usr/bin/ffprobe','-v','error','-show_entries','format=duration','-of','json',str(out)],timeout=10))
   seconds=float(info['format']['duration'])
   if seconds<1 or seconds>duration+2:raise RuntimeError('Captured media did not meet its declared duration bound')
   result={'path':'/data/inputs/'+out.name,'name':out.name,'bytes':out.stat().st_size,'url':url,'source_offset':offset,'duration':seconds,'seconds':round(time.monotonic()-started,3),'provider':'twitch','engine':'streamlink 8.6.3 public playback','publishing':False,
    'provenance':{('video_id' if '/videos/' in url else 'clip_id'):url.rsplit('/',1)[-1],'url':url,'offset':offset,'duration':duration,'actual_duration':seconds,'engine':'streamlink 8.6.3 public playback','retrieved_at':datetime.now(timezone.utc).isoformat()}}
   (inputs/(ident+'.source.json')).write_text(json.dumps(result));return result
  except BaseException:
   out.unlink(missing_ok=True);raise
  finally:raw.unlink(missing_ok=True);self.slot.release()
