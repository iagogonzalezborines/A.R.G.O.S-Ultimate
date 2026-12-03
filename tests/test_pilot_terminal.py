"""Exercise bounded diagnostic dispatch with no host or project mutations."""

from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

PILOT = Path(__file__).resolve().parents[1] / 'experiments/hermes-pilot'
sys.path[:0] = [str(PILOT / 'ui-workbench'), str(PILOT)]
from runtime import terminal


class TerminalTests(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.root = Path(root.name)
        self.events = []
        self.finished = threading.Event()
        self.runner = terminal.Terminal(self.publish, cwd=self.root)
        self.addCleanup(self.runner.close)

    def publish(self, event):
        self.events.append(event)
        if event['stage'] == 'completed':
            self.finished.set()

    def run_command(self, command, **fields):
        return self.runner.request({'action': 'run', 'command': command, **fields})

    def result(self, ident):
        self.assertTrue(self.finished.wait(2), 'Terminal command did not finish')
        return self.runner.request({'action': 'status', 'id': ident})

    def fixture(self, script):
        self.enterContext(patch.dict(terminal.COMMANDS, {
            'fixture': ('Temporary test process', (sys.executable, '-u', '-c', script)),
        }))

    def test_inventory_and_observed_real_pwd(self):
        inventory = self.runner.request({'action': 'list'})
        self.assertEqual(inventory['scope'], 'host_read_only')
        self.assertFalse(inventory['shell'])
        choice = next(choice for choice in inventory['commands'] if choice['command'] == 'pwd')
        self.assertTrue(choice['available'])
        start = self.run_command('pwd')
        result = self.result(start['id'])
        self.assertEqual(result['stdout'].rstrip('\n'), str(self.root.resolve()))
        self.assertEqual((result['status'], result['exit_code']), ('completed', 0))
        self.assertEqual([event['stage'] for event in self.events], ['started', 'output', 'completed'])
        self.assertTrue(self.events[0]['cancellable'])
        self.assertEqual(self.events[0]['command'], '/usr/bin/pwd')
        self.assertEqual(self.events[0]['command_id'], 'pwd')
        self.assertEqual(result['invocation'], '/usr/bin/pwd')
        self.assertEqual(self.events[1]['stream'], 'stdout')
        self.assertEqual(self.events[2]['exit_code'], 0)
        self.assertTrue(all(event['id'] == start['id'] for event in self.events))

    def test_exact_native_alias_reports_its_canonical_id_and_observed_invocation(self):
        receipt = self.run_command('uname')
        result = receipt if receipt['status'] == 'completed' else self.result(receipt['id'])
        self.assertEqual(result['command'], 'system')
        self.assertEqual(result['invocation'], '/usr/bin/uname -srm')
        self.assertIn('Linux', result['stdout'])

    def test_unavailable_and_free_form_commands_are_rejected(self):
        with patch.object(terminal.subprocess, 'Popen') as launch:
            for command in ('/usr/bin/pwd', 'pwd --help', '../pwd', 'pwd | cat', '', None, []):
                with self.subTest(command=command), self.assertRaises(ValueError):
                    self.run_command(command)
            with self.assertRaises(ValueError):
                self.run_command('pwd', cwd='/')
            with self.assertRaises(ValueError):
                self.run_command('uptime', argv=['unexpected'])
            with patch.object(terminal, '_available', return_value=False):
                self.assertEqual(self.run_command('nvidia-smi')['status'], 'unavailable')
            launch.assert_not_called()
        self.assertEqual(self.runner.request({'action': 'status'})['status'], 'idle')

    def test_stream_redacts_secrets_even_if_written_across_read_boundary(self):
        self.fixture("import os,time; os.write(1,b'Bearer '); time.sleep(.15); "
                     "os.write(1,b'0'*10+b'_redaction_fixture\\n'); "
                     "os.write(2,b'\\x1b[31mwarning\\n'); raise SystemExit(4)")
        start = self.run_command('fixture')
        result = self.result(start['id'])
        self.assertEqual((result['status'], result['exit_code']), ('failed', 4))
        self.assertEqual(result['stdout'], '[redacted]\n')
        self.assertIn('warning', result['stderr'])
        self.assertNotIn('\x1b', result['stderr'])
        self.assertNotIn('0000000000', str(self.events))
        self.assertEqual({event['stream'] for event in self.events if event['stage'] == 'output'}, {'stdout', 'stderr'})

    def test_output_budget_truncates_without_blocking_child_completion(self):
        self.fixture("import os; os.write(1,b'test output\\n'*5000)")
        with patch.object(terminal, 'OUTPUT_LIMIT', 128):
            start = self.run_command('fixture')
            result = self.result(start['id'])
        self.assertEqual((result['status'], result['exit_code']), ('completed', 0))
        self.assertTrue(result['truncated'])
        self.assertLessEqual(len(result['stdout'].encode()), 128)
        self.assertTrue(self.events[-1]['truncated'])

    def test_busy_cancel_and_reap_observed_child(self):
        self.fixture("import os,time; print(os.getpid()); time.sleep(20)")
        start = self.run_command('fixture')
        self.assertTrue(start['cancellable'])
        deadline = time.monotonic() + 1
        while time.monotonic() < deadline:
            running = self.runner.request({'action': 'status'})
            if running['stdout']:
                break
            time.sleep(.01)
        pid = int(running['stdout'])
        self.assertEqual(self.run_command('pwd')['status'], 'busy')
        self.assertTrue(self.runner.request({'action': 'cancel', 'id': start['id']})['cancellation_requested'])
        result = self.result(start['id'])
        self.assertEqual(result['status'], 'cancelled')
        self.assertFalse(result['cancellable'])
        self.assertFalse(Path('/proc', str(pid)).exists())

    def test_command_deadline_reports_timeout(self):
        self.fixture("import time; time.sleep(20)")
        with patch.object(terminal, 'TIMEOUT', .1):
            start = self.run_command('fixture')
            result = self.result(start['id'])
        self.assertEqual(result['status'], 'timed_out')
        self.assertIsNotNone(result['exit_code'])
