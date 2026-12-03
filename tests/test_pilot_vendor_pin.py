"""Actual source-hash admission, using public pinned code in a disposable tree."""
import importlib.util
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

REPO=Path(__file__).resolve().parents[1]
P=Path.home()/'.local/share/argos-hermes-pilot'
spec=importlib.util.spec_from_file_location('vendor_pin_test',REPO/'experiments/hermes-pilot/projects/worker.py')
m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)

@unittest.skipUnless((P/'source/hermes_state_worker_context.py').is_file(),'Validated local Hermes installation required')
class VendorPinTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
  self.root=Path(self.tmp.name);source=self.root/'source';(source/'hermes_cli').mkdir(parents=True)
  shutil.copy2(P/'source/hermes_state_worker_context.py',source/'hermes_state_worker_context.py')
  self.dispatch=source/'hermes_cli/kanban_db_dispatch.py';shutil.copy2(P/'source/hermes_cli/kanban_db_dispatch.py',self.dispatch)
  self.head=patch.object(m.subprocess,'check_output',return_value='0073fa98cfcf61c066a919df4b336924720f8463\n');self.head.start();self.addCleanup(self.head.stop)
 def test_reviewed_dispatch_source_is_accepted(self):m.verify_pin(self.root)
 def test_unreviewed_dispatch_edit_is_denied(self):
  self.dispatch.write_bytes(self.dispatch.read_bytes()+b'\n# unreviewed edit\n')
  with self.assertRaises(PermissionError):m.verify_pin(self.root)
 def test_unreviewed_persistence_edit_is_denied(self):
  f=self.root/'source/hermes_state_worker_context.py';f.write_bytes(f.read_bytes()+b'\n# unreviewed edit\n')
  with self.assertRaises(PermissionError):m.verify_pin(self.root)
 def test_other_native_revision_is_denied(self):
  m.subprocess.check_output.return_value='unreviewed-revision\n'
  with self.assertRaises(PermissionError):m.verify_pin(self.root)

if __name__=='__main__':unittest.main()
