const {clipboard,app,BrowserWindow,WebContentsView,ipcMain,session,screen,Menu}=require('electron');
const path=require('node:path');
const fs=require('node:fs'),http=require('node:http'),dns=require('node:dns').promises,net=require('node:net');
const ROOT=path.resolve(__dirname,'..'),ORIGIN=process.env.ARGOS_UI_QA==='1'&&process.env.ARGOS_UI_ORIGIN?process.env.ARGOS_UI_ORIGIN:'http://127.0.0.1:42720';
const allowedHosts=new Set(['science.nasa.gov','www.nasa.gov','en.wikipedia.org','es.wikipedia.org','www.swpc.noaa.gov']);
function allowedURL(value){try{const u=new URL(value),h=u.hostname;return u.protocol==='https:'&&h.includes('.')&&!/^[0-9.]+$/.test(h)&&!h.startsWith('[')&&!/(^|\.)(localhost|local|internal|test|invalid)$/.test(h)&&!u.username&&!u.password&&(!u.port||u.port==='443')}catch{return false}}
app.setPath('userData',path.join(ROOT,'state',process.env.ARGOS_UI_QA==='1'?'electron-qa':'electron'));
app.setPath('sessionData',path.join(ROOT,'state',process.env.ARGOS_UI_QA==='1'?'electron-session-qa':'electron-session'));
app.enableSandbox();
app.setName('ARGOS');app.setDesktopName('argos-workspace.desktop');
if(!app.requestSingleInstanceLock())app.quit();
app.on('second-instance',()=>{if(surfaces)surfaces.run({operation:'show'}).catch(()=>{});else if(win&&!win.isDestroyed())win.show()});
// This host's Wayland/GPU compositor returned UnknownVizError on capture.
// Keep the isolated presentation pilot on the verified software rendering path.
app.commandLine.appendSwitch('disable-gpu');
app.commandLine.appendSwitch('ozone-platform',process.env.ARGOS_UI_PLATFORM==='x11'?'x11':process.env.WAYLAND_DISPLAY?'wayland':'x11');
if(process.env.ARGOS_UI_QA==='1')app.commandLine.appendSwitch('mute-audio');
let surfaces,panels,workspaceWindows=[];let win,eventsRequest,reconnect,lastEvent=0,fullscreenRecovery=false;const views=new Map();
function token(){return fs.readFileSync(path.join(ROOT,'private/presentation.token'),'utf8').trim()}
function request(route,payload){return new Promise((resolve,reject)=>{const body=payload?JSON.stringify(payload):null;const req=http.request(ORIGIN+route,{method:body?'POST':'GET',headers:{Authorization:'Bearer '+token(),...(body?{'Content-Type':'application/json','Content-Length':Buffer.byteLength(body)}:{})}},response=>{let text='';response.on('data',c=>{text+=c;if(text.length>2400000)req.destroy()});response.on('end',()=>{try{const result=JSON.parse(text);if(response.statusCode>=400)throw Error(result.error||'Request rejected');resolve(result)}catch(e){reject(e)}})});req.on('error',reject);req.setTimeout(route==='/api/capability'&&(payload?.tool==='projects'||payload?.tool==='files'&&['open','preview'].includes(payload.arguments?.action)||payload?.tool==='workspace'&&payload.arguments?.operation==='present')?60000:route==='/api/capability'&&payload?.tool==='files'&&['confirm','paste'].includes(payload.arguments?.action)?0:15000,()=>req.destroy(Error('Workspace host timeout')));if(body)req.write(body);req.end()})}
function subscribe(){if(!win||win.isDestroyed())return;let buffer='';eventsRequest=http.get(ORIGIN+'/events',{headers:{Authorization:'Bearer '+token(),...(lastEvent?{'Last-Event-ID':String(lastEvent)}:{})}},response=>{request('/activity').then(value=>panels?.route({type:'activity.snapshot',...value})).catch(()=>{});request('/voice-state').then(value=>panels?.route({type:'voice.state',...value})).catch(()=>{});response.on('data',chunk=>{buffer+=chunk;let at;while((at=buffer.indexOf('\n\n'))>=0){const block=buffer.slice(0,at);buffer=buffer.slice(at+2);const line=block.split('\n').find(l=>l.startsWith('data: '));if(line)try{const event=JSON.parse(line.slice(6));lastEvent=event.sequence;if(event.intent?.type==='workspace.visual'){acknowledgePresentation(event.request_id,surfaces.run(event.intent.command));}else if(event.intent?.type==='workspace.capture'){acknowledgePresentation(event.request_id,captureWorkspace());}else if(panels)panels.route(event)}catch{}}});response.on('end',()=>{reconnect=setTimeout(subscribe,1000)})});eventsRequest.on('error',()=>{reconnect=setTimeout(subscribe,1000)})}
function acknowledgePresentation(id,operation){
 const report=reply=>request('/api/workspace',{windows:panels.global(),ui_instance:panels.instance,ui_revision:panels.revision,visual:surfaces.snapshot(),ack:id,...reply});
 operation.then(result=>report({result}),error=>report({error:error.message})).catch(()=>{});
}
async function captureWorkspace(){
 const target=win;
 const visible=()=>target&&!target.isDestroyed()&&target.isVisible()&&!target.isMinimized();
 if(!visible())throw Error('The ARGOS interface is hidden or minimized.');
 const image=await target.webContents.capturePage();
 if(!visible()||image.isEmpty())throw Error('The ARGOS window did not provide a live frame.');
 const size=image.getSize();
 const scale=Math.min(1,1440/size.width,1000/size.height);
 const resized=scale===1?image:image.resize({width:Math.round(size.width*scale),height:Math.round(size.height*scale)});
 const jpeg=resized.toJPEG(78);
 if(!jpeg.length||jpeg.length>262144)throw Error('The workspace image exceeded the desktop reply limit.');
 return {source:'argos_window',data_url:'data:image/jpeg;base64,'+jpeg.toString('base64')};
}
function trusted(event){return !!panels?.sender(event)}
function emit(data,owner=win){if(owner&&!owner.isDestroyed())owner.webContents.send('browser-event',data)}
function secure(contents,owner){contents.setWindowOpenHandler(({url})=>{if(allowedURL(url))emit({type:'source-open',url},typeof owner==='function'?owner():owner);return {action:'deny'}});contents.on('will-navigate',(event,url)=>{if(!allowedURL(url))event.preventDefault()});contents.on('will-redirect',(event,url)=>{if(!allowedURL(url))event.preventDefault()})}
async function snapshot(id,view){try{const image=await view.webContents.capturePage();if(!image.isEmpty())emit({id,snapshot:image.resize({width:1000}).toDataURL()},view.owner)}catch{}}
app.whenReady().then(()=>{
 if(!app.hasSingleInstanceLock())return;
 Menu.setApplicationMenu(null);const area=screen.getPrimaryDisplay().workAreaSize;
 win=new BrowserWindow({width:Math.min(1540,area.width-30),height:Math.min(940,area.height-30),minWidth:Math.max(100,Math.min(850,area.width-30)),minHeight:Math.max(100,Math.min(620,area.height-30)),title:'ARGOS · Workspace',backgroundColor:'#0f0f0f',frame:false,show:true,webPreferences:{preload:path.join(__dirname,'preload.cjs'),contextIsolation:true,nodeIntegration:false,sandbox:true,webviewTag:false,webSecurity:true,autoplayPolicy:'no-user-gesture-required',backgroundThrottling:true}});
 const {Panels}=require('./panels.cjs');panels=new Panels({main:win,root:ROOT,origin:ORIGIN,request});panels.browserTransfer=(id,target)=>{const view=views.get(id);if(!view||view.webContents.isDestroyed())return;if(!view.owner.isDestroyed())view.owner.contentView.removeChildView(view);target.contentView.addChildView(view);view.owner=target;view.transferred=true;view.setVisible(false)};
 win.webContents.setWindowOpenHandler(({url})=>{if(allowedURL(url))emit({type:'source-open',url},win);return {action:'deny'}});
 win.webContents.on('will-navigate',(event,url)=>{if(!url.startsWith(ORIGIN+'/'))event.preventDefault()});
 win.webContents.on('will-frame-navigate',event=>{if(!event.isMainFrame&&event.frame?.url?.startsWith(ORIGIN+'/project-preview/'))event.preventDefault()});
 win.webContents.session.setPermissionRequestHandler((wc,permission,callback)=>callback(false));
 win.webContents.session.on('will-download',event=>event.preventDefault());
 win.webContents.on('did-finish-load',subscribe);
 ipcMain.handle('ui:sound',(event,kind)=>{if(!trusted(event)||!['open','close','done'].includes(kind))throw Error('Invalid effect');win.webContents.send('runtime-event',{type:'ui.chime',kind});return {ok:true}});
 ipcMain.handle('ui:copy-text',(event,value)=>{if(!trusted(event)||typeof value!=='string'||Buffer.byteLength(value)>65536)throw Error('Invalid clipboard write');clipboard.writeText(value);return {ok:true}});
 ipcMain.handle('ui:diagnostic',(event,payload)=>{if(!trusted(event)||!payload||Object.keys(payload).some(k=>!['component','message'].includes(k))||typeof payload.message!=='string'||payload.message.length>800)throw Error('Invalid diagnostic');return request('/api/diagnostic',payload)});
 ipcMain.handle('ui:activity',event=>{if(!trusted(event))throw Error('Untrusted activity client');return request('/activity')});
 ipcMain.handle('ui:voice-state',event=>{if(!trusted(event))throw Error('Untrusted sender');return request('/voice-state')});
 ipcMain.handle('ui:panel-loaded',(event,payload)=>panels.loaded(event,payload));
 ipcMain.handle('ui:panels-state',event=>panels.connect(event));
 ipcMain.handle('ui:panel-transfer',(event,payload)=>panels.detach(event,payload));
 ipcMain.handle('ui:viewer-result',(event,payload)=>panels.viewerResult(event,payload));
 ipcMain.handle('ui:workspace-state',(event,payload)=>{if(!trusted(event))throw Error('Untrusted sender');if(payload.panels)return panels.receive(event,payload);return request('/api/workspace',{...payload,visual:surfaces?.snapshot()})});
 ipcMain.handle('ui:capability',(event,payload)=>{if(!trusted(event)||!payload||!['files','workspace','storage','media','development','apps','projects','desktop','notes'].includes(payload.tool))throw Error('Untrusted capability');return request('/api/capability',payload)});
 ipcMain.handle('ui:voice',(event,payload)=>{if(!trusted(event)||!payload||!['text','listen','interrupt','output','retry','retry_audio','retry_codex','open_chatgpt','mode'].includes(payload.op)||Object.keys(payload).some(k=>!['op','enabled','text','request_id','request_epoch','mode'].includes(k)))throw Error('Unsupported voice control');return request('/api/voice',payload)});
 const remoteSession=session.fromPartition('argos-pilot-public-sources');
 remoteSession.setPermissionRequestHandler((wc,permission,callback)=>callback(false));remoteSession.setPermissionCheckHandler(()=>false);remoteSession.on('will-download',event=>event.preventDefault());
 const dnsCache=new Map();
 function privateIP(ip){if(net.isIP(ip)===4){const p=ip.split('.').map(Number);return p[0]===0||p[0]===10||p[0]===127||p[0]>=224||(p[0]===169&&p[1]===254)||(p[0]===172&&p[1]>=16&&p[1]<=31)||(p[0]===192&&(p[1]===168||(p[1]===0&&p[2]===0)))||(p[0]===100&&p[1]>=64&&p[1]<=127)||(p[0]===198&&[18,19].includes(p[1]))}return /^::|^f[cd]|^fe[89ab]|^ff|^2001:db8/i.test(ip)}
 remoteSession.webRequest.onBeforeRequest(async(details,callback)=>{try{const u=new URL(details.url),h=u.hostname;if(['data:','blob:'].includes(u.protocol))return callback({cancel:false});if(u.protocol!=='https:'||/(^|\.)(localhost|local|internal)$/.test(h))return callback({cancel:true});let cached=dnsCache.get(h);if(!cached||cached.until<Date.now()){const addresses=net.isIP(h)?[{address:h}]:await dns.lookup(h,{all:true});cached={allowed:addresses.length>0&&addresses.every(a=>!privateIP(a.address)),until:Date.now()+60000};if(dnsCache.size>128)dnsCache.clear();dnsCache.set(h,cached)}callback({cancel:!cached.allowed})}catch{callback({cancel:true})}});

 ipcMain.handle('ui:browser',async(event,payload)=>{
  if(!trusted(event)||!payload||typeof payload!=='object'||!/^[-_a-zA-Z0-9]{1,64}$/.test(payload.id)||!['open','close','back','reload'].includes(payload.type))throw Error('Unsupported browser command');
  const owner=panels.sender(event).win;let view=views.get(payload.id);if(view?.webContents.isDestroyed()){views.delete(payload.id);view=null;}if(view&&view.owner!==owner&&payload.type!=='open')return {ok:false};if(view&&view.owner!==owner){if(!view.owner.isDestroyed())view.owner.contentView.removeChildView(view);owner.contentView.addChildView(view);view.owner=owner;}
  if(payload.type==='close'){if(view){owner.contentView.removeChildView(view);view.webContents.close();views.delete(payload.id)}return {ok:true}}
  if(payload.type==='open'){
   if(!allowedURL(payload.url))throw Error('Unsupported source URL');
   if(!view){if(views.size>=4)throw Error('Close a browser panel before opening another');view=new WebContentsView({webPreferences:{session:remoteSession,autoplayPolicy:payload.kind==='video'?'no-user-gesture-required':'document-user-activation-required',nodeIntegration:false,contextIsolation:true,sandbox:true,webSecurity:true,webviewTag:false}});view.owner=owner;views.set(payload.id,view);owner.contentView.addChildView(view);view.setVisible(false);secure(view.webContents,()=>view.owner);view.webContents.on('did-finish-load',()=>{emit({id:payload.id,ready:true,url:view.webContents.getURL()},view.owner);snapshot(payload.id,view)});view.webContents.on('did-fail-load',(e,code)=>{if(code!==-3)emit({id:payload.id,error:true,error_code:code},view.owner)});view.webContents.on('did-navigate-in-page',()=>emit({id:payload.id,url:view.webContents.getURL()},view.owner));}
   if(view.transferred&&view.webContents.getURL()===payload.url){view.transferred=false;emit({id:payload.id,ready:true,url:payload.url},owner);return {ok:true,reused:true}}view.transferred=false;
   view.webContents.loadURL(payload.url).catch(()=>emit({id:payload.id,error:true},view.owner));return {ok:true}
  }
  if(!view)return {ok:false};if(payload.type==='back'&&view.webContents.navigationHistory.canGoBack())view.webContents.navigationHistory.goBack();if(payload.type==='reload')view.webContents.reload();return {ok:true}
 });
 ipcMain.on('ui:layout',(event,layouts)=>{if(!trusted(event)||!Array.isArray(layouts)||layouts.length>8)return;const valid=new Map(layouts.filter(x=>x&&typeof x.id==='string'&&['x','y','width','height'].every(k=>Number.isFinite(x[k]))).map(x=>[x.id,x]));const owner=panels.sender(event).win,b=owner.getContentBounds();for(const [id,view] of views){if(view.owner!==owner)continue;const l=valid.get(id),visible=!!l?.visible&&l.width>0&&l.height>0;if(!visible&&view.getVisible())snapshot(id,view);if(l)view.setBounds({x:Math.max(0,Math.min(b.width,Math.round(l.x))),y:Math.max(0,Math.min(b.height,Math.round(l.y))),width:Math.max(1,Math.min(b.width,Math.round(l.width))),height:Math.max(1,Math.min(b.height,Math.round(l.height)))});view.setVisible(visible)}});
 ipcMain.on('ui:fullscreen',event=>{
  if(!trusted(event)||fullscreenRecovery)return;
  const target=panels.sender(event).win,bounds=target.getBounds(),display=screen.getDisplayMatching(bounds).bounds;
  // Hyprland may tile a background XWayland window while Electron retains its
  // fullscreen flag. Recover only on this explicit user gesture, never on focus.
  const displaced=target.isFullScreen()&&(Math.abs(bounds.width-display.width)>4||Math.abs(bounds.height-display.height)>4);
  if(displaced){fullscreenRecovery=true;win.setFullScreen(false);setTimeout(()=>{if(win&&!win.isDestroyed())win.setFullScreen(true);fullscreenRecovery=false},200)}
  else target.setFullScreen(!target.isFullScreen());
 });ipcMain.on('ui:close',event=>{if(trusted(event)){const c=panels.sender(event);if(c.id==='main')app.quit();else c.win.close()}});
 win.on('close',()=>{if(!surfaces?.stopping)app.quit()});
 win.on('closed',()=>{clearTimeout(reconnect);eventsRequest?.destroy();for(const view of views.values())if(!view.webContents.isDestroyed())view.webContents.close();views.clear();win=null});
 const {Surfaces}=require('./surfaces.cjs');surfaces=new Surfaces({main:win,root:ROOT,origin:ORIGIN,request,panels,report:visual=>request('/api/workspace',{windows:panels.global(),ui_instance:panels.instance,ui_revision:panels.revision,visual}),send:event=>panels.route(event)});
 win.loadURL(ORIGIN+'/').then(()=>{surfaces.queue=surfaces.initialize().catch(()=>{})}).catch(()=>{});
});
app.on('window-all-closed',()=>app.quit());
