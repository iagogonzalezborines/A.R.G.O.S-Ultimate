"""Exercise the actual desktop presentation owner with disposable panel storage."""
import hashlib
import importlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import types
import unittest
from unittest.mock import patch

P=Path(__file__).resolve().parents[1]/'experiments/hermes-pilot'
sys.path.insert(0,str(P));pkg=types.ModuleType('text_edit_test');pkg.__path__=[str(P/'ui-workbench/runtime')];sys.modules[pkg.__name__]=pkg
b=importlib.import_module(pkg.__name__+'.workspace_broker')

class TextEditTests(unittest.TestCase):
 def test_real_mcp_inventory_advertises_guarded_text_operations(self):
  result=subprocess.run([sys.executable,str(P/'checks/workspace_mcp.py')],input=json.dumps({'jsonrpc':'2.0','id':1,'method':'tools/list','params':{}})+'\n',capture_output=True,text=True,timeout=12)
  self.assertEqual(result.returncode,0,result.stderr)
  tool=next(t for t in json.loads(result.stdout)['result']['tools'] if t['name']=='workspace')
  schema=tool['inputSchema'];self.assertTrue({'read','edit'}<=set(schema['properties']['action']['enum']))
  self.assertIn('expected_revision',schema['properties']);self.assertEqual(schema['properties']['edits']['maxItems'],8)
  self.assertFalse(schema['additionalProperties'])
 def test_broker_exposes_selective_read_and_guarded_edit_and_preserves_prior_reports(self):
  with tempfile.TemporaryDirectory() as folder,patch.object(b,'ROOT',Path(folder)/'ui-workbench'):
   root=Path(folder);(root/'workspaces').mkdir()
   broker=b.WorkspaceBroker(lambda e:None,lambda value:value,files=b.Files({'Fixture':root}),socket_path=root/'broker.sock')
   self.addCleanup(broker.close);broker.windows=[{'id':'plan','kind':'summary','title':'Plan'}];calls=[]
   def intent(value,**kwargs):calls.append(value);return {'ok':True,'result':{'ok':True,'revision':'a'*64,'text':'The current plan'}}
   broker.intent=intent
   self.assertEqual(broker.request({'tool':'workspace','arguments':{'action':'read','id':'plan'}})['text'],'The current plan')
   broker.request({'tool':'workspace','arguments':{'action':'edit','id':'plan','expected_revision':'a'*64,'edits':[{'old_text':'current','new_text':'revised'}]}})
   self.assertEqual(calls[-1]['type'],'workspace.text')
   before=len(calls)
   for args in [{'action':'edit','id':'plan','edits':[]},{'action':'read','id':'plan','display':'guessed'},{'action':'edit','id':'absent','expected_revision':'a'*64,'edits':[{'old_text':'a','new_text':'b'}]}]:
    with self.assertRaises(ValueError):broker.request({'tool':'workspace','arguments':args})
   self.assertEqual(len(calls),before)
   broker.begin_turn('one');broker.research({'action':'research_result','title':'Plan','text':'The original report','speech':'A plan.'});first=calls[-1]['id']
   broker.begin_turn('two');broker.research({'action':'research_result','title':'Clarification','text':'A separate report','speech':'A clarification.'});second=calls[-1]['id']
   self.assertNotEqual(first,second)
   broker.research({'action':'research_result','title':'Clarification','text':'A separate report','speech':'A clarification.'});self.assertEqual(calls[-1]['id'],second)
 @unittest.skipUnless(shutil.which('node'),'Node required')
 def test_exact_edits_preserve_document_geometry_and_survive_renderer_and_restart(self):
  with tempfile.TemporaryDirectory() as folder:
   script=r"""
const assert=require('node:assert/strict'),fs=require('fs'),{Panels}=require(MODULE);
const sent=[],acks=[],win={on:()=>{},isDestroyed:()=>false,isVisible:()=>true,isMinimized:()=>false,getContentBounds:()=>({width:1600,height:1000}),webContents:{on:()=>{},send:(...x)=>sent.push(x),mainFrame:{url:'http://127.0.0.1:3100/'}}};
const p=new Panels({main:win,root:ROOT,origin:'http://127.0.0.1:3100',request:async (url,x)=>acks.push(x)});p.surfaces={snapshot:()=>({})};p.clients.get('main').ready=true;
const original='Project plan\n1. Search existing files.\n2. Keep the model library read-only.\n3. Save tags.';
p.records.set('plan',{id:'plan',kind:'summary',title:'Plan',surface:'main',x:220,y:40,width:720,height:640,pinned:true,spec:{kind:'summary',title:'Plan',text:original}});p.save();
const read=p.text({action:'read',id:'plan'}),edits=[{old_text:'Save tags.',new_text:'Save tags and notes.'}],intent={type:'workspace.text',action:'edit',id:'plan',expected_revision:read.revision,edits};
p.route({request_id:'edit-1',intent});const revised=p.records.get('plan');assert.ok(revised.spec.text.includes('Save tags and notes.'));assert.ok(revised.spec.text.includes('read-only'));for(const k of ['x','y','width','height','pinned'])assert.equal(revised[k],{x:220,y:40,width:720,height:640,pinned:true}[k]);
assert.equal(p.text(intent).duplicate,true);assert.equal(p.global()[0].last_text_edit,undefined);
assert.throws(()=>p.text({...intent,edits:[{old_text:'Search',new_text:'Browse'}]}),/changed/);
const now=p.text({action:'read',id:'plan'});for(const bad of [[{old_text:now.text,new_text:'My conversational answer'}],[{old_text:'missing',new_text:'x'}],[{old_text:'Save tags',new_text:'x'},{old_text:'tags and notes',new_text:'y'}]])assert.throws(()=>p.text({...intent,expected_revision:now.revision,edits:bad}));
p.route({request_id:'old-overwrite',intent:{type:'window.open',id:'plan',kind:'summary',text:'I agree, sir.'}});assert.equal(p.records.get('plan').spec.text,now.text);assert.match(acks.at(-1).error,/preserved/);
const frame={sender:win.webContents,senderFrame:win.webContents.mainFrame};
(async()=>{
 const stale=await p.receive(frame,{revision:0,panels:[{...revised,spec:{...revised.spec,text:original}}]});assert.equal(stale.stale,true);assert.equal(p.records.get('plan').spec.text,now.text);
 await p.receive(frame,{revision:p.revision,panels:[revised],ack:'edit-1'});assert.equal(acks.find(x=>x.ack==='edit-1').result.revision,now.revision);
 const restored=new Panels({main:win,root:ROOT,origin:'http://127.0.0.1:3100',request:async()=>{}});assert.equal(restored.text({action:'read',id:'plan'}).text,now.text);assert.equal(restored.text(intent).duplicate,true);
 // Disk failure is not an accepted mutation.
 restored.save=()=>{throw Error('disk unavailable')};assert.throws(()=>restored.text({...intent,expected_revision:now.revision,edits:[{old_text:'Search',new_text:'Browse'}]}),/disk/);assert.equal(restored.text({action:'read',id:'plan'}).text,now.text);
})().catch(e=>{console.error(e);process.exitCode=1});
""".replace('MODULE',json.dumps(str(P/'ui-workbench/desktop/panels.cjs'))).replace('ROOT',json.dumps(folder))
   result=subprocess.run([shutil.which('node'),'-e',script],capture_output=True,text=True,timeout=10)
   self.assertEqual(result.returncode,0,result.stderr)

if __name__=='__main__':unittest.main()
