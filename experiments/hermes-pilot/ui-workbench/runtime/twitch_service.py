"""Controller-owned public Twitch reads. Credentials never enter project commands or UI."""
import json
import os
from pathlib import Path
import re
import stat
import tempfile
import threading
import time
from datetime import datetime,timezone
import urllib.error
import urllib.parse
import urllib.request
from .machine import PILOT

class ServiceError(RuntimeError):pass

class NoRedirect(urllib.request.HTTPRedirectHandler):
 def redirect_request(self,*args,**kwargs):raise ServiceError('Unexpected Twitch redirect was refused')

class Twitch:
 def __init__(self,private=None,*,transport=None,clock=time.time):
  self.private=Path(private) if private else PILOT/'private/twitch';self.transport=transport;self.clock=clock;self.lock=threading.Lock()
 def read_private(self,name):
  root=self.private.lstat()
  if not stat.S_ISDIR(root.st_mode) or root.st_uid!=os.getuid() or root.st_mode&0o077:raise PermissionError('Unsafe integration directory')
  fd=os.open(self.private/name,os.O_RDONLY|os.O_NOFOLLOW)
  try:
   s=os.fstat(fd)
   if not stat.S_ISREG(s.st_mode) or s.st_uid!=os.getuid() or s.st_nlink!=1 or s.st_mode&0o077 or s.st_size>65536:raise PermissionError('Unsafe integration configuration')
   with os.fdopen(fd,'r',closefd=False) as stream:return json.load(stream)
  finally:os.close(fd)
 def authorized(self,project):
  if not isinstance(project,str) or not re.fullmatch(r'p_[a-zA-Z0-9_-]{1,70}',project):raise PermissionError('Select an authorized native project')
  try:policy=self.read_private('project-grants.json')
  except FileNotFoundError:raise PermissionError('Twitch is not connected to this project') from None
  if policy.get('version')!=1 or project not in policy.get('projects',[]):raise PermissionError('Twitch is not connected to this project')
 def http(self,method,path,*,params=None,token=None,client=None,form=None):
  if (method,path) not in {('POST','/oauth2/token'),('GET','/helix/search/categories'),('GET','/helix/streams'),('GET','/helix/users'),('GET','/helix/videos'),('GET','/helix/clips')}:
   raise PermissionError('Only registered public discovery endpoints are available')
  host='id.twitch.tv' if path=='/oauth2/token' else 'api.twitch.tv';url='https://'+host+path
  if params:url+='?'+urllib.parse.urlencode(params,doseq=True)
  headers={'Accept':'application/json','User-Agent':'ARGOS-Twitch-Read/1'}
  if token:headers['Authorization']='Bearer '+token
  if client:headers['Client-Id']=client
  data=urllib.parse.urlencode(form).encode() if form else None
  if data:headers['Content-Type']='application/x-www-form-urlencoded'
  if self.transport:return self.transport(method,url,headers,data)
  opener=urllib.request.build_opener(urllib.request.ProxyHandler({}),NoRedirect())
  try:
   with opener.open(urllib.request.Request(url,data=data,headers=headers,method=method),timeout=12) as response:raw=response.read(1048577)
  except urllib.error.HTTPError as error:raise ServiceError('Twitch request failed (HTTP '+str(error.code)+')') from None
  except (urllib.error.URLError,OSError,TimeoutError):raise ServiceError('Twitch connection unavailable') from None
  if len(raw)>1048576:raise ServiceError('Twitch response exceeds its bound')
  try:return json.loads(raw)
  except (ValueError,UnicodeError):raise ServiceError('Invalid Twitch response') from None
 def token(self):
  credentials=self.read_private('credentials.json')
  client=credentials.get('client_id');token=credentials.get('access_token')
  if not isinstance(client,str) or not re.fullmatch('[A-Za-z0-9_-]{8,512}',client):raise ServiceError('Twitch setup is incomplete')
  expires=credentials.get('expires_at',0)
  if not isinstance(expires,(int,float)) or isinstance(expires,bool):raise ServiceError('Invalid Twitch expiry configuration')
  if not isinstance(token,str) or not re.fullmatch('[A-Za-z0-9_-]{8,2048}',token) or expires<self.clock()+90:
   secret=credentials.get('client_secret')
   if not isinstance(secret,str) or not re.fullmatch('[A-Za-z0-9_-]{8,512}',secret):raise ServiceError('Twitch setup is incomplete')
   auth=self.http('POST','/oauth2/token',form={'client_id':client,'client_secret':secret,'grant_type':'client_credentials'})
   token=auth.get('access_token');duration=auth.get('expires_in')
   if not isinstance(token,str) or not re.fullmatch('[A-Za-z0-9_-]{8,2048}',token) or type(duration) is not int or duration<=0:raise ServiceError('Invalid Twitch token response')
   credentials.update(access_token=token,expires_at=int(self.clock())+duration)
   fd,name=tempfile.mkstemp(prefix='.token-',dir=self.private)
   try:
    os.fchmod(fd,0o600)
    with os.fdopen(fd,'w') as output:json.dump(credentials,output);output.flush();os.fsync(output.fileno())
    os.replace(name,self.private/'credentials.json')
   finally:
    if os.path.exists(name):os.unlink(name)
  return client,token
 def request(self,project,args):
  if not isinstance(args,dict) or set(args)-{'integration_action','query','channel','limit','days','clip_id'}:raise ValueError('Invalid Twitch discovery fields')
  operation=args.get('integration_action','status');limit=args.get('limit',20)
  allowed={'status':set(),'discover':{'query','limit'},'channel':{'channel'},'videos':{'channel','limit'},'clips':{'channel','limit','days'},'clip':{'clip_id'}}
  if operation not in allowed or set(args)-({'integration_action'}|allowed[operation]) or type(limit) is not int or not 1<=limit<=50:raise ValueError('Invalid Twitch discovery operation/fields/bound')
  if operation in {'channel','videos','clips'} and (not isinstance(args.get('channel'),str) or not re.fullmatch('[A-Za-z0-9_]{1,25}',args['channel'])):raise ValueError('Use an exact Twitch channel login')
  days=args.get('days',7)
  if type(days) is not int or not 1<=days<=30:raise ValueError('Clip window must be 1–30 days')
  if operation=='clip' and (not isinstance(args.get('clip_id'),str) or not re.fullmatch('[A-Za-z0-9_-]{4,200}',args['clip_id'])):raise ValueError('Use an exact clip ID')
  query=args.get('query','Minecraft')
  if not isinstance(query,str) or not 0<len(query.strip())<=100 or any(ord(c)<32 for c in query):raise ValueError('Use a bounded category name')
  self.authorized(project)
  with self.lock:
   try:client,token=self.token()
   except FileNotFoundError:return {'ok':False,'status':'needs_setup','configured':False}
   result={'ok':True,'provider':'twitch','checked_at':int(self.clock()),'network_scope':'public metadata only','media_acquired':False,'publishing':False}
   if operation=='status':return {**result,'configured':True}
   get=lambda path,params:self.http('GET','/helix/'+path,params=params,client=client,token=token)
   def select(row,fields):return {k:(v[:500] if isinstance(v,str) else v) for k in fields if (v:=row.get(k)) is not None}
   clip_fields=['id','url','embed_url','broadcaster_id','broadcaster_name','creator_name','video_id','game_id','language','title','view_count','created_at','duration','vod_offset','is_featured']
   if operation=='clip':return {**result,'clips':[select(r,clip_fields) for r in get('clips',{'id':args['clip_id']}).get('data',[])[:1]]}
   fields=['id','user_id','user_login','user_name','game_id','game_name','type','title','viewer_count','started_at','language']
   if operation=='discover':
    categories=get('search/categories',{'query':query,'first':100}).get('data',[])
    exact=next((c for c in categories if str(c.get('name','')).casefold()==query.strip().casefold()),None)
    if not exact:return {**result,'category':None,'matches':[select(c,['id','name']) for c in categories[:10]],'streams':[],'needs_category_selection':True}
    streams=get('streams',{'game_id':exact['id'],'first':limit})
    return {**result,'category':select(exact,['id','name']),'streams':[select(r,fields) for r in streams.get('data',[])[:limit]],'has_more':bool(streams.get('pagination',{}).get('cursor')),'coverage':'One bounded page; viewer counts are a timestamped snapshot, not complete coverage'}
   users=get('users',{'login':args['channel'].lower()}).get('data',[])
   if not users:return {**result,'channel':None,'streams':[],'videos':[]}
   user=select(users[0],['id','login','display_name']);result['channel']=user
   if operation=='clips':
    stamp=lambda t:datetime.fromtimestamp(t,timezone.utc).isoformat().replace('+00:00','Z')
    clips=get('clips',{'broadcaster_id':user['id'],'first':limit,'started_at':stamp(self.clock()-days*86400),'ended_at':stamp(self.clock())})
    return {**result,'days':days,'clips':[select(r,clip_fields) for r in clips.get('data',[])[:limit]],'has_more':bool(clips.get('pagination',{}).get('cursor')),'ordering':'Descending views in this bounded date window; not a prediction of virality','coverage':'One bounded public page in the selected date window; additional pages may exist'}
   if operation=='channel':result['streams']=[select(r,fields) for r in get('streams',{'user_id':user['id'],'first':1}).get('data',[])[:1]]
   else:
    videos=get('videos',{'user_id':user['id'],'first':limit,'type':'archive'})
    result.update(videos=[select(v,['id','user_id','user_login','user_name','title','url','created_at','published_at','duration','type']) for v in videos.get('data',[])[:limit]],has_more=bool(videos.get('pagination',{}).get('cursor')))
   return result
