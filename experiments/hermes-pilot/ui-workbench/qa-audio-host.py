"""QA-only routing of the production audio pipeline to isolated PipeWire null nodes.

No physical microphone, speakers, default-device changes or PCM persistence.
The controller owns node creation/removal; this helper cannot select a host device.
"""
import asyncio
import json
import os
from pathlib import Path
import runpy
import subprocess
import sys

U=Path(__file__).resolve().parent
if not str(U).startswith('/tmp/argos-desktop-qa/'):
    raise SystemExit('This harness requires the disposable QA installation')
input_node=os.environ['ARGOS_QA_INPUT'];output_node=os.environ['ARGOS_QA_OUTPUT']
if not input_node.startswith('argos-living-qa-') or not output_node.startswith('argos-living-qa-'):
    raise SystemExit('Only QA null devices are allowed')
nodes=json.loads(subprocess.check_output(['pactl','-f','json','list','sinks']))
for name in [input_node,output_node]:
    if not any(n['name']==name and n['driver']=='PipeWire' and n.get('properties',{}).get('factory.name')=='support.null-audio-sink' for n in nodes):
        raise SystemExit('Expected a private abstract PipeWire sink')
sys.path[:0]=[str(U),str(U.parent)]
from runtime import conversation
native_spawn=asyncio.create_subprocess_exec
async def private_audio_spawn(*args,**kwargs):
    if args and args[0] in {'pw-record','pw-play'}:
        required=input_node if args[0]=='pw-record' else output_node
        if '--target' not in args or args[args.index('--target')+1]!=required:
            raise RuntimeError('QA audio cannot select another device')
        props='{ node.dont-fallback=true'+(' stream.capture.sink=true node.name=argos-living-qa-recorder' if args[0]=='pw-record' else '')+' }'
        args=(args[0],'--properties',props,*args[1:])
    return await native_spawn(*args,**kwargs)
asyncio.create_subprocess_exec=private_audio_spawn
class NullRoute:
    active=True;source=input_node;sink=output_node
    async def start(self,*_):self.active=True
    async def stop(self):pass
class AudioQA(conversation.Conversation):
    def __init__(self,*args,**kwargs):
        super().__init__(*args,**kwargs);self.echo=NullRoute();self.mute=False;self.status['output_muted']=False;self.status['playback_simulated']=False
    async def listen(self,enabled):
        previous=self.no_capture;self.no_capture=False
        try:return await super().listen(enabled)
        finally:self.no_capture=previous
    async def prepare_audio(self,*args,**kwargs):
        await super().prepare_audio(*args,**kwargs)
        if self.status.get('recognition_ready') and not self.record:await self.listen(True)
conversation.MICROPHONE=input_node+'.monitor'
conversation.Conversation=AudioQA
sys.argv=[str(U/'server.py'),*sys.argv[1:]]
runpy.run_path(str(U/'server.py'),run_name='__main__')
