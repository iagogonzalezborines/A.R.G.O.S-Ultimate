"""Reusable application-scoped consent metadata, owned by the existing Desktop policy."""
import hashlib,json,os,re,secrets,time
from pathlib import Path
NAV_ROLES={'page tab','link','menu item','list item'}
CONSEQUENTIAL=re.compile(r'(?i)send|submit|publish|delete|remove|install|purchase|pay|password|security|logout|log out|enviar|publicar|borrar|eliminar|comprar|pagar|contrase|seguridad')
class Grants:
 def __init__(self,desktop):
  self.desktop=desktop;self.file=Path(desktop.config.get('state','/nonexistent'))/'permissions.json';self.values={};self.hashes={}
  try:
   if self.file.is_symlink() or self.file.stat().st_mode&0o077:raise ValueError('Unsafe permissions file')
   data=json.loads(self.file.read_text())
   if data.get('version')==1:self.values={g['id']:g for g in data['grants'] if g.get('persistent')}
  except (OSError,ValueError,KeyError):pass
 def identity(self,w):
  uid,exe,_=self.desktop.identity(w['pid'])
  stat=Path(exe).stat();cache=(exe,stat.st_dev,stat.st_ino,stat.st_size,stat.st_mtime_ns)
  if cache not in self.hashes:
   if len(self.hashes)>=16:self.hashes.clear()
   self.hashes[cache]=hashlib.sha256(Path(exe).read_bytes()).hexdigest()
  argv=(Path('/proc')/str(w['pid'])/'cmdline').read_bytes()
  return self.desktop.hash([uid,exe,self.hashes[cache],hashlib.sha256(argv).hexdigest(),w['compositor']['class']])
 def save(self):
  self.file.parent.mkdir(parents=True,exist_ok=True,mode=0o700);temp=self.file.with_suffix('.tmp');temp.write_text(json.dumps({'version':1,'grants':[g for g in self.values.values() if g['persistent']]}));temp.chmod(0o600);temp.replace(self.file)
 def public(self):return [{k:g[k] for k in ('id','application','selectors','persistent','context_title')} for g in self.values.values() if not g.get('revoked')]
 def find(self,w):
  if not any(not g.get('revoked') and g.get('application')==w.get('app') for g in self.values.values()):return None
  identity=self.identity(w)
  return next((g for g in self.values.values() if not g.get('revoked') and g['identity']==identity and (g['persistent'] or time.time()-g['used']<900)),None)
 def issue(self,w,selectors=(),persistent=False):
  # Selectors come only from the fresh observed tree and a concrete user review.
  if len(selectors)>20:raise ValueError('Too many permitted controls')
  for s in selectors:
   if s['operation']=='click' and (s['role'] not in NAV_ROLES or CONSEQUENTIAL.search(s['name'])):raise PermissionError('Consequential or unsupported clicks require individual confirmation')
   if s['operation'] not in {'replace_text','click'}:raise PermissionError('Unsupported standing operation')
  context=w['compositor'].get('title') or w.get('title','');identity=self.identity(w)
  old=next((g for g in self.values.values() if not g.get('revoked') and g['identity']==identity and g['persistent']==persistent and g['context_title']==context),None)
  selectors=list({json.dumps(s,sort_keys=True):s for s in [*(old['selectors'] if old else []),*selectors]}.values())
  if len(selectors)>20:raise ValueError('Permission selector limit reached')
  if not old and len(self.values)>=100:raise ValueError('Revoke unused permissions first')
  ident=old['id'] if old else secrets.token_hex(12)
  g={'id':ident,'identity':self.identity(w),'application':w['app'],'selectors':list(selectors),'persistent':persistent,'used':time.time(),'context_title':w['compositor'].get('title') or w.get('title','')}
  self.values[ident]=g;self.save();return g
 def allows(self,scope,row,operation):
  if not self.values:return None
  identity=self.identity(scope);view=next(iter(scope.get('views',{}).values()),{})
  if len([e for e in view.get('elements',[]) if e['role']==row['role'] and e['name']==row['name']])!=1:return None
  current=self.desktop.access.validate_window(scope)
  for g in self.values.values():
   if g.get('revoked') or g['identity']!=identity or not g['persistent'] and time.time()-g['used']>=900:continue
   if operation=='replace_text' and current.get('title',scope.get('title',''))!=g['context_title']:continue
   if not any(s=={'role':row['role'],'name':row['name'],'operation':operation} for s in g['selectors']):continue
   if operation=='click' and (row['role'] not in NAV_ROLES or CONSEQUENTIAL.search(row['name'])):continue
   g['used']=time.time();return g['id']
  return None
 def revoke(self,ident):
  if ident not in self.values:raise ValueError('Permission not found')
  self.values[ident]['revoked']=True;self.save()
  for job in self.desktop.jobs.values():
   if job.get('standing_grant')==ident:job['cancel'].set()
  for scope in self.desktop.scopes.values():
   if scope.get('grant_id')==ident:scope['snapshot']=None;scope['released']=True
  return {'ok':True,'revoked':ident}
