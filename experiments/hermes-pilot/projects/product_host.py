"""Standalone verified-app hosting. No agent, model, native task scheduler or credentials in the app."""
from pathlib import Path
import http.client
import hmac
from http.cookies import SimpleCookie, CookieError
import secrets
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
import json
import os
import resource
import signal
import socket
import socketserver
import subprocess
import sys
import threading
import time
import urllib.parse

P=Path(__file__).resolve().parents[1];sys.path[:0]=[str(P/'ui-workbench'),str(P)]
from runtime.twitch_service import Twitch
from projects.product_capture import Capture

class UnixHTTP(http.client.HTTPConnection):
 def __init__(self,path):super().__init__('localhost',timeout=160);self.path=path
 def connect(self):self.sock=socket.socket(socket.AF_UNIX);self.sock.settimeout(self.timeout);self.sock.connect(str(self.path))

def main():
 config=json.loads(Path(sys.argv[1]).read_text());lease=Path(config['lease']);data=Path(config['data']);source=Path(config['source']);project=config['project']
 sockets=lease/'sockets';sockets.mkdir(mode=0o700,exist_ok=True);backend_socket=sockets/'http.sock';service_socket=lease/'services.sock';service_socket.unlink(missing_ok=True)
 twitch=Twitch()
 def allowed_clip(url):
  value=twitch.request(project,{'integration_action':'clip','clip_id':url.rsplit('/',1)[-1]})
  return any(row.get('broadcaster_id') in config.get('capture_broadcasters',[]) for row in value.get('clips',[]))
 capture=Capture(data,sources=config.get('capture_sources',[]),tool=Path.home()/'.local/share/argos-products/tools/streamlink-env/bin/streamlink',authorize_clip=allowed_clip)
 transcription_slot=threading.BoundedSemaphore(1)
 def transcribe(payload):
  if 'transcribe' not in config.get('services',[]):raise PermissionError('Media transcription is not granted for this application')
  if not isinstance(payload,dict) or set(payload)!={'source'}:raise ValueError('Use one imported media source')
  relative=Path(payload['source'])
  if str(relative).startswith('/data/inputs/'):relative=relative.relative_to('/data/inputs')
  if relative.is_absolute() or len(relative.parts)!=1 or relative.name.startswith('.'):raise ValueError('Select one imported input file')
  inputs=data/'inputs';file=inputs/relative
  if file.is_symlink() or not file.is_file() or file.stat().st_size>100*1024**2:raise ValueError('Invalid bounded input file')
  if not transcription_slot.acquire(blocking=False):raise RuntimeError('Media transcription is occupied')
  try:
   model=(P/'models/stt/turbo').resolve();env=(Path(json.loads((P/'installation.json').read_text()).get('stt_python',str(Path.home()/'.local/share/argos/voice-env/bin/python')))).parent.parent.resolve()
   if not (model/'model.bin').is_file() or not (env/'bin/python').exists():raise RuntimeError('The existing local speech model is unavailable')
   args=['/usr/bin/bwrap','--die-with-parent','--new-session','--unshare-all']
   for name in ['/usr','/bin','/lib','/lib64']:
    if Path(name).exists():args+=['--ro-bind',name,name]
   interpreter=(env/'bin/python').resolve()
   interpreter_root=interpreter.parent.parent
   if not interpreter.is_relative_to('/usr'):args+=['--ro-bind',str(interpreter_root),str(interpreter_root)]
   linked=os.readlink(env/'bin/python') if (env/'bin/python').is_symlink() else ''
   if linked.startswith('/') and str(Path(linked).parent.parent)!=str(interpreter_root):args+=['--ro-bind',str(interpreter_root),str(Path(linked).parent.parent)]
   args+=['--proc','/proc','--dev','/dev','--tmpfs','/tmp','--ro-bind',str(env),str(env),'--ro-bind',str(model),'/model','--ro-bind',str(file),'/input','--ro-bind',str(P/'projects/product_transcription.py'),'/worker.py','--clearenv','--setenv','HOME','/tmp','--setenv','PATH','/usr/bin:/bin','--setenv','LANG','C.UTF-8','--setenv','OPENBLAS_NUM_THREADS','2','--setenv','OMP_NUM_THREADS','2','--',str(env/'bin/python'),'-B','/worker.py','/input','/model']
   with __import__('tempfile').TemporaryFile() as out:
    def limits():
     os.nice(10);resource.setrlimit(resource.RLIMIT_CPU,(180,180));resource.setrlimit(resource.RLIMIT_AS,(4*1024**3,4*1024**3));resource.setrlimit(resource.RLIMIT_FSIZE,(2*1024**2,2*1024**2));resource.setrlimit(resource.RLIMIT_CORE,(0,0))
    process=subprocess.Popen(args,stdout=out,stderr=out,start_new_session=True,env={'PATH':'/usr/bin:/bin','LANG':'C.UTF-8'},preexec_fn=limits)
    try:code=process.wait(timeout=180)
    except subprocess.TimeoutExpired:os.killpg(process.pid,signal.SIGKILL);process.wait();raise RuntimeError('Local media transcription exceeded its time limit') from None
    if code:raise RuntimeError('Local media transcription failed; source and model need inspection')
    out.seek(0);raw=out.read(1048577)
    if len(raw)>1048576:raise ValueError('Transcription result exceeds its bound')
    return json.loads(raw)
  finally:transcription_slot.release()
 def service(path):
  parsed=urllib.parse.urlsplit(path)
  if parsed.path not in {'/twitch','/_argos/twitch'}:raise ValueError('Unknown project service')
  rows=urllib.parse.parse_qs(parsed.query,strict_parsing=True)
  if any(len(v)!=1 for v in rows.values()):raise ValueError('Repeated service fields')
  args={k:v[0] for k,v in rows.items()}
  for name in ('limit','days'):
   if name in args:args[name]=int(args[name])
  return twitch.request(project,args)
 class Services(BaseHTTPRequestHandler):
  def do_POST(self):
   try:
    if self.path not in {'/transcribe','/capture'}:raise ValueError('Unknown media service')
    length=int(self.headers.get('Content-Length','0'))
    if not 0<length<=4096 or self.headers.get('Transfer-Encoding'):raise ValueError('Invalid media service request')
    payload=json.loads(self.rfile.read(length))
    if self.path=='/capture' and 'capture' not in config.get('services',[]):raise PermissionError('Public capture is not granted')
    value=capture.run(payload) if self.path=='/capture' else transcribe(payload);body=json.dumps(value).encode();self.send_response(200)
   except Exception as error:body=json.dumps({'ok':False,'error':type(error).__name__,'message':str(error)[:160]}).encode();self.send_response(400)
   self.send_header('Content-Type','application/json');self.send_header('Content-Length',str(len(body)));self.end_headers();self.wfile.write(body)
  def do_GET(self):
   try:value=service(self.path);body=json.dumps(value).encode();self.send_response(200)
   except Exception as e:body=json.dumps({'ok':False,'error':type(e).__name__,'message':str(e)[:160]}).encode();self.send_response(400)
   self.send_header('Content-Type','application/json');self.send_header('Content-Length',str(len(body)));self.end_headers();self.wfile.write(body)
  def log_message(self,*a):pass
 class UnixServer(socketserver.ThreadingMixIn,socketserver.UnixStreamServer):daemon_threads=True
 services=UnixServer(str(service_socket),Services);os.chmod(service_socket,0o600);threading.Thread(target=services.serve_forever,daemon=True).start()
 backend_socket.unlink(missing_ok=True)
 argv=['/usr/bin/bwrap','--die-with-parent','--new-session','--unshare-all']
 for name in ['/usr','/bin','/lib','/lib64']:
  if Path(name).exists():argv+=['--ro-bind',name,name]
 argv+=['--proc','/proc','--dev','/dev','--tmpfs','/tmp','--dir','/run','--ro-bind',str(source),'/app','--bind',str(data),'/data','--bind',str(sockets),'/run/clip-host','--ro-bind',str(service_socket),'/run/argos-services.sock','--clearenv','--setenv','HOME','/tmp','--setenv','PATH','/usr/bin:/bin','--setenv','LANG','C.UTF-8','--setenv','ARGOS_CLIP_DATA','/data','--setenv','ARGOS_CLIP_INPUT_ROOTS','/data/inputs','--chdir','/app','--','/usr/bin/python','-B','/app/'+config['entrypoint'],'--unix-socket','/run/clip-host/http.sock']
 def app_limits():
  os.nice(5)
  resource.setrlimit(resource.RLIMIT_CORE,(0,0))
  resource.setrlimit(resource.RLIMIT_NOFILE,(256,256))
  resource.setrlimit(resource.RLIMIT_FSIZE,(256*1024**2,256*1024**2))
 child=subprocess.Popen(argv,env={'PATH':'/usr/bin:/bin','LANG':'C.UTF-8'},stdin=subprocess.DEVNULL,preexec_fn=app_limits)
 deadline=time.monotonic()+8
 while not backend_socket.exists():
  if child.poll() is not None:raise RuntimeError('Application backend exited')
  if time.monotonic()>deadline:child.terminate();raise RuntimeError('Application did not create its declared HTTP socket')
  time.sleep(.05)
 class Proxy(BaseHTTPRequestHandler):
  def run_request(self):
   host='127.0.0.1:'+str(self.server.server_port)
   if self.headers.get('Host')!=host or self.headers.get('Origin') not in (None,'http://'+host) or self.headers.get('Sec-Fetch-Site')=='cross-site':self.send_error(403);return
   parsed=urllib.parse.urlsplit(self.path);params=urllib.parse.parse_qs(parsed.query)
   if self.command=='GET' and parsed.path=='/' and hmac.compare_digest(params.get('launch',[''])[0],browser_token):
    self.send_response(303);self.send_header('Set-Cookie',cookie_name+'='+browser_token+'; HttpOnly; SameSite=Strict; Path=/');self.send_header('Location','/');self.send_header('Content-Length','0');self.end_headers();return
   try:cookie=SimpleCookie(self.headers.get('Cookie',''));authenticated=hmac.compare_digest(cookie[cookie_name].value,browser_token)
   except (KeyError,ValueError,CookieError):authenticated=False
   if not authenticated:self.send_error(401);return
   if self.command not in {'GET','HEAD','POST','OPTIONS'}:self.send_error(405);return
   sent=False
   try:
    if parsed.path=='/_argos/transcribe':
     if self.command!='POST':self.send_error(405);return
     size=int(self.headers.get('Content-Length','0'))
     if not 0<size<=4096 or self.headers.get('Transfer-Encoding'):self.send_error(413);return
     raw=json.dumps(transcribe(json.loads(self.rfile.read(size)))).encode();self.send_response(200);self.send_header('Content-Type','application/json');self.send_header('Content-Length',str(len(raw)));self.end_headers();self.wfile.write(raw);return
    if parsed.path=='/_argos/twitch':
     if self.command!='GET':self.send_error(405);return
     raw=json.dumps(service(self.path)).encode();self.send_response(200);self.send_header('Content-Type','application/json');self.send_header('Content-Length',str(len(raw)));self.end_headers();self.wfile.write(raw);return
    length=int(self.headers.get('Content-Length','0'))
    if not 0<=length<=100*1024*1024 or self.headers.get('Transfer-Encoding'):self.send_error(413);return
    # Forward bodies with a bounded buffer; no ARGOS token or cookies cross.
    conn=UnixHTTP(backend_socket);headers={k:v for k,v in self.headers.items() if k.lower() in {'content-type','range','content-length'}}
    conn.putrequest(self.command,self.path);conn.putheader('Host','localhost')
    for k,v in headers.items():conn.putheader(k,v)
    conn.endheaders()
    left=length
    while left:
     chunk=self.rfile.read(min(left,65536))
     if not chunk:raise ValueError('Truncated body')
     conn.send(chunk);left-=len(chunk)
    response=conn.getresponse();self.send_response(response.status);sent=True
    for k,v in response.getheaders():
     if k.lower() in {'content-type','content-length','content-range','accept-ranges','location'}:self.send_header(k,v)
    self.send_header('Content-Security-Policy',"default-src 'self'; script-src 'self' 'unsafe-inline'; connect-src 'self'; media-src 'self' blob:; style-src 'self' 'unsafe-inline'; object-src 'none'; frame-ancestors http://127.0.0.1:42720")
    self.send_header('X-Content-Type-Options','nosniff');self.end_headers()
    if self.command!='HEAD':
     while chunk:=response.read(65536):self.wfile.write(chunk)
    conn.close()
   except (BrokenPipeError,ConnectionResetError):pass
   except (ValueError,PermissionError,RuntimeError) as error:
    if not sent:self.send_error(403 if isinstance(error,PermissionError) else 400 if isinstance(error,ValueError) else 503,str(error)[:160])
    else:self.close_connection=True
   except Exception:
    if not sent:self.send_error(502,'Project application request failed')
    else:self.close_connection=True
  do_GET=do_HEAD=do_POST=do_OPTIONS=run_request
  def log_message(self,*a):pass
 browser_token=secrets.token_urlsafe(32);cookie_name='argos_product_'+project
 http=ThreadingHTTPServer(('127.0.0.1',0),Proxy);http.daemon_threads=True
 def backend_ended():
  child.wait();http.shutdown()
 threading.Thread(target=backend_ended,daemon=True).start()
 pid=os.getpid();identity=Path('/proc/self/stat').read_text().rsplit(') ',1)[1].split()[19]
 state={'project':project,'task_id':config['task_id'],'entrypoint':config['entrypoint'],'revision':config['revision'],'pid':pid,'process_identity':identity,'port':http.server_port,'url':'http://127.0.0.1:'+str(http.server_port)+'/','browser_url':'http://127.0.0.1:'+str(http.server_port)+'/?launch='+browser_token}
 temporary=lease/'instance.tmp';temporary.write_text(json.dumps(state));temporary.chmod(0o600);os.replace(temporary,lease/'instance.json')
 def stop(*a):threading.Thread(target=http.shutdown,daemon=True).start()
 signal.signal(signal.SIGTERM,stop);signal.signal(signal.SIGINT,stop)
 try:http.serve_forever(poll_interval=.2)
 finally:
  http.server_close();services.shutdown();services.server_close()
  if child.poll() is None:
   child.terminate()
   try:child.wait(timeout=4)
   except subprocess.TimeoutExpired:child.kill();child.wait()
  backend_socket.unlink(missing_ok=True);service_socket.unlink(missing_ok=True)

if __name__=='__main__':main()
