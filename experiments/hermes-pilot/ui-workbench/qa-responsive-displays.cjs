if(process.env.ARGOS_QA_PHYSICAL!=='1')throw Error('Explicit physical-monitor QA required');
const fs=require('fs'),cp=require('child_process'),P=require('path').resolve(__dirname,'..'),U=P+'/ui-workbench',out=P+'/reports/ux-physical';
if(!P.startsWith('/tmp/argos-desktop-qa/'))throw Error('Use the isolated QA installation');
const {_electron:electron}=require(P+'/source/node_modules/playwright'),pause=ms=>new Promise(r=>setTimeout(r,ms));
fs.mkdirSync(out,{recursive:true});const report={physical_monitors:true,host_input_injected:false,speakers_used:false,placements:[],gestures:[],errors:[]};let app,host,page;
async function call(args){return page.evaluate(arguments=>window.argosDesktop.capability({tool:'workspace',arguments}),args)}
async function drag(maximized){
 await page.evaluate(maximized=>{window.ARGOSWorkspace.clear();window.ARGOSWorkspace.openPanel('note',{id:'drag-physical',title:'Disposable ARGOS window check',text:'No personal data or input.'});if(maximized)window.ARGOSWorkspace.apply({type:'window.maximize',id:'drag-physical'})},maximized);await pause(700);await page.bringToFront();
 const snapshot=()=>page.evaluate(()=>window.ARGOSWorkspace.snapshot().find(w=>w.id==='drag-physical'));
 const before=await snapshot(),b=await page.locator('[data-window="drag-physical"] .window-title').boundingBox();await page.mouse.move(b.x+100,b.y+15);await page.mouse.down();await page.mouse.move(b.x+180,b.y+60,{steps:12});await page.mouse.up();await pause(50);const after=await snapshot();
 if(before.x===after.x&&before.y===after.y)throw Error('Physical-window internal drag did not move '+JSON.stringify({before,after,b,hit:await page.evaluate(({x,y})=>document.elementFromPoint(x,y)?.outerHTML?.slice(0,160),{x:b.x+100,y:b.y+15})}));
 const h=await page.locator('[data-window="drag-physical"] .window-title').boundingBox();await page.mouse.move(h.x+80,h.y+15);await page.mouse.down();await page.mouse.move(h.x+120,h.y+45);await page.locator('[data-window="drag-physical"]').evaluate(e=>e.dispatchEvent(new PointerEvent('lostpointercapture',{pointerId:1,bubbles:true})));await page.mouse.up();
 if(await page.locator('[data-window="drag-physical"]').evaluate(e=>e.classList.contains('dragging')))throw Error('Pointer capture left drag stuck');
 report.gestures.push({maximized,moved:true,capture_released:true,viewport:await page.evaluate(()=>({width:innerWidth,height:innerHeight}))});
}
(async()=>{try{
 host=cp.spawn('/usr/bin/python3',[U+'/server.py','--text-only','--no-capture','--mute-playback','--port','42724','--session','argos-ux-physical-'+Date.now()],{stdio:['ignore',fs.openSync(out+'/host.log','a'),fs.openSync(out+'/host.log','a')]});
 for(let i=0;i<100;i++){try{if((await(await fetch('http://127.0.0.1:42724/health')).json()).agent_connected)break}catch{}await pause(200)}
 const env={PATH:'/usr/bin:/bin',LANG:'C.UTF-8',HOME:fs.mkdtempSync('/tmp/argos-ux-physical-home-'),ARGOS_UI_QA:'1',ARGOS_UI_ORIGIN:'http://127.0.0.1:42724',ARGOS_UI_PLATFORM:'x11'};for(const k of ['DISPLAY','XDG_RUNTIME_DIR','DBUS_SESSION_BUS_ADDRESS','HYPRLAND_INSTANCE_SIGNATURE'])if(process.env[k])env[k]=process.env[k];
 app=await electron.launch({executablePath:P+'/source/node_modules/electron/dist/electron',args:[U+'/desktop/main.cjs'],env});page=await app.firstWindow();page.on('pageerror',e=>report.errors.push(String(e)));await page.waitForFunction(()=>window.ARGOSWorkspace);await pause(500);
 const visual=(await call({action:'visual',operation:'inspect'})).visual;report.backend=visual.backend;report.displays=visual.displays.map(d=>({ordinal:d.ordinal,bounds:d.bounds,scale:d.scale}));if(visual.displays.length!==3)throw Error('Expected three actual outputs');
 await call({action:'visual',operation:'fullscreen',id:'main',enabled:true});await page.waitForFunction(()=>innerHeight>600,{},{timeout:5000});for(const d of visual.displays){const started=performance.now();const result=await call({action:'visual',operation:'move',id:'main',display:d.key});if(!result.ok)throw Error('Placement failed');report.placements.push({ordinal:d.ordinal,verified:true,seconds:(performance.now()-started)/1000});await drag(false);await drag(true);await page.screenshot({path:out+'/monitor-'+d.ordinal+'.png'});}
 report.passed=!report.errors.length;
 }catch(e){report.failure=String(e);process.exitCode=1}finally{if(app)await app.close();if(host){host.kill('SIGTERM');await pause(1000)}fs.writeFileSync(out+'/report.json',JSON.stringify(report,null,2));console.log(JSON.stringify(report));}})();
