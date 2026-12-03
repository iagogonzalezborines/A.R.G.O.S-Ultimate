import {Motion} from './motion.js';
import {ActivityStream} from './activity.js';
import {OBSIDIAN_TAB,renderNotes} from './notes.js';
import {TERMINAL_TAB,TerminalFeed,renderTerminal} from './terminal.js';
import {visualWorkspace} from './visual-workspace.js';
import {artifactView} from './artifact-view.js';
import {renderDesktopControl} from './desktop-control.js';
import {renderProjectMap} from './project-map.js';
import {renderProgress,updateProgress} from './progress.js';
import {renderMaintenance} from './maintenance.js';
import {renderFiles,renderDocument,renderChange,renderStorage} from './files.js';
import {Orbital} from './orbital.js';
import {FeedbackAudio} from './sounds.js';
import {WindowManager} from './window-manager.js';
const $=s=>document.querySelector(s),root=$('#workspace'),secondary=new URLSearchParams(location.search).has('surface');
root.dataset.presenceOwner='false';let presenceInstance=null,lastPresence=null;const presenceArgs=new Map(),orb={};
for(const method of ['setPhase','setProcess','setEnergy','setListening','signal','setVisible','setQuality'])orb[method]=(...args)=>{if(method!=='signal')presenceArgs.set(method+(method==='setEnergy'?args[1]||'output':''),[method,args]);presenceInstance?.[method](...args)};
orb.dispose=()=>{presenceInstance?.dispose();presenceInstance=null};orb.metrics=()=>presenceInstance?{...presenceInstance.metrics(),presence_owner:true}:{presence_owner:false,secondary,scheduled:false};
function presence(value,surface){lastPresence=value;const owns=value?.surface===surface;root.dataset.presenceOwner=String(owns);if(!owns){orb.dispose();return}if(!presenceInstance){presenceInstance=new Orbital($('#orb'));for(const [method,args]of presenceArgs.values())presenceInstance[method](...args)}const box=value.box;if(box){const area=$('#desktop').getBoundingClientRect(),base=root.getBoundingClientRect(),compact=localStorage.getItem('argos-presence-size')==='compact';const size=compact?Math.min(124,box.width):box.width;root.style.setProperty('--presence-x',(value.centered?base.width/2:area.left-base.left+box.x+box.width/2)+'px');root.style.setProperty('--presence-y',(value.centered?base.height/2:area.top-base.top+box.y+box.height/2)+'px');root.style.setProperty('--presence-size',size+'px');root.dataset.presenceCompact=String(compact||value.compact)}if(secondary)$('#core-button').disabled=false;}
const sound=secondary?{enabled:false,bars:[],unlock:()=>Promise.resolve(),toggle:()=>false,chime:kind=>window.argosDesktop?.uiSound(kind)}:new FeedbackAudio(orb);if(secondary){root.dataset.secondary='true';$('#sound').disabled=true;}
window.addEventListener('resize',()=>{if(lastPresence)presence(lastPresence,surfaceId)});window.addEventListener('storage',e=>{if(e.key==='argos-presence-size'&&lastPresence)presence(lastPresence,surfaceId)});
const motion=new Motion(()=>$('#core-button').getBoundingClientRect());let surfaceVisible=true;let activity,livePhase=null;
let launcherProjectsPending=false,launcherProjectsLoadedAt=0;
const modeSelect=$('#conversation-mode');
modeSelect.disabled=true;
modeSelect.onchange=async()=>{
 const requested=modeSelect.value;
 try{await window.argosDesktop.voice({op:'mode',mode:requested})}
 catch{modeSelect.value=voice.conversation_mode||'auto';toast('Could not change the model.')}
};
function quality(){const value=localStorage.getItem('argos-visual-quality')||'auto';$('#visual-quality').value=value;root.dataset.quality=value;orb.setQuality(value);motion.setQuality(value)}
$('#visual-quality').onchange=e=>{localStorage.setItem('argos-visual-quality',e.target.value);quality()};window.addEventListener('storage',e=>{if(e.key==='argos-visual-quality')quality()});quality();
function visibility(value){surfaceVisible=value&&!document.hidden;orb.setVisible(surfaceVisible);motion.setVisible(surfaceVisible);activity?.setVisible(surfaceVisible);if(typeof manager!=='undefined')for(const w of manager.windows.values())w.visibility?.(surfaceVisible&&!w.minimized);root.dataset.visible=String(surfaceVisible)}
document.addEventListener('visibilitychange',()=>visibility(!document.hidden));
const processes=new Map(), terminalFeed=new TerminalFeed();
let voice={phase:'preparing',ready:false,listening:false},toastTimer,lastAnswer='',streamText='',processOpening=false,processTimer,processStatus='',preparingCaption=true;
function isVideo(url){return /(?:youtube\.com\/(?:watch|shorts|embed)|youtu\.be\/|\.(?:mp4|webm)(?:[?#]|$))/i.test(url)}
function make(tag,cls,text){const e=document.createElement(tag);if(cls)e.className=cls;if(text!==undefined)e.textContent=text;return e}
function caption(text,startup=false){preparingCaption=startup;$('#subtitle-text').textContent=text}
function toast(text){$('#toast').textContent=text;$('#toast').classList.add('visible');clearTimeout(toastTimer);toastTimer=setTimeout(()=>$('#toast').classList.remove('visible'),3000)}
const PHASE_LABELS={
 preparing:'PREPARING',standby:'WAITING FOR “ARGOS”',listening:'LISTENING',transcribing:'TRANSCRIBING',
 thinking:'THINKING',acknowledging:'REQUEST RECEIVED',executing:'WORKING',verifying:'VERIFYING',
 waiting_approval:'AWAITING REVIEW',synthesizing:'PREPARING SPEECH',speaking:'SPEAKING',
 off:'MICROPHONE OFF',error:'NEEDS ATTENTION'
};
const INTERRUPTIBLE_PHASES=new Set(['transcribing','thinking','acknowledging','executing','verifying','synthesizing','speaking']);
function phaseLabel(phase){
 return voice.text_only&&['standby','off'].includes(phase)?'TEXT CONVERSATION':PHASE_LABELS[phase]||'READY';
}
function placement(){
 root.dataset.contentFocus=String(!!manager.windows.get(manager.focused)?.maximized);
 root.dataset.phase=manager.windows.size?'working':processOpening?'expanding':'idle';
 const launcher=!secondary&&!processOpening&&![...manager.windows.values()].some(panel=>!panel.minimized);
 if(root.dataset.launcher!==String(launcher)){
  root.dataset.launcher=String(launcher);
  if(launcher)loadLauncherProjects();
 }
 const phase=processOpening?'expanding':['preparing','transcribing','thinking','acknowledging','synthesizing','speaking','error'].includes(voice.phase)?voice.phase:livePhase||voice.phase||'idle';
 orb.setPhase(phase);
 $('#core-state').textContent=phaseLabel(phase);
}
function renderProviderStatus(value){
 const model=$('#runtime-model'),limited=value.codex_availability==='limited';
 const label=value.model==='gpt-6.2-sol'?'Sol 6.2':value.model==='gpt-6-luna'?'Luna':value.model;
 const checking=INTERRUPTIBLE_PHASES.has(value.phase)&&!['transcribing','acknowledging'].includes(value.phase);
 const effort=value.conversation_mode==='auto'&&!checking?'auto':value.reasoning_effort;
 const displayEffort=effort==='none'?'Fast':effort?effort[0].toUpperCase()+effort.slice(1):'';
 const profile=[label,displayEffort].filter(Boolean).join(' · ')||'Codex';
 model.dataset.status=limited?'limited':value.codex_ready?'ready':value.phase==='error'?'offline':'connecting';
 model.textContent=limited?'Codex limit reached':value.codex_ready?profile:value.phase==='error'?'Codex unavailable':'Connecting Codex';
 model.title=value.model||'Codex';
 $('#codex-recovery').hidden=!limited;
 if(limited){
  const retryAt=Number(value.codex_retry_at);
  $('#codex-recovery-text').textContent=retryAt>Date.now()/1000
   ?'Retry after '+new Intl.DateTimeFormat(undefined,{dateStyle:'medium',timeStyle:'short'}).format(retryAt*1000)+', or continue in ChatGPT.'
   :'Retry Codex or open ChatGPT to continue separately.';
 }
 const provider=$('#speech-provider');
 const fallback=!!value.speech_fallback_reason;
 const voiceReady=value.speech_ready||value.voice_ready;
 const speechLabel=fallback?(voiceReady?'Voice · Local fallback':value.audio_preparing?'Voice · Preparing local':'Voice · Local unavailable'):value.speech_provider==='fish'?'Voice · Fish':['pocket','qwen'].includes(value.speech_provider)?'Voice · Local':'';
 provider.hidden=value.text_only||!speechLabel;
 provider.textContent=speechLabel;
 provider.title=fallback?'Fish Audio issue. '+speechLabel:speechLabel;
}
function state(value){
 const previousError=voice.error||voice.audio_error;
 voice=value;
 modeSelect.value=value.conversation_mode||'auto';
 modeSelect.disabled=!value.ready;
 orb.setListening(value.listening&&!value.text_only);
 if(value.audio_preparing&&!value.voice_ready)preparingCaption=true;
 $('#workspace-status').textContent=phaseLabel(value.phase);
 $('#stop-response').hidden=!INTERRUPTIBLE_PHASES.has(value.phase);
 for(const form of document.querySelectorAll('#launcher-compose,.conversation-form'))updateComposerButton(form);
 renderProviderStatus(value);
 const microphone=$('#microphone');
 const canRetry=!value.ready&&!!value.startup_error_component&&value.phase==='error';
 microphone.setAttribute('aria-pressed',String(value.listening));
 microphone.title=canRetry?'Retry ARGOS startup':value.listening?'Mute microphone':'Enable microphone';
 microphone.setAttribute('aria-label',microphone.title);
 microphone.disabled=(!value.ready&&!canRetry)||(value.text_only&&!canRetry);
 root.dataset.voicePhase=value.phase;
 const speaker=$('#voice-output'),muteVoice=$('#mute-voice');
 speaker.disabled=muteVoice.disabled=!!value.text_only;
 speaker.setAttribute('aria-pressed',String(!value.output_muted));
 speaker.title=value.audio_preparing?'Preparing voice…':value.startup_failures?.length?'Retry audio':value.output_muted?'Enable voice output':'Mute voice output';
 speaker.setAttribute('aria-label',speaker.title);
 muteVoice.firstChild.textContent=value.output_muted?'Enable voice output ':'Mute voice output ';
 if(value.error||value.audio_error)caption(value.error||value.audio_error);
 else if(previousError&&$('#subtitle-text').textContent===previousError)caption(value.listening?'I’m listening.':value.text_only?'Text conversation is ready.':'Ready.');
 else if(preparingCaption&&value.ready&&value.voice_ready&&!value.audio_preparing)caption(value.listening?'Say “Argos” when you need me.':'Microphone off.');
 else if(preparingCaption&&value.ready&&['standby','off'].includes(value.phase)){
  const text=value.text_only?'Text conversation is ready.':value.voice_ready?'Voice ready.':value.audio_preparing?'Preparing voice. Text conversation is ready.':'Voice is unavailable. Use the speaker button to retry.';
  caption(text,!!value.audio_preparing&&!value.voice_ready&&!value.text_only);
 }
 placement();
 for(const w of manager.windows.values())if(w.kind==='agents')renderAgents(w);
}
function renderAgents(w){
 const pad=make('div','panel-pad');
 pad.innerHTML='<div class="agents-diagram"><div class="agents-line"></div><div class="agent-node root">ARGOS<small>Voice and workspace</small></div><div class="agent-node a">HERMES<small>Tools and projects</small></div><div class="agent-node b">CODEX<small>Reasoning</small></div></div>';
 const codex=voice.codex_availability==='limited'?'Limit reached':voice.codex_ready?'Ready':voice.components?.codex==='starting'?'Starting':'Pending';
 for(const [name,value] of [['Conversation',voice.ready?'Connected':'Preparing'],['Codex',codex],['Model',voice.model||'Connecting']]){
  const line=make('div','agent-status');
  line.append(make('span','',name),make('b','',value));
  pad.append(line);
 }
 const tasks=[...(activity?.items.values()||[])].filter(row=>row.kind==='task'&&['running','verifying','waiting'].includes(row.state));
 pad.append(make('h2','','Specialist work'));
 if(!tasks.length)pad.append(make('p','note-body','No specialist work is running or waiting.'));
 for(const row of tasks.slice(0,8)){
  const entry=make('button','agent-task');
  entry.append(make('strong','',row.title),make('span','',[row.capability,row.state].filter(Boolean).join(' · ')));
  entry.onclick=()=>openPanel('project',{text:row.project,selected_task:row.task_id});
  pad.append(entry);
 }
 w.body.replaceChildren(pad);
}
function render(w){
 if(w.kind==='notes')return renderNotes(w,{make,openLink:openVaultLink,onSelection:()=>manager.changed()});
 if(w.kind==='terminal')return renderTerminal(w,{make,feed:terminalFeed});
 if(w.kind==='artifact'){const ref=JSON.parse(w.spec.text);const pending=make('p','file-status','Preparing file preview…');w.body.append(pending);return window.argosDesktop.capability(ref.file?{tool:'files',arguments:{action:'preview',path:ref.file}}:{tool:'projects',arguments:{action:'artifact',...ref}}).then(async value=>{w.artifactHash=value.sha256;pending.remove();const view=artifactView(value,{ref,state:w.spec.viewer,onState:value=>{w.spec.viewer=value;manager.changed()},refresh:()=>window.argosDesktop.capability(ref.file?{tool:'files',arguments:{action:'preview',path:ref.file}}:{tool:'projects',arguments:{action:'artifact',...ref}}),onDetach:()=>detachPanel(w.id)});w.body.append(view);w.viewer=view;w.visibility=visible=>view.setVisible(visible);view.setVisible(surfaceVisible&&!w.minimized);w.dispose=()=>view.dispose();await view.ready}).catch(e=>{w.error=e.message;w.body.append(make('p','',e.message))})}
 if(w.kind==='desktop')return renderDesktopControl(w,{make,manager});
 if(w.kind==='project')return renderProjectMap(w,{make,manager});
 if(w.kind==='conversation'){
  const form=make('form','panel-pad conversation-form'),input=make('textarea'),send=make('button','action-button','Send'),answer=make('p','note-body conversation-answer',lastAnswer),status=make('p');
  input.setAttribute('aria-label','Message for ARGOS');input.placeholder='What are we working on?';input.maxLength=12000;
  send.type='submit';status.setAttribute('role','status');answer.setAttribute('aria-live','polite');
  form.append(input,send,status,answer);w.body.append(form);
  bindComposer(form);
  return;

 }

 if(w.kind==='maintenance')return renderMaintenance(w,{make,manager,toast});
 if(w.kind==='storage')return renderStorage(w,{make,manager,toast});
 if(w.kind==='files')return renderFiles(w,{make,manager,openPanel,toast});
 if(w.kind==='document')return renderDocument(w,{make,manager,openPanel,toast});
 if(w.kind==='change')return renderChange(w,{make,manager,toast});
 if(w.kind==='agents'){renderAgents(w);return}
 if(w.kind==='summary'||w.kind==='note'){const pad=make('div','panel-pad');pad.append(make('div','eyebrow-blue',w.kind==='summary'?'ARGOS / CONTEXT':'ARGOS / OBSERVATION'),make('h2','',w.title),make('p','note-body',w.spec.text||lastAnswer||'No content to display yet.'));w.body.append(pad);return}
 if(w.kind==='sources'){const pad=make('div','panel-pad');pad.append(make('div','eyebrow-blue','ARGOS / SOURCES'),make('h2','','Cited sources'));if(w.spec.text){for(const url of [...new Set(w.spec.text.match(/https:\/\/[^\s)>\]]+/g)||[])]){const lines=w.spec.text.split('\n'),at=lines.indexOf(url),label=at>0&&!lines[at-1].startsWith('https://')?lines[at-1]:new URL(url).hostname;const button=make('button','source-link');button.append(make('strong','',label),make('small','',new URL(url).hostname));button.title=url;button.onclick=()=>openPanel(isVideo(url)?'video':'browser',{id:'source-'+Array.from(url).reduce((n,c)=>Math.imul(n^c.charCodeAt(0),16777619),2166136261).toString(16).replace('-','n'),url,title:new URL(url).hostname});pad.append(button)}}else pad.append(make('p','note-body','Sources opened during a task appear here.'));w.body.append(pad);return}
 if(w.kind==='progress'){renderProgress(w,make);return}
 if(w.kind==='browser'||w.kind==='video'){
  const bar=make('form','browser-bar'),back=make('button','','←'),reload=make('button','','↻'),address=make('input');back.type=reload.type='button';back.setAttribute('aria-label','Back');reload.setAttribute('aria-label','Reload');address.type='url';address.value=w.spec.url||'';address.placeholder='https://…';address.setAttribute('aria-label','Page address');bar.append(back,reload,address);
  const host=make('div','browser-host'),preview=make('div','browser-preview'),message=make('div','preview-message',w.spec.url?'Loading page…':'Open a public HTTPS page');w.browserHost=host;w.preview=preview;w.address=address;preview.append(message);host.append(preview);w.body.append(bar,host);
  const navigate=async()=>{w.error=null;if(!address.value)return;if(!window.argosDesktop){toast('The embedded browser requires the ARGOS desktop app.');return}try{await window.argosDesktop.browser({type:'open',id:w.id,url:address.value,kind:w.kind});w.spec.url=address.value;manager.changed();if(w.actor==='user')manager.focus(w.id);manager.syncNative()}catch(e){w.error=e.message;message.textContent=e.message||'Could not open the page.'}};
  bar.onsubmit=e=>{e.preventDefault();navigate()};back.onclick=()=>window.argosDesktop?.browser({type:'back',id:w.id});reload.onclick=()=>window.argosDesktop?.browser({type:'reload',id:w.id});preview.onclick=()=>{manager.focus(w.id);manager.syncNative()};const loading=w.spec.url?navigate():Promise.resolve();w.resizeObserver=new ResizeObserver(()=>manager.syncNative());w.resizeObserver.observe(host);return loading
 }
}
const manager=new WindowManager($('#desktop'),{render,onChange:windows=>{$('#window-count').textContent=String(windows.length).padStart(2,'0')+(windows.length===1?' PANEL':' PANELS');placement()},onSound:kind=>sound.chime(kind),motion});
function openConversationInput(spec,actor){
 const id=spec.id||'conversation',existing=manager.windows.get(id);
 if(existing&&existing.kind!=='conversation')throw Error('Text input is unavailable.');
 if(!existing)manager.open({...spec,id,kind:'conversation',title:'Text conversation'},{actor});
 const panel=manager.windows.get(id);
 if(panel.minimized)manager.restore(id);else manager.focus(id);
 panel.body.querySelector('textarea').focus({preventScroll:true});
 return id;
}
function openPanel(kind,options={},actor='user'){if(kind==='conversation')return openConversationInput(options,actor);return manager.open({id:options.id||(kind==='project'?'project-map':kind),kind,title:{desktop:'Desktop control',project:'Projects',summary:'Conversation context',sources:'Sources',browser:'Browser',video:'Video',files:'Files',storage:'Storage',agents:'Agents',notes:'Persistent notes',maintenance:'Development and updates',note:'Observation',progress:'Status'}[kind]||kind,...options},{actor})}
function openVaultLink(url){
 if(!window.argosDesktop){toast('Open the ARGOS desktop app to use the embedded browser.');return}
 const kind=isVideo(url)?'video':'browser';
 openPanel(kind,{id:'obsidian-'+kind,url});
}
async function loadLauncherProjects(){
 if(!window.argosDesktop||launcherProjectsPending||Date.now()-launcherProjectsLoadedAt<15000)return;
 const list=$('#launcher-project-list'),status=$('#launcher-project-status');
 launcherProjectsPending=true;
 try{
  const result=await window.argosDesktop.capability({tool:'projects',arguments:{action:'list'}});
  const projects=result.projects.slice(-4).reverse();
  list.replaceChildren(...projects.map(project=>{
   const item=make('li'),button=make('button','launcher-project-link',project.name);
   button.type='button';
   button.title=project.name;
   button.append(make('span','launcher-project-arrow','→'));
   button.lastChild.setAttribute('aria-hidden','true');
   button.onclick=()=>openPanel('project',{text:project.id});
   item.append(button);
   return item;
  }));
  status.textContent=projects.length?'':'No registered projects.';
 }catch{
  list.replaceChildren();
  status.textContent='Project list unavailable.';
 }finally{
  launcherProjectsPending=false;
  launcherProjectsLoadedAt=Date.now();
 }
}
activity=new ActivityStream($('#living-activity'),{make,open:openPanel,focus:id=>window.argosDesktop.capability({tool:'workspace',arguments:{action:'focus',id}}).catch(e=>toast(e.message)),onPresence:value=>orb.setProcess(value),onActivity:rows=>{livePhase=rows.some(r=>r.state==='verifying')?'verifying':rows.some(r=>r.state==='running'&&r.kind!=='request')?'executing':rows.some(r=>r.state==='waiting'&&!['manual_start','capacity'].includes(r.waiting_reason))?'waiting_approval':null;placement();for(const w of manager.windows.values())if(w.kind==='agents')renderAgents(w)},onState:item=>{if(item.state==='failed')orb.signal('failed');else if(item.state==='completed')orb.signal('completed')}});
window.ARGOSPresence={metrics:()=>orb.metrics(),activity:()=>[...activity.items.values()],setQuality:value=>{localStorage.setItem('argos-visual-quality',value);quality()}};
window.argosDesktop?.activity().then(value=>activity.consume({type:'activity.snapshot',...value})).catch(()=>{});
let parallaxFrame=0;document.addEventListener('pointermove',e=>{if(parallaxFrame||!motion.enabled||manager.interacting)return;parallaxFrame=requestAnimationFrame(()=>{parallaxFrame=0;root.style.setProperty('--parallax-x',((e.clientX/innerWidth-.5)*5)+'px');root.style.setProperty('--parallax-y',((e.clientY/innerHeight-.5)*5)+'px')})},{passive:true});
window.addEventListener('pagehide',()=>{orb.dispose();motion.dispose();activity.dispose();cancelAnimationFrame(parallaxFrame)});
const artifactLibrary=$('#artifact-library');
function setMenuOpen(open){
 $('#core-menu').hidden=!open;
 for(const selector of ['#core-button','#launcher-toggle'])$(selector).setAttribute('aria-expanded',String(open));
 manager.suspend(open||artifactLibrary.open);
}
function closeMenu(){if(!$('#core-menu').hidden)setMenuOpen(false)}
for(const selector of ['#core-button','#launcher-toggle'])$(selector).onclick=()=>setMenuOpen($('#core-menu').hidden);
document.addEventListener('pointerdown',e=>{if(!e.target.closest('#core-menu, #core-button, #launcher-toggle'))closeMenu()});
for(const button of document.querySelectorAll('[data-panel], [data-shortcut]')){
 button.onclick=()=>{openPanel(button.dataset.panel||button.dataset.shortcut);closeMenu()};
}
$('#obsidian-notes').onclick=async event=>{
 const button=event.currentTarget;
 button.disabled=true;
 try{
  const record=panelRecords.find(panel=>panel.id===OBSIDIAN_TAB);
  if(record&&record.surface!==surfaceId){
   await window.argosDesktop.transferPanel({id:record.id,target:surfaceId,token:record.token});return;
  }
  const open=manager.windows.get(OBSIDIAN_TAB);
  if(open){manager.select(OBSIDIAN_TAB);return;}
  const project=manager.windows.get('project-map')?.spec.text;
  const opened=await window.argosDesktop.capability({tool:'notes',arguments:{action:'vault_show',...(project?{project}:{})}});
  if(opened?.ok===false)throw Error(opened.message||opened.error||'Could not open Obsidian.');
 }catch(error){toast(error.message||'Could not open Obsidian.')}
 finally{button.disabled=false}
};
$('#terminal-tab').onclick=async event=>{
 const button=event.currentTarget;
 button.disabled=true;
 try{
  const record=panelRecords.find(panel=>panel.id===TERMINAL_TAB);
  if(record&&record.surface!==surfaceId){
   await window.argosDesktop.transferPanel({id:record.id,target:surfaceId,token:record.token});return;
  }
  if(manager.windows.has(TERMINAL_TAB))manager.select(TERMINAL_TAB);
  else openPanel('terminal',{title:'Terminal'});
 }catch(error){toast(error.message||'Could not open Terminal.')}
 finally{button.disabled=false}
};
const librarySearch=$('#artifact-library-search'),libraryResults=$('#artifact-library-results'),libraryStatus=$('#artifact-library-status');
let libraryRequest=0;
async function searchArtifactLibrary(){
 const request=++libraryRequest,kind=librarySearch.querySelector('select').value;
 const query=librarySearch.querySelector('input').value.trim();
 libraryResults.replaceChildren();
 libraryStatus.textContent='Searching registered project artifacts…';
 try{
  const result=await window.argosDesktop.capability({tool:'projects',arguments:{action:'artifact_find',kind,query}});
  if(request!==libraryRequest||!artifactLibrary.open)return;
  for(const artifact of result.artifacts){
   const ref=artifact.ref,item=make('li'),button=make('button','artifact-library-item');
   const name=ref.path.split('/').pop();
   button.append(make('strong','',name),make('span','',artifact.project_name+' · '+artifact.title));
   button.title=ref.path;
   button.onclick=async()=>{
    button.disabled=true;
    libraryStatus.textContent='Opening '+name+'…';
    try{
     const opened=await window.argosDesktop.capability({tool:'workspace',arguments:{action:'visual',operation:'present',ref}});
     if(opened?.ok!==true||opened.result?.loaded!==true)throw Error(opened?.error||opened?.result?.error||opened?.message||'The viewer did not load the file.');
     if(request===libraryRequest&&artifactLibrary.open)artifactLibrary.close();
    }catch(error){
     if(request===libraryRequest)libraryStatus.textContent=error.message;
    }finally{button.disabled=false}
   };
   item.append(button);libraryResults.append(item);
  }
  libraryStatus.textContent=result.artifacts.length?(result.truncated?'Refine the search to see more results.':''):'No matching artifacts.';
 }catch(error){
  if(request===libraryRequest&&artifactLibrary.open)libraryStatus.textContent=error.message||'Could not search project artifacts.';
 }
}
function showArtifactLibrary({kind,query}={}){
 closeMenu();
 if(kind==='model'||kind==='diagram')librarySearch.querySelector('select').value=kind;
 if(typeof query==='string')librarySearch.querySelector('input').value=query.slice(0,100);
 if(!artifactLibrary.open)artifactLibrary.showModal();
 manager.suspend(true);
 searchArtifactLibrary();
}
for(const button of document.querySelectorAll('[data-artifact-library]'))button.onclick=()=>showArtifactLibrary();

$('#artifact-library-close').onclick=()=>artifactLibrary.close();
artifactLibrary.addEventListener('close',()=>{
 ++libraryRequest;
 manager.suspend(!$('#core-menu').hidden);
});
librarySearch.onsubmit=event=>{event.preventDefault();searchArtifactLibrary()};
librarySearch.querySelector('select').onchange=searchArtifactLibrary;
$('#clear-workspace').onclick=()=>{window.argosDesktop?.capability({tool:'workspace',arguments:{action:'clear'}}).catch(e=>toast(e.message));closeMenu()};$('#arrange').onclick=()=>manager.arrange();
$('#fullscreen').onclick=()=>window.argosDesktop?window.argosDesktop.fullscreen():document.fullscreenElement?document.exitFullscreen():document.documentElement.requestFullscreen();$('#exit').onclick=()=>window.argosDesktop?.close();
$('#visual-settings').onclick=visualWorkspace({make,toast});$('#hide-workspace').onclick=()=>window.argosDesktop.capability({tool:'workspace',arguments:{action:'visual',operation:'hide'}}).catch(e=>toast(e.message));
async function voiceCommand(payload){if(!window.argosDesktop)return;if(payload.op==='text'&&!payload.request_id)payload={...payload,request_id:crypto.randomUUID().replaceAll('-',''),request_epoch:voice.input_epoch};try{return await window.argosDesktop.voice(payload)}catch{toast('Could not reach the conversation service.')}}
function updateComposerButton(form){
 form.querySelector('button').disabled=!voice.ready||form.dataset.submitting==='true'||!form.querySelector('textarea').value.trim();
}
function bindComposer(form){
 const input=form.querySelector('textarea'),status=form.querySelector('[role=status]');
 let pendingReceipt;
 input.addEventListener('input',()=>updateComposerButton(form));
 if(form.id==='launcher-compose')input.addEventListener('keydown',event=>{
  if(event.key==='Enter'&&!event.shiftKey&&!event.isComposing){
   event.preventDefault();
   form.requestSubmit();
  }
 });
 form.onsubmit=async event=>{
  event.preventDefault();
  const text=input.value.trim();
  if(!text||!voice.ready||form.dataset.submitting==='true')return;
  form.dataset.submitting='true';
  updateComposerButton(form);
  status.textContent='Sending…';
  try{
   if(pendingReceipt?.text!==text){
    pendingReceipt={op:'text',text,request_id:crypto.randomUUID().replaceAll('-',''),request_epoch:voice.input_epoch};
   }
   const result=await voiceCommand(pendingReceipt);
   if(!result){
    const sameRuntime=pendingReceipt.request_epoch===voice.input_epoch;
    status.textContent=sameRuntime?'Could not confirm receipt. Retrying this draft checks the same request.':'ARGOS restarted. Check Activity before resending this draft.';
    return;
   }
   pendingReceipt=undefined;
   if(!result.ok||result.status==='rejected'){
    status.textContent='Request not accepted. Your draft is still here.';
    return;
   }
   if(input.value.trim()===text)input.value='';
   status.textContent='Request received.';
  }finally{
   delete form.dataset.submitting;
   updateComposerButton(form);
  }
 };
 updateComposerButton(form);
}
bindComposer($('#launcher-compose'));
for(const [id,op] of [['retry-codex','retry_codex'],['open-chatgpt','open_chatgpt']]){
 const button=document.getElementById(id);
 button.onclick=async()=>{button.disabled=true;try{await voiceCommand({op})}finally{button.disabled=false}};
}
$('#stop-response').onclick=()=>voiceCommand({op:'interrupt'});
$('#observe-camera').onclick=async()=>{
 closeMenu();
 if(!voice.ready){toast('Wait for the conversation service to be ready.');return}
 await voiceCommand({op:'text',text:'Look through the webcam and describe what I am showing you.'});
};
$('#microphone').onclick=()=>voiceCommand(!voice.ready&&voice.startup_error_component?{op:'retry'}:{op:'listen',enabled:!voice.listening});$('#interrupt-voice').onclick=()=>{voiceCommand({op:'interrupt'});closeMenu()};
function soundButton(){const b=$('#sound');b.setAttribute('aria-pressed',String(sound.enabled));b.title=sound.enabled?'Mute sound effects':'Enable sound effects';b.setAttribute('aria-label',b.title)}
$('#sound').onclick=async()=>{sound.toggle();await sound.unlock();soundButton();if(sound.enabled)sound.chime()};soundButton();function toggleVoice(){voiceCommand(!voice.voice_ready&&!voice.text_only?{op:'retry_audio'}:{op:'output',enabled:voice.output_muted});closeMenu()}$('#mute-voice').onclick=toggleVoice;$('#voice-output').onclick=toggleVoice;
document.addEventListener('keydown',e=>{if(artifactLibrary.open)return;if(e.key==='Escape'&&!e.target.matches('select')){voiceCommand({op:'interrupt'});closeMenu()}if(e.target.matches('input,textarea,select'))return;if(e.altKey&&e.key.toLowerCase()==='a'){e.preventDefault();manager.arrange()}if(e.key==='F11'){e.preventDefault();$('#fullscreen').click()}});
async function runtimeEvent(event){
 if(event.type==='terminal.command'){
  if(!terminalFeed.consume(event)||event.stage!=='started')return;
  if(manager.windows.has(TERMINAL_TAB))manager.select(TERMINAL_TAB);
  else if(!secondary&&!panelRecords.some(panel=>panel.id===TERMINAL_TAB)){
   openPanel('terminal',{title:'Terminal'},'argos');
   manager.select(TERMINAL_TAB);
  }
  return;
 }
 if(event.type==='artifact.library'){if(!secondary)showArtifactLibrary(event);return}
 if(event.type==='voice.notice.delta'){caption(event.text);return}
 if(event.type==='task.result'){if(event.artifacts?.length){toast(event.task_status==='review'?'Result ready for review.':'Result available.');if(!secondary)sound.chime('done')}return}
 if(event.type==='ui.visibility'){visibility(event.visible);return}
 if(event.type?.startsWith('activity.')){activity.consume(event);return}
 if(event.type==='voice.wake'){orb.signal('accepted');if(event.reply)caption(event.reply);return}
 if(event.type==='voice.accepted'||event.type==='voice.received'){orb.signal('accepted');return}
 if(event.type==='voice.interrupted'){orb.setEnergy(0);orb.signal('interrupted');return}
 if(event.type==='voice.input_level'){orb.setEnergy(event.level,'input');return}
 if(event.type==='ui.chime'){sound.chime(event.kind);return}
 if(event.type==='workspace.panels'){reconcile(event);return}
 if(event.type==='viewer.command'){try{const w=manager.windows.get(event.command.id);if(!w?.viewer)throw Error('Viewer unavailable');const result=await w.viewer.command(event.command.operation);await window.argosDesktop.viewerResult({key:event.key,...result})}catch(e){await window.argosDesktop.viewerResult({key:event.key,ok:false,error:e.message})}return}
 if(event.type==='artifact.integrate'){openPanel('artifact',{id:'artifact-'+event.ref.task_id,title:event.ref.path,text:JSON.stringify(event.ref)});return}
 if(event.type==='voice.state'){state(event);return}
 if(event.type==='voice.acknowledgment'){caption(event.text);if(!secondary)sound.chime('open');return}
 if(event.type==='capability.state'){const name=event.tool?.split('.').at(-1),labels={workspace:'Workspace',projects:'Project',apps:'Applications',files:'Files',desktop:'Desktop'};if(labels[name])$('#workspace-status').textContent=labels[name]+' · '+(event.stage==='tool.started'?'working':event.is_error?'needs attention':'verified');return}
 if(event.type==='voice.transcript'){streamText='';caption('You · '+event.text);return}
 if(event.type==='voice.delta'){streamText+=event.text;caption(streamText);return}
 if(event.type==='voice.answer'){lastAnswer=event.text;caption(event.text);document.querySelectorAll('.conversation-answer').forEach(el=>el.textContent=event.text);return}
 if(event.type==='voice.caption'){if(event.startup&&voice.ready&&voice.voice_ready&&!voice.audio_preparing)return;caption(event.text,!!event.startup);return}
 if(event.type==='voice.level'){orb.setEnergy(event.level,'output');if(surfaceVisible)sound.bars.forEach((bar,i)=>bar.style.height=(3+event.level*17*(.3+.7*Math.sin((i+1)*Math.PI/14)))+'px');return}
 if(['process.started','process.update','process.source','process.completed','process.cancelled','process.failed'].includes(event.type)){
  const old=processes.get(event.id)||{sources:[],selected_sources:0,opened_windows:0};
  const next={...old,...event,phase:event.type==='process.completed'?'completed':event.type==='process.cancelled'?'cancelled':event.type==='process.failed'?'failed':old.phase||'running'};
  if(event.type==='process.started'){
   next.sources=[];next.phase='running';next.selected_sources=0;next.opened_windows=0;
   processOpening=true;placement();clearTimeout(processTimer);processTimer=setTimeout(()=>{processOpening=false;placement()},650);
  }
  if(event.source){
   const sources=[...old.sources],index=sources.findIndex(s=>s.url===event.source.url),source={...event.source,stage:event.stage};
   if(index<0)sources.push(source);else sources[index]=source;next.sources=sources;
   const en=next.language==='en';next.status=event.stage==='opening'?(en?'Opening source…':'Abriendo fuente…'):event.stage==='opened'?(en?'Source window opened':'Fuente abierta'):event.stage==='found'?(en?'Sources arriving':'Recibiendo fuentes'):(en?'Source selected':'Fuente seleccionada');
  }
  processes.set(event.id,next);
  // A cancelled or cleared process must not recreate its old panel.
  let w=manager.windows.get(event.id);
  if(event.type==='process.started'){
   openPanel('progress',{id:event.id,title:event.title||'Process',status:next.status,process:next},'argos');w=manager.windows.get(event.id);manager.arrange({automatic:true});
  }
  if(w)updateProgress(w,next,make);
  if(next.phase==='completed'&&old.phase==='running'&&!secondary)sound.chime('done');
  if(next.phase!=='running'){processOpening=false;clearTimeout(processTimer);placement()}
  return;
 }
 if(event.type==='context.compaction'){caption(event.stage==='started'?(event.language==='en'?'Organising conversation context…':'Organizando el contexto de conversación…'):'');return}

 if(event.type==='maintenance.changed'){for(const w of manager.windows.values())if(w.kind==='maintenance'){clearTimeout(w.refreshTimer);w.refreshTimer=setTimeout(()=>w.refresh?.(),500)}return}
 if(event.type==='app.restart'){window.argosDesktop?.close();return}
 if(event.type==='app.close'){window.argosDesktop?.close();return}
 if(event.type==='files.progress'){for(const w of manager.windows.values())if(w.kind==='files'||w.kind==='change'){const status=w.body.querySelector('.file-status');if(status)status.textContent='Copying '+event.name+' · '+(event.bytes/1048576).toFixed(1)+' / '+(event.total_bytes/1048576).toFixed(1)+' MiB'}return}
 if(event.type==='files.changed'){for(const w of manager.windows.values())if(w.kind==='files')w.refresh?.();return}
 if(event.intent){let error;try{if(event.intent.type==='workspace.clear'){if(event.intent.global!==false){clearTimeout(processTimer);processOpening=false;processStatus='';}for(const id of event.intent.ids||[...processes.keys()])processes.delete(id)}const actor=event.actor==='user'?'user':'argos';const id=event.intent.type==='window.open'&&event.intent.kind==='conversation'?openConversationInput(event.intent,actor):manager.apply(event.intent,{actor});if(event.intent.type==='workspace.clear')await id;if(event.intent.type==='window.open'){const w=manager.windows.get(id);await w?.ready;if(w?.error)throw Error(w.error);if(!['files','document','change','conversation'].includes(w?.kind))manager.arrange({automatic:true})}placement()}catch(e){error=String(e);toast('Could not update the panel.')}if(event.request_id)await reportWorkspace({ack:event.request_id,...(error?{error}:{})});}
}
let snapshotTimer,panelReady=false,panelSync=false,panelRevision=0,surfaceId='main',panelRecords=[];
function localPanels(){return manager.snapshot().map(row=>{const w=manager.windows.get(row.id);return {...row,spec:JSON.parse(JSON.stringify(w.spec)),viewer:w.spec.viewer||{},userAdjusted:!!w.userAdjusted,pinned:!!w.pinned,...(w.load_id?{load_id:w.load_id}:{}),...(w.previous?{previous:w.previous}:{})}})}
function reportWorkspace(extra={}){clearTimeout(snapshotTimer);if(!panelReady||panelSync)return;return window.argosDesktop?.workspaceState({windows:manager.snapshot(),panels:localPanels(),revision:panelRevision,...(!secondary?{feedback_audio:sound.snapshot()}:{}),...extra}).catch(e=>toast(e.message))}
async function detachPanel(id,display){await reportWorkspace();const visual=(await window.argosDesktop.capability({tool:'workspace',arguments:{action:'visual',operation:'inspect'}})).visual;const current=surfaceId==='main'?visual.main.display:visual.surfaces.find(s=>s.id===surfaceId)?.display;const selected=display||visual.displays.find(d=>d.key!==current)?.key||visual.displays[0].key;return window.argosDesktop.transferPanel({id,display:selected})}
function reconcile(value){let added=false;panelSync=true;surfaceId=value.surface;presence(value.presence||{surface:'main'},surfaceId);panelRevision=value.revision;panelRecords=value.panels;const ours=value.panels.filter(p=>p.surface===surfaceId);for(const w of [...manager.windows.values()])if(w.kind!=='change'&&!ours.some(p=>p.id===w.id))manager.close(w.id);for(const p of ours){const existing=manager.windows.get(p.id);if(existing&&['note','summary'].includes(p.kind)&&p.spec?.text!==existing.spec.text)manager.open({id:p.id,kind:p.kind,text:p.spec.text},{actor:'argos'});if(p.load_id&&manager.windows.has(p.id)&&manager.windows.get(p.id).load_id!==p.load_id)manager.close(p.id);if(!manager.windows.has(p.id)){added=true;manager.open({...p.spec,id:p.id,kind:p.kind,title:p.title,x:p.x,y:p.y,width:p.width,height:p.height,pinned:!!p.pinned,viewer:p.viewer||p.spec.viewer},{actor:p.actor});const w=manager.windows.get(p.id);w.load_id=p.load_id;w.userAdjusted=!!p.userAdjusted||!!p.maximized;if(p.minimized)manager.minimize(p.id);if(p.maximized){manager.maximize(p.id);if(p.previous)w.previous=p.previous}if(p.load_id)Promise.resolve(w.ready).then(()=>window.argosDesktop.panelLoaded({id:p.id,load_id:p.load_id,ok:!w.error,error:w.error,sha256:w.artifactHash})).catch(e=>window.argosDesktop.panelLoaded({id:p.id,load_id:p.load_id,ok:false,error:e.message}));}}if(added)manager.arrange({automatic:true});panelSync=false;renderTabs();if(added)setTimeout(()=>reportWorkspace(),100)}
function renderTabs(){
 const tabs=$('#panel-tabs');
 for(const button of tabs.querySelectorAll('[data-panel-id]')){
  if(!panelRecords.some(panel=>panel.id===button.dataset.panelId))button.remove();
 }
 for(const panel of panelRecords){
  if(panel.id===OBSIDIAN_TAB||panel.id===TERMINAL_TAB)continue;
  let button=[...tabs.children].find(button=>button.dataset.panelId===panel.id);
  if(!button){button=make('button');button.dataset.panelId=panel.id;tabs.append(button)}
  button.textContent=panel.title;
  button.draggable=panel.kind!=='change';
  button.title=panel.surface===surfaceId?'On this display':'Bring to this display';
  button.onclick=async()=>{
   if(panel.surface!==surfaceId)await window.argosDesktop.transferPanel({id:panel.id,target:surfaceId,token:panel.token});
   manager.select(panel.id);
  };
  button.ondragstart=event=>{
   event.dataTransfer.setData('application/x-argos-panel',JSON.stringify({id:panel.id,token:panel.token}));
   event.dataTransfer.effectAllowed='move';
  };
 }
 syncTabSelection();
}
function syncTabSelection(){
 $('#obsidian-notes').setAttribute('aria-pressed',String(manager.focused===OBSIDIAN_TAB));
 $('#terminal-tab').setAttribute('aria-pressed',String(manager.focused===TERMINAL_TAB));
 for(const button of $('#panel-tabs').querySelectorAll('[data-panel-id]')){
  button.setAttribute('aria-pressed',String(manager.focused===button.dataset.panelId));
 }
}
$('#desktop').addEventListener('dragover',e=>{if([...e.dataTransfer.types].includes('application/x-argos-panel')){e.preventDefault();e.dataTransfer.dropEffect='move'}});
$('#desktop').addEventListener('drop',async e=>{e.preventDefault();try{const data=JSON.parse(e.dataTransfer.getData('application/x-argos-panel'));await window.argosDesktop.transferPanel({...data,target:surfaceId})}catch(error){toast(error.message)}});
const originalChange=manager.onChange;manager.onChange=windows=>{originalChange(windows);syncTabSelection();if(!panelSync){clearTimeout(snapshotTimer);snapshotTimer=setTimeout(()=>reportWorkspace(),100)}};
window.argosDesktop?.onRuntimeEvent(runtimeEvent);
window.argosDesktop?.panelsState().then(value=>{reconcile(value);panelReady=true;reportWorkspace()});setInterval(()=>reportWorkspace(),15000);
window.argosDesktop?.onBrowserEvent(event=>{if(event.type==='source-open'){openPanel(isVideo(event.url)?'video':'browser',{url:event.url});return}const w=manager.windows.get(event.id);if(!w)return;const status=w.preview.querySelector('.preview-message');if(event.url){w.address.value=event.url;manager.changed()}if(event.snapshot){let img=w.preview.querySelector('img');if(!img){img=make('img');img.alt='Page in the background';w.preview.prepend(img)}img.src=event.snapshot;status.textContent='Click to interact'}if(event.error){status.textContent='Could not load the page.';window.argosDesktop?.diagnostic({component:'browser',message:'Page load failed for workspace panel '+event.id+' (code '+String(event.error_code??'unknown')+')'}).catch(()=>{})}if(event.ready){status.textContent='Click to interact';manager.syncNative()}});
if(window.argosDesktop){if(!new URLSearchParams(location.search).has('surface'))sound.unlock().then(()=>sound.chime()).catch(()=>{});window.argosDesktop.voiceState().then(value=>{state(value);if(value.ready&&(value.voice_ready||value.text_only)&&!value.error&&!value.audio_error)caption(value.text_only?'Text conversation is ready.':value.listening?'Say “Argos” when you need me.':'Microphone off.');localStorage.removeItem('argos-voice-output-muted')}).catch(()=>state({phase:'error',ready:false,listening:false,error:'The conversation service is offline.'}))}
else state({phase:'off',ready:false,listening:false,error:'Open the ARGOS desktop application to use voice conversation.'});
function updateClock(){
 $('#clock').textContent=new Date().toLocaleTimeString(undefined,{hour:'2-digit',minute:'2-digit',hour12:false});
}
updateClock();
setInterval(updateClock,1000);
window.ARGOSWorkspace={detachPanel,localPanels,surface:()=>surfaceId,openPanel,snapshot:()=>manager.snapshot(),apply:intent=>manager.apply(intent,{actor:'argos'}),phase:()=>root.dataset.phase,voiceState:()=>voice,soundState:()=>secondary?{enabled:false,context:null}:sound.snapshot(),clear:()=>manager.clear()};

window.addEventListener('error',e=>window.argosDesktop?.diagnostic({component:'renderer',message:String(e.message||'Renderer error').slice(0,800)}).catch(()=>{}));
window.addEventListener('unhandledrejection',e=>window.argosDesktop?.diagnostic({component:'renderer',message:String(e.reason?.message||e.reason||'Unhandled promise').slice(0,800)}).catch(()=>{}));
