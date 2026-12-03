"""Literal music routing and center-first presentation; no host playback or UI effects."""
import importlib,sys,types,unittest,json,shutil,subprocess
from pathlib import Path
P=Path(__file__).resolve().parents[1]/'experiments/hermes-pilot/ui-workbench'
pkg=types.ModuleType('quiet_workspace_test');pkg.__path__=[str(P/'runtime')];sys.modules[pkg.__name__]=pkg
media=importlib.import_module(pkg.__name__+'.media')
class QuietWorkspaceTests(unittest.TestCase):
 def test_music_grammar_preserves_ambiguous_compound_and_nonmusic_requests(self):
  for text in ['play Thunderstruck by AC/DC','pon la cancion Thunderstruck','reproduce Queen en Firefox','Also, while you do that, play Back in Black by AC-DC, please.']:
   self.assertEqual(media.command(text)['action'],'play')
  for text in ['do not play Thunderstruck','Also, do not play Thunderstruck','while you do that, play it again','play it again','pon la que puse ayer','pon el diagrama en pantalla 2','pon pantalla 2','play chess','play a video about Linux','play Thunderstruck and then clear workspace','play Thunderstruck without ads','play music']:
   with self.subTest(text=text):self.assertIsNone(media.command(text))
 @unittest.skipUnless(shutil.which('node'),'Node required')
 def test_presence_centers_moves_away_from_panels_and_returns_without_moving_them(self):
  script="""const assert=require('node:assert/strict'),{Panels,availableBox}=require(MODULE);
const win={isDestroyed:()=>false,isVisible:()=>true,isMinimized:()=>false,getContentBounds:()=>({width:1920,height:1080})},p={clients:new Map([['main',{id:'main',win,ready:true}]]),records:new Map(),revision:0};
let a=Panels.prototype.presence.call(p);assert.equal(a.centered,true);assert.equal(a.box.x+a.box.width/2,942);assert.equal(a.box.y+a.box.height/2,475);
const panel={surface:'main',x:a.box.x,y:a.box.y,width:a.box.width,height:a.box.height},original=JSON.stringify(panel);p.records.set('one',panel);p.revision++;
const b=Panels.prototype.presence.call(p);assert.equal(b.centered,false);assert.equal(b.compact,false);assert.ok(b.box.x+b.box.width<=panel.x||b.box.x>=panel.x+panel.width||b.box.y+b.box.height<=panel.y||b.box.y>=panel.y+panel.height);assert.equal(JSON.stringify(panel),original);
p.records.clear();p.revision++;assert.deepEqual(Panels.prototype.presence.call(p),a);
assert.equal(availableBox({width:1920,height:1080},[],560,560).x,16);
""".replace('MODULE',json.dumps(str(P/'desktop/panels.cjs')))
  subprocess.run([shutil.which('node'),'-e',script],check=True,capture_output=True,text=True,timeout=10)
