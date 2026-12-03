import importlib
import json
from pathlib import Path
import sys
import tempfile
import types
import unittest
from unittest.mock import Mock

PILOT = Path(__file__).resolve().parents[1] / 'experiments/hermes-pilot'
sys.path.insert(0, str(PILOT))
package = types.ModuleType('pilot_capability_audit')
package.__path__ = [str(PILOT / 'ui-workbench/runtime')]
sys.modules[package.__name__] = package
broker = importlib.import_module(package.__name__ + '.workspace_broker')


class CapabilityAuditTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.b = object.__new__(broker.WorkspaceBroker)
        self.b.audit_file = Path(directory.name) / 'audit.jsonl'
        self.b.audit_turn = 'a' * 32

    def rows(self):
        return [json.loads(line) for line in self.b.audit_file.read_text().splitlines()]

    def test_bind_before_completion_and_exclude_request_contents(self):
        def act(req, **kwargs):
            self.b.audit_turn = 'b' * 32
            return {'ok': True, 'status': 'launch_dispatched', 'name': 'private business'}
        self.b._request = act
        self.b.request({'tool': 'apps', 'arguments': {'action': 'open', 'id': 'private name'}}, model=True)
        row, = self.rows()
        self.assertEqual((row['source'], row['request_id'], row['evidence']), ('model', 'a' * 32, 'accepted'))
        self.assertGreaterEqual(row['duration_seconds'], 0)
        self.assertNotIn('private', str(row))
        self.assertEqual(self.b.audit_file.stat().st_mode & 0o777, 0o600)

    def test_direct_does_not_inherit_native_id_and_returns_original_error(self):
        self.b._request = Mock(side_effect=PermissionError('private mistake'))
        value = {'tool': 'files', 'arguments': {'action': 'private', 'operation': 'private'}}
        token = broker.current_capability_request.set('c' * 32)
        try:
            with self.assertRaisesRegex(PermissionError, 'private mistake'):
                self.b.request(value)
        finally:
            broker.current_capability_request.reset(token)
        row, = self.rows()
        self.assertEqual((row['source'], row['request_id'], row['error']), ('direct', 'c' * 32, 'PermissionError'))
        self.assertNotIn('private', str(row))
        self.b._request = Mock(return_value={})
        self.b.request({'tool': 'projects', 'arguments': {'action': 'availability'}}, model=True)
        self.b.request({'tool': 'workspace', 'arguments': {'action': 'inspect'}}, user=True)
        self.assertEqual(len(self.rows()), 1)

    def test_nested_call_has_only_one_direct_receipt(self):
        def call(req, **kwargs):
            if req['tool'] == 'storage':
                return self.b.request({'tool': 'files', 'arguments': {'action': 'open'}})
            return {'ok': True, 'windows': []}
        self.b._request = call
        token = broker.current_capability_request.set('c' * 32)
        try:
            self.b.request({'tool': 'storage', 'arguments': {'action': 'browse'}})
        finally:
            broker.current_capability_request.reset(token)
        row, = self.rows()
        self.assertEqual((row['tool'], row['evidence']), ('storage', 'ui_acknowledged'))

    def test_native_outcome_and_confirmed_viewer_are_distinct(self):
        blocked = {'id': 't_12345678', 'project_id': 'p_98765432', 'title': 'private',
                   'status': 'blocked', 'dispatch': 'engineering_busy'}
        result = broker.capability_receipt('projects', 'task_create', blocked, None)
        self.assertEqual((result['evidence'], result['task_id'], result['task_status']), ('waiting', blocked['id'], 'blocked'))
        self.assertNotIn('private', str(result))
        result = broker.capability_receipt('workspace', 'visual', {'ok': True, 'result': {'loaded': True, 'selected_panel': 'private'}}, None)
        self.assertEqual(result['evidence'], 'viewer_loaded')
        self.assertNotIn('private', str(result))
        partial = broker.capability_receipt('workspace', 'layout', {'ok': False, 'completed': [{}], 'error': 'private'}, None)
        self.assertEqual((partial['evidence'], partial['ok']), ('partial', False))

    def test_unwritable_audit_never_changes_result(self):
        self.b._request = Mock(return_value={'ok': True})
        self.b.audit_file = self.b.audit_file / 'missing' / 'audit.jsonl'
        result = self.b.request({'tool': 'workspace', 'arguments': {'action': 'clear'}}, model=True)
        self.assertEqual(result, {'ok': True})

    def test_async_artifact_available_records_actual_task_and_no_current_request(self):
        self.b.closed = False
        self.b.publish = Mock()
        self.b.projects = Mock()
        self.b.projects.native.return_value = {'sha256': 'e' * 64}
        task = {'id': 't_12345678', 'project_id': 'p_98765432', 'run_id': 9, 'status': 'review',
                'capability': 'cad.parametric', 'title': 'private name', 'artifacts': ['private-part.stl']}
        result = self.b.deliver_native(task, None)
        self.assertFalse(result['loaded'])
        row, = self.rows()
        self.assertEqual((row['evidence'], row['task_id'], row['run_id'], row['request_id']),
                         ('artifact_available', task['id'], 9, None))
        self.assertNotIn('private', str(row))
