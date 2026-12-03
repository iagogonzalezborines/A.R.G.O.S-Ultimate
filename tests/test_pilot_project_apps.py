"""Actual disposable product host: no browser, audio, inference or user files."""
import hashlib, importlib, json, os, socket, sys, tempfile, time, types, unittest, urllib.request, urllib.error
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]/'experiments/hermes-pilot'
pkg=types.ModuleType('product_apps_tests');pkg.__path__=[str(ROOT/'ui-workbench/runtime')];sys.modules[pkg.__name__]=pkg
m=importlib.import_module(pkg.__name__+'.project_apps')
FIXTURE="""import argparse,json,os,socket,socketserver
from http.server import BaseHTTPRequestHandler
from pathlib import Path
p=argparse.ArgumentParser();p.add_argument('--unix-socket');a=p.parse_args()
class Handler(BaseHTTPRequestHandler):
 def do_GET(self):
  denied=False
  try:Path('/home/argos-test/.codex/auth.json').open('rb')
  except OSError:denied=True
  network=False
  try:s=socket.create_connection(('127.0.0.1',9),timeout=.1);s.close();network=True
  except OSError:pass
  if self.path=='/api/jobs':
   body=json.dumps([{'id':'a'*12,'status':'complete','stage':'complete','transcript':'not in model receipt','outputs':[{}]}]).encode();self.send_response(200);self.send_header('Content-Length',str(len(body)));self.end_headers();self.wfile.write(body);return
  body=json.dumps({'private_denied':denied,'host_network_connected':network,'saved':(Path('/data')/'saved').exists()}).encode();self.send_response(200);self.send_header('Content-Length',str(len(body)));self.end_headers();self.wfile.write(body)
 def do_POST(self):
  if self.path in ('/api/jobs','/api/batches'):
   payload=json.loads(self.rfile.read(int(self.headers.get('Content-Length','0'))));assert payload['authorization']['evidence_ref']=='fixture-user-grant'
   body=json.dumps({'id':'b'*12,'status':'queued'}).encode();self.send_response(202);self.send_header('Content-Length',str(len(body)));self.end_headers();self.wfile.write(body);return
  (Path('/data')/'saved').write_text('persisted');self.send_response(204);self.send_header('Content-Length','0');self.end_headers()
 def log_message(self,*a):pass
class Server(socketserver.ThreadingMixIn,socketserver.UnixStreamServer):daemon_threads=True
Server(a.unix_socket,Handler).serve_forever()
"""
class ProjectAppTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name)
  self.source=self.root/'project';self.source.mkdir()
  listener=socket.socket();listener.bind(('127.0.0.1',0));listener.listen(16);self.addCleanup(listener.close)
  with socket.create_connection(listener.getsockname(),timeout=1):pass
  self.fixture=FIXTURE.replace("('127.0.0.1',9)","('127.0.0.1',"+str(listener.getsockname()[1])+")").replace('/home/argos-test/.codex/auth.json',str(self.root/'private-canary'));(self.root/'private-canary').write_text('synthetic')
  (self.source/'app.py').write_text(self.fixture)
  self.private=self.root/'private';self.private.mkdir(mode=0o700)
  self.app=m.Applications(self.private,pilot=ROOT)
  self.manifest={'project':'p_fixture','task_id':'t_fixture','root':str(self.source),'entrypoint':'app.py','files':{'app.py':hashlib.sha256(self.fixture.encode()).hexdigest()},'revision':'1'*64}
  self.addCleanup(self.cleanup_host)
 def cleanup_host(self):
  try:self.app.stop('p_fixture')
  except (OSError,ValueError,PermissionError):pass
  deadline=time.monotonic()+3
  while self.app.status('p_fixture')['running'] and time.monotonic()<deadline:time.sleep(.03)
 def grant(self):
  p=self.private/'launch-grants.json';p.write_text(json.dumps({'projects':{'p_fixture':['app.py']}}));p.chmod(0o600)
 def test_grants_revision_and_symlinks_fail_closed(self):
  with self.assertRaises(PermissionError):self.app.start(self.manifest)
  self.grant();(self.source/'app.py').write_text('changed')
  with self.assertRaises(PermissionError):self.app.start(self.manifest)
  (self.source/'app.py').unlink();(self.source/'app.py').symlink_to('/etc/passwd')
  with self.assertRaises(PermissionError):self.app.start(self.manifest)
 def test_two_products_keep_separate_browser_cookies(self):
  self.grant();grant=self.private/'launch-grants.json';value=json.loads(grant.read_text());value['projects']['p_other']=['app.py'];grant.write_text(json.dumps(value));grant.chmod(0o600)
  self.addCleanup(self.app.stop,'p_other')
  self.app.start(self.manifest);self.app.start({**self.manifest,'project':'p_other'})
  import http.cookiejar
  opener=urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
  one=json.loads((self.private/'p_fixture/instance.json').read_text());two=json.loads((self.private/'p_other/instance.json').read_text())
  opener.open(one['browser_url']).read();opener.open(two['browser_url']).read()
  self.assertTrue(json.load(opener.open(one['url']))['private_denied']);self.assertTrue(json.load(opener.open(two['url']))['private_denied'])
 def test_actual_product_is_independent_scoped_and_recovers_data(self):
  self.grant();state=self.app.start(self.manifest);self.assertTrue(state['running']);self.assertNotIn('browser_url',state)
  lease=json.loads((self.private/'p_fixture/instance.json').read_text());url=state['url']
  with self.assertRaises(urllib.error.HTTPError) as denied:urllib.request.urlopen(url)
  self.assertEqual(denied.exception.code,401);denied.exception.close()
  import http.cookiejar
  opener=urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
  opener.open(lease['browser_url']).read();row=json.load(opener.open(url))
  self.assertTrue(row['private_denied']);self.assertFalse(row['host_network_connected']);self.assertFalse(row['saved'])
  with self.assertRaises(urllib.error.HTTPError) as cross:opener.open(urllib.request.Request(url,data=b'',headers={'Origin':'https://example.test'}))
  self.assertEqual(cross.exception.code,403);cross.exception.close()
  opener.open(urllib.request.Request(url,data=b'')).read();self.assertTrue(json.load(opener.open(url))['saved'])
  self.assertTrue(self.app.start(self.manifest)['reused']);self.assertEqual(self.app.status('p_fixture')['pid'],state['pid'])
  self.cleanup_host();state2=self.app.start(self.manifest);lease2=json.loads((self.private/'p_fixture/instance.json').read_text())
  opener2=urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()));opener2.open(lease2['browser_url']).read();self.assertTrue(json.load(opener2.open(state2['url']))['saved'])
  self.assertNotEqual(lease['browser_url'],lease2['browser_url'])
  with self.assertRaises(PermissionError):self.app.command('p_fixture','jobs',{})
  grant=self.private/'launch-grants.json';grant.write_text(json.dumps({'projects':{'p_fixture':{'entrypoints':['app.py'],'commands':['jobs','start_campaign','start_batch'],'media_authorization':{'status':'authorized','processing':True,'evidence_ref':'fixture-user-grant'}}}}));grant.chmod(0o600)
  value=self.app.command('p_fixture','jobs',{});self.assertEqual(value['jobs'][0]['output_count'],1);self.assertNotIn('transcript',json.dumps(value))
  request={'source_url':'https://www.twitch.tv/videos/123','duration':30}
  self.assertEqual(self.app.command('p_fixture','start_campaign',request)['jobs'][0]['status'],'queued')
  self.assertEqual(self.app.command('p_fixture','start_batch',{'sources':[{'source_url':'https://clips.twitch.tv/FixtureOne','duration':11}]})['jobs'][0]['status'],'queued')
  for payload in [{**request,'authorization':{}},{**request,'duration':True},{**request,'url':'http://127.0.0.1'},{**request,'source_url':'http://127.0.0.1'}]:
   with self.assertRaises(ValueError):self.app.command('p_fixture','start_campaign',payload)
if __name__=='__main__':unittest.main()
