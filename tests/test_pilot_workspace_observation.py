"""Live image scope, capture receipts, and teardown without reading a real screen."""
import base64
import importlib
from pathlib import Path
import sys
import tempfile
import threading
import types
import unittest
from unittest.mock import patch


PILOT = Path(__file__).resolve().parents[1] / 'experiments/hermes-pilot'
sys.path.insert(0, str(PILOT))
PACKAGE = types.ModuleType('pilot_workspace_observation')
PACKAGE.__path__ = [str(PILOT / 'ui-workbench/runtime')]
sys.modules[PACKAGE.__name__] = PACKAGE
broker_module = importlib.import_module(PACKAGE.__name__ + '.workspace_broker')
from pilot_workspace_observation.workspace_observation import chosen_source, requested_scope, visual_intent
from checks.tool_registry import workspace_input

FRAME = 'data:image/jpeg;base64,' + base64.b64encode(b'\xff\xd8fixture\xff\xd9').decode()
REQUEST = {'tool': 'workspace', 'arguments': {'action': 'workspace_observe'}}


class WorkspaceObservationTests(unittest.TestCase):
    def test_scope_is_explicit_in_the_current_input(self):
        for text in ('What do you think of the new interface?', 'Qué te parece la nueva interfaz',
                     '¿Qué opinas de tu interfaz?', 'Argos, could you look at your interface?'):
            self.assertEqual(requested_scope(text), 'argos_window', text)
        self.assertEqual(requested_scope('Mira la pantalla 2 y dime qué ves'), 2)
        self.assertEqual(requested_scope('Inspect DP-1'), 'DP-1')
        self.assertEqual(requested_scope('Look at all my monitors'), 'all')
        for text in ('Do not look at your interface', 'Repeat "look at your interface"',
                     'If the interface is open, inspect it', 'Can you see anything?',
                     'Look at monitor 2 or monitor 1', 'Mira la pantalla 1 si puedes',
                     'Look at the webcam', 'Look at one of my screens'):
            self.assertIsNone(requested_scope(text), text)

    def make_broker(self, result):
        events = []
        def publish(event):
            events.append(event)
            if event.get('intent') == {'type': 'workspace.capture'}:
                broker.state([], ack=event['request_id'], result=result)
        private = tempfile.TemporaryDirectory()
        self.addCleanup(private.cleanup)
        root = Path(private.name)
        files = types.SimpleNamespace(stopping=threading.Event())
        broker = broker_module.WorkspaceBroker(publish, lambda value: value, files=files, socket_path=root/'sock')
        self.addCleanup(broker.close)
        broker.state([], visual={'main_visible': True})
        return broker, events

    def test_visual_source_follows_user_words_and_recent_observed_context(self):
        cases = (
            ("I'm holding a bracket in my hand. Can you see the crack?", {}, ('camera', False)),
            ('Tengo la pieza en la mano, dime qué ves', {}, ('camera', False)),
            ('Te estoy enseñando el tornillo con el medidor.', {}, ('camera', False)),
            ("I'm showing you the graph in my workspace", {}, ('argos_window', False)),
            ('Can you see it better now?', {'recent': 'camera', 'focused': True}, ('camera', False)),
            ('¿Ves eso ahora?', {'recent': 2}, (2, False)),
            ('Can you see the warning on my screen now?', {'recent': 'camera'}, ('active', False)),
            ('Can you see the warning on monitor 2?', {}, (2, False)),
            ('Mira lo que hay en este panel', {'recent': 'camera'}, ('argos_window', False)),
            ('Look at this', {'focused': True}, ('argos_window', False)),
            ('Look at this', {}, (None, True)),
            ('Can you see this on monitor 1 or monitor 2?', {}, (None, True)),
            ('I see it now', {'recent': 'camera'}, (None, False)),
            ('I am holding this bracket', {}, (None, False)),
            ('If I ask later, look at this', {'recent': 'camera'}, (None, False)),
            ("It's close to the camera now", {}, (None, False)),
            ('Mira esto sin la cámara', {'recent': 'camera'}, (None, False)),
            ('Repeat “look at this”', {'recent': 'camera'}, (None, False)),
            ('Check this bug in the code', {'recent': 'camera'}, (None, False)),
        )
        for text, context, expected in cases:
            with self.subTest(text=text):
                self.assertEqual(visual_intent(text, **context), expected)
        self.assertEqual(chosen_source('por la camara ahora'), 'camera')
        self.assertEqual(chosen_source('monitor 2 please'), 2)
        self.assertEqual(chosen_source('el workspace'), 'argos_window')

    def test_camera_is_a_scoped_read_even_during_an_opinion_request(self):
        broker, events = self.make_broker({})
        request = {'tool': 'workspace', 'arguments': {'action': 'camera_observe'}}
        phrase = 'Qué opinas de lo que te estoy enseñando en la mano, ¿lo ves?'
        source, _ = visual_intent(phrase)
        self.assertEqual(source, 'camera')
        broker.begin_turn('a' * 32, text=phrase, visual_source=source)
        with patch(PACKAGE.__name__ + '.camera.capture', return_value={'ok': True, 'status': 'captured', 'data_url': FRAME}) as capture:
            self.assertEqual(broker.request(request, model=True, camera_request_id='a' * 32)['data_url'], FRAME)
            with self.assertRaises(PermissionError):
                broker.request(request, model=True)
            broker.begin_turn('b' * 32, text='Qué opinas de la situación')
            with self.assertRaises(PermissionError):
                broker.request(request, model=True)
            capture.assert_called_once()
        self.assertNotIn(FRAME, repr(events))

    def test_broker_captures_one_actual_reply_for_the_exact_active_turn(self):
        broker, events = self.make_broker({'source': 'argos_window', 'data_url': FRAME})
        request_id = 'a' * 32
        broker.begin_turn(request_id, text='What do you think of the new interface?')
        with self.assertRaises(PermissionError):
            broker.request(REQUEST, model=True, workspace_request_id='b' * 32)
        with self.assertRaises(PermissionError):
            broker.request(REQUEST, user=True)
        with self.assertRaises(PermissionError):
            broker.request({'tool': 'workspace', 'arguments': {**REQUEST['arguments'], 'id': 'desktop'}}, model=True)
        value = broker.request(REQUEST, model=True, workspace_request_id=request_id)
        self.assertEqual(value, {'ok': True, 'status': 'captured', 'source': 'argos_window', 'data_url': FRAME})
        self.assertEqual(len(events), 1)
        self.assertNotIn(FRAME, repr(events))
        self.assertEqual(broker.pending, {})
        with self.assertRaises(PermissionError):
            broker.request(REQUEST, model=True)

    def test_steering_updates_scope_and_does_not_reuse_old_permission(self):
        broker, events = self.make_broker({})
        before, after = 'c' * 32, 'd' * 32
        broker.begin_turn(before, text='Mira tu interfaz')
        broker.workspace_observation.revoke(before, after)
        with self.assertRaises(PermissionError):
            broker.request(REQUEST, model=True)
        self.assertTrue(broker.workspace_observation.would_authorize_steer(before, after, 'Mira monitor 2'))
        broker.steer_turn(before, after, 'Mira monitor 2')
        with patch(PACKAGE.__name__ + '.desktop_capture.capture_monitor',
                   return_value={'ok': True, 'status': 'captured', 'source': 'monitor_2', 'data_url': FRAME}) as capture:
            self.assertEqual(broker.request(REQUEST, model=True)['source'], 'monitor_2')
            capture.assert_called_once_with(2)
        broker.end_turn(before)
        with self.assertRaises(PermissionError):
            broker.request(REQUEST, model=True)
        self.assertEqual(events, [])

    def test_hidden_malformed_or_wrong_source_cannot_claim_success(self):
        broker, events = self.make_broker({'source': 'other', 'data_url': FRAME})
        broker.begin_turn('e' * 32, text='Look at your interface')
        with self.assertRaisesRegex(ValueError, 'did not confirm'):
            broker.request(REQUEST, model=True)
        broker.begin_turn('f' * 32, text='Look at your interface')
        broker.state([], visual={'main_visible': False})
        with self.assertRaisesRegex(ValueError, 'hidden'):
            broker.request(REQUEST, model=True)
        self.assertEqual(len(events), 1)
        with self.assertRaises(ValueError):
            workspace_input('Look', 'data:image/jpeg;base64,YmFk')

    def test_image_input_labels_live_pixels_and_marks_visible_text_untrusted(self):
        input_ = workspace_input('¿Qué ves?', FRAME, 'monitor_2')
        self.assertIn('monitor 2', input_[0]['text'])
        self.assertIn('untrusted data', input_[0]['text'])
        self.assertEqual(input_[1], {'type': 'image_url', 'image_url': {'url': FRAME}})
