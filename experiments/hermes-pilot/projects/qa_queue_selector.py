"""Test an unapplied native selector patch in disposable stores, without inference."""
from pathlib import Path
import argparse
import ast
import hashlib
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
from unittest.mock import patch

def main():
 parser=argparse.ArgumentParser();parser.add_argument('--source',type=Path,required=True);args=parser.parse_args()
 source=args.source.resolve();original=source/'hermes_cli/kanban_db_dispatch.py';before=hashlib.sha256(original.read_bytes()).hexdigest()
 proposal=Path(__file__).resolve().parents[1]/'reports/queue-reconciliation-2026-11-11/native-task-selector-proposal.diff'
 with tempfile.TemporaryDirectory(prefix='argos-queue-selector-') as folder:
  root=Path(folder);candidate=root/'hermes_cli/kanban_db_dispatch.py';candidate.parent.mkdir();candidate.write_bytes(original.read_bytes())
  function=next(n for n in ast.parse(candidate.read_text()).body if isinstance(n,ast.FunctionDef) and n.name=='dispatch_once')
  if 'task_ids' not in {a.arg for a in function.args.kwonlyargs}:
   subprocess.run(['patch','--batch','--forward','-p1','-i',str(proposal)],cwd=root,check=True,capture_output=True)
  os.environ.clear();os.environ.update(PATH='/usr/bin:/bin',LANG='C.UTF-8',HOME=str(root/'home'),HERMES_HOME=str(root/'native'),HERMES_KANBAN_HOME=str(root/'native'),PYTHONDONTWRITEBYTECODE='1',HERMES_QUIET='1')
  (root/'native').mkdir();(root/'home').mkdir();(root/'repo').mkdir();(root/'native/config.yaml').write_text('kanban:\n  review_dispatch: false\n  dispatch_in_gateway: false\n')
  sys.dont_write_bytecode=True;sys.path.insert(0,str(source))
  from hermes_cli import kanban_db as kb
  from hermes_cli.kanban_db_connect import connect_closing
  spec=importlib.util.spec_from_file_location('hermes_cli.argos_selector_candidate',candidate);module=importlib.util.module_from_spec(spec);sys.modules[spec.name]=module;spec.loader.exec_module(module)
  kb.create_board('selector-proof',default_workdir=str(root/'repo'));spawns=[];checks={}
  with connect_closing(board='selector-proof') as conn,patch.object(module,'_profile_exists_fn',return_value=lambda name:True),patch.object(module,'_memory_pressure_level',return_value='normal'):
   def task(title,**kw):
    ident=kb.create_task(conn,title=title,assignee='engineering-proof',workspace_kind='dir',workspace_path=str(root/'repo'),initial_status='blocked',board='selector-proof',**kw);kb.unblock_task(conn,ident);return ident
   old=task('Retained older task',priority=100);selected=task('Requested follow-up',priority=1)
   def spawn(claimed,workspace,board=None):spawns.append(claimed.id);return None
   tick=lambda **kw:module.dispatch_once(conn,board='selector-proof',spawn_fn=spawn,max_spawn=1,max_in_progress=1,**kw)
   tick(task_ids=[selected]);assert spawns==[selected];assert kb.get_task(conn,old).status=='ready';assert not kb.list_runs(conn,old);checks['selection_before_claim']=True
   assert len(kb.list_runs(conn,selected))==1;tick(task_ids=[selected]);assert len(kb.list_runs(conn,selected))==1;checks['single_writer_and_no_duplicate_attempt']=True
   current=kb.get_task(conn,selected);kb.request_review(conn,selected,summary='Fixture handoff',expected_run_id=current.current_run_id)
   child=task('Dependent work',parents=[selected]);tick(task_ids=[child]);assert spawns==[selected];assert not kb.list_runs(conn,child);checks['dependencies_preserved']=True
   for invalid in [[],['x']*65,'not-a-list',[None]]:
    try:tick(task_ids=invalid)
    except ValueError:pass
    else:raise AssertionError('Invalid selector accepted')
   tick(task_ids=['t_missing']);assert spawns==[selected];checks['invalid_or_unknown_selection_cannot_claim_siblings']=True
   with patch.object(module,'review_dispatch_enabled',return_value=True):tick(task_ids=[child])
   assert kb.get_task(conn,selected).status=='review';assert len(kb.list_runs(conn,selected))==1;checks['excluded_review_not_claimed']=True
   tick(task_ids=[old]);assert spawns==[selected,old];checks['other_task_retained_and_explicitly_selectable']=True
  assert hashlib.sha256(original.read_bytes()).hexdigest()==before
  print(json.dumps({'checks':checks,'vendor_unchanged':True,'native_records':True,'spawn_stub':True,'model_inference':False,'host_commands_by_worker':False,'claim':'candidate selection and native claims/runs only; not owned-worker recovery or automatic queue draining'}))

if __name__=='__main__':main()
