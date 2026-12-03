"""Existing Broker approval boundary plus a native Hermes operation subprocess."""
import json
from pathlib import Path
import subprocess
import sys
import threading
import time

from .machine import PILOT, CONFIG_PATH
from .apps import Apps
from .twitch_service import Twitch
from .project_apps import Applications
sys.path.insert(0, str(PILOT))
from projects.policy import digest, folder_identity, scope_request
from pilot import environment


class Projects:
    def __init__(self, publish, *, config_path=CONFIG_PATH):
        self.publish = publish
        self.config_path = Path(config_path)
        self.config = json.loads(self.config_path.read_text()) if self.config_path.exists() else {}
        self.twitch = Twitch()
        self.applications = Applications()
        self.apps = Apps()
        self.enabled = self.config.get('projects_enabled') is True
        self.pending = {}
        self.previews = {}
        self.lock = threading.RLock()

    def native(self, arguments, *, authorized=False):
        env = environment()
        root = self.config['project_state']
        env.update(HERMES_HOME=root, HERMES_KANBAN_HOME=root, HOME=str(Path(root)/'home'), HERMES_QUIET='1')
        # This submits one native operation. Native workers/owner have independent lifetimes.
        result = subprocess.run([str(PILOT/'env/bin/python'), str(PILOT/'projects/native.py'), str(self.config_path)],
                    input=json.dumps({'arguments':arguments,'authorized':authorized}), env=env,
                    capture_output=True, text=True, timeout=55, cwd=PILOT)
        try:
            response = json.loads(result.stdout)
        except ValueError:
            raise RuntimeError('Native project operation did not return a result; inspect before retrying') from None
        if not response.get('ok'):
            kind = PermissionError if response.get('code') == 'PermissionError' else ValueError
            raise kind(response.get('error', 'Native project operation failed'))
        return response['result']

    def request(self, args, *, user=False, request_id=None):
        if not isinstance(args, dict):
            raise ValueError('Invalid project arguments')
        action = args.get('action')
        if action=='release_preview':
            import re
            if not user or set(args)!={'action','token'} or not re.fullmatch('[a-f0-9]{64}',args.get('token','')):raise PermissionError('Only a trusted viewer may release its preview lease')
            with self.lock:self.previews.pop(args['token'],None)
            return {'ok':True}
        if action == 'availability' and set(args)=={'action'}:
            from adaptive.specialized import catalog
            return {'enabled':self.enabled,'project_map':self.enabled and self.config.get('project_map_enabled') is True,'notes':self.config.get('notes_enabled') is True,
                    'specialists':[r['id'] for r in catalog() if r['available']] if self.enabled else []}
        if not self.enabled:
            raise PermissionError('Persistent Projects is disabled in this installation')
        if action == 'open_editor':
            query = args.get('project')
            if set(args) != {'action','project'} or not isinstance(query,str) or not query.strip():
                raise ValueError('Choose a project by name or ID')
            project = self.native({'action':'resolve','project':query})
            if project.get('state') != 'ready' or not project.get('id'):
                raise PermissionError('Choose one available project')
            return {**self.apps.open_project_editor(project['path']), 'project':project['id']}
        if action == 'app':
            if set(args)-{'action','project','operation','task_id','entrypoint','command','parameters'}:
                raise ValueError('Invalid project application fields')
            operation=args.get('operation')
            if operation not in {'start','status','stop','open','command'}:raise ValueError('Unknown project application operation')
            fields={'action','project','operation'}|({'task_id','entrypoint'} if operation=='start' else {'command','parameters'} if operation=='command' else set())
            if set(args)-fields:raise ValueError('Unexpected application scope fields')
            project=self.native({'action':'resolve','project':args.get('project','')})
            if not project.get('id'):raise PermissionError('Select one authorized project')
            with self.lock:
                if operation=='status':return self.applications.status(project['id'])
                if operation=='stop':return self.applications.stop(project['id'])
                if operation=='command':return self.applications.command(project['id'],args.get('command'),args.get('parameters',{}),request_id=request_id)
                if operation=='start':
                    manifest=self.native({'action':'app_manifest','project':project['id'],'task_id':args.get('task_id'),'entrypoint':args.get('entrypoint')})
                    return self.applications.start(manifest)
                return self.applications.open(project['id'])
        if action == 'integration':
            if set(args)-{'action','project','provider','integration_action','query','channel','limit','days','clip_id'} or args.get('provider')!='twitch':
                raise ValueError('Use the registered Twitch metadata integration')
            project=self.native({'action':'resolve','project':args.get('project','')})
            if not project.get('id'):raise PermissionError('Select one authorized project')
            return self.twitch.request(project['id'],{k:v for k,v in args.items() if k not in {'action','project','provider'}})
        if action == 'propose':
            prepared, task = scope_request(args, self.config)
            existing = self.native({'action':'prepare',**{k:v for k,v in prepared.items() if k!='envelope'}})
            if existing.get('id'):
                return {'status':'registered','project':existing,
                        'next_action':'Use context to check existing work, then task_create for requested new work.'}
            path = Path(prepared['path'])
            if not prepared['register'] and path.exists():
                raise ValueError('The target folder already exists. Choose a new path or review registration of that exact existing folder.')
            identity = folder_identity(path) if prepared['register'] else None
            ident = digest([prepared, task, identity])[:24]
            with self.lock:
                self.pending[ident] = {'id':ident,'prepared':prepared,'first_task':task,'identity':identity,'expires':time.monotonic()+900}
                view = self.review(ident)
            self.publish({'type':'window.open','id':'project-scope-'+ident,'kind':'change',
                          'title':'Autorizar proyecto','text':json.dumps({'id':ident,'tool':'projects'})})
            return {**view, 'status':'awaiting_user_scope', 'created':False}
        if action in {'review','confirm'}:
            allowed = {'action','proposal_id'} | ({'approve'} if action=='confirm' else set())
            if set(args)-allowed or not user:
                raise PermissionError('Only the trusted user can review or approve a project scope')
            with self.lock:
                view = self.review(args.get('proposal_id'))
                if action == 'review':
                    return view
                if type(args.get('approve')) is not bool:
                    raise ValueError('Explicit approval choice required')
                if not args['approve']:
                    self.pending.pop(view['id'])
                    return {'status':'cancelled'}
                item = self.pending[view['id']]
                prepared = item['prepared']
                if prepared['register'] and folder_identity(prepared['path']) != item['identity']:
                    raise PermissionError('The reviewed project folder changed. Prepare a new scope review.')
                arguments = {k:v for k,v in prepared.items() if k!='envelope'}
                result = self.native({'action':'create',**arguments},authorized=True)
                self.pending.pop(view['id'])
            response = {'status':'applied','project':result}
            if item['first_task'] is not None:
                try:
                    response['task'] = self.native({'action':'task_create','project':result['id'],
                        'expected_revision':result['revision'], 'start':True, **item['first_task']})
                except (ValueError, RuntimeError, OSError, subprocess.SubprocessError) as error:
                    response.update(status='project_created_task_unconfirmed',
                        error=str(error)[:360], next_action='Inspect native project context before retrying.')
            return response
        if action == 'create':
            raise PermissionError('Use a concrete scope proposal; the agent cannot authorize its own project')
        if action=='open_map':
            if set(args)-{'action','project'}:raise ValueError('Invalid map request')
            if self.config.get('project_map_enabled') is not True:raise PermissionError('Project Map is unavailable')
            project=args.get('project','')
            if project:project=self.native({'action':'resolve','project':project})['id']
            self.publish({'type':'window.open','id':'project-map','kind':'project','title':'Proyectos','text':project})
            return {'status':'requested','project':project}
        if action in {'lifecycle','map_action'}:
            if not user:raise PermissionError('Task decisions require the trusted user surface')
            return self.native(args,authorized=True)
        result=self.native({**args,'metadata_only':True} if action=='artifact' and not user else args)
        if action=='artifact' and not user:
            result.pop('html',None);result.pop('data_url',None)
            if len(result.get('text',''))>12000:result['text']=result['text'][:12000];result['truncated']=True
            result['presentation']='Metadata only; use workspace.visual.present with the same project/task/path to load the actual isolated viewer.'
        if action=='artifact' and user and result.get('kind')=='html':
            result=self.cache_preview(result)
        return result

    def cache_preview(self,result):
        import secrets
        token=secrets.token_hex(32)
        with self.lock:
            self.previews={k:v for k,v in self.previews.items() if v[0]>time.monotonic()}
            while len(self.previews)>=8:self.previews.pop(next(iter(self.previews)))
            self.previews[token]=(time.monotonic()+900,result.pop('html'),result.get('viewer')=='model')
        result['preview_url']='/project-preview/'+token
        return result

    def preview_policy(self,token):
        from projects.artifact_preview import POLICY
        item=self.previews.get(token)
        if not item or item[0]<time.monotonic():raise ValueError('Preview expired')
        return POLICY.replace("worker-src 'none'","worker-src blob:") if len(item)>2 and item[2] else POLICY

    def preview(self,token):
        with self.lock:
            item=self.previews.get(token)
            if not item or item[0]<time.monotonic():raise ValueError('Preview expired; reopen the artifact')
            return item[1].encode('utf-8')

    def review(self, ident):
        item = self.pending.get(ident)
        if not item or item['expires'] < time.monotonic():
            raise ValueError('Project scope approval expired; prepare it again')
        details = item['prepared']
        if item['first_task'] is not None:
            details = {**details, 'first_task_on_approval':item['first_task']}
        return {'id':ident,'tool':'projects','operation':'project','path':item['prepared']['path'],
                'brief':item['prepared']['brief'],'name':item['prepared']['name'],
                'first_task':item['first_task'], 'content':json.dumps(details,ensure_ascii=False,indent=2)}
