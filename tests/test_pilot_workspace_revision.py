"""Out-of-order renderer messages must not resurrect cleared/moved workspace state."""
import importlib,json,sys,tempfile,threading,types,unittest
from unittest.mock import patch
from pathlib import Path
P=Path(__file__).resolve().parents[1]/'experiments/hermes-pilot'
sys.path.insert(0,str(P));pkg=types.ModuleType('argos_revision_test');pkg.__path__=[str(P/'ui-workbench/runtime')];sys.modules[pkg.__name__]=pkg
module=importlib.import_module(pkg.__name__+'.workspace_broker');WorkspaceBroker=module.WorkspaceBroker
class WorkspaceRevisionTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        (Path(self.temp.name)/'workspaces').mkdir();root=patch.object(module,'ROOT',Path(self.temp.name)/'ui-workbench');root.start();self.addCleanup(root.stop)
        self.b=WorkspaceBroker(lambda e:None,lambda v:v,files=module.Files({'Fixture':Path(self.temp.name)}),socket_path=Path(self.temp.name)/'broker.sock');self.addCleanup(self.b.close)
        self.row={'id':'one','kind':'note','title':'Fixture'}
    def test_btrfs_project_identity_survives_device_renumbering_but_not_volume_change(self):
        from projects.policy import folder_identity
        import types
        from unittest.mock import Mock
        root=Path(self.temp.name);uuid='12345678-1234-1234-1234-123456789abc'
        def command(args,**kw):return types.SimpleNamespace(stdout=('{"filesystems":[{"fstype":"btrfs","uuid":"'+uuid+'"}]}' if args[0].endswith('findmnt') else '257\n'))
        with patch('subprocess.run',side_effect=command),patch.object(Path,'stat',return_value=types.SimpleNamespace(st_dev=58,st_ino=123)):
            first=folder_identity(root)
        with patch('subprocess.run',side_effect=command),patch.object(Path,'stat',return_value=types.SimpleNamespace(st_dev=57,st_ino=123)):
            self.assertEqual(folder_identity(root),first)
        uuid='87654321-1234-1234-1234-123456789abc'
        with patch('subprocess.run',side_effect=command):self.assertNotEqual(folder_identity(root),first)
        with patch('subprocess.run',side_effect=OSError('missing filesystem identity')):
            with self.assertRaises(PermissionError):folder_identity(root)

    def test_registered_input_opens_one_unseeded_conversation_panel(self):
        from checks.tool_registry import registered
        tool=next(t for t in registered({}, {}, {}) if t['name']=='workspace')
        self.assertIn('conversation',tool['inputSchema']['properties']['kind']['enum'])
        self.b.begin_turn('input-panel',text='Open a text box')
        args={'action':'open','kind':'conversation'}
        with patch.object(self.b,'intent',return_value={'ok':True}) as present:
            self.assertTrue(self.b._request({'tool':'workspace','arguments':args},model=True)['ok'])
            present.assert_called_once_with({'type':'window.open','id':'conversation','kind':'conversation',
                                            'title':'Conversar por texto'},expected_epoch=self.b.epoch)
            for extra in ({'id':'other'}, {'text':'prefill'}, {'url':'https://example.org'}):
                with self.assertRaises(ValueError):
                    self.b._request({'tool':'workspace','arguments':{**args,**extra}},model=True)
            self.assertEqual(present.call_count,1)

    @unittest.skipUnless(Path('/usr/bin/pwd').is_file(), 'Linux pwd is required')
    def test_terminal_command_round_trips_through_the_workspace_broker(self):
        from checks.tool_registry import registered
        tool = next(row for row in registered() if row['name'] == 'workspace')
        properties = tool['inputSchema']['properties']
        self.assertIn('terminal', properties['action']['enum'])
        self.assertIn('terminal', properties['kind']['enum'])
        request = {'tool': 'workspace', 'arguments': {'action': 'terminal', 'terminal_action': 'run', 'command': 'pwd'}}
        with self.assertRaises(PermissionError):
            self.b.request(request, model=True)
        finished = threading.Event()
        events = []

        def publish(event):
            events.append(event)
            if event['stage'] == 'completed':
                finished.set()

        self.b.terminal.publish = publish
        self.b.terminal.cwd = self.temp.name
        self.b.begin_turn('a'*32, text='Print the current directory in the terminal.')
        for extra in ({'cwd': '/tmp'}, {'command': 'pwd | wc'}):
            with self.assertRaises(ValueError):
                self.b.request({**request, 'arguments': {**request['arguments'], **extra}}, model=True)
        self.assertFalse(events)
        run = self.b.request(request, model=True)
        self.assertTrue(finished.wait(3))
        result = self.b.request({'tool': 'workspace', 'arguments': {'action': 'terminal', 'terminal_action': 'status', 'id': run['id']}}, user=True)
        self.assertEqual(result['exit_code'], 0)
        self.assertEqual(result['stdout'].strip(), str(Path(self.temp.name).resolve()))
        self.assertEqual([event['stage'] for event in events], ['started', 'output', 'completed'])
        self.assertEqual(events[0]['command'], '/usr/bin/pwd')
        self.assertEqual({event['id'] for event in events}, {run['id']})

    def test_terminal_uses_one_empty_native_panel(self):
        self.b.begin_turn('a'*32, text='Open the terminal')
        args = {'action': 'open', 'kind': 'terminal'}
        with patch.object(self.b, 'intent', return_value={'ok': True}) as present:
            self.b.request({'tool': 'workspace', 'arguments': args}, model=True)
            present.assert_called_once_with({'type':'window.open','id':'terminal','kind':'terminal','title':'Terminal'},
                                            expected_epoch=self.b.epoch)
            with self.assertRaises(ValueError):
                self.b.request({'tool': 'workspace', 'arguments': {**args, 'text': 'fake stream'}}, model=True)

    def test_notebook_panel_and_native_ids_deliver_identical_requests(self):
        notes=importlib.import_module(pkg.__name__+'.notes')
        root=Path(self.temp.name);(root/'private').mkdir(exist_ok=True)
        native='0a'*12;panel='notes-'+native
        reply=types.SimpleNamespace(stdout=json.dumps({'ok':True,'result':{'id':native}}))
        with patch.object(self.b.notes,'pilot',root),patch.object(notes,'environment',return_value={}),patch.object(notes.subprocess,'run',return_value=reply) as send:
            for operation in ({'action':'show'},{'action':'read'},{'action':'append','text':'17 mm'},
                              {'action':'correct','entry_id':'fixture','expected_revision':'first','text':'19 mm'}):
                self.b.notes.request({**operation,'id':panel})
                self.b.notes.request({**operation,'id':native})
                alias,canonical=[json.loads(call.kwargs['input']) for call in send.call_args_list[-2:]]
                self.assertEqual(alias,canonical)
                self.assertEqual(alias['id'],native)
                if operation['action'] in {'append','correct'}:self.assertIn('request_id',alias)
            invalid=panel+'x'
            self.b.notes.request({'action':'read','id':invalid})
            self.assertEqual(json.loads(send.call_args.kwargs['input'])['id'],invalid)

    def test_old_projection_cannot_reopen_closed_panels(self):
        self.b.state([self.row],ui_instance='a'*32,ui_revision=4)
        self.b.state([],ui_instance='a'*32,ui_revision=5)
        self.b.state([self.row],ui_instance='a'*32,ui_revision=4)
        self.assertEqual(self.b.windows,[])
    def test_project_notebook_observation_contains_only_the_project_scope(self):
        notebook={'id':'notes-project-fixture','kind':'notes','title':'Notes','project':'p_fixture'}
        self.b.state([notebook]);self.assertEqual(self.b.windows,[notebook])
        for invalid in ({**notebook,'task_id':'t_fixture'}, {**notebook,'project':'../Project.md'}, {**notebook,'kind':'browser'}):
            with self.subTest(invalid=invalid),self.assertRaises(ValueError):self.b.state([invalid])
    def test_new_desktop_can_restart_clock_but_retired_instance_cannot_return(self):
        self.b.state([self.row],ui_instance='a'*32,ui_revision=40)
        self.b.state([],ui_instance='b'*32,ui_revision=0)
        self.b.state([self.row],ui_instance='a'*32,ui_revision=41)
        self.assertEqual(self.b.windows,[]);self.assertEqual(self.b.ui_instance,'b'*32)
    def test_imported_models_cannot_escape_read_scope_or_reach_hardlinks(self):
        root=Path(self.temp.name);model=root/'fixture.stl';model.write_text('solid fixture\nendsolid fixture\n')
        outside=Path(self.temp.name).parent/'argos-not-a-granted-model.stl'
        with self.assertRaises(PermissionError):self.b.request({'tool':'files','arguments':{'action':'preview','path':str(outside)}})
        (root/'symlink.stl').symlink_to(model)
        with self.assertRaises(OSError):self.b.request({'tool':'files','arguments':{'action':'preview','path':str(root/'symlink.stl')}})
        import os
        os.link(model,root/'hardlink.stl')
        with self.assertRaises(PermissionError):self.b.request({'tool':'files','arguments':{'action':'preview','path':str(model)}})
    def test_late_effect_acknowledgement_after_clear_fails_without_replay(self):
        self.b.pending['effect']=None;self.b.pending_epochs['effect']=0;self.b.epoch=1
        self.b.state([self.row],ack='effect')
        self.assertFalse(self.b.pending['effect']['ok']);self.assertIn('do not replay',self.b.pending['effect']['error']);self.assertEqual(self.b.windows,[])
    def test_scoped_clear_emits_only_selected_ids_and_fences_only_their_sources(self):
        visual={'main':{'id':'main','display':'a'*20,'workspace':1},'displays':[{'key':'a'*20,'name':'DP-1'},{'key':'b'*20,'name':'DP-2'}],
                'surfaces':[{'id':'b'*16,'display':'b'*20,'compositor_workspace':4}],'compositor_workspaces':[{'id':4,'monitor':'DP-2'}]}
        rows=[{**self.row,'id':'sources','surface':'main'},{**self.row,'id':'right','surface':'b'*16},{**self.row,'id':'pin','surface':'b'*16,'pinned':True}]
        self.b.state(rows,visual=visual);self.b.begin_turn();events=[]
        def publish(e):
            events.append(e);ids=e['intent'].get('ids',[])
            self.b.state([w for w in self.b.windows if w['id'] not in ids],ack=e['request_id'])
        self.b.publish=publish
        r=self.b.request({'tool':'workspace','arguments':{'action':'clear','compositor_workspace':4}})
        self.assertTrue(r['ok']);self.assertEqual(events[0]['intent'],{'type':'workspace.clear','ids':['right'],'global':False});self.assertEqual(self.b.epoch,0)
        self.assertEqual({w['id'] for w in self.b.windows},{'sources','pin'})
        self.assertEqual(self.b.intent({'type':'window.open','id':'right','kind':'note'},expected_epoch=0)['status'],'workspace_cleared')
        self.assertTrue(self.b.intent({'type':'window.open','id':'sources','kind':'sources'},expected_epoch=0)['ok'])
        before=len(events)
        with self.assertRaises(ValueError):self.b.request({'tool':'workspace','arguments':{'action':'clear','id':'unknown'}})
        self.assertEqual(len(events),before)
    def test_new_late_results_carry_scope_fence_and_new_request_resets_it(self):
        self.b.state([self.row]);self.b.begin_turn('old-request');events=[]
        self.b.scope_versions={'display:4':1}
        def publish(e):
            events.append(e);self.b.state(self.b.windows,ack=e['request_id'])
        self.b.publish=publish
        self.assertTrue(self.b.request({'tool':'workspace','arguments':{'action':'open','id':'new-summary','kind':'summary','text':'late'}},model=True)['ok'])
        self.assertEqual(events[-1]['blocked_scopes'],['display:4'])
        self.b.state([])
        self.assertEqual(self.b.request({'tool':'workspace','arguments':{'action':'open','id':'one','kind':'note'}},model=True)['status'],'workspace_cleared')
        self.b.begin_turn('new-request')
        self.assertTrue(self.b.request({'tool':'workspace','arguments':{'action':'open','id':'one','kind':'note'}},model=True)['ok'])
        self.assertNotIn('blocked_scopes',events[-1])

    def test_music_playback_retains_evidence_without_workspace_windows_or_progress(self):
        events=[];self.b.publish=events.append
        evidence={'ok':True,'status':'playing','title':'Thunderstruck','url':'https://www.youtube.com/watch?v=v2AC41dglnM'}
        with patch.object(module.media,'play',return_value=evidence) as play:
            self.assertEqual(self.b.request({'tool':'media','arguments':{'action':'play','query':'AC/DC Thunderstruck'}}),evidence)
            play.assert_called_once_with('AC/DC Thunderstruck')
        self.assertFalse(any(e.get('intent') or e.get('type','').startswith('process.') for e in events))

    def test_background_delivery_respects_clear_dismissal_and_exact_artifact_hash(self):
        visual={'main':{'id':'main','display':'a'*20,'workspace':1},'main_visible':True,
                'displays':[{'key':'a'*20,'name':'DP-1','bounds':{'width':1920,'height':1080},'workspace':1}]}
        self.b.state([],visual=visual);token=self.b.delivery_token();effects=[]
        self.b.projects.native=lambda args:{'sha256':'a'*64,'preview_available':True}
        self.b.intent=lambda intent,**kwargs:effects.append(intent) or {'ok':True,'result':{'loaded':True,'selected_panel':'preview'}}
        row={'id':'t_one','project_id':'p_one','title':'Test','status':'review','run_id':1,'artifacts':['model.glb'],'presentation_requested':True}
        result=self.b.deliver_native(row,token);self.assertTrue(result['loaded'])
        self.assertEqual(effects[0]['command']['expected_sha256'],'a'*64)
        self.b.closed_artifacts={self.b.artifact_key({'project':'p_one','task_id':'t_one','path':'model.glb'}):True}
        effects.clear();self.assertFalse(self.b.deliver_native(row,token)['loaded']);self.assertEqual(effects,[])
        self.b.closed_artifacts.clear();self.b.epoch+=1
        self.assertFalse(self.b.deliver_native(row,token)['loaded']);self.assertEqual(effects,[])

    def test_design_delivery_chooses_interactive_geometry_over_render_or_report(self):
        key='a'*20
        self.b.state([],visual={'main':{'id':'main','display':key},'displays':[{'key':key,'bounds':{'width':800,'height':600}}]})
        effects=[]
        self.b.projects.native=lambda args:{'sha256':'a'*64}
        self.b.intent=lambda intent,**kwargs:effects.append(intent) or {'ok':True,'result':{'loaded':True,'selected_panel':'model'}}
        row={'id':'task','project_id':'project','run_id':2,'status':'review','presentation_requested':True,
             'title':'Fixture model','artifacts':['report.html','drawing.png','other.glb','solid.stl','solid.step']}
        for capability,expected in [('cad.parametric','solid.stl'),('design.blender','other.glb')]:
            with self.subTest(capability=capability):
                result=self.b.deliver_native({**row,'capability':capability},self.b.delivery_token())
                self.assertTrue(result['loaded']);self.assertEqual(effects[-1]['command']['ref']['path'],expected)
        effects.clear()
        result=self.b.deliver_native({**row,'capability':'cad.parametric','artifacts':['drawing.png']},self.b.delivery_token())
        self.assertFalse(result['loaded']);self.assertIn('modelo 3D',result['error']);self.assertEqual(effects,[])
if __name__=='__main__':unittest.main()
