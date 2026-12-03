"""Codex Desktop's presentation capability. ARGOS owns the live UI and its receipts."""
import hashlib
import json
from pathlib import PurePath
import time

ACTIONS = {
    'inspect': (set(), set()),
    'desktop_discover': (set(), set()),
    'move_window': ({'candidate','output'}, set()),
    'focus_window': ({'candidate'}, set()),
    'find_artifact': ({'query'}, {'project'}),
    'present': ({'observation','ref'}, {'display'}),
    'viewer': ({'observation','panel','viewer_operation'}, set()),
    'move_panel': ({'observation','panel','display'}, set()),
}
TEXT = {'type':'string','minLength':1,'maxLength':2048}
TOOL = {'name':'argos','description':'Operate the running ARGOS workspace. Inspect for windows, displays and an observation token. Use find_artifact for registered design results. Present a project/task/path reference or an allowed STL, STEP or GLB file as {"file":"..."}; the result includes the loaded panel. Use viewer with viewer_operation=snapshot for actual model pixels. Refresh the observation after a layout change. For an explicit host window request, desktop_discover returns candidates and physical output names; move_window or focus_window confirms compositor placement for that candidate. Desktop history and project execution stay in ARGOS.',
        'inputSchema':{'type':'object','required':['action'],'additionalProperties':False,
            'properties':{'action':{'type':'string','enum':list(ACTIONS)},'query':TEXT,'project':TEXT,
                'candidate':TEXT,'output':TEXT,'observation':{'type':'string','pattern':'^[a-f0-9]{64}$'},'display':TEXT,'panel':TEXT,
                'viewer_operation':{'type':'string','enum':['snapshot','front','back','top','side','iso','fit','zoom_in','zoom_out','dimensions','wireframe','technical']},
                'ref':{'oneOf':[{'type':'object','required':list(keys),'additionalProperties':False,
                    'properties':{k:TEXT for k in keys}} for keys in [('file',),('project','task_id','path')]]}}}}


def invoke(broker, request):
    if not isinstance(request,dict):
        raise ValueError('Expected an ARGOS tool request')
    args=request.get('arguments')
    if set(request)!={'tool','arguments'} or request['tool']!='argos' or not isinstance(args,dict):
        raise ValueError('Invalid companion request')
    action=args.get('action')
    if not isinstance(action,str) or action not in ACTIONS:
        raise ValueError('Unsupported companion action')
    required, optional=ACTIONS[action]
    if not required<=args.keys() or args.keys()-required-optional-{'action'}:
        raise ValueError('Invalid fields for companion action')
    for key,value in args.items():
        if key!='ref' and (not isinstance(value,str) or not 0<len(value)<=2048):
            raise ValueError('Invalid text field for companion action')
    if action in {'desktop_discover','move_window','focus_window'}:
        fields={'action':{'desktop_discover':'discover','focus_window':'focus'}.get(action,action)}
        if 'candidate' in args:fields['candidate']=args['candidate']
        if 'output' in args:fields['display']=args['output']
        return broker.request({'tool':'desktop','arguments':fields},companion_client=True)
    if action=='present':
        ref=args['ref']
        path=ref.get('file',ref.get('path')) if isinstance(ref,dict) else None
        if not isinstance(path,str) or PurePath(path).suffix.lower() not in {'.stl','.step','.stp','.glb'}:
            raise ValueError('Choose an STL, STEP or GLB design')
    if action=='find_artifact':
        return broker.request({'tool':'projects','arguments':{**args,'action':'artifact_find','kind':'model'}},companion_client=True)
    with broker.condition:
        windows=[{k:w[k] for k in ('id','kind','title','surface','pinned','minimized','artifact','artifact_hash','viewer_state') if k in w} for w in broker.windows]
        fence={'epoch':broker.epoch,'panels':dict(broker.panel_versions),'scopes':dict(getattr(broker,'scope_versions',{}))}
        visual=broker.visual or {}
        observed={'connected':bool(broker.connected_at and time.monotonic()-broker.connected_at<45),'windows':windows,'displays':visual.get('displays',[]),'surfaces':visual.get('surfaces',[]),'main':visual.get('main')}
        token=hashlib.sha256(json.dumps([broker.ui_instance,fence,observed],sort_keys=True).encode()).hexdigest()
        if action=='inspect':
            return {**observed,'observation':token}
        if not observed['connected'] or args['observation']!=token:
            raise ValueError('Workspace changed or disconnected. Inspect its current state.')
    operation='panel_move' if action=='move_panel' else action
    command={k:v for k,v in args.items() if k not in {'action','observation'}}
    if action=='viewer' and args['viewer_operation'] not in TOOL['inputSchema']['properties']['viewer_operation']['enum']:
        raise ValueError('Unsupported companion viewer operation')
    return broker.request({'tool':'workspace','arguments':{'action':'visual','operation':operation,**command}},presentation_fence=fence,companion_client=True)
