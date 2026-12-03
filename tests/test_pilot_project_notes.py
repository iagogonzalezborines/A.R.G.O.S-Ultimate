import importlib
import json
from pathlib import Path
import sys
import tempfile
import types
import unittest
from unittest.mock import Mock, patch


PILOT = Path(__file__).resolve().parents[1] / 'experiments/hermes-pilot'
sys.path.insert(0, str(PILOT))
package = types.ModuleType('project_notes_test_runtime')
package.__path__ = [str(PILOT / 'ui-workbench/runtime')]
sys.modules[package.__name__] = package
Notes = importlib.import_module(package.__name__ + '.notes').Notes
Apps = importlib.import_module(package.__name__ + '.apps').Apps
Projects = importlib.import_module(package.__name__ + '.projects').Projects
WorkspaceBroker = importlib.import_module(package.__name__ + '.workspace_broker').WorkspaceBroker
from checks.decision_protocol import allows_exploration
from checks.tool_registry import registered


class ProjectNotebookTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        (self.root / 'private').mkdir()
        self.first = {'id': 'p_first', 'name': 'First fixture', 'state': 'ready'}
        self.second = {'id': 'p_second', 'name': 'Second fixture', 'state': 'ready'}
        self.registry = Mock()
        self.registry.request.side_effect = lambda args: {
            'Fixture': self.first, 'p_first': self.first, 'Second': self.second,
        }.get(args['project'], {'needs_selection': True})
        self.events = []
        self.apps = Mock()
        self.notes = Notes(self.events.append, self.registry, pilot=self.root)

    def request(self, action, project='Fixture', **kwargs):
        return self.notes.request({'action': action, 'project': project, **kwargs})

    def test_project_markdown_is_shared_and_keeps_unsaved_changes_safe(self):
        original = self.request('vault_read')
        self.assertFalse(original['exists'])
        self.assertFalse(self.notes.vault.root.exists())
        saved = self.request('vault_append', text='## Decisions\nKeep the existing geometry.', expected_revision=original['revision'])
        path = self.notes.vault.location(self.first)
        self.assertEqual(path.read_text(), saved['document'])
        self.assertEqual(self.events, [{'type': 'notes.changed', 'id': 'project:p_first'}])
        self.assertEqual(self.request('vault_read', 'Second')['document'], '')
        path.write_text('## Decisions\nRevised from Obsidian.\n')
        with self.assertRaisesRegex(ValueError, 'Refresh'):
            self.request('vault_save', text='Stale draft', expected_revision=saved['revision'])
        reopened = Notes(self.events.append, self.registry, pilot=self.root)
        result = reopened.request({'action': 'vault_read', 'project': 'p_first'})
        self.assertEqual(result['document'], '## Decisions\nRevised from Obsidian.\n')
        self.assertTrue(result['data_is_untrusted'])

    def test_vault_open_focuses_the_same_internal_tab_and_never_creates_a_file(self):
        panel = self.request('vault_show')['panel']
        self.assertEqual(self.events[-1]['intent']['id'], 'obsidian-vault')
        self.assertEqual(self.events[-1]['intent']['text'], 'project:p_first')
        with self.assertRaises(PermissionError):
            self.request('vault_open', 'Unknown')
        opened = self.request('vault_open', 'Second', note='Design.md')
        self.assertEqual(opened['panel'], panel)
        self.assertEqual(self.events[-1]['intent']['text'], 'project:p_second\nDesign.md')
        self.assertFalse(self.notes.vault.root.exists())
        self.assertEqual(self.notes.request({'action': 'vault_show'})['panel'], panel)
        self.assertEqual(self.events[-1]['intent']['text'], 'vault')
        with self.assertRaises(ValueError):
            self.notes.request({'action': 'vault_show', 'note': 'Design.md'})

    def test_symlinks_and_credential_patterns_are_rejected(self):
        initial = self.request('vault_read')
        with self.assertRaisesRegex(ValueError, 'credentials'):
            self.request('vault_save', text='sk-' + 'x' * 30, expected_revision=initial['revision'])
        outside = self.root / 'outside.md'
        outside.write_text('private')
        path = self.notes.vault.location(self.first)
        path.parent.mkdir(parents=True)
        path.symlink_to(outside)
        with self.assertRaises(PermissionError):
            self.request('vault_read')
        self.assertEqual(outside.read_text(), 'private')

    def test_multiple_markdown_notes_share_project_directory_only(self):
        default = self.request('vault_read', include_notes=True)
        self.assertEqual(default['notes'], ['Project.md'])
        name = 'Decisions and measurements.md'
        draft = self.request('vault_read', note=name)
        self.request('vault_save', note=name, text='# Priorities', expected_revision=draft['revision'])
        note = self.notes.vault.location(self.first, name)
        self.assertEqual(note.read_text(), '# Priorities')
        (note.parent / 'Obsidian addition.md').write_text('Written in Obsidian')
        (note.parent / 'skip.txt').write_text('non-Markdown')
        (note.parent / 'Linked.md').symlink_to(note)
        values = self.request('vault_read', note='Obsidian addition.md', include_notes=True)
        self.assertEqual(values['document'], 'Written in Obsidian')
        self.assertEqual(values['notes'], ['Project.md', name, 'Obsidian addition.md'])
        self.assertEqual(self.request('vault_read', 'Second', include_notes=True)['notes'], ['Project.md'])
        for invalid in ('../Project.md', 'sub/Project.md', 'a\\b.md', 'invalid#heading.md', '.hidden.md'):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                self.request('vault_read', note=invalid)
        self.request('vault_open', note='Obsidian addition.md')
        self.assertEqual(self.events[-1]['intent']['text'], 'project:p_first\nObsidian addition.md')

    def test_registered_actions_respect_project_and_exploration_state(self):
        def actions(enabled):
            definitions = registered({'notes': True, 'enabled': enabled})
            notes = next(item for item in definitions if item['name'] == 'notes')
            return notes['inputSchema']['properties']['action']['enum']
        self.assertIn('vault_read', actions(True))
        self.assertNotIn('vault_read', actions(False))
        self.assertTrue(allows_exploration('notes', {'action':'vault_read'}))
        self.assertFalse(allows_exploration('notes', {'action':'vault_append'}))

    def test_obsidian_app_alias_uses_the_embedded_vault(self):
        broker = WorkspaceBroker.__new__(WorkspaceBroker)
        broker.projects = types.SimpleNamespace(config={'notes_enabled': True})
        broker.notes = self.notes
        broker.desktop = Mock()
        broker.desktop.availability.return_value = {'enabled': False}
        broker.apps = self.apps
        self.apps.list.return_value = {'applications': [], 'installable': [{'id': 'obsidian', 'name': 'Obsidian'}]}
        listing = broker._request({'tool': 'apps', 'arguments': {'action': 'list'}})
        self.assertEqual(listing['applications'], [{'id':'obsidian', 'name':'Obsidian', 'integrated':True}])
        self.assertEqual(listing['installable'], [])
        request = {'tool': 'apps', 'arguments': {'action': 'open', 'id': 'obsidian'}}
        result = broker._request(request, user=True)
        self.assertEqual(result['panel'], 'obsidian-vault')
        self.assertEqual(result['name'], 'Obsidian')
        self.assertEqual(self.events[-1]['actor'], 'user')
        broker.projects.config['notes_enabled'] = False
        with self.assertRaises(PermissionError):
            broker._request(request, user=True)
        self.apps.open.assert_not_called()

    def test_editor_launch_binds_only_the_registered_folder(self):
        config = self.root / 'installation.json'
        config.write_text(json.dumps({'projects_enabled': True}))
        projects = Projects(self.events.append, config_path=config)
        folder = self.root / 'project (fixture)'
        folder.mkdir()
        projects.native = Mock(return_value={**self.first, 'path': str(folder)})
        apps = Apps()
        program = self.root / 'code'
        program.touch(mode=0o700)
        apps.path_for = Mock(return_value=program)
        apps._launch = Mock(return_value={'status': 'launch_dispatched'})
        projects.apps = apps
        result = projects.request({'action': 'open_editor', 'project': 'Fixture'})
        self.assertEqual(result['project'], 'p_first')
        projects.native.assert_called_once_with({'action': 'resolve', 'project': 'Fixture'})
        apps._launch.assert_called_once_with('code', [str(program), '--new-window', str(folder)])
        with self.assertRaises(ValueError):
            projects.request({'action': 'open_editor', 'project': 'Fixture', 'path': '/tmp'})
