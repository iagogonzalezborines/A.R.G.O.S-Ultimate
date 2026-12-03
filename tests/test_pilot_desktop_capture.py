"""Monitor observations use only explicitly selected live output geometry."""
import base64
import importlib
from pathlib import Path
import sys
import types
import unittest
from unittest.mock import patch

PILOT = Path(__file__).resolve().parents[1] / 'experiments/hermes-pilot'
package = types.ModuleType('pilot_desktop_capture_tests')
package.__path__ = [str(PILOT / 'ui-workbench/runtime')]
sys.modules[package.__name__] = package
capture = importlib.import_module(package.__name__ + '.desktop_capture')

SESSION = {'WAYLAND_DISPLAY': 'wayland-test', 'HYPRLAND_INSTANCE_SIGNATURE': 'disposable'}
JPEG = b'\xff\xd8test\xff\xd9'
ROSTER = [
    {'name': 'DP-2', 'x': 1920, 'y': 0, 'width': 1920, 'height': 1080, 'scale': 1, 'transform': 1},
    {'name': 'DP-3', 'disabled': True},
    {'name': 'DP-1', 'x': 0, 'y': 0, 'width': 3840, 'height': 2160, 'scale': 2, 'transform': 0},
]


class DesktopCaptureTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(capture, 'capture_environment', return_value=SESSION))
        self.enterContext(patch.object(type(capture.GRIM), 'is_file', return_value=True))
        self.monitors = self.enterContext(patch.object(capture.Hyprland, 'query', return_value=ROSTER))
        self.grim = self.enterContext(patch.object(capture, 'run_json', return_value=JPEG))

    def test_selects_only_named_physical_output_for_ordinal(self):
        value = capture.capture_monitor(2)
        command, environment = self.grim.call_args.args
        self.monitors.assert_called_once_with('monitors')
        self.assertEqual(command[0], '/usr/bin/grim')
        self.assertEqual(command[-3:], ['-o', 'DP-2', '-'])
        self.assertNotIn('-c', command)
        self.assertEqual(environment, SESSION)
        self.assertEqual(self.grim.call_args.kwargs, {'timeout': 4, 'limit': 524288, 'raw': True})
        self.assertEqual(value['source'], 'monitor_2')
        self.assertEqual(value['outputs'], [{'name': 'DP-2', 'ordinal': 2}])
        self.assertEqual(base64.b64decode(value['data_url'].split(',')[1]), JPEG)

    def test_supports_connector_case_without_granting_another_output(self):
        self.assertEqual(capture.capture_monitor('dp-1')['source'], 'monitor_1')
        self.assertEqual(self.grim.call_args.args[0][-3:], ['-o', 'DP-1', '-'])
        self.assertEqual(capture.capture_monitor('DP-2')['source'], 'monitor_2')
        self.assertEqual(self.grim.call_args.args[0][-3:], ['-o', 'DP-2', '-'])

    def test_all_outputs_only_when_explicit_and_uses_bounded_current_geometry(self):
        value = capture.capture_monitor('all')
        command = self.grim.call_args.args[0]
        self.assertNotIn('-o', command)
        self.assertEqual(command[-3:], ['-g', '0,0 3000x1920', '-'])
        self.assertLessEqual(float(command[command.index('-s') + 1]) * 3000, 1920)
        self.assertEqual(value['source'], 'all_monitors')
        self.assertEqual(value['outputs'], [{'name': 'DP-1', 'ordinal': 1}, {'name': 'DP-2', 'ordinal': 2}])

    def test_active_monitor_requires_a_unique_focus(self):
        self.monitors.return_value = [{**ROSTER[0], 'focused': True}, ROSTER[2]]
        self.assertEqual(capture.capture_monitor('active')['source'], 'monitor_2')
        self.assertEqual(self.grim.call_args.args[0][-3:], ['-o', 'DP-2', '-'])
        self.grim.reset_mock()
        self.monitors.return_value = ROSTER
        with self.assertRaisesRegex(ValueError, 'pantalla activa'):
            capture.capture_monitor('active')
        self.grim.assert_not_called()

    def test_bad_or_missing_selection_never_falls_back_to_any_capture(self):
        for target in (True, None, 0, 3, 'dp-3', '--flag', '/tmp/screenshot', 'DP-1 -o DP-2'):
            with self.subTest(target=target), self.assertRaises(ValueError):
                capture.capture_monitor(target)
        self.grim.assert_not_called()

    def test_invalid_backend_answers_and_timeout_do_not_return_an_image(self):
        self.grim.return_value = b'not an image'
        with self.assertRaisesRegex(ValueError, 'imagen JPEG'):
            capture.capture_monitor(1)
        self.grim.side_effect = TimeoutError('internal detail')
        with self.assertRaisesRegex(TimeoutError, 'a tiempo'):
            capture.capture_monitor(1)

    def test_bad_layout_never_changes_the_ordinal_and_requests_no_pixels(self):
        first = {**ROSTER[2], 'scale': 0}
        self.monitors.return_value = [first, ROSTER[0]]
        with self.assertRaisesRegex(ValueError, 'geometría'):
            capture.capture_monitor(1)
        self.grim.assert_not_called()
