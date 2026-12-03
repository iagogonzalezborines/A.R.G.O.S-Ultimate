"""The wake acknowledgement never makes a model call or opens a sound device in tests."""

import asyncio
import importlib
import os
from pathlib import Path
import stat
import sys
from tempfile import TemporaryDirectory
from types import ModuleType
import unittest
from unittest.mock import patch


RUNTIME = Path(__file__).resolve().parents[1] / "experiments/hermes-pilot/ui-workbench/runtime"
package = ModuleType("pilot_wake_cache_test")
package.__path__ = [str(RUNTIME)]
sys.modules[package.__name__] = package
wake = importlib.import_module(package.__name__ + ".wake_reply")
fish = importlib.import_module(package.__name__ + ".fish_speech")

PCM = b"\x05\x01" * (wake.MIN_BYTES // 2)


class MockHost:
    def __init__(self):
        self.status = {"phase": "listening", "listening": True, "dialogue_open": True}
        self.closed = self.mute = self.no_capture = self.speaking = False
        self.turn_running = self.input_active = False
        self.generation = 1
        self.input_requests = {}
        self.player = None
        self.calls = []

    def state(self, phase):
        self.status["phase"] = phase

    async def start_pcm(self, rate, generation):
        self.calls.append(("start", rate, generation))
        self.player = object()
        self.speaking = True
        self.state("speaking")
        self.meter = asyncio.create_task(asyncio.sleep(60))
        return self.player, None, self.meter

    async def write_pcm(self, stream, pcm):
        self.calls.append(("write", pcm))

    async def finish_pcm(self, stream, generation):
        self.calls.append(("finish", generation))
        self.meter.cancel()
        await asyncio.gather(self.meter, return_exceptions=True)
        self.player = None
        self.speaking = False

    async def stop_player(self):
        self.calls.append(("stop", self.player))
        self.player = None
        self.speaking = False


class WakeReplyTests(unittest.IsolatedAsyncioTestCase):
    def test_cache_requires_private_regular_audible_pcm(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "sir.pcm"
            self.assertIsNone(wake.load_wake_reply(path))
            path.write_bytes(PCM)
            path.chmod(0o600)
            self.assertEqual(wake.load_wake_reply(path), PCM)
            path.chmod(0o644)
            self.assertIsNone(wake.load_wake_reply(path))
            path.chmod(0o600)
            alias = path.with_name("alias.pcm")
            alias.symlink_to(path)
            self.assertIsNone(wake.load_wake_reply(alias))
            alias.unlink()
            os.link(path, alias)
            self.assertIsNone(wake.load_wake_reply(path))
            alias.unlink()
            for invalid in (b"", PCM + b"\x01", b"\x00" * len(PCM), b"x" * (wake.MAX_BYTES + 2)):
                path.write_bytes(invalid)
                self.assertIsNone(wake.load_wake_reply(path))

    async def test_cache_plays_in_existing_stream_and_restores_listening(self):
        host = MockHost()
        self.assertTrue(await wake.play_wake_reply(host, PCM, 1))
        self.assertEqual(host.calls, [("start", 24_000, 1), ("write", PCM), ("finish", 1)])
        self.assertEqual(host.status["phase"], "listening")

    def test_provision_generates_only_one_fixed_reply_and_preserves_cache(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "sir.pcm"
            with patch.object(fish, "read_key", return_value="fixture"), patch.object(fish, "Synthesizer") as factory:
                factory.return_value.pcm.side_effect = lambda *_: (part for part in (PCM[:800], PCM[800:]))
                self.assertEqual(wake.prepare_fish_wake_reply(path, "credential"), PCM)
                self.assertEqual(wake.prepare_fish_wake_reply(path, "credential"), PCM)
                factory.return_value.pcm.assert_called_once_with("Sir.", "en")
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            self.assertEqual(list(path.parent.iterdir()), [path])

    async def test_muted_simulated_and_queued_input_leave_audio_untouched(self):
        for flag in ("mute", "no_capture", "speaking", "turn_running", "input_active"):
            host = MockHost()
            setattr(host, flag, True)
            self.assertFalse(await wake.play_wake_reply(host, PCM, 1), flag)
            self.assertEqual(host.calls, [], flag)
        host = MockHost()
        host.status["output_muted"] = True
        self.assertFalse(await wake.play_wake_reply(host, PCM, 1))
        host.status["output_muted"] = False
        self.assertFalse(await wake.play_wake_reply(host, PCM, 0))
        host.input_requests["next"] = {"channel": "voice", "accepted": False}
        self.assertFalse(await wake.play_wake_reply(host, PCM, 1))
        self.assertEqual(host.calls, [])

    async def test_barge_in_cleans_up_only_the_cached_reply_stream(self):
        for replace in (False, True):
            with self.subTest(replace=replace):
                host = MockHost()
                writing = asyncio.Event()

                async def blocked_write(stream, pcm):
                    writing.set()
                    await asyncio.sleep(60)

                host.write_pcm = blocked_write
                task = asyncio.create_task(wake.play_wake_reply(host, PCM, 1))
                await asyncio.wait_for(writing.wait(), 1)
                player = host.player
                if replace:
                    host.player = object()
                    host.generation += 1
                task.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await asyncio.wait_for(task, 1)
                self.assertTrue(host.meter.cancelled())
                if replace:
                    self.assertEqual(host.calls, [("start", 24_000, 1)])
                    self.assertIsNotNone(host.player)
                else:
                    self.assertEqual(host.calls[-1], ("stop", player))
                    self.assertIsNone(host.player)
