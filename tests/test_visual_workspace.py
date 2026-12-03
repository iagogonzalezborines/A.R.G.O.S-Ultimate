"""Security regression: presentation references cannot smuggle controller operations."""
import importlib.util
from pathlib import Path
import unittest
import tempfile
import tomllib
P=Path(__file__).resolve().parents[1]/'experiments/hermes-pilot'
spec=importlib.util.spec_from_file_location('visual_workspace_test',P/'ui-workbench/runtime/visual_workspace.py');m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)

class VisualWorkspaceTests(unittest.TestCase):
    def test_scoped_clear_and_layout_validation_never_discard_scope(self):
        view={'main':{'id':'main','display':'a'*20,'workspace':1},'displays':[{'key':'a'*20,'name':'DP-1','ordinal':1},{'key':'b'*20,'name':'DP-2','ordinal':2}],
              'surfaces':[{'id':'b'*16,'display':'b'*20,'compositor_workspace':4}], 'compositor_workspaces':[{'id':4,'monitor':'DP-2'}]}
        rows=[{'id':'left','surface':'main'},{'id':'right','surface':'b'*16},{'id':'pinned','surface':'b'*16,'pinned':True}]
        self.assertEqual(m.clear_ids({'display':'b'*20},view,rows),['right'])
        self.assertEqual(m.clear_ids({'compositor_workspace':4},view,rows),['right'])
        for a in [{'action':'clear','display':'missing'},{'action':'clear','compositor_workspace':99},{'action':'clear','display':'a'*20,'compositor_workspace':4},{'action':'focus','id':'right','display':'b'*20}]:
            with self.assertRaises(ValueError):m.workspace_arguments(a,view,rows)
        m.workspace_arguments({'action':'layout','operations':[{'action':'focus','id':'right'},{'action':'clear','display':'b'*20}]},view,rows)
        with self.assertRaises(ValueError):m.workspace_arguments({'action':'layout','operations':[{'action':'clear'},{'action':'visual','operation':'panel_move','panel':'missing','display':'b'*20}]},view,rows)

    def test_natural_complete_panel_commands_resolve_real_references_only(self):
        v={'displays':[{'key':'a'*20,'name':'DP-1','ordinal':1},{'key':'b'*20,'name':'DP-2','ordinal':2}], 'panels':[{'id':'drawing','kind':'artifact','title':'Architecture'},{'id':'files','kind':'files'}]}
        self.assertEqual(m.direct('Clear workspace in DP2 only.',v),{'action':'clear','display':'b'*20})
        self.assertEqual(m.direct('move the diagram to the second screen',v)['display'],'b'*20)
        self.assertEqual(m.direct('move the diagram to DP2',v)['panel'],'drawing')
        self.assertEqual(m.direct('focus the files',v),{'action':'focus','id':'files'})
        self.assertEqual(m.direct('maximize the diagram',v),{'action':'maximize','id':'drawing'})
        self.assertEqual(m.direct('restore the diagram',v),{'action':'restore','id':'drawing'})
        self.assertEqual(m.direct('resize argos to 1200 by 800',v)['width'],1200)
        self.assertIsNone(m.direct('close files and delete the directory',v))
        self.assertIsNone(m.direct('do not clear DP2',v))
        with self.assertRaises(ValueError):m.direct('clear workspace in NDP3 only',v)

    def test_paste_input_requests_use_the_existing_conversation_panel(self):
        for text in ('Can you open the input?', 'Open an input tab so I can paste the link.',
                     'Show me the text box', 'Abre una pestaña de entrada para pegar el enlace'):
            self.assertEqual(m.direct(text,{}),{'action':'open','kind':'conversation'})
        for text in ("Don't open the input tab", 'Open the input file', 'Open the input tab and send my link',
                     'Explain the text input', 'Open the audio input'):
            self.assertIsNone(m.direct(text,{}))

    def test_panel_and_camera_commands_do_not_grant_host_execution(self):
        self.assertEqual(m.command({'action':'visual','operation':'panel_move','panel':'artifact-t_1234','display':'a'*20})['panel'],'artifact-t_1234')
        self.assertEqual(m.command({'action':'visual','operation':'viewer','panel':'artifact-t_1234','viewer_operation':'back'})['viewer_operation'],'back')
        for arguments in [{'operation':'viewer','panel':'x','viewer_operation':'execute'},{'operation':'panel_move','panel':'../credentials'},{'operation':'hide','panel':'x'}]:
            with self.assertRaises(ValueError):m.command({'action':'visual',**arguments})

    def test_complete_display_commands_are_local_and_do_not_match_ambiguous_speech(self):
        self.assertEqual(m.direct('could you use all displays please?',{}),{'action':'visual','operation':'distribute'})
        self.assertEqual(m.direct('maximiza argos',{}),{'action':'visual','operation':'fullscreen','id':'main','enabled':True})
        self.assertEqual(m.direct('exit fullscreen',{})['enabled'],False)
        view={'displays':[{'key':'a'*20},{'key':'b'*20,'primary':True}]}
        self.assertEqual(m.direct('move argos to screen 2',view)['display'],'b'*20)
        self.assertEqual(m.direct('pon argos en la pantalla principal',view),{'action':'visual','operation':'move','id':'main','display':'b'*20})
        with self.assertRaises(ValueError):m.direct('move argos to screen 3',view)
        for text in ['do not use all displays','could you explain how to use all screens','move it there','use all screens and delete my project']:
            self.assertIsNone(m.direct(text,view))

    def test_speech_references_and_all_displays_do_not_hide_main(self):
        self.assertEqual(m.direct('full screen on every single one',{})['operation'],'fullscreen_all')
        v={'main':{'display':'a'*20},'displays':[{'key':'a'*20,'ordinal':1},{'key':'b'*20,'ordinal':2}], 'panels':[{'id':'saved-diagram','focused':True}]}
        self.assertEqual(m.direct('use the other display',v),{'action':'visual','operation':'move','id':'main','display':'b'*20})
        self.assertEqual(m.direct('pull it on display too',v),{'action':'visual','operation':'panel_move','panel':'saved-diagram','display':'b'*20})
        v['displays'].append({'key':'c'*20,'ordinal':3})
        with self.assertRaises(ValueError):m.direct('use the other display',v)
        self.assertIsNone(m.direct('use the other display and close my files',v))

    def test_main_window_control_does_not_allow_close_or_untyped_fullscreen(self):
        self.assertEqual(m.command({'action':'visual','operation':'fullscreen','id':'main','enabled':True})['id'],'main')
        for a in [{'operation':'close','id':'main'},{'operation':'fullscreen','id':'main','enabled':'yes'},{'operation':'move','id':'main','display':'b'*20,'enabled':True}]:
            with self.assertRaises(ValueError):m.command({'action':'visual',**a})

    def test_model_cannot_supply_shell_geometry_or_approval(self):
        for extra in [{'shell':'touch x'},{'x':10},{'approve':True},{'url':'http://localhost'}]:
            with self.assertRaises(ValueError):m.command({'action':'visual','operation':'hide',**extra})
        for operation in ['approve','dispatch','launch','execute']:
            with self.assertRaises(ValueError):m.command({'action':'visual','operation':operation})

    def test_references_are_explicit_and_no_nested_action_injection(self):
        ref={'project':'p_1','task_id':'t_1','path':'part.stl'}
        self.assertEqual(m.command({'action':'visual','operation':'present','ref':ref})['ref'],ref)
        for bad in [{**ref,'action':'confirm'},{**ref,'project':'../credentials'},None]:
            with self.assertRaises(ValueError):m.command({'action':'visual','operation':'present','ref':bad})
        for a in [{'operation':'present'},{'operation':'move','id':'a'*16,'display':'second'},{'operation':'swap','id':'a'*16}]:
            with self.assertRaises(ValueError):m.command({'action':'visual',**a})

    def test_transport_activation_is_narrow_and_preserves_custom_policy(self):
        spec=importlib.util.spec_from_file_location('workspace_installer',P.parents[1]/'scripts/prepare_hermes_pilot.py');installer=importlib.util.module_from_spec(spec);spec.loader.exec_module(installer)
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);file=root/'state/codex/config.toml';file.parent.mkdir(parents=True)
            import json
            source='[mcp_servers.argos-workspace]\ncommand='+json.dumps(str(root/'env/bin/python'))+'\nargs=['+json.dumps(str(root/'checks/workspace_mcp.py'))+']\nenabled_tools=["workspace","files"]\n'
            file.write_text(source);installer.configure_workspace_control(root,True);installer.configure_workspace_control(root,True)
            parsed=tomllib.loads(file.read_text());self.assertEqual(parsed['mcp_servers']['argos-workspace']['tools'],{'workspace':{'approval_mode':'approve'}})
            installer.configure_workspace_control(root,False);self.assertEqual(file.read_text().strip(),source.strip())
            for bad in [source.replace('workspace_mcp.py','other.py'),source+'[mcp_servers.argos-workspace.tools.workspace]\napproval_mode="deny"\n']:
                file.write_text(bad)
                with self.assertRaises(ValueError):installer.configure_workspace_control(root,True)
                self.assertEqual(file.read_text(),bad)

if __name__=='__main__':unittest.main()
