"""Fish transport boundary tests. Synthetic PCM only, no network or speakers."""
import importlib, json, os, sys, tempfile, types, unittest
from pathlib import Path
from unittest.mock import patch
P=Path(__file__).resolve().parents[1]/'experiments/hermes-pilot/ui-workbench/runtime'
pkg=types.ModuleType('pilot_fish_test');pkg.__path__=[str(P)];sys.modules[pkg.__name__]=pkg
m=importlib.import_module(pkg.__name__+'.fish_speech')

class Response:
 def __init__(self,status=200,chunks=None,kind='audio/pcm'):
  self.status=status;self.chunks=iter(chunks if chunks is not None else [b'\x64\x00'*2400]);self.kind=kind
 def getheader(self,*args):return self.kind
 def read1(self,size):return next(self.chunks,b'')
class Connection:
 def __init__(self,response):
  self.response=response;self.calls=[];self.closed=False;self.timeout=m.NETWORK_TIMEOUT
  self.deadlines=[];self.sock=types.SimpleNamespace(settimeout=self.deadlines.append,shutdown=lambda *_:None)
 def connect(self):self.connection_timeout=self.timeout
 def request(self,*args):self.calls.append(args)
 def getresponse(self):return self.response
 def close(self):self.closed=True

class FishSpeechTests(unittest.TestCase):
 def test_free_model_and_selected_voice_cannot_be_overridden(self):
  c=Connection(Response());pcm=list(m.Synthesizer('synthetic',lambda:c).pcm('Hello.','en'))
  self.assertTrue(pcm);self.assertEqual(c.calls[0][3]['model'],'s2.1-pro-free')
  args=json.loads(c.calls[0][2]);self.assertEqual(args['reference_id'],'612b878b113047d9a770c069c8b4fdfe')
  self.assertEqual((args['latency'],args['format'],args['sample_rate']),('balanced','pcm',24000));self.assertTrue(c.closed)
 def test_errors_and_redirects_never_retry_or_use_paid_model(self):
  for status in [301,302,307,401,402,403,429,500,503]:
   c=Connection(Response(status));engine=m.Synthesizer('synthetic',lambda:c)
   with self.subTest(status=status),self.assertRaises(m.ProviderError) as error:list(engine.pcm('Hello.','en'))
   self.assertEqual(error.exception.status,status);self.assertEqual(len(c.calls),1);self.assertTrue(c.closed)
 def test_long_unicode_text_is_retained_in_bounded_requests(self):
  text='Una decisión conserva los límites y la información. '*100
  parts=list(m.segments(text));self.assertGreater(len(parts),1)
  self.assertEqual(''.join(parts),text);self.assertTrue(all(len(x.encode())<=1200 for x in parts))
 def test_odd_transport_packets_preserve_complete_tail(self):
  raw=b'\x64\x00'*2000;c=Connection(Response(chunks=[raw[:1],raw[1:333],raw[333:]]))
  self.assertEqual(b''.join(m.Synthesizer('synthetic',lambda:c).pcm('Hello.','en')),raw)
 def test_first_audio_deadline_covers_headers_and_fragmented_pcm(self):
  c=Connection(Response());clock=0
  def getresponse():
   nonlocal clock
   clock=1.2
   return c.response
  def delayed_read(size):
   nonlocal clock
   clock+=.45
   return b'\x64' if clock<2 else b'\x00'*m.QUICK_LEAD_BYTES
  c.getresponse=getresponse;c.response.read1=delayed_read
  with patch.object(m,'time',types.SimpleNamespace(monotonic=lambda:clock)):
   with self.assertRaises(m.ProviderError) as error:
    list(m.Synthesizer('synthetic',lambda:c).pcm('Hello.','en',fast_fallback=True))
  self.assertEqual(error.exception.status,m.FIRST_AUDIO_TIMEOUT)
  self.assertEqual(c.connection_timeout,m.FIRST_AUDIO_BUDGET)
  self.assertAlmostEqual(c.deadlines[-2],.8)
  self.assertAlmostEqual(c.deadlines[-1],.35)
  self.assertTrue(c.closed)
 def test_first_pcm_restores_normal_timeout_for_the_rest_of_the_stream(self):
  raw=b'\x64\x00'*(m.QUICK_LEAD_BYTES//2);c=Connection(Response(chunks=[raw,raw]));clock=0
  read=c.response.read1
  def delayed_second_packet(size):
   nonlocal clock
   clock+=1.3
   return read(size)
  c.response.read1=delayed_second_packet
  with patch.object(m,'time',types.SimpleNamespace(monotonic=lambda:clock)):
   pcm=list(m.Synthesizer('synthetic',lambda:c).pcm('Hello.','en',fast_fallback=True))
  self.assertEqual(pcm,[raw,raw]);self.assertEqual(c.deadlines[-1],m.NETWORK_TIMEOUT)
 def test_socket_timeout_only_has_first_audio_status_when_deadline_enabled(self):
  for fast in (False,True):
   with self.subTest(fast=fast):
    c=Connection(Response())
    def timed_out():raise TimeoutError()
    c.getresponse=timed_out
    with self.assertRaises(m.ProviderError) as error:
     list(m.Synthesizer('synthetic',lambda:c).pcm('Hello.','en',fast_fallback=fast))
    self.assertEqual(error.exception.status,m.FIRST_AUDIO_TIMEOUT if fast else None)
 def test_truncated_or_encoded_response_is_not_accepted_as_pcm(self):
  for chunks,kind in [([b'\x01'],'audio/pcm'),([],'audio/pcm'),([b'RIFFtest'],'audio/wav'),([b'{}'],'application/json')]:
   c=Connection(Response(chunks=chunks,kind=kind))
   with self.subTest(kind=kind),self.assertRaises(m.ProviderError):list(m.Synthesizer('synthetic',lambda:c).pcm('Hello.','en'))
 def test_eof_with_declared_content_missing_does_not_report_success(self):
  truncated=Response();truncated.length=3200
  c=Connection(truncated);stream=m.Synthesizer('synthetic',lambda:c).pcm('Hello.','en')
  self.assertTrue(next(stream))
  with self.assertRaises(m.ProviderError):next(stream)
  self.assertTrue(c.closed)
 def test_interruption_closes_request_without_late_packets(self):
  c=Connection(Response(chunks=[b'\x64\x00'*2400]*4));engine=m.Synthesizer('synthetic',lambda:c)
  iterator=engine.pcm('Hello.','en');self.assertTrue(next(iterator));engine.interrupt()
  self.assertEqual(list(iterator),[]);self.assertTrue(c.closed)
 def test_cancel_before_request_does_not_generate(self):
  c=Connection(Response());engine=m.Synthesizer('synthetic',lambda:c);engine.interrupt()
  self.assertEqual(list(engine.pcm('Hello.','en')),[]);self.assertEqual(c.calls,[])
 def test_key_must_be_private_owned_regular_file_without_symlinks(self):
  with tempfile.TemporaryDirectory() as tmp:
   path=Path(tmp)/'key';path.write_text('synthetic-key-for-test-only');path.chmod(0o600)
   self.assertEqual(m.read_key(path),'synthetic-key-for-test-only')
   path.chmod(0o644)
   with self.assertRaises(PermissionError):m.read_key(path)
   path.chmod(0o600);link=Path(tmp)/'link';link.symlink_to(path)
   with self.assertRaises(OSError):m.read_key(link)
 def test_invalid_input_never_opens_connection(self):
  for text,language in [('', 'en'),('x'*12001,'en'),('Hello.','invalid')]:
   c=Connection(Response())
   with self.assertRaises(ValueError):list(m.Synthesizer('synthetic',lambda:c).pcm(text,language))
   self.assertEqual(c.calls,[])

if __name__=='__main__':unittest.main()
