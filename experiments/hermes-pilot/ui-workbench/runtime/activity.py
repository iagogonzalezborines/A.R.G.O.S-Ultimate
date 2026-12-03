"""Bounded presentation projection. Hermes and the Broker remain the only authorities."""
import collections
import threading
import time
import uuid

TERMINAL={'completed','failed','cancelled'}
LABELS={'workspace':'Workspace','projects':'Proyectos','files':'Archivos','apps':'Aplicaciones','desktop':'Control de escritorio','adaptive':'Red adaptativa','media':'Música','storage':'Almacenamiento','development':'Desarrollo de ARGOS','notes':'Notas'}
ACTIONS={'open':'Abriendo','present':'Abriendo visor','artifact':'Leyendo artefacto','preview':'Preparando vista','copy':'Preparando copia','paste':'Copiando','visual':'Organizando','clear':'Despejando','task_create':'Registrando tarea','dispatch':'Solicitando ejecución','lifecycle':'Comprobando decisión','map_action':'Comprobando decisión','research_sources':'Mostrando fuentes','research_result':'Mostrando informe','propose':'Preparando propuesta','confirm':'Aplicando decisión','play':'Preparando reproducción','prepare':'Preparando acción','grant':'Preparando permiso','revoke':'Revocando permiso','append':'Guardando apunte','correct':'Corrigiendo apunte'}
ACTIONS.update(vault_show='Opening project notes',vault_open='Opening Obsidian',vault_save='Saving project notes',vault_append='Saving project notes',open_editor='Opening project editor')

class Activity:
 def __init__(self,publish,projects,visibility=lambda:True,*,capture_delivery=None,deliver=None):
  self.capture_delivery=capture_delivery;self.deliver=deliver;self.publish=publish;self.projects=projects;self.visibility=visibility;self.lock=threading.RLock();self.rows=collections.OrderedDict();self.approvals={};self.targets={};self.stop=threading.Event();self.wake=threading.Event();self.thread=None;self.general=None;self.native_checked=False;self.native_connected=None;self.viewer_ids=set()
 def snapshot(self):
  with self.lock:return {'items':list(self.rows.values())[-64:],'native_checked':self.native_checked,'native_connected':self.native_connected,'presence':self.presentation()}
 def update(self,row):
  with self.lock:
   old=self.rows.get(row['id'],{});value={**old,**row};value.setdefault('started_at',time.time())
   if all(old.get(k)==v for k,v in value.items() if k not in {'updated_at'}):return
   value['updated_at']=time.time();self.rows[value['id']]=value;self.rows.move_to_end(value['id'])
   while len(self.rows)>64:
    removable=next((k for k,v in self.rows.items() if v.get('state') in TERMINAL),next(iter(self.rows)))
    self.rows.pop(removable,None)
  self.publish({'type':'activity.updated','item':value,'presence':self.presentation()})
 def presentation(self):
  # One deterministic read-only visual selection per logical workspace. No work
  # is started here, and elapsed time never becomes a fictional progress value.
  with self.lock:
   running=[r for r in self.rows.values() if r.get('state') in {'running','verifying'} and r.get('kind')!='request']
   def mode(row):
    if row['state']=='verifying':return 'verifying'
    if row.get('kind')=='task':return 'processing' if row.get('capability')=='Adaptive' else 'engineering'
    if row.get('process_kind')=='research' or row.get('tool')=='workspace' and row.get('action') in {'research_sources','research_result'}:return 'research'
    if row.get('process_kind')=='desktop' or row.get('tool')=='desktop':return 'desktop'
    if row.get('tool')=='notes' and row.get('action') in {'append','correct','vault_save','vault_append'}:return 'writing'
    return 'processing'
   priorities={'engineering':100,'research':80,'verifying':70,'writing':60,'desktop':50,'processing':20}
   if running:
    row=min(running,key=lambda r:(-priorities[mode(r)],r['started_at'],r['id']))
    return {'mode':mode(row),'id':row['id'],'source':row.get('source','')}
   waiting=[r for r in self.rows.values() if r.get('state')=='waiting']
   if waiting:
    row=min(waiting,key=lambda r:(r['started_at'],r['id']))
    return {'mode':'waiting','id':row['id'],'source':row.get('source','')}
   return {'mode':'idle','id':None,'source':'No active capability'}
 def consume(self,event):
  typ=event.get('type')
  if typ=='voice.request':
   state={'queued':'queued','running':'running','completed':'completed','failed':'failed','rejected':'failed','interrupted':'cancelled','awaiting_input':'waiting'}.get(event.get('state'),'unknown')
   detail={'queued':'Recibida; pendiente de procesar','running':'Procesando la petición','completed':'Petición atendida','failed':'La petición necesita atención','rejected':'No aceptada: capacidad de entrada ocupada','interrupted':'Respuesta interrumpida; sin repetir acciones','awaiting_input':'Falta concretar el destino'}.get(event.get('state'),'Estado no confirmado')
   if event.get('route')=='native_steer':
    detail={'running':'Incorporada al turno en curso; sin otra conversación en cola','completed':'Respuesta pública entregada' if event.get('public_reply_delivered') else 'Turno nativo finalizado; sin repetir la intervención','awaiting_input':'Entrega al turno sin confirmar; no se repetirá automáticamente'}.get(event.get('state'),detail)
   previous=self.rows.get('request-'+event['id'],{})
   if state=='completed' and previous.get('public_result'):detail=previous.get('detail',detail)
   self.update({'id':'request-'+event['id'],'kind':'request','title':'Petición · '+event.get('channel','voz'),'state':state,'detail':detail,'source':'Conversation input receipt'})
   return
  if typ=='voice.result':
   self.update({'id':'request-'+event['id'],'kind':'request','title':'Respuesta disponible' if event.get('ok') else 'Respuesta interrumpida','state':'completed' if event.get('ok') else 'cancelled','detail':str(event.get('text') or 'Sin repetir acciones')[:240],'public_result':str(event.get('text') or '')[:12000],'source':'native public result; audio suppressed'})
   return
  if typ=='task.result':
   if event.get('artifacts'):
    self.update({'id':'task-'+event['project']+'-'+event['task_id'],'artifact_evidence':event['artifacts'][:4],'detail':'Vista cargada; revisión pendiente' if event.get('loaded') else 'Archivos disponibles; revisión pendiente',**({'panel':event['panel']} if event.get('panel') else {})})
   return
  if typ=='voice.accepted':
   self.general='request-'+event['id'];self.update({'id':self.general,'kind':'request','title':'Petición recibida','state':'queued','detail':'Entrada aceptada por ARGOS','source':'Conversation.accept'})
  elif typ=='voice.model_started' and (event.get('id') or self.general):self.update({'id':'request-'+event['id'] if event.get('id') else self.general,'title':'General','state':'running','detail':'Procesando la petición','source':'native Hermes / Codex App Server'})
  elif typ=='voice.answer' and (event.get('id') or self.general):self.update({'id':'request-'+event['id'] if event.get('id') else self.general,'state':'completed','detail':'Respuesta disponible','evidence':'Conversation public result'})
  elif typ=='voice.interrupted' and self.general:self.update({'id':self.general,'state':'cancelled','detail':'Interrumpido; las tareas nativas conservan su estado','source':'Conversation interruption'})
  elif typ=='voice.state':
   ident='request-'+event['request_id'] if event.get('request_id') else self.general
   if event.get('phase')=='error' and ident and self.rows.get(ident,{}).get('state') in {'running','queued'}:self.update({'id':ident,'state':'failed','detail':str(event.get('error') or 'La petición necesita atención')[:200],'source':'Conversation state'})
   if event.get('voice_ready') or event.get('ready') and event.get('text_only'):self.start_observer()
  elif typ and typ.startswith('process.'):
   ident='process-'+str(event.get('id','work'))[:64];old=self.rows.get(ident,{});phase={'process.completed':'completed','process.failed':'failed','process.cancelled':'cancelled'}.get(typ,'running')
   # A source delivery is not proof that a persistent search is running. Late
   # sources must never reactivate a completed/cancelled native process.
   begun=typ=='process.started' or old.get('process_begun',False) and old.get('state')=='running'
   if typ in {'process.source','process.update'} and not begun:phase=old.get('state') if old.get('state') in TERMINAL else 'completed'
   row={'id':ident,'kind':'process','title':str(event.get('title') or ('Escritorio' if event.get('kind')=='desktop' else 'Investigación'))[:120],'state':phase,'detail':str(event.get('status') or 'Procesando fuentes' if event.get('stage') else event.get('status') or 'En curso')[:200],'source':'existing process lifecycle','process_begun':begun}
   if typ=='process.started':row.update(sources=event.get('selected_sources',0),started_at=time.time())
   elif typ in {'process.source','process.update'} and not begun:row['detail']=old.get('detail') if old.get('state') in {'failed','cancelled'} else 'Fuente entregada' if typ=='process.source' else 'Entrega procesada'
   if event.get('kind') in {'desktop','research'}:row['process_kind']=event['kind']
   elif event.get('id')=='web-research':row['process_kind']='research'
   if event.get('selected_sources') is not None:row['sources']=event['selected_sources']
   if event.get('id'):row['panel']=str(event['id'])[:64]
   self.update(row)
 def viewers(self,windows):
  present=set()
  for row in windows:
   if row.get('kind')!='artifact' or row.get('viewer_state') not in {'loading','ready','failed'}:continue
   ident='viewer-'+row['id'];present.add(ident);state={'loading':'running','ready':'completed','failed':'failed'}[row['viewer_state']]
   self.update({'id':ident,'kind':'artifact','title':str(row.get('title') or 'Artefacto')[:120],'state':state,'panel':row['id'],'detail':{'loading':'Preparando visor','ready':'Visor cargado y confirmado','failed':str(row.get('viewer_error') or 'No se pudo cargar el visor')[:200]}[row['viewer_state']],'source':'trusted isolated viewer acknowledgment'})
  for ident in self.viewer_ids-present:
   if self.rows.get(ident,{}).get('state')=='running':self.update({'id':ident,'state':'cancelled','detail':'Visor cerrado durante la carga'})
  self.viewer_ids=present
 def begin(self,tool,args):
  if not isinstance(tool,str) or tool not in LABELS:return None
  action=args.get('action',args.get('operation',''))
  if not isinstance(action,str):return None
  if action in {'availability','inspect','status','list','map','task','tasks','resolve','catalog','activity','artifact_find','artifact','read','vault_read','clipboard','release_preview'} or tool=='adaptive' and action=='' or action=='visual' and args.get('operation')=='inspect':return None
  proposal=args.get('proposal_id');key=(tool,proposal)
  with self.lock:ident=self.approvals.get(key) if proposal else None
  ident=ident or 'operation-'+uuid.uuid4().hex
  verifying=action in {'lifecycle','map_action'} and args.get('operation')=='verify'
  self.update({'id':ident,'kind':'tool','title':LABELS.get(tool,tool),'state':'verifying' if verifying else 'running','detail':'Verificación en curso' if verifying else ACTIONS.get(action,'Ejecutando capacidad'),'source':'Tool Broker','tool':tool,'action':action})
  return ident
 def finish(self,ident,tool,args,result=None,error=None):
  if ident:
   state='failed' if error else 'completed';detail=(str(error)[:200] if isinstance(error,(ValueError,PermissionError)) else 'La capacidad no pudo completarse') if error else 'Operación confirmada'
   row={'id':ident,'state':state,'detail':detail}
   if isinstance(result,dict):
    status=result.get('status');proposal=result.get('proposal_id') or result.get('id')
    if status in {'needs_approval','awaiting_user_scope','awaiting_user_review'}:
     row.update(state='waiting',detail='Esperando autorización del usuario')
     if proposal:
      with self.lock:self.approvals[(tool,proposal)]=ident
    if status=='cancelled':row.update(state='cancelled',detail='Operación cancelada')
    if status in {'launch_dispatched','panel_requested'} and args.get('action') in {'vault_show','vault_open','open_editor'}:row.update(detail='Open request sent')
    if status=='vault_setup':row.update(detail='Select the ARGOS vault folder in Obsidian')
    if result.get('ok') is False:row.update(state='failed',detail=str(result.get('error') or result.get('message') or 'Resultado no confirmado')[:200])
    loaded=result.get('result',result)
    if isinstance(loaded,dict) and loaded.get('loaded') is True and loaded.get('selected_panel'):row.update(detail='Visor cargado y confirmado',panel=loaded['selected_panel'],artifact=args.get('ref'))
   self.update(row)
  if not error and isinstance(result,dict) and tool in {'projects','adaptive'}:self.observe_result(result)
 def observe_result(self,value,*,capture=True):
  if isinstance(value.get('tasks'),list):
   for task in value['tasks'][:12]:
    if isinstance(task,dict):self.observe_result(task,capture=capture)
  if isinstance(value.get('task'),dict):value=value['task']
  if value.get('project_id') and value.get('id') and value.get('status'):
   project=value['project_id'];task=value['id'];runs=value.get('runs') or [];paths=[]
   for row in (value.get('artifacts') or [])[:8]:
    path=row.get('path') if isinstance(row,dict) else row
    if isinstance(path,str):paths.append(path)
   self.native([{'id':task,'project_id':project,'title':value.get('title','Tarea'),'status':value['status'],'run_id':value.get('current_run_id') or (runs[-1].get('id') if runs else None),'capability':value.get('capability') or 'Engineering','artifacts':paths,'error':value.get('last_failure',''),'admission':value.get('admission'),'presentation_requested':value.get('presentation_requested',False)}])
   if value['status'] in {'running','ready','todo'}:
    with self.lock:
     if (project,task) not in self.targets and len(self.targets)<12:self.targets[(project,task)]=self.capture_delivery() if capture and self.capture_delivery else None
    self.wake.set();self.start_observer()
 def native(self,rows,*,allow_delivery=False):
  for row in rows:
   status=row['status'];state={'todo':'waiting','ready':'waiting','running':'running','review':'waiting','blocked':'waiting','done':'completed','archived':'cancelled'}.get(status,'unknown')
   detail={'todo':'Registrada; todavía no se ha iniciado','ready':'Lista para iniciar; requiere inicio manual','running':'Ejecución nativa activa','review':'Resultado preparado; revisión pendiente','blocked':'Trabajo bloqueado; requiere atención','done':'Finalizado en el registro nativo','archived':'Archivado en el registro nativo'}.get(status,status)
   if row.get('verification_running'):state='verifying';detail='Verificación en curso'
   if row.get('progress') and status=='running':detail=row['progress'][:300]
   if row.get('error'):detail=row['error'][:200]
   if row.get('admission',{} ) and row['admission'].get('state')=='waiting_capacity':state='waiting';detail='Retenida en el registro nativo; Engineering ocupado. El inicio automático no está disponible.'
   self.update({'id':'task-'+row['project_id']+'-'+row['id'],'kind':'task','title':row['title'][:160],'state':state,'detail':detail,'project':row['project_id'],'task_id':row['id'],'run_id':row.get('run_id'),'capability':row.get('capability'),'artifacts':row.get('artifacts',[])[:8],'source':'native Hermes Projects/Kanban','native_status':status,'waiting_reason':'manual_start' if status in {'ready','todo'} else 'review' if status=='review' else 'capacity' if row.get('admission') else 'input' if status=='blocked' else None})
   ref=(row['project_id'],row['id'])
   expecting_model = row.get('presentation_requested') and row.get('capability') in {'cad.parametric','design.blender'}
   if allow_delivery and ref in self.targets and status in {'review','done'} and (row.get('artifacts') or expecting_model) and self.deliver:
    try:
     outcome=self.deliver(row,self.targets.get(ref))
     if outcome.get('loaded'):self.update({'id':'task-'+row['project_id']+'-'+row['id'],'detail':'Visor confirmado; revisión nativa pendiente' if status=='review' else 'Resultado verificado disponible','panel':outcome.get('panel')})
     elif outcome.get('error'):
      self.update({'id':'task-'+row['project_id']+'-'+row['id'],'detail':str(outcome['error'])[:200]})
    except Exception:self.update({'id':'task-'+row['project_id']+'-'+row['id'],'detail':'Resultado guardado; la presentación necesita atención'})
   if status in {'review','blocked','done','archived'} and (allow_delivery or status in {'blocked','archived'}):
    with self.lock:self.targets.pop(ref,None)
 def start_observer(self):
  if not self.projects.enabled or self.stop.is_set():return
  with self.lock:
   if self.thread:return
   self.thread=threading.Thread(target=self.observe,name='argos-native-activity-projection',daemon=True);self.thread.start()
 def observe(self):
  # One discovery after conversation readiness. No inference, dispatch, owner,
  # scheduler or persistent activity database is created by this observer.
  if self.stop.wait(3):return
  try:
   current=self.projects.native({'action':'activity'})
   for row in current.get('tasks',current.get('active',[])):self.observe_result(row,capture=False)
   self.native_checked=True;self.native_connected=True
  except Exception:self.native_checked=True;self.native_connected=False
  self.publish({'type':'activity.snapshot',**self.snapshot()})
  while not self.stop.is_set():
   with self.lock:targets=[{'project':p,'task_id':t} for p,t in self.targets]
   if not targets:self.wake.wait(10);self.wake.clear();continue
   try:
    result=self.projects.native({'action':'activity_snapshot','targets':targets});self.native_connected=True;self.native(result['tasks'],allow_delivery=True)
   except Exception:
    self.native_connected=False
    for target in targets:self.update({'id':'task-'+target['project']+'-'+target['task_id'],'state':'unknown','detail':'Conexión con el registro nativo no disponible; sin repetir efectos','source':'native connection failure'})
   self.stop.wait(2.5 if self.visibility() else 8)
 def close(self):self.stop.set();self.wake.set()
