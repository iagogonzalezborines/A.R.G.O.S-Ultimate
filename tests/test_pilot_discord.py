"""Discord consent, recipient and crash-recovery checks. No real accounts or input."""
import importlib
import ast
import asyncio
import json
import threading
import time
import unittest
import types
from pathlib import Path
from unittest.mock import patch

import test_pilot_desktop as fixture

m=importlib.import_module('argos_desktop_tests.discord')


class DiscordTests(unittest.TestCase):
    setUp=fixture.DesktopTests.setUp

    def service(self):
        d=self.desktop;d.available=True;d.config['state']=str(self.path/'scopes');d.config['discord_messages']=True
        value=m.Discord(d);d.discord=value
        return value

    def test_only_complete_explicit_commands_authorize_sending(self):
        self.assertEqual(m.command('Dile a remi en Discord que llego en diez minutos'),
                         {'action':'discord_send','recipient':'remi','text':'llego en diez minutos'})
        self.assertEqual(m.command('Please tell remi on Discord "Hello, I am ready."')['text'],'Hello, I am ready.')
        self.assertEqual(m.command('Busca la conversación con remi en Discord')['recipient'],'remi')
        self.assertEqual(m.command('Dile a remi que llego en diez minutos por Discord')['text'],'llego en diez minutos')
        self.assertEqual(m.command('Send a message to remi saying hello on Discord')['text'],'hello')
        for value in ['No envíes mensajes a remi en Discord','Podríamos enviar un mensaje a remi en Discord',
                      'Implement Discord sending','Explain how to tell remi on Discord hello',
                      'Create a note saying "tell remi on Discord hello"',
                      'Tell remi on Discord hello and then open Firefox']:
            self.assertIsNone(m.command(value))

    def test_composed_messages_need_user_origin_but_not_a_magic_latest_utterance(self):
        d=self.desktop;d.available=True
        values={'action':'discord_send','recipient':'remi','text':'Hello'}
        with patch.object(d.discord,'start',side_effect=AssertionError('not authorized')):
            with self.assertRaises(PermissionError):d.request(values,user=True)
            with self.assertRaises(PermissionError):d.request(values,discord_authority={'origin':'page','request_id':'a'*32,'allow_send':True})
            with self.assertRaises(PermissionError):d.request(values,discord_authority={'origin':'user_conversation','request_id':'a'*32,'allow_send':False})
        with patch.object(d.discord,'start',return_value={'started':True}) as start:
            self.assertTrue(d.request(values,discord_authority={'origin':'user_conversation','request_id':'a'*32,'allow_send':True})['started'])
            start.assert_called_once_with(values,'a'*32)

    def test_generic_offline_profile_cannot_be_mistaken_for_discord(self):
        d=self.desktop;d.available=True
        for action in ['open','visual_open','project_open','prepare']:
            with self.assertRaisesRegex(ValueError,'real Discord'):
                d.request({'action':action,'application':'discord'})
        self.assertFalse(d.access.pending)

    def test_user_context_survives_steering_and_expires_when_native_turn_ends(self):
        broker_module=importlib.import_module('argos_desktop_tests.workspace_broker')
        b=broker_module.WorkspaceBroker.__new__(broker_module.WorkspaceBroker)
        b.notes=types.SimpleNamespace();b.camera=broker_module.CameraObservation();b.condition=threading.Condition();b.epoch=0;b.panel_versions={};b.activity=None
        b.workspace_observation=broker_module.WorkspaceObservation(lambda scope: None)
        d=self.desktop;d.available=True;b.desktop=d
        b.begin_turn('a'*32,text='Research how to send a message in Discord')
        args={'tool':'desktop','arguments':{'action':'discord_send','recipient':'remi','text':'Composed from earlier turns'}}
        with self.assertRaises(PermissionError):b.request(args,model=True)
        b.steer_turn('a'*32,'b'*32,'Now send the message we discussed')
        with patch.object(d.discord,'start',return_value={'started':True}) as start:
            self.assertTrue(b.request(args,model=True)['started']);self.assertEqual(start.call_args.args[1],'b'*32)
        with self.assertRaises(PermissionError):b.request({'tool':'projects','arguments':{'action':'task_create'}},model=True)
        b.end_turn('other');self.assertIsNotNone(b.discord_authority)
        b.end_turn('a'*32);self.assertIsNone(b.discord_authority)
        with self.assertRaises(PermissionError):b.request(args,model=True)

    def test_confirmed_recipient_alias_is_canonical_before_deduplication(self):
        service=self.service();self.desktop.config['discord_recipient_aliases']={'Remy':'Remi'}
        values={'action':'discord_send','recipient':'Remy','text':'Hello'}
        with patch.object(service,'available',return_value=True),patch.object(threading.Thread,'start'):
            service.start(values,'f'*32)
        actual={'action':'discord_send','recipient':'Remi','text':'Hello'}
        from argos_desktop_tests.desktop import digest
        self.assertEqual(service.receipts()['f'*32]['fingerprint'],digest(actual))
        self.desktop.jobs.clear();self.desktop.active=None

    def test_confirmed_spoken_names_are_scoped_to_words_and_leave_spelling_instructions(self):
        machine=importlib.import_module('argos_desktop_tests.machine')
        with patch.object(machine,'SPEECH_SPELLINGS',{'Remy':'Remi','Yago':'Iago'}):
            self.assertEqual(machine.confirmed_speech_names('Tell Remy that Yago is ready'),('Tell Remi that Iago is ready',2))
            for text in ['Yago with a Y','Remy with an eye','The variable Yago','https://Yago.com Remyson']:
                self.assertEqual(machine.confirmed_speech_names(text),(text,0))

    def test_accepts_multiline_but_rejects_slash_or_credential_content_before_effect(self):
        service=self.service()
        m.validate({'action':'discord_send','recipient':'remi','text':'hello\nworld'})
        for body in ['hello\x00world','/ban all','api_key=private','', 'x'*2001]:
            with self.assertRaises(ValueError):service.start({'action':'discord_send','recipient':'remi','text':body},'a'*32)
        self.assertFalse(service.path.exists())

    def test_crash_before_receipt_completion_never_replays_message(self):
        service=self.service();values={'action':'discord_send','recipient':'remi','text':'Hello'}
        with patch.object(service,'available',return_value=True),patch.object(threading.Thread,'start'):
            job=service.start(values,'a'*32)
        self.assertEqual(service.receipts()['a'*32]['status'],'reserved')
        # Simulate a new controller after a hard stop between reservation and completion.
        self.desktop.jobs.clear();self.desktop.active=None;restarted=m.Discord(self.desktop)
        with patch.object(restarted,'available',return_value=True),patch.object(restarted.backend,'send',side_effect=AssertionError('replayed')):
            receipt=restarted.start(values,'a'*32)
            self.assertTrue(receipt['duplicate']);self.assertFalse(receipt['replay_allowed'])
            with self.assertRaises(PermissionError):restarted.start({**values,'text':'Changed'},'a'*32)
        self.assertNotIn('Hello',service.path.read_text());self.assertEqual(service.path.stat().st_mode&0o777,0o600)

    def test_uncertain_send_is_retained_across_restart(self):
        service=self.service();values={'action':'discord_send','recipient':'remi','text':'Hello'}
        def fail_after_enter(target,recipient,text,cancel,submitting):
            submitting();raise TimeoutError('Uncertain after Enter')
        with patch.object(service,'available',return_value=True),patch.object(service.backend,'open',return_value={}),patch.object(service.backend,'send',side_effect=fail_after_enter) as send:
            value=service.start(values,'b'*32);job=self.desktop.jobs[value['id']]
            self.assertTrue(job['done'].wait(2));self.assertEqual(job['result']['status'],'send_unconfirmed')
            service.start(values,'b'*32);self.assertEqual(send.call_count,1)
        self.desktop.jobs.clear();self.desktop.active=None
        restarted=m.Discord(self.desktop)
        with patch.object(restarted,'available',return_value=True):
            receipt=restarted.start(values,'b'*32);self.assertEqual(receipt['status'],'send_unconfirmed')

    def test_existing_draft_and_changed_recipient_prevent_enter(self):
        backend=self.service().backend
        with patch.object(backend,'find',return_value={}),patch.object(backend,'ui',return_value={'draft':'User draft'}),patch.object(backend,'paste',side_effect=AssertionError('overwrote draft')):
            with self.assertRaises(PermissionError):backend.send({},'remi','Hello',threading.Event(),lambda:None)
        states=[{'draft':''},PermissionError('Recipient changed')]
        with patch.object(backend,'find',return_value={}),patch.object(backend,'ui',side_effect=states),patch.object(backend,'paste'),patch.object(backend,'shortcut',side_effect=AssertionError('Enter sent')):
            with self.assertRaises(PermissionError):backend.send({},'remi','Hello',threading.Event(),lambda:None)

    def test_send_uses_one_enter_and_requires_new_matching_message(self):
        backend=self.service().backend;fence=[]
        states=[{'draft':''},{'draft':'Hello','message_refs':['old']},{'draft':'','new_message_observed':True}]
        with patch.object(backend,'find',return_value={}),patch.object(backend,'ui',side_effect=states) as ui,patch.object(backend,'paste'),patch.object(backend,'shortcut') as shortcut:
            result=backend.send({},'remi','Hello',threading.Event(),lambda:fence.append(True))
        self.assertEqual(fence,[True]);shortcut.assert_called_once_with({},'send')
        self.assertTrue(result['new_message_observed']);self.assertFalse(result['server_delivery_verified'])
        self.assertEqual(ui.call_args.kwargs['before'],['old'])

    def test_cancel_before_submit_retains_draft_without_enter(self):
        backend=self.service().backend;cancel=threading.Event()
        with patch.object(backend,'find',return_value={}),patch.object(backend,'ui',return_value={'draft':''}),patch.object(backend,'paste',side_effect=lambda *a:cancel.set()),patch.object(backend,'shortcut',side_effect=AssertionError('Enter')):
            with self.assertRaises(InterruptedError):backend.send({},'remi','Hello',cancel,lambda:None)

    def test_busy_rejects_before_journal_or_new_job(self):
        service=self.service();self.desktop.active='existing'
        with patch.object(service,'available',return_value=True):
            with self.assertRaises(RuntimeError):service.start({'action':'discord_send','recipient':'remi','text':'Hello'},'a'*32)
        self.assertFalse(service.path.exists());self.desktop.active=None

    def test_registry_advertises_only_deliberately_enabled_discord(self):
        from pathlib import Path
        import sys
        sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'experiments/hermes-pilot'))
        from checks.tool_registry import registered
        for enabled in [False,True]:
            desktop=next(t for t in registered(desktop={'enabled':True,'discord_messages':enabled}) if t['name']=='desktop')
            self.assertEqual('discord_send' in desktop['inputSchema']['properties']['action']['enum'],enabled)


class DiscordAccessibilityTests(unittest.TestCase):
    def setUp(self):
        path=Path(__file__).resolve().parents[1]/'experiments/hermes-pilot/desktop/discord_ui.py'
        tree=ast.parse(path.read_text());functions=[n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name!='nodes']
        action=types.SimpleNamespace(get_n_actions=lambda n:len(n.actions),get_action_name=lambda n,i:n.actions[i],
                                     do_action=lambda n,i:n.activations.append(i) is None)
        self.ns={'re':__import__('re'),'Atspi':types.SimpleNamespace(Action=action,Text=types.SimpleNamespace(
            get_character_count=lambda n:len(n.value),get_text=lambda n,a,b:n.value[a:b]),StateType=types.SimpleNamespace(SHOWING='showing',FOCUSED='focused',EDITABLE='editable'))}
        exec(compile(ast.Module(body=functions,type_ignores=[]),str(path),'exec'),self.ns)
        class Node:
            def __init__(self,name='',role='section',value='',children=(),attrs=None,actions=(),states=('showing',)):
                self.name=name;self.role=role;self.value=value;self.children=list(children);self.attrs=attrs or {};self.actions=actions;self.states=states
                self.activations=[];self.path=str(id(self));self.parent=None
                for child in children:child.parent=self
            def get_name(self):return self.name
            def get_role_name(self):return self.role
            def get_text_iface(self):return self
            def get_child_count(self):return len(self.children)
            def get_child_at_index(self,i):return self.children[i]
            def get_attributes(self):return self.attrs
            def get_parent(self):return self.parent
            def get_action_iface(self):return self
            def get_state_set(self):return types.SimpleNamespace(contains=lambda s:s in self.states)
        self.Node=Node
    def test_slate_empty_placeholder_and_nested_exact_message(self):
        n=self.Node;read=self.ns['literal']
        empty=n(role='entry',value='\ufffc',children=[n(value='\ufeff\n',attrs={'tag':'div'})])
        self.assertEqual(read(empty),'')
        message=n(role='entry',value='\ufffc',children=[n(value='Mañana, a las 10:30 🚀.\n',attrs={'tag':'div'})])
        self.assertEqual(read(message),'Mañana, a las 10:30 🚀.')
        multiline=n(role='entry',value='\ufffc\ufffc',children=[n(value='First line\n',attrs={'tag':'div'}),n(value='Second line\n',attrs={'tag':'div'})])
        self.assertEqual(read(multiline),'First line\nSecond line')
        with self.assertRaises(ValueError):read(n(value='\ufffc'))
    def test_switcher_uses_only_exact_user_results_inside_its_dialog(self):
        n=self.Node;outside=n('remi (direct message)','link',actions=['jump'])
        wrong=n('Rummy - Remi game','list item',actions=['select']);right=n('remi, User, remilliiaa','list item',actions=['select'])
        dialog=n('Quick Switcher','dialog',children=[wrong,right])
        self.ns['nodes']=lambda pid:([outside,dialog,wrong,right],[])
        result=self.ns['perform'](1,{'operation':'choose','recipient':'remi'})
        self.assertEqual(result['recipient'],'remi');self.assertEqual(right.activations,[0]);self.assertEqual(outside.activations,[]);self.assertEqual(wrong.activations,[])
        duplicate=n('remi, User, other-user','list item',actions=['select']);dialog.children.append(duplicate);duplicate.parent=dialog
        self.ns['nodes']=lambda pid:([outside,dialog,wrong,right,duplicate],[])
        with self.assertRaises(ValueError):self.ns['perform'](1,{'operation':'choose','recipient':'remi'})
        self.assertEqual(right.activations,[0])
    def test_underlying_composer_cannot_be_submitted_while_modal_is_open(self):
        n=self.Node;entry=n('Message @remi','entry');dialog=n('Quick Switcher','dialog')
        with self.assertRaises(ValueError):self.ns['composer']([entry,dialog],'remi')
    def test_search_ignores_unrelated_editable_controls_outside_dialog(self):
        n=self.Node;search=n('Quick Switcher','combo box',states=['showing','editable']);dialog=n('Quick Switcher','dialog',children=[search])
        unrelated=n('Search remilliiaa','combo box',states=['showing','editable'])
        self.assertIs(self.ns['searchbox']([dialog,search,unrelated]),search)


class DiscordIngressTests(unittest.IsolatedAsyncioTestCase):
    async def test_discord_find_does_not_block_or_join_the_active_general_turn(self):
        import test_pilot_utterance_delivery as ingress
        holder=ingress.UtteranceDeliveryTests();await holder.asyncSetUp()
        h=holder.h;released=False;steered=asyncio.Event();requests=[]
        def request(args,**kwargs):
            requests.append((args,kwargs))
            return {'id':'discord-test','state':'completed' if released else 'running',
                    'result':{'ok':True,'status':'conversation_opened'} if released else None}
        async def steer(*args):steered.set();return {'accepted':True,'status':'accepted'}
        h.workspace=types.SimpleNamespace(desktop=types.SimpleNamespace(request=request),visual={})
        h.model=types.SimpleNamespace(steer=steer);h.turn_running=True;h.active_request_id='d'*32
        holder.ingress()
        try:
            result=await h.command('text',text='Busca la conversación con remi en Discord')
            await asyncio.wait_for(h.queue.join(),1)
            self.assertIsNotNone(h.discord_task);self.assertFalse(h.discord_task.done())
            await h.command('text',text='How are you?');await asyncio.wait_for(steered.wait(),1)
            self.assertTrue(h.recognized.empty());self.assertFalse(h.discord_task.done())
            self.assertEqual(requests[0][0],{'action':'discord_find','recipient':'remi'})
            self.assertEqual(requests[0][1]['discord_authority']['request_id'],result['request_id'])
            released=True;await asyncio.wait_for(h.discord_task,1)
            self.assertEqual(h.request_receipts[result['request_id']]['state'],'completed')
        finally:
            try:await holder.asyncTearDown()
            finally:holder.root.stop();holder.tmp.cleanup()


if __name__=='__main__':unittest.main()
