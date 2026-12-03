"""Reviewed installation of supported desktop apps through the native package manager."""
import fcntl
import os
from pathlib import Path
import secrets
import subprocess
import threading

from .machine import PILOT


PACKAGES = {app: 'extra/'+package for app, package in {
    'obsidian':'obsidian', 'calculator':'gnome-calculator', 'firefox':'firefox', 'discord':'discord',
    'dolphin':'dolphin', 'mpv':'mpv', 'krita':'krita', 'blender':'blender', 'vlc':'vlc'}.items()}
NATIVE_TOOLS = ('/usr/bin/pacman','/usr/bin/sudo','/usr/bin/alacritty','/usr/bin/flock')


def executable(path):
    return path.is_file() and os.access(path, os.X_OK)


def installable():
    return list(PACKAGES) if all(executable(Path(path)) for path in NATIVE_TOOLS) else []


class AppInstalls:
    def __init__(self, path_for, private=None):
        self.path_for = path_for
        self.private = Path(private) if private else PILOT/'private'
        self.lock = threading.RLock()
        self.reviews = {}
        self.terminals = {}

    def lock_path(self, app):
        return self.private/('install-'+app+'.lock')

    def active(self, app):
        child = self.terminals.get(app)
        if child is not None and child.poll() is None:
            return True
        # The terminal can outlive ARGOS. Observe its per-app kernel lock.
        try:
            with self.lock_path(app).open('rb') as lock:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except FileNotFoundError:
            pass
        except BlockingIOError:
            return True
        return False

    def status(self, app):
        path = self.path_for(app)
        receipt = {'ok':True,'application':app,'installed':executable(path)}
        if receipt['installed']:
            if app in PACKAGES and executable(Path('/usr/bin/pacman')):
                package = PACKAGES[app].split('/')[1]
                try:
                    query = subprocess.run(['/usr/bin/pacman','-Q','--',package], capture_output=True, text=True, timeout=1)
                except (OSError, subprocess.TimeoutExpired):
                    pass  # Version metadata is optional once the launcher has been verified.
                else:
                    if query.returncode == 0:
                        receipt['package'] = query.stdout.strip()
            return {**receipt,'status':'installed'}
        with self.lock:
            if app in PACKAGES and self.active(app):
                return {**receipt,'status':'awaiting_system_install'}
            review = self.reviews.get(app)
            if review and review['state']=='pending':
                return {**receipt,'status':'needs_approval','proposal_id':review['id']}
        if Path('/var/lib/pacman/db.lck').exists():
            return {**receipt,'status':'package_manager_busy','message':'Pacman tiene una transacción abierta. El destino no está confirmado.'}
        return {**receipt,'status':'not_installed'}

    def propose(self, app, name):
        with self.lock:
            status = self.status(app)
            if status['status'] not in {'not_installed','needs_approval'}:
                return status
            if app not in installable():
                raise ValueError('Choose an installable application from apps.list')
            if status['status'] != 'needs_approval':
                package = PACKAGES[app]
                plan = subprocess.run(['/usr/bin/pacman','-Sp','--print-format','%r/%n %v','--',package],
                                      capture_output=True,text=True,timeout=6)
                if plan.returncode or not plan.stdout.strip():
                    raise ValueError('Pacman no pudo resolver el paquete y sus dependencias en los repositorios configurados.')
                summary = '\n'.join(plan.stdout.splitlines()[:30])
                self.reviews[app] = {'id':secrets.token_hex(16),'tool':'apps','operation':'install_app',
                    'application':app,'path':name,'state':'pending',
                    'content':f'Paquete del sistema: {package}\n{summary}\nPacman mostrará la transacción y solicitará tu confirmación en una terminal.'}
            return {'ok':True,'name':name,'application':app,'status':'needs_approval','proposal_id':self.reviews[app]['id']}

    def review(self, ident):
        with self.lock:
            for row in self.reviews.values():
                if row['id']==ident:
                    return dict(row)
        raise ValueError('La revisión ha caducado. Solicita de nuevo la instalación.')

    def confirm(self, ident, approve):
        if type(approve) is not bool:
            raise ValueError('Se necesita una decisión explícita')
        with self.lock:
            app = self.review(ident)['application']
            row = self.reviews[app]
            if row['state']=='cancelled':
                return {'ok':True,'application':app,'status':'cancelled'}
            if row['state']!='pending':
                return self.status(app)
            if not approve:
                row['state']='cancelled'
                return {'ok':True,'application':app,'status':'cancelled'}
            status = self.status(app)
            if status['status'] in {'installed','awaiting_system_install'}:
                row['state']=status['status']
                return status
            if Path('/var/lib/pacman/db.lck').exists():
                raise ValueError('Pacman está ocupado. Espera a que termine antes de confirmar.')
            # The human reviews dependencies and authenticates in the OS terminal.
            args=['/usr/bin/alacritty','--class','argos-package-install','--title','ARGOS · '+row['path'],
                  '-e','/usr/bin/flock','-n','-F',str(self.lock_path(app)),
                  '/usr/bin/sudo','/usr/bin/pacman','-S','--needed','--',PACKAGES[app]]
            self.terminals[app]=subprocess.Popen(args,stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,
                                                  stderr=subprocess.DEVNULL,start_new_session=True)
            row['state']='submitted'
            return self.status(app)
