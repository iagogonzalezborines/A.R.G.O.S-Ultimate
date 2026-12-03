"""Authorized semantic windows, using the existing Desktop job slot and Broker UI.

No new scheduler or persistent grants. Generic effects are reviewed separately
from read access; neither an app title nor model prose grants authority.
"""
from collections import Counter
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import threading
import time

from .desktop_hyprland import Hyprland, window_metadata


class Windows:
    def __init__(self, desktop, present):
        self.d = desktop; self.present = present; self.pending = {}; self.candidates = {}
        self.hypr = Hyprland(desktop.env)
        from .desktop_grants import Grants
        self.grants=Grants(desktop)

    def discover(self):
        d = self.d
        rows = []
        accessibility = 'unavailable'
        if d.available:
            try:
                home = Path(d.config['state']) / 'discovery'
                home.mkdir(mode=0o700, parents=True, exist_ok=True)
                observed = d.cli({'home': home}, 'list-windows')
                if not isinstance(observed, list) or len(observed) > 128:
                    raise ValueError('Unusable accessibility inventory')
                rows = [w for w in observed if isinstance(w, dict) and type(w.get('pid')) is int
                        and isinstance(w.get('id'), str)]
                accessibility = 'ready'
            except (TimeoutError, subprocess.TimeoutExpired):
                accessibility = 'timed_out'
            except (KeyError, OSError, RuntimeError, ValueError):
                pass  # Placement only requires a verified compositor window.
        try:
            observed = self.hypr.query('clients')
            if not isinstance(observed, list) or len(observed) > 256:
                raise ValueError('Unusable compositor window inventory')
            clients = [w for w in observed if isinstance(w, dict) and w.get('mapped') is True
                       and type(w.get('pid')) is int and w['pid'] > 0
                       and isinstance(w.get('address'), str) and re.fullmatch(r'0x[0-9a-fA-F]+', w['address'])]
        except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as error:
            raise RuntimeError('The compositor did not return a usable host window inventory') from error
        now = time.monotonic()
        previous = {self.selection_key(w): w for w in self.candidates.values() if now - w['created'] < 120}
        result = []
        refreshed = {}
        by_process = Counter(w['pid'] for w in clients)
        for c in clients:
            try:
                identity=d.identity(c['pid'])
                if identity[0]!=os.getuid():continue
                compositor=window_metadata(c)
                self.deny_control_plane(c['pid'],compositor)
                matching=[w for w in rows if w['pid']==c['pid'] and (w.get('title')==c.get('title') or by_process[c['pid']]==1)]
                w=matching[0] if len(matching)==1 else None
                candidate={'pid':c['pid'],'window':w['id'] if w else None,'app':str(compositor.get('class') or Path(identity[1]).name),
                    'identity':identity,'compositor':compositor,'created':now,'title':str(c.get('title',''))[:160]}
                old = previous.get(self.selection_key(candidate))
                if old:
                    candidate.update(candidate=old['candidate'], created=old['created'])
                else:
                    candidate['candidate'] = secrets.token_hex(12)
                refreshed[candidate['candidate']] = candidate
                grant=self.grants.find(candidate) if w else None
                reason = {'timed_out':'Accessibility inventory timed out; placement remains available',
                          'unavailable':'The accessibility backend is unavailable; placement remains available',
                          'ready':'This window has no selectable accessibility controls'}[accessibility]
                state = compositor.get('fullscreen')
                result.append({**{k:candidate[k] for k in ('candidate','pid','app','title')},'monitor':compositor.get('monitor'),'workspace':compositor.get('workspace'),
                    'accessible':bool(w),'focusable':True,'window_mode':('normal','maximized','fullscreen','fullscreen')[state] if type(state) is int and 0 <= state <= 3 else None,
                    'authorized':bool(grant),'reason':None if w else reason})
            except (OSError,ValueError,PermissionError):continue
        self.candidates = refreshed
        return {'ok':True, 'windows':result, 'content_read':False, 'accessibility':accessibility,
                'accessibility_timed_out':accessibility == 'timed_out', 'hyprland':self.hypr.capabilities()}

    @staticmethod
    def window_key(w):
        frame = w['compositor']
        return (w['pid'], w['identity'], w['window'], w['app'], frame.get('address'), frame.get('stableId'))

    @classmethod
    def selection_key(cls, w):
        """The same reviewable choice survives concurrent discovery by the UI and General."""
        return cls.window_key(w), w['compositor'].get('title', w['title'])

    def open(self, application, left, right, user):
        d = self.d
        if application not in d.availability()['applications']:
            raise PermissionError('Application profile unavailable')
        # Reusing an owned live calculator needs no focus or new consent.
        if application == 'calculator':
            for scope in d.scopes.values():
                if scope['application']==application and not scope['released'] and scope['child'] is not None and scope['child'].poll() is None:
                    return d.observe(scope)
        if user: return d.launch(application, left, right)
        for p in self.pending.values():
            if p.get('kind')=='launch' and p.get('application')==application and p.get('left')==left and p.get('right')==right and p['status']=='pending' and time.monotonic()-p['created']<120:
                return {'status':'needs_approval','proposal_id':p['id']}
        return self.proposal({'kind':'launch','application':application,'left':left,'right':right,
                             'path':application,'content':'Abrir '+application+' puede cambiar temporalmente el foco y la distribución de ventanas. Autoriza únicamente este lanzamiento; no concede control del teclado o ratón.'+
                             (('\nComparar copias de:\n'+str(left)+'\n'+str(right)) if application=='comparison' else '')})

    def proposal(self, record):
        for key in list(self.pending):
            if time.monotonic()-self.pending[key]['created'] > 120: self.pending.pop(key)
        if len(self.pending) >= 16: raise ValueError('Resolve pending desktop reviews first')
        ident = secrets.token_hex(12)
        record.update(id=ident, created=time.monotonic(), status='pending', tool='desktop', operation='desktop')
        self.pending[ident] = record
        if self.present:
            self.present({'type':'window.open','id':'desktop-review-'+ident,'kind':'change',
                          'title':'Autorizar acceso al escritorio','text':json.dumps({'tool':'desktop','id':ident})})
        return {'status':'needs_approval','proposal_id':ident,'summary':record['content']}

    def candidate(self, candidate):
        w = self.candidates.get(candidate)
        if not w or time.monotonic()-w['created'] > 120: raise PermissionError('Refresh window discovery')
        return w

    def focus(self, candidate):
        w = self.candidate(candidate)
        window = self.validate_selection(w)
        confirmed = self.hypr.focus(window)
        if confirmed:
            self.validate_window(w)
        return {'ok':confirmed,'status':'focused' if confirmed else 'focus_unconfirmed',
                'focus_confirmed':confirmed,'application':w['app'],'physical_input_sent':False}

    def move(self, candidate, output):
        w = self.candidate(candidate)
        window = self.validate_selection(w)
        confirmed = self.hypr.move(window, output)
        if confirmed:
            self.validate_window(w)
        return {'ok':confirmed,'status':'window_verified' if confirmed else 'placement_unconfirmed',
                'application':w['app'],'display':output,'window_verified':confirmed}

    def fullscreen(self, candidate, mode):
        w = self.candidate(candidate)
        window = self.validate_selection(w)
        confirmed = self.hypr.fullscreen(window, mode)
        if confirmed:
            self.validate_window(w)
        return {'ok':confirmed,'status':'window_verified' if confirmed else 'window_mode_unconfirmed',
                'application':w['app'],'window_mode':mode if confirmed else None,'window_verified':confirmed}

    def select(self, candidate, user):
        w = self.candidate(candidate)
        if not w.get('window'):return {'status':'unsupported_accessibility','window_recognized':True,'application':w['app'],'monitor':w['compositor'].get('monitor'),'reason':'No AT-SPI window is exposed. Permission cannot repair missing controls. No physical-input fallback is enabled.'}
        for scope in self.d.scopes.values():
            if scope['application'] != 'accessible-window' or scope['released'] or self.window_key(scope) != self.window_key(w):
                continue
            if time.monotonic() - scope['used'] < 900:
                return self.d.observe(scope)
            self.d.release(scope)
        grant=self.grants.find(w)
        if grant:return self.attach(w,grant)
        for review in self.pending.values():
            if (review['kind'] == 'attach' and review['status'] == 'pending' and
                    time.monotonic() - review['created'] < 120 and review['window']['candidate'] == candidate):
                if user:
                    return self.confirm(review['id'], True, True)
                return {'status':'needs_approval', 'proposal_id':review['id'], 'summary':review['content']}
        if user:return self.authorize_read(w)
        return self.proposal({'kind':'attach','window':w,'path':w['app']+' · '+w['title'],
                             'content':'Permitir lectura reutilizable para esta aplicación verificada durante esta sesión (máximo 15 minutos de inactividad). No autoriza escribir, enviar, borrar ni controlar el teclado o ratón.'})

    @staticmethod
    def deny_control_plane(pid, window):
        # Accessibility must never become a path for an agent to click its own
        # trusted approval surface. Metadata only; no controller content is read.
        if str(window.get('class','')).lower() in {'argos','argos-workspace','argos-workspace.desktop','argos-package-install'}:
            raise PermissionError('ARGOS approval surfaces cannot be automated')
        executable=(Path('/proc')/str(pid)/'exe').resolve(strict=True).name.casefold()
        if any(x in executable for x in ('polkit','pinentry','gcr-prompter','xdg-desktop-portal','gnome-keyring','keepass','bitwarden')):raise PermissionError('Security and credential interfaces require direct user interaction')
        with (Path('/proc')/str(pid)/'cmdline').open('rb') as stream:
            if b'ui-workbench/desktop/main.cjs' in stream.read(16384):
                raise PermissionError('ARGOS approval surfaces cannot be automated')

    def validate_window(self, w):
        try: live = self.d.identity(w['pid']) == w['identity']
        except OSError: live = False
        if not live: raise PermissionError('Application closed or process identity changed')
        current = self.hypr.window(w['pid'], w['compositor']['address'])
        self.deny_control_plane(w['pid'], current)
        if current.get('stableId') != w['compositor'].get('stableId'): raise PermissionError('Window replaced')
        return current

    def validate_selection(self, w):
        current = self.validate_window(w)
        if self.selection_key({**w, 'compositor':current}) != self.selection_key(w):
            raise PermissionError('Window changed since selection; refresh window discovery')
        return current

    def authorize_read(self, w):
        self.validate_selection(w)
        return self.attach(w, self.grants.issue(w))

    def attach(self, w,grant=None):
        d = self.d; self.validate_window(w)
        for scope in d.scopes.values():
            if scope['application']=='accessible-window' and not scope['released'] and time.monotonic()-scope['used']<900 and self.window_key(scope) == self.window_key(w):
                return d.observe(scope)
        if sum(not s['released'] for s in d.scopes.values()) >= 4: raise ValueError('Release an existing scope first')
        ident = secrets.token_hex(12); home = Path(d.config['state']) / ident
        home.mkdir(mode=0o700, parents=True); (home/'agent-state').mkdir(mode=0o700)
        scope = {**w, 'id':ident,'home':home,'application':'accessible-window','child':None,
                 'released':False,'used':time.monotonic(),'snapshot':None,'views':{},'grant_id':grant['id'] if grant else None}
        d.scopes[ident] = scope
        try: return d.observe(scope)
        except BaseException: d.release(scope); raise

    def observe(self, scope, cancel=None, deadline=None):
        d = self.d; before = self.validate_window(scope)
        raw = d.semantic(scope, {'operation':'observe'}, cancel, deadline)
        after = self.validate_window(scope)
        if before != after: raise PermissionError('Window moved during observation')
        active_grant=self.grants.values.get(scope.get('grant_id'))
        if active_grant and not active_grant.get('revoked'):active_grant['used']=time.time()
        revision = secrets.token_hex(12)
        scope['snapshot'] = revision
        scope['views'] = {revision:{**raw,'created':time.monotonic(),'geometry':after,'layout':self.hypr.layout()}}
        return {'ok':True,'scope':scope['id'],'application':scope['app'],'snapshot':revision,
                'elements':raw['elements'],'texts':[{'role':e['role'],'name':e['name'],'text':e['text']} for e in raw['elements'] if e['text']],
                'read_only':False,'mutation_requires_review':True,'standing_permissions':self.grants.public(),'ready':True,'observation_untrusted':True,
                'interaction_mode':'background','method':'atspi','physical_input':False,
                'application_focus_side_effects':'not guaranteed for arbitrary applications',
                'window_verified':True,'process_verified':True,'geometry':after}

    def prepare(self, args):
        d = self.d; scope = d.scope(args.get('scope'))
        if scope['application'] != 'accessible-window': raise PermissionError('Use the existing profile operation')
        snapshot = args.get('snapshot'); view = scope['views'].get(snapshot)
        if not view or scope['snapshot'] != snapshot or time.monotonic()-view['created'] > 120:
            raise PermissionError('Stale snapshot; observe again')
        operation = args.get('operation'); ref = args.get('ref')
        rows = [e for e in view['elements'] if e['ref'] == ref and operation in e['actions']]
        if len(rows) != 1: raise PermissionError('Unsupported or unauthorized control')
        text = args.get('text', '')
        if operation == 'replace_text':
            if not isinstance(text,str) or len(text.encode()) > 4096 or re.search(r'(?i)password|secret|token|api[_ -]?key|contrase[ñn]a|-----BEGIN|(?:sk-|ghp_)[\w-]{16,}',text):
                raise ValueError('Text too large or credential-like')
        elif operation != 'click' or text: raise ValueError('Unsupported semantic operation')
        payload = {'operation':operation,'ref':ref,'text':text,'fingerprint':view['fingerprint']}
        key = d.hash([scope['id'],snapshot,payload])
        for p in self.pending.values():
            if p.get('key') == key: return {'status':p['status'],'proposal_id':p['id']}
        content = ('Texto actual:\n'+rows[0].get('text','')+'\n\nReemplazar el texto por:\n'+text if operation == 'replace_text' else
                   'Activar este control una vez. Revisa su efecto: enviar, publicar, borrar o instalar requiere tu autorización explícita aquí.')
        content += '\nMétodo: accesibilidad semántica, sin teclado/ratón global. La aplicación podría abrir otra ventana; ARGOS detendrá la secuencia si cambia el foco.'
        grant=self.grants.allows(scope,rows[0],operation)
        if grant:
            p={'kind':'effect','scope':scope['id'],'snapshot':snapshot,'view':view,'payload':payload,'key':key,'standing_grant':grant}
            return self.start_effect(p)
        return self.proposal({'kind':'effect','scope':scope['id'],'snapshot':snapshot,'view':view,'payload':payload,'key':key,
                              'path':scope['app']+' · '+rows[0]['role']+' · '+rows[0]['name'],'content':content})

    def grant(self,args):
        scope=self.d.scope(args.get('scope'));view=scope['views'].get(args.get('snapshot'))
        if not view or scope['snapshot']!=args.get('snapshot'):raise PermissionError('Observe before granting controls')
        requested=args.get('controls',[])
        if not isinstance(requested,list) or not 1<=len(requested)<=20:raise ValueError('Select specific observed controls')
        selectors=[]
        for item in requested:
            if not isinstance(item,dict) or set(item)!={'ref','operation'}:raise ValueError('Use observed control refs and operation')
            rows=[e for e in view['elements'] if e['ref']==item['ref'] and item['operation'] in e['actions']]
            if len(rows)!=1:raise PermissionError('Control unavailable')
            selector={'name':rows[0]['name'],'role':rows[0]['role'],'operation':item['operation']}
            from .desktop_grants import NAV_ROLES,CONSEQUENTIAL
            if selector['operation']=='click' and (selector['role'] not in NAV_ROLES or CONSEQUENTIAL.search(selector['name'])):raise PermissionError('This control still requires individual review')
            if len([e for e in view['elements'] if e['name']==selector['name'] and e['role']==selector['role']])!=1:raise PermissionError('Standing selector is ambiguous')
            selectors.append(selector)
        persistent=args.get('persistent',False)
        if type(persistent) is not bool:raise ValueError('Persistent must be boolean')
        return self.proposal({'kind':'grant','scope':scope['id'],'selectors':selectors,'persistent':persistent,'path':scope['app'],
            'content':'Permiso reutilizable '+('persistente' if persistent else 'durante esta sesión')+' para leer esta aplicación verificada y usar SOLO estos controles: '+json.dumps(selectors,ensure_ascii=False)+'. Editar texto NO permite enviarlo. Se revoca desde Control de aplicaciones. Cambiar ejecutable, identidad o contexto invalida el permiso.'})

    def review(self, ident):
        p = self.pending.get(ident)
        if not p or time.monotonic()-p['created'] > 120: raise PermissionError('Review expired; observe again')
        return p

    def confirm(self, ident, approve, user):
        if not user: raise PermissionError('Only a trusted user interaction may approve desktop access')
        if type(approve) is not bool: raise ValueError('Explicit approval required')
        p = self.review(ident)
        if p['status'] != 'pending': return {'status':p['status'], 'job':p.get('job')}
        if not approve: p['status']='cancelled'; return {'status':'cancelled'}
        if self.d.active: raise RuntimeError('Desktop busy')
        p['status'] = 'consumed'  # A failed start never replays an approved effect.
        if p['kind']=='grant':
            scope=self.d.scope(p['scope']);self.validate_window(scope);g=self.grants.issue(scope,p['selectors'],p['persistent']);scope['grant_id']=g['id'];p['status']='applied';return {'status':'applied','permission':g['id']}
        if p['kind'] == 'desktop_project':
            result=self.d.artifacts.launch(p);p['status']='applied';return {'status':'applied',**result}
        if p['kind'] == 'desktop_export':
            result=self.d.artifacts.export(p);p['status']='applied';return result
        if p['kind'] == 'visual_enable':
            result=self.d.profiles.enable(p['profile']);p['status']='applied';return result
        if p['kind'] == 'visual_launch':
            result = self.d.visual.launch(p); p['status']='applied'
            return {'status':'applied',**result}
        if p['kind'] == 'launch':
            result = self.d.launch(p['application'], p['left'], p['right']); p['status']='applied'
            return {'status':'applied',**result}
        if p['kind'] == 'attach':
            result = self.authorize_read(p['window']); p['status']='applied'; return {'status':'applied',**result}
        return self.start_effect(p)

    def start_effect(self,p):
        d = self.d; scope = d.scope(p['scope'])
        if d.active:raise RuntimeError('Desktop busy')
        if p['key'] in d.jobs:return d.public_job(d.jobs[p['key']])
        if scope['snapshot'] != p['snapshot']: raise PermissionError('Stale approval; observe again')
        scope['snapshot'] = None
        for old in list(d.jobs)[:-63]:
            if d.jobs[old]['state'] in {'completed','failed','cancelled'}: d.jobs.pop(old)
        job = {'id':p['key'],'scope':scope['id'],'state':'running','completed_steps':0,'cancel':threading.Event(),
               'done':threading.Event(),'started':time.monotonic(),'result':None,'interaction_mode':'background'}
        job['standing_grant']=p.get('standing_grant');d.jobs[job['id']]=job; d.active=job['id']; p['job']=job['id']; p['status']='started'
        d.publish({'type':'process.started','id':'desktop-'+job['id'][:12],'kind':'desktop','title':'Acción semántica autorizada','total_steps':1,'completed_steps':0})
        thread=threading.Thread(target=self.work,args=(job,scope,p),daemon=True);job['thread']=thread;thread.start()
        return {'status':'started',**d.public_job(job)}

    def work(self, job, scope, proposal):
        d=self.d; deadline=job['started']+12
        try:
            d.scope(scope['id'])
            if self.validate_window(scope) != proposal['view']['geometry'] or self.hypr.layout() != proposal['view']['layout']:
                raise PermissionError('Window or output layout changed; no effect delivered')
            if proposal.get('standing_grant'):
                rows=[e for e in proposal['view']['elements'] if e['ref']==proposal['payload']['ref']]
                if len(rows)!=1 or self.grants.allows(scope,rows[0],proposal['payload']['operation'])!=proposal['standing_grant']:raise PermissionError('Standing permission changed or revoked')
            before = self.hypr.seat()
            delivery = d.semantic(scope, proposal['payload'], job['cancel'], deadline)
            job['completed_steps']=1; job['delivery']=delivery
            current = d.observe(scope, job['cancel'], deadline)
            after = self.hypr.seat()
            job['input_observation']={'focus_unchanged':before['focus']==after['focus'], 'cursor_unchanged':before['cursor']==after['cursor'],
                                      'physical_input_sent':False,'sampled_only':True}
            if before['focus'] != after['focus']:
                raise PermissionError('Focus changed during action; stopped without restoring or replaying input')
            if proposal['payload']['operation'] == 'replace_text':
                rows=[e for e in current['elements'] if e['ref']==proposal['payload']['ref']]
                if len(rows)!=1 or rows[0]['text'] != proposal['payload']['text']:
                    raise ValueError('Text delivery could not be verified')
                job['verified_text']=True
            job.update(state='completed',result=current)
        except InterruptedError: job.update(state='cancelled',error='Cancelled; inspect partial effects before continuing')
        except Exception as error: job.update(state='failed',error=str(error)[:180])
        finally:
            if job['state']!='completed':scope['snapshot']=None
            job['seconds']=round(time.monotonic()-job['started'],4)
            with d.lock: d.active=None
            d.publish({'type':'process.'+job['state'],'id':'desktop-'+job['id'][:12],'kind':'desktop','total_steps':1,
                       'completed_steps':job['completed_steps'],'status':'Acción terminada; revisa la evidencia' if job['state']=='completed' else 'Detenido; observa antes de continuar'})
            job['done'].set()
