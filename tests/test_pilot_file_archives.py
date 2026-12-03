"""A ZIP is inspectable and extractable through the same reviewed Files entry point."""
import importlib
import hashlib
import os
from pathlib import Path
import stat
import sys
import tempfile
import types
import unittest
from unittest.mock import patch
import zipfile

PILOT = Path(__file__).resolve().parents[1] / 'experiments/hermes-pilot'
sys.path.insert(0, str(PILOT))
package = types.ModuleType('pilot_zip_test')
package.__path__ = [str(PILOT / 'ui-workbench/runtime')]
sys.modules[package.__name__] = package
broker = importlib.import_module(package.__name__ + '.workspace_broker')


class ZipFileTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        (self.root / 'workspaces').mkdir()
        root_patch = patch.object(broker, 'ROOT', self.root / 'ui-workbench')
        root_patch.start()
        self.addCleanup(root_patch.stop)
        self.events = []
        self.service = broker.WorkspaceBroker(
            self.events.append, lambda value: value, files=broker.Files({'Fixture': self.root}),
            socket_path=self.root / 'broker.sock')
        self.addCleanup(self.service.close)
        self.path = self.root / 'Pedal mount.zip'

    def write_zip(self, members):
        with zipfile.ZipFile(self.path, 'w', compression=zipfile.ZIP_DEFLATED) as archive:
            for name, data in members:
                archive.writestr(name, data)

    def request(self, action, *, user=False, **kwargs):
        return self.service.request({'tool': 'files', 'arguments': {'action': action, **kwargs}}, user=user)

    def propose(self, **kwargs):
        return self.request('propose', operation='extract', path=str(self.path), **kwargs)

    def accept(self, proposal):
        return self.request('confirm', user=True, approve=True, proposal_id=proposal['id'])

    def test_inventory_review_extract_and_read(self):
        self.write_zip([('files/', ''), ('files/front.stl', 'solid part'), ('README.txt', 'instructions')])
        result = self.request('read', path=str(self.path))
        self.assertFalse(result['editable'])
        self.assertIn('files/front.stl', result['text'])
        self.assertEqual(result['archive'], {'files': 2, 'directories': 1, 'bytes': 22})
        self.assertIn('extract', broker.audit_vocabulary()['files']['operation'])
        proposal = self.propose()
        target = self.path.with_suffix('')
        self.assertFalse(target.exists())
        self.assertEqual(proposal['status'], 'awaiting_user_review')
        self.assertEqual(self.request('review', user=True, proposal_id=proposal['id'])['archive'], result['archive'])
        with self.assertRaises(PermissionError):
            self.request('confirm', approve=True, proposal_id=proposal['id'])
        self.assertEqual(self.accept(proposal)['destination'], str(target))
        self.assertEqual(self.request('read', path=str(target / 'README.txt'))['text'], 'instructions')
        self.assertEqual((target / 'files/front.stl').read_bytes(), b'solid part')
        with self.assertRaises(FileExistsError):
            self.propose()

    def test_proposal_checks_scope_and_change_before_publication(self):
        self.write_zip([('readme', 'before')])
        with self.assertRaises(PermissionError):
            self.propose(destination='/outside/the/scope')
        proposal = self.propose()
        self.write_zip([('readme', 'after')])
        with self.assertRaises(PermissionError):
            self.accept(proposal)
        target = self.path.with_suffix('')
        self.assertFalse(target.exists())
        proposal = self.propose()
        target.mkdir()
        with self.assertRaises(FileExistsError):
            self.accept(proposal)
        self.assertEqual(list(target.iterdir()), [])
        self.assertFalse(list(self.root.glob('.argos-extract-*')))

    def test_archive_preview_for_model_and_workspace_metadata(self):
        self.write_zip([('files/front.stl', 'part'), ('README.txt', 'mount')])
        expected = hashlib.sha256(self.path.read_bytes()).hexdigest()
        for user, args in [(False, {}), (True, {'metadata_only': True}), (True, {})]:
            with self.subTest(user=user, args=args):
                value = self.request('preview', path=str(self.path), user=user, **args)
                self.assertEqual(value['kind'], 'archive')
                self.assertEqual(value['archive']['files'], 2)
                self.assertIn('files/front.stl', value['text'])
                self.assertEqual(value['sha256'], expected)
                self.assertTrue(value['preview_available'])
                self.assertNotIn('html', value)
        self.assertFalse(self.path.with_suffix('').exists())

    def test_unsafe_names_types_and_conflicts_are_rejected_at_review(self):
        symlink = zipfile.ZipInfo('linked')
        symlink.external_attr = (stat.S_IFLNK | 0o777) << 16
        for members in [
            [('../other/file', 'data')], [('/absolute', 'data')], [('.private', 'data')],
            [(symlink, 'somewhere')], [('foo', 'a'), ('foo/subdir', 'b')],
            [('credentials.txt', 'data')], [('subdir/dir\\name', 'data')],
        ]:
            with self.subTest(members=members):
                self.write_zip(members)
                with self.assertRaises(ValueError):
                    self.propose()
                self.assertFalse(self.path.with_suffix('').exists())

    def test_cancellation_and_crc_failure_leave_no_partial_folder(self):
        self.write_zip([('model.stl', 'part')])
        proposal = self.propose()
        self.service.files.stopping.set()
        with self.assertRaises(InterruptedError):
            self.accept(proposal)
        self.service.files.stopping.clear()
        with zipfile.ZipFile(self.path, 'w', compression=zipfile.ZIP_STORED) as archive:
            archive.writestr('one', b'already written')
            archive.writestr('two', b'other unique body')
        data = self.path.read_bytes().replace(b'other unique body', b'wrong unique body')
        self.path.write_bytes(data)
        with self.assertRaises(zipfile.BadZipFile):
            self.accept(self.propose())
        self.assertFalse(self.path.with_suffix('').exists())
        self.assertFalse(list(self.root.glob('.argos-extract-*')))

    def test_large_member_limit_and_symlink_source(self):
        self.write_zip([('file', 'data')])
        with patch.object(broker.file_archives, 'MAX_TOTAL', 1), self.assertRaises(ValueError):
            self.propose()
        link = self.root / 'linked.zip'
        link.symlink_to(self.path)
        with self.assertRaises(OSError):
            self.request('propose', operation='extract', path=str(link))
        hardlink = self.root / 'hard.zip'
        os.link(self.path, hardlink)
        with self.assertRaises(PermissionError):
            self.request('read', path=str(hardlink))
