"""Read local ARGOS request receipts and capability evidence. No provider or service."""
import argparse
from collections import Counter, defaultdict
from datetime import datetime
import json
import math
import os
from pathlib import Path
import re
from statistics import median
import tempfile
import time

if __package__:
    from .review_corrections import review_corrections
    from .tool_registry import registered
else:
    from review_corrections import review_corrections
    from tool_registry import registered

PILOT = Path.home() / '.local/share/argos-hermes-pilot'
REQUEST_ID = re.compile(r'[a-f0-9]{32}')
TASK_ID = re.compile(r't_[a-f0-9]{8,32}')
PROJECT_ID = re.compile(r'p_[a-f0-9]{8,32}')
STATES = {'queued', 'running', 'completed', 'failed', 'interrupted', 'rejected', 'awaiting_input'}
EVIDENCE = {'ui_acknowledged', 'viewer_loaded', 'playback_confirmed', 'focus_confirmed',
            'window_observed', 'frame_captured', 'cancelled', 'artifact_available',
            'accepted', 'waiting', 'failed', 'partial', 'returned'}
VERIFIED = {'ui_acknowledged', 'viewer_loaded', 'playback_confirmed', 'focus_confirmed', 'window_observed', 'frame_captured'}
TERMINAL = {'completed', 'failed', 'rejected', 'interrupted', 'awaiting_input'}
ORIGINS = {'vad_endpoint': 'fin de voz detectado', 'text_admission': 'entrada de texto',
           'legacy_voice_admission': 'admisión de voz o segmento (histórico)',
           'legacy_admission': 'admisión histórica', 'unknown': 'origen sin medir'}


def number(value):
    if type(value) in (float, int) and math.isfinite(value) and value >= 0:
        return value


def clock(stamp):
    return datetime.fromtimestamp(stamp).astimezone().strftime('%Y-%m-%d %H:%M:%S %Z')


def duration(value):
    return '—' if value is None else f'{value:.2f} s'


def read_window(path, start, end, cursor=None, include_undated=False):
    """Read a stable byte range. Undated rows require the original file and offset."""
    try:
        stream = path.open('rb')
    except FileNotFoundError:
        return
    with stream:
        st = os.fstat(stream.fileno())
        trusted = (isinstance(cursor, dict) and cursor.get('device') == st.st_dev and cursor.get('inode') == st.st_ino
                   and type(cursor.get('offset')) is int and 0 <= cursor['offset'] <= st.st_size)
        if trusted:
            stream.seek(cursor['offset'])
        while stream.tell() < st.st_size:
            line = stream.readline(st.st_size - stream.tell())
            if not line.endswith(b'\n'):
                break
            try:
                row = json.loads(line)
            except (ValueError, UnicodeError):
                continue
            if not isinstance(row, dict):
                continue
            at = number(row.get('time'))
            if (at is not None and start <= at < end) or (at is None and trusted and include_undated):
                yield row


def operation_catalog():
    catalog = {}
    for tool in registered({'enabled': True, 'project_map': True, 'notes': True},
                           {'enabled': True}, {'enabled': True, 'discord_messages': True, 'isolated_visual': True}):
        props = tool['inputSchema']['properties']
        catalog[tool['name']] = {v for key in ('action', 'operation', 'viewer_operation')
                                 for v in props.get(key, {}).get('enum', [])}
    catalog['projects'].add('delivery')
    return catalog


def safe_effect(row, catalog):
    tool = row.get('tool')
    if not isinstance(tool, str) or tool not in catalog:
        return None
    name = tool
    for key in ('action', 'operation'):
        part = row.get(key)
        if isinstance(part, str) and part in catalog[tool] and not name.endswith('.' + part):
            name += '.' + part
    level = row.get('evidence')
    if level not in EVIDENCE:
        level = 'failed' if row.get('ok') is False else 'returned'
    effect = {'name': name, 'evidence': level, 'time': number(row.get('time')),
              'duration_s': number(row.get('duration_seconds'))}
    for key, pattern in [('task_id', TASK_ID), ('project_id', PROJECT_ID)]:
        if pattern.fullmatch(str(row.get(key, ''))):
            effect[key] = row[key]
    if type(row.get('run_id')) is int and row['run_id'] > 0:
        effect['run_id'] = row['run_id']
    return effect


def request_report(ident, events, turns):
    """Only fields with an established clock origin and explicit request identity."""
    row = {'id': ident, 'channel': 'unknown', 'state': 'unknown', 'effects': [], 'signals': [], 'origin': 'unknown'}
    clocks = [e['time'] for e in events + turns if number(e.get('time')) is not None]
    row['time'] = min(clocks) if clocks else None
    origin = None
    for event in sorted(events, key=lambda e: e['time']):
        at = event['time']
        state = event.get('state')
        if state in STATES:
            row['state'] = state
        if event.get('channel') in ('text', 'voice'):
            row['channel'] = event['channel']
        if event.get('expected_capability') == 'workspace.camera_observe':
            row['expected_capability'] = 'workspace.camera_observe'
        elapsed = number(event.get('elapsed_since_input_seconds'))
        if elapsed is not None and event.get('input_origin') in ('vad_endpoint', 'text_admission'):
            row['origin'] = event['input_origin']
        if origin is None and elapsed is not None:
            origin = at - elapsed
        if elapsed is not None and state in TERMINAL:
            row['end_s'] = elapsed
        if event.get('individual_answer_verified') is False:
            row['shared_turn'] = True
        cue = event.get('user_feedback_cue')
        if event.get('user_correction_cue') is True:
            cue = 'correction'
        if cue in ('positive', 'correction') and cue not in row['signals']:
            row['signals'].append(cue)
        if number(event.get('queue_wait_seconds')) is not None:
            row['queue_s'] = event['queue_wait_seconds']
        if event.get('verification') in ('conversation_opened','message_sent'):
            row['verification'] = event['verification']
    for turn in turns:
        if turn.get('playback_simulated') is True:
            row['simulated_audio'] = True
        if turn.get('outcome') in TERMINAL and row['state'] not in TERMINAL:
            row['state'] = turn['outcome']
        offset = number(turn.get('input_to_turn_seconds'))
        if offset is None:
            offset = number(turn.get('input_to_model_seconds'))
        total = number(turn.get('total_seconds'))
        if offset is None:
            continue
        if turn.get('input_origin') in ('vad_endpoint','text_admission'):
            row['origin'] = turn['input_origin']
        elif row['origin'] == 'unknown':
            row['origin'] = 'legacy_voice_admission' if row['channel'] == 'voice' else 'legacy_admission'
        if total is not None:
            if origin is None:
                origin = turn['time'] - total - offset
            row.setdefault('end_s', offset + total)
        for key, label in [('first_text_seconds', 'text_s'), ('first_substantive_playback_start_seconds', 'answer_audio_s'),
                           ('first_found_source_seconds', 'source_s'), ('first_effect_ack_seconds', 'effect_s'),
                           ('report_displayed_seconds', 'report_s')]:
            if label in ('text_s', 'answer_audio_s') and turn.get('speech_focus_request_id'):
                continue  # The speech pipeline was replaced mid-turn.
            if label == 'answer_audio_s' and turn.get('playback_simulated') is True:
                continue
            value = number(turn.get(key))
            if value is not None:
                row[label] = offset + value
        if number(turn.get('foreground_queue_seconds')) is not None:
            row['queue_s'] = turn['foreground_queue_seconds']
        model = turn.get('model')
        if isinstance(model, str) and re.fullmatch(r'[a-z0-9][a-z0-9._-]{0,63}', model):
            row['model'] = model
        if turn.get('reasoning_effort') in ('none', 'minimal', 'low', 'medium', 'high', 'xhigh', 'ultra'):
            row['reasoning_effort'] = turn['reasoning_effort']
        usage = turn.get('provider_usage')
        if isinstance(usage, dict):
            row.update({key: usage[key] for key in ('prompt_tokens', 'cache_read_tokens')
                        if type(usage.get(key)) is int and usage[key] >= 0})
        recognition = turn.get('recognition')
        if isinstance(recognition, dict) and number(recognition.get('seconds')) is not None:
            row['recognition_s'] = recognition['seconds']
        for key in ('native_setup_seconds', 'codex_submit_seconds', 'codex_ack_seconds'):
            if number(turn.get(key)) is not None:
                row[key] = turn[key]
    if origin is not None:
        row['input_time'] = origin
    return row


def collect(pilot, start, end, cursors=None, include_undated=False):
    reports = pilot / 'ui-workbench/reports'
    cursors = cursors or {}
    def read(name):
        return read_window(reports / name, start, end, cursors.get(name), include_undated)
    requests, turns = defaultdict(list), defaultdict(list)
    sessions, checked_since = set(), {}
    loose_direct, unknown_effects = Counter(), Counter()
    undated = Counter()
    for r in read('voice-latency.jsonl'):
        if number(r.get('time')) is None:
            undated['voice'] += 1
        kind = r.get('record_type')
        ident = r.get('id') if kind == 'request' else r.get('request_id')
        if kind in ('request', 'turn') and REQUEST_ID.fullmatch(str(ident)) and number(r.get('time')) is not None:
            (requests if kind == 'request' else turns)[ident].append(r)
            sid = r.get('session_id')
            if isinstance(sid, str) and re.fullmatch(r'[A-Za-z0-9_-]{1,100}', sid):
                sessions.add(sid)
                if r.get('feedback_checked') is True:
                    version = r.get('feedback_version', 1)
                    if type(version) is int and version in (1, 2):
                        for supported in range(1, version + 1):
                            key = (sid, supported)
                            checked_since[key] = min(r['time'], checked_since.get(key, end))
        elif r.get('route') == 'direct_capability':
            loose_direct['ok' if r.get('ok') is True else 'failed' if r.get('ok') is False else 'unknown'] += 1
    groups = {i: request_report(i, requests[i], turns[i]) for i in requests.keys() | turns.keys()}
    # A native turn can continue the original work after new user speech. The
    # model calls still carry the parent ID; time proximity cannot select a child.
    shared_since = {}
    shared_parent = {}
    for ident, events in requests.items():
        for e in events:
            parent = e.get('parent_request_id')
            if e.get('route') == 'native_steer' and e.get('state') in {'running','completed'} and REQUEST_ID.fullmatch(str(parent)):
                shared_parent[ident] = parent
                shared_since[parent] = min(e['time'], shared_since.get(parent, end))
                groups[ident]['shared_turn'] = True
    catalog = operation_catalog()
    task_origins, deliveries = defaultdict(set), []
    shared_frames = set()
    for r in read('workspace-capability-audit.jsonl'):
        if number(r.get('time')) is None:
            undated['capabilities'] += 1
        ident, action = r.get('request_id'), r.get('action')
        if action == 'availability' or (not ident and r.get('tool') == 'adaptive' and not action):
            continue
        effect = safe_effect(r, catalog)
        if not effect:
            continue
        if r.get('source') == 'native_task':
            deliveries.append(effect)
        elif ident in groups:
            req = groups[ident]
            req['effects'].append(effect)
            first_steer = shared_since.get(ident)
            if r.get('source') != 'direct' and first_steer is not None and (effect['time'] is None or effect['time'] >= first_steer):
                effect['shared_turn'] = True
                if effect['evidence'] == 'frame_captured':
                    shared_frames.add(ident)
                continue
            # Only creation/dispatch provides provenance for a later delivery.
            if action in ('task_create', 'dispatch') and effect.get('task_id') and effect.get('project_id'):
                task_origins[effect['project_id'], effect['task_id']].add(ident)
            if effect['evidence'] in VERIFIED and 'input_time' in req and effect['time'] is not None:
                latency = effect['time'] - req['input_time']
                if latency >= 0:
                    req['effect_s'] = min(req.get('effect_s', latency), latency)
        else:
            unknown_effects[effect['evidence']] += 1
    for d in deliveries:
        matches = task_origins[d.get('project_id'), d.get('task_id')]
        if len(matches) == 1:
            d['request_id'] = next(iter(matches))
    for ident, req in groups.items():
        if req.get('expected_capability') == 'workspace.camera_observe' and req['state'] == 'completed':
            captured = any(e['evidence'] == 'frame_captured' and not e.get('shared_turn') for e in req['effects'])
            if not captured:
                req['camera_signal'] = ('shared_unattributed' if shared_parent.get(ident,ident) in shared_frames else 'no_recorded_frame')
    historic_cues = []
    unavailable = 0
    for sid in sorted(sessions):
        history = review_corrections(pilot/'state/hermes/state.db', [sid], start, end)
        unavailable += history.get('coverage') == 'unavailable'
        # A camera intent missed by the running version produced no expected-tool
        # receipt. Its actual public reply is still worth reviewing after an upgrade.
        historic_cues.extend({'time': v['time'], 'kind': v['kind']} for v in history.get('signals', [])
                             if v['kind'] == 'camera_access_denied_by_assistant'
                             or (v['kind'] in ('correction', 'positive')
                                 and v['time'] < checked_since.get((sid, v.get('since_version', 1)), end)))
    host_errors = list(read('host-errors.jsonl'))
    undated['host_errors'] = sum(number(r.get('time')) is None for r in host_errors)
    return {'start': start, 'end': end, 'requests': sorted(groups.values(), key=lambda v: (v['time'] or 0, v['id'])),
            'native_deliveries': deliveries, 'historical_feedback': sorted(historic_cues, key=lambda v: v['time']),
            'unlinked_direct': dict(loose_direct), 'unlinked_effects': dict(unknown_effects),
            'history_sources_unavailable': unavailable, 'undated_rows_since_cursor': {k:v for k,v in undated.items() if v},
            'host_errors_without_request': len(host_errors)}


def format_report(report):
    rows = report['requests']
    lines = ['# Sesión de ARGOS', '', f"Desde {clock(report['start'])} hasta {clock(report['end'])}.",
             f"Peticiones con identificador: {len(rows)}."]
    if rows:
        states = Counter(r['state'] for r in rows)
        lines.append('Estados del sistema · ' + ', '.join(f'{s} ({n})' for s, n in states.items()) + '.')
        for origin, origin_label in ORIGINS.items():
            for label, key in [('primer texto', 'text_s'), ('primer audio de respuesta', 'answer_audio_s'),
                               ('primer efecto confirmado', 'effect_s')]:
                values = [r[key] for r in rows if r['origin'] == origin and key in r]
                if values:
                    lines.append(f'Desde {origin_label} hasta {label}, mediana de {duration(median(values))} ({len(values)} mediciones).')
        waits = []
        for r in rows:
            timings = [(r[key], label) for key,label in [('answer_audio_s','audio de respuesta'),('effect_s','efecto confirmado')] if key in r]
            if not timings and 'text_s' in r:
                timings.append((r['text_s'], 'primer texto'))
            if timings:
                value, label = min(timings)
                waits.append((value, label, r))
        if waits:
            lines += ['', '## Mayores esperas observadas', '']
            for value,label,r in sorted(waits,key=lambda item:item[0], reverse=True)[:3]:
                lines.append(f"- {r['id'][:10]} · {duration(value)} hasta {label}, desde {ORIGINS[r['origin']]}.")
        effects = Counter(e['evidence'] for r in rows for e in r['effects'])
        corrections = sum('correction' in r['signals'] for r in rows) + sum(v['kind']=='correction' for v in report['historical_feedback'])
        lines += ['', '## Resultados registrados', '',
                  f"- Herramientas · efectos confirmados ({sum(effects[k] for k in VERIFIED)}), "
                  f"fallos ({effects['failed']}), resultados parciales ({effects['partial']}).",
                  f"- Peticiones · fallidas ({states['failed']}), interrumpidas ({states['interrupted']}), "
                  f"rechazadas ({states['rejected']}), pendientes de información ({states['awaiting_input']}).",
                  '- 1 indicio verbal de corrección.' if corrections == 1 else f"- {corrections} indicios verbales de corrección."]
        lines += ['', '| Hora local | Petición | Estado | Origen del tiempo | Cola | Texto | Audio de respuesta | Primer efecto | Fin |',
                  '|---|---|---|---|---:|---:|---:|---:|---:|']
        for r in rows:
            state = r['state'] + (' (turno compartido)' if r.get('shared_turn') else '')
            cells = [datetime.fromtimestamp(r['time']).strftime('%H:%M:%S'), r['id'][:10], state, ORIGINS[r['origin']]]
            cells.extend(duration(r.get(k)) for k in ('queue_s','text_s','answer_audio_s','effect_s','end_s'))
            lines.append('| ' + ' | '.join(cells) + ' |')
        for r in rows:
            facts = [e['name'] + ' (' + e['evidence'] + (', turno compartido' if e.get('shared_turn') else '') + ')' for e in r['effects']]
            if r.get('verification'):
                facts.append(r['verification'])
            for field, label in [('source_s','primera fuente'),('report_s','informe visible')]:
                if field in r:
                    facts.append(f'{label} en {duration(r[field])}')
            if r['signals']:
                facts.extend('indicio verbal de ' + ('corrección' if cue=='correction' else 'valoración positiva') for cue in r['signals'])
            if facts:
                lines += ['', f"{r['id'][:10]} · " + ', '.join(facts)]
    for d in report['native_deliveries']:
        lines += ['', f"Entrega de tarea {d.get('task_id') or 'sin ID'} · {d['evidence']}" +
                  (f" · petición {d['request_id'][:10]}" if 'request_id' in d else '')]
    issues = []
    for r in rows:
        if r.get('camera_signal') == 'no_recorded_frame':
            issues.append(f"{r['id'][:10]} · terminó una petición de cámara autorizada sin constancia de captura.")
        elif r.get('camera_signal') == 'shared_unattributed':
            issues.append(f"{r['id'][:10]} · hubo captura en el turno compartido sin atribución individual confirmada.")
    for v in report['historical_feedback']:
        if v['kind'] == 'camera_access_denied_by_assistant':
            issues.append(f"{clock(v['time'])} · ARGOS afirmó que carecía de acceso a la cámara tras una petición de verla. La afirmación está en el historial, sin petición identificada.")
            continue
        cue = 'corrección' if v['kind'] == 'correction' else 'valoración positiva'
        lines += ['', f"{clock(v['time'])} · indicio verbal de {cue} en la conversación, sin petición identificada."]
    if issues:
        lines += ['', '## Para revisar', '', *['- ' + message for message in issues]]
    for label, data in [('Órdenes directas sin identificador', report['unlinked_direct']),
                        ('Operaciones sin petición asociada', report['unlinked_effects'])]:
        if data:
            lines += ['', label + ': ' + ', '.join(f'{k} ({v})' for k,v in sorted(data.items())) + '.']
    if report['host_errors_without_request']:
        lines += ['', f"Errores del host sin petición identificada: {report['host_errors_without_request']}."]
    if report.get('history_sources_unavailable'):
        lines += ['', 'Historial nativo inaccesible para parte del periodo. Las señales históricas de valoración tienen cobertura incompleta.']
    if report.get('undated_rows_since_cursor'):
        n = sum(report['undated_rows_since_cursor'].values())
        lines += ['', f'{n} registros sin hora aparecieron después del marcador de lectura. Su atribución temporal es desconocida.']
    lines += ['', 'El audio se mide al iniciar la reproducción de la respuesta. Un acuse breve queda fuera de esa medida. '
              'Un guion indica que falta una medición. «completed» describe el turno técnico. '
              'El acierto de la respuesta y el encaje de una pieza requieren evidencia adicional.']
    return '\n'.join(lines) + '\n'


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--pilot', type=Path, default=PILOT)
    parser.add_argument('--since', help='Inicio ISO en hora local o con zona horaria')
    parser.add_argument('--until', help='Fin ISO exclusivo')
    parser.add_argument('--json', action='store_true')
    parser.add_argument('--save', action='store_true', help='Guardar una copia privada en session-diagnostics')
    args = parser.parse_args(argv)
    directory = args.pilot/'private/session-diagnostics'
    marker = max(directory.glob('start-*.json'), default=None)
    cursors = {}
    if not args.since and marker:
        bookmark = json.loads(marker.read_text())
        start = datetime.fromisoformat(bookmark['started_at']).timestamp()
        cursors = bookmark['logs']
    else:
        start = (datetime.fromisoformat(args.since) if args.since else
                 datetime.now().replace(hour=0,minute=0,second=0,microsecond=0)).timestamp()
    end = datetime.fromisoformat(args.until).timestamp() if args.until else time.time()
    if end < start:
        parser.error('El fin del periodo es anterior al inicio.')
    report = collect(args.pilot, start, end, cursors, include_undated=not args.until)
    output = json.dumps(report, ensure_ascii=False, indent=2)+'\n' if args.json else format_report(report)
    if args.save:
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        target = directory/('ultima-revision.json' if args.json else 'ultima-revision.md')
        with tempfile.NamedTemporaryFile('w', encoding='utf-8', dir=directory, delete=False) as f:
            f.write(output)
        os.replace(f.name, target)
        print(target)
    else:
        print(output, end='')


if __name__ == '__main__':
    main()
