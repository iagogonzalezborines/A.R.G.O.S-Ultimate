const fs=require('node:fs'),cp=require('node:child_process'),path=require('node:path');
const P=path.resolve(__dirname,'..'),U=P+'/ui-workbench',T=process.env.HOME+'/.local/share/argos-desktop/visual-1',mode=process.argv[2]||'baseline';
if(!P.startsWith('/tmp/argos-desktop-qa/'))throw Error('Use an isolated QA installation');
const out=P+'/reports/ux-'+mode;fs.mkdirSync(out,{recursive:true});const report={mode,turns:[],gestures:[],errors:[],audio:false,personal_projects:false};
const pause=ms=>new Promise(r=>setTimeout(r,ms)),{_electron:electron}=require(P+'/source/node_modules/playwright');
const home=fs.mkdtempSync('/tmp/argos-ux-seat-');fs.mkdirSync(home+'/run',{mode:0o700});fs.mkdirSync(home+'/home',{mode:0o700});
fs.writeFileSync(home+'/sway.conf','xwayland disable\noutput HEADLESS-1 resolution 1600x1000 position 0 0\noutput HEADLESS-2 resolution 1800x1200 scale 1.5 position 1600 0\noutput HEADLESS-3 resolution 1000x1400 position 2800 0\nseat seat0 fallback true\nfont monospace 12\ndefault_border pixel 0\n');
const seatEnv={PATH:'/usr/bin:/bin',LANG:'C.UTF-8',HOME:'/home/qa',XDG_RUNTIME_DIR:'/run/qa',WLR_BACKENDS:'headless',WLR_RENDERER:'pixman',WLR_HEADLESS_OUTPUTS:'3',SWAYSOCK:'/run/qa/ipc.sock',LD_LIBRARY_PATH:'/opt/visual/usr/lib'};
const args=['--unshare-user','--unshare-ipc','--unshare-net','--unshare-uts','--die-with-parent','--new-session','--ro-bind','/usr','/usr','--symlink','usr/lib','/lib','--symlink','usr/lib','/lib64','--symlink','usr/bin','/bin','--dev','/dev','--proc','/proc','--tmpfs','/tmp','--ro-bind','/etc/fonts','/etc/fonts','--ro-bind','/etc/ld.so.cache','/etc/ld.so.cache','--ro-bind',T,'/opt/visual','--bind',home+'/run','/run/qa','--bind',home+'/home','/home/qa','--ro-bind',home+'/sway.conf','/etc/sway/config','--','/opt/visual/usr/bin/sway','--unsupported-gpu','-c','/etc/sway/config'];
const seat=cp.spawn('/usr/bin/bwrap',args,{env:seatEnv,detached:true,stdio:'ignore'});let host,app,page;
const env={HOME:home+'/home',PATH:'/usr/bin:/bin',LANG:'C.UTF-8',ARGOS_UI_QA:'1',ARGOS_UI_ORIGIN:'http://127.0.0.1:42724',XDG_RUNTIME_DIR:home+'/run',WAYLAND_DISPLAY:'wayland-1',SWAYSOCK:home+'/run/ipc.sock',ARGOS_QA_SWAYMSG:T+'/usr/bin/swaymsg',LD_LIBRARY_PATH:T+'/usr/lib'};
async function call(tool,args){return page.evaluate(({tool,args})=>window.argosDesktop.capability({tool,arguments:args}),{tool,args})}
async function say(text){await page.evaluate(()=>{window.__events=[];window.__clock=performance.now()});const start=performance.now();await page.evaluate(text=>window.argosDesktop.voice({op:'text',text}),text);await page.waitForFunction(()=>window.__events.some(e=>e.type==='voice.answer')||window.__events.some(e=>e.type==='voice.state'&&e.phase==='error'),{},{timeout:120000});const events=await page.evaluate(()=>window.__events);const answer=events.find(e=>e.type==='voice.answer');report.turns.push({input:text,answer:answer?.text,error:events.find(e=>e.type==='voice.state'&&e.phase==='error')?.error,seconds:(performance.now()-start)/1000,ack_seconds:events.find(e=>e.type==='voice.acknowledgment')?.at,first_delta_seconds:events.find(e=>e.type==='voice.delta')?.at,first_tool_seconds:events.find(e=>e.type==='capability.state'&&e.stage==='tool.started')?.at});console.log(JSON.stringify(report.turns.at(-1)));return answer?.text}
async function gesture(maximized){await page.evaluate(maximized=>{window.ARGOSWorkspace.openPanel('note',{id:'drag-fixture',title:'Drag fixture',text:'Test'});if(maximized)window.ARGOSWorkspace.apply({type:'window.maximize',id:'drag-fixture'})},maximized);await pause(500);const before=await page.evaluate(()=>window.ARGOSWorkspace.snapshot().find(w=>w.id==='drag-fixture'));const h=await page.locator('[data-window="drag-fixture"] .window-title').boundingBox();await page.mouse.move(h.x+120,h.y+18);await page.mouse.down();await page.mouse.move(h.x+200,h.y+60,{steps:12});await page.mouse.up();await pause(60);const after=await page.evaluate(()=>window.ARGOSWorkspace.snapshot().find(w=>w.id==='drag-fixture'));report.gestures.push({maximized,before:{x:before.x,y:before.y},after:{x:after.x,y:after.y,maximized:after.maximized},moves:before.x!==after.x||before.y!==after.y});await page.evaluate(()=>window.ARGOSWorkspace.clear())}
(async()=>{try{
for(let i=0;i<100&&!fs.existsSync(home+'/run/wayland-1');i++)await pause(50);
host=cp.spawn('/usr/bin/python3',[U+'/server.py','--text-only','--no-capture','--mute-playback','--port','42724','--session','argos-ux-'+mode+'-'+Date.now()],{stdio:['ignore',fs.openSync(out+'/host.log','a'),fs.openSync(out+'/host.log','a')]});
for(let i=0;i<120;i++){try{if((await(await fetch('http://127.0.0.1:42724/health')).json()).agent_connected)break}catch{}await pause(500)}
app=await electron.launch({executablePath:P+'/source/node_modules/electron/dist/electron',args:['--ozone-platform=wayland',U+'/desktop/main.cjs'],env});page=await app.firstWindow();page.on('pageerror',e=>report.errors.push(String(e)));await page.waitForFunction(()=>window.ARGOSWorkspace);await pause(500);
await page.evaluate(()=>window.argosDesktop.onRuntimeEvent(e=>{if(window.__events)window.__events.push({type:e.type,phase:e.phase,text:e.type==='voice.answer'?e.text:undefined,error:e.error,stage:e.stage,at:(performance.now()-window.__clock)/1000})}));
await gesture(false);await gesture(true);
await say('Argos, could you use all displays please?');
await say('Argos, could you clear the workspace real quick?');
if(mode.startsWith('after')){
 await say('Make Argos fullscreen.');let state=await call('workspace',{action:'visual',operation:'inspect'});if(!state.visual.main.fullscreen)throw Error('Main did not enter fullscreen');
 await say('Make Argos fullscreen.');state=await call('workspace',{action:'visual',operation:'inspect'});if(!state.visual.main.fullscreen)throw Error('Duplicate fullscreen toggled back');
 await say('Exit fullscreen.');state=await call('workspace',{action:'visual',operation:'inspect'});if(state.visual.main.fullscreen)throw Error('Main did not leave fullscreen');
 await say('Move Argos to screen 2.');report.main_on_second=true;
}

await say('ARGOS, search for BMWs. I want to buy a car.');
if(mode==='after-goal')await say('My budget is 20000 euros, around A Coruña in Spain, used compact BMW, petrol, manual. Compare three current listings with prices and tradeoffs inside ARGOS. Do not open browser pages or contact anyone.');
report.visual=await call('workspace',{action:'visual',operation:'inspect'});report.panels=await page.evaluate(()=>window.ARGOSWorkspace.snapshot());
await page.screenshot({path:out+'/workspace.png'});
if(mode==='after-final'){
 const name='UX Archify '+Date.now();let proposed=await call('projects',{action:'propose',name,brief:{objective:'Isolated responsiveness and Archify verification',requirements:['Use an installed validated specialty','Keep editable source and HTML'],verification:['HTML contains rendered SVG and source JSON exists']}});const project=(await call('projects',{action:'confirm',proposal_id:proposed.id,approve:true})).project;report.project=project;
 const bad=await call('projects',{action:'propose',name:'Stale UX '+Date.now(),brief:{objective:'Disposable denied folder identity fixture'}});const stale=(await call('projects',{action:'confirm',proposal_id:bad.id,approve:true})).project;fs.renameSync(stale.path,stale.path+'-moved');report.list_with_stale=await call('projects',{action:'list'});
 await say('En el proyecto «'+name+'», genera un diagrama interactivo pequeño de arquitectura: petición, requisitos, Engineering, revisión y artefacto. Usa la especialidad de diagramas nueva adecuada y registra su JSON editable y HTML. Crea y despacha una tarea; no esperes a que termine.');
 report.tasks=(await call('projects',{action:'tasks',project:project.id})).tasks;
 await say('Is the sky green?');
 for(let i=0;i<240;i++){const tasks=(await call('projects',{action:'tasks',project:project.id})).tasks;if(tasks.some(t=>['review','done','blocked'].includes(t.status))){report.tasks=tasks;break}await pause(1000)}
 fs.writeFileSync(out+'/tasks.json',JSON.stringify(report.tasks,null,2));
 const task=report.tasks[0];if(!task||task.status!=='review')throw Error('Engineering did not produce native review');
 const detail=await call('projects',{action:'task',project:project.id,task_id:task.id});report.task=detail;const body=JSON.parse(detail.body.split('\n').slice(1).join('\n'));if(body.specialized?.id!=='diagram.architecture')throw Error('Archify was not selected');
 const html=detail.artifacts.find(a=>a.path.endsWith('.html'));if(!html||!detail.artifacts.some(a=>a.path.endsWith('.json')))throw Error('Missing actual diagram/source');
 const ref={project:project.id,task_id:task.id,path:html.path};await page.evaluate(ref=>window.ARGOSWorkspace.openPanel('artifact',{id:'archify-proof',title:'Archify proof',text:JSON.stringify(ref)}),ref);
 await page.frameLocator('[data-window="archify-proof"] iframe').locator('svg').first().waitFor({timeout:20000});await page.screenshot({path:out+'/archify-rendered.png'});report.archify_svg_rendered=true;
 report.denied_stale=false;try{await call('projects',{action:'resolve',project:stale.id})}catch{report.denied_stale=true}if(!report.denied_stale)throw Error('Stale folder gained authority');

}
if(report.errors.length)throw Error('Renderer errors');
}catch(e){report.failure=String(e);console.error(e);process.exitCode=1}finally{fs.writeFileSync(out+'/report.json',JSON.stringify(report,null,2));if(app)await app.close();if(host){host.kill('SIGTERM');await pause(1000)}try{process.kill(-seat.pid,'SIGTERM')}catch{}}})();
