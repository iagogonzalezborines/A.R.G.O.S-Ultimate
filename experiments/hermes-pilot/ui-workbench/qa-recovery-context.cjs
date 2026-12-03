// Actual General -> MCP -> native Engineering -> artifact viewer; disposable QA roots only.
const fs=require('fs'),cp=require('child_process'),path=require('path'),assert=require('assert');const P=path.resolve(__dirname,'..');if(!P.startsWith('/tmp/argos-desktop-qa/'))throw Error('Disposable pilot required');
const cfg=JSON.parse(fs.readFileSync(P+'/installation.json'));if(cfg.project_roots.some(p=>!p.startsWith('/tmp/argos-desktop-qa/')))throw Error('Non-QA project root');
const {_electron:electron}=require(P+'/source/node_modules/playwright'),pause=ms=>new Promise(r=>setTimeout(r,ms));const suffix=Date.now().toString(36),out=P+'/reports/recovery-native-'+suffix;fs.mkdirSync(out,{recursive:true});
const mode=process.argv[2]||'after';const report={mode,checks:[],turns:[],errors:[],audio_workers:0,microphone:false,speakers:false,original_vase_touched:false};let app,host,page,project,task;
function check(name,ok){report.checks.push({name,ok});fs.writeFileSync(out+'/report.json',JSON.stringify(report,null,2));console.log(name,ok);if(!ok)throw Error(name)}
async function call(tool,args){return page.evaluate(({tool,args})=>window.argosDesktop.capability({tool,arguments:args}),{tool,args})}
async function turn(text){const before=await page.evaluate(()=>window.ARGOSWorkspace.voiceState().request_id);const started=performance.now();const accepted=await page.evaluate(text=>window.argosDesktop.voice({op:'text',text}),text);const id=accepted.request_id;let status;
 for(let i=0;i<1800;i++){const snapshot=await page.evaluate(()=>window.argosDesktop.activity());status=snapshot.items?.find(r=>r.id==='request-'+id);if(status&&['completed','failed','cancelled'].includes(status.state))break;await pause(100)}
 const result={input:text,seconds:(performance.now()-started)/1000,state:status?.state,request_id:id};report.turns.push(result);check('native turn returned '+report.turns.length,status?.state==='completed');return result;
}
(async()=>{try{
 const log=fs.openSync(out+'/host.log','a');host=cp.spawn('/usr/bin/python3',[P+'/ui-workbench/server.py','--text-only','--no-capture','--mute-playback','--session','argos-context-'+mode+'-'+suffix,'--port','42729'],{stdio:['ignore',log,log]});
 for(let i=0;i<600;i++){try{if((await(await fetch('http://127.0.0.1:42729/health')).json()).agent_connected)break}catch{}await pause(100)}
 const env={PATH:'/usr/bin:/bin',LANG:'C.UTF-8',HOME:fs.mkdtempSync('/tmp/argos-native-ui-home-'),ARGOS_UI_QA:'1',ARGOS_UI_ORIGIN:'http://127.0.0.1:42729',ARGOS_UI_PLATFORM:'x11'};for(const k of ['DISPLAY','XDG_RUNTIME_DIR','DBUS_SESSION_BUS_ADDRESS','HYPRLAND_INSTANCE_SIGNATURE'])if(process.env[k])env[k]=process.env[k];
 app=await electron.launch({executablePath:P+'/source/node_modules/electron/dist/electron',args:[P+'/ui-workbench/desktop/main.cjs'],env});page=await app.firstWindow();page.on('pageerror',e=>report.errors.push(String(e)));await page.waitForFunction(()=>window.ARGOSWorkspace);await pause(400);check('General ready',(await page.evaluate(()=>window.ARGOSWorkspace.voiceState())).ready===true);
 await page.evaluate(()=>{window.__public=[];window.__events=[];window.argosDesktop.onRuntimeEvent(e=>{if(e.type==='voice.answer')window.__public.push(e.text);if(['process.source','voice.model_started'].includes(e.type))window.__events.push({type:e.type,time:performance.now(),source:e.source?.url})})});
 const prompts=[
  'Is the sky green? A short answer, please.',
  'I want to buy a used BMW. What do you need to know first?',
  'Budget 20000 euros, around A Coruña in Spain, petrol, manual. Find and compare two specific current used compact BMW listings, exact detail URLs and evidence. Use the research workspace report and a short spoken recommendation. Do not open browser panels, contact anyone or buy anything.',
  'Different topic: what is seven times eight? Just the answer.',
  'Return to the car comparison. Open the first specific listing URL you already found. Do not search again.',
  'Different topic: dime en español si puedes mantener una conversación mientras Engineering trabaja.'
 ];
 for(const text of prompts){await turn(text);const row=report.turns.at(-1);row.answer=await page.evaluate(()=>window.__public.at(-1));}
 report.events=await page.evaluate(()=>window.__events);report.inventory=await call('workspace',{action:'inspect'});check('no renderer errors',!report.errors.length);report.passed=true;

}catch(e){report.failure=String(e);process.exitCode=1;if(page)try{await page.screenshot({path:out+'/failure.png'})}catch{}}finally{if(app)await app.close();if(host){host.kill('SIGTERM');await pause(500)}fs.writeFileSync(out+'/report.json',JSON.stringify(report,null,2));fs.writeFileSync(P+'/reports/recovery-context-'+mode+'-location.json',JSON.stringify({out,project:report.project,task_id:task?.id}));console.log(JSON.stringify({out,passed:report.passed,failure:report.failure,project:report.project,task_id:task?.id}));}})();
