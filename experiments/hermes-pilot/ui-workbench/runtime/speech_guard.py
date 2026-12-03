"""Bound one utterance by actual PCM, without an extra model or speech recognition."""
import hashlib
import math
from .speech_text import duration_limit


class SpeechGuardError(RuntimeError):
    pass


class AudioGuard:
    def __init__(self, text):
        self.limit=duration_limit(text)
        self.seconds=0
        self.last=None
        self.repeats=0

    def packet(self, pcm, rate):
        if rate!=24000 or not isinstance(pcm,bytes) or len(pcm)%2 or not 0<len(pcm)<=rate*2*5:
            raise SpeechGuardError('invalid_pcm_packet')
        seconds=len(pcm)/(rate*2)
        if self.seconds+seconds>self.limit:
            raise SpeechGuardError('duration_limit')
        # Silence is not evidence of repeated speech. Nonidentical phonetic
        # loops cannot be established from this exact-packet check.
        digest=hashlib.sha256(pcm).digest() if any(pcm) else None
        self.repeats=self.repeats+1 if digest and digest==self.last else 0
        self.last=digest
        if self.repeats>=8:
            raise SpeechGuardError('repeated_pcm_packet')
        self.seconds+=seconds
        return seconds


def frame_limit(text):
    # Qwen's 12-Hz family emits ~12.5 frames/s. Leave decoder headroom so the
    # PCM guard reports an overrun instead of silently accepting a hard cutoff.
    return min(4096,math.ceil(duration_limit(text)*12.5)+32)
