"""Authorization, stale state and non-interference boundary tests (no desktop I/O)."""
import unittest
from contextlib import ExitStack
import os
import test_pilot_desktop as fixture
m = fixture.m
import threading
import time
from unittest.mock import patch


class WindowAccessTests(unittest.TestCase):
    setUp = fixture.DesktopTests.setUp
    def generic(self):
        d=self.desktop;d.available=True
        view={'elements':[{'ref':'/control','name':'Draft','role':'text','actions':['replace_text','click']}],
              'fingerprint':'first','created':time.monotonic(),'geometry':{'address':'0x1'},'layout':[{'scale':1}]}
        scope={'id':'scope','application':'accessible-window','app':'editor','snapshot':'snapshot','views':{'snapshot':view},'released':False}
        return d,scope,view

    def test_model_cannot_confirm_even_with_valid_proposal_id(self):
        with self.assertRaises(PermissionError):self.desktop.access.confirm('any',True,False)

    def discovery_fixture(self, *, accessibility=True):
        """Exercise discover/select through the real broker with synthetic window metadata."""
        d = self.desktop
        d.available = accessibility
        d.compositor_available = True
        d.config['state'] = str(self.path)
        window = {'pid':42,'title':'Fixture','address':'0x1','class':'editor','stableId':7,'mapped':True,'fullscreen':0}
        stack = ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(patch.object(d,'cli',side_effect=lambda *a:[{'pid':42,'title':window['title'],'id':'fixture'}]))
        stack.enter_context(patch.object(d,'identity',return_value=(os.getuid(),'/fixture/editor','1')))
        stack.enter_context(patch.object(d.access,'deny_control_plane'))
        stack.enter_context(patch.object(d.access.hypr,'query',side_effect=lambda command:[dict(window)] if command=='clients' else []))
        stack.enter_context(patch.object(d.access.grants,'identity',return_value='synthetic-program'))
        stack.enter_context(patch.object(d.access.grants,'save'))
        presentations = []
        d.access.present = presentations.append
        return d,window,presentations

    def test_accessibility_timeout_preserves_compositor_placement_only(self):
        d, _, _ = self.discovery_fixture()
        with patch.object(d, 'cli', side_effect=TimeoutError):
            result = d.request({'action':'discover'})
        self.assertTrue(result['accessibility_timed_out'])
        row = result['windows'][0]
        self.assertTrue(row['focusable'])
        self.assertFalse(row['accessible'])
        with patch.object(d.access.hypr, 'move', return_value=True) as move:
            receipt = d.request({'action':'move_window','candidate':row['candidate'],'display':'DP-1'})
            self.assertTrue(receipt['window_verified'])
            move.assert_called_once()
        self.assertFalse(d.scopes)

    def test_compositor_only_discovery_and_explicit_modes_require_no_accessibility(self):
        d, window, presentations = self.discovery_fixture(accessibility=False)
        with patch.object(d, 'cli', side_effect=AssertionError('accessibility backend is unavailable')):
            state = d.request({'action':'availability'})
            self.assertFalse(state['enabled'])
            self.assertTrue(state['compositor'])
            self.assertIn('fullscreen_window',state['host_window_operations'])
            result = d.request({'action':'discover'})
        self.assertEqual(result['accessibility'],'unavailable')
        self.assertEqual(d.access.hypr.query.call_count,2)  # One clients snapshot and the monitor roster.
        candidate = result['windows'][0]['candidate']
        self.assertFalse(result['windows'][0]['accessible'])
        self.assertEqual(result['windows'][0]['window_mode'],'normal')
        with self.assertRaises(PermissionError):d.request({'action':'select','candidate':candidate})

        def dispatch(argv, **kwargs):
            self.assertEqual(argv[:3], ['/usr/bin/hyprctl', 'dispatch',
                'hl.dsp.window.fullscreen_state({window="address:0x1",action="set",internal=1,client=1})'])
            window['fullscreen']=1
            return m.subprocess.CompletedProcess(argv,0,'ok\n','')
        request = {'action':'fullscreen_window','candidate':candidate,'mode':'maximized'}
        with patch.object(m.subprocess,'run',side_effect=dispatch) as command:
            self.assertEqual(d.request(request)['window_mode'],'maximized')
            self.assertTrue(d.request(request)['window_verified'])
            with self.assertRaises(ValueError):d.request({**request,'mode':'toggle'})
            with self.assertRaises(PermissionError):d.request({**request,'candidate':'unobserved'})
            command.assert_called_once()
        self.assertEqual(presentations,[])
        self.assertEqual(d.scopes,{})

    def test_ui_and_model_can_discover_and_select_same_window_with_one_read_review(self):
        d,window,presentations = self.discovery_fixture()
        discover = lambda:d.request({'action':'discover'})['windows'][0]['candidate']
        token = discover()
        args = {'action':'select','candidate':token}
        first = d.request(args)
        window['at'] = [800,100]
        self.assertEqual(discover(),token)
        self.assertEqual(d.request(args)['proposal_id'],first['proposal_id'])
        self.assertEqual(len(presentations),1)
        self.assertEqual(d.access.grants.values,{})
        with patch.object(d,'observe',side_effect=lambda scope:{'scope':scope['id'],'ok':True}):
            result = d.request(args,user=True)
            self.assertEqual(result['status'],'applied')
            self.assertEqual(d.request({'action':'confirm','proposal_id':first['proposal_id'],'approve':True},user=True)['status'],'applied')
            self.assertEqual(d.request(args)['scope'],result['scope'])
        self.assertEqual(len(d.access.grants.values),1)
        self.assertEqual(len(d.scopes),1)

    def test_focus_uses_verified_compositor_window_without_grants_or_accessible_controls(self):
        d,window,_ = self.discovery_fixture()
        active = {}
        def query(command):
            if command == 'clients': return [dict(window)]
            if command == 'activewindow': return dict(active)
            return []
        def dispatch(argv,**kwargs):
            self.assertEqual(argv,['/usr/bin/hyprctl','dispatch','hl.dsp.focus({window="address:0x1"})'])
            active.update(address=window['address'],pid=42)
            return m.subprocess.CompletedProcess(argv,0,'ok\n','')
        with patch.object(d,'cli',return_value=[]), patch.object(d.access.hypr,'query',side_effect=query), patch.object(m.subprocess,'run',side_effect=dispatch) as command:
            choice=d.request({'action':'discover'})['windows'][0]
            self.assertFalse(choice['accessible'])
            self.assertTrue(choice['focusable'])
            args={'action':'focus','candidate':choice['candidate']}
            self.assertTrue(d.request(args)['focus_confirmed'])
            self.assertTrue(d.request(args)['focus_confirmed'])
            self.assertEqual(command.call_count,1)
            window['title']='Changed'
            with self.assertRaisesRegex(PermissionError,'changed since selection'): d.request(args)
            self.assertEqual(command.call_count,1)
        self.assertEqual(d.access.grants.values,{})
        self.assertEqual(d.scopes,{})

    def test_focus_unconfirmed_does_not_replay_and_caller_cannot_supply_address(self):
        d,_,_=self.discovery_fixture()
        choice=d.request({'action':'discover'})['windows'][0]
        args={'action':'focus','candidate':choice['candidate']}
        with patch.object(d.access.hypr,'focus',return_value=False) as focus:
            self.assertFalse(d.request(args)['ok'])
            with self.assertRaises(ValueError): d.request({**args,'address':'0x2'})
            with self.assertRaises(PermissionError): d.request({**args,'candidate':'unobserved'})
            focus.assert_called_once()

    def test_replacement_and_expiry_invalidate_handles_and_changed_title_cannot_issue_grant(self):
        d,window,_ = self.discovery_fixture()
        discover = lambda:d.request({'action':'discover'})['windows'][0]['candidate']
        token = discover()
        approval = d.request({'action':'select','candidate':token})['proposal_id']
        window['title'] = 'Different document'
        with self.assertRaisesRegex(PermissionError,'changed since selection'):
            d.request({'action':'confirm','proposal_id':approval,'approve':True},user=True)
        self.assertEqual(d.access.grants.values,{})
        next_token = discover()
        self.assertNotEqual(next_token,token)
        window['stableId'] = 8
        third_token = discover()
        self.assertNotEqual(third_token,next_token)
        d.access.candidates[third_token]['created'] -= 121
        self.assertNotEqual(discover(),third_token)
        for expired in (token,next_token,third_token):
            with self.assertRaisesRegex(PermissionError,'Refresh window discovery'):
                d.request({'action':'select','candidate':expired},user=True)

    def test_unknown_reference_and_credential_text_never_propose_effect(self):
        d,s,v=self.generic()
        with patch.object(d,'scope',return_value=s):
            for args in [{'ref':'/foreign','operation':'click'}, {'ref':'/control','operation':'replace_text','text':'api_key=hidden'}]:
                with self.assertRaises((PermissionError,ValueError)):
                    d.access.prepare({'scope':'scope','snapshot':'snapshot',**args})
        self.assertEqual(d.access.pending,{})

    def test_proposal_does_not_mutate_and_repeated_request_deduplicates(self):
        d,s,v=self.generic();args={'scope':'scope','snapshot':'snapshot','ref':'/control','operation':'replace_text','text':'Draft'}
        with patch.object(d,'scope',return_value=s),patch.object(d,'semantic',side_effect=AssertionError('effect')):
            first=d.access.prepare(args);second=d.access.prepare(args)
        self.assertEqual(first['proposal_id'],second['proposal_id']);self.assertIsNone(d.active)

    def test_denial_and_stop_invalidate_pending_approvals(self):
        d,s,v=self.generic()
        with patch.object(d,'scope',return_value=s):p=d.access.prepare({'scope':'scope','snapshot':'snapshot','ref':'/control','operation':'click'})
        d.request({'action':'stop'})
        self.assertEqual(d.access.confirm(p['proposal_id'],True,True)['status'],'cancelled')
        self.assertIsNone(d.active)

    def test_expired_review_is_rejected(self):
        d,s,v=self.generic()
        with patch.object(d,'scope',return_value=s):p=d.access.prepare({'scope':'scope','snapshot':'snapshot','ref':'/control','operation':'click'})
        d.access.pending[p['proposal_id']]['created']-=121
        with self.assertRaises(PermissionError):d.access.confirm(p['proposal_id'],True,True)

    def test_changed_snapshot_consumes_approval_without_effect_replay(self):
        d,s,v=self.generic()
        with patch.object(d,'scope',return_value=s),patch.object(d,'semantic',side_effect=AssertionError('effect')):
            p=d.access.prepare({'scope':'scope','snapshot':'snapshot','ref':'/control','operation':'click'});s['snapshot']='new'
            with self.assertRaises(PermissionError):d.access.confirm(p['proposal_id'],True,True)
            self.assertEqual(d.access.confirm(p['proposal_id'],True,True)['status'],'consumed')

    def test_release_user_window_does_not_kill_it(self):
        d,s,v=self.generic();s.update(child=None,home=self.path/'scope')
        s['home'].mkdir()
        with patch.object(m.os,'killpg',side_effect=AssertionError('killed user process')):d.release(s)
        self.assertTrue(s['released']);self.assertFalse(s['home'].exists())

    def job(self):
        return {'id':'test','scope':'scope','state':'running','started':time.monotonic(),'completed_steps':0,
                'cancel':threading.Event(),'done':threading.Event()}

    def test_changed_geometry_or_scale_refuses_before_delivery(self):
        d,s,v=self.generic();job=self.job()
        with patch.object(d,'scope',return_value=s),patch.object(d.access,'validate_window',return_value={'address':'0x1'}),patch.object(d.access.hypr,'layout',return_value=[{'scale':2}]),patch.object(d,'semantic',side_effect=AssertionError('effect')):
            d.access.work(job,s,{'view':v,'payload':{'operation':'click'}})
        self.assertEqual(job['state'],'failed');self.assertEqual(job['completed_steps'],0)

    def test_focus_change_stops_without_attempting_restoration(self):
        d,s,v=self.generic();job=self.job()
        with patch.object(d,'scope',return_value=s),patch.object(d.access,'validate_window',return_value=v['geometry']),patch.object(d.access.hypr,'layout',return_value=v['layout']),patch.object(d.access.hypr,'seat',side_effect=[{'focus':'other','cursor':{'x':1,'y':2}},{'focus':'target','cursor':{'x':1,'y':2}}]),patch.object(d,'semantic',return_value={'delivered':True}),patch.object(d,'observe',return_value={}):
            d.access.work(job,s,{'view':v,'payload':{'operation':'click'}})
        self.assertEqual(job['state'],'failed');self.assertEqual(job['completed_steps'],1)
        self.assertFalse(job['input_observation']['focus_unchanged'])

    def test_cancellation_preserves_uncertainty_and_invalidates_refs(self):
        d,s,v=self.generic();job=self.job()
        with patch.object(d,'scope',return_value=s),patch.object(d.access,'validate_window',return_value=v['geometry']),patch.object(d.access.hypr,'layout',return_value=v['layout']),patch.object(d.access.hypr,'seat',return_value={}),patch.object(d,'semantic',side_effect=InterruptedError()):
            d.access.work(job,s,{'view':v,'payload':{'operation':'click'}})
        self.assertEqual(job['state'],'cancelled');self.assertIsNone(s['snapshot']);self.assertIsNone(d.active)

    def test_physical_modes_are_not_advertised_or_accepted(self):
        d,s,v=self.generic();availability=d.availability()
        for key in ('physical_input','screenshots','shortcuts','drag'):self.assertFalse(availability[key])
        for action in ('drag','press','foreground','screenshot','mouse-move'):
            with self.assertRaises(ValueError):d.request({'action':action})


    def test_closed_process_has_desktop_error_not_filesystem_error(self):
        d,s,v=self.generic();s.update(child=None,pid=99999999,identity=(1,'missing','0'),used=time.monotonic())
        d.scopes['scope']=s;s['home']=self.path/'scope';s['home'].mkdir()
        with self.assertRaisesRegex(PermissionError,'Application closed'):d.scope('scope')
        self.assertIsNone(s['snapshot'])

    def test_approval_reports_started_not_completed_effect(self):
        d,s,v=self.generic()
        def fake_work(job,*args):job['done'].set();d.active=None
        with patch.object(d,'scope',return_value=s),patch.object(d.access,'work',side_effect=fake_work):
            p=d.access.prepare({'scope':'scope','snapshot':'snapshot','ref':'/control','operation':'click'})
            result=d.access.confirm(p['proposal_id'],True,True)
        self.assertEqual(result['status'],'started')
        self.assertEqual(result['completed_steps'],0)

    def test_controller_approval_surface_cannot_be_automated(self):
        with self.assertRaisesRegex(PermissionError,'approval surfaces'):
            self.desktop.access.deny_control_plane(99999999,{'class':'ARGOS'})

    def test_model_launch_needs_explicit_consent_and_deduplicates(self):
        d=self.desktop;d.available=True
        with patch.object(d,'launch',side_effect=AssertionError('unapproved foreground launch')):
            a=d.request({'action':'open','application':'calculator'})
            b=d.request({'action':'open','application':'calculator'})
        self.assertEqual(a['status'],'needs_approval');self.assertEqual(a['proposal_id'],b['proposal_id'])

    def test_user_launch_consent_is_single_use(self):
        d=self.desktop;d.available=True
        with patch.object(d,'launch',return_value={'window_verified':True}) as launch:
            p=d.request({'action':'open','application':'calculator'})
            result=d.request({'action':'confirm','proposal_id':p['proposal_id'],'approve':True},user=True)
            d.request({'action':'confirm','proposal_id':p['proposal_id'],'approve':True},user=True)
        self.assertTrue(result['window_verified']);self.assertEqual(launch.call_count,1)
