"""Play the private, presynthesized English wake reply through the existing audio path."""

import asyncio
from contextlib import closing
import os
from pathlib import Path
import stat
from tempfile import NamedTemporaryFile


RATE = 24_000
BYTES_PER_SECOND = RATE * 2
MIN_BYTES = BYTES_PER_SECOND // 25
MAX_BYTES = BYTES_PER_SECOND * 2


def _valid_pcm(pcm):
    return MIN_BYTES <= len(pcm) <= MAX_BYTES and len(pcm) % 2 == 0 and any(pcm)


def load_wake_reply(path):
    """Load a short, mono PCM16 little-endian clip without accepting linked files."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as source:
            info = os.fstat(source.fileno())
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                    or info.st_mode & 0o077 or info.st_nlink != 1):
                return None
            if not MIN_BYTES <= info.st_size <= MAX_BYTES:
                return None
            pcm = source.read(MAX_BYTES + 1)
    except OSError:
        return None
    if len(pcm) != info.st_size or not _valid_pcm(pcm):
        return None
    return pcm


def prepare_fish_wake_reply(path, credential):
    """Synthesize only the fixed reply into a private cache, outside the wake path."""
    path = Path(path)
    cached = load_wake_reply(path)
    if cached is not None or path.is_symlink() or path.exists():
        return cached

    from .fish_speech import RATE as FISH_RATE, Synthesizer, read_key

    if FISH_RATE != RATE:
        raise RuntimeError("Unexpected wake reply sample rate")
    pcm = bytearray()
    voice = Synthesizer(read_key(credential))
    with closing(voice.pcm("Sir.", "en")) as chunks:
        for chunk in chunks:
            if len(pcm) + len(chunk) > MAX_BYTES:
                return None
            pcm.extend(chunk)
    if not _valid_pcm(pcm):
        return None

    with NamedTemporaryFile(dir=path.parent, prefix=".wake-sir-", delete=False) as target:
        temporary = target.name
        try:
            target.write(pcm)
            target.close()
            try:
                os.link(temporary, path)
            except FileExistsError:
                pass
        finally:
            os.unlink(temporary)
    return load_wake_reply(path)


def _current(host, generation):
    return (generation == host.generation and not host.closed
            and host.status.get("listening") and host.status.get("dialogue_open")
            and not host.status.get("output_muted") and not host.input_active
            and not host.turn_running
            and not any(state.get("channel") == "voice" and not state.get("accepted")
                        for state in host.input_requests.values()))


async def cancel_wake_reply(host):
    task = getattr(host, 'wake_reply_task', None)
    if task is not None and not task.done():
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


async def play_wake_reply(host, pcm, generation):
    """Play one local acknowledgement if it will not interrupt a real turn."""
    if not pcm or host.mute or host.no_capture or host.speaking or not _current(host, generation):
        return False
    stream = None
    completed = False
    try:
        async with asyncio.timeout(len(pcm) / BYTES_PER_SECOND + 1.0):
            stream = await host.start_pcm(RATE, generation)
            if not _current(host, generation):
                return False
            await host.write_pcm(stream, pcm)
            await host.finish_pcm(stream, generation)
            completed = True
    except (OSError, RuntimeError):
        return False
    finally:
        if stream is not None and not completed:
            meter_task = stream[2]
            try:
                if host.player is stream[0]:
                    await host.stop_player()
            finally:
                meter_task.cancel()
                await asyncio.gather(meter_task, return_exceptions=True)
        if (stream is not None and generation == host.generation and not host.speaking
                and host.status.get("phase") == "speaking"):
            if host.turn_running:
                host.state("thinking")
            elif not host.status.get("listening"):
                host.state("off")
            else:
                host.state("listening" if host.status.get("dialogue_open") else "standby")
    return completed
