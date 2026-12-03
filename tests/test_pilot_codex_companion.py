import sys
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'experiments/hermes-pilot'))
from checks.companion import invoke


class CompanionTests(unittest.TestCase):
    def setUp(self):
        self.broker = SimpleNamespace(condition=threading.RLock(), ui_instance='one', epoch=0,
            scope_versions={}, panel_versions={}, connected_at=time.monotonic(),
            windows=[{'id':'plate', 'kind':'artifact','text':'private draft'}], visual={}, request=Mock())

    def call(self, action, **args):
        return invoke(self.broker, {'tool':'argos','arguments':{'action':action,**args}})

    def test_current_view_uses_presentation_fence_and_excludes_draft_contents(self):
        view = self.call('inspect')
        self.assertNotIn('text', view['windows'][0])
        self.call('viewer', observation=view['observation'],panel='plate',viewer_operation='snapshot')
        self.broker.request.assert_called_once_with(
            {'tool':'workspace','arguments':{'action':'visual','operation':'viewer','panel':'plate','viewer_operation':'snapshot'}},
            presentation_fence={'epoch':0,'scopes':{},'panels':{}},companion_client=True)

    def test_closed_or_disconnected_view_cannot_reopen(self):
        token = self.call('inspect')['observation']
        self.broker.panel_versions['plate']=1
        with self.assertRaises(ValueError):self.call('present', observation=token,ref={'file':'ARGOS/plate.stl'})
        token = self.call('inspect')['observation']
        self.broker.connected_at=0
        with self.assertRaises(ValueError):self.call('viewer',observation=token,panel='plate',viewer_operation='top')
        self.broker.request.assert_not_called()

    def test_companion_has_no_general_command_or_approval_route(self):
        for action,args in [('confirm',{}),('move_window',{'candidate':'id','output':'DP-1','address':'0x1'}),
                            ('present',{'observation':'a'*64,'ref':{'file':'ARGOS/gadget.html'}})]:
            with self.subTest(action=action), self.assertRaises(ValueError):self.call(action,**args)
        self.broker.request.assert_not_called()
        self.call('move_window',candidate='test',output='DP-1')
        self.broker.request.assert_called_once_with(
            {'tool':'desktop','arguments':{'action':'move_window','candidate':'test','display':'DP-1'}},companion_client=True)
