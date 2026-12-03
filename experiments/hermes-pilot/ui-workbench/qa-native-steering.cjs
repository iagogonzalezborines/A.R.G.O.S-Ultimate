// Native turn/steer through actual Electron/Hermes. Copy into a disposable QA pilot.
const fs=require('fs'),path=require('path'),cp=require('child_process');const P=path.resolve(__dirname,'..');
if(!P.startsWith('/tmp/argos-desktop-qa/'))throw Error('Production execution is forbidden');
const cfg=JSON.parse(fs.readFileSync(P+'/installation.json'));if(!cfg.user_home.startsWith('/tmp/argos-desktop-qa/')||cfg.project_roots.some(p=>!p.startsWith('/tmp/argos-desktop-qa/')))throw Error('Disposable roots required');
const {_electron}=require(P+'/source/node_modules/playwright'),pause=ms=>new Promise(r=>setTimeout(r,ms)),suffix=Date.now().toString(36),out=P+'/reports/steering-'+suffix;fs.mkdirSync(out,{recursive:true});
const report={checks:[],errors:[],microphone:false,speakers:false};let host,app,page;
function check(name,value){report.checks.push({name,passed:!!value});fs.writeFileSync(out+'/report.json',JSON.stringify(report,null,2));if(!value)throw Error(name)}
async function snapshot(){return page.evaluate(()=>({events:window.steerEvents,activity:null}))}
async function waitUntil(fn,ms=180000){const until=Date.now()+ms;while(Date.now()<until){if(await fn())return true;await pause(60)}return false}
(async()=>{try{
 const log=fs.openSync(out+'/host.log','a');host=cp.spawn('/usr/bin/python3',[P+'/ui-workbench/server.py','--text-only','--no-capture','--mute-playback','--session','argos-steering-'+suffix,'--port','42731'],{stdio:['ignore',log,log]});
 check('native General ready',await waitUntil(async()=>{try{return (await(await fetch('http://127.0.0.1:42731/health')).json()).agent_connected}catch{return false}},60000));
 const env={PATH:'/usr/bin:/bin',LANG:'C.UTF-8',HOME:fs.mkdtempSync('/tmp/argos-steering-ui-'),ARGOS_UI_QA:'1',ARGOS_UI_ORIGIN:'http://127.0.0.1:42731',ARGOS_UI_PLATFORM:'x11'};for(const k of ['DISPLAY','XDG_RUNTIME_DIR','DBUS_SESSION_BUS_ADDRESS','HYPRLAND_INSTANCE_SIGNATURE'])if(process.env[k])env[k]=process.env[k];
 app=await _electron.launch({executablePath:P+'/source/node_modules/electron/dist/electron',args:[P+'/ui-workbench/desktop/main.cjs'],env});page=await app.firstWindow();page.on('pageerror',e=>report.errors.push(String(e)));await page.waitForFunction(()=>window.ARGOSWorkspace);
 await page.evaluate(()=>{window.steerEvents=[];window.argosDesktop.onRuntimeEvent(e=>{if(['voice.delta','voice.answer','voice.request','voice.model_started','process.started','process.source','process.completed','capability.state'].includes(e.type))window.steerEvents.push({at:Date.now(),type:e.type,id:e.id,text:e.text,state:e.state,route:e.route,parent_request_id:e.parent_request_id,separate_turn_queued:e.separate_turn_queued,public_reply_delivered:e.public_reply_delivered})})});
 const root='Research the official documentation of Vercel agent-desktop, Playwright and Linux AT-SPI. Find primary sources, read the relevant documentation, compare their roles in Linux app/browser control, and show the sourced comparison in the workspace. Preserve actual limitations; no source browser tabs. Keep the final spoken conclusion short.';
 const first='New topic: what is seven times eight? Answer promptly, then continue the original authorized research.';
 const latest='Corrección: ¿cuánto es nueve por nueve? Respóndeme primero en español; después continúa la investigación original y muéstrala en el workspace sin leer el informe.';
 const voice=text=>page.evaluate(text=>window.argosDesktop.voice({op:'text',text}),text);
 report.session=(await page.evaluate(()=>window.argosDesktop.voiceState())).session_id;report.root=(await voice(root)).request_id;
 check('research really started',await waitUntil(async()=> (await snapshot()).events.some(e=>e.type==='process.started')));
 report.first=(await voice(first)).request_id;report.latest_at=Date.now();report.latest=(await voice(latest)).request_id;
 check('both followups admitted into active native turn',await waitUntil(async()=>{const e=(await snapshot()).events;return [report.first,report.latest].every(id=>e.some(r=>r.type==='voice.request'&&r.id===id&&r.route==='native_steer'&&r.state==='running'))},20000));
 check('original native turn completed',await waitUntil(async()=>{const a=await page.evaluate(()=>window.argosDesktop.activity());return a.items.some(r=>r.id==='request-'+report.root&&['completed','failed','cancelled'].includes(r.state))}));
 report.events=(await snapshot()).events;report.activity=(await page.evaluate(()=>window.argosDesktop.activity())).items.filter(r=>[report.root,report.first,report.latest].some(id=>r.id==='request-'+id));
 const completed=report.events.find(e=>e.type==='process.completed'),answer=report.events.find(e=>e.type==='voice.delta'&&/\b81\b|ochenta y uno/i.test(e.text||''));
 report.latest_reply_seconds=answer?(answer.at-report.latest_at)/1000:null;report.research_completion_seconds=completed?(completed.at-report.latest_at)/1000:null;
 check('latest correction answered before research completed',answer&&completed&&answer.at<completed.at);
 check('one General model turn, not three queued calls',report.events.filter(e=>e.type==='voice.model_started').length===1);
 report.workspace=(await page.evaluate(()=>window.argosDesktop.capability({tool:'workspace',arguments:{action:'inspect'}}))).windows.map(w=>({id:w.id,kind:w.kind}));
 check('research report actually delivered',report.workspace.some(w=>w.kind==='summary')&&report.workspace.some(w=>w.kind==='sources'));
 const code='from hermes_state import SessionDB;import sys,json;d=SessionDB();rows=d.get_messages_as_conversation(sys.argv[1]);print(json.dumps([sum(r.get("role")=="user" and r.get("content")==t for r in rows) for t in json.loads(sys.argv[2])]));d.close()';
 const nativeEnv={PATH:'/usr/bin:/bin',HOME:P+'/home',HERMES_HOME:P+'/state/hermes',PYTHONPATH:P+'/source',LANG:'C.UTF-8'};
 report.native_user_occurrences=JSON.parse(cp.execFileSync(P+'/env/bin/python',['-c',code,report.session,JSON.stringify([root,first,latest])],{env:nativeEnv,cwd:P,encoding:'utf8'}));
 check('each user input persisted once by native Hermes',report.native_user_occurrences.every(n=>n===1));check('no renderer errors',report.errors.length===0);report.passed=true;
}catch(e){report.failure=String(e);process.exitCode=1;}finally{if(app)await app.close();if(host){host.kill('SIGTERM');await pause(600)}fs.writeFileSync(out+'/report.json',JSON.stringify(report,null,2));console.log(JSON.stringify({out,passed:report.passed,failure:report.failure,latest_reply_seconds:report.latest_reply_seconds,research_completion_seconds:report.research_completion_seconds}));}})();
