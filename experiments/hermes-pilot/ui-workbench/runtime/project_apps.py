"""Launch verified project web apps; process leases are not project/task ownership."""
import hashlib
import json
import os
from pathlib import Path
import re
import signal
import stat
import subprocess
import threading
import time
from .machine import PILOT

def process_identity(pid):
 try:
  fields=Path(f'/proc/{int(pid)}/stat').read_text().rsplit(') ',1)[1].split()
  return None if fields[0] in {'Z','X'} else fields[19]
 except (OSError,ValueError,TypeError,IndexError):return None

class Applications:
 def __init__(self,private=None,*,pilot=PILOT):self.private=Path(private) if private else PILOT/'private/project-apps';self.pilot=Path(pilot)
 def policy(self):
  root=self.private.lstat()
  if not stat.S_ISDIR(root.st_mode) or root.st_uid!=os.getuid() or root.st_mode&0o077:raise PermissionError('Unsafe application grant directory')
  fd=os.open(self.private/'launch-grants.json',os.O_RDONLY|os.O_NOFOLLOW)
  try:
   value=os.fstat(fd)
   if not stat.S_ISREG(value.st_mode) or value.st_uid!=os.getuid() or value.st_nlink!=1 or value.st_mode&0o077 or value.st_size>65536:raise PermissionError('Unsafe application grant file')
   with os.fdopen(fd,'r',closefd=False) as stream:return json.load(stream)
  finally:os.close(fd)
 def directory(self,project):
  if not isinstance(project,str) or not re.fullmatch(r'p_[A-Za-z0-9_-]{1,70}',project):raise ValueError('Invalid project ID')
  self.private.mkdir(parents=True,mode=0o700,exist_ok=True)
  if self.private.is_symlink() or self.private.stat().st_uid!=os.getuid() or self.private.stat().st_mode&0o077:raise PermissionError('Unsafe application lease directory')
  root=self.private/project;root.mkdir(parents=True,mode=0o700,exist_ok=True)
  if root.is_symlink() or root.stat().st_uid!=os.getuid() or root.stat().st_mode&0o077:raise PermissionError('Unsafe app lease directory')
  return root
 def status(self,project):
  root=self.directory(project)
  try:value=json.loads((root/'instance.json').read_text())
  except (OSError,ValueError):return {'running':False,'project':project}
  active=process_identity(value.get('pid'))==value.get('process_identity') and value.get('process_identity') is not None
  return {k:value.get(k) for k in ['project','task_id','pid','port','url','revision','entrypoint']}|{'running':active,'status':'running' if active else 'stopped'}
 def start(self,manifest):
  project=manifest['project'];root=self.directory(project);existing=self.status(project)
  if existing['running']:
   if existing['revision']!=manifest['revision']:raise ValueError('An older app is running; stop it before deploying another verified revision')
   return {**existing,'reused':True}
  grant=self.private/'launch-grants.json'
  try:policy=self.policy()
  except (OSError,ValueError):raise PermissionError('Project application launch needs a trusted user grant') from None
  selected=policy.get('projects',{}).get(project,[])
  entries=selected.get('entrypoints',[]) if isinstance(selected,dict) else selected
  services=selected.get('services',[]) if isinstance(selected,dict) else []
  if grant.is_symlink() or grant.stat().st_mode&0o077 or manifest['entrypoint'] not in entries:raise PermissionError('This project entry point has no launch grant')
  if not isinstance(services,list) or set(services)-{'transcribe','capture'}:raise ValueError('Unknown application service grant')
  if not re.fullmatch('[a-f0-9]{64}',str(manifest.get('revision',''))) or not 1<=len(manifest['files'])<=512:raise ValueError('Invalid verified source manifest')
  snapshot=root/'source'/manifest['revision'];snapshot.mkdir(parents=True,mode=0o700,exist_ok=True)
  source=Path(manifest['root']).resolve()
  for name,expected in manifest['files'].items():
   relative=Path(name)
   if relative.is_absolute() or any(p in {'.','..'} or p.startswith('.') for p in relative.parts):raise PermissionError('Unsafe source snapshot path')
   file=source/relative
   if file.is_symlink() or not file.is_file() or file.stat().st_nlink!=1:raise PermissionError('Linked source is not launchable')
   raw=file.read_bytes()
   if hashlib.sha256(raw).hexdigest()!=expected:raise PermissionError('Source changed during launch; verify again')
   out=snapshot/relative;out.parent.mkdir(parents=True,exist_ok=True)
   if out.exists():
    if out.is_symlink() or not out.is_file() or hashlib.sha256(out.read_bytes()).hexdigest()!=expected:raise PermissionError('Immutable source snapshot changed')
   else:
    fd=os.open(out,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o400)
    with os.fdopen(fd,'wb') as stream:stream.write(raw)
  data=root/'data';data.mkdir(mode=0o700,exist_ok=True);(data/'inputs').mkdir(mode=0o700,exist_ok=True)
  config={**manifest,'source':str(snapshot),'data':str(data),'lease':str(root),'pilot':str(self.pilot),'services':services,'capture_sources':selected.get('capture_sources',[]) if isinstance(selected,dict) else [],'capture_broadcasters':selected.get('capture_broadcasters',[]) if isinstance(selected,dict) else []}
  (root/'config.json').write_text(json.dumps(config));(root/'config.json').chmod(0o600)
  log=(root/'runtime.log').open('ab')
  try:child=subprocess.Popen(['/usr/bin/python','-B',str(self.pilot/'projects/product_host.py'),str(root/'config.json')],env={'PATH':'/usr/bin:/bin','LANG':'C.UTF-8'},stdin=subprocess.DEVNULL,stdout=log,stderr=log,start_new_session=True)
  finally:log.close()
  threading.Thread(target=child.wait,daemon=True).start()
  deadline=time.monotonic()+12
  while time.monotonic()<deadline:
   if child.poll() is not None:raise RuntimeError('Verified application could not start; inspect its private runtime diagnostic')
   state=self.status(project)
   if state.get('running') and state.get('revision')==manifest['revision']:return state
   time.sleep(.05)
  # The host may still start: retain it and require inspection rather than replay.
  raise RuntimeError('Application startup is not confirmed; inspect status before trying again')
 def stop(self,project):
  state=self.status(project)
  if not state.get('running'):return state
  args=Path('/proc/'+str(state['pid'])+'/cmdline').read_bytes()
  expected=str(self.directory(project)/'config.json').encode()
  if expected not in args or str(self.pilot/'projects/product_host.py').encode() not in args:raise PermissionError('Application process identity changed')
  os.kill(state['pid'],signal.SIGTERM)
  return {'project':project,'status':'stop_requested','tasks_cancelled':False}
 def open(self,project):
  state=self.status(project)
  if not state.get('running'):raise ValueError('The project application is stopped')
  value=json.loads((self.directory(project)/'instance.json').read_text())
  import urllib.parse
  url=value.get('browser_url','');parsed=urllib.parse.urlsplit(url)
  if parsed.scheme!='http' or parsed.hostname!='127.0.0.1' or parsed.port!=state['port'] or parsed.path!='/':raise PermissionError('Invalid application browser lease')
  subprocess.Popen(['/usr/bin/firefox','--new-tab',url],stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,start_new_session=True)
  return {**state,'browser':'Firefox','presentation':'requested'}
 def command(self,project,command,parameters,*,request_id=None):
  """Fixed product API actions; never an arbitrary URL, method, shell or grant."""
  if command not in {'jobs','start_campaign','start_batch','stop_job'} or not isinstance(parameters,dict):raise ValueError('Unknown product command')
  grant=self.policy().get('projects',{}).get(project,{})
  if not isinstance(grant,dict) or command not in grant.get('commands',[]):raise PermissionError('This product command has no trusted grant')
  state=self.status(project)
  if not state.get('running'):raise ValueError('Start the accepted application first')
  import http.client,urllib.parse
  instance=json.loads((self.directory(project)/'instance.json').read_text())
  token=urllib.parse.parse_qs(urllib.parse.urlsplit(instance['browser_url']).query)['launch'][0]
  if command=='jobs':
   if parameters:raise ValueError('Job status accepts no fields')
   method,path,payload='GET','/api/jobs',None
  elif command=='stop_job':
   if set(parameters)!={'job_id'} or not re.fullmatch('[a-f0-9]{12}',str(parameters['job_id'])):raise ValueError('Use an observed media job ID')
   method,path,payload='POST','/api/jobs/'+parameters['job_id']+'/stop',{}
  elif command=='start_batch':
   if set(parameters)-{'sources','auto_captions'} or not isinstance(parameters.get('sources'),list) or not 1<=len(parameters['sources'])<=3:raise ValueError('Select 1–3 community clip sources')
   if 'auto_captions' in parameters and type(parameters['auto_captions']) is not bool:raise ValueError('Invalid caption flag')
   for item in parameters['sources']:
    if not isinstance(item,dict) or set(item)!={'source_url','duration'} or not re.fullmatch(r'https://(?:clips\.twitch\.tv/|www\.twitch\.tv/[A-Za-z0-9_]{1,25}/clip/)[A-Za-z0-9_-]{4,200}',str(item.get('source_url',''))) or type(item.get('duration')) is not int or not 1<=item['duration']<=120:raise ValueError('Invalid bounded community clip')
   authority=grant.get('media_authorization',{})
   if authority.get('status')!='authorized' or authority.get('processing') is not True or not authority.get('evidence_ref'):raise PermissionError('Media processing scope has not been recorded by the user')
   method,path,payload='POST','/api/batches',{**parameters,'authorization':authority}
  else:
   if set(parameters)-{'source_url','offset','duration','clips','auto_captions','source_mode'}:raise ValueError('Unexpected campaign fields')
   if not isinstance(parameters.get('source_url'),str) or not parameters['source_url'].startswith(('https://www.twitch.tv/','https://clips.twitch.tv/')):raise ValueError('Use a public Twitch source')
   if type(parameters.get('duration')) is not int or not 1<=parameters['duration']<=1200 or type(parameters.get('offset',0)) is not int or not 0<=parameters.get('offset',0)<=86400:raise ValueError('Bound the campaign duration and offset')
   if type(parameters.get('clips',3)) is not int or not 1<=parameters.get('clips',3)<=5:raise ValueError('Bound the output count')
   if 'auto_captions' in parameters and type(parameters['auto_captions']) is not bool:raise ValueError('Invalid caption flag')
   if parameters.get('source_mode','vod') not in {'vod','community_clip'}:raise ValueError('Unknown source mode')
   authority=grant.get('media_authorization',{})
   if authority.get('status')!='authorized' or authority.get('processing') is not True or not authority.get('evidence_ref'):raise PermissionError('Media processing scope has not been recorded by the user')
   method,path,payload='POST','/api/jobs',{**parameters,'authorization':authority}
  if payload is not None and command in {'start_campaign','start_batch'} and request_id:
   payload['request_id']=hashlib.sha256(json.dumps([project,request_id,command,parameters],sort_keys=True).encode()).hexdigest()
  conn=http.client.HTTPConnection('127.0.0.1',state['port'],timeout=8)
  try:
   conn.request(method,path,body=json.dumps(payload) if payload is not None else None,headers={'Cookie':'argos_product_'+project+'='+token,'Content-Type':'application/json'})
   response=conn.getresponse();raw=response.read(524289)
   if len(raw)>524288:raise ValueError('Inspect detailed jobs in the application; response exceeds its bound')
   if response.status not in {200,202}:raise RuntimeError('Product request refused (HTTP '+str(response.status)+'); inspect before replaying')
   value=json.loads(raw)
  finally:conn.close()
  rows=value if isinstance(value,list) else [value]
  fields={'id','kind','status','stage','progress','source_url','source_mode','error','caption_status','created_at','updated_at'}
  return {'project':project,'product_process':state['pid'],'jobs':[{k:r[k] for k in fields if k in r}|{'output_count':len(r.get('outputs',[]))} for r in rows[-20:]],'native_tasks_created':False,'publishing':False}
