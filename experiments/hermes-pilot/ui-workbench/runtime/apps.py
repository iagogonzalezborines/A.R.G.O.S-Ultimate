"""Narrow host application launcher. Fixed executables, no shell or caller arguments."""
from configparser import ConfigParser, Error as DesktopEntryError
import os
import json
import re
import shlex
import stat
import time
from pathlib import Path
import subprocess
from urllib.parse import urlsplit

# Launch fixed profiles or a trusted packaged entry. Caller strings never
# become executable paths, shell commands or argument vectors.
from .machine import USER_HOME
from .app_install import AppInstalls, executable, installable

SYSTEM_APPLICATIONS = Path('/usr/share/applications')
GIO = Path('/usr/bin/gio')
DESKTOP_ID = re.compile(r'desktop:([A-Za-z0-9][A-Za-z0-9_.+-]{0,119})')
COMMAND_WRAPPERS = {'sh', 'bash', 'dash', 'zsh', 'fish', 'ksh', 'csh', 'tcsh', 'env', 'sudo', 'pkexec', 'doas',
                    'systemd-run', 'setsid', 'xterm', 'alacritty', 'kitty', 'konsole', 'foot', 'ghostty', 'wezterm',
                    'gnome-terminal', 'xfce4-terminal', 'python', 'python3', 'ruby', 'perl', 'node', 'gjs', 'awk'}

CATALOG={
 'obsidian':('Obsidian','/usr/bin/obsidian'),
 'blender':('Blender','/usr/bin/blender'),
 'krita':('Krita','/usr/bin/krita'),
 'vlc':('VLC','/usr/bin/vlc'),
 'firefox':('Firefox','/usr/bin/firefox'),
 'code':('Visual Studio Code','/usr/bin/code'),
 'code-oss':('Code OSS','/usr/bin/code-oss'),
 'dolphin':('Dolphin','/usr/bin/dolphin'),
 'calculator':('Calculadora','/usr/bin/gnome-calculator'),
 'discord':('Discord','/usr/bin/discord'),
 'steam':('Steam','/usr/bin/steam'),
 'mpv':('mpv','/usr/bin/mpv'),
 'qview':('qView','/usr/bin/qview'),
}


def trusted_package_path(path, *, directory=False):
 if not path.is_absolute():return False
 try:
  actual=path.resolve(strict=True)
  for parent in (actual.parent,*actual.parent.parents):
   info=parent.stat()
   if info.st_uid!=0 or info.st_mode&0o022:return False
  info=actual.stat()
  if info.st_uid!=0 or info.st_mode&0o022:return False
  return stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode) and bool(info.st_mode&0o111)
 except (OSError,ValueError,RuntimeError):return False


def system_entry(app_id):
 match=DESKTOP_ID.fullmatch(app_id) if isinstance(app_id,str) else None
 if not match or not trusted_package_path(GIO) or not trusted_package_path(SYSTEM_APPLICATIONS,directory=True):return None
 path=SYSTEM_APPLICATIONS/(match[1]+'.desktop')
 try:
  fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
  with os.fdopen(fd,'rb') as raw:
   info=os.fstat(raw.fileno())
   if not stat.S_ISREG(info.st_mode) or info.st_uid!=0 or info.st_mode&0o022 or not 1<=info.st_size<=65536:return None
   content=raw.read(65537)
  if len(content)>65536:return None
  config=ConfigParser(interpolation=None)
  config.read_string(content.decode('utf-8'))
  entry=config['Desktop Entry'];name=entry.get('Name','').strip()
  if (entry.get('Type')!='Application' or not name or len(name)>100
      or any(ord(ch)<32 for ch in name) or entry.getboolean('Hidden',False)
      or entry.getboolean('NoDisplay',False) or entry.getboolean('Terminal',False)
      or 'terminalemulator' in entry.get('Categories','').casefold().split(';')):return None
  words=shlex.split(entry.get('Exec',''))
  if not words:return None
  program=Path(words[0]);launcher=program.name.casefold()
  if (launcher in COMMAND_WRAPPERS or re.fullmatch(r'python[23](?:\.\d+)?',launcher)
      or 'obsidian' in (match[1]+' '+name+' '+launcher).casefold()):return None
  if not program.is_absolute():
   if len(program.parts)!=1:return None
   program=Path('/usr/bin')/program
  if not trusted_package_path(program):return None
  return {'id':app_id,'name':name,'path':path}
 except (OSError,ValueError,KeyError,DesktopEntryError):return None


class Apps:
 def __init__(self,*,reuse=False):
  self.children=[];self.reuse=reuse;self.installs=AppInstalls(self.path_for)
 def path_for(self,app_id):
  if not isinstance(app_id,str) or app_id not in CATALOG:raise ValueError('Choose an application ID from apps.list')
  return Path(CATALOG[app_id][1])
 def list(self):
  installed=[{'id':k,'name':v[0]} for k,v in CATALOG.items() if executable(self.path_for(k))]
  names={app['name'].casefold() for app in installed}
  if trusted_package_path(GIO) and trusted_package_path(SYSTEM_APPLICATIONS,directory=True):
   try: entries=sorted(SYSTEM_APPLICATIONS.glob('*.desktop'))[:512]
   except OSError:entries=[]
   for path in entries:
    app=system_entry('desktop:'+path.stem)
    if app and app['name'].casefold() not in names:
     names.add(app['name'].casefold())
     installed.append({'id':app['id'],'name':app['name']})
  return {'applications':installed,
          'installable':[{'id':k,'name':CATALOG[k][0]} for k in installable() if not executable(self.path_for(k))],
          'browser':'firefox','arbitrary_commands':False}
 def installation(self,args,user,present):
  action=args.get('action')
  fields={'install':{'id'},'install_status':{'id'},'review':{'proposal_id'},'confirm':{'proposal_id','approve'}}
  if action not in fields or set(args)!=fields[action]|{'action'}:raise ValueError('Invalid application installation arguments')
  if action=='review':return self.installs.review(args['proposal_id'])
  if action=='confirm':
   if not user:raise PermissionError('Only the user can approve a software installation')
   return self.installs.confirm(args['proposal_id'],args['approve'])
  app=args['id'];self.path_for(app)
  if action=='install_status':return self.installs.status(app)
  result=self.installs.propose(app,CATALOG[app][0])
  if result['status']=='needs_approval':
   ident=result['proposal_id']
   receipt=present({'type':'window.open','kind':'change','id':'app-'+ident,'title':'Instalar '+CATALOG[app][0],
                    'text':json.dumps({'tool':'apps','id':ident})})
   if not receipt.get('ok'):return {**result,'ok':False,'status':'review_not_displayed','message':'La interfaz no ha confirmado la revisión.'}
  return result
 def running(self,app_id):
  aliases={'obsidian':{'obsidian','md.obsidian.obsidian'},'firefox':{'firefox'},'discord':{'discord'},'code-oss':{'code-oss'},'code':{'code'},'dolphin':{'org.kde.dolphin','dolphin'},'steam':{'steam'},'mpv':{'mpv'},'qview':{'qview','com.interversehq.qview'}}
  expected={'firefox':[Path('/usr/lib/firefox/firefox')],'discord':[USER_HOME/'.config/discord/Discord'],'code-oss':[Path('/usr/lib/code-oss/code-oss')],'code':[Path('/usr/share/code/code')]}.get(app_id,[Path(CATALOG[app_id][1])])
  expected={str(p.resolve()) for p in expected if p.exists()}
  try:rows=json.loads(subprocess.check_output(['/usr/bin/hyprctl','-j','clients'],timeout=2,stderr=subprocess.DEVNULL))
  except (OSError,ValueError,subprocess.SubprocessError):return None
  found=[]
  for row in rows:
   try:
    p=Path('/proc')/str(row['pid'])
    if str(row.get('class','')).casefold() not in aliases.get(app_id,{app_id}) or p.stat().st_uid!=os.getuid() or not row.get('mapped'):continue
    exe=(p/'exe').resolve()
    verified=str(exe) in expected
    if not verified and app_id=='obsidian' and re.fullmatch(r'/usr/lib/electron[0-9]+/electron',str(exe)):
     with (p/'cmdline').open('rb') as stream:
      argv=stream.read(16384).split(b'\0')
      # Electron rewrites argv[0] to its process title once the window is ready.
      entry=b'/usr/lib/obsidian/app.asar'
      verified=argv[:2]==[os.fsencode(exe),entry] or argv[0]==os.fsencode(exe)+b' '+entry
    if verified:found.append(row)
   except OSError:pass
  if len(found)>1:
   try:active=json.loads(subprocess.check_output(['/usr/bin/hyprctl','-j','activewindow'],timeout=1)).get('address')
   except (OSError,ValueError,subprocess.SubprocessError):active=None
   focused=[r for r in found if r.get('address')==active]
   if len(focused)==1:return focused[0]
   raise ValueError('Several existing application windows; choose the intended window instead of launching another')
  if len(found)==1:return found[0]
  return None
 def open(self,app_id,url=None):
  if isinstance(app_id,str) and app_id.startswith('desktop:'):
   entry=system_entry(app_id)
   if not entry or url is not None:raise ValueError('Choose an installed application ID from apps.list and omit extra arguments')
   return self._launch(app_id,[str(GIO),'launch',str(entry['path'])],name=entry['name'])
  if not executable(self.path_for(app_id)):
   if app_id in installable():raise ValueError(f'{CATALOG[app_id][0]} is not installed. Use apps.install if the user requests installation.')
   raise ValueError('Choose an installed application ID from apps.list')
  existing=self.running(app_id) if self.reuse and url is None else None
  if existing:
   current=self.running(app_id)
   if not current or current.get('address')!=existing.get('address') or current.get('pid')!=existing.get('pid'):raise ValueError('Application changed before focus; inspect again')
   address=existing.get('address','')
   if not re.fullmatch('0x[0-9a-fA-F]+',address):raise ValueError('Invalid observed window identity')
   # Explicit application opening may focus that verified window; no input injection.
   r=subprocess.run(['/usr/bin/hyprctl','dispatch','hl.dsp.focus({window="address:'+address+'"})'],capture_output=True,text=True,timeout=2)
   if r.returncode or not r.stdout.strip().startswith('ok'):raise RuntimeError('Application exists but focus was not confirmed')
   try:focused=json.loads(subprocess.check_output(['/usr/bin/hyprctl','-j','activewindow'],timeout=1)).get('address')==address
   except (OSError,ValueError,subprocess.SubprocessError):focused=False
   return {'ok':True,'focus_confirmed':focused,'status':'existing_window_reused','application':app_id,'name':CATALOG[app_id][0],'window_verified':True,'monitor':existing.get('monitor'),'workspace':existing.get('workspace',{}).get('id')}
  program=self.path_for(app_id)
  argv=[str(program)]
  if app_id=='discord':argv.append('--force-renderer-accessibility')
  if url is not None:
   if app_id!='firefox' or not isinstance(url,str) or not 0<len(url)<=2000 or any(ord(c)<32 for c in url):raise ValueError('Only Firefox accepts a public HTTPS URL')
   u=urlsplit(url);h=u.hostname or ''
   if u.scheme!='https' or '.' not in h or ':' in h or h.replace('.','').isdigit() or h.endswith(('.local','.internal','.localhost','.test','.invalid')) or u.username or u.password or u.port not in (None,443):raise ValueError('Use a public HTTPS URL')
   argv.append(url)
  return self._launch(app_id,argv)
 def open_project_editor(self,folder):
  path=Path(folder)
  if not path.is_absolute() or not path.is_dir():raise ValueError('The registered project folder is unavailable')
  for editor in ('code','code-oss'):
   launcher=self.path_for(editor)
   if executable(launcher):return self._launch(editor,[str(launcher),'--new-window',str(path)])
  return {'ok':False,'status':'editor_unavailable','message':'Visual Studio Code or Code OSS is required to open this project.'}
 def _launch(self,app_id,argv,*,name=None):
  env={'HOME':str(USER_HOME),'PATH':'/usr/bin:/bin','LANG':os.environ.get('LANG','C.UTF-8')}
  for key in ('DISPLAY','WAYLAND_DISPLAY','XDG_RUNTIME_DIR','DBUS_SESSION_BUS_ADDRESS','XDG_CONFIG_HOME','XDG_DATA_HOME','XDG_CURRENT_DESKTOP','XDG_SESSION_TYPE','MOZ_ENABLE_WAYLAND'):
   if os.environ.get(key):env[key]=os.environ[key]
  self.children=[p for p in self.children if p.poll() is None]
  child=subprocess.Popen(argv,env=env,stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,start_new_session=True)
  self.children.append(child)
  return {'ok':True,'status':'launch_dispatched','application':app_id,'name':name or CATALOG[app_id][0],'window_verified':False}
