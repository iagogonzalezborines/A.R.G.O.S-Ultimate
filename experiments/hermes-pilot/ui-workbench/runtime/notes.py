"""One trusted document operation; Hermes metadata owns note persistence."""
import fcntl,hashlib,json,re,subprocess,threading,uuid
from .machine import PILOT
from .project_notes import ProjectNotes
from pilot import environment

OBSIDIAN_TAB = 'obsidian-vault'

class Notes:
 def __init__(self,publish,projects,*,pilot=PILOT):
  self.publish=publish;self.projects=projects;self.lock=threading.RLock();self.turn=uuid.uuid4().hex
  self.pilot=pilot;self.vault=ProjectNotes(pilot/'private'/'ARGOS Vault')
 def project_request(self,args,*,user=False):
  opening=args['action'] in {'vault_show','vault_open'}
  query=args.get('project')
  project=None
  if 'project' in args or not opening:
   if not isinstance(query,str) or not query.strip():raise ValueError('Choose a project by name or ID')
   project=self.projects.request({'action':'resolve','project':query})
   if not project.get('id') or project.get('state')!='ready':raise PermissionError('Choose one available project')
  panel='project:'+project['id'] if project else 'vault'
  if opening:
   if set(args)-{'action','project','note'}:raise ValueError('Invalid project notebook request')
   if 'note' in args and project is None:raise ValueError('Choose a project to open a specific note')
   note=args.get('note')
   if 'note' in args:self.vault.location(project,note)
   selection=panel+('\n'+note if note is not None else '')
   self.publish({'type':'presentation','actor':'user' if user else 'argos','intent':{'type':'window.open','id':OBSIDIAN_TAB,'kind':'notes','title':'Obsidian','text':selection}})
   return {'status':'panel_requested','panel':OBSIDIAN_TAB,**({'project':project['id']} if project else {}),**({'note':note} if note is not None else {})}
  with self.lock,(self.pilot/'private/notes.lock').open('a') as lease:
   fcntl.flock(lease,fcntl.LOCK_EX)
   result=self.vault.request(project,args)
  if args['action'] in {'vault_save','vault_append'}:
   self.publish({'type':'notes.changed','id':panel})
  return result
 def request(self,args,*,user=False):
  action=args.get('action')
  if isinstance(action,str) and action.startswith('vault_'):return self.project_request(args,user=user)
  if action=='start' and args.get('project'):self.projects.request({'action':'resolve','project':args['project']})
  values={**args}
  if action in {'show','read','append','correct'} and isinstance(values.get('id'),str):
   panel=re.fullmatch(r'notes-([0-9a-f]{24})',values['id'])
   if panel:values['id']=panel[1]
  if action in {'learn','recall'} and args.get('project'):
   project=self.projects.request({'action':'resolve','project':args['project']})
   if not project.get('id'):raise ValueError('Elige un proyecto concreto para esta enseñanza.')
   values['project']=project['id']
  if action=='show':values['action']='read'
  if action in {'start','append','correct','learn'}:values.setdefault('request_id',hashlib.sha256(json.dumps([self.turn,values],sort_keys=True).encode()).hexdigest())
  with self.lock,(self.pilot/'private/notes.lock').open('a') as lease:
   fcntl.flock(lease,fcntl.LOCK_EX)
   r=subprocess.run([str(self.pilot/'env/bin/python'),str(self.pilot/'checks/notes_native.py')],env=environment(),input=json.dumps(values),text=True,capture_output=True,timeout=8)
   result=json.loads(r.stdout)
  if not result.get('ok'):raise ValueError(result.get('error','Notes unavailable'))
  value=result['result']
  if action in {'start','append','correct','learn','show'}:
   self.publish({'type':'notes.changed','id':value['id']})
   self.publish({'type':'presentation','actor':'argos','intent':{'type':'window.open','id':'notes-'+value['id'],'kind':'notes','title':value.get('title','Notas'),'text':value['id']}})
  return value
