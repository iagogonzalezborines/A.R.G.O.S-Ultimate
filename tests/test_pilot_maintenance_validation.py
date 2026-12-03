"""Validation includes immutable runtime imports without widening worker writes."""
import importlib.util,json,shutil,subprocess,sys,tempfile,time,unittest
from pathlib import Path
from unittest.mock import patch
P=Path(__file__).resolve().parents[1]/'experiments/hermes-pilot'
spec=importlib.util.spec_from_file_location('maintenance_validation_test',P/'maintenance/controller.py');m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)
spec=importlib.util.spec_from_file_location('maintenance_worker_test',P/'maintenance/codex_worker.py');worker=importlib.util.module_from_spec(spec);spec.loader.exec_module(worker)

class CommandConsoleTests(unittest.TestCase):
 def setUp(self):
  self.events=[];self.console=m.CommandConsole('candidate',self.events.append)
  self.item={'type':'commandExecution','id':'cmd-1','command':'API_KEY=sk-abc123456789 command','cwd':'/workspace','status':'inProgress'}
 def event(self,method,**params):
  with patch.object(worker,'emit',side_effect=self.console.observe) as emit:
   worker.event({'method':method,'params':params})
   return emit.call_count
 def test_actual_native_items_stream_redacted_and_deduplicate_aggregate(self):
  self.event('item/started',item=self.item)
  self.event('item/commandExecution/outputDelta',itemId='cmd-1',delta='to\x1b[31mken="private record ')
  self.assertEqual(len(self.events),1)
  self.event('item/commandExecution/outputDelta',itemId='cmd-1',delta='xyz"\nA complete line\n-----BEGIN OPENSSH PRI')
  self.event('item/commandExecution/outputDelta',itemId='cmd-1',delta='VATE KEY-----\nPRIVATEBODY\n-----END OPENSSH PRIVATE KEY-----\nlast line')
  self.event('item/completed',item={**self.item,'status':'completed','exitCode':0,'aggregatedOutput':'A complete line\nlast line'})
  self.assertEqual([x['stage'] for x in self.events],['started','output','output','output','completed'])
  self.assertTrue(all(x['id']=='development-candidate:cmd-1' and x['cwd']=='/workspace' for x in self.events))
  self.assertEqual(self.events[-1]['exit_code'],0)
  rendered=''.join(e.get('text','') for e in self.events)
  self.assertEqual(rendered,'token=[redacted]\nA complete line\n[redacted private key]\nlast line')
  record=json.dumps(self.events)
  for value in ('private record','PRIVATEBODY','sk-abc123456789','\u001b'):self.assertNotIn(value,record)
 def test_completed_aggregate_is_evidence_when_no_deltas_arrive(self):
  self.event('item/started',item=self.item)
  self.event('item/completed',item={**self.item,'status':'failed','exitCode':7,'aggregatedOutput':'one\ntwo\n'})
  self.assertEqual(self.events[1]['text'],'one\ntwo\n')
  self.assertEqual((self.events[2]['status'],self.events[2]['exit_code']),('failed',7))
 def test_truncation_withholds_pending_fragment_and_shutdown_has_no_exit_receipt(self):
  self.event('item/started',item=self.item)
  self.event('item/commandExecution/outputDelta',itemId='cmd-1',delta='sk-veryprivate')
  self.event('item/commandExecution/outputDelta',itemId='cmd-1',delta='x'*8500)
  self.event('item/commandExecution/outputDelta',itemId='cmd-1',delta='abc123tail\n')
  self.console.close()
  self.assertEqual([e['stage'] for e in self.events],['started','output','completed'])
  self.assertIn('Additional output omitted',self.events[1]['text'])
  self.assertEqual(self.events[2]['status'],'unconfirmed')
  self.assertIsNone(self.events[2]['exit_code'])
  self.assertNotIn('private',json.dumps(self.events))
  self.assertEqual(self.event('item/reasoning/textDelta',itemId='cmd-1',delta='not terminal text'),0)

class MaintenanceValidationTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name)
  self.live=self.root/'live';(self.live/'runtime').mkdir(parents=True)
  for name in ['speech_pipeline.py','speech_text.py']:shutil.copyfile(P/'ui-workbench/runtime'/name,self.live/'runtime'/name)
  self.maintenance=m.Maintenance(root=self.live,state=self.root/'private')
  self.ident='a'*24;self.folder=self.maintenance.private/'proposals'/self.ident;self.candidate=self.folder/'candidate'
  shutil.copytree(self.live,self.candidate);self.baseline=self.maintenance.manifest()
  self.maintenance.put({'id':self.ident,'baseline':self.baseline,'status':'preparing','expires':time.time()+300})
 def change(self):
  file=self.candidate/'runtime/speech_pipeline.py';file.write_text(file.read_text()+'\n# candidate fixture\n')
 @unittest.skipUnless(shutil.which('bwrap'),'Bubblewrap required')
 def test_actual_validator_loads_relative_speech_import_and_binds_read_only_support(self):
  self.change();row=self.maintenance.validate(self.ident)
  self.assertTrue(row['validation']['ok']);self.assertEqual(row['validation']['speech_checks'],3)
  self.assertEqual([r['path'] for r in row['changed_files']],['runtime/speech_pipeline.py'])
  self.assertEqual(row['candidate_manifest']['runtime/speech_text.py'],self.baseline['runtime/speech_text.py'])
  self.assertNotIn('runtime/speech_text.py',m.EDITABLE);self.assertNotIn('runtime/workspace_broker.py',m.EDITABLE)
  # A host support update invalidates exact review, as does a candidate edit.
  file=self.live/'runtime/speech_text.py';file.write_text(file.read_text()+'\n# changed after review\n')
  with self.assertRaisesRegex(PermissionError,'Source changed since review'):self.maintenance.confirm(self.ident,row['review_digest'],True)
 def test_modified_or_removed_support_is_rejected_before_candidate_execution(self):
  self.change();support=self.candidate/'runtime/speech_text.py'
  for replacement in ('# tampered\n',None):
   if replacement is None:support.unlink()
   else:support.write_text(replacement)
   with patch.object(m,'validate_candidate') as validator:
    with self.assertRaisesRegex(PermissionError,'Read-only validation support'):self.maintenance.validate(self.ident)
    validator.assert_not_called()
 @unittest.skipUnless(shutil.which('bwrap'),'Bubblewrap required')
 def test_os_candidate_worker_cannot_write_or_replace_support_but_can_edit_source(self):
  # Build the exact production sandbox around synthetic runtime/tool paths.
  fake=self.root/'pilot';fake.mkdir();(fake/'source').mkdir();(fake/'env').mkdir();(fake/'tools').mkdir();(fake/'bin').mkdir();(fake/'maintenance').mkdir()
  (fake/'pilot.py').write_text('');(fake/'maintenance/codex_worker.py').write_text('');(self.folder/'codex').mkdir();(self.folder/'request.json').write_text('{}')
  sys.path.insert(0,str(P));self.addCleanup(lambda:sys.path.remove(str(P)))
  probe="""import json,pathlib
p=pathlib.Path('/workspace/runtime/speech_text.py');denials=[]
for op in [lambda:p.write_text('bad'),lambda:p.unlink(),lambda:p.rename(p.with_name('moved.py'))]:
 try:op();denials.append(False)
 except OSError:denials.append(True)
pathlib.Path('/workspace/runtime/speech_pipeline.py').write_text('# permitted')
print(json.dumps(denials))
"""
  with patch.object(m,'P',fake),patch.object(m,'BASE',fake/'maintenance'):
   r=subprocess.run(m.coding_sandbox(self.folder,['/usr/bin/python','-c',probe]),capture_output=True,text=True,timeout=10)
  self.assertEqual(r.returncode,0,r.stderr);self.assertEqual(json.loads(r.stdout),[True,True,True]);self.assertEqual((self.candidate/'runtime/speech_pipeline.py').read_text(),'# permitted')
if __name__=='__main__':unittest.main()
