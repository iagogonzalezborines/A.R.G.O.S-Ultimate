"""Read-only QA entry point. Run with pinned Blender, never system Python."""
import argparse
import hashlib
import importlib.util
import json
from pathlib import Path
import sys


def check(scene,objects,profile,tool_root=None):
    import bpy
    scene=Path(scene)
    if scene.is_symlink() or not scene.is_file() or scene.suffix.lower()!='.blend':raise ValueError('Use a real scene file')
    if not objects or len(objects)>40 or len(set(objects))!=len(objects):raise ValueError('Select one asset, with explicit unique object names')
    before=hashlib.sha256(scene.read_bytes()).hexdigest()
    bpy.ops.wm.open_mainfile(filepath=str(scene.resolve()))
    if any(n not in bpy.data.objects or bpy.data.objects[n].type!='MESH' for n in objects):raise ValueError('Selected asset meshes are missing')
    root=Path(tool_root) if tool_root else Path(__file__).resolve().parents[1]/'tools/specialized'
    helper=root/'blender-skills/skills/blender-asset-qa/scripts/qa_check.py'
    spec=importlib.util.spec_from_file_location('argos_pinned_blender_qa',helper)
    qa=importlib.util.module_from_spec(spec);spec.loader.exec_module(qa)
    value=qa.run(objects=objects,profile=profile,uv=False)
    after=hashlib.sha256(scene.read_bytes()).hexdigest()
    return {'ok':True,'passed':value.get('pass') is True and before==after,'scene_sha256':after,'scene_unchanged':before==after,
            'profile':profile,'objects':value.get('objects',{}),'errors':value.get('errors',[]),'warnings':value.get('warnings',[]),
            'scope':'Pinned asset QA, not a task completion or mechanical certification'}


def main():
    args=sys.argv[sys.argv.index('--')+1:] if '--' in sys.argv else sys.argv[1:]
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--scene',required=True);parser.add_argument('--objects',nargs='+',required=True);parser.add_argument('--profile',choices=['render','print'],default='render')
    values=parser.parse_args(args)
    try:result=check(values.scene,values.objects,values.profile)
    except Exception as error:result={'ok':False,'passed':False,'error_type':type(error).__name__,'error':str(error)[:240]}
    print('ARGOS_BLENDER_QA: '+json.dumps(result),flush=True)
    if not result['passed']:raise SystemExit(1)


if __name__=='__main__':main()
