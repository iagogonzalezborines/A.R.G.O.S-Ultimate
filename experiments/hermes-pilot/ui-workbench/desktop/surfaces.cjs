// Presentation state only. Projects owns artifacts; no execution, conversation or approvals here.
const {BrowserWindow,ipcMain,screen,Tray,Menu,nativeImage,globalShortcut,app}=require('electron');
const fs=require('node:fs'),path=require('node:path'),crypto=require('node:crypto');
const {Displays}=require('./displays.cjs');
class Surfaces {
 constructor({main,root,origin,request,report,send,panels}){Object.assign(this,{main,root,origin,request,report,send,panels});panels.surfaces=this;this.displays=new Displays(screen);this.items=new Map();this.hidden=false;this.rows=[];this.queue=Promise.resolve();this.file=path.join(root,'state/surfaces.json');this.stopping=false;
  ipcMain.handle('surface:state',e=>this.stateFor(this.sender(e)));
  ipcMain.handle('surface:artifact',async e=>{const s=this.sender(e);if(!s.ref)return null;return this.artifact(s.ref)});
  ipcMain.handle('surface:action',(e,a)=>{const s=this.sender(e);if(!a||Object.keys(a).some(k=>!['operation','display','enabled'].includes(k))||!['move','return','close','fullscreen'].includes(a.operation))throw Error('Acción no admitida');return this.run({...a,id:s.id})});
  for(const name of ['display-added','display-removed','display-metrics-changed'])screen.on(name,()=>{clearTimeout(this.changedTimer);this.changedTimer=setTimeout(()=>this.run({operation:'refresh'}).catch(()=>{}),250)});
  // Relaunch is always a recovery path, even without a tray host or shortcut support.
  try{this.tray=new Tray(nativeImage.createFromPath(path.join(root,'dist/assets/argos.svg')));this.tray.setToolTip('ARGOS · Mostrar workspace');this.tray.setContextMenu(Menu.buildFromTemplate([{label:'Mostrar ARGOS',click:()=>this.run({operation:'show'})},{label:'Ocultar workspace',click:()=>this.run({operation:'hide'})},{type:'separator'},{label:'Salir de ARGOS',click:()=>app.quit()}]));this.tray.on('click',()=>this.run({operation:'show'}))}catch{}
  try{this.shortcut=globalShortcut.register('CommandOrControl+Alt+A',()=>this.run({operation:this.hidden?'show':'hide'}))}catch{this.shortcut=false}
  app.on('before-quit',()=>{this.stopping=true;clearTimeout(this.changedTimer);this.save();this.tray?.destroy();globalShortcut.unregister('CommandOrControl+Alt+A')});
 }
 sender(e){const s=[...this.items.values()].find(s=>s.win.webContents===e.sender);if(!s||e.senderFrame!==s.win.webContents.mainFrame||e.senderFrame.url!==this.origin+'/surface.html')throw Error('Untrusted surface');return s}
 async artifact(ref){if(ref&&Object.keys(ref).join(',')==='file'&&typeof ref.file==='string'&&ref.file.length<=2048)return this.request('/api/capability',{tool:'files',arguments:{action:'preview',path:ref.file,metadata_only:true}});if(!ref||Object.keys(ref).sort().join(',')!=='path,project,task_id'||!Object.values(ref).every(v=>typeof v==='string')||!ref.path||ref.path.length>2048||!/^[-\w]{1,80}$/.test(ref.project)||!/^[-\w]{1,80}$/.test(ref.task_id))throw Error('Referencia de artefacto inválida');return this.request('/api/capability',{tool:'projects',arguments:{action:'artifact',...ref,metadata_only:true}})}
 stateFor(s){return {visible:s.win.isVisible()&&!s.win.isMinimized(),id:s.id,ref:s.ref,display:s.display,fullscreen:s.win.isFullScreen(),error:s.error||'',displays:this.rows,title:s.ref?.path||'Superficie disponible'}}
 snapshot(){const audio=this.panels.clients.get('main')?.feedbackAudio;return {...(audio?{feedback_audio:{...audio,chromium_muted:this.main.webContents.isAudioMuted(),process_muted:app.commandLine.hasSwitch('mute-audio')}}:{}),main:{id:'main',fullscreen:this.main.isFullScreen(),display:this.mainDisplay||null,workspace:this.mainWorkspace||null},hidden:this.hidden,main_visible:this.main.isVisible(),backend:this.displays.backend,recovery:{launcher:true,tray_created:!!this.tray,shortcut:this.shortcut?'Ctrl+Alt+A':null},compositor_workspaces:this.displays.workspaces||[],displays:this.rows.map(({native,...r})=>r),panels:this.panels.global(),surfaces:[...this.items.values()].map(s=>({id:s.id,mode:s.mode||'artifact',ref:s.ref,fullscreen:s.win.isFullScreen(),compositor_workspace:s.actual_workspace||s.workspace||null,display:s.display,preferred_display:s.preferred,error:s.error||'',visible:s.win.isVisible(),placement_verified:!s.error&&!s.pending_display}))}}
 save(){if(this.restoring)return;const value={version:1,panels:this.panels.global(),surfaces:[...this.items.values()].map(s=>({id:s.id,mode:s.mode||'artifact',ref:s.ref,fullscreen:s.win.isFullScreen(),compositor_workspace:s.workspace||null,display:s.preferred||s.display}))};fs.mkdirSync(path.dirname(this.file),{recursive:true});fs.writeFileSync(this.file+'.tmp',JSON.stringify(value),{mode:0o600});fs.renameSync(this.file+'.tmp',this.file)}
 async initialize(){const epoch=this.panels.epoch;this.restoring=true;try{await this.refresh();let saved;try{if(fs.statSync(this.file).size<64000)saved=JSON.parse(fs.readFileSync(this.file,'utf8'))}catch{}if(saved?.version===1&&Array.isArray(saved.surfaces))for(const row of saved.surfaces.slice(0,8)){if(this.stopping||this.panels.epoch!==epoch)break;try{if(row.ref&&row.mode!=='workspace'){await this.panels.openArtifact(row.ref,row.display)}else{const s=await this.create(null,row.display,row.id,'workspace',this.displays.workspaces?.some(w=>w.id===row.compositor_workspace)?row.compositor_workspace:undefined);s.restored=true}}catch{}}}finally{this.restoring=false;if(!this.stopping){this.save();await this.publish()}}}
 async publish(){for(const s of this.items.values())if(!s.win.isDestroyed())s.win.webContents.send('surface:changed',this.stateFor(s));await this.report(this.snapshot())}
 async refresh(){
  this.rows=await this.displays.list();if(!this.rows.length)throw Error('No hay pantallas disponibles');
  try{const current=await this.displays.own(this.main);this.mainDisplay=this.rows.find(r=>this.displays.backend==='hyprland'?r.native===current.monitor:r.name===current.output)?.key;this.mainWorkspace=current.workspace?.id||null}catch{}
  this.main.setMinimumSize(Math.max(100,Math.min(850,...this.rows.map(r=>r.bounds.width))),Math.max(100,Math.min(620,...this.rows.map(r=>r.bounds.height))));
  for(const s of this.items.values()){
   try{const observed=await this.displays.own(s.win),row=this.rows.find(r=>this.displays.backend==='hyprland'?r.native===observed.monitor:r.name===observed.output);if(row){s.display=row.key;s.actual_workspace=observed.workspace?.id||null}}catch{}
   const pin=s.workspace&&this.displays.workspaces?.find(w=>w.id===s.workspace);if(s.workspace&&!pin)delete s.workspace;
   const current=this.rows.find(r=>r.key===s.display),preferred=this.rows.find(r=>r.key===s.preferred);
   if(!current||s.pending_display||s.recovering&&preferred){const target=(preferred||current||this.rows.find(r=>r.primary)||this.rows[0]).key;if(!s.win.isVisible()){s.pending_display=target;continue}if(!preferred){delete s.workspace;s.recovering=true}else s.recovering=false;try{await this.move(s,target,false)}catch(e){s.error=e.message}}
  }
 }
 async create(ref,display,id,mode='artifact',workspace){if(this.stopping)throw Error('Workspace cerrándose');if(this.items.size>=8)throw Error('Cierra una superficie antes de abrir otra (máximo ocho)');if(ref&&(!/^[\w-]{1,80}$/.test(ref.project)||!/^[\w-]{1,80}$/.test(ref.task_id)||typeof ref.path!=='string'||ref.path.length>2048||Object.keys(ref).some(k=>!['project','task_id','path'].includes(k))))throw Error('Referencia de artefacto inválida');
  id=/^[a-f0-9]{16}$/.test(id||'')&&!this.items.has(id)?id:crypto.randomBytes(8).toString('hex');const target=this.rows.find(r=>r.key===display)||this.rows.find(r=>r.primary)||this.rows[0];
  const w=new BrowserWindow({width:Math.min(1000,target.bounds.width),height:Math.min(740,target.bounds.height),minWidth:320,minHeight:240,title:'ARGOS Surface '+id,show:false,backgroundColor:'#030b15',webPreferences:{preload:path.join(__dirname,mode==='workspace'?'preload.cjs':'surface-preload.cjs'),contextIsolation:true,nodeIntegration:false,sandbox:true,webSecurity:true,backgroundThrottling:true}});
  w.on('page-title-updated',e=>e.preventDefault());w.webContents.setWindowOpenHandler(()=>({action:'deny'}));w.webContents.on('will-navigate',e=>e.preventDefault());w.webContents.on('will-frame-navigate',e=>{if(!e.isMainFrame&&e.frame?.url?.startsWith(this.origin+'/project-preview/'))e.preventDefault()});
  const s={id,mode,workspace,win:w,ref:ref||null,display:target.key,preferred:display||target.key};this.items.set(id,s);if(mode==='workspace')this.panels.register(id,w);else for(const name of ['show','hide','minimize','restore'])w.on(name,()=>{if(!w.isDestroyed())w.webContents.send('surface:changed',this.stateFor(s))});w.on('close',()=>{if(mode==='workspace'&&!this.stopping)this.panels.unregister(id).catch(()=>{})});w.on('closed',()=>{this.items.delete(id);if(!this.stopping){this.save();this.publish().catch(()=>{})}});
  await w.loadURL(this.origin+(mode==='workspace'?'/?surface='+id:'/surface.html'));if(!this.hidden){w.showInactive();try{await this.move(s,target.key,false)}catch(e){s.error=e.message}}else s.pending_display=target.key;this.save();return s;
 }
 target(display,workspace){if(workspace!==undefined){if(this.displays.backend!=='hyprland')throw Error('Compositor workspace targeting is supported only in Hyprland');const w=this.displays.workspaces.find(w=>w.id===workspace);if(!w)throw Error('Use an observed compositor workspace');const d=this.rows.find(d=>d.name===w.monitor);if(!d||display&&display!==d.key)throw Error('Workspace and monitor do not match');return {...d,workspace}}const d=this.rows.find(d=>d.key===display);if(!d)throw Error('Use an observed display');return d}
 async workspaceOn(display,workspace){const d=this.target(display,workspace);display=d.key;const primary=this.rows.find(r=>r.primary);if(display===(this.mainDisplay||primary?.key)&&(!workspace||workspace===this.mainWorkspace))return 'main';let s=[...this.items.values()].find(s=>s.mode==='workspace'&&s.display===display&&(workspace?(s.workspace||s.actual_workspace)===workspace:!s.workspace||s.workspace===d.workspace));if(!s)s=await this.create(null,display,null,'workspace',workspace);if(workspace){s.workspace=workspace;this.save()}s.win.showInactive();return s.id}
 async move(s,display,remember=true){const target=this.target(display,s.workspace);if(!target)throw Error('Inspecciona las pantallas y usa una referencia vigente');if(remember)s.preferred=display;if(!s.win.isVisible()){s.pending_display=display;s.error='Asignación pendiente hasta mostrar la superficie';this.save();return}await this.displays.place(s.win,target);s.display=display;s.actual_workspace=target.workspace||null;s.error='';delete s.pending_display;this.save()}
 run(a){const next=this.queue.then(()=>this.apply(a));this.queue=next.catch(()=>{});return next}
 async apply(a){if(!a||Object.keys(a).some(k=>!['operation','id','display','ref','other','enabled','panel','viewer_operation','compositor_workspace','width','height','expected_sha256'].includes(k)))throw Error('Campos de presentación inválidos');await this.refresh();let s=a.id==='main'?{id:'main',win:this.main}:a.id?this.items.get(a.id):null;
  switch(a.operation){
   case 'resize':{if(a.id!=='main'||![a.width,a.height].every(v=>Number.isInteger(v)&&v>=320&&v<=7680))throw Error('Invalid ARGOS size');const bounds=this.rows.find(r=>r.key===this.mainDisplay)?.bounds;if(!bounds)throw Error('Main display unavailable');this.main.setFullScreen(false);this.main.setContentSize(Math.min(a.width,bounds.width),Math.min(a.height,bounds.height));const size=this.main.getContentSize();if(size[0]!==Math.min(a.width,bounds.width)||size[1]!==Math.min(a.height,bounds.height))throw Error('Window manager did not confirm resize');break;}
   case 'inspect':case 'refresh':break;
   case 'panel_move':{const target=a.display||a.compositor_workspace?await this.workspaceOn(a.display,a.compositor_workspace):'main';const result=await this.panels.transfer(a.panel,target);return {...result,...this.snapshot()}}
   case 'viewer':return this.panels.viewer(a.panel,a.viewer_operation);
   case 'hide':this.hidden=true;this.main.hide();for(const s of this.items.values())s.win.hide();break;
   case 'show':this.hidden=false;this.main.show();for(const s of this.items.values())s.win.showInactive();await this.refresh();break;
   case 'present':{const result=await this.panels.openArtifact(a.ref,a.display,a.compositor_workspace,a.expected_sha256);return {...result,...this.snapshot()}}
   case 'distribute':{
    if(this.rows.length>9)throw Error('Máximo ocho superficies adicionales');this.main.show();
    const anchor=this.rows.find(r=>r.key===this.mainDisplay)||this.rows.find(r=>r.primary);await this.displays.place(this.main,anchor);
    // Keep main where it already is. Collapse duplicate/overlapping own surfaces
    // into main instead of stacking an apparently separate workspace over it.
    const used=new Set([anchor.key]);
    for(const item of [...this.items.values()]){if(used.has(item.display)){await this.panels.unregister(item.id);item.win.close()}else used.add(item.display)}
    for(const d of this.rows.filter(r=>r.key!==anchor.key))if(![...this.items.values()].some(s=>s.display===d.key&&!s.win.isDestroyed()))await this.create(null,d.key,null,'workspace');
    this.hidden=false;for(const item of this.items.values())if(!item.win.isDestroyed())item.win.showInactive();break;
   }
   case 'fullscreen_all':await this.apply({operation:'distribute'});this.main.setFullScreen(true);for(const item of this.items.values())item.win.setFullScreen(true);break;
   case 'primary':this.hidden=false;this.main.show();for(const item of [...this.items.values()]){await this.panels.unregister(item.id);item.win.close()}await this.displays.place(this.main,this.rows.find(r=>r.primary));break;
   case 'move':{
    if(!s)throw Error('Superficie no disponible');const target=this.target(a.display,a.compositor_workspace);
    if(s.id==='main'){
     const old=this.rows.find(r=>r.key===this.mainDisplay),occupied=[...this.items.values()].filter(r=>r.display===target.key&&r.display!==this.mainDisplay);
     if(occupied.length>1)throw Error('Varias superficies ocupan ese monitor; organiza el workspace primero');
     if(occupied.length){if(!old)throw Error('No se pudo verificar el monitor de origen');delete occupied[0].workspace;await this.move(occupied[0],old.key)}
     try{await this.displays.place(this.main,target)}catch(e){if(occupied.length)await this.move(occupied[0],target.key).catch(()=>{});throw e}this.main.show();this.hidden=false;
    }else{s.workspace=a.compositor_workspace;await this.move(s,target.key)}break;
   }
   case 'swap':{const other=this.items.get(a.other);if(!s||!other||s===other)throw Error('Elige dos superficies distintas');const target=s.display;delete s.workspace;delete other.workspace;await this.move(s,other.display);await this.move(other,target);break}
   case 'only':if(!s)throw Error('Elige la superficie que debe quedar visible');this.main.hide();for(const item of this.items.values())item===s?item.win.showInactive():item.win.hide();await this.refresh();break;
   case 'fullscreen':if(!s)throw Error('Superficie no disponible');if(a.enabled!==undefined&&typeof a.enabled!=='boolean')throw Error('Estado de pantalla completa inválido');s.win.setFullScreen(a.enabled??true);break;
   case 'return':if(!s?.ref)throw Error('La superficie no tiene artefacto');this.main.show();this.hidden=false;this.send({type:'artifact.integrate',ref:s.ref});s.win.close();break;
   case 'close':if(!s)throw Error('Superficie no disponible');s.win.close();break;
   default:throw Error('Operación visual desconocida');
  }
  await this.refresh();this.save();await this.publish();return {ok:true,...this.snapshot(),...(s?{selected_surface:s.id}:{})};
 }
}
module.exports={Surfaces};
