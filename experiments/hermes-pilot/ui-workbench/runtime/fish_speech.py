"""Fixed free Fish/Jarvis PCM transport. No model routing, retries or playback."""
import contextlib
import http.client
import json
import os
import socket
import ssl
import stat
import threading
import time
from .speech_guard import AudioGuard

MODEL = 's2.1-pro-free'
VOICE = '612b878b113047d9a770c069c8b4fdfe'
LABEL = 'Jarvis · Fish · balanced'
RATE = 24000
PIN = 'fish/s2.1-pro-free/612b878b113047d9a770c069c8b4fdfe/balanced/pcm24k-v1'
NETWORK_TIMEOUT = 10
FIRST_AUDIO_BUDGET = 2.0
FIRST_AUDIO_TIMEOUT = 'first_audio_timeout'
QUICK_LEAD_BYTES = int(.08 * RATE * 2)

class ProviderError(RuntimeError):
    def __init__(self, status=None):
        self.status = status
        super().__init__('speech_provider')

def remaining_audio_budget(deadline):
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise ProviderError(FIRST_AUDIO_TIMEOUT)
    return remaining

def read_key(path):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077 or info.st_nlink != 1 or not 16 <= info.st_size <= 4097:
            raise PermissionError('Private speech credential required')
        key = os.read(fd, 4098).decode('ascii').strip()
        if not 16 <= len(key) <= 4096 or any(ord(c) < 33 or ord(c) > 126 for c in key):
            raise ValueError('Invalid speech credential')
        return key
    finally:
        os.close(fd)

def segments(text, limit=1200):
    if not isinstance(text, str) or not 0 < len(text) <= 12000:
        raise ValueError('Invalid speech text')
    # Keep every character. Split only where needed to bound a request, preferably
    # on whitespace; this never truncates the spoken answer or adds inference.
    while len(text.encode('utf-8')) > limit:
        end = min(len(text), limit)
        while len(text[:end].encode('utf-8')) > limit: end -= 1
        space = text.rfind(' ', 0, end)
        if space > end // 2: end = space + 1
        yield text[:end]
        text = text[end:]
    if text: yield text

class Synthesizer:
    def __init__(self, key, connection_factory=None):
        self.key = key
        self.factory = connection_factory or (lambda: http.client.HTTPSConnection('api.fish.audio', timeout=NETWORK_TIMEOUT, context=ssl.create_default_context()))
        self.lock = threading.Lock()
        self.socket = None
        self.cancelled = threading.Event()

    def interrupt(self):
        self.cancelled.set()
        with self.lock:
            if self.socket:
                with contextlib.suppress(OSError): self.socket.shutdown(socket.SHUT_RDWR)

    def pcm(self, text, language, *, fast_fallback=False):
        if language not in {'en', 'es'}: raise ValueError('Invalid speech language')
        guard = AudioGuard(text)
        started = time.monotonic()
        deadline = started + FIRST_AUDIO_BUDGET if fast_fallback else None
        for part in segments(text):
            if self.cancelled.is_set(): return
            connection = self.factory()
            try:
                body = {'text': part, 'reference_id': VOICE, 'format': 'pcm', 'sample_rate': RATE,
                        'latency': 'balanced', 'language': language, 'normalize': True,
                        'prosody': {'speed': 1.0, 'volume': 0, 'normalize_loudness': True},
                        'chunk_length': 200, 'min_chunk_length': 50,
                        'temperature': 0.7, 'top_p': 0.7, 'repetition_penalty': 1.2,
                        'max_new_tokens': 1024}
                if deadline is not None:
                    connection.timeout = remaining_audio_budget(deadline)
                connection.connect()
                with self.lock:
                    self.socket = connection.sock
                    if self.cancelled.is_set():
                        if self.socket:
                            with contextlib.suppress(OSError): self.socket.shutdown(socket.SHUT_RDWR)
                        return
                if deadline is not None:
                    self.socket.settimeout(remaining_audio_budget(deadline))
                connection.request('POST', '/v1/tts', json.dumps(body).encode(), {
                    'Authorization': 'Bearer ' + self.key, 'Content-Type': 'application/json',
                    'Accept': 'audio/pcm', 'model': MODEL,
                })
                if deadline is not None:
                    self.socket.settimeout(remaining_audio_budget(deadline))
                response = connection.getresponse()
                if response.status != 200: raise ProviderError(response.status)
                kind = response.getheader('Content-Type', '')
                if 'json' in kind or 'text/' in kind: raise ProviderError()
                pending = b''; received = 0; first = True
                while not self.cancelled.is_set():
                    if deadline is not None:
                        self.socket.settimeout(remaining_audio_budget(deadline))
                    chunk = response.read1(4096)
                    if deadline is not None:
                        remaining_audio_budget(deadline)
                    if not chunk: break
                    if self.cancelled.is_set(): return
                    if first:
                        first = False
                        if chunk.startswith((b'RIFF', b'ID3', b'{', b'<!')): raise ProviderError()
                    pending += chunk
                    size = len(pending) // 2 * 2
                    if not size: continue
                    pcm, pending = pending[:size], pending[size:]
                    guard.packet(pcm, RATE); received += len(pcm)
                    if deadline is not None and received >= QUICK_LEAD_BYTES:
                        # The worker can release the lead now; later audio uses the normal network timeout.
                        self.socket.settimeout(NETWORK_TIMEOUT)
                        deadline = None
                    if time.monotonic() - started > 120: raise ProviderError()
                    if not self.cancelled.is_set(): yield pcm
                # http.client.read1() can return EOF even when a declared
                # Content-Length has bytes remaining.
                remaining = getattr(response, 'length', None)
                if not self.cancelled.is_set() and (pending or not received or remaining): raise ProviderError()
            except TimeoutError:
                if not self.cancelled.is_set():
                    raise ProviderError(FIRST_AUDIO_TIMEOUT if deadline is not None else None) from None
            except (OSError, http.client.HTTPException):
                if not self.cancelled.is_set(): raise ProviderError() from None
            finally:
                with self.lock: self.socket = None
                connection.close()
