"""Explicit native context maintenance. No turn replay, transcript deletion or idle worker."""
import argparse
import contextlib
import json
from pathlib import Path
import re
import sys
import time

P=Path(__file__).resolve().parents[1];sys.path.insert(0,str(P))
from run_agent import AIAgent
from hermes_state import SessionDB
from hermes_cli.runtime_provider import resolve_runtime_provider
from checks.codex_startup import prepare_codex
from checks.desktop_observer import observe_session
from pilot import FIXTURE

def main():
 parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--session',required=True);parser.add_argument('--apply',action='store_true');args=parser.parse_args()
 if not re.fullmatch('[a-zA-Z0-9-]{1,80}',args.session):raise ValueError('Invalid session')
 db=SessionDB();history=db.get_messages_as_conversation(args.session) or [];before=len(history)
 if not args.apply:print(json.dumps({'messages':before,'changed':False}));db.close();return
 runtime=resolve_runtime_provider(requested='openai-codex',target_model='gpt-6-luna');agent=None;events=[];start=time.monotonic()
 try:
  with contextlib.redirect_stdout(sys.stderr):
   agent=AIAgent(provider=runtime['provider'],api_mode='codex_app_server',model='gpt-6-luna',api_key=runtime.get('api_key'),base_url=runtime.get('base_url'),quiet_mode=True,
       enabled_toolsets=['memory','skills'],disabled_toolsets=['terminal','browser','file','code_execution','delegation','connections','catalog'],session_id=args.session,session_db=db,cwd=str(FIXTURE),max_iterations=4,reasoning_config={'effort':'low'},skip_background_review=True,
       ephemeral_system_prompt=(P/'checks/desktop-voice-contract.txt').read_text())
   ready=prepare_codex(agent,db,args.session);observe_session(agent,lambda e:events.append(e) if e.get('event')=='context.compaction' else None)
   agent._compress_context(history,agent._cached_system_prompt,force=True)
  after=len(db.get_messages_as_conversation(args.session) or [])
  completed=any(e.get('stage')=='completed' for e in events)
  print(json.dumps({'native_compaction_completed':completed,'messages_before':before,'messages_after':after,'transcript_preserved':before==after,'seconds':time.monotonic()-start,'model':ready.get('model','gpt-6-luna')}))
  if not completed or before!=after:raise RuntimeError('Native compaction was not verified')
 finally:
  if agent:
   with contextlib.redirect_stdout(sys.stderr):agent.close()
  db.close()

if __name__=='__main__':main()
