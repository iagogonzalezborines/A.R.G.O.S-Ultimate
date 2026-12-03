"""Observe the compositor and focus an explicitly selected verified window."""
import json
import os
import re
import subprocess
import time


def window_metadata(row):
    keys = ('address', 'pid', 'class', 'stableId', 'at', 'size', 'monitor', 'workspace', 'xwayland', 'title', 'fullscreen')
    return {key: row.get(key) for key in keys}


class Hyprland:
    def __init__(self, env):
        self.env = env

    def query(self, command):
        if command not in {'clients', 'activewindow', 'cursorpos', 'monitors', 'version'}:
            raise ValueError('Unsupported compositor observation')
        if not self.env.get('HYPRLAND_INSTANCE_SIGNATURE'):
            raise RuntimeError('Hyprland session unavailable')
        result = subprocess.run(['/usr/bin/hyprctl', '-j', command], env=self.env,
                                capture_output=True, timeout=2, check=True)
        if len(result.stdout) > 262144:
            raise ValueError('Compositor observation exceeds budget')
        return json.loads(result.stdout)

    def window(self, pid, address=None):
        rows = [w for w in self.query('clients') if w.get('pid') == pid and w.get('mapped')
                and (address is None or w.get('address') == address)]
        if len(rows) != 1:
            raise PermissionError('Window/compositor identity ambiguous or gone')
        return window_metadata(rows[0])

    def seat(self):
        # Only identity and coordinates; unrelated window titles/content stay private.
        return {'focus': self.query('activewindow').get('address'), 'cursor': self.query('cursorpos')}

    def focus(self, window):
        address = window.get('address')
        if not isinstance(address, str) or not re.fullmatch(r'0x[0-9a-fA-F]+', address):
            raise PermissionError('No verified compositor address for this window')
        def focused():
            active = self.query('activewindow')
            return active.get('address') == address and active.get('pid') == window['pid']
        if focused():
            return True
        result = subprocess.run(
            ['/usr/bin/hyprctl', 'dispatch', f'hl.dsp.focus({{window="address:{address}"}})'],
            env=self.env, capture_output=True, text=True, timeout=2)
        return result.returncode == 0 and result.stdout.strip() == 'ok' and focused()

    def move(self, window, output):
        address = window.get('address')
        if not isinstance(address, str) or not re.fullmatch(r'0x[0-9a-fA-F]+', address):
            raise PermissionError('No verified compositor address for this window')
        targets = [m for m in self.query('monitors') if m.get('name') == output and not m.get('disabled')]
        if len(targets) != 1:
            raise ValueError('Choose a connected output from desktop.discover')
        target = targets[0]
        workspace = (target.get('activeWorkspace') or {}).get('id')
        if type(workspace) is not int or workspace < 1 or (target.get('specialWorkspace') or {}).get('id'):
            raise ValueError('Choose a visible normal workspace on the destination display')

        def located():
            current = self.window(window['pid'], address)
            if current.get('stableId') != window.get('stableId'):
                raise PermissionError('Window replaced')
            return current.get('monitor') == target['id'] and (current.get('workspace') or {}).get('id') == workspace

        if located():
            return True
        command = f'hl.dsp.window.move({{window="address:{address}",workspace="{workspace}",follow=false}})'
        result = subprocess.run(['/usr/bin/hyprctl','dispatch',command], env=self.env,
                                capture_output=True, text=True, timeout=2)
        if result.returncode or result.stdout.strip() != 'ok':
            return False
        for _ in range(12):
            if located():
                return True
            time.sleep(.05)
        return False

    def fullscreen(self, window, mode):
        modes = {'normal': 0, 'maximized': 1, 'fullscreen': 2}
        if not isinstance(mode, str) or mode not in modes:
            raise ValueError('Choose normal, maximized or fullscreen')
        address = window.get('address')
        if not isinstance(address, str) or not re.fullmatch(r'0x[0-9a-fA-F]+', address):
            raise PermissionError('No verified compositor address for this window')
        desired = modes[mode]

        def reached():
            current = self.window(window['pid'], address)
            if current.get('stableId') != window.get('stableId'):
                raise PermissionError('Window replaced')
            state = current.get('fullscreen')
            if type(state) is not int or state not in (0, 1, 2, 3):
                raise RuntimeError('The compositor did not report a window fullscreen state')
            return state == desired

        if reached():
            return True
        command = (f'hl.dsp.window.fullscreen_state({{window="address:{address}",'
                   f'action="set",internal={desired},client={desired}}})')
        result = subprocess.run(['/usr/bin/hyprctl', 'dispatch', command], env=self.env,
                                capture_output=True, text=True, timeout=2)
        if result.returncode or result.stdout.strip() != 'ok':
            return False
        for _ in range(12):
            if reached():
                return True
            time.sleep(.05)
        return False

    def layout(self):
        return [{**{k:m.get(k) for k in ('id','name','x','y','width','height','scale','transform')},'ordinal':i+1}
                for i,m in enumerate(sorted(self.query('monitors'),key=lambda m:(m.get('x',0),m.get('y',0))))]

    def capabilities(self):
        try:
            return {'available': True, 'outputs': self.layout(), 'input_backend': None,
                    'foreground_available': False, 'explicit_window_focus': True,
                    'explicit_window_modes': ['normal', 'maximized', 'fullscreen'],
                    'reason': 'No validated isolated input backend; physical input is never a background fallback'}
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
            return {'available': False, 'foreground_available': False, 'input_backend': None}
