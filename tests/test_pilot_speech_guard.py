import importlib,sys,types,unittest
from pathlib import Path
P=Path(__file__).resolve().parents[1]/'experiments/hermes-pilot/ui-workbench/runtime'
pkg=types.ModuleType('pilot_audio_guard');pkg.__path__=[str(P)];sys.modules[pkg.__name__]=pkg
m=importlib.import_module(pkg.__name__+'.speech_guard')

class AudioGuardTests(unittest.TestCase):
 def test_overrun_is_rejected_before_emission(self):
  g=m.AudioGuard('Hello.');pcm=b'\x01\x00'*24000
  for _ in range(6):g.packet(pcm,24000)
  with self.assertRaisesRegex(m.SpeechGuardError,'duration_limit'):g.packet(pcm,24000)
  self.assertEqual(g.seconds,6)
 def test_bad_rate_odd_bytes_and_oversized_packets_fail(self):
  for pcm,rate in [(b'\x00',24000),(b'\x00\x00',16000),(b'',24000),(b'\x00\x00'*24000*6,24000)]:
   with self.subTest(rate=rate,size=len(pcm)),self.assertRaises(m.SpeechGuardError):m.AudioGuard('Hello.').packet(pcm,rate)
 def test_repeat_checks_speech_but_not_zero_silence(self):
  g=m.AudioGuard('A normal longer sentence with enough words to leave ample playback time.')
  for _ in range(8):g.packet(b'\x01\x00'*2400,24000)
  with self.assertRaisesRegex(m.SpeechGuardError,'repeated_pcm'):g.packet(b'\x01\x00'*2400,24000)
  g=m.AudioGuard('Hello.')
  for _ in range(20):g.packet(b'\x00\x00'*2400,24000)
 def test_frame_ceiling_scales_with_text(self):
  self.assertLess(m.frame_limit('Hello.'),150)
  self.assertGreater(m.frame_limit('word '*100),m.frame_limit('Hello.'))
  self.assertLess(m.frame_limit('word '*10000),4096)
