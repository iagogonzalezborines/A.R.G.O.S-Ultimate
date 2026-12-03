"""Real clipboard/targeted-keyboard acceptance against an offline GTK fixture.

Never connects to Discord or loads a user's account. Run manually, not at startup.
"""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time


def fixture(folder):
    import gi
    gi.require_version('Gtk','3.0');gi.require_version('Atk','1.0')
    from gi.repository import Gtk, GLib, Atk, Gdk
    GLib.set_prgname('Discord');GLib.set_application_name('Discord')
    window=Gtk.Window(title='ARGOS · offline Discord fixture');window.set_default_size(620,360)
    box=Gtk.Box(orientation=Gtk.Orientation.VERTICAL,spacing=12);window.add(box)
    link=Gtk.LinkButton.new_with_label('about:blank','remi (direct message)')
    link.connect('activate-link',lambda *_:True);box.pack_start(link,False,False,0)
    outbox=Gtk.Box(orientation=Gtk.Orientation.VERTICAL,spacing=4);box.pack_start(outbox,True,True,0)
    entry=Gtk.TextView();entry.get_accessible().set_name('Message @remi');box.pack_start(entry,False,False,0)
    state={'messages':[]}
    def enter(widget):
        buffer=widget.get_buffer();body=buffer.get_text(buffer.get_start_iter(),buffer.get_end_iter(),True)
        if not body:return
        row=Gtk.Box();row.get_accessible().set_role(Atk.Role.ARTICLE)
        label=Gtk.Label(label=body);label.get_accessible().set_role(Atk.Role.PARAGRAPH)
        row.pack_start(label,True,True,0);outbox.pack_start(row,False,False,0);row.show_all()
        state['messages'].append(body);buffer.set_text('')
        (folder/'fixture-state.json').write_text(json.dumps(state))
    def key(widget,event):
        if event.keyval==Gdk.KEY_Return and not event.state&Gdk.ModifierType.SHIFT_MASK:
            enter(widget);return True
        return False
    entry.connect('key-press-event',key);window.connect('destroy',Gtk.main_quit)
    window.show_all();(folder/'fixture-ready').touch();Gtk.main()


def main():
    if len(sys.argv)==3 and sys.argv[1]=='--fixture':return fixture(Path(sys.argv[2]))
    import importlib,threading,types
    pilot=Path(__file__).resolve().parents[1]
    package=types.ModuleType('argos_discord_qa');package.__path__=[str(pilot/'ui-workbench/runtime')];sys.modules[package.__name__]=package
    discord=importlib.import_module(package.__name__+'.discord');desktop=importlib.import_module(package.__name__+'.desktop')
    hypr=importlib.import_module(package.__name__+'.desktop_hyprland')
    env={'PATH':'/usr/bin:/bin','LANG':'C.UTF-8',**{k:os.environ[k] for k in
        ('DISPLAY','WAYLAND_DISPLAY','XDG_RUNTIME_DIR','DBUS_SESSION_BUS_ADDRESS','XDG_SESSION_TYPE','HYPRLAND_INSTANCE_SIGNATURE') if k in os.environ}}
    h=hypr.Hyprland(env);previous=h.query('activewindow').get('address')
    with tempfile.TemporaryDirectory(prefix='argos-discord-qa-') as temporary:
        folder=Path(temporary)
        child=subprocess.Popen(['/usr/bin/python3',str(Path(__file__).resolve()),'--fixture',temporary],
                               env={**env,'GDK_BACKEND':'wayland','NO_AT_BRIDGE':'0','GTK_MODULES':'gail:atk-bridge'},stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        target=None
        try:
            for _ in range(50):
                rows=[w for w in h.query('clients') if w.get('pid')==child.pid and w.get('mapped')]
                if (folder/'fixture-ready').exists() and len(rows)==1:
                    target={**rows[0],'identity':desktop.process_identity(child.pid)};break
                if child.poll() is not None:raise RuntimeError('Offline fixture failed to start')
                time.sleep(.05)
            if target is None:raise RuntimeError('Offline fixture window not available')
            # Only the target resolver changes: production helper, focus, clipboard,
            # directed shortcuts, draft checks and submission fence run unchanged.
            class FixtureBackend(discord.Backend):
                def target(self):
                    if child.poll() is not None or desktop.process_identity(child.pid)!=target['identity']:raise PermissionError('Fixture replaced')
                    rows=[w for w in h.query('clients') if w.get('pid')==child.pid and w.get('address')==target['address']]
                    if len(rows)!=1:raise PermissionError('Fixture window changed')
                    return {**rows[0],'identity':target['identity']}
            d=types.SimpleNamespace(config={'state':temporary,'discord_messages':True},closed=False,env=env,
                identity=desktop.process_identity,access=types.SimpleNamespace(hypr=h),lock=threading.RLock(),jobs={},active=None,publish=lambda e:None,
                public_job=lambda j:{k:v for k,v in j.items() if k not in {'cancel','done','thread','started'}})
            service=discord.Discord(d);service.backend=FixtureBackend(d)
            for _ in range(25):
                try:
                    if service.backend.ui(target,'state',recipient='remi').get('recipient_verified'):break
                except RuntimeError:pass
                time.sleep(.04)
            else:raise RuntimeError('Offline fixture accessibility registration did not become ready')
            message='Prueba local: mañana a las 10:30 🚀.\nSegunda línea.';values={'action':'discord_send','recipient':'remi','text':message}
            value=service.start(values,'c'*32);job=d.jobs[value['id']]
            if not job['done'].wait(20):raise RuntimeError('Offline send exceeded deadline')
            if not job['result'].get('ok'):raise RuntimeError(json.dumps(job['result']))
            state=json.loads((folder/'fixture-state.json').read_text())
            assert state['messages']==[message], 'Exact text/one submission check failed'
            d.jobs.clear();d.active=None;restarted=discord.Discord(d)
            duplicate=restarted.start(values,'c'*32)
            assert duplicate.get('duplicate') and duplicate['replay_allowed'] is False
            assert json.loads((folder/'fixture-state.json').read_text())['messages']==[message]
            print(json.dumps({'offline_fixture':True,'actual_foreground_clipboard_and_targeted_enter':True,
                'exact_unicode_text':True,'multiline_preserved':True,'new_message_observed':True,'composer_empty':True,'restart_duplicate_not_resent':True,
                'seconds':job['seconds'],'personal_account_used':False,'network_message_sent':False}))
        finally:
            try:
                if target and h.query('activewindow').get('address')==target['address'] and previous and any(w.get('address')==previous for w in h.query('clients')):
                    subprocess.run(['/usr/bin/hyprctl','dispatch',f'hl.dsp.focus({{window="address:{previous}"}})'],env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=2)
            finally:
                if child.poll() is None:child.terminate()
                try:child.wait(timeout=2)
                except subprocess.TimeoutExpired:child.kill();child.wait()


if __name__=='__main__':main()
