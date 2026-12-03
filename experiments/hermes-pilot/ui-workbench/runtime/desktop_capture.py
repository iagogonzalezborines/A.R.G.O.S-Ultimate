"""One-shot, memory-only screenshots of explicitly selected Hyprland outputs."""
import base64
import os
from pathlib import Path
import re
import subprocess

from .desktop import run_json
from .desktop_hyprland import Hyprland

GRIM = Path('/usr/bin/grim')
MAX_JPEG = 512 * 1024
CONNECTOR = re.compile(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,63}')


def capture_environment():
    # Only expose the compositor connection to the read-only helpers.
    return {'PATH': '/usr/bin:/bin', 'LANG': 'C.UTF-8', **{
        key: os.environ[key] for key in ('WAYLAND_DISPLAY', 'XDG_RUNTIME_DIR', 'HYPRLAND_INSTANCE_SIGNATURE')
        if os.environ.get(key)
    }}


def monitor_roster(env):
    try:
        monitors = Hyprland(env).query('monitors')
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
        raise RuntimeError('No se pudo consultar la configuración actual de pantallas.') from None
    if not isinstance(monitors, list) or any(not isinstance(row, dict) for row in monitors):
        raise ValueError('El compositor no devolvió una lista válida de pantallas.')
    rows = []
    names = set()
    for monitor in monitors:
        if monitor.get('disabled'):
            continue
        name = monitor.get('name')
        x, y = monitor.get('x'), monitor.get('y')
        width, height = monitor.get('width'), monitor.get('height')
        scale, transform = monitor.get('scale'), monitor.get('transform')
        if (not isinstance(name, str) or not CONNECTOR.fullmatch(name) or name.casefold() in names
                or any(type(value) is not int for value in (x, y, width, height, transform))
                or not -65536 <= x <= 65536 or not -65536 <= y <= 65536
                or not 1 <= width <= 32768 or not 1 <= height <= 32768
                or type(scale) not in (int, float) or not .25 <= scale <= 8
                or not 0 <= transform <= 7):
            raise ValueError('El compositor devolvió una pantalla con geometría o identidad no válida.')
        names.add(name.casefold())
        if transform % 2:
            width, height = height, width
        rows.append({'name': name, 'x': x, 'y': y, 'width': max(1, int(width / scale)),
                     'height': max(1, int(height / scale)), 'focused': monitor.get('focused') is True})
    # Keep the same numbering as the ARGOS interface.
    rows.sort(key=lambda row: (row['x'], row['y'], row['name'].casefold()))
    return [{**row, 'ordinal': i} for i, row in enumerate(rows, 1)]


def capture_monitor(target):
    """Capture the target already authorized for this turn by the broker."""
    if not (type(target) is int and 1 <= target <= 99
            or isinstance(target, str) and CONNECTOR.fullmatch(target)):
        raise ValueError('Indica un número de pantalla o el nombre exacto de su conexión.')
    env = capture_environment()
    if not all(env.get(key) for key in ('WAYLAND_DISPLAY', 'HYPRLAND_INSTANCE_SIGNATURE')):
        raise RuntimeError('La captura de monitores requiere una sesión Hyprland activa.')
    if not GRIM.is_file():
        raise RuntimeError('Grim no está disponible para capturar un monitor.')
    roster = monitor_roster(env)
    all_monitors = target == 'all'
    if all_monitors:
        selected = roster
    elif target == 'active':
        selected = [row for row in roster if row['focused']]
        if len(selected) != 1:
            raise ValueError('No se pudo determinar la pantalla activa. Indica un número de pantalla.')
    elif type(target) is int:
        selected = [row for row in roster if row['ordinal'] == target]
    else:
        selected = [row for row in roster if row['name'].casefold() == target.casefold()]
    if not selected:
        raise ValueError('La pantalla solicitada no figura entre las conexiones activas.')
    x, y = min(row['x'] for row in selected), min(row['y'] for row in selected)
    width = max(row['x'] + row['width'] for row in selected) - x
    height = max(row['y'] + row['height'] for row in selected) - y
    scale = min(1, 1920 / width, 1440 / height)
    command = [str(GRIM), '-t', 'jpeg', '-q', '72', '-s', f'{scale:.6f}']
    if all_monitors:
        command.extend(('-g', f'{x},{y} {width}x{height}'))
    else:
        command.extend(('-o', selected[0]['name']))
    command.append('-')
    try:
        data = run_json(command, env, timeout=4, limit=MAX_JPEG, raw=True)
    except (TimeoutError, subprocess.TimeoutExpired):
        raise TimeoutError('La captura de pantalla no terminó a tiempo.') from None
    except (OSError, RuntimeError, ValueError):
        raise RuntimeError('No se pudo capturar la pantalla solicitada.') from None
    if not (4 < len(data) <= MAX_JPEG and data.startswith(b'\xff\xd8') and data.endswith(b'\xff\xd9')):
        raise ValueError('El compositor no entregó una imagen JPEG válida.')
    return {'ok': True, 'status': 'captured',
            'source': 'all_monitors' if all_monitors else f"monitor_{selected[0]['ordinal']}",
            'outputs': [{'ordinal': row['ordinal'], 'name': row['name']} for row in selected],
            'data_url': 'data:image/jpeg;base64,' + base64.b64encode(data).decode('ascii')}
