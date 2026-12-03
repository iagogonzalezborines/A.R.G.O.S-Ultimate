"""Scoped desktop capabilities. No model loop, conversation memory or task ownership."""
import base64
import ctypes
from contextvars import ContextVar
from functools import lru_cache
import hashlib
import json
import mimetypes
import os
import re
from pathlib import Path
import secrets
import socket
import stat
import subprocess
import threading
import time
from urllib.parse import urlsplit, parse_qs
from .storage import Storage
from . import file_archives
from . import media
from .apps import Apps
from .camera import CameraObservation
from .workspace_observation import WorkspaceObservation, validate_image

ROOT=Path(__file__).resolve().parents[1]
SOCKET=ROOT.parent/'private/workspace.sock'
KINDS={'artifact','desktop','project','conversation','summary','note','sources','progress','browser','video','agents','files','document','change','storage','maintenance','notes','terminal'}
DENIED={'node_modules','__pycache__','credentials','secrets','venv','env','qwen-env'}
current_capability_request=ContextVar('current_capability_request',default=None)

@lru_cache(maxsize=1)
def audit_vocabulary():
 # Use the tool schemas to keep private arguments out of diagnostic labels.
 from checks.tool_registry import registered
 tools=registered({'enabled':True,'notes':True,'project_map':True},{'enabled':True},
                  {'enabled':True,'isolated_visual':True,'discord_messages':True})
 return {t['name']:{k:frozenset(v.get('enum',[])) for k,v in t['inputSchema']['properties'].items() if k in {'action','operation'}} for t in tools}

NATIVE_STATES={'todo','ready','running','blocked','review','done','archived'}
WAITING_STATES={'awaiting_user_scope','awaiting_user_review','needs_approval','waiting_for_dependencies','waiting_for_memory','engineering_busy','queue_reconciliation_required'}
FAILURE_STATES={'unsupported_accessibility','failed','error','focus_unconfirmed','autoplay_blocked','search_unavailable','page_blocked','timeout','no_match','busy','unavailable','not_acknowledged','workspace_changed','workspace_cleared'}
RECEIPT_STATES=WAITING_STATES|FAILURE_STATES|NATIVE_STATES|{'pending','started','playing','captured','applied','completed','cancelled','focused','registered','existing_window_reused','window_verified','launch_dispatched'}

def native_audit_ids(project,task,run=None):
 if not isinstance(project,str) or not re.fullmatch(r'p_[0-9a-f]{8,32}',project):return {}
 if not isinstance(task,str) or not re.fullmatch(r't_[0-9a-f]{8,32}',task):return {}
 return {'project_id':project,'task_id':task,**({'run_id':run} if type(run) is int and run>0 else {})}

def capability_receipt(tool,action,value,error):
 value=value if isinstance(value,dict) else {}
 details=value.get('result') if isinstance(value.get('result'),dict) else {}
 raw=value.get('dispatch') or value.get('status') or value.get('state')
 status=raw if isinstance(raw,str) and raw in RECEIPT_STATES else None
 ok=error is None and value.get('ok') is not False and details.get('ok') is not False and status not in FAILURE_STATES
 # A successful call alone cannot establish that the requested external effect happened.
 if not ok:evidence='partial' if value.get('completed') or value.get('displayed') else 'failed'
 elif value.get('page_errors'):evidence='partial'
 elif status in WAITING_STATES:evidence='waiting'
 elif status=='cancelled':evidence='cancelled'
 elif details.get('loaded') is True and details.get('selected_panel'):evidence='viewer_loaded'
 elif tool=='media' and status=='playing' and value.get('verification')=='requested_video_advancing_and_not_showing_ad_at_check':evidence='playback_confirmed'
 elif value.get('focus_confirmed') is True or tool=='desktop' and status=='focused':evidence='focus_confirmed'
 elif value.get('window_verified') is True:evidence='window_observed'
 elif (tool=='workspace' and value.get('displayed') is True or
       tool in {'workspace','files','storage','development'} and value.get('ok') is True and isinstance(value.get('windows'),list) and action!='inspect'):evidence='ui_acknowledged'
 elif tool=='workspace' and status=='captured':evidence='frame_captured'
 elif status in {'launch_dispatched','pending','started','ready','todo','running'}:evidence='accepted'
 else:evidence='returned'
 row={'ok':ok,'status':status,'error':None,'evidence':evidence}
 if not ok:
  row['error']=next((cls.__name__ for cls in (PermissionError,TimeoutError,ValueError,OSError,RuntimeError) if isinstance(error,cls)),None) or status or 'OperationFailed'
 if tool in {'projects','adaptive'}:
  task=value['task'] if isinstance(value.get('task'),dict) else value
  row.update(native_audit_ids(task.get('project_id'),task.get('id'),task.get('current_run_id')))
  if 'task_id' in row and task.get('status') in NATIVE_STATES:row['task_status']=task['status']
 return row

def public_url(value):
 u=urlsplit(value);h=u.hostname or ''
 if u.scheme!='https' or '.' not in h or ':' in h or h.replace('.','').isdigit() or h.endswith(('.local','.internal','.localhost','.test','.invalid')) or u.username or u.password or u.port not in (None,443):raise ValueError('Use a public HTTPS URL')
 return value

def video_url(value):
 public_url(value);u=urlsplit(value);h=u.hostname.lower();ident=None
 if h in {'youtu.be','www.youtu.be'}:ident=u.path.strip('/').split('/')[0]
 elif h in {'youtube.com','www.youtube.com','m.youtube.com'}:
  ident=parse_qs(u.query).get('v',[None])[0]
  if u.path.startswith(('/shorts/','/embed/','/live/')):ident=u.path.split('/')[2]
 if ident:
  import re
  if not re.fullmatch(r'[a-zA-Z0-9_-]{11}',ident):raise ValueError('Invalid YouTube video')
  return 'https://www.youtube.com/watch?v='+ident
 return value

def visible(name):
 low=name.lower()
 return not name.startswith('.') and name not in DENIED and not any(x in low for x in ('secret','credential','api_key','apikey','private_key','password','access_token','auth_token')) and not low.endswith(('.pem','.key','.p12','.pfx','.kdbx'))

from .machine import USER_HOME, PROTECTED_ROOTS

class Files:
 def __init__(self,roots=None,storage=None,progress=None):
  scratch=ROOT.parent/'workspaces/files';scratch.mkdir(exist_ok=True,mode=0o700)
  self.roots=roots or {n:p for n,p in [('Proyectos',USER_HOME/'Proyectos'),('Descargas',USER_HOME/'Descargas'),('Documentos',USER_HOME/'Documentos'),('Escritorio',USER_HOME/'Escritorio'),('ARGOS',scratch),('Personal',USER_HOME)] if p.is_dir()}
  self.base_roots=dict(self.roots);self.storage=storage if roots is None else None
  self.lock=threading.RLock();self.proposals={};self.clipboard=None;self.stopping=threading.Event();self.progress=progress or (lambda event:None)
 def refresh_roots(self):
  if self.storage:self.roots={**self.base_roots,**self.storage.roots()}
 def resolve(self,value):
  self.refresh_roots()
  if not isinstance(value,str) or len(value)>2048 or '\x00' in value:raise ValueError('Invalid path')
  value=value.replace('~/',str(USER_HOME)+'/',1) if value.startswith('~/') else value
  if value in self.roots:return self.roots[value],[]
  for alias,root in self.roots.items():
   for prefix in (alias+'/',str(root)+'/'):
    if value.startswith(prefix):
     parts=value[len(prefix):].split('/')
     if any(p in ('','..','.') or not visible(p) for p in parts):raise PermissionError('Hidden, credential or traversal paths are excluded')
     return root,parts
   if value==str(root):return root,[]
  raise PermissionError('Choose an allowed workspace folder')
 def directory(self,value):
  root,parts=self.resolve(value);fd=os.open(root,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
  try:
   for part in parts:
    nxt=os.open(part,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW,dir_fd=fd);os.close(fd);fd=nxt
   return fd,root.joinpath(*parts)
  except BaseException:os.close(fd);raise
 def parent(self,value):
  root,parts=self.resolve(value)
  if not parts:raise PermissionError('Cannot operate on a folder root')
  fd,path=self.directory(str(root.joinpath(*parts[:-1])))
  return fd,parts[-1],path/parts[-1]
 def list(self,path=''):
  self.refresh_roots()
  if not path:return {'roots':[{'name':k,'path':str(v)} for k,v in self.roots.items()]}
  fd,full=self.directory(path)
  try:
   entries=[]
   for name in os.listdir(fd):
    if not visible(name):continue
    info=os.stat(name,dir_fd=fd,follow_symlinks=False)
    if not (stat.S_ISDIR(info.st_mode) or stat.S_ISREG(info.st_mode)):continue
    entries.append({'name':name,'path':str(full/name),'directory':stat.S_ISDIR(info.st_mode),'size':info.st_size,'modified':int(info.st_mtime)})
   entries.sort(key=lambda x:(not x['directory'],x['name'].casefold()))
   return {'path':str(full),'entries':entries[:500],'truncated':len(entries)>500}
  finally:os.close(fd)
 def search(self,query,path=''):
  if not isinstance(query,str) or not 1<=len(query)<=120:raise ValueError('Use a short filename query')
  roots=[path] if path else list(self.roots);queue=[(p,0) for p in roots];found=[];visited=0;deadline=time.monotonic()+2
  while queue and visited<8000 and len(found)<100 and time.monotonic()<deadline:
   current,depth=queue.pop(0)
   try:listing=self.list(current)
   except OSError:continue
   for entry in listing.get('entries',[]):
    visited+=1
    if query.casefold() in entry['name'].casefold():found.append(entry)
    if entry['directory'] and depth<7:queue.append((entry['path'],depth+1))
  return {'query':query,'entries':found[:100],'truncated':bool(queue) or len(found)>100,'searched_entries':visited}
 def read(self,path,*,preview=False):
  fd,name,full=self.parent(path)
  try:
   file=os.open(name,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=fd)
   try:
    info=os.fstat(file)
    if not stat.S_ISREG(info.st_mode) or info.st_nlink!=1:raise PermissionError('Only regular files with one link')
    mime=mimetypes.guess_type(name)[0] or 'application/octet-stream'
    result={'path':str(full),'name':name,'size':info.st_size,'mime':mime}
    if full.suffix.lower()=='.zip':return {**result,**file_archives.inventory(file,visible,hash_source=preview)}
    if mime in {'image/png','image/jpeg','image/webp','image/gif'} and info.st_size<=1500000:
     result['data_url']='data:'+mime+';base64,'+base64.b64encode(os.read(file,1500001)).decode();return result
    if mime=='application/pdf' and info.st_size<=20000000:
     extracted=subprocess.run(['pdftotext','-f','1','-l','10',f'/proc/self/fd/{file}','-'],pass_fds=(file,),stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,timeout=8)
     if extracted.returncode:raise ValueError('PDF text extraction unavailable')
     data=extracted.stdout;result['text']=data[:32000].decode('utf-8',errors='replace');result['truncated']=len(data)>32000;result['editable']=False;return result
    data=os.read(file,262145)
    if b'\x00' in data:result['text']='Binary file. A format-specific viewer is not connected.';result['editable']=False;return result
    try:text=data[:262144].decode('utf-8')
    except UnicodeDecodeError:result['text']='This format has no text preview.';result['editable']=False;return result
    limit=262144 if preview else 24000
    result.update(text=text[:limit],truncated=info.st_size>limit,editable=info.st_size<=262144,sha256=hashlib.sha256(data).hexdigest() if info.st_size<=262144 else None)
    return result
   finally:os.close(file)
  finally:os.close(fd)
 def writable(self,path):
  root,parts=self.resolve(path);full=root.joinpath(*parts)
  scratch=ROOT.parent/'workspaces/files'
  for protected in PROTECTED_ROOTS:
   if full==protected or full.is_relative_to(protected):
    # The named ARGOS files workspace remains writable; controller files do not.
    if protected==ROOT.parent.resolve() and (full==scratch or full.is_relative_to(scratch)):continue
    raise PermissionError('Operational ARGOS and pilot controller are protected')
  return full
 def fingerprint(self,path):
  fd,name,_=self.parent(path)
  try:
   try:
    f=os.open(name,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=fd)
   except FileNotFoundError:return None
   try:
    return self.fingerprint_fd(f)
   finally:os.close(f)
  finally:os.close(fd)
 def fingerprint_fd(self,file):
  s=os.fstat(file)
  if not stat.S_ISREG(s.st_mode) or s.st_nlink!=1:raise PermissionError('Only regular files with one link')
  if s.st_size<=1048576:
   position=os.lseek(file,0,os.SEEK_CUR);os.lseek(file,0,os.SEEK_SET)
   digest=hashlib.sha256(os.read(file,1048577)).hexdigest();os.lseek(file,position,os.SEEK_SET);return digest
  return 'version:'+hashlib.sha256(json.dumps([s.st_dev,s.st_ino,s.st_size,s.st_mtime_ns,s.st_ctime_ns,s.st_mode]).encode()).hexdigest()
 def propose(self,operation,path,destination='',content=''):
  if operation not in {'write','rename','move','copy','mkdir','extract'}:raise ValueError('Unsupported file change')
  if not isinstance(content,str) or len(content.encode())>262144:raise ValueError('Text is too large')
  if operation not in {'copy','extract'}:self.writable(path)
  fd,name,full=self.parent(path);os.close(fd)
  before=self.fingerprint(path) if operation!='mkdir' else None
  if operation=='write' and before and self.read(path,preview=True)['size']>262144:raise ValueError('Text edits are limited to 256 KiB; copying and moving larger files are supported.')
  archive_summary={}
  if operation=='extract':
   if full.suffix.lower()!='.zip':raise ValueError('Choose a ZIP file to extract')
   if not destination:destination=str(full.with_suffix(''))
   archive_summary['archive']=self.read(path)['archive']
  if operation in {'rename','move','copy','extract'}:
   self.writable(destination);fd,n,dest=self.parent(destination)
   try:
    if before is None:raise FileNotFoundError('Source does not exist')
    try:os.stat(n,dir_fd=fd,follow_symlinks=False)
    except FileNotFoundError:pass
    else:raise FileExistsError('Destination already exists')
   finally:os.close(fd)
  if operation=='mkdir' and full.exists():raise FileExistsError('Folder already exists')
  proposal={'id':secrets.token_hex(16),'operation':operation,'path':str(full),'destination':destination,'content':content,'previous_sha256':before,'expires':time.monotonic()+600,**archive_summary}
  with self.lock:
   self.proposals={k:v for k,v in self.proposals.items() if v['expires']>time.monotonic()}
   if len(self.proposals)>=30:raise ValueError('Review existing changes first')
   self.proposals[proposal['id']]=proposal
  return {**{k:v for k,v in proposal.items() if k not in {'expires','content'}},'preview':content[:3000],'status':'awaiting_user_review'}
 def confirm(self,ident,approve):
  with self.lock:
   p=self.proposals.pop(ident,None)
   if not p or p['expires']<time.monotonic():raise PermissionError('Change expired or already consumed')
   if not approve:return {'status':'cancelled'}
   op=p['operation'];path=p['path']
   if op not in {'copy','extract'}:self.writable(path)
   if op in {'copy','move','rename','extract'}:self.writable(p['destination'])
   if op!='mkdir' and self.fingerprint(path)!=p['previous_sha256']:raise PermissionError('File changed since proposal; review again')
   fd,name,full=self.parent(path)
   try:
    if op=='mkdir':os.mkdir(name,mode=0o755,dir_fd=fd)
    elif op=='write':
     temp='.argos-'+secrets.token_hex(16)
     try:
      out=os.open(temp,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600,dir_fd=fd)
      if p['previous_sha256']:os.fchmod(out,stat.S_IMODE(os.stat(name,dir_fd=fd,follow_symlinks=False).st_mode)&0o777)
      with os.fdopen(out,'wb') as stream:stream.write(p['content'].encode());stream.flush();os.fsync(stream.fileno())
      if self.fingerprint(path)!=p['previous_sha256']:raise PermissionError('File changed while preparing atomic write')
      # New files are never allowed to overwrite a concurrently created target.
      if p['previous_sha256'] is None:os.link(temp,name,src_dir_fd=fd,dst_dir_fd=fd,follow_symlinks=False);os.unlink(temp,dir_fd=fd)
      else:os.replace(temp,name,src_dir_fd=fd,dst_dir_fd=fd)
     finally:
      try:os.unlink(temp,dir_fd=fd)
      except FileNotFoundError:pass
    else:
     dfd,dname,_=self.parent(p['destination'])
     try:
      if op=='extract':
       source=os.open(name,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=fd)
       try:
        def verify():
         if self.fingerprint_fd(source)!=p['previous_sha256'] or self.fingerprint(path)!=p['previous_sha256']:raise PermissionError('ZIP file changed since review')
         check,_,_=self.parent(p['destination'])
         try:
          if not os.path.samestat(os.fstat(dfd),os.fstat(check)):raise PermissionError('Destination folder changed during extraction')
         finally:os.close(check)
        verify()
        file_archives.extract(source,dfd,dname,visible,verify,self.stopping)
       finally:os.close(source)
      elif op=='copy':
       source=os.open(name,os.O_RDONLY|os.O_NOFOLLOW,dir_fd=fd)
       temp='.argos-copy-'+secrets.token_hex(16)
       try:
        info=os.fstat(source)
        if self.fingerprint_fd(source)!=p['previous_sha256']:raise PermissionError('Source changed since review')
        out=os.open(temp,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600,dir_fd=dfd)
        os.fchmod(out,stat.S_IMODE(info.st_mode)&0o777)
        copied=0;updated=0
        with os.fdopen(out,'wb') as stream:
         while True:
          if self.stopping.is_set():raise InterruptedError('Copy cancelled because ARGOS is closing')
          data=os.read(source,1048576)
          if not data:break
          stream.write(data);copied+=len(data)
          if time.monotonic()-updated>.2 or copied==info.st_size:
           updated=time.monotonic();self.progress({'type':'files.progress','bytes':copied,'total_bytes':info.st_size,'name':name})
         stream.flush();os.fsync(stream.fileno())
        if self.fingerprint(path)!=p['previous_sha256']:raise PermissionError('Source changed during copying; destination was not published')
        os.link(temp,dname,src_dir_fd=dfd,dst_dir_fd=dfd,follow_symlinks=False)
       finally:
        os.close(source)
        try:os.unlink(temp,dir_fd=dfd)
        except FileNotFoundError:pass
      else:
       libc=ctypes.CDLL(None,use_errno=True)
       if libc.renameat2(fd,os.fsencode(name),dfd,os.fsencode(dname),1):raise OSError(ctypes.get_errno(),'Move rejected; target may exist or be on another filesystem')
      os.fsync(dfd)
     finally:os.close(dfd)
    os.fsync(fd)
   finally:os.close(fd)
   return {'status':'applied','operation':op,'path':path,'destination':p['destination']}
 def copy(self,path):
  fd,name,full=self.parent(path);os.close(fd)
  if self.fingerprint(path) is None:raise FileNotFoundError('File not found')
  with self.lock:self.clipboard={'path':str(full),'fingerprint':self.fingerprint(path),'operation':'copy'}
  return {'status':'copied_to_clipboard','path':str(full),'operation':'copy'}
 def paste(self,directory,*,apply=False):
  with self.lock:clip=dict(self.clipboard) if self.clipboard else None
  if not clip:raise ValueError('The ARGOS file clipboard is empty. Copy a file first.')
  if self.fingerprint(clip['path'])!=clip['fingerprint']:raise PermissionError('The copied file changed. Copy it again before pasting.')
  fd,target=self.directory(directory);os.close(fd);destination=target/Path(clip['path']).name
  if str(destination)==clip['path']:
   base=destination
   for index in range(1,1000):
    candidate=base.with_name(base.stem+' - copy'+(' '+str(index) if index>1 else '')+base.suffix)
    if not os.path.lexists(candidate):destination=candidate;break
   else:raise FileExistsError('No unused copy name available')
  proposal=self.propose('copy',clip['path'],str(destination))
  return self.confirm(proposal['id'],True) if apply else proposal

class WorkspaceBroker:
 def __init__(self,publish,validate,*,socket_path=SOCKET,files=None):
  self.publish=publish;self.activity=None;self.validate=validate;self.storage=Storage();self.files=files or Files(storage=self.storage,progress=publish);self.condition=threading.Condition();self.windows=[];self.visual={};self.pending={};self.pending_epochs={};self.ui_instance=None;self.ui_retired=set();self.ui_revision=-1;self.connected_at=0;self.socket_path=Path(socket_path);self.closed=False;self.epoch=0;self.panel_versions={};self.turn_panel_versions={};self.research_epoch=None;self.development=None;self.apps=Apps(reuse=True);self.research_sources={};self.research_opened=set();self.research_found={};self.research_lock=threading.RLock()
  from .projects import Projects
  self.projects=Projects(lambda intent:self.intent(intent,wait=False))
  from .notes import Notes
  self.camera=CameraObservation()
  self.workspace_observation=WorkspaceObservation(self.capture_workspace_frame)
  self.notes=Notes(publish,self.projects)
  from .desktop import Desktop
  self.desktop=Desktop(publish,files=self.files,projects=self.projects,present=lambda intent:self.intent(intent,wait=False))
  from .terminal import Terminal
  self.terminal=Terminal(publish)
 def begin_turn(self,request_id=None,*,text='',visual_source=None):
  # Transient display permission only. Native Hermes owns the actual turn/task.
  self.notes.turn=__import__('uuid').uuid4().hex;self.turn_request_id=request_id
  self.audit_turn=request_id
  self.camera.begin(request_id,text,scope=True if visual_source=='camera' else None)
  self.workspace_observation.begin(request_id,text,scope=None if visual_source=='camera' else visual_source)
  from checks.decision_protocol import non_execution
  self.exploration_only=non_execution(text,previous=getattr(self,'exploration_only',False))
  self.discord_authority={'origin':'user_conversation','request_id':request_id,'turn_id':request_id,'allow_send':not self.exploration_only}
  with self.condition:self.research_epoch=self.epoch;self.turn_panel_versions=dict(self.panel_versions);self.turn_scope_versions=dict(getattr(self,'scope_versions',{}));self.research_sources={};self.research_opened=set();self.research_found={}
 def steer_turn(self,parent,request_id,text,*,visual_source=None):
  # Admission originates in native user steering, never a page or a model tool.
  authority=getattr(self,'discord_authority',None)
  if not authority or authority.get('turn_id')!=parent:return
  from checks.decision_protocol import non_execution
  self.camera.steer(parent,request_id,text,scope=True if visual_source=='camera' else None)
  self.workspace_observation.steer(parent,request_id,text,scope=None if visual_source=='camera' else visual_source)
  self.discord_authority={**authority,'request_id':request_id,'allow_send':not non_execution(text)}
 def end_turn(self,request_id):
  self.camera.end(request_id)
  self.workspace_observation.end(request_id)
  if getattr(self,'audit_turn',None)==request_id:self.audit_turn=None
  if (getattr(self,'discord_authority',None) or {}).get('turn_id')==request_id:self.discord_authority=None
 def delivery_token(self):
  with self.condition:return {'epoch':self.epoch,'scopes':dict(getattr(self,'scope_versions',{}))}
 def artifact_key(self,ref):
  return tuple(ref.get(k) for k in ('project','task_id','path')) if isinstance(ref,dict) else None
 def deliver_native(self,row,token):
  """Read native artifacts and use existing viewers; never verify/accept/dispatch a task."""
  if self.closed:return {'loaded':False,'artifacts':[],'status':'presentation_closed'}
  rank={'.html':0,'.htm':0,'.glb':1,'.stl':2,'.step':3,'.stp':3,'.png':4,'.md':5,'.txt':5}
  model_formats = {
   'cad.parametric': ('.stl', '.step', '.stp', '.glb'),
   'design.blender': ('.glb', '.stl', '.step', '.stp'),
  }.get(row.get('capability'))
  if model_formats:
   # Open geometry from the run even when its report or render is listed first.
   rank = {ext: index for index, ext in enumerate(model_formats)}
  paths=sorted((p for p in row.get('artifacts',[]) if Path(p).suffix.lower() in rank),key=lambda p:rank[Path(p).suffix.lower()])
  metadata=[]
  for path in paths[:4]:
   ref={'project':row['project_id'],'task_id':row['id'],'path':path}
   try:
    value=self.projects.native({'action':'artifact',**ref,'metadata_only':True})
    if re.fullmatch('[a-f0-9]{64}',value.get('sha256','')):metadata.append({'ref':ref,'sha256':value['sha256'],'format':Path(path).suffix.lower()})
   except (OSError,ValueError,PermissionError,RuntimeError):continue
  result={'artifacts':metadata,'loaded':False,'task_status':row['status']}
  if model_formats and row.get('presentation_requested') and not metadata:
   result['error'] = 'La tarea devolvió un resultado sin un modelo 3D disponible para el visor.'
  if metadata and row.get('presentation_requested') and token and token['epoch']==self.epoch:
   ref=metadata[0]['ref'];closed=getattr(self,'closed_artifacts',{})
   surfaces=[self.visual.get('main',{}),*self.visual.get('surfaces',[])]
   candidates=[]
   for surface in surfaces:
    if surface.get('mode') not in {None,'workspace'}:continue
    display=surface.get('display');workspace=surface.get('compositor_workspace',surface.get('workspace'))
    key=str(display)+':'+str(workspace or 0)
    if not display or self.visual.get('hidden') or surface.get('visible',self.visual.get('main_visible',True)) is False:continue
    if getattr(self,'scope_versions',{}).get(key,0)!=token['scopes'].get(key,0):continue
    d=next((d for d in self.visual.get('displays',[]) if d['key']==display),None)
    if not d:continue
    if workspace is not None and d.get('workspace') is not None and workspace!=d['workspace']:continue
    occupied=sum(max(0,w.get('width',0))*max(0,w.get('height',0)) for w in self.windows if w.get('surface','main')==surface.get('id') and not w.get('minimized'))
    area=max(1,d.get('bounds',{}).get('width',1)*d.get('bounds',{}).get('height',1));candidates.append((occupied/area,display,workspace))
   if candidates and self.artifact_key(ref) not in closed:
    _,display,workspace=min(candidates)
    command={'operation':'present','ref':ref,'display':display,'expected_sha256':metadata[0]['sha256']}
    if workspace is not None:command['compositor_workspace']=workspace
    loaded=self.intent({'type':'workspace.visual','command':command},expected_epoch=token['epoch'])
    details=loaded.get('result',loaded)
    result.update(loaded=loaded.get('ok') is True and details.get('loaded') is True,panel=details.get('selected_panel'),error=loaded.get('error') or details.get('error'))
  self.publish({'type':'task.result','project':row['project_id'],'task_id':row['id'],'run_id':row.get('run_id'),'title':row['title'],'capability':row.get('capability'),**result})
  ids=native_audit_ids(row['project_id'],row['id'],row.get('run_id'))
  if ids and row.get('status') in NATIVE_STATES:
   evidence='viewer_loaded' if result['loaded'] else 'failed' if result.get('error') else 'artifact_available' if metadata else 'returned'
   self.append_audit({'time':time.time(),'request_id':None,'source':'native_task','tool':'projects','action':'delivery','ok':evidence!='failed','evidence':evidence,'task_status':row['status'],**ids})
  return result
 def state(self,windows,ack=None,error=None,visual=None,result=None,ui_instance=None,ui_revision=None):
  if not isinstance(windows,list) or len(windows)>40:raise ValueError('Invalid workspace snapshot')
  clean=[]
  for w in windows:
   if not isinstance(w,dict) or set(w)-{'id','kind','title','x','y','width','height','minimized','maximized','actor','path','selected_path','url','focused','project','task_id','selected_artifact','surface','artifact','artifact_hash','viewer','viewer_state','viewer_error','pinned'}:raise ValueError('Invalid window state')
   if not isinstance(w.get('id'),str) or w.get('kind') not in KINDS:raise ValueError('Invalid window state')
   if 'viewer_state' in w and (w['kind']!='artifact' or w['viewer_state'] not in {'loading','ready','failed'}):raise ValueError('Invalid viewer observation')
   if 'viewer_error' in w and (w['kind']!='artifact' or not isinstance(w['viewer_error'],str) or len(w['viewer_error'])>200):raise ValueError('Invalid viewer error')
   for field in ('project','task_id'):
    if field not in w:continue
    pattern='p_[A-Za-z0-9_-]{1,78}' if w['kind']=='notes' and field=='project' else '[A-Za-z0-9_-]{1,80}' if w['kind']=='project' else None
    if not pattern or not isinstance(w[field],str) or not re.fullmatch(pattern,w[field]):raise ValueError('Invalid project observation')
   clean.append(w)
  with self.condition:
   expired_ack=ack in self.pending and self.pending_epochs.get(ack,self.epoch)!=self.epoch
   stale=expired_ack
   if ui_instance is not None:
    if not isinstance(ui_instance,str) or not re.fullmatch('[a-f0-9]{32}',ui_instance) or type(ui_revision) is not int or ui_revision<0:raise ValueError('Invalid presentation revision')
    if ui_instance in self.ui_retired:return {'ok':True,'stale':True}
    if ui_instance!=self.ui_instance:
     if self.ui_instance:self.ui_retired.add(self.ui_instance)
     self.ui_instance=ui_instance;self.ui_revision=-1
    stale=expired_ack or ui_revision<self.ui_revision
    if not stale:self.ui_revision=ui_revision
   if not stale:
    removed=[w for w in self.windows if w['id'] not in {r['id'] for r in clean}]
    for w in removed:self.panel_versions[w['id']]=self.panel_versions.get(w['id'],0)+1
    if not hasattr(self,'closed_artifacts'):self.closed_artifacts={}
    for w in removed:
     if w.get('artifact'):self.closed_artifacts[self.artifact_key(w['artifact'])]=True
    while len(self.closed_artifacts)>128:self.closed_artifacts.pop(next(iter(self.closed_artifacts)))
    self.windows=clean
   else:clean=self.windows
   self.connected_at=time.monotonic()
   if visual is not None and not stale:
    if not isinstance(visual,dict) or len(json.dumps(visual))>48000:raise ValueError('Invalid visual state')
    self.visual=visual
   if ack in self.pending and self.pending_epochs.get(ack,self.epoch)!=self.epoch:error='Workspace cleared; do not replay this presentation'
   if ack in self.pending:self.pending[ack]={'ok':not error,'error':str(error)[:200] if error else None,'windows':clean,**({'visual':self.visual} if self.visual else {}),**({'result':result} if result is not None else {})}
   self.condition.notify_all()
  if not stale and self.activity:self.activity.viewers(clean)
  return {'ok':True}
 def intent(self,intent,*,wait=True,actor='argos',expected_epoch=None,_layout_fence=None):
  # Capture is a broker-only presentation envelope, never an HTTP intent.
  capture=intent=={'type':'workspace.capture'}
  if not capture:intent=self.validate(intent)
  ident=secrets.token_hex(12)
  with self.condition:
   if _layout_fence is not None and (self.epoch!=_layout_fence['epoch'] or getattr(self,'scope_versions',{})!=_layout_fence['scopes']):return {'ok':False,'status':'workspace_changed','error':'Workspace changed during the ordered command; inspect partial effects, never replay.'}
   target=intent.get('id') or intent.get('command',{}).get('panel')
   panel_versions=_layout_fence['panels'] if _layout_fence is not None else self.turn_panel_versions
   if expected_epoch is not None and (expected_epoch!=self.epoch or self.panel_versions.get(target,0)!=panel_versions.get(target,0)):return {'ok':False,'status':'workspace_cleared','error':'The panel or workspace was closed/cleared; do not reopen it from this turn.'}
   if wait:self.pending[ident]=None;self.pending_epochs[ident]=self.epoch
   scopes=_layout_fence['scopes'] if _layout_fence is not None else getattr(self,'turn_scope_versions',{})
   blocked=[key for key,value in getattr(self,'scope_versions',{}).items() if value!=scopes.get(key,0)] if expected_epoch is not None else []
   self.publish({'type':'presentation','actor':actor,'request_id':ident,'intent':intent,**({'blocked_scopes':blocked} if blocked else {})})
  if not wait:return {'status':'pending','request_id':ident}
  deadline=time.monotonic()+(2.5 if capture else 28 if intent.get('command',{}).get('operation')=='present' else 9)
  with self.condition:
   while self.pending.get(ident) is None and time.monotonic()<deadline:self.condition.wait(max(0,deadline-time.monotonic()))
   result=self.pending.pop(ident,None);self.pending_epochs.pop(ident,None)
   if _layout_fence is not None and (self.epoch!=_layout_fence['epoch'] or getattr(self,'scope_versions',{})!=_layout_fence['scopes']):return {'ok':False,'status':'workspace_changed','error':'Workspace changed before acknowledgement; partial effects may remain. Do not replay.'}
  return result or {'ok':False,'status':'not_acknowledged','message':'The desktop has not confirmed this action. Do not claim it happened.'}
 def capture_workspace_frame(self,scope):
  if scope!='argos_window':
   from .desktop_capture import capture_monitor
   frame=capture_monitor(scope)
   return {**frame,'data_url':validate_image(frame.get('data_url'))}
  with self.condition:
   if not self.connected_at or time.monotonic()-self.connected_at>=45:
    raise ValueError('The ARGOS interface is disconnected.')
   if self.visual.get('hidden') or self.visual.get('main_visible') is False:
    raise ValueError('The ARGOS interface is hidden. Open it before requesting a screenshot.')
   epoch=self.epoch
  receipt=self.intent({'type':'workspace.capture'},expected_epoch=epoch)
  if not receipt.get('ok'):
   raise ValueError(receipt.get('error') or 'The ARGOS interface did not return a live screenshot.')
  result=receipt.get('result',{})
  if not isinstance(result,dict) or result.get('source')!='argos_window':
   raise ValueError('The desktop did not confirm a live ARGOS screenshot.')
  return {'ok':True,'status':'captured','source':'argos_window','data_url':validate_image(result.get('data_url'))}
 def observe_sources(self,sources):
  """Immediate display of native search results, distinct from selected citations."""
  with self.research_lock:
   epoch=self.research_epoch
   if epoch is None or epoch!=self.epoch:return {'ok':False}
   fresh=[]
   for source in sources[:12]:
    try:
     url=source['url'];title=source['title']
     if not isinstance(url,str) or len(url)>2000 or not isinstance(title,str) or not title:continue
     self.validate({'type':'window.open','id':'source-check','kind':'browser','url':url})
    except (ValueError,KeyError,TypeError):continue
    if url not in self.research_found and len(self.research_found)<12:
     row={'url':url,'title':title[:100]};self.research_found[url]=row;fresh.append(row)
   for row in fresh:
    if epoch!=self.epoch:return {'ok':False}
    self.publish({'type':'process.source','id':'web-research','source':row,'stage':'found','found_sources':len(self.research_found)})
   # Findings arrive incrementally, but a citation is not a request to navigate.
   # Keep a single source panel; opening pages requires an explicit tool choice.
   if fresh:
    accumulated=list(self.research_found.values())
    # This is an observation, not a model-requested effect receipt. Never hold
    # the native event reader behind a nine-second renderer acknowledgement.
    self.intent({'type':'window.open','id':'sources','kind':'sources','title':'Found sources',
                 'text':'\n'.join(row['title']+'\n'+row['url'] for row in accumulated)},expected_epoch=epoch,wait=False)
   return {'ok':epoch==self.epoch,'found_sources':len(self.research_found),'displayed':False,'presentation':'requested'}
 def research(self,a):
  with self.research_lock:return self._research(a)
 def _research(self,a):
  """Deliver native-agent output only. No search, inference or task/memory owner."""
  action=a['action'];epoch=self.epoch
  if self.research_epoch is not None and self.research_epoch!=epoch:
   return {'ok':False,'delivery':action,'displayed':False,'error':'The user cleared the workspace during this turn. Do not reopen research panels.'}
  if action=='research_result':
   text=a.get('text','');speech=a.get('speech','')
   if not isinstance(text,str) or not 0<len(text)<=12000:raise ValueError('A bounded research report is required')
   if not isinstance(speech,str) or not 0<len(speech)<=3000:raise ValueError('Supply the complete spoken conclusion separately')
   ident='research-summary-'+hashlib.sha256(json.dumps([getattr(self,'turn_request_id',None),a.get('title'),text],ensure_ascii=False).encode()).hexdigest()[:12]
   result=self.intent({'type':'window.open','id':ident,'kind':'summary','title':a.get('title','Research results'),'text':text},expected_epoch=epoch)
   return {'ok':bool(result.get('ok')) and epoch==self.epoch,'delivery':'research_result','speech':speech,'report_characters':len(text),'displayed':bool(result.get('ok')) and epoch==self.epoch,'error':result.get('error') or result.get('message')}
  sources=a.get('sources');count=a.get('open_sources',0)
  if not isinstance(sources,list) or not 1<=len(sources)<=12 or type(count)!=int or not 0<=count<=2:raise ValueError('Use 1–12 selected sources and at most two page panels')
  selected=[];seen=set()
  for source in sources:
   if not isinstance(source,dict) or set(source)-{'url','title'}:raise ValueError('Invalid source')
   url=source.get('url');title=source.get('title','Source')
   if not isinstance(url,str) or len(url)>2000 or not isinstance(title,str) or not 0<len(title)<=150:raise ValueError('Invalid source text')
   self.validate({'type':'window.open','id':'source-check','kind':'browser','url':url})
   if url not in seen:selected.append({'url':url,'title':title});seen.add(url)
  # Accumulate only this native turn's selected URLs; never wait for a final batch.
  with self.condition:
   fresh=[s for s in selected if s['url'] not in self.research_sources]
   if len(self.research_sources)+len(fresh)>12:raise ValueError('At most twelve sources per research turn')
   for source in selected:self.research_sources[source['url']]=source
   accumulated=list(self.research_sources.values())
  result=self.intent({'type':'window.open','id':'sources','kind':'sources','title':a.get('title','Selected sources'),'text':'\n'.join(s['title']+'\n'+s['url'] for s in accumulated)},expected_epoch=epoch)
  opened=[];errors=[]
  if result.get('ok'):
   for source in fresh:
    if epoch!=self.epoch:break
    self.publish({'type':'process.source','id':'web-research','source':source,'selected_sources':len(accumulated),'opened_windows':len(self.research_opened),'stage':'selected'})
   for source in selected[:count]:
    if epoch!=self.epoch:break
    ident='source-'+hashlib.sha256(source['url'].encode()).hexdigest()[:10]
    with self.condition:
     exists=any(w['id']==ident for w in self.windows)
     slots=sum(w['kind'] in {'browser','video'} for w in self.windows)
    if exists:
     self.research_opened.add(ident);continue
    if slots>=4:break
    self.publish({'type':'process.source','id':'web-research','source':source,'stage':'opening','selected_sources':len(accumulated),'opened_windows':len(self.research_opened)})
    delivery=self.intent({'type':'window.open','id':ident,'kind':'browser','title':source['title'][:100],'url':source['url']},expected_epoch=epoch)
    if delivery.get('ok') and epoch==self.epoch and any(w['id']==ident for w in delivery.get('windows',[])):
     opened.append(ident);self.research_opened.add(ident)
     self.publish({'type':'process.source','id':'web-research','source':source,'stage':'opened','selected_sources':len(accumulated),'opened_windows':len(self.research_opened)})
    elif not delivery.get('ok'):errors.append(delivery.get('error') or delivery.get('message') or 'Page panel not acknowledged')
  return {'ok':bool(result.get('ok')) and epoch==self.epoch,'delivery':'research_sources','selected_sources':len(accumulated),'new_sources':len(fresh),'sources':fresh,'displayed':bool(result.get('ok')) and epoch==self.epoch,'opened_windows':len(opened),'total_opened_windows':len(self.research_opened),'page_load_verified':False,'error':result.get('error') or result.get('message'),'page_errors':errors}

 def request(self,request,*,user=False,model=False,camera_request_id=None,workspace_request_id=None,presentation_fence=None,companion_client=False):
  if camera_request_id is not None and (not model or user or request!={'tool':'workspace','arguments':{'action':'camera_observe'}} or not isinstance(camera_request_id,str) or not re.fullmatch(r'[a-f0-9]{32}',camera_request_id)):raise ValueError('Invalid camera input identity')
  if workspace_request_id is not None and (not model or user or request!={'tool':'workspace','arguments':{'action':'workspace_observe'}} or not isinstance(workspace_request_id,str) or not re.fullmatch(r'[a-f0-9]{32}',workspace_request_id)):raise ValueError('Invalid live-image input identity')
  activity=getattr(self,'activity',None)
  tool=request.get('tool','') if isinstance(request,dict) else '';args=request.get('arguments',{}) if isinstance(request,dict) else {}
  ident=activity.begin(tool,args) if activity and isinstance(args,dict) else None
  # Bind attribution on entry: a concurrent direct action or a later native
  # turn cannot claim the previous operation's result. Native steering shares
  # the owner's turn, so its individual sub-request is intentionally unknown.
  origin=camera_request_id or workspace_request_id or (getattr(self,'audit_turn',None) if model else current_capability_request.get())
  source='companion' if companion_client else 'model' if model else 'direct' if origin and not user else None
  started=time.monotonic();started_at=time.time();result=None;failure=None
  context=current_capability_request.set(None) if source=='direct' else None
  try:
   result=self._request(request,user=user,model=model,**({'_layout_fence':presentation_fence} if presentation_fence is not None else {}),**({'camera_request_id':camera_request_id} if camera_request_id else {}),**({'workspace_request_id':workspace_request_id} if workspace_request_id else {}))
   if activity:activity.finish(ident,tool,args,result=result)
   return result
  except Exception as error:
   failure=error
   if activity:activity.finish(ident,tool,args,error=error)
   raise
  finally:
   if context is not None:current_capability_request.reset(context)
   if source and getattr(self,'audit_file',None):
    # A logging failure must never mask a completed operation or its original error.
    try:
     args=args if isinstance(args,dict) else {};action=args.get('action');operation=args.get('operation')
     if action!='availability' and operation!='availability' and (origin or action not in {'inspect','activity','activity_snapshot'}):
      vocab=audit_vocabulary();tool=tool if isinstance(tool,str) and tool in vocab else 'unknown';labels=vocab.get(tool,{})
      def tag(val,key):return val if isinstance(val,str) and val in labels.get(key,()) else None
      action=tag(action,'action');operation=tag(operation,'operation')
      row=capability_receipt(tool,action or operation,result,failure)
      self.append_audit({'time':time.time(),'started_at':started_at,'duration_seconds':round(time.monotonic()-started,6),
                        'source':source,'request_id':origin if isinstance(origin,str) and re.fullmatch('[a-f0-9]{32}',origin) else None,
                        'tool':tool,'action':action or operation,'operation':operation,**row})
    except Exception:pass
 def append_audit(self,row):
  path=getattr(self,'audit_file',None)
  if not path:return
  try:
   fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_APPEND|os.O_NOFOLLOW|os.O_NONBLOCK,0o600)
   try:
    info=os.fstat(fd)
    if not stat.S_ISREG(info.st_mode) or info.st_uid!=os.geteuid():return
    if info.st_mode&0o077:os.fchmod(fd,0o600)
    os.write(fd,(json.dumps(row,separators=(',',':'))+'\n').encode())
   finally:os.close(fd)
  except OSError:pass
 def _request(self,request,*,user=False,model=False,_layout_fence=None,camera_request_id=None,workspace_request_id=None):
  if not isinstance(request,dict) or set(request)-{'tool','arguments'}:raise ValueError('Invalid tool request')
  tool=request.get('tool');a=request.get('arguments',{})
  if not isinstance(a,dict):raise ValueError('Invalid arguments')
  if model and not user and getattr(self,'exploration_only',False):
   from checks.decision_protocol import allows_exploration
   discord_input=tool=='desktop' and a.get('action') in {'discord_find','discord_send'} and (getattr(self,'discord_authority',None) or {}).get('allow_send') is True
   if not discord_input and not allows_exploration(tool,a):
    raise PermissionError('Current request is discussion, investigation or planning; no task/source mutation is authorized. Explain findings or ask one execution clarification. Existing work is unchanged.')
  if tool=='notes':
   if self.projects.config.get('notes_enabled') is not True:raise PermissionError('Notes is disabled')
   return self.notes.request(a,user=user)
  if tool=='desktop':
   if a.get('action') in {'discord_find','discord_send'}:
    return self.desktop.request(a,user=user,discord_authority=getattr(self,'discord_authority',None))
   return self.desktop.request(a,user=user)
  if tool=='projects':
   result=self.projects.request(a,user=user,**({'request_id':getattr(self,'turn_request_id',None)} if not user and a.get('action')=='app' and a.get('operation')=='command' else {}))
   if a.get('action') in {'lifecycle','map_action'} and a.get('operation')=='cancel':
    # Native authorization/CAS succeeds first. Only that task's private seats close.
    with self.desktop.lock:
     for scope in list(self.desktop.scopes.values()):
      if scope.get('task_id')==result.get('id') and scope.get('project')==result.get('project_id'):self.desktop.release(scope)
   return result
  if tool=='adaptive':
   if a=={'operation':'availability'}:return {'enabled':self.projects.enabled and self.projects.config.get('adaptive_enabled') is True}
   return self.projects.request({**a,'action':'adaptive'},user=user)
  if tool=='development':
   if a.get('action')=='protocol':
    if set(a)!={'action'}:raise ValueError('Unexpected protocol fields')
    from checks.tool_registry import registered
    from checks.decision_protocol import inspection
    availability=self.projects.request({'action':'availability'})
    tools=registered(availability,{'enabled':availability.get('enabled') and self.projects.config.get('adaptive_enabled') is True},self.desktop.request({'action':'availability'}),internal=True)
    observed=set(getattr(self,'registered_tools',()))
    tools=[t for t in tools if t['name'] in observed]
    specialists=self.projects.request({'action':'catalog'}) if availability.get('enabled') else []
    if isinstance(specialists,dict):specialists=specialists.get('capabilities',specialists.get('catalog',[]))
    return inspection(tools,specialists)
   if not self.development:raise ValueError('Development capability is not attached')
   if a.get('action')=='show':
    if set(a)!={'action'}:raise ValueError('Unexpected display fields')
    return self.intent({'type':'window.open','id':'maintenance','kind':'maintenance','title':'ARGOS · Desarrollo y autolog'})
   return self.development.request(a,user=user)
  if tool=='workspace':
   if a.get('action')=='terminal':
    if set(a)-{'action','terminal_action','command','id'}:raise ValueError('Unexpected terminal fields')
    operation=a.get('terminal_action')
    if operation in {'run','cancel'} and not (user or model and getattr(self,'audit_turn',None)):
     raise PermissionError('A current ARGOS request is required for this terminal operation')
    return self.terminal.request({'action':operation,**{key:a[key] for key in ('command','id') if key in a}})
   if a.get('action')=='workspace_observe':
    if set(a)!={'action'} or not model or user:raise PermissionError('Live screenshots require a current General conversation request')
    return self.workspace_observation.observe(workspace_request_id)
   if a.get('action')=='camera_observe':
    if set(a)!={'action'} or not model or user:raise PermissionError('Camera observations require a current General conversation request')
    return self.camera.observe(camera_request_id) if camera_request_id else self.camera.observe()
   if set(a)-{'action','id','kind','title','text','url','path','x','y','width','height','sources','open_sources','speech','operation','display','ref','other','enabled','panel','viewer_operation','compositor_workspace','operations','expected_revision','edits'}:raise ValueError('Unexpected workspace fields')
   action=a.get('action','inspect')
   from .visual_workspace import workspace_arguments,clear_ids
   with self.condition:workspace_arguments(a,self.visual,self.windows)
   fenced=model or _layout_fence is not None
   expected_epoch=_layout_fence['epoch'] if _layout_fence is not None else self.research_epoch
   expected_scopes=_layout_fence['scopes'] if _layout_fence is not None else getattr(self,'turn_scope_versions',{})
   if action in {'read','edit'}:
    result=self.intent({'type':'workspace.text',**a},expected_epoch=self.research_epoch if model else None)
    return result.get('result',result) if result.get('ok') else result
   if fenced and action!='inspect' and expected_epoch!=self.epoch:return {'ok':False,'status':'workspace_cleared','error':'Workspace cleared during this turn; use a new explicit request, never replay this effect.'}
   if action=='layout':
    # The continuation is private to this prevalidated call. Advancing it after
    # our own clear never refreshes General/research's older delivery authority.
    with self.condition:
     fence={'epoch':expected_epoch if model else self.epoch,'scopes':dict(expected_scopes if model else getattr(self,'scope_versions',{})),
            'panels':dict(self.turn_panel_versions if model else self.panel_versions)}
     operations=[dict(op) for op in a['operations']]
    completed=[];steps=[]
    for index,operation in enumerate(operations):
     try:result=self._request({'tool':'workspace','arguments':operation},user=user,model=model,_layout_fence=fence)
     except (ValueError,PermissionError,RuntimeError,OSError) as error:result={'ok':False,'error':str(error)[:200]}
     receipt={k:result[k] for k in ('ok','status','error','message','cleared','scope') if k in result}
     observed=result.get('visual') or result.get('result') or {}
     if isinstance(observed,dict) and isinstance(observed.get('main'),dict):receipt['main']={k:observed['main'][k] for k in ('id','fullscreen','display','workspace') if k in observed['main']}
     step={'index':index,'action':operation['action'],'id':operation.get('id') or operation.get('panel'),'ok':result.get('ok') is True,'receipt':receipt}
     if operation.get('operation'):step['operation']=operation['operation']
     steps.append(step)
     if not step['ok']:return {'ok':False,'completed':completed,'steps':steps,'failed_index':index,'error':result.get('error') or result.get('message') or 'Layout partially applied; inspect before continuing','replay_allowed':False}
     completed.append({k:step[k] for k in ('index','action','id')})
    return {'ok':True,'completed':completed,'steps':steps,'windows':list(self.windows)}
   if action=='visual':
    from .visual_workspace import command
    if fenced:
     changed=[k for k,v in getattr(self,'scope_versions',{}).items() if v!=expected_scopes.get(k,0)]
     if changed and a.get('operation')!='inspect':
      display=a.get('display');workspace=a.get('compositor_workspace')
      if not display or any(k.startswith(display+':') and (workspace is None or k==display+':'+str(workspace)) for k in changed):return {'ok':False,'status':'workspace_changed','error':'Presentation changed during this turn; do not repeat this effect. Use a new explicit request for the cleared scope.'}
    if a.get('operation')=='present':getattr(self,'closed_artifacts',{}).pop(self.artifact_key(a.get('ref')),None)
    receipt=self.intent({'type':'workspace.visual','command':command(a)},expected_epoch=expected_epoch if fenced else None,_layout_fence=_layout_fence)
    if a.get('operation')=='viewer' and a.get('viewer_operation')=='snapshot' and receipt.get('ok'):
     frame=receipt.get('result') or {}
     image=frame.get('data_url')
     if not isinstance(image,str) or len(image)>240000 or not re.fullmatch(r'data:image/jpeg;base64,/9j/[A-Za-z0-9+/]*={0,2}',image):
      raise ValueError('El visor no ha devuelto una imagen JPEG del modelo')
     return {'ok':True,'panel':a['panel'],'source':'3D model viewport','data_url':image}
    return receipt
   if action in {'research_sources','research_result'}:return self.research(a)
   if action=='inspect':
    with self.condition:return {'windows':list(self.windows),'visual':self.visual,'connected':bool(self.connected_at and time.monotonic()-self.connected_at<45),'file_roots':self.files.list()['roots']}
   if action=='arrange':
    if fenced and any(v!=expected_scopes.get(k,0) for k,v in getattr(self,'scope_versions',{}).items()):return {'ok':False,'status':'workspace_changed','error':'Do not rearrange a presentation cleared during this turn'}
    return self.intent({'type':'workspace.arrange'},expected_epoch=expected_epoch if fenced else None,_layout_fence=_layout_fence)
   if action=='clear':
    with self.condition:
     if fenced and (expected_epoch!=self.epoch or any(v!=expected_scopes.get(k,0) for k,v in getattr(self,'scope_versions',{}).items())):return {'ok':False,'status':'workspace_changed','error':'Presentation cleared during this turn; do not clear it again.'}
     ids=clear_ids(a,self.visual,self.windows)
     scoped='display' in a or 'compositor_workspace' in a
     if not scoped:self.epoch+=1
     else:
      if not hasattr(self,'scope_versions'):self.scope_versions={}
      for surface in [self.visual.get('main',{}),*self.visual.get('surfaces',[])]:
       display=surface.get('display');workspace=surface.get('compositor_workspace',surface.get('workspace'))
       if ('display' not in a or a['display']==display) and ('compositor_workspace' not in a or a['compositor_workspace']==workspace):
        key=str(display)+':'+str(workspace or 0);self.scope_versions[key]=self.scope_versions.get(key,0)+1
     for ident in ids:self.panel_versions[ident]=self.panel_versions.get(ident,0)+1
     if _layout_fence is not None:
      _layout_fence['epoch']=self.epoch;_layout_fence['scopes']=dict(getattr(self,'scope_versions',{}))
     result=self.intent({'type':'workspace.clear','ids':ids,'global':not scoped},_layout_fence=_layout_fence)
    if result.get('ok') and any(w['id'] in ids for w in result.get('windows',[])):return {'ok':False,'message':'The selected panels remain open.'}
    return {**result,'cleared':ids,'scope':{k:a[k] for k in ('display','compositor_workspace') if k in a}}
   if action=='open':
    if a.get('kind')=='terminal':
     if set(a)-{'action','kind','id','title'} or a.get('id','terminal')!='terminal':raise ValueError('Open the Terminal without injected content')
     return self.intent({'type':'window.open','id':'terminal','kind':'terminal','title':'Terminal'},expected_epoch=expected_epoch if fenced else None)
    if a.get('kind')=='conversation':
     if set(a)-{'action','kind','id','title'} or a.get('id','conversation')!='conversation':raise ValueError('Open the conversation input without content; only the user submits their draft.')
     return self.intent({'type':'window.open','id':'conversation','kind':'conversation','title':'Conversar por texto'},expected_epoch=self.research_epoch if model else None)
    intent={'type':'window.open','id':a.get('id') or a.get('kind','note'),'kind':a.get('kind','note'),'title':a.get('title','ARGOS')}
    for k in ('text','url','path','x','y','width','height'):
     if k in a:intent[k]=a[k]
    if intent['kind']=='video':
     if not intent.get('url'):raise ValueError('Choose an actual video URL first')
     intent['url']=video_url(intent['url'])
    if not a.get('id') and intent.get('url'):intent['id']=intent['kind']+'-'+hashlib.sha256(intent['url'].encode()).hexdigest()[:10]
    if intent['kind'] in {'files','document'} and a.get('path'):
     data=self.files.list(a['path']) if intent['kind']=='files' else self.files.read(a['path']);intent['path']=data['path']
    return self.intent(intent,expected_epoch=self.research_epoch if model else None)
   if action not in {'close','focus','minimize','restore','maximize','move','pin','unpin'}:raise ValueError('Unsupported window action')
   with self.condition:
    if not any(w['id']==a.get('id') for w in self.windows):raise ValueError('Inspect the workspace and use an existing window ID')
   intent={k:v for k,v in a.items() if k in {'id','x','y','width','height'}};intent['type']='window.'+action
   return self.intent(intent,expected_epoch=expected_epoch if fenced else None,_layout_fence=_layout_fence)
  if tool=='apps':
   if a.get('action') in {'install','install_status','review','confirm'}:return self.apps.installation(a,user,self.intent)
   if set(a)-{'action','id','url'}:raise ValueError('Unexpected application fields')
   if a.get('action')=='list':
    result=self.apps.list()
    result['applications']=[app for app in result['applications'] if app['id']!='obsidian']
    if self.projects.config.get('notes_enabled') is True:
     result['applications'].append({'id':'obsidian','name':'Obsidian','integrated':True})
     if 'installable' in result:result['installable']=[app for app in result['installable'] if app['id']!='obsidian']
    if self.desktop.availability()['enabled'] and not any(x['id']=='calculator' for x in result['applications']):result['applications'].append({'id':'calculator','name':'Calculadora'})
    return result
   if a.get('action')=='open':
    if a.get('id')=='obsidian':
     if a.get('url') is not None:raise ValueError('Select an Obsidian vault note by project and filename')
     if self.projects.config.get('notes_enabled') is not True:raise PermissionError('The Obsidian workspace tab is disabled')
     return {**self.notes.request({'action':'vault_show'},user=user),'name':'Obsidian'}
    if a.get('id')=='calculator' and self.desktop.availability()['enabled']:
     if a.get('url') is not None:raise ValueError('Calculator does not accept URLs')
     # The registered apps capability already permits this reviewed, pinned
     # offline calculator. Its separate scope permits arithmetic buttons only.
     result=self.desktop.launch('calculator')
     return {**result,'status':'window_verified' if result.get('window_verified') else result['status'],'name':'Calculadora'}
    return self.apps.open(a.get('id'),a.get('url'))
   raise ValueError('Unknown application action')
  if tool=='media':
   if set(a)-{'action','query'}:raise ValueError('Unexpected media fields')
   if a.get('action')=='status':return media.status()
   if a.get('action')=='play':
    result=media.play(a.get('query'))
    return result
   raise ValueError('Unsupported media action')
  if tool=='storage':
   if set(a)-{'action','device'}:raise ValueError('Unexpected storage fields')
   action=a.get('action','inspect')
   if action=='inspect':return self.storage.inspect()
   if action=='show':return self.intent({'type':'window.open','id':'storage','kind':'storage','title':'Almacenamiento'})
   if action=='browse':return self.request({'tool':'files','arguments':{'action':'open','path':self.storage.browse(a.get('device'))}},user=user)
   raise ValueError('Unknown read-only storage action')
  if tool!='files':raise ValueError('Unknown capability')
  if set(a)-{'action','path','query','operation','destination','content','proposal_id','approve','metadata_only'}:raise ValueError('Unexpected file fields')
  action=a.get('action','list');path=a.get('path','')
  if action=='preview':
   if 'metadata_only' in a and type(a['metadata_only']) is not bool:raise ValueError('metadata_only must be boolean')
   suffix=Path(path).suffix.lower()
   if suffix=='.zip':
    value=self.files.read(path,preview=True)
    return {**value,'format':suffix,'bytes':value['size'],'preview_available':True,'source':'read-only file reference','project_association':None}
   if suffix not in {'.stl','.glb','.step','.stp'}:raise ValueError('Read-only preview supports ZIP, STL, GLB and STEP')
   fd,name,full=self.files.parent(path)
   try:
    file=os.open(name,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=fd)
    try:
     info=os.fstat(file)
     if not stat.S_ISREG(info.st_mode) or info.st_nlink!=1 or info.st_size>8*1024*1024:raise PermissionError('Only bounded single-link regular models may be previewed')
     data=os.read(file,8*1024*1024+1)
     after=os.fstat(file)
     if len(data)!=info.st_size or (info.st_mtime_ns,info.st_size)!=(after.st_mtime_ns,after.st_size):raise ValueError('Model changed during preview')
    finally:os.close(file)
   finally:os.close(fd)
   from projects.artifact_preview import preview
   value=preview(full,data,metadata_only=not user or a.get('metadata_only',False) is True)
   value.update(source='read-only file reference',project_association=None)
   if value.get('kind')=='html':value=self.projects.cache_preview(value)
   return value
  if action=='copy':return self.files.copy(path)
  if action=='clipboard':
   with self.files.lock:return {'clipboard':{k:v for k,v in self.files.clipboard.items() if k!='fingerprint'} if self.files.clipboard else None}
  if action=='paste':
   result=self.files.paste(path,apply=user)
   if user:self.publish({'type':'files.changed','result':result})
   else:self.intent({'type':'window.open','id':'change-'+result['id'],'kind':'change','title':'Revisar copia de archivo','text':json.dumps(result,ensure_ascii=False)},wait=False)
   return result
  if action=='list':return self.files.list(path)
  if action=='search':return self.files.search(a.get('query',''),path)
  if action=='read':return self.files.read(path,preview=user)
  if action=='review' and user:
   with self.files.lock:p=self.files.proposals.get(a.get('proposal_id'))
   if not p or p['expires']<time.monotonic():raise ValueError('Change expired')
   previous=self.files.read(p['path'],preview=True).get('text','') if p['operation']=='write' and p['previous_sha256'] else ''
   return {**{k:v for k,v in p.items() if k!='expires'},'previous_content':previous}
  if action=='open':
   try:data=self.files.list(path);kind='files'
   except NotADirectoryError:
    if Path(path).suffix.lower() in {'.stl','.glb','.step','.stp'}:return self.intent({'type':'workspace.visual','command':{'operation':'present','ref':{'file':path}}})
    data=self.files.read(path);kind='document'
   return self.intent({'type':'window.open','id':'files' if kind=='files' else 'file-'+hashlib.sha256(data['path'].encode()).hexdigest()[:12],'kind':kind,'title':Path(data['path']).name,'path':data['path']},wait=not user,actor='user' if user else 'argos')
  if action=='propose':
   proposal=self.files.propose(a.get('operation'),path,a.get('destination',''),a.get('content',''))
   self.intent({'type':'window.open','id':'change-'+proposal['id'],'kind':'change','title':'Revisar cambio de archivo','text':json.dumps(proposal,ensure_ascii=False)},wait=False)
   return proposal
  if action=='confirm' and user:
   if type(a.get('approve')) is not bool:raise ValueError('Explicit review choice required')
   result=self.files.confirm(a.get('proposal_id'),a['approve']);self.publish({'type':'files.changed','result':result});return result
  raise PermissionError('The agent cannot approve file changes')
 def serve(self):
  self.audit_file=ROOT/'reports/workspace-capability-audit.jsonl'
  self.socket_path.parent.mkdir(exist_ok=True,mode=0o700)
  self.companion_path=self.socket_path.with_name(self.socket_path.name+'.companion') if self.socket_path!=SOCKET else self.socket_path.with_name('companion.sock')
  def listen(path):
   listener=socket.socket(socket.AF_UNIX)
   try:
    path.unlink(missing_ok=True);listener.bind(str(path));path.chmod(0o600)
    listener.listen(8);listener.settimeout(.5)
    return listener
   except BaseException:
    listener.close();raise
  self.socket=listen(self.socket_path)
  try:self.companion_socket=listen(self.companion_path)
  except BaseException:
   self.socket.close();self.socket_path.unlink(missing_ok=True);raise
  def client(conn,companion):
   with conn:
    request=None
    try:
     conn.settimeout(12);f=conn.makefile('rb');line=f.readline(524289)
     if len(line)>524288:raise ValueError('Request too large')
     request=json.loads(line)
     if companion:
      from checks.companion import invoke
      value=invoke(self,request)
     else:value=self.request(request,model=True)
     result={'ok':True,'result':value}
    except Exception as e:
     result={'ok':False,'error':str(e)[:250]}
     if self.development:self.development.incident('capability',e,notify=False)
    try:conn.sendall((json.dumps(result,ensure_ascii=False)+'\n').encode())
    except (BrokenPipeError,ConnectionResetError):
     if self.development:self.development.audit('capability_client_disconnected')
  def accept(listener,companion):
   while not self.closed:
    try:conn,_=listener.accept()
    except TimeoutError:continue
    except OSError:break
    threading.Thread(target=client,args=(conn,companion),daemon=True).start()
  self.thread=threading.Thread(target=accept,args=(self.socket,False),daemon=True);self.thread.start()
  self.companion_thread=threading.Thread(target=accept,args=(self.companion_socket,True),daemon=True);self.companion_thread.start()
 def close(self):
  self.terminal.close()
  self.desktop.close()
  if self.development:self.development.close()
  self.closed=True;self.files.stopping.set()
  if getattr(self,'socket',None):self.socket.close()
  if getattr(self,'companion_socket',None):self.companion_socket.close()
  if getattr(self,'thread',None):self.thread.join(timeout=1)
  if getattr(self,'companion_thread',None):self.companion_thread.join(timeout=1)
  if getattr(self,'companion_path',None):self.companion_path.unlink(missing_ok=True)
  self.socket_path.unlink(missing_ok=True)
