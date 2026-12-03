"""Public media capability rejects arbitrary URLs, injected flags and unbounded work."""
import importlib.util, tempfile, unittest
from pathlib import Path
P=Path(__file__).resolve().parents[1]/'experiments/hermes-pilot/projects/product_capture.py'
spec=importlib.util.spec_from_file_location('product_capture_tests',P);m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)
class ProductCaptureTests(unittest.TestCase):
 def test_ungranted_source_and_arbitrary_commands_are_rejected_before_effects(self):
  with tempfile.TemporaryDirectory() as d:
   root=Path(d)/'not-created';url='https://www.twitch.tv/videos/123'
   capture=m.Capture(root,sources=[url],tool='/nonexistent')
   for payload in [{'url':'http://127.0.0.1/a'},{'url':'https://www.twitch.tv/videos/456'},{'url':url+'?token=x'},{'url':url,'duration':1201},{'url':url,'duration':True},{'url':url,'offset':-1},{'url':url,'command':'shell'},{'url':url,'duration':0}]:
    with self.assertRaises((ValueError,PermissionError)):capture.run(payload)
   self.assertFalse(root.exists());self.assertEqual(capture.validate({'url':url,'offset':1,'duration':30}),(url,1,30))
 def test_community_clip_requires_a_source_or_broadcaster_grant(self):
  url='https://clips.twitch.tv/ExampleClip'
  capture=m.Capture('/tmp/not-used',sources=[],tool='/nonexistent',authorize_clip=lambda source:False)
  with self.assertRaises(PermissionError):capture.validate({'url':url,'offset':0,'duration':11,'source_mode':'community_clip'})
  capture.authorize_clip=lambda source:source==url
  self.assertEqual(capture.validate({'url':url,'offset':0,'duration':11,'source_mode':'community_clip'}),(url,0,11))
  with self.assertRaises(ValueError):capture.validate({'url':url,'offset':1,'duration':11})
  with self.assertRaises(ValueError):capture.validate({'url':url,'duration':11,'source_mode':'vod'})
if __name__=='__main__':unittest.main()
