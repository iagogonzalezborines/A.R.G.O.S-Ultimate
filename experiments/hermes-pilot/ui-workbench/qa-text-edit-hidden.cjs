// Actual Electron renderer and presentation owner; hidden, no voice/account/native services.
const fs=require('fs'),path=require('path'),os=require('os'),http=require('http'),assert=require('assert/strict');
const root=path.resolve(__dirname),pilot=process.env.ARGOS_QA_TOOLS||path.join(os.homedir(),'.local/share/argos-hermes-pilot');
const {_electron}=require(path.join(pilot,'source/node_modules/playwright'));
const temp=fs.mkdtempSync(path.join(os.tmpdir(),'argos-text-renderer-')),reconcile=fs.readFileSync(path.join(root,'dist/app.js'),'utf8').split('\n').find(x=>x.startsWith('function reconcile('));
let electron,server;
(async()=>{try{
 const fixture=`<!doctype html><style>#desktop{width:1400px;height:900px;position:relative}</style><div id="desktop"></div><div id="window-dock"></div><script type="module">
 import {WindowManager} from '/window-manager.js';
 let panelSync=false,surfaceId='main',panelRevision=0,panelRecords=[];
 const presence=()=>{},renderTabs=()=>{},manager=new WindowManager(document.querySelector('#desktop'),{render:w=>{const p=document.createElement('p');p.className='note-body';p.textContent=w.spec.text;w.body.append(p)},onChange:()=>{},onSound:()=>{},motion:null});
 window.argosDesktop={layout:async()=>{},panelLoaded:async()=>{}};
 function reportWorkspace(ack){return window.qa.report({revision:panelRevision,panels:manager.snapshot().map(row=>({...row,spec:manager.windows.get(row.id).spec})),...(ack?{ack}:{})})}
 ${reconcile}
 window.qa.subscribe(e=>{if(e.type==='workspace.panels')reconcile(e);else if(e.intent){manager.apply(e.intent);reportWorkspace(e.request_id)}});
 window.testPanel=()=>{const w=manager.windows.get('plan');return {text:w?.body.querySelector('.note-body')?.textContent,x:w?.x,y:w?.y,width:w?.width,height:w?.height,count:manager.windows.size}};
 window.testReady=true;
 </script>`;
 server=http.createServer((req,res)=>{if(req.url==='/'){res.setHeader('Content-Type','text/html');res.end(fixture)}else if(req.url==='/window-manager.js'){res.setHeader('Content-Type','text/javascript');res.end(fs.readFileSync(path.join(root,'dist/window-manager.js')))}else{res.statusCode=404;res.end()}});
 await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve));const origin='http://127.0.0.1:'+server.address().port;
 const preload=path.join(temp,'preload.cjs');fs.writeFileSync(preload,`const {contextBridge,ipcRenderer}=require('electron');contextBridge.exposeInMainWorld('qa',{subscribe:cb=>ipcRenderer.on('runtime-event',(_,e)=>cb(e)),report:value=>ipcRenderer.invoke('qa:report',value)});`);
 const main=path.join(temp,'main.cjs');fs.writeFileSync(main,`const {app,BrowserWindow,ipcMain}=require('electron');app.disableHardwareAcceleration();app.setPath('userData',${JSON.stringify(path.join(temp,'profile'))});app.whenReady().then(async()=>{const win=new BrowserWindow({show:false,width:1400,height:1000,webPreferences:{preload:${JSON.stringify(preload)},sandbox:true,contextIsolation:true,nodeIntegration:false,offscreen:true,backgroundThrottling:false}});const {Panels}=require(${JSON.stringify(path.join(root,'desktop/panels.cjs'))});global.acks=[];global.owner=new Panels({main:win,root:${JSON.stringify(temp)},origin:${JSON.stringify(origin)},request:async(_,p)=>acks.push(p)});owner.surfaces={snapshot:()=>({})};owner.clients.get('main').ready=true;ipcMain.handle('qa:report',(e,p)=>owner.receive(e,p));await win.loadURL(${JSON.stringify(origin+'/')});});`);
 const env={PATH:'/usr/bin:/bin',LANG:'C.UTF-8'};for(const name of ['DISPLAY','XDG_RUNTIME_DIR','DBUS_SESSION_BUS_ADDRESS'])if(process.env[name])env[name]=process.env[name];
 electron=await _electron.launch({executablePath:path.join(pilot,'source/node_modules/electron/dist/electron'),args:[main],env});const page=await electron.firstWindow(),errors=[];page.on('pageerror',e=>errors.push(String(e)));await page.waitForFunction(()=>window.testReady);
 const original='Project plan\n1. Find the fixtures.\n2. Keep original models read-only.\n3. Save tags.';
 await electron.evaluate(({BrowserWindow},text)=>{owner.records.set('plan',{id:'plan',kind:'summary',surface:'main',title:'Plan',x:220,y:44,width:700,height:560,pinned:true,spec:{kind:'summary',title:'Plan',text,x:20,y:20,width:400,height:300}});owner.save();owner.push();if(BrowserWindow.getAllWindows()[0].isVisible())throw Error('QA window must stay hidden')},original);
 await page.waitForFunction(()=>window.testPanel().text?.includes('Save tags.'));const before=await page.evaluate(()=>window.testPanel());
 await electron.evaluate(()=>{const r=owner.text({action:'read',id:'plan'});owner.route({request_id:'real-edit',intent:{type:'workspace.text',action:'edit',id:'plan',expected_revision:r.revision,edits:[{old_text:'Save tags.',new_text:'Save tags and notes.'}]}})});
 await page.waitForFunction(()=>window.testPanel().text?.includes('Save tags and notes.'));const after=await page.evaluate(()=>window.testPanel());
 assert.equal(after.text,original.replace('Save tags.','Save tags and notes.'));for(const k of ['x','y','width','height','count'])assert.equal(after[k],before[k]);
 for(let i=0;i<50;i++){if(await electron.evaluate(()=>acks.some(x=>x.ack==='real-edit'&&x.result?.ok)))break;await new Promise(r=>setTimeout(r,20))}
 assert.equal(await electron.evaluate(()=>acks.some(x=>x.ack==='real-edit'&&x.result?.ok)),true);assert.deepEqual(errors,[]);
 console.log(JSON.stringify({hidden_renderer:true,exact_visible_edit:true,unaffected_text_preserved:true,geometry_preserved:true,desktop_acknowledged:true,renderer_errors:errors,microphone:false,speaker_playback:false,model_calls:0}));
}finally{if(electron)await electron.close();if(server)await new Promise(r=>server.close(r));fs.rmSync(temp,{recursive:true,force:true})}})().catch(e=>{console.error(e);process.exitCode=1});
