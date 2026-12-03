const assert=require('node:assert/strict'),vm=require('node:vm'),fs=require('node:fs');
const code=fs.readFileSync('experiments/hermes-pilot/integrations/firefox-media/background.js','utf8');
const candidate={id:'v2AC41dglnM',title:'AC/DC - Thunderstruck (Official Video)'};
const state=time=>({ready:true,id:candidate.id,title:candidate.title,ad:false,paused:false,muted:false,volume:1,ended:false,time,readyState:4});
function fixture(replies=[]){
 let now=0,tabUrl=null,active=9;const updates=[],creates=[];
 const c=vm.createContext({URL,console,getComputedStyle:()=>({visibility:'visible'}),setTimeout:fn=>{now+=500;fn();},clearTimeout(){},Date:{now:()=>now},browser:{runtime:{connectNative:()=>({onMessage:{addListener(){}},onDisconnect:{addListener(){}},postMessage(){}})},tabs:{
  query:async()=>[{id:active,windowId:1}],create:async x=>{creates.push(x);tabUrl=x.url;if(x.active)active=7;return{id:7,windowId:1}},
  get:async id=>({id,url:tabUrl,windowId:1}),update:async(id,x)=>{updates.push([id,x]);if(x.url)tabUrl=x.url;if(x.active)active=id;return{id,windowId:1}},
  executeScript:async()=>{const r=replies.shift();if(r instanceof Error)throw r;return[r||{candidates:[]}]}
 }}});
 vm.runInContext(code,c);return{c,updates,creates,run:q=>vm.runInContext('play('+JSON.stringify({query:q||'Thunderstruck AC/DC',deadline:45000})+')',c),now:()=>now};
}
const searchPage={hostname:'www.youtube.com',href:'https://www.youtube.com/results?search_query=Thunderstruck'};
function anchor(href,text,channel=''){return{href,textContent:text,getAttribute:n=>n==='title'?text:null,
 closest:()=>({querySelector:()=>({textContent:channel})})}}
function documentFor(anchors=[],scripts=[],consent=false){return{
 querySelectorAll:selector=>selector.startsWith('ytd-video-renderer')?anchors:consent?[{getBoundingClientRect:()=>({width:800,height:consent==='empty'?0:600})}]:[],scripts:scripts.map(textContent=>({textContent}))
}}
(async()=>{
 let n=0;
 for(const query of ['AC/DC Thunderstruck','Thunderstruck by AC/DC','Thunderstruck de AC/DC']){
  const f=fixture([{candidates:[candidate]},state(1),state(1.5)]),r=await f.run(query);assert.equal(r.status,'playing');assert.equal(f.creates[0].active,false);assert.ok(f.updates.some(([id,x])=>id===9&&x.active));n++;
 }
 let f=fixture([{candidates:[{id:'aaaaaaaaaaa',title:'Unrelated'}]}]);assert.equal((await f.run()).status,'no_match');n++;
 // The first card can be unrelated while the requested video is still rendering.
 const unrelated={id:'aaaaaaaaaaa',title:'Unrelated'};
 f=fixture([{candidates:[unrelated]},{candidates:[unrelated,candidate]},state(1),state(1.5)]);
 assert.equal((await f.run()).status,'playing');n++;
 const topic={...candidate,title:'Thunderstruck',channel:'AC/DC - Topic'};
 f=fixture([{candidates:[topic]},state(1),state(1.5)]);assert.equal((await f.run('Thunderstruck by AC/DC')).status,'playing');n++;
 f=fixture([{candidates:[{...topic,channel:'AC/DC Cover Band'}]}]);assert.equal((await f.run('Thunderstruck by AC/DC')).status,'no_match');assert.equal(f.updates.length,0);n++;
 f=fixture([]);assert.equal((await f.run()).status,'search_unavailable');assert.ok(f.now()<16000);n++;
 f=fixture(Array.from({length:40},()=>new Error('Script unavailable')));let result=await f.run();assert.equal(result.status,'search_unavailable');assert.equal(result.inspection_failed,true);n++;
 f=fixture([{blocked:true,candidates:[]}]);assert.equal((await f.run()).status,'page_blocked');n++;
 f=fixture([{candidates:[candidate]},{...state(0),paused:true,playError:'NotAllowedError'}]);assert.equal((await f.run()).status,'autoplay_blocked');n++;
 for(const extra of [{paused:true},{ad:true},{muted:true}]){f=fixture([{candidates:[candidate]},...Array.from({length:100},()=>({...state(0),...extra}))]);assert.equal((await f.run()).status,'timeout');n++}
 // Actual injected reader, modern/legacy anchor union and hostile links.
 f=fixture();Object.assign(f.c,{location:searchPage,document:documentFor([
  anchor('https://www.youtube.com/watch?v='+candidate.id,candidate.title,'AC/DC'),anchor('javascript:alert(1)','Bad'),
  anchor('https://evil.invalid/watch?v=aaaaaaaaaaa','Bad'),anchor('https://www.youtube.com/playlist?list=PLtest','Playlist'),
  anchor('https://www.youtube.com/watch?v=bbbbbbbbbbb','Mix - Wrong'),anchor('https://www.youtube.com/watch?v='+candidate.id,candidate.title)
 ])});result=await vm.runInContext("page('search', 'Thunderstruck')",f.c);assert.equal(result.candidates.length,1);assert.equal(result.candidates[0].id,candidate.id);assert.equal(result.candidates[0].channel,'AC/DC');n++;
 result=await vm.runInContext("page('search', 'another query')",f.c);assert.equal(result.candidates.length,0);n++;
 // Frozen shape from a public YouTube response; no cards need to be hydrated.
 const initial={accountInformation:'not-to-be-returned',contents:[{adSlotRenderer:{videoRenderer:{videoId:'aaaaaaaaaaa',title:{simpleText:'Advertisement'}}}},{videoRenderer:{videoId:candidate.id,title:{runs:[{text:candidate.title}]}}}]};
 f=fixture();Object.assign(f.c,{location:searchPage,document:documentFor([],['var ytInitialData = '+JSON.stringify(initial)+'; globalThis.BAD=true;'])});
 result=await vm.runInContext("page('search', 'Thunderstruck')",f.c);assert.equal(result.candidates.length,1);assert.equal(result.candidates[0].id,candidate.id);assert.equal(f.c.BAD,undefined);assert.equal(JSON.stringify(result).includes('not-to-be-returned'),false);n++;
 f=fixture();Object.assign(f.c,{location:searchPage,document:documentFor([],['var ytInitialData = not-json;'])});assert.equal((await vm.runInContext("page('search', 'Thunderstruck')",f.c)).blocked,false);n++;
 f=fixture();Object.assign(f.c,{location:searchPage,document:documentFor([],[],true)});assert.equal((await vm.runInContext("page('search', 'Thunderstruck')",f.c)).blocked,true);n++;
 f=fixture();Object.assign(f.c,{location:searchPage,document:documentFor([],[],'empty')});assert.equal((await vm.runInContext("page('search', 'Thunderstruck')",f.c)).blocked,false);n++;
 console.log(n+' pilot extension checks passed; mock playback, no speakers.');
})().catch(e=>{console.error(e);process.exitCode=1});
