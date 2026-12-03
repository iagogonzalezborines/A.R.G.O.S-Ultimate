const call=arguments_=>window.argosDesktop.capability({tool:'desktop',arguments:arguments_});
export async function renderDesktopControl(w,{make,manager}){
 const pad=make('div','panel-pad'),bar=make('div','file-actions'),status=make('p','file-status'),list=make('div'),detail=make('div');w.body.append(pad);pad.append(bar,status,list,detail);
 let disposed=false,busy=false,watchJobs=false,selection=null,timer=null,activeBefore=false;
 const button=(label,fn)=>{const b=make('button','file-button',label);b.onclick=async()=>{b.disabled=true;try{await fn()}catch(e){status.textContent=e.message.includes('Application closed')?'La aplicación se ha cerrado o ha cambiado. Actualiza las ventanas.':e.message}finally{b.disabled=false}};return b};
 const stop=button('Detener acciones',async()=>{await call({action:'stop'});status.textContent='Detención solicitada. Puede haber cambios parciales.'});
 stop.hidden=true;bar.append(button('Actualizar ventanas',load),stop);
 pad.append(make('p','file-status','Segundo plano: accesibilidad, sin teclado ni ratón global. Cada ventana necesita permiso de lectura. Modificar texto o activar controles abre una revisión. El control físico en primer plano no está disponible.'));
 async function saved(project,task_id,session_id){
  const ctx=await call({action:'artifacts',project,task_id});if(disposed)return;detail.replaceChildren();list.hidden=true;selection={project,task_id,session_id};
  detail.append(make('h3','',ctx.project.name+' · '+ctx.task.title),make('p','file-status','Archivos guardados en espacios privados. Revisa el contenido antes de entregar al proyecto. Cerrar el panel conserva el trabajo.'));
  for(const session of ctx.sessions){const row=make('div','desktop-control-row');row.append(make('strong','',session.profile+' · '+session.session_id.slice(0,8)),button('Abrir archivos guardados',()=>saved(project,task_id,session.session_id)),button('Reabrir aplicación',async()=>{await call({action:'project_open',project,task_id,session_id:session.session_id,application:session.profile});status.textContent='Revisa la reapertura del espacio conservado.'}));detail.append(row)}
  if(session_id){const result=await call({action:'artifacts',project,task_id,session_id});
   for(const artifact of result.artifacts){const row=make('div','desktop-control-row');row.append(make('strong','',artifact.path),make('p','file-status',artifact.blocked?artifact.reason:artifact.bytes+' bytes · '+(artifact.changed?'Nuevo o modificado':'Sin cambios desde apertura')));
    if(!artifact.blocked){const preview=make('details');preview.append(make('summary','','Inspeccionar contenido'),make('pre','',artifact.text||'(vacío)'));row.append(preview);const destination=make('input','desktop-field');destination.setAttribute('aria-label','Destino de '+artifact.path);const session=ctx.sessions.find(s=>s.session_id===session_id);destination.value=ctx.exports.find(r=>r.session_id===session_id&&r.path===artifact.path)?.destination||session.output_directory+'/'+artifact.path.split('/').at(-1);row.append(destination,button('Revisar entrega',async()=>{const result=await call({action:'export',project,task_id,session_id,path:artifact.path,sha256:artifact.sha256,destination:destination.value});status.textContent=result.status==='already_exported'?'Este contenido ya está entregado; no se ha repetido la escritura.':'Revisa el contenido y destino en el panel de cambio.'}))}detail.append(row)
   }
   if(!result.artifacts.length)detail.append(make('p','file-status','Todavía no hay documentos guardados. El texto sin guardar permanece en la aplicación.'));
  }
  for(const receipt of ctx.exports)detail.append(make('p','file-status','Entregado: '+receipt.destination+' · '+receipt.sha256.slice(0,12)));
  manager.changed();
 }
 async function show(data){if(disposed)return;selection=data;list.hidden=true;detail.replaceChildren();status.textContent='Ventana autorizada · '+data.application;
  detail.append(button('Observar de nuevo',async()=>show(await call({action:'observe',scope:data.scope}))),button('Retirar acceso',async()=>{await call({action:'release',scope:data.scope});selection=null;detail.replaceChildren();await load()}));
  if(data.project&&data.task_id)detail.append(button('Archivos guardados y entrega',()=>saved(data.project,data.task_id,data.session_id)));
  if(data.application==='isolated-visual'){
   const image=make('img','desktop-visual-image');image.alt='Captura de la aplicación en la sesión aislada';image.src=data.data_url;image.style.cssText='width:100%;height:auto;display:block;border:1px solid #24465c;margin:12px 0;cursor:crosshair';
   const hint=make('p','file-status','Sesión aislada · clic en la captura para actuar. Observa antes de continuar; tus aplicaciones habituales no reciben entrada.');
   const text=make('textarea','desktop-field');text.maxLength=4096;text.setAttribute('aria-label','Texto para la sesión aislada');
   async function act(actions){status.textContent='Actuando dentro de la sesión aislada…';let job=await call({action:'visual_act',scope:data.scope,snapshot:data.snapshot,actions});while(job.state==='running'){await new Promise(r=>setTimeout(r,150));job=await call({action:'status',job:job.id})}if(job.state!=='completed')throw Error(job.error||'Operación detenida');if(!disposed)await show(await call({action:'observe',scope:data.scope}))}
   image.onclick=async event=>{image.style.pointerEvents='none';try{const r=image.getBoundingClientRect();await act([{type:'click',x:Math.max(1,Math.min(data.width-1,Math.floor((event.clientX-r.left)*data.width/r.width))),y:Math.max(1,Math.min(data.height-1,Math.floor((event.clientY-r.top)*data.height/r.height)))}])}catch(e){status.textContent=e.message}finally{image.style.pointerEvents='auto'}};
   detail.append(hint,image,text,button('Escribir en el campo enfocado',()=>act([{type:'text',text:text.value}])),button('Tab',()=>act([{type:'keys',keys:['Tab']}])),button('Enter',()=>act([{type:'keys',keys:['Return']}])),button('Escape',()=>act([{type:'keys',keys:['Escape']}])),make('p','file-status',data.project?'Scroll y arrastre mediante ARGOS. Retirar acceso cierra la aplicación; conserva los archivos guardados de la tarea.':'Scroll y arrastre mediante ARGOS. Retirar acceso destruye la sesión y sus copias temporales.'));
  }
  async function effect(arguments_){let result=await call(arguments_);if(result.status==='needs_approval'){status.textContent='Revisa el efecto en el panel de autorización.';return}while(result.state==='running'){status.textContent='Actualizando el borrador…';await new Promise(r=>setTimeout(r,150));result=await call({action:'status',job:result.id})}if(result.state!=='completed')throw Error(result.error||'Efecto no confirmado');await show(result.result)}
  for(const e of data.elements||[]){const row=make('div','desktop-control-row');row.append(make('strong','',e.name||e.role),make('small','file-status',e.role));
   if(e.text)row.append(make('pre','',e.text));
   if(e.actions.includes('replace_text')){const text=make('textarea','desktop-field');text.value=e.text||'';text.maxLength=4096;text.setAttribute('aria-label','Texto de '+(e.name||e.role));const remember=make('input');remember.type='checkbox';remember.setAttribute('aria-label','Recordar permiso de '+(e.name||e.role));const label=make('label','','Recordar este permiso ');label.append(remember);row.append(label);row.append(button('Permitir este borrador',async()=>{await call({action:'grant',scope:data.scope,snapshot:data.snapshot,controls:[{ref:e.ref,operation:'replace_text'}],persistent:remember.checked});status.textContent='Revisa una vez el permiso reutilizable; no permite enviar.'}));row.append(text,button('Revisar texto',async()=>{await effect({action:'prepare',scope:data.scope,snapshot:data.snapshot,operation:'replace_text',ref:e.ref,text:text.value})}))}
   if(e.actions.includes('click')&&data.mutation_requires_review)row.append(button('Revisar activación',async()=>{await effect({action:'prepare',scope:data.scope,snapshot:data.snapshot,operation:'click',ref:e.ref})}));
   detail.append(row)
  }manager.changed();
 }
 async function load(){const availability=await call({action:'availability'});watchJobs=!!availability.enabled;stop.hidden=!watchJobs;
  const canPlace=availability.compositor??watchJobs;
  if(!watchJobs&&!canPlace){status.textContent='Control de escritorio no disponible.';return}
  const result=canPlace&&!availability.active_job?await call({action:'discover'}):{windows:[]};activeBefore=!!availability.active_job;
  if(disposed)return;list.replaceChildren();list.hidden=false;
  status.textContent=availability.active_job?'Trabajo en curso. Puedes detenerlo o volver a observar cuando termine.':result.windows.length?'Selecciona qué hacer con una ventana.':canPlace?'No hay ventanas disponibles.':'No hay conexión con el compositor del escritorio.';
  if(availability.isolated_visual&&!availability.active_job){const discovered=await call({action:'applications'});for(const app of discovered.applications){const row=make('div','file-actions');row.append(make('span','',app.name||app.id));if(!app.enabled&&app.revision)row.append(button('Revisar habilitación',async()=>{await call({action:'enable_application',application:app.id});status.textContent='Revisa el perfil y la prueba de arranque.'}));else row.append(make('small','file-status',app.enabled?'Disponible para proyectos':app.reason));list.append(row)}}
  if(availability.isolated_visual)list.append(button('Abrir lienzo visual aislado',async()=>{await call({action:'visual_open',application:'pad'});status.textContent='Autoriza la sesión desechable en el panel de revisión.'}));
  for(const grant of availability.permissions||[]){const row=make('div','desktop-control-row');row.append(make('strong','',grant.application+' · '+(grant.persistent?'persistente':'sesión')),make('p','file-status','Lectura'+(grant.selectors.length?' · '+grant.selectors.map(s=>s.name+' ('+(s.operation==='replace_text'?'borrador':'navegación')+')').join(', '):'')),button('Revocar permiso · '+grant.application,async()=>{await call({action:'revoke',permission:grant.id});await load()}));list.append(row)}
  for(const entry of result.windows){const row=make('div','desktop-control-row');
   const outputs=result.hyprland?.outputs||[], current=outputs.find(output=>output.id===entry.monitor);
   row.append(make('strong','',entry.app),make('span','',entry.title),make('small','file-status',`Monitor ${current?.ordinal??entry.monitor} · workspace ${entry.workspace?.id??'?'}`));
   if(entry.focusable){
    const actions=make('div','file-actions');
    actions.append(button('Traer al frente',async()=>{
     const focus=await call({action:'focus',candidate:entry.candidate});
     status.textContent=focus.focus_confirmed?'Ventana enfocada.':'No se pudo confirmar el foco.';
    }));
    if(outputs.length>1){
     const display=make('select','desktop-field');display.setAttribute('aria-label','Monitor de destino para '+entry.app);
     for(const output of outputs){const option=make('option','',`Monitor ${output.ordinal} · ${output.name}`);option.value=output.name;display.append(option)}
     if(current)display.value=current.name;
     actions.append(display,button('Mover a la pantalla',async()=>{
      const result=await call({action:'move_window',candidate:entry.candidate,display:display.value});
      if(result.window_verified)await load();
      status.textContent=result.window_verified?'Ventana movida.':'No se pudo confirmar el cambio de pantalla.';
     }));
    }
    if(entry.window_mode){
     const modes={normal:'Restaurar',maximized:'Maximizar',fullscreen:'Pantalla completa'};
     for(const [mode,label] of Object.entries(modes))if(mode!==entry.window_mode)actions.append(button(label,async()=>{
      const result=await call({action:'fullscreen_window',candidate:entry.candidate,mode});
      if(result.window_verified)await load();
      status.textContent=result.window_verified?'Modo de ventana actualizado.':'No se pudo confirmar el modo de ventana.';
     }));
    }
    row.append(actions);
   }
   if(entry.accessible!==false)row.append(button(entry.authorized?'Reutilizar permiso':'Autorizar lectura',async()=>show(await call({action:'select',candidate:entry.candidate}))));else row.append(make('p','file-status',entry.reason));list.append(row)}
  const selectedProject=window.ARGOSWorkspace?.snapshot().find(w=>w.kind==='project'&&w.project&&w.task_id);if(selectedProject)list.append(button('Archivos de la tarea seleccionada',()=>saved(selectedProject.project,selectedProject.task_id)));
  for(const scope of availability.scopes||[]){const row=make('div','file-actions');const reopen=button('Reabrir acceso · '+(scope.title||scope.application),async()=>show(await call({action:'observe',scope:scope.scope})));reopen.disabled=scope.expired||!!availability.active_job;if(scope.project)row.append(button('Archivos guardados · '+scope.title,()=>saved(scope.project,scope.task_id,scope.session_id)));row.append(reopen,button(scope.expired?'Cerrar acceso caducado':'Cerrar acceso (conserva permiso)',async()=>{await call({action:'release',scope:scope.scope});await load()}));list.append(row)}
 }
 async function poll(){if(disposed)return;try{if(!busy&&!w.minimized){busy=true;const job=await call({action:'status'});if(activeBefore&&job.state==='idle'&&!selection){activeBefore=false;await load()}if(job.state==='running')status.textContent='Trabajando en segundo plano · '+(job.completed_steps||0)+' acciones entregadas'}}catch(e){status.textContent='Sin conexión: '+e.message}finally{busy=false;if(!disposed)timer=setTimeout(poll,1000)}}
 w.dispose=()=>{disposed=true;clearTimeout(timer)};
 try{await load();if(w.spec.text){const context=JSON.parse(w.spec.text);if(context.project&&context.task_id&&watchJobs)await saved(context.project,context.task_id,context.session_id)}if(watchJobs)poll()}catch(e){status.textContent=e.message.includes('Application closed')?'La aplicación se ha cerrado o ha cambiado. Actualiza las ventanas.':e.message}
}
