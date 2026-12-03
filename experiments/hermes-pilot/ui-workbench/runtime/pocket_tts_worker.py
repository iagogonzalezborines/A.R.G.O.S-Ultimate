"""Stream PCM from the existing, offline Pocket TTS installation."""

import base64
import contextlib
import json
import queue
import sys
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from runtime.speech_guard import AudioGuard, SpeechGuardError

PIN = 'pocket-tts/peter/pcm24k-v1'
LANGUAGES = {'en': 'english', 'es': 'spanish'}


def main(models):
    try:
        with contextlib.redirect_stdout(sys.stderr):
            import torch
            from pocket_tts import TTSModel

            torch.set_num_threads(2)
            voices = {}
            for tag, language in LANGUAGES.items():
                model = TTSModel.load_model(language=language)
                if model.sample_rate != 24000:
                    raise ValueError('Unexpected local PCM rate')
                state = model.get_state_for_audio_prompt(str(models / f'peter-{tag}.safetensors'))
                voices[tag] = model, state
    except Exception as error:
        print(json.dumps({'ready': False, 'code': 'local_speech_unavailable',
                          'category': type(error).__name__}), flush=True)
        return

    print(json.dumps({'ready': True, 'streaming': True, 'engine_pin': PIN,
                      'device': 'cpu', 'provider': 'pocket'}), flush=True)
    requests = queue.Queue(maxsize=4)
    lock = threading.Lock()
    pending = set()

    def cancel_pending():
        with lock:
            for cancelled in pending:
                cancelled.set()

    def incoming():
        for line in sys.stdin:
            try:
                request = json.loads(line)
            except ValueError:
                continue
            if not isinstance(request, dict):
                continue
            if request.get('op') == 'interrupt':
                cancel_pending()
                continue
            cancelled = threading.Event()
            with lock:
                pending.add(cancelled)
            requests.put((request, cancelled))
        cancel_pending()
        requests.put(None)

    threading.Thread(target=incoming, daemon=True).start()
    while (job := requests.get()) is not None:
        request, cancelled = job
        try:
            text = request.get('text')
            if not isinstance(text, str) or not 0 < len(text) <= 12000 or request.get('stream') is not True:
                raise ValueError('Invalid local speech request')
            model, state = voices[request.get('language', 'en')]
            guard = AudioGuard(text)
            if not cancelled.is_set():
                output = sys.stdout
                with contextlib.redirect_stdout(sys.stderr), torch.no_grad():
                    stream = model.generate_audio_stream(state, text, stop=cancelled)
                    try:
                        for audio in stream:
                            if cancelled.is_set():
                                continue
                            audio = audio.detach().cpu().flatten()
                            if not torch.isfinite(audio).all():
                                raise SpeechGuardError('nonfinite_audio')
                            pcm = (audio.clamp(-1, 1) * 32767).numpy().astype('<i2').tobytes()
                            if not pcm:
                                continue
                            seconds = guard.packet(pcm, model.sample_rate)
                            print(json.dumps({'event': 'audio.chunk', 'rate': model.sample_rate,
                                              'seconds': seconds, 'pcm': base64.b64encode(pcm).decode()}),
                                  file=output, flush=True)
                    except SpeechGuardError:
                        # Complete library thread cleanup before starting the
                        # next utterance on the same Pocket model.
                        cancelled.set()
                        with contextlib.suppress(Exception):
                            for _ in stream:
                                pass
                        raise
            result = {'ok': True, 'provider': 'pocket', 'streaming': True, 'seconds': guard.seconds}
            if not guard.seconds:
                result = {'ok': False, 'code': 'speech_unavailable'}
        except SpeechGuardError as error:
            result = {'ok': False, 'code': 'speech_guard', 'reason': str(error)}
        except Exception as error:
            result = {'ok': False, 'code': 'speech_unavailable', 'category': type(error).__name__}
        finally:
            with lock:
                pending.remove(cancelled)
        if cancelled.is_set() and result.get('code') != 'speech_guard':
            result = {'ok': False, 'interrupted': True}
        print(json.dumps(result), flush=True)


if __name__ == '__main__':
    main(Path(sys.argv[1]))
