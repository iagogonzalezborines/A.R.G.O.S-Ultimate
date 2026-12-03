"""Credential confinement and bounded real-endpoint selection, without network calls."""
import importlib
import json
import os
from pathlib import Path
import sys
import tempfile
import types
import unittest

P=Path(__file__).resolve().parents[1]/'experiments/hermes-pilot/ui-workbench/runtime'
pkg=types.ModuleType('twitch_service_tests');pkg.__path__=[str(P)];sys.modules[pkg.__name__]=pkg
m=importlib.import_module(pkg.__name__+'.twitch_service')

class TwitchServiceTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name);self.root.chmod(0o700)
  self.write('project-grants.json',{'version':1,'projects':['p_allowed']})
  self.write('credentials.json',{'client_id':'fixture-client','client_secret':'fixture-secret','access_token':'fixture-token','expires_at':10000})
  self.calls=[]
  def transport(method,url,headers,body):
   self.calls.append((method,url,headers,body))
   if '/oauth2/token' in url:return {'access_token':'refreshed-fixture-token','expires_in':2000}
   if '/users?' in url:return {'data':[{'id':'11','login':'illojuan','display_name':'IlloJuan','email':'not-returned@example.test'}]}
   if '/search/categories?' in url:return {'data':[{'id':'22','name':'Minecraft'}]}
   if '/streams?' in url:return {'data':[{'id':'33','user_id':'11','user_name':'IlloJuan','viewer_count':42,'title':'Public fixture'}],'pagination':{'cursor':'next'}}
   if '/clips?' in url:return {'data':[{'id':'ClipFixture','url':'https://clips.twitch.tv/ClipFixture','view_count':42,'broadcaster_id':'11','creator_name':'fixture-creator'}]}
   if '/videos?' in url:return {'data':[{'id':'44','title':'Public VOD','url':'https://www.twitch.tv/videos/44'}]}
   raise AssertionError('Unexpected endpoint')
  self.client=m.Twitch(self.root,transport=transport,clock=lambda:1000)
 def write(self,name,value):
  p=self.root/name;p.write_text(json.dumps(value));p.chmod(0o600)
 def test_denied_project_cannot_trigger_network_or_get_secret(self):
  with self.assertRaises(PermissionError):self.client.request('p_other',{'integration_action':'channel','channel':'illojuan'})
  self.assertEqual(self.calls,[])
 def test_public_channel_metadata_excludes_credentials_and_private_fields(self):
  result=self.client.request('p_allowed',{'integration_action':'channel','channel':'illojuan'})
  self.assertEqual(result['channel']['id'],'11');self.assertEqual(len(result['streams']),1)
  text=json.dumps(result)
  for value in ['fixture-secret','fixture-token','fixture-client','email','not-returned']:self.assertNotIn(value,text)
  self.assertFalse(result['media_acquired']);self.assertEqual(len(self.calls),2)
 def test_discovery_is_bounded_and_reports_pagination_without_claiming_complete_coverage(self):
  value=self.client.request('p_allowed',{'integration_action':'discover','query':'Minecraft','limit':1})
  self.assertEqual(value['category']['name'],'Minecraft');self.assertTrue(value['has_more']);self.assertEqual(len(value['streams']),1)
 def test_community_clips_use_bounded_public_metadata_without_download_scope(self):
  value=self.client.request('p_allowed',{'integration_action':'clips','channel':'illojuan','days':1,'limit':2})
  self.assertEqual(value['clips'][0]['id'],'ClipFixture');self.assertFalse(value['media_acquired'])
  self.assertIn('broadcaster_id=11',self.calls[-1][1]);self.assertIn('started_at=',self.calls[-1][1]);self.assertIn('first=2',self.calls[-1][1])
  value=self.client.request('p_allowed',{'integration_action':'clip','clip_id':'ClipFixture'})
  self.assertEqual(len(value['clips']),1)
  for args in [{'integration_action':'clips','channel':'illojuan','days':31},{'integration_action':'clip','clip_id':'../private'}]:
   with self.assertRaises(ValueError):self.client.request('p_allowed',args)
 def test_refresh_uses_fixed_auth_endpoint_and_private_file(self):
  self.write('credentials.json',{'client_id':'fixture-client','client_secret':'fixture-secret','expires_at':0})
  value=self.client.request('p_allowed',{'integration_action':'status'})
  self.assertTrue(value['configured']);self.assertEqual(self.calls[0][1],'https://id.twitch.tv/oauth2/token')
  self.assertEqual(os.stat(self.root/'credentials.json').st_mode&0o777,0o600)
  self.assertNotIn('refreshed-fixture-token',json.dumps(value))
 def test_arbitrary_endpoints_and_query_fields_are_not_supported(self):
  for args in [{'integration_action':'download','url':'https://example.test/a'},{'integration_action':'channel','channel':'https://localhost/'},{'integration_action':'discover','limit':1000},{'integration_action':'discover','limit':True},{'integration_action':'status','channel':'illojuan'},{'integration_action':'channel','channel':'illojuan','limit':2},{'integration_action':'videos','channel':'illojuan','query':'ignored'}]:
   with self.assertRaises(ValueError):self.client.request('p_allowed',args)
  with self.assertRaises(PermissionError):self.client.http('GET','/helix/clips/downloads')
  self.assertEqual(self.calls,[])
 def test_symlink_hardlink_and_readable_credentials_are_rejected(self):
  credentials=self.root/'credentials.json';credentials.chmod(0o644)
  with self.assertRaises(PermissionError):self.client.request('p_allowed',{})
  credentials.chmod(0o600);os.link(credentials,self.root/'hardlink')
  with self.assertRaises(PermissionError):self.client.request('p_allowed',{})
  (self.root/'hardlink').unlink();credentials.rename(self.root/'original');credentials.symlink_to(self.root/'original')
  with self.assertRaises(OSError):self.client.request('p_allowed',{})

if __name__=='__main__':unittest.main()
