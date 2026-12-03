"""Compact MCP mutation receipts; detailed inspection remains explicit and unchanged."""
def compact(tool,args,value):
 if not isinstance(value,dict):return value
 if value.get('error') and not any(k in value for k in ('windows','visual','body','runs')):return value
 action=args.get('action');result=dict(value)
 if tool=='desktop' and action in {'discord_find','discord_send'}:
  return {k:result[k] for k in ('ok','id','job','state','status','result','seconds','duplicate','replay_allowed','interaction_mode','error') if k in result}
 if tool=='projects' and action=='catalog' and isinstance(result.get('capabilities'),list):
  # General needs availability and outcomes, not toolchain installation paths,
  # pinned revisions or an admission memory floor mistaken for a runtime quota.
  result['capabilities']=[{k:r[k] for k in ('id','purpose','available','status','reason','outputs','executor','permissions') if k in r} for r in result['capabilities']]
 if tool=='workspace' and action not in {'inspect','research_sources','research_result'} and not (action=='visual' and args.get('operation')=='inspect'):
  if isinstance(result.get('windows'),list):
   result['window_count']=len(result['windows'])
   result['windows']=[{k:w[k] for k in ('id','kind','surface','x','y','width','height','minimized','maximized','pinned','viewer_state') if k in w} for w in result['windows']]
  if isinstance(result.get('visual'),dict):result['visual']={k:v for k,v in result['visual'].items() if k in {'main','hidden','main_visible','surfaces','backend'}}
  result['inspection']='workspace.inspect returns full current inventory when needed'
 if tool in {'projects','adaptive'} and action in {'task_create','dispatch','task_update','dependency','adaptive'}:
  for key in ('body','comments','events','controller_evidence'):result.pop(key,None)
  if isinstance(result.get('runs'),list):result['runs']=[{k:r[k] for k in ('id','status','outcome','ended_at') if k in r} for r in result['runs'][-2:]]
  if isinstance(result.get('task'),dict):result['task']=compact(tool,{'action':'task_create'},result['task'])
  result['inspection']='projects.task retrieves the canonical brief and evidence when needed'
 return result
