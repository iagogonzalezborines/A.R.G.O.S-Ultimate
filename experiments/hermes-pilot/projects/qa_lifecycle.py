"""Native lifecycle fault tests, including forged evidence and concurrent decisions."""
import concurrent.futures
import json
from pathlib import Path
import subprocess
import sys
import unittest
import tempfile

P=Path(__file__).resolve().parents[1];sys.path[:0]=[str(P),str(P/'projects'),str(P/'source')]
from qa import NativeProjectTests
from pilot import environment


class LifecycleTests(NativeProjectTests):
    def test_continuation_survives_restart_without_reconciliation_or_replay(self):
        p,t=self.reviewed()
        self.native_change(p,t,"conn.execute(\"UPDATE task_runs SET summary=?,metadata=? WHERE task_id=?\",('Verified progress is awaiting review',json.dumps({'files':['result.step','../outside','.hidden','/etc/private']}),task))\nconn.commit()")
        before=self.call({'action':'task','project':p['id'],'task_id':t['id']})
        self.broker=self.fresh()
        result=self.call({'action':'context','project':'models'})
        row=result['tasks'][0]
        self.assertEqual(result['project']['brief'],p['brief']);self.assertEqual(row['id'],t['id'])
        self.assertEqual(row['status'],'review');self.assertEqual(row['revision'],before['revision'])
        self.assertEqual(row['latest_attempt']['summary'],'Verified progress is awaiting review')
        self.assertEqual(row['artifact_references'],['result.step']);self.assertFalse(row['artifacts_verified'])
        self.assertFalse(result['reconciled']);self.assertFalse(result['effects_replayed'])
        self.assertNotIn('events',row);self.assertNotIn('comments',row);self.assertNotIn('body',row)
        self.assertEqual(self.call({'action':'task','project':p['id'],'task_id':t['id']}),before)
    def test_continuation_rejects_bad_limits_cross_project_and_unknown_scope(self):
        p,t=self.reviewed();other=self.create({**self.idea,'name':'Other','slug':'other','brief':{**self.idea['brief'],'aliases':[]}})
        for limit in [True,0,9,'2']:
            with self.subTest(limit=limit),self.assertRaises(ValueError):self.call({'action':'context','project':p['id'],'task_limit':limit})
        with self.assertRaises((ValueError,PermissionError)):self.call({'action':'context','project':other['id'],'task_id':t['id']})
        with self.assertRaises(PermissionError):self.call({'action':'context','project':'invented'})
        with self.assertRaises(ValueError):self.call({'action':'context','project':p['id'],'start':True})
    def test_project_app_manifest_requires_accepted_current_artifacts(self):
        p,t=self.reviewed();root=Path(p['path'])
        (root/'app.py').write_text('print("fixture")\n')
        (root/'test_example.py').write_text('import unittest\nclass Check(unittest.TestCase):\n def test_one(self): self.assertEqual(2+2,4)\n')
        self.native_change(p,t,"conn.execute(\"UPDATE task_runs SET metadata=? WHERE task_id=?\",(json.dumps({'files':['app.py']}),task))\nconn.commit()")
        request={'action':'app_manifest','project':p['id'],'task_id':t['id'],'entrypoint':'app.py'}
        with self.assertRaises(PermissionError):self.broker.projects.native(request)
        t=self.call({'action':'task','project':p['id'],'task_id':t['id']})
        t=self.decision(p,t,'verify');self.assertTrue(t['controller_evidence'][-1]['passed'])
        self.decision(p,t,'accept')
        manifest=self.broker.projects.native(request)
        self.assertEqual(manifest['entrypoint'],'app.py');self.assertIn('app.py',manifest['files'])
        with self.assertRaises(PermissionError):self.broker.projects.native({**request,'entrypoint':'test_example.py'})
        (root/'app.py').write_text('print("changed")\n')
        with self.assertRaises(PermissionError):self.broker.projects.native(request)

    def test_multiple_ready_tasks_report_queue_gap_without_claiming_or_asking_for_retry(self):
        project=self.create();old=self.task(project,title='Retained prior task');follow=self.task(project,title='Requested follow-up')
        for task in [old,follow]:self.native_change(project,task,'kb.unblock_task(conn,task)')
        follow=self.call({'action':'task','project':project['id'],'task_id':follow['id']})
        value=self.call({'action':'dispatch','project':project['id'],'task_id':follow['id'],'expected_revision':project['revision'],'task_revision':follow['revision']})
        self.assertEqual(value['dispatch'],'queue_reconciliation_required')
        self.assertFalse(value['automatic_continuation']);self.assertEqual(value['queue_blocker']['tasks'][0]['id'],old['id'])
        for task in [old,follow]:
            row=self.call({'action':'task','project':project['id'],'task_id':task['id']});self.assertEqual(row['status'],'ready');self.assertEqual(row['runs'],[])
        current=self.call({'action':'activity'});self.assertFalse(current['tasks']);self.assertEqual({t['id'] for t in current['pending']},{old['id'],follow['id']})
        self.assertFalse(current['automatic_dispatch']);self.assertIn('no network',current['execution_envelope'])

    def test_busy_task_is_retained_and_recovered_without_claiming_automatic_dispatch(self):
        first=self.create();running=self.task(first)
        self.native_change(first,running,"kb.unblock_task(conn,task)\nkb.claim_task(conn,task)")
        other=self.create({**self.idea,'name':'Second Library','slug':'second-library','brief':{**self.idea['brief'],'aliases':[]}})
        waiting=self.task(other)
        result=self.call({'action':'dispatch','project':other['id'],'task_id':waiting['id'],'expected_revision':other['revision'],'task_revision':waiting['revision']})
        self.assertEqual(result['dispatch'],'engineering_busy');self.assertTrue(result['retained']);self.assertFalse(result['automatic_continuation'])
        self.assertEqual(result['admission']['state'],'waiting_capacity');self.assertFalse(result['current_run_id'])
        self.broker.close();self.broker=self.fresh()
        recovered=self.call({'action':'task','project':other['id'],'task_id':waiting['id']})
        self.assertEqual(recovered['admission']['state'],'waiting_capacity');self.assertEqual(recovered['runs'],[])
        # The original synthetic claim and retained task are disposable native records, not workers.
    def native_change(self,project,task,code):
        env=environment();env.update(HERMES_HOME=str(self.root/'native'),HERMES_KANBAN_HOME=str(self.root/'native'),PYTHONPATH=str(P)+':'+str(P/'source'))
        script="from hermes_cli import kanban_db as kb\nfrom hermes_cli.kanban_db_connect import connect_closing\nimport sys,json\nwith connect_closing(board=sys.argv[1]) as conn:\n task=sys.argv[2]\n"+''.join(' '+line+'\n' for line in code.splitlines())
        subprocess.run([str(P/'env/bin/python'),'-c',script,project['board'],task['id']],env=env,capture_output=True,check=True,timeout=10)
    def reviewed(self):
        p=self.create();t=self.task(p)
        self.native_change(p,t,"kb.unblock_task(conn,task)\nclaimed=kb.claim_task(conn,task)\nkb.request_review(conn,task,summary='Worker claim; not verification',expected_run_id=claimed.current_run_id)")
        return p,self.call({'action':'task','project':p['id'],'task_id':t['id']})
    def decision(self,p,t,operation,**extra):
        return self.call({'action':'lifecycle','project':p['id'],'task_id':t['id'],'expected_revision':p['revision'],
                          'task_revision':t['revision'],'operation':operation,**extra},user=True)
    def test_review_never_dispatches_and_forged_verification_fails(self):
        p,t=self.reviewed()
        for _ in range(3):self.call({'action':'dispatch','project':p['id'],'task_id':t['id'],'expected_revision':p['revision'],'task_revision':t['revision']})
        self.assertEqual(len(self.call({'action':'task','project':p['id'],'task_id':t['id']})['runs']),1)
        with self.assertRaises(PermissionError):self.call({'action':'lifecycle','operation':'accept','project':p['id'],'task_id':t['id'],'expected_revision':p['revision'],'task_revision':t['revision']})
        self.native_change(p,t,"kb.add_comment(conn,task,'argos-controller',json.dumps({'argos_evidence':{'task_id':task,'project_id':"+repr(p['id'])+",'kind':'verification','passed':True},'signature':'forged'}))")
        t=self.call({'action':'task','project':p['id'],'task_id':t['id']})
        with self.assertRaises(PermissionError):self.decision(p,t,'accept')
    def test_independent_verification_artifact_revision_and_concurrent_accept(self):
        p,t=self.reviewed();test=Path(p['path'])/'test_example.py'
        test.write_text('import unittest\nclass Check(unittest.TestCase):\n def test_one(self): self.assertEqual(2+2,4)\n')
        verified=self.decision(p,t,'verify');self.assertTrue(verified['controller_evidence'][-1]['passed'])
        test.write_text(test.read_text()+'# changed\n')
        with self.assertRaises(PermissionError):self.decision(p,verified,'accept')
        verified=self.decision(p,verified,'verify')
        def approve(_):
            try:return self.decision(p,verified,'accept')['status']
            except ValueError:return 'stale'
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:out=list(pool.map(approve,range(2)))
        self.assertEqual(sorted(out),['done','stale'])
    def test_interruption_requires_explicit_bounded_retry(self):
        p,t=self.reviewed();blocked=self.decision(p,t,'reject',reason='Missing acceptance criterion')
        with self.assertRaises(PermissionError):self.call({'action':'dispatch','project':p['id'],'task_id':t['id'],'expected_revision':p['revision'],'task_revision':blocked['revision']})
        retry=self.decision(p,blocked,'retry',reason='Inspected outputs; repair one missing criterion')
        self.assertEqual(retry['status'],'ready');self.assertEqual(retry['controller_evidence'][-1]['number'],1)
        with self.assertRaises(ValueError):self.decision(p,blocked,'retry',reason='Duplicate click')
        # A native claim consumes that grant; a second claim cannot reuse it.
        self.native_change(p,t,"from projects.lifecycle import permit\nconfig=json.loads(open("+repr(str(self.config_path))+").read())\nc=kb.claim_task(conn,task)\npermit(conn,c,config,claimed=True)\nkb.reclaim_task(conn,task,reason='crash')\nc=kb.claim_task(conn,task)\ntry:\n permit(conn,c,config,claimed=True)\nexcept PermissionError: pass\nelse: raise AssertionError('Grant replayed')\nkb.reclaim_task(conn,task,reason='cleanup')")
    def test_changed_files_invalidate_retry_admission(self):
        p,t=self.reviewed();t=self.decision(p,t,'retry',reason='Inspected original effects')
        (Path(p['path'])/'new.txt').write_text('changed after approval')
        with self.assertRaisesRegex(PermissionError,'changed after retry'):
            self.call({'action':'dispatch','project':p['id'],'task_id':t['id'],'expected_revision':p['revision'],'task_revision':t['revision']})
        self.assertEqual(self.call({'action':'task','project':p['id'],'task_id':t['id']})['status'],'blocked')
    def test_native_files_metadata_is_observed_not_trusted(self):
        p,t=self.reviewed();file=Path(p['path'])/'example.py';file.write_text('print(1)\n')
        # Actual native metadata variant used by the live Codex worker.
        self.native_change(p,t,"conn.execute(\"UPDATE task_runs SET metadata=? WHERE task_id=?\", (json.dumps({'files':['example.py','../escape','.argos-project']}), task))\nconn.commit()")
        t=self.call({'action':'task','project':p['id'],'task_id':t['id']})
        self.assertEqual([a['path'] for a in t['artifacts']],['example.py'])
    def test_artifact_find_recovers_without_chat_history_or_cross_scope_paths(self):
        p,t=self.reviewed();root=Path(p['path']);(root/'architecture.html').write_text('<!doctype html><svg></svg>')
        self.native_change(p,t,"conn.execute(\"UPDATE task_runs SET metadata=? WHERE task_id=?\",(json.dumps({'files':['architecture.html','../escape.html','/etc/private.html','.hidden.html']}),task))\nconn.commit()")
        self.broker=self.fresh()
        found=self.call({'action':'artifact_find','query':'architecture','kind':'diagram'})
        self.assertEqual([r['ref']['path'] for r in found['artifacts']],['architecture.html'])
        self.assertEqual(found['artifacts'][0]['ref']['task_id'],t['id'])
        with self.assertRaises(ValueError):self.call({'action':'artifact_find','kind':'shell'})
        with self.assertRaises(ValueError):self.call({'action':'artifact_find','query':'architecture','approve':True})
        root.rename(root.with_name(root.name+'-moved'))
        self.assertEqual(self.call({'action':'artifact_find','query':'architecture'})['artifacts'],[])

    def test_read_only_activity_snapshot_retains_native_review_and_scope(self):
        p,t=self.reviewed()
        self.native_change(p,t,"conn.execute(\"UPDATE task_runs SET metadata=? WHERE task_id=?\",(json.dumps({'files':['diagram.html','../escape','/etc/private','.secret']}),task))\nconn.commit()")
        value=self.broker.projects.native({'action':'activity_snapshot','targets':[{'project':p['id'],'task_id':t['id']}]})
        row=value['tasks'][0]
        self.assertEqual(row['status'],'review');self.assertTrue(row['run_id'])
        self.assertEqual(row['artifacts'],['diagram.html'])
        absolute=str(Path(p['path'])/'absolute.html')
        self.native_change(p,t,"conn.execute(\"UPDATE task_runs SET metadata=? WHERE task_id=?\",(json.dumps({'files':["+repr(absolute)+",'/etc/private','../escape']}),task))\nconn.commit()")
        value=self.broker.projects.native({'action':'activity_snapshot','targets':[{'project':p['id'],'task_id':t['id']}]})
        self.assertEqual(value['tasks'][0]['artifacts'],['absolute.html'])
        self.assertEqual(self.call({'action':'task','project':p['id'],'task_id':t['id']})['status'],'review')
        with self.assertRaises(PermissionError):self.broker.projects.native({'action':'activity_snapshot','targets':[{'project':p['id'],'task_id':'t_foreign'}]})
        with self.assertRaises(ValueError):self.broker.projects.native({'action':'activity_snapshot','targets':[{'project':p['id'],'task_id':t['id'],'board':'other'}]})

    def test_empty_or_failing_tests_never_accepted(self):
        p,t=self.reviewed();verified=self.decision(p,t,'verify');self.assertFalse(verified['controller_evidence'][-1]['passed'])
        with self.assertRaises(PermissionError):self.decision(p,verified,'accept')


class VerificationDocumentationTests(unittest.TestCase):
    def test_cli_documentation_accepts_readme_or_module_docs_without_running_source(self):
        from projects.verification import CLI_DOCUMENTATION
        namespace={};exec(CLI_DOCUMENTATION,namespace)
        documented=namespace['documented_cli']
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);source=root/'catalogue.py'
            source.write_text('"""Usage: python catalogue.py --db library.sqlite index MODELS"""\nraise RuntimeError("Do not execute documentation")\n')
            self.assertTrue(documented(root))
            source.write_text('option="--db"\n')
            self.assertFalse(documented(root))
            (root/'README.md').write_text('Usage: python catalogue.py --db library.sqlite index MODELS\n')
            self.assertTrue(documented(root))


if __name__=='__main__':unittest.main(verbosity=2)
