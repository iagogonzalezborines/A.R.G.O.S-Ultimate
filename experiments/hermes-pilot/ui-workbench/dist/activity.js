const STATES={queued:'QUEUED',running:'RUNNING',waiting:'WAITING',verifying:'VERIFYING',completed:'COMPLETE',failed:'NEEDS ATTENTION',cancelled:'INTERRUPTED',unknown:'UNCONFIRMED'};
const ended=s=>['completed','failed','cancelled'].includes(s);
export class ActivityStream {
 constructor(root,{make,open,focus,onState,onActivity,onPresence}){Object.assign(this,{root,make,open,focus,onState,onActivity,onPresence});this.items=new Map();this.expanded=false;this.nativeChecked=false;this.visible=true;this.pending=false;this.button=root.querySelector('#activity-toggle');this.list=root.querySelector('#activity-items');this.empty=root.querySelector('#activity-empty');this.button.onclick=()=>{this.expanded=!this.expanded;this.render()};root.querySelector('#activity-close').onclick=()=>{this.expanded=false;this.render()};this.render()}
 consume(event){
  if(event.presence)this.onPresence?.(event.presence);
  if(event.type==='activity.snapshot'){this.nativeChecked=!!event.native_checked;this.items.clear();for(const item of event.items||[])this.update(item,false);this.schedule();return}
  if(event.type==='activity.updated')this.update(event.item);
  if(event.type==='artifact.ready')this.update({id:'artifact-'+event.panel,kind:'artifact',title:event.title||'Artifact',state:event.ok?'completed':'failed',detail:event.ok?'Viewer loaded':event.error||'Could not load the viewer',panel:event.panel,source:'actual isolated viewer acknowledgment'});
 }
 update(item,schedule=true){if(!item||typeof item.id!=='string'||!STATES[item.state])return;const previous=this.items.get(item.id);this.items.set(item.id,{...previous,...item});if(this.items.size>64)this.items.delete(this.items.keys().next().value);if(schedule)this.schedule();if(schedule&&previous&&previous.state!==item.state)this.onState?.(item)}
 schedule(){if(this.pending||!this.visible||document.hidden)return;this.pending=true;queueMicrotask(()=>{this.pending=false;if(this.visible&&!document.hidden)this.render()})}
 setVisible(value){this.visible=!!value;if(this.visible)this.schedule()}
 render(){
  const all=[...this.items.values()],active=all.filter(r=>!ended(r.state)),failed=all.filter(r=>r.state==='failed'),list=all.slice().sort((a,b)=>Number(ended(a.state))-Number(ended(b.state))||(b.updated_at||0)-(a.updated_at||0));
  this.root.dataset.expanded=String(this.expanded);this.button.setAttribute('aria-expanded',String(this.expanded));this.button.querySelector('.activity-total').textContent=String(active.length).padStart(2,'0');const executing=active.some(r=>['running','verifying'].includes(r.state));this.button.querySelector('.activity-caption').textContent=executing?'Work in progress':active.length?'Pending work':failed.length?'Needs attention':'Activity';this.root.dataset.busy=String(executing);this.root.dataset.hasFailures=String(failed.length>0);
  const signal=this.root.querySelector('#activity-signal');signal.textContent=active.length?(active.find(r=>r.kind==='task')||active[0]).title:'';signal.hidden=!active.length;
  this.empty.textContent=all.length?'':this.nativeChecked?'No activity yet.':'Waiting for the work queue.';this.list.replaceChildren();
  this.onActivity?.(active);if(!this.expanded)return;
  for(const row of list.slice(0,24)){
   const item=this.make('article','activity-entry');item.dataset.activity=row.id;item.dataset.state=row.state;const head=this.make('div','activity-entry-head'),title=this.make('strong','',row.title),label=this.make('span','activity-state',STATES[row.state]);head.append(title,label);item.append(head,this.make('p','',row.detail||''));
   if(row.capability)item.append(this.make('small','activity-capability',row.capability));
   if(row.sources!==undefined)item.append(this.make('small','',`${row.sources} sources selected`));
   if(row.panel){const b=this.make('button','activity-link','Show in workspace ↗');b.onclick=()=>this.focus(row.panel);item.append(b)}
   if(row.kind==='request'&&row.public_result){const b=this.make('button','activity-link','Read reply ↗');b.onclick=()=>this.open('note',{id:row.id,title:'ARGOS reply',text:row.public_result});item.append(b)}
   if(row.project&&row.task_id){const b=this.make('button','activity-link','Open task ↗');b.onclick=()=>this.open('project',{id:'project-map',text:row.project,selected_task:row.task_id});item.append(b);
    for(const path of row.artifacts||[]){const a=this.make('button','activity-link artifact-link',path);a.onclick=async()=>{a.disabled=true;try{await window.argosDesktop.capability({tool:'workspace',arguments:{action:'visual',operation:'present',ref:{project:row.project,task_id:row.task_id,path}}})}catch(e){item.append(this.make('p','',e.message))}finally{a.disabled=false}};item.append(a)}
   }
   this.list.append(item);
  }
 }
 dispose(){this.items.clear();this.root.replaceChildren()}
}
