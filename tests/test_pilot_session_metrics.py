"""Session timings from admitted requests. No devices or model inference."""
import asyncio
import ast
import importlib
import json
from pathlib import Path
import sys
import tempfile
import threading
import types
import unittest
from unittest.mock import patch

PILOT = Path(__file__).resolve().parents[1] / "experiments/hermes-pilot"
sys.path.insert(0, str(PILOT))
package = types.ModuleType("argos_session_metrics_test")
package.__path__ = [str(PILOT / "ui-workbench/runtime")]
sys.modules[package.__name__] = package
conversation = importlib.import_module(package.__name__ + ".conversation")
broker = importlib.import_module(package.__name__ + ".workspace_broker")


class SessionMetricsTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        paths = patch.object(conversation, "ROOT", self.root)
        paths.start()
        self.addCleanup(paths.stop)
        self.events = []
        self.host = conversation.Conversation(self.events.append, text_only=True, session_id="metrics-test")
        self.addCleanup(self.host.loop.close)
        self.host.queue = asyncio.Queue(maxsize=16)
        self.host.recognized = asyncio.Queue(maxsize=16)
        self.host.status.update(ready=True, dialogue_open=True)

    def rows(self):
        return [json.loads(row) for row in (self.root / "reports/voice-latency.jsonl").read_text().splitlines()]

    async def test_concurrent_direct_ack_keeps_original_id(self):
        ident = self.host.admit_input("clear the workspace", "text")
        self.host.status["request_id"] = ident
        def request(payload):
            self.assertEqual(broker.current_capability_request.get(), ident)
            self.host.status["request_id"] = "b" * 32
            return {"ok": True, "result": {"ok": True}}
        self.host.workspace = types.SimpleNamespace(request=request)
        await self.host.direct_operation("workspace", {"action": "clear"}, self.host.generation, "Done.")
        turn = next(r for r in self.rows() if r["record_type"] == "turn")
        self.assertEqual((turn["request_id"], turn["input_origin"], turn["outcome"]), (ident,"text_admission","completed"))
        self.assertGreaterEqual(turn["input_to_turn_seconds"], 0)
        self.assertLessEqual(turn["first_effect_ack_seconds"], turn["total_seconds"])
        self.assertIsNone(turn["first_substantive_playback_start_seconds"])
        self.assertIsNone(broker.current_capability_request.get())

    async def test_failed_native_turn_preserves_partial_timing_and_no_text(self):
        private = "PRIVATE_MEASUREMENT_123"
        text = "No, me refería a " + private
        ident = self.host.admit_input(text, "text")
        async def call(value, on_event):
            await on_event({"event": "text.delta", "text": private})
            return {"ok": False, "speech": private, "seconds": .01}
        self.host.model = types.SimpleNamespace(call=call)
        await self.host.accept(text, direct=True, request_id=ident, channel="text")
        rows = self.rows()
        turn = next(r for r in rows if r["record_type"] == "turn")
        self.assertEqual((turn["outcome"], turn["request_id"]), ("failed", ident))
        self.assertIsNotNone(turn["first_text_seconds"])
        self.assertTrue(any(r.get("user_feedback_cue") == "correction" for r in rows))
        self.assertNotIn(private, json.dumps(rows))

    def test_voice_clock_starts_at_detected_endpoint_for_grouped_speech(self):
        ident = self.host.admit_voice_segment(b"first segment","group")
        self.host.admit_voice_segment(b"last segment","group")
        self.host.input_requests[ident]["received_at"] -= 30
        self.host.end_voice_group("group")
        self.host.request_event(ident,"queued","voice",accepted=True)
        recorded = self.rows()[-1]
        self.assertEqual(recorded["input_origin"],"vad_endpoint")
        self.assertLess(recorded["elapsed_since_input_seconds"],1)
        self.assertNotIn("segment",json.dumps(recorded))

    def test_telemetry_unavailable_preserves_request(self):
        (self.root / "reports").write_text("not a directory")
        ident = self.host.admit_input("clear the workspace", "text")
        self.assertEqual(self.host.request_receipts[ident]["state"], "queued")
        self.assertTrue(any(e["type"] == "voice.telemetry_error" for e in self.events))

    async def test_live_camera_request_guides_only_the_authorized_turn(self):
        camera = importlib.import_module(package.__name__ + ".camera").CameraObservation()
        fake_frame="data:image/jpeg;base64,/9j/2Q=="
        captures=[]
        def capture(request,*,model,camera_request_id):
            self.assertTrue(model and camera.authorized_for(camera_request_id,camera_request_id))
            captures.append(camera_request_id)
            return {"status":"captured","data_url":fake_frame}
        def bind(ident, *, text, visual_source=None):
            camera.begin(ident,text,scope=True if visual_source=='camera' else None)
        self.host.workspace = types.SimpleNamespace(camera=camera,begin_turn=bind,end_turn=camera.end,
                                                   windows=[],epoch=0,development=None,request=capture)
        calls = []
        async def call(value, on_event):
            calls.append(value)
            return {"ok": True, "speech": "Tested model input.", "seconds": .01}
        self.host.model = types.SimpleNamespace(call=call)
        for text in ("With the camera view, can you see it?", "Can you see it better now?",
                     "What can a camera see?", "I'm holding this bracket. Can you see the crack?"):
            ident = self.host.admit_input(text,"text")
            await self.host.accept(text,direct=True,request_id=ident,channel="text")
        self.assertEqual([row.get("camera_frame") for row in calls],[fake_frame,fake_frame,None,fake_frame])
        self.assertEqual(captures,[calls[i]["request_id"] for i in (0,1,3)])
        expectations=[r["id"] for r in self.rows() if r.get("expected_capability") == "workspace.camera_observe"]
        self.assertEqual(expectations,captures)
        self.assertNotIn(fake_frame,json.dumps(self.rows()))

        def unavailable(*args,**kwargs):
            raise ValueError("Fixture camera unavailable")
        self.host.workspace.request=unavailable
        ident=self.host.admit_input("Look on the camera, bro.","text")
        await self.host.accept("Look on the camera, bro.",direct=True,request_id=ident,channel="text")
        self.assertEqual(len(calls),4)
        self.assertEqual(self.host.request_receipts[ident]["reason"],"camera_capture_failed")
        self.assertTrue(any(row.get("text")=="Fixture camera unavailable" for row in self.events))

    def test_accepted_camera_steer_receives_one_model_hint(self):
        from checks.tool_registry import CAMERA_TURN_HINT
        tree = ast.parse((PILOT/"checks/desktop_runtime.py").read_text())
        steer = next(node for node in tree.body if isinstance(node,ast.FunctionDef) and node.name=="steer")
        redirected=[]
        parent="a"*32
        env={"agent":types.SimpleNamespace(_codex_session=types.SimpleNamespace(_active_turn_id="turn"),
                                           redirect=lambda text:redirected.append(text) or True),
             "steering_lock":threading.RLock(),"steering_receipts":{},"turn_executing":True,
             "current_request":parent,"emit":self.events.append,"CAMERA_TURN_HINT":CAMERA_TURN_HINT}
        exec(compile(ast.Module(body=[steer],type_ignores=[]),"desktop_runtime.py","exec"),env)
        req={"text":"With the camera view, can you see it?","request_id":"b"*32,
             "active_request_id":parent,"camera_observation":True}
        env["steer"](req);env["steer"](req)
        self.assertEqual(redirected,[req["text"]+"\n"+CAMERA_TURN_HINT])
        self.assertEqual(env["steering_receipts"][req["request_id"]][0],req["text"])

    async def test_camera_choice_is_admitted_only_after_visual_clarification(self):
        camera=importlib.import_module(package.__name__+".camera").CameraObservation()
        calls=[];captures=[]
        def take(request,*,model,camera_request_id):
            self.assertTrue(camera.authorized_for(camera_request_id,camera_request_id))
            captures.append(camera_request_id)
            return {"status":"captured","data_url":"data:image/jpeg;base64,/9j/2Q=="}
        def bind(ident, *, text, visual_source=None):
            camera.begin(ident,text,scope=True if visual_source=='camera' else None)
        self.host.workspace=types.SimpleNamespace(camera=camera,begin_turn=bind,end_turn=camera.end,
                                                 request=take,windows=[],epoch=0,development=None)
        async def call(value,on_event):
            calls.append(value);return {"ok":True,"speech":"Fixture."}
        self.host.model=types.SimpleNamespace(call=call)
        recognition=asyncio.create_task(self.host.recognize_inputs())
        turns=asyncio.create_task(self.host.turns())
        try:
            for phrase in ["Look at this","the camera","the camera","mira esto","sigue con el proyecto","la cámara",
                           "Can you check?", "the camera now", "Can you check?", "not now", "the camera now",
                           "Can you look at this real quick?", "the camera now"]:
                self.host.admit_input(phrase,"text")
                await asyncio.wait_for(self.host.queue.join(),1)
                await asyncio.wait_for(self.host.recognized.join(),1)
        finally:
            recognition.cancel();turns.cancel()
            await asyncio.gather(recognition,turns,return_exceptions=True)
        self.assertEqual([row["text"] for row in calls],["the camera","the camera","sigue con el proyecto","la cámara",
                         "Can you check?","the camera now","Can you check?","not now","the camera now","the camera now"])
        self.assertEqual(captures,[calls[index]["request_id"] for index in (0,5,9)])
        self.assertEqual(calls[0]['visual_reference'],'Look at this')
        self.assertEqual(sum(row.get("reason")=="choose_camera_or_workspace" for row in self.rows()),3)

    async def test_next_input_interrupts_slow_visual_clarification_while_recognition_keeps_running(self):
        started = asyncio.Event()
        interrupted = asyncio.Event()
        async def slow_speech(*args, **kwargs):
            started.set()
            await asyncio.Event().wait()
        self.host.tts=types.SimpleNamespace(call=slow_speech, interrupt=interrupted.set)
        self.host.status.update(output_muted=False,speech_ready=True)
        self.host.workspace=types.SimpleNamespace(camera=object(),visual={},development=None)
        ingress=asyncio.create_task(self.host.recognize_inputs())
        try:
            first=self.host.admit_input("Can you look at this real quick?", "text")
            await asyncio.wait_for(started.wait(), 1)
            self.assertEqual(self.host.request_receipts[first]["state"], "awaiting_input")
            second=self.host.admit_input("the camera now", "text")
            await asyncio.wait_for(self.host.queue.join(), 1)
            pending=self.host.recognized.get_nowait()
            self.assertEqual(pending[:2], ("the camera now", second))
            self.assertEqual(self.host.input_requests[second]["visual_source"],"camera")
            self.assertTrue(interrupted.is_set())
        finally:
            ingress.cancel()
            await self.host.interrupt_speech()
            await asyncio.gather(ingress,*self.host.tasks,return_exceptions=True)
