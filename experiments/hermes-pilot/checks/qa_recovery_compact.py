"""Explicit native compaction over the existing adapter; disposable native sessions only."""
import asyncio,json,subprocess,sys,urllib.request,uuid
from pathlib import Path
P=Path(__file__).resolve().parents[1]
assert str(P).startswith('/tmp/argos-desktop-qa/')
sys.path[:0]=[str(P),str(P/'ui-workbench')]
from runtime.conversation import Worker
from pilot import sandbox,PYTHON
async def main():
 report={'session':'argos-recovery-long-context','microphone':False,'speakers':False};log=open(P/'reports/compact-broker.log','w')
 host=subprocess.Popen(['/usr/bin/python3',str(P/'ui-workbench/server.py'),'--no-capture','--port','42729','--session','argos-maintenance-broker'],stdout=log,stderr=log)
 cmd=sandbox([PYTHON,P/'checks/desktop_runtime.py',report['session']],network=True);i=cmd.index('--chdir');cmd[i:i]=['--ro-bind',str(P/'private/workspace.sock'),'/run/argos-workspace.sock']
 worker=Worker(cmd,prefix=b'ARGOS_JSON ',name='codex',startup_timeout=45);events=[]
 async def event(value):
  if value.get('event')=='context.compaction':events.append({'stage':value['stage']})
 try:
  for _ in range(100):
   try:urllib.request.urlopen('http://127.0.0.1:42729/health',timeout=1);break
   except Exception:await asyncio.sleep(.1)
  ready=await worker.start();report['ready']={k:ready.get(k) for k in ('startup_seconds','session_resumed','registered_mcp_tools','model_turns_during_startup')};print('native ready',True,flush=True)
  text='What collection name and import choice did I specify earlier? Use only this conversation. No tools or changes.'
  report['before']=await worker.call({'text':text,'language':'en','request_id':uuid.uuid4().hex},on_event=event)
  report['invalid']=await worker.call({'op':'compact','text':'not permitted'},on_event=event);assert not report['invalid']['ok']
  report['compact']=await worker.call({'op':'compact'},on_event=event);report['events']=events;print('compaction',report['compact'],flush=True)
  report['after']=await worker.call({'text':text,'language':'en','request_id':uuid.uuid4().hex},on_event=event)
  report['passed']=report['compact'].get('ok') and all('cedar' in report[k].get('speech','').lower() and 'read-only' in report[k].get('speech','').lower() for k in ('before','after'))
 except BaseException as error:report['failure']={'category':type(error).__name__,'diagnostics':getattr(error,'diagnostics',{})};print(report['failure'],flush=True)
 finally:
  await worker.close();host.terminate();host.wait(timeout=10);log.close();(P/'reports/recovery-native-compact.json').write_text(json.dumps(report,indent=2)+'\n');print('passed',report.get('passed'),flush=True)
asyncio.run(main())
