"""User-directed Discord UI operations; no account API, tokens or autonomous polling.

Shares Desktop's one action slot and the user's persistent messaging permission.
General composes from its native conversation, not a one-utterance grammar gate.
A durable request receipt is reserved before any possible effect.
"""
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import threading
import time

from .machine import PILOT, USER_HOME


def command(text):
    """Complete explicit commands only; quoted content is never interpreted as an action."""
    if not isinstance(text, str): return None
    text = text.strip()
    text = re.sub(r'^(?:argos[, :]\s*)', '', text, flags=re.I)
    text = re.sub(r'^(?:please\s+|por favor[, ]\s*|(?:can|could|would)\s+you\s+|puedes\s+)', '', text, flags=re.I)
    suffix = r'(?:\s+(?:on|in|en|por)\s+discord)'
    patterns = [
        r'(?:send|write)\s+(?:a\s+)?message\s+to\s+(?P<recipient>.+?)'+suffix+r'\s+(?:saying|that\s+says|with\s+the\s+text)\s+(?P<text>.+)',
        r'(?:send|write)\s+(?P<recipient>.+?)\s+(?:a\s+)?message'+suffix+r'\s+(?:saying|that\s+says)\s+(?P<text>.+)',
        r'tell\s+(?P<recipient>.+?)'+suffix+r'\s+(?P<text>.+)',
        r'(?:dile\s+a|dile|di\s+a)\s+(?P<recipient>.+?)'+suffix+r'\s+que\s+(?P<text>.+)',
        r'(?:env[ií]a|manda|escribe)\s+(?:un\s+)?mensaje\s+a\s+(?P<recipient>.+?)'+suffix+r'\s+(?:diciendo|que\s+diga|con\s+el\s+texto|:)\s*(?P<text>.+)',
        r'(?:dile\s+a|dile|di\s+a)\s+(?P<recipient>.+?)\s+que\s+(?P<text>.+?)'+suffix+r'[.!?]?',
        r'(?:send|write)\s+(?:a\s+)?message\s+to\s+(?P<recipient>.+?)\s+(?:saying|that\s+says)\s+(?P<text>.+?)'+suffix+r'[.!?]?',
    ]
    for pattern in patterns:
        match = re.fullmatch(pattern, text, re.I | re.S)
        if match:
            values = match.groupdict(); body = values['text'].strip()
            quoted=len(body)>1 and (body[0],body[-1]) in {('"','"'),("'","'"),('«','»'),('“','”')}
            if quoted:body=body[1:-1]
            elif re.search(r'(?i)\b(?:and\s+(?:then\s+)?(?:tell|send|open|delete)|y\s+(?:luego\s+)?(?:dile|env[ií]a|abre|borra))\b',body):return None
            return {'action':'discord_send','recipient':values['recipient'].strip(),'text':body}
    match = re.fullmatch(r'(?:find|open|show|busca|abre|muestra)\s+(?:(?:the\s+)?conversation\s+(?:with\s+)?|(?:la\s+)?conversaci[oó]n\s+(?:con\s+)?|a\s+)?(?P<recipient>.+?)'+suffix+r'[.!?]?', text, re.I)
    if match: return {'action':'discord_find','recipient':match['recipient'].strip()}
    return None


def validate(values):
    action = values.get('action')
    if action not in {'discord_find','discord_send'} or set(values)-{'action','recipient','text'}:
        raise ValueError('Unsupported Discord operation')
    recipient=values.get('recipient')
    if not isinstance(recipient,str) or not 1<=len(recipient.strip())<=80 or any(ord(c)<32 for c in recipient) or recipient!=recipient.strip():
        raise ValueError('Specify one Discord recipient')
    if action=='discord_find':
        if 'text' in values:raise ValueError('Finding a conversation does not send text')
        return
    body=values.get('text')
    if not isinstance(body,str) or not body.strip() or len(body)>2000 or len(body.encode())>6000 or any(ord(c)<32 and c not in '\n\t' for c in body) or body.lstrip().startswith('/'):
        raise ValueError('Use a nonempty message up to 2000 characters / 6000 UTF-8 bytes; slash commands are not messages')
    if re.search(r'(?i)-----BEGIN|(?:sk-|ghp_)[\w-]{16,}|(?:password|api[_ -]?key|access[_ -]?token)\s*[:=]',body):
        raise ValueError('Credential-like messages require direct user handling')


class Backend:
    """Fixed Discord window, semantic navigation and explicitly foreground paste/Enter.

    There is deliberately no generic host keyboard/clipboard endpoint for the model.
    Every shortcut is addressed to the revalidated Discord window, not the active app.
    """
    def __init__(self,desktop): self.d=desktop

    def open(self):
        try:return self.target()
        except PermissionError:
            rows=[w for w in self.d.access.hypr.query('clients') if str(w.get('class','')).casefold()=='discord' and w.get('mapped')]
            if rows:raise  # Ambiguity is never solved by launching another window.
        from .apps import Apps
        Apps(reuse=True).open('discord')
        for _ in range(40):
            self.guard()
            try:return self.target()
            except PermissionError:time.sleep(.1)
        raise RuntimeError('Discord launch requested but its window is not available')

    def guard(self):
        if getattr(self,'cancel',None) is not None and self.cancel.is_set():raise InterruptedError('Discord request cancelled')
        if time.monotonic()>getattr(self,'deadline',float('inf')):raise TimeoutError('Discord operation deadline exceeded; inspect before continuing')

    def target(self):
        expected=(USER_HOME/'.config/discord/Discord').resolve()
        rows=[]
        for w in self.d.access.hypr.query('clients'):
            if str(w.get('class','')).casefold()!='discord' or not w.get('mapped'):continue
            identity=self.d.identity(w['pid'])
            if identity[0]!=os.getuid() or Path(identity[1]).resolve()!=expected:continue
            rows.append({**w,'identity':identity})
        if len(rows)!=1:raise PermissionError('Open one Discord window; recipient control is unavailable or ambiguous')
        return rows[0]

    def check(self,target):
        self.guard()
        current=self.target()
        if any(current.get(k)!=target.get(k) for k in ('pid','address','stableId','identity')):
            raise PermissionError('Discord window changed; no effect replayed')
        if not re.fullmatch(r'0x[0-9a-fA-F]+',current.get('address','')):raise PermissionError('Invalid Discord window address')
        return current

    def ui(self,target,operation,**values):
        self.check(target)
        from .desktop import run_json
        return run_json(['/usr/bin/python3',str(PILOT/'desktop/discord_ui.py'),str(target['pid'])],self.d.env,
                        timeout=2,input_data=json.dumps({'operation':operation,**values},ensure_ascii=False).encode(),
                        cancel=getattr(self,'cancel',None),deadline=getattr(self,'deadline',None))

    def shortcut(self,target,key):
        self.check(target)
        if key not in {'paste','send'}:raise ValueError('Unsupported Discord shortcut')
        address=target['address'];mods='CTRL' if key=='paste' else '';symbol='v' if key=='paste' else 'Return'
        result=subprocess.run(['/usr/bin/hyprctl','dispatch',f'hl.dsp.send_shortcut({{mods="{mods}",key="{symbol}",window="address:{address}"}})'],
                              env=self.d.env,stdin=subprocess.DEVNULL,capture_output=True,timeout=2)
        if result.returncode or not result.stdout.strip().startswith(b'ok'):raise RuntimeError('Discord shortcut delivery is uncertain; inspect without resending')

    def paste(self,target,recipient,text,search=False):
        self.check(target)
        result=subprocess.run(['/usr/bin/hyprctl','dispatch',f'hl.dsp.focus({{window="address:{target["address"]}"}})'],
                              env=self.d.env,stdin=subprocess.DEVNULL,capture_output=True,timeout=2)
        if result.returncode or not result.stdout.strip().startswith(b'ok') or self.d.access.hypr.query('activewindow').get('address')!=target['address']:
            raise PermissionError('Discord foreground focus was not verified; nothing pasted')
        self.ui(target,'focus_search' if search else 'focus_composer',recipient=recipient)
        self.check(target)
        proc=subprocess.Popen(['/usr/bin/wl-copy','--foreground','--type','text/plain;charset=utf-8'],env=self.d.env,
                              stdin=subprocess.PIPE,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,start_new_session=True)
        try:
            proc.stdin.write(text.encode());proc.stdin.close()
            for _ in range(15):
                if proc.poll() is not None:raise RuntimeError('Discord clipboard ownership unavailable')
                got=subprocess.run(['/usr/bin/wl-paste','--no-newline','--type','text/plain;charset=utf-8'],env=self.d.env,
                                   stdin=subprocess.DEVNULL,capture_output=True,timeout=1)
                if got.returncode==0 and got.stdout==text.encode():break
                time.sleep(.02)
            else:raise RuntimeError('Message clipboard preparation unconfirmed')
            # Recheck recipient AND focused widget after preparing the clipboard.
            self.ui(target,'check_search' if search else 'check_composer',recipient=recipient,expected='')
            self.shortcut(target,'paste')
            for _ in range(20):
                state=self.ui(target,'state',recipient=recipient)
                if state.get('search' if search else 'draft')==text:return
                time.sleep(.025)
            raise RuntimeError('Discord did not retain the exact text; no Enter sent')
        finally:
            if proc.poll() is None:proc.terminate()
            try:proc.wait(timeout=1)
            except subprocess.TimeoutExpired:proc.kill();proc.wait()

    def find(self,target,recipient):
        result=self.ui(target,'find',recipient=recipient)
        if result.get('status')=='search_required':
            self.paste(target,recipient,recipient,search=True)
            for _ in range(20):
                result=self.ui(target,'choose',recipient=recipient)
                if result.get('status')!='waiting':break
                time.sleep(.05)
        resolved=result.get('recipient',recipient)
        for _ in range(20):
            state=self.ui(target,'state',recipient=resolved)
            if state.get('recipient_verified'):return {**state,'resolved_recipient':resolved}
            time.sleep(.05)
        raise PermissionError(result.get('reason') or 'No unique matching Discord conversation; nothing sent')

    def send(self,target,recipient,text,cancel,submitting):
        resolved=self.find(target,recipient)
        recipient=resolved.get('resolved_recipient',recipient)
        before=self.ui(target,'state',recipient=recipient)
        if before.get('draft'):raise PermissionError('Discord already contains a draft; it was preserved')
        if cancel.is_set():raise InterruptedError('Discord request cancelled')
        self.paste(target,recipient,text)
        before=self.ui(target,'check_composer',recipient=recipient,expected=text)
        if cancel.is_set():raise InterruptedError('Message remains as a draft; no Enter sent')
        submitting()  # Durable uncertainty fence BEFORE the single Enter delivery.
        self.shortcut(target,'send')
        for _ in range(35):
            if cancel.is_set():break
            state=self.ui(target,'verify',recipient=recipient,expected=text,before=before.get('message_refs',[]))
            if state.get('new_message_observed') and state.get('draft')=='':
                return {'ok':True,'status':'message_observed','recipient':recipient,'new_message_observed':True,
                        'server_delivery_verified':False,'verification':'New matching message in the same conversation; composer empty'}
            time.sleep(.06)
        return {'ok':False,'status':'send_unconfirmed','recipient':recipient,'replay_allowed':False,
                'error':'Enter was attempted; message delivery is unconfirmed. Inspect Discord; do not resend automatically.'}


class Discord:
    def __init__(self,desktop):
        self.d=desktop;self.backend=Backend(desktop)
        self.path=Path(desktop.config.get('state','/nonexistent'))/'discord-receipts.json'
    def available(self):
        return self.d.config.get('discord_messages') is True and all(Path(p).is_file() for p in
            ('/usr/bin/discord','/usr/bin/hyprctl','/usr/bin/wl-copy','/usr/bin/wl-paste',PILOT/'desktop/discord_ui.py'))
    def receipts(self):
        if not self.path.exists():return {}
        if self.path.is_symlink() or self.path.stat().st_mode&0o077:raise PermissionError('Unsafe Discord receipt journal')
        value=json.loads(self.path.read_text())
        if not isinstance(value,dict) or len(value)>1000:raise ValueError('Discord receipt journal requires inspection')
        return value
    def save(self,values):
        self.path.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
        tmp=self.path.with_name(self.path.name+'.'+secrets.token_hex(6)+'.tmp')
        with tmp.open('x') as stream:
            os.chmod(tmp,0o600);json.dump(values,stream);stream.flush();os.fsync(stream.fileno())
        tmp.replace(self.path)
        fd=os.open(self.path.parent,os.O_RDONLY|os.O_DIRECTORY)
        try:os.fsync(fd)
        finally:os.close(fd)
    def start(self,values,request_id=None):
        aliases=self.d.config.get('discord_recipient_aliases',{})
        if isinstance(aliases,dict) and isinstance(values.get('recipient'),str):
            canonical=next((v for k,v in aliases.items() if isinstance(k,str) and k.casefold()==values['recipient'].casefold()),None)
            if isinstance(canonical,str):values={**values,'recipient':canonical}
        validate(values)
        if not self.available() or self.d.closed:raise PermissionError('Discord message control is not enabled')
        if not isinstance(request_id,str) or not re.fullmatch('[a-f0-9]{32}',request_id):raise PermissionError('A trusted current user request is required')
        from .desktop import digest
        fingerprint=digest(values);key='discord-'+request_id
        with self.d.lock:
            ledger=self.receipts() if values['action']=='discord_send' else {}
            if request_id in ledger:
                previous=ledger[request_id]
                if previous['fingerprint']!=fingerprint:raise PermissionError('Request identity already belongs to a different message')
                if key in self.d.jobs:return self.d.public_job(self.d.jobs[key])
                return {'ok':previous.get('ok',False),'status':previous['status'],'job':key,'duplicate':True,'replay_allowed':False}
            if key in self.d.jobs:return self.d.public_job(self.d.jobs[key])
            if self.d.active:raise RuntimeError('Desktop is busy; this Discord request has not been admitted')
            if len(ledger)>=1000:raise RuntimeError('Discord receipt journal full; inspect it before accepting another message')
            if values['action']=='discord_send':
                ledger[request_id]={'fingerprint':fingerprint,'status':'reserved','time':time.time()};self.save(ledger)
            for old in list(self.d.jobs)[:-63]:
                if self.d.jobs[old]['state'] in {'completed','failed','cancelled'}:self.d.jobs.pop(old)
            job={'id':key,'scope':None,'state':'running','completed_steps':0,'started':time.monotonic(),
                 'cancel':threading.Event(),'done':threading.Event(),'interaction_mode':'foreground_discord','result':None}
            self.d.jobs[key]=job;self.d.active=key
            thread=threading.Thread(target=self.work,args=(job,dict(values),request_id),daemon=True);job['thread']=thread;thread.start()
        # Fast operations return their actual terminal evidence in the same MCP
        # call. Never hold the Desktop lock while the worker finishes.
        job['done'].wait(.75)
        return self.d.public_job(job)
    def work(self,job,values,request_id):
        submitting=False
        def fence():
            nonlocal submitting
            if job['cancel'].is_set():raise InterruptedError('Discord send cancelled before Enter')
            with self.d.lock:
                ledger=self.receipts();ledger[request_id]['status']='submitting';self.save(ledger)
            submitting=True
        self.d.publish({'type':'process.started','id':job['id'],'kind':'desktop','title':'Discord','total_steps':1,'completed_steps':0})
        try:
            if job['cancel'].is_set():raise InterruptedError('Discord request cancelled')
            self.backend.cancel=job['cancel'];self.backend.deadline=job['started']+15
            target=self.backend.open()
            if values['action']=='discord_send':result=self.backend.send(target,values['recipient'],values['text'],job['cancel'],fence)
            else:
                self.backend.find(target,values['recipient'])
                result={'ok':True,'status':'conversation_opened','recipient':values['recipient'],'message_sent':False}
            job.update(state='completed' if result['ok'] else 'failed',result=result,completed_steps=1 if result['ok'] else 0)
        except Exception as error:
            job.update(state='cancelled' if isinstance(error,InterruptedError) else 'failed',
                result={'ok':False,'status':'send_unconfirmed' if submitting else 'not_sent','replay_allowed':False,'error':str(error)[:220]})
        finally:
            if values['action']=='discord_send':
                try:
                    with self.d.lock:
                        ledger=self.receipts();ledger[request_id].update(status=job['result']['status'],ok=job['result']['ok']);self.save(ledger)
                except Exception:job.update(state='failed',result={'ok':False,'status':'receipt_uncertain','replay_allowed':False})
            job['seconds']=round(time.monotonic()-job['started'],4)
            with self.d.lock:
                if self.d.active==job['id']:self.d.active=None
            self.d.publish({'type':'process.'+job['state'],'id':job['id'],'kind':'desktop','total_steps':1,'completed_steps':job['completed_steps']})
            job['done'].set()
