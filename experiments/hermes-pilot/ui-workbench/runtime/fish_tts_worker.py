"""Jarvis process using the existing speech-worker protocol; no credentials on IPC."""
import base64
import json
import queue
import sys
import threading
import time
from collections import OrderedDict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from runtime.machine import PILOT
from runtime.fish_speech import LABEL, MODEL, PIN, RATE, QUICK_LEAD_BYTES, Synthesizer, ProviderError, read_key
from runtime.speech_guard import SpeechGuardError

def main():
    try: key = read_key(PILOT / 'private/credentials/fish-api.key')
    except Exception as error:
        print(json.dumps({'ready': False, 'code': 'speech_credential', 'category': type(error).__name__}), flush=True)
        return
    print(json.dumps({'ready': True, 'streaming': True, 'engine_pin': PIN, 'provider': 'fish', 'voice': LABEL, 'device': 'remote', 'model': MODEL}), flush=True)
    requests = queue.Queue(maxsize=4)
    lock = threading.Lock(); pending = []; active = [None]
    def interrupt():
        with lock:
            for _, cancelled in pending: cancelled.set()
            if active[0]: active[0].interrupt()
    def incoming():
        for line in sys.stdin:
            try: request = json.loads(line)
            except ValueError: continue
            if not isinstance(request, dict): continue
            if request.get('op') == 'interrupt': interrupt(); continue
            job = (request, threading.Event())
            with lock: pending.append(job)
            requests.put(job)
        interrupt(); requests.put(None)
    threading.Thread(target=incoming, daemon=True).start()
    cache = OrderedDict()
    fixed = {'Certainly.', 'Very well.', 'One moment.', 'Enseguida.', 'De acuerdo.', 'Un momento.'}
    while True:
        job = requests.get()
        if job is None: return
        request, cancelled = job
        engine = Synthesizer(key); start = time.monotonic(); seconds = 0; packets = []; buffered = bytearray(); released = False
        with lock:
            active[0] = engine
            if cancelled.is_set(): engine.interrupt()
        def emit(pcm, hit=False):
            if not cancelled.is_set() and not engine.cancelled.is_set():
                print(json.dumps({'event': 'audio.chunk', 'pcm': base64.b64encode(pcm).decode(), 'rate': RATE, 'seconds': len(pcm)/(RATE*2), 'cache_hit': hit}), flush=True)
        try:
            text = request['text']; language = request.get('language', 'en')
            if request.get('stream') is not True: raise ValueError('Streaming required')
            # One typical PCM packet is enough to start a short conversational lead.
            quick_start = request.get('quick_start') is True
            lead_bytes = QUICK_LEAD_BYTES if quick_start else int(.16 * RATE * 2)
            ident = (text, language); hit = ident in cache
            iterator = iter(cache[ident]) if hit else engine.pcm(
                text, language, fast_fallback=quick_start and request.get('fast_fallback') is True)
            for pcm in iterator:
                if cancelled.is_set() or engine.cancelled.is_set(): break
                seconds += len(pcm)/(RATE*2)
                if text in fixed and seconds <= 6: packets.append(pcm)
                if not released:
                    buffered.extend(pcm)
                    if len(buffered) < lead_bytes: continue
                    for offset in range(0, len(buffered), 4096): emit(bytes(buffered[offset:offset+4096]), hit)
                    buffered.clear(); released = True
                else: emit(pcm, hit)
            if cancelled.is_set() or engine.cancelled.is_set(): result = {'ok': False, 'interrupted': True}
            else:
                if buffered: emit(bytes(buffered), hit)
                if text in fixed and packets and not hit:
                    cache[ident] = tuple(packets)
                    while len(cache) > 12: cache.popitem(last=False)
                result = {'ok': True, 'provider': 'fish', 'seconds': seconds, 'cache_hit': hit, 'streaming': True, 'generation_seconds': time.monotonic()-start}
        except Exception as error:
            if cancelled.is_set() or engine.cancelled.is_set(): result = {'ok': False, 'interrupted': True}
            elif isinstance(error, SpeechGuardError): result = {'ok': False, 'code': 'speech_guard', 'reason': str(error)}
            elif isinstance(error, ProviderError): result = {'ok': False, 'code': 'speech_provider', 'provider': 'fish', 'status': error.status}
            else: result = {'ok': False, 'code': 'speech_unavailable', 'category': type(error).__name__}
        finally:
            with lock:
                active[0] = None
                pending.remove(job)
        print(json.dumps(result), flush=True)

if __name__ == '__main__': main()
