"""Small declarative guidance and a conservative non-execution ceiling.

This is not a seven-way keyword router. Unknown/compound meaning stays with
General. Matches can only REMOVE effects, never authorize one. Policy remains
authoritative for every request, including explicit execution.
"""
import json
from pathlib import Path
import re
import unicodedata

def protocol():return json.loads(Path(__file__).with_name('decision_protocol.json').read_text())

def guidance():
 p=protocol()
 return '\n'.join(['ARGOS Decision Protocol v'+str(p['version']),p['authority'],
  p.get('interaction',''),
  'Discussion, investigation and planning do not authorize implementation. A conversational yes inherits the proposed mode, never upgrades investigation to execution.',
  *[key+': '+value for key,value in p['modes'].items()],
  *[r['id']+' '+r['intent']+': '+r['behavior'] for r in p['categories']],
  'Use only currently advertised tools. Metadata inspection: development.protocol; specialist availability: projects.catalog. No inventory tour, unrelated project lookup, extra classifier or persona call.'])

def non_execution(text,previous=False):
 text=unicodedata.normalize('NFKD',text).encode('ascii','ignore').decode().lower().strip()
 text=re.sub(r'^(?:argos[, :]+|please[, ]+|por favor[, ]+)','',text).strip()
 if previous and re.fullmatch(r'(?:yes|si|okay|ok|vale|de acuerdo|go ahead|adelante)[.! ]*',text):return True
 # Mixed read/execute clauses require General's semantic judgment. Removing
 # this ceiling supplies no grant; normal operation policy still applies.
 if re.search(r'\b(?:then|but|and|y|luego|pero)\s+(?:please\s+)?(?:implement|build|execute|implementa|construye|ejecuta)\b',text):return False
 # Anchored whole conversational constructions; a word inside an imperative
 # (e.g. create a document about "we should...") never activates this ceiling.
 patterns=(
  r'(?:i think |i believe |creo que |pienso que )?(?:we should|we could|deberiamos|podriamos)\b',
  r'(?:what do you think|would it make sense|how could (?:we|you)|que (?:opinas|te parece)|tendria sentido|como podriamos)\b',
  r'(?:could you|can you|podrias|puedes) (?:learn|aprender)\b',
  r'(?:find out|investigate|research|investiga|averigua)\b',
  r'(?:find|busca|encuentra) (?:the best way|a way|la mejor (?:forma|manera)|como)\b',
  r'(?:prepare|write|draft|make|prepara|redacta|haz) (?:an? |un )?(?:implementation plan|plan de implementacion|plan (?:for|para))\b',
  r'(?:do not|don\x27t|never|no) (?:implement|execute|start|modify|change|implementes|ejecutes|inicies|modifiques|cambies)\b',
  r'(?:if |si |suppose |imagine |imagina |hypothetically\b)')
 return any(re.match(pattern,text) for pattern in patterns)

def allows_exploration(tool,args):
 """Read/presentation only; no proposal or retained project/task mutations."""
 action=args.get('action',args.get('operation'))
 if tool=='projects':return action in {'availability','catalog','list','activity','resolve','context','tasks','task','artifact_find','map','open_map'}
 if tool=='development':return action in {'status','show','protocol'}
 if tool=='adaptive':return action in {'availability','catalog','status','graph'}
 if tool=='files':return action in {'list','search','read','preview','open'}
 if tool=='storage':return action in {'inspect','show'}
 if tool=='apps':return action in {'list','install_status'}
 if tool=='media':return action=='status'
 if tool=='notes':return action in {'list','read','show','recall','vault_read','vault_show'}
 if tool=='desktop':return action in {'availability','discover','inspect','applications','artifacts','observe'}
 if tool=='workspace':
  if action=='terminal':return args.get('terminal_action') in {'list','run','status'}
  return action in {'inspect','read','research_sources','research_result','open','focus','workspace_observe','camera_observe'} or action=='visual' and args.get('operation') in {'inspect','present'}
 return False

def inspection(tools,specialists=()):
 try:from .tool_registry import capability_map
 except ImportError:from tool_registry import capability_map
 p=protocol()
 return {**p,'capabilities':capability_map(tools),
  'specialists':[{k:r[k] for k in ('id','purpose','status','available','outputs','permissions') if k in r} for r in specialists],
  'boundary':'Projection of registered operations and native catalogue; no grants or execution.'}

def archify_candidate(snapshot,output='decision-map.html'):
 """Optional inspection artifact. Never read back as runtime instructions."""
 nodes=[];edges=[];lanes=[]
 for row in snapshot['categories']:
  ident=row['id'];lane='intent_'+ident;lanes.append({'id':lane,'label':ident})
  names=[c['name'] for c in snapshot['capabilities'] if ident in c.get('intents',[])]
  nodes.extend([
   {'id':lane,'lane':lane,'col':0,'type':'backend','label':row['intent'],'sublabel':row['reasoning']},
   {'id':lane+'_tools','lane':lane,'col':1,'type':'messagebus','label':str(len(names))+' registered tools' if names else 'General conversation','sublabel':', '.join(names) if names else 'No tools required'},
   {'id':lane+'_proof','lane':lane,'col':2,'type':'security','label':'Scope and evidence','sublabel':'No automatic grants'}])
  edges.extend([{'id':lane+'_select','from':lane,'to':lane+'_tools'},
                {'id':lane+'_verify','from':lane+'_tools','to':lane+'_proof'}])
 for node in nodes:node['width']=max(200,len(node['label'])*8+24,len(node.get('sublabel',''))*5+24)
 return {'schema_version':2,'diagram_type':'workflow',
  'meta':{'title':'ARGOS Decision Protocol v'+str(snapshot['version']),'output':output,'quality_profile':'showcase','animation':'none'},
  'lanes':lanes,'nodes':nodes,'edges':edges,
  'cards':[{'dot':'cyan','title':'Inspection, not execution','items':['Derived from the registered MCP surface and native specialist catalogue.','Discussion, investigation and planning never grant implementation permission.','Simple complete commands use the Broker directly; ambiguity stays with General.','The diagram is never loaded into ordinary turns.']},
           *[{'dot':'cyan','title':r['id']+' · Context and verification','items':[r['context'],r['verification']]} for r in snapshot['categories']]]}

if __name__=='__main__':
 import argparse
 parser=argparse.ArgumentParser(description='Generate optional Archify input from a development.protocol snapshot')
 parser.add_argument('snapshot',type=Path);parser.add_argument('candidate',type=Path);parser.add_argument('--html',default='decision-map.html')
 args=parser.parse_args();args.candidate.write_text(json.dumps(archify_candidate(json.loads(args.snapshot.read_text()),args.html),indent=2))
