"""Bounded local diagnostics with observed terminal output and no shell."""

from collections import OrderedDict
from contextlib import suppress
from dataclasses import dataclass, field
import os
from pathlib import Path
import re
import secrets
import selectors
import shlex
import signal
import subprocess
import threading
import time

from maintenance.controller import clean

from .machine import USER_HOME

COMMANDS = {
    'pwd': ('Print the diagnostic working directory', ('/usr/bin/pwd',)),
    'uptime': ('Show system uptime', ('/usr/bin/uptime', '-p')),
    'system': ('Show operating system, kernel and architecture', ('/usr/bin/uname', '-srm')),
    'disk': ('Show space on local mounted filesystems', ('/usr/bin/df', '-h', '--local')),
    'volumes': ('List local block devices and mount points',
                ('/usr/bin/lsblk', '--output', 'NAME,TYPE,SIZE,FSTYPE,MOUNTPOINTS')),
    'memory': ('Show system memory and swap usage', ('/usr/bin/free', '-h')),
    'cpu': ('Show CPU model, cores and architecture', ('/usr/bin/lscpu',)),
    'gpu': ('Show NVIDIA GPU name, driver, temperature, utilization and memory',
            ('/usr/bin/nvidia-smi', '--query-gpu=index,name,driver_version,temperature.gpu,utilization.gpu,memory.used,memory.total',
             '--format=csv')),
    'processes': ('List this user’s processes without command-line arguments',
                  ('/usr/bin/ps', '-u', str(os.getuid()), '-o', 'pid,ppid,pcpu,pmem,stat,comm', '--sort=-pcpu')),
    'interfaces': ('Show local network interfaces and addresses', ('/usr/bin/ip', '-brief', 'address', 'show')),
    'connections': ('Show socket totals without peers or network probes', ('/usr/bin/ss', '-s')),
}
ALIASES = {'uname': 'system', 'df': 'disk', 'lsblk': 'volumes', 'free': 'memory', 'lscpu': 'cpu', 'nvidia-smi': 'gpu',
           'ps': 'processes', 'ip': 'interfaces', 'ss': 'connections'}
OUTPUT_LIMIT = 16 * 1024
TIMEOUT = 6
SCOPE = 'host_read_only'
CONTROLS = re.compile(r'[\x00-\x08\x0b-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069]')


@dataclass
class _Command:
    id: str
    name: str
    invocation: str
    cwd: str
    started: float
    status: str = 'running'
    exit_code: int | None = None
    stdout: str = ''
    stderr: str = ''
    truncated: bool = False
    cancel: threading.Event = field(default_factory=threading.Event)
    done: threading.Event = field(default_factory=threading.Event)
    thread: threading.Thread | None = None


def _available(argv):
    program = Path(argv[0])
    return program.is_file() and os.access(program, os.X_OK)


class Terminal:
    def __init__(self, publish, *, cwd=USER_HOME):
        self.publish = publish
        self.cwd = str(Path(cwd).resolve())
        self.lock = threading.RLock()
        self.jobs = OrderedDict()
        self.active = None
        self.closed = False

    def request(self, arguments):
        if not isinstance(arguments, dict):
            raise ValueError('Terminal arguments must be an object')
        action = arguments.get('action')
        if action == 'list' and set(arguments) == {'action'}:
            return {'ok': not self.closed, 'status': 'closed' if self.closed else 'ready',
                    'cwd': self.cwd, 'scope': SCOPE, 'shell': False,
                    'commands': [{'command': name, 'description': description,
                                  'available': not self.closed and _available(argv)}
                                 for name, (description, argv) in COMMANDS.items()]}
        if action == 'run' and set(arguments) == {'action', 'command'}:
            return self._start(arguments['command'])
        if action in ('status', 'cancel') and not set(arguments) - {'action', 'id'}:
            with self.lock:
                requested = arguments.get('id', self.active or next(reversed(self.jobs), None))
                if requested is None and 'id' not in arguments and action == 'status':
                    return {'ok': not self.closed, 'status': 'closed' if self.closed else 'idle',
                            'cwd': self.cwd, 'scope': SCOPE}
                if not isinstance(requested, str) or requested not in self.jobs:
                    raise ValueError('Choose an active or recently observed terminal job ID')
                job = self.jobs[requested]
                response = self._receipt(job)
                if action == 'cancel':
                    if job.status == 'running':
                        job.cancel.set()
                    response['cancellation_requested'] = job.cancel.is_set()
                return response
        raise ValueError('Choose list, run, status or cancel with only supported terminal fields')

    def _start(self, name):
        name = ALIASES.get(name, name) if isinstance(name, str) else None
        if name not in COMMANDS:
            raise ValueError('Choose an exact command ID from terminal.list. Extra arguments are unavailable.')
        with self.lock:
            if self.closed:
                raise RuntimeError('Terminal is closed')
            if self.active:
                return {'ok': False, 'status': 'busy', 'id': self.active, 'scope': SCOPE}
            _, argv = COMMANDS[name]
            if not _available(argv):
                return {'ok': False, 'status': 'unavailable', 'command': name, 'cwd': self.cwd,
                        'scope': SCOPE, 'message': 'The installed system diagnostic is unavailable.'}
            job = _Command(secrets.token_hex(12), name, shlex.join(argv), self.cwd, time.monotonic())
            self.jobs[job.id] = job
            while len(self.jobs) > 8:
                self.jobs.popitem(last=False)
            try:
                process = subprocess.Popen(argv, cwd=self.cwd, env={'PATH': '/usr/bin:/bin', 'LANG': 'C'},
                                           stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                           stderr=subprocess.PIPE, start_new_session=True)
            except OSError:
                job.status = 'failed'
                job.stderr = 'The system could not start this diagnostic.\n'
            else:
                self.active = job.id
                job.thread = threading.Thread(target=self._run, args=(job, process), daemon=True)
                job.thread.start()
        if job.thread is None:
            self._emit(job, 'completed', exit_code=None, stderr=job.stderr, truncated=False)
        else:
            job.done.wait(.25)
        with self.lock:
            return self._receipt(job)

    @staticmethod
    def _receipt(job):
        return {'ok': job.status in ('running', 'completed'), 'id': job.id, 'command': job.name, 'invocation': job.invocation,
                'cwd': job.cwd, 'scope': SCOPE, 'status': job.status, 'exit_code': job.exit_code,
                'stdout': job.stdout, 'stderr': job.stderr, 'truncated': job.truncated,
                'cancellable': job.status == 'running'}

    def _emit(self, job, stage, **fields):
        with suppress(OSError):
            self.publish({'type': 'terminal.command', 'id': job.id, 'stage': stage, 'command': job.invocation,
                          'command_id': job.name,
                          'cwd': job.cwd, 'scope': SCOPE, 'status': job.status, **fields})

    def _output(self, job, stream, raw):
        if not raw:
            return
        text = clean(CONTROLS.sub('', raw.decode('utf-8', 'replace')))
        if not text:
            return
        with self.lock:
            setattr(job, stream, getattr(job, stream) + text)
        self._emit(job, 'output', stream=stream, text=text)

    def _collect(self, job, process):
        pending = {name: bytearray() for name in ('stdout', 'stderr')}
        remaining = OUTPUT_LIMIT
        deadline = job.started + TIMEOUT
        with selectors.DefaultSelector() as selector:
            selector.register(process.stdout, selectors.EVENT_READ, 'stdout')
            selector.register(process.stderr, selectors.EVENT_READ, 'stderr')
            while selector.get_map() or process.poll() is None:
                if job.cancel.is_set():
                    return 'cancelled'
                budget = deadline - time.monotonic()
                if budget <= 0:
                    return 'timed_out'
                for key, _ in selector.select(min(.05, budget)):
                    chunk = os.read(key.fd, 2048)
                    stream = key.data
                    buffer = pending[stream]
                    if not chunk:
                        selector.unregister(key.fileobj)
                        if not job.truncated:
                            self._output(job, stream, buffer)
                        buffer.clear()
                        continue
                    with self.lock:
                        if len(chunk) > remaining:
                            job.truncated = True
                    accepted = min(remaining, len(chunk))
                    buffer.extend(chunk[:accepted])
                    remaining -= accepted
                    # Publish whole lines so chunk boundaries cannot split a token before redaction.
                    end = buffer.rfind(b'\n') + 1
                    if end:
                        self._output(job, stream, buffer[:end])
                        del buffer[:end]
        return 'completed' if process.returncode == 0 else 'failed'

    def _run(self, job, process):
        status = 'failed'
        try:
            self._emit(job, 'started', exit_code=None, cancellable=True)
            status = self._collect(job, process)
        except (OSError, ValueError):
            self._output(job, 'stderr', b'Unable to collect diagnostic output.\n')
        finally:
            if process.poll() is None or status in ('cancelled', 'timed_out'):
                with suppress(ProcessLookupError):
                    os.killpg(process.pid, signal.SIGKILL)
                with suppress(subprocess.TimeoutExpired):
                    process.wait(timeout=.5)
            process.stdout.close()
            process.stderr.close()
            with self.lock:
                job.status = status
                job.exit_code = process.returncode
                self.active = None
            try:
                self._emit(job, 'completed', exit_code=job.exit_code, truncated=job.truncated)
            finally:
                job.done.set()

    def close(self):
        with self.lock:
            self.closed = True
            running = self.jobs.get(self.active)
            if running:
                running.cancel.set()
        if running and running.thread is not threading.current_thread():
            running.thread.join(1)
