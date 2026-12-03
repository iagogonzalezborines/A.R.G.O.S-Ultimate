"""Real scoped AT-SPI draft edits and revocation on a disposable GTK window only."""
import json,os,subprocess,sys,tempfile,time
from pathlib import Path
P=Path(__file__).resolve().parents[1];sys.path[:0]=[str(P),str(P/'ui-workbench')]
from runtime.desktop import Desktop

def main():
 work=Path(tempfile.mkdtemp(prefix='argos-standing-'));config=json.loads((P/'installation.json').read_text());config['desktop']['state']=str(work/'scopes');file=work/'installation.json';file.write_text(json.dumps(config))
 d=Desktop(lambda e:None,config_path=file);report={'checks':[],'physical_input_sent':False,'real_user_apps_modified':False};child=None
 def check(name,ok):report['checks'].append({'name':name,'ok':bool(ok)});print(name,bool(ok),flush=True);assert ok,name
 try:
  env={**d.env,'NO_AT_BRIDGE':'0','GDK_BACKEND':'wayland','GTK_MODULES':'gail:atk-bridge'}
  child=subprocess.Popen(['/usr/bin/python3',str(P/'desktop/qa_semantic_app.py'),str(work/'receiver')],env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
  candidate=None
  for _ in range(60):
   found=[w for w in d.request({'action':'discover'})['windows'] if w['pid']==child.pid and w.get('accessible')]
   if found:candidate=found[0];break
   time.sleep(.15)
  check('native fixture discovered and accessibility mapped',candidate is not None)
  pending=d.request({'action':'select','candidate':candidate['candidate']});check('initial read consent is concrete',pending['status']=='needs_approval')
  v=d.request({'action':'confirm','proposal_id':pending['proposal_id'],'approve':True},user=True);scope=v['scope']
  again=next(w for w in d.request({'action':'discover'})['windows'] if w['pid']==child.pid)
  reused=d.request({'action':'select','candidate':again['candidate']});check('authorized app reuses scope without another prompt',reused['scope']==scope)
  control=next(e for e in reused['elements'] if e['name']=='Draft' and 'replace_text' in e['actions'])
  proposal=d.request({'action':'grant','scope':scope,'snapshot':reused['snapshot'],'controls':[{'ref':control['ref'],'operation':'replace_text'}],'persistent':True})
  denied=False
  try:d.request({'action':'confirm','proposal_id':proposal['proposal_id'],'approve':True})
  except PermissionError:denied=True
  check('model cannot approve standing access',denied)
  permission=d.request({'action':'confirm','proposal_id':proposal['proposal_id'],'approve':True},user=True)['permission']
  for text in ['First harmless draft.','Second harmless draft.','Final unsent draft.']:
   v=d.request({'action':'observe','scope':scope});ref=next(e['ref'] for e in v['elements'] if e['name']=='Draft')
   job=d.request({'action':'prepare','scope':scope,'snapshot':v['snapshot'],'ref':ref,'operation':'replace_text','text':text})
   check('standing draft executes without repeated approval: '+text,job.get('state') in {'running','completed'})
   d.jobs[job['id']]['done'].wait(14);result=d.request({'action':'status','job':job['id']});check('actual draft verified',result['state']=='completed' and result.get('verified_text'))
  d.release(d.scope(scope));d=Desktop(lambda e:None,config_path=file)
  candidate=next(w for w in d.request({'action':'discover'})['windows'] if w['pid']==child.pid)
  recovered=d.request({'action':'select','candidate':candidate['candidate']});scope=recovered['scope']
  check('standing permission survives backend recreation without another prompt',recovered.get('ready'))
  events=json.loads((work/'receiver/events.json').read_text());check('no keyboard, pointer or submit events',events['keys']==events['buttons']==events['motion']==events['applied']==0)
  v=d.request({'action':'observe','scope':scope});button=next(e for e in v['elements'] if e['name']=='Apply draft')
  denied=False
  try:d.request({'action':'grant','scope':scope,'snapshot':v['snapshot'],'controls':[{'ref':button['ref'],'operation':'click'}]})
  except PermissionError:denied=True
  check('draft grant cannot silently expand to submit-like buttons',denied)
  d.request({'action':'revoke','permission':permission},user=True)
  denied=False
  try:d.request({'action':'observe','scope':scope})
  except PermissionError:denied=True
  check('revocation invalidates the active scope',denied)
  current=next(w for w in d.request({'action':'discover'})['windows'] if w['pid']==child.pid)
  check('revoked access is not silently reacquired',d.request({'action':'select','candidate':current['candidate']})['status']=='needs_approval')
  report['passed']=True
 finally:
  for scope in d.scopes.values():d.release(scope)
  if child is not None and child.poll() is None:child.terminate();child.wait(timeout=3)
  output=P/'reports/desktop-standing-acceptance.json';output.write_text(json.dumps(report,indent=2)+'\n')
if __name__=='__main__':main()
