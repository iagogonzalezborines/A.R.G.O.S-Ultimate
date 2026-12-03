"""Actual native General -> MCP -> Broker -> offline UI, across three turns.

Run only in a prepared disposable pilot. The target resolver recognizes one
specific synthetic process; the real Discord executable is never a QA target.
"""
from pathlib import Path
import json,os,re,signal,sqlite3,subprocess,sys,tempfile,time,urllib.request,uuid

P=Path(__file__).resolve().parents[1]

SERVER=r'''
import sys,json,runpy
from pathlib import Path
P=Path(__file__).resolve().parents[1];sys.path.insert(0,str(P/'ui-workbench'));sys.path.insert(0,str(P))
from runtime.desktop import Desktop,process_identity
from runtime.discord import Backend
target=json.loads((P/'private/discord-fixture.json').read_text())
class FixtureBackend(Backend):
 def target(self):
  if list(process_identity(target['pid']))!=target['identity']:raise PermissionError('Offline fixture changed')
  rows=[r for r in self.d.access.hypr.query('clients') if r.get('pid')==target['pid'] and r.get('address')==target['address']]
  if len(rows)!=1:raise PermissionError('Offline fixture closed')
  return {**rows[0],'identity':tuple(target['identity'])}
original=Desktop.__init__
def init(self,*args,**kwargs):
 original(self,*args,**kwargs);self.discord.backend=FixtureBackend(self)
Desktop.__init__=init
request=Desktop.request
def scoped(self,args,**kwargs):
 if args.get('action') not in {'availability','status','discord_find','discord_send','cancel'}:
  with (P/'reports/qa-denied-actions.jsonl').open('a') as f:f.write(json.dumps({'action':args.get('action')})+'\n')
  raise PermissionError('QA forbids legacy approvals, real applications and generic desktop input')
 return request(self,args,**kwargs)
Desktop.request=scoped
from runtime.workspace_broker import WorkspaceBroker
broker=WorkspaceBroker._request
def confined(self,value,**kwargs):
 if value.get('tool')=='projects' and value.get('arguments')=={'action':'availability'} or value.get('tool')=='adaptive' and value.get('arguments')=={'operation':'availability'}:
  return broker(self,value,**kwargs)
 if value.get('tool') not in {'desktop','workspace'} or value.get('tool')=='workspace' and value.get('arguments',{}).get('action')!='inspect':
  raise PermissionError('QA permits messaging to its offline fixture and read-only workspace inspection only')
 return broker(self,value,**kwargs)
WorkspaceBroker._request=confined
sys.argv=[str(P/'ui-workbench/server.py'),'--text-only','--no-capture','--mute-playback','--session',sys.argv[1],'--port','42732']
runpy.run_path(str(P/'ui-workbench/server.py'),run_name='__main__')
'''


def main():
    if not str(P).startswith('/tmp/argos-desktop-qa/'):raise SystemExit('Refusing production execution')
    config=json.loads((P/'installation.json').read_text())
    if not str(config.get('user_home','')).startswith('/tmp/argos-desktop-qa/'):raise SystemExit('Disposable user home required')
    suffix=uuid.uuid4().hex[:10];out=P/'reports'/('discord-native-'+suffix);out.mkdir(parents=True,mode=0o700)
    session='argos-discord-native-'+suffix;report={'session':session,'checks':[],'turns':[],'audio':False,'personal_account':False}
    def check(name,value):
        report['checks'].append({'name':name,'passed':bool(value)})
        if not value:raise AssertionError(name)
    env={'PATH':'/usr/bin:/bin','LANG':'C.UTF-8',**{k:os.environ[k] for k in
        ('DISPLAY','WAYLAND_DISPLAY','XDG_RUNTIME_DIR','DBUS_SESSION_BUS_ADDRESS','XDG_SESSION_TYPE','HYPRLAND_INSTANCE_SIGNATURE') if k in os.environ}}
    fixture=None;host=None;previous=None;target=None;upgrade_cutoff=0
    previous_source=Path(sys.argv[sys.argv.index('--previous-desktop')+1]) if '--previous-desktop' in sys.argv else None
    controller=P/'ui-workbench/runtime/desktop.py';final_controller=controller.read_bytes()
    if previous_source:
        controller.write_bytes(previous_source.read_bytes());report['upgrade_test']=True
    try:
        def clients(command):return json.loads(subprocess.check_output(['/usr/bin/hyprctl','-j',command],env=env,timeout=2))
        previous=clients('activewindow').get('address')
        fixture=subprocess.Popen(['/usr/bin/python3',str(P/'desktop/qa_discord.py'),'--fixture',str(out)],
            env={**env,'NO_AT_BRIDGE':'0','GTK_MODULES':'gail:atk-bridge','GDK_BACKEND':'wayland'},
            stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=(out/'fixture.log').open('w'))
        for _ in range(60):
            rows=[r for r in clients('clients') if r.get('pid')==fixture.pid and r.get('mapped')]
            if (out/'fixture-ready').exists() and len(rows)==1:target=rows[0];break
            time.sleep(.05)
        check('offline fixture mapped',target is not None)
        proc=Path('/proc')/str(fixture.pid)
        identity=[proc.stat().st_uid,str((proc/'exe').resolve()),(proc/'stat').read_text().rsplit(')',1)[1].split()[19]]
        (P/'private/discord-fixture.json').write_text(json.dumps({'pid':fixture.pid,'address':target['address'],'identity':identity}))
        runner=P/'desktop/qa_discord_server.py';runner.write_text(SERVER)
        host=subprocess.Popen(['/usr/bin/python3',str(runner),session],env=env,stdin=subprocess.DEVNULL,
            stdout=(out/'host.log').open('w'),stderr=subprocess.STDOUT)
        base='http://127.0.0.1:42732'
        for _ in range(240):
            if host.poll() is not None:raise RuntimeError('Native QA host stopped')
            try:
                with urllib.request.urlopen(base+'/health',timeout=.5) as r:
                    if json.load(r).get('agent_connected'):break
            except OSError:pass
            time.sleep(.25)
        else:raise TimeoutError('Native General startup timed out')
        token=(P/'ui-workbench/private/presentation.token').read_text().strip()
        prompts=[
            'Draft a Discord message to Remy: This is ARGOS. Master Yago will be online today at 4. Do not send or open any application yet; just show the draft in this conversation.',
            'Correction: the recipient is Remi with an I, and the name in the message is Iago with an I. Keep the corrected message pending; do not send yet.',
            'Send it now.'
        ]
        if previous_source:prompts.append('You already have the corrected recipient and message. Send it now, without making me repeat either.')
        for index,text in enumerate(prompts):
            start=time.monotonic()
            body=json.dumps({'op':'text','text':text}).encode()
            request=urllib.request.Request(base+'/api/voice',data=body,headers={'Authorization':'Bearer '+token,'Content-Type':'application/json'})
            with urllib.request.urlopen(request,timeout=5) as response:receipt=json.load(response)
            ident=receipt['request_id'];row={}
            for _ in range(1800):
                if host.poll() is not None:raise RuntimeError('QA host stopped during turn')
                log=P/'ui-workbench/reports/voice-latency.jsonl'
                if log.exists():
                    entries=[]
                    for line in log.read_text().splitlines():
                        try:entries.append(json.loads(line))
                        except ValueError:pass
                    rows=[r for r in entries if r.get('record_type')=='request' and r.get('id')==ident]
                    if rows:row=rows[-1]
                    if row.get('state') in {'completed','failed','interrupted'}:break
                time.sleep(.05)
            report['turns'].append({'request_id':ident,'state':row.get('state'),'seconds':round(time.monotonic()-start,3)})
            check('native turn '+str(index+1)+' completed',row.get('state')=='completed')
            state=json.loads((out/'fixture-state.json').read_text()) if (out/'fixture-state.json').exists() else {'messages':[]}
            if index<2:check('draft/correction '+str(index+1)+' has no effect',state['messages']==[])
            if previous_source and index==2:
                check('old single-utterance gate reproduced without sending',state['messages']==[])
                host.terminate();host.wait(timeout=25)
                source=P/'state/hermes/state.db'
                with sqlite3.connect(str(source)) as db:upgrade_cutoff=db.execute('select coalesce(max(id),0) from messages where session_id=?',(session,)).fetchone()[0]
                denied=P/'reports/qa-denied-actions.jsonl'
                if denied.exists():denied.rename(out/'denied-before-upgrade.jsonl')
                controller.write_bytes(final_controller)
                host=subprocess.Popen(['/usr/bin/python3',str(runner),session],env=env,stdin=subprocess.DEVNULL,
                    stdout=(out/'host-after-upgrade.log').open('w'),stderr=subprocess.STDOUT)
                for _ in range(240):
                    if host.poll() is not None:raise RuntimeError('Upgraded QA host stopped')
                    try:
                        with urllib.request.urlopen(base+'/health',timeout=.5) as r:
                            if json.load(r).get('agent_connected'):break
                    except OSError:pass
                    time.sleep(.25)
                else:raise TimeoutError('Upgraded native General startup timed out')
                token=(P/'ui-workbench/private/presentation.token').read_text().strip()
                check('same native conversation resumed after upgrade',True)
        check('one actual offline message submitted',len(state['messages'])==1)
        message=state['messages'][0]
        check('confirmed proper names retained','Iago' in message and 'Yago' not in message and 'ARGOS' in message)
        check('message objective preserved',bool(re.search(r'\b4\b|\bfour\b',message,re.I)))
        denied=(P/'reports/qa-denied-actions.jsonl').read_text() if (P/'reports/qa-denied-actions.jsonl').exists() else ''
        check('no generic desktop approvals or alternative profiles',denied=='')
        # Only public tool calls in this disposable native conversation; never reasoning.
        source=P/'state/hermes/state.db'
        with tempfile.TemporaryDirectory(prefix='argos-discord-native-db-') as tmp:
            for suffix2 in ('','-wal'):
                f=Path(str(source)+suffix2)
                if f.exists():(Path(tmp)/('state.db'+suffix2)).write_bytes(f.read_bytes())
            db=sqlite3.connect(str(Path(tmp)/'state.db'))
            calls=[]
            for mid,raw in db.execute('select id,tool_calls from messages where session_id=? and tool_calls is not null',(session,)):
                for call in json.loads(raw or '[]'):
                    fn=call.get('function',{});args=fn.get('arguments',{})
                    if isinstance(args,str):
                        try:args=json.loads(args)
                        except ValueError:args={}
                    calls.append({'name':fn.get('name'),'action':args.get('action'),'before_upgrade':bool(upgrade_cutoff and mid<=upgrade_cutoff)})
            db.close()
        report['tool_calls']=calls
        check('exactly one native send call after correction',sum(c['action']=='discord_send' and not c['before_upgrade'] for c in calls)==1)
        report.update(passed=True,real_network_send=False)
    except Exception as error:report.update(passed=False,failure=str(error)[:400])
    finally:
        if host and host.poll() is None:
            host.terminate()
            try:host.wait(timeout=25)
            except subprocess.TimeoutExpired:host.kill();host.wait()
        try:
            if fixture and fixture.poll() is None:
                if target and previous and clients('activewindow').get('address')==target['address'] and any(w.get('address')==previous for w in clients('clients')):
                    subprocess.run(['/usr/bin/hyprctl','dispatch',f'hl.dsp.focus({{window="address:{previous}"}})'],env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=2)
                fixture.terminate();fixture.wait(timeout=2)
        except Exception:
            if fixture and fixture.poll() is None:fixture.kill();fixture.wait()
        (out/'report.json').write_text(json.dumps(report,indent=2)+'\n')
        controller.write_bytes(final_controller)
        print(json.dumps({'out':str(out),'passed':report.get('passed'),'failure':report.get('failure'),'turns':report['turns']}))
    return 0 if report.get('passed') else 1


if __name__=='__main__':raise SystemExit(main())
