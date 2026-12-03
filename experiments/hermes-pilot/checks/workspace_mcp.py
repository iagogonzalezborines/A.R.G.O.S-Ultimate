"""MCP stdio capability adapter. Reasoning/tool ownership stays in native Hermes/Codex."""
import json
from pathlib import Path
import socket
import sys
from receipts import compact

from tool_registry import registered

companion=sys.argv[1:]==['--companion']
if companion:from companion import TOOL
endpoint=str(Path(__file__).resolve().parents[1]/'private/companion.sock') if companion else '/run/argos-workspace.sock'
enabled_tools=set()
for line in sys.stdin:
 request=None
 try:
  request=json.loads(line);ident=request.get('id');method=request.get('method');params=request.get('params',{})
  if ident is None:continue
  if method=='initialize':result={'protocolVersion':params.get('protocolVersion','2024-11-05'),'capabilities':{'tools':{'listChanged':False}},'serverInfo':{'name':'argos' if companion else 'argos-workspace','version':'1.0.0'},'instructions':'Use these tools for ARGOS workspace and authorized files; do not use the shell to bypass them.'}
  elif method=='ping':result={}
  elif method=='tools/list':
   def available(tool,arguments):
    try:
     with socket.socket(socket.AF_UNIX) as connection:
      connection.settimeout(2);connection.connect(endpoint)
      connection.sendall((json.dumps({'tool':tool,'arguments':arguments})+'\n').encode())
      return json.loads(connection.makefile('rb').readline(4096)).get('result',{})
    except (OSError,ValueError):return {}
   selected=[TOOL] if companion else registered(available('projects',{'action':'availability'}),available('adaptive',{'operation':'availability'}),available('desktop',{'action':'availability'}))
   enabled_tools={t['name'] for t in selected}
   result={'tools':selected}
  elif method=='tools/call':
   if params.get('name') not in enabled_tools:raise ValueError('Unknown tool')
   if not isinstance(params.get('arguments',{}),dict):raise ValueError('Invalid tool arguments')
   with socket.socket(socket.AF_UNIX) as s:
    s.settimeout(60 if params['name'] in {'projects','adaptive'} else 65 if params['name']=='media' else 35 if params['name'] in {'workspace','argos'} else 12);s.connect(endpoint);s.sendall((json.dumps({'tool':params['name'],'arguments':params.get('arguments',{})})+'\n').encode());data=s.makefile('rb').readline(2097153)
   response=json.loads(data)
   value=response.get('result') if response['ok'] else {'error':response.get('error')};image=value.pop('data_url',None) if isinstance(value,dict) else None
   value=compact(params['name'],params.get('arguments',{}),value)
   content=[{'type':'text','text':json.dumps(value,ensure_ascii=False)}]
   if image:
    header,data=image.split(',',1);content.append({'type':'image','mimeType':header[5:].split(';')[0],'data':data})
   result={'content':content,'isError':not response['ok'] or isinstance(value,dict) and value.get('ok') is False}
  elif method in {'resources/list','resources/templates/list'}:result={'resources' if method=='resources/list' else 'resourceTemplates':[]}
  else:
   print(json.dumps({'jsonrpc':'2.0','id':ident,'error':{'code':-32601,'message':'Unsupported method'}}),flush=True);continue
  print(json.dumps({'jsonrpc':'2.0','id':ident,'result':result},ensure_ascii=False),flush=True)
 except OSError as e:
  if companion and isinstance(request,dict) and request.get('method')=='tools/call':
   print(json.dumps({'jsonrpc':'2.0','id':request['id'],'result':{'isError':True,'content':[{'type':'text','text':'ARGOS did not acknowledge this request. Check whether ARGOS is open and inspect before retrying an action.'}]}}),flush=True)
  elif isinstance(request,dict) and 'id' in request:print(json.dumps({'jsonrpc':'2.0','id':request['id'],'error':{'code':-32603,'message':str(e)[:200]}}),flush=True)
 except Exception as e:
  if isinstance(request,dict) and 'id' in request:print(json.dumps({'jsonrpc':'2.0','id':request['id'],'error':{'code':-32603,'message':str(e)[:200]}}),flush=True)
