"""One-off camera observations via General's real workspace MCP image contract."""
import base64
import importlib
import json
import shutil
import subprocess
import sys
import tempfile
import threading
import types
import unittest
from pathlib import Path
from unittest.mock import patch

P = Path(__file__).resolve().parents[1] / 'experiments/hermes-pilot'
sys.path.insert(0, str(P))
package = types.ModuleType('pilot_camera_tests')
package.__path__ = [str(P/'ui-workbench/runtime')]
sys.modules[package.__name__] = package
broker_module = importlib.import_module(package.__name__ + '.workspace_broker')
camera = importlib.import_module(package.__name__ + '.camera')


class CameraTests(unittest.TestCase):
    def test_spoken_camera_request_with_repeated_imperative_and_present_time_lead(self):
        for text in ("You can look in the camera. You have eyes, bro. Look in.",
                     "You can look through the webcam.",
                     "Now look at this object in the camera, I'm showing you the previous prints I did.",
                     "Ahora, mira esta pieza con la cámara."):
            with self.subTest(text=text):
                self.assertTrue(camera.requested(text))
        for text in ("If you want to look at the camera here.", "It's close to the camera now.",
                     "You can look in the camera tomorrow.", "Now look through the webcam. In the game.",
                     "You can look in the camera. You have eyes, bro. Don't look in."):
            with self.subTest(text=text):
                self.assertFalse(camera.requested(text))

    def test_camera_negotiates_advertised_compressed_mode_and_reports_device_errors(self):
        formats = b"""[0]: 'YUYV' (Uncompressed)
Size: Discrete 1920x1080
Interval: Discrete 0.200s (5.000 fps)
[1]: 'MJPG' (Motion-JPEG)
Size: Discrete 640x480
Interval: Discrete 0.033s (30.000 fps)
Size: Discrete 1280x720
Interval: Discrete 0.033s (30.000 fps)
Size: Discrete 1920x1080
Interval: Discrete 0.033s (30.000 fps)
"""
        with patch.object(camera.V4L2_CTL.__class__, 'is_file', return_value=True):
            for supported in (True, False):
                metadata = formats if supported else formats.partition(b"[1]: 'MJPG'")[0]
                with patch.object(camera.subprocess,'run',return_value=types.SimpleNamespace(returncode=0,stdout=metadata)) as query:
                    options = camera.input_mode(Path('/dev/video0'))
                    self.assertEqual(query.call_args.args[0][-1], '--list-formats-ext')
                self.assertEqual(options,['-input_format','mjpeg','-video_size','1280x720','-framerate','30.000'] if supported else [])
        busy = types.SimpleNamespace(returncode=1, stderr=b'Device or resource busy', stdout=b'')
        timeout = subprocess.TimeoutExpired('ffmpeg', 6)
        for result, error, message in ((busy, OSError, 'ocupada'), (timeout, TimeoutError, '6 segundos')):
            with self.subTest(error=error.__name__), patch.object(camera, 'inputs', return_value=[Path('/dev/video0')]), patch.object(camera, 'input_mode', return_value=[]), patch.object(camera.subprocess, 'run', side_effect=[result]) as runner:
                with self.assertRaisesRegex(error, message):
                    camera.capture()
                self.assertEqual(runner.call_count, 1)

    def test_physical_sensor_as_source_with_natural_address_and_word_order(self):
        for text in ('Look on the camera, bro.', 'Look in the camera, Sam.', 'Check on the webcam, mate.',
                     'Could you look at this on the camera, please?', 'Hey Argos, look into the webcam.',
                     'Buddy, take a look through my webcam', 'look on the camera bro', 'Look at the camera, Alex.',
                     'Mira en la cámara, tío', 'Amigo, mira esta pieza por la cámara.',
                     'Oye, échale un vistazo con la cámara', '¿Podrías fijarte en mi webcam, porfa?',
                     'Míralo en la cámara, Alex.', '¿Me ves desde la cámara?',
                     'Look through the camera for me.', 'Could you look at my camera for a sec?',
                     'Can you check my webcam real quick?', 'Mira en la cámara un segundo.',
                     '¿Me estás viendo por la cámara?', 'Are you seeing this with the camera?',
                     'Check the camera, it’s my headset.', 'Look into the webcam. I am holding it.'):
            with self.subTest(text=text):
                self.assertTrue(camera.requested(text))
        for text in ('Look at this.', 'Can you see it?', 'Look on the camera, tomorrow.',
                     'Look at the camera in the video game', 'Look at the game through the virtual camera',
                     'Look in the camera settings, bro', 'Mira en la cámara del juego',
                     'Oye, no mires en la cámara', 'Bro, if I ask later, look at the camera',
                     'Amigo, repite: mira en la cámara', 'Look up how to look through the camera',
                     'Look at the quote "look on the camera, bro."', "Look at 'look through the webcam and report'.",
                     'Mira en la cámara cuando te lo pida', 'Look on the camera, wait.'):
            with self.subTest(text=text):
                self.assertFalse(camera.requested(text))
    def test_observation_questions_in_either_order_and_explicit_retake(self):
        for text in ('With the camera view, can you see it?', 'Can you see this through my camera?',
                     'Using the webcam, what can you see?', 'Look through the camera again, please.',
                     'Con la vista de la cámara, ¿lo ves?', '¿Puedes verlo con la cámara?',
                     'Mira por la cámara otra vez', 'Mira con la cámara de nuevo y describe la pieza',
                     'Te estoy enseñando la base por la cámara, ¿la ves?',
                     'I’m showing you the base on camera. Can you see it?'):
            with self.subTest(text=text):
                self.assertTrue(camera.requested(text))
        for text in ('With the virtual camera view, can you see it?', 'Can you see it in the CAD viewport?',
                     'Explícame cómo ver esto con la cámara', 'With the camera view, can you see it if I allow you?',
                     'Mira por la cámara otra vez si yo te aviso', 'Do not look through the camera again',
                     'Repeat “With the camera view, can you see it?”', '¿Puedes ver el modelo en el visor?',
                     'Te voy a enseñar la base mañana con la cámara'):
            with self.subTest(text=text):
                self.assertFalse(camera.requested(text))

    def test_named_physical_camera_in_a_current_positive_request(self):
        for text in ('Mira este objeto con la cámara y diseña un soporte',
                     'Argos, ¿qué ves por la cámara?', 'Usa la cámara para observar la pieza',
                     'Diseña esta pieza usando mi webcam', 'Please look through my camera and describe this',
                     'Mira esta taza roja con mi cámara', 'Quiero que mires el soporte que tengo aquí con la cámara',
                     'Mira con la cámara lo que te enseño', 'Te enseño el adaptador por la cámara',
                     'Usa la cámara y dime si tiene un orificio', 'Use the webcam and tell me if it fits',
                     'Mira por la cámara y recuerda esta pieza como “Ficha Nimbo”',
                     'Usa la cámara y guarda una nota llamada «Guía del émbolo»',
                     'Please use the webcam and remember this part as "Shaft A"'):
            with self.subTest(text=text):
                self.assertTrue(camera.requested(text))
        for text in ('¿Podríamos usar la cámara?', 'No abras la webcam', 'Describe la cámara del modelo',
                     'Si uso la cámara, ¿qué pasaría?', 'Explain this phrase: use the webcam', '«Usa la cámara»',
                     'Mira la nota de cómo se usa la cámara', 'Usa la cámara del visor 3D',
                     'Usa la cámara o carga un archivo', 'Usa la cámara si te doy permiso',
                     'Look through the camera if necessary', 'Mira este tutorial con la cámara',
                     'Usa la cámara y espera, ahora no lo hagas', '“Mira por la cámara y recuerda esta pieza”',
                     "‘Use the camera’", '"Usa la cámara"', 'Si digo «mira por la cámara», ¿qué haces?',
                     'Mira por la cámara y llámala “Émbolo”, espera, ahora no lo hagas'):
            with self.subTest(text=text):
                self.assertFalse(camera.requested(text))

    def test_turn_interruption_drops_the_inflight_frame_and_steer_must_grant_again(self):
        start, finish = threading.Event(), threading.Event()
        observation = camera.CameraObservation()
        errors = []
        def frame():
            start.set()
            self.assertTrue(finish.wait(2))
            return {'data_url': 'fixture'}
        def observe():
            try:
                observation.observe()
            except ValueError as error:
                errors.append(str(error))
        observation.begin('r', 'Use the webcam')
        self.assertTrue(observation.authorized_for('r', 'r'))
        with patch.object(camera, 'capture', side_effect=frame) as capture:
            worker = threading.Thread(target=observe)
            worker.start()
            self.assertTrue(start.wait(2))
            observation.revoke('r', 'cancel')
            # Late native steering admission for an older camera utterance.
            self.assertFalse(observation.would_authorize_steer('r', 'old', 'Use the webcam'))
            observation.steer('r', 'old', 'Use the webcam')
            finish.set()
            worker.join(3)
            self.assertTrue(errors)
            with self.assertRaises(PermissionError): observation.observe()
            observation.revoke('r', 'new')
            self.assertFalse(observation.authorized_for('r', 'new'))
            self.assertTrue(observation.would_authorize_steer('r', 'new', 'Mira este objeto con la cámara'))
            with self.assertRaises(PermissionError): observation.observe()
            observation.steer('r', 'new', 'Mira este objeto con la cámara')
            self.assertTrue(observation.authorized_for('r', 'new'))
            self.assertEqual(observation.observe(), {'data_url': 'fixture'})
            self.assertFalse(observation.authorized_for('r', 'new'))
            with self.assertRaises(PermissionError): observation.observe()
            observation.steer('r', 'new', 'Mira este objeto con la cámara')
            with self.assertRaises(PermissionError): observation.observe()
            observation.end('r')
            observation.begin('r', 'Mira este objeto con la cámara')
            with self.assertRaises(PermissionError): observation.observe()
            self.assertEqual(capture.call_count, 2)

    def test_absent_device_and_no_path_or_ui_override(self):
        with patch.object(camera, 'inputs', return_value=[]), patch.object(camera.subprocess, 'run') as runner:
            with self.assertRaisesRegex(ValueError, 'Conecta la webcam'): camera.capture()
            runner.assert_not_called()
        broker = broker_module.WorkspaceBroker.__new__(broker_module.WorkspaceBroker)
        broker.camera = camera.CameraObservation()
        broker.camera.begin('r', 'use the webcam')
        for args, options in [({'action':'camera_observe','path':'/tmp/elsewhere'}, {'model':True}),
                              ({'action':'camera_observe'}, {'user':True})]:
            with self.assertRaises(PermissionError): broker.request({'tool':'workspace','arguments':args},**options)

    def test_superseded_host_request_cannot_consume_a_new_grant(self):
        observation = camera.CameraObservation()
        observation.begin('first', 'Look on the camera, bro.')
        started, proceed = threading.Event(), threading.Event()
        denied = []
        def queued_host():
            started.set()
            if not proceed.wait(2): return
            try:
                observation.observe(expected_request='first')
            except PermissionError:
                denied.append(True)
        with patch.object(camera, 'capture', return_value={'synthetic': True}) as capture:
            worker = threading.Thread(target=queued_host)
            worker.start()
            self.assertTrue(started.wait(2))
            observation.revoke('first', 'second')
            observation.steer('first', 'second', 'Mira por la cámara otra vez')
            proceed.set()
            worker.join(3)
            self.assertEqual(denied, [True])
            capture.assert_not_called()
            self.assertTrue(observation.observe(expected_request='second')['synthetic'])
            capture.assert_called_once_with()

    @unittest.skipUnless(shutil.which('ffmpeg'), 'FFmpeg required')
    def test_synthetic_camera_frame_crosses_actual_broker_and_mcp_once(self):
        # The sole device boundary is replaced by FFmpeg's generated test image.
        real_run = subprocess.run
        def synthesize(command, **kwargs):
            self.assertEqual(command[command.index('-i')+1], '/dev/video0')
            start = command.index('-f')
            self.assertEqual(command[command.index('-input_format')+1], 'mjpeg')
            command = command[:start]+['-f','lavfi','-i','testsrc=size=320x180:rate=1']+command[command.index('-i')+2:]
            return real_run(command, **kwargs)
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root/'workspaces').mkdir()
            (root/'ui-workbench/reports').mkdir(parents=True)
            with patch.object(broker_module,'ROOT',root/'ui-workbench'):
                broker = broker_module.WorkspaceBroker(lambda event:None,lambda value:value,
                    files=broker_module.Files({'Fixture':root}),socket_path=root/'broker.sock')
                broker.begin_turn('voice-request',text='Look on the camera, bro.')
                broker.serve()
                try:
                    # Mount-point substitution only; all messages go through the actual socket and adapters.
                    code = """import sys, runpy, socket
original=socket.socket.connect
def connect(self,path):
 return original(self,sys.argv[2] if path=='/run/argos-workspace.sock' else path)
socket.socket.connect=connect
sys.path.insert(0,sys.argv[1])
runpy.run_path(sys.argv[1]+'/workspace_mcp.py',run_name='__main__')
"""
                    commands=[{'method':'tools/list'}]+[{'method':'tools/call','params':{'name':'workspace','arguments':{'action':'camera_observe'}}}]*2
                    payload=''.join(json.dumps(dict(c,id=i+1))+'\n' for i,c in enumerate(commands))
                    with patch.object(camera,'inputs',return_value=[Path('/dev/video0')]),patch.object(camera,'input_mode',return_value=['-input_format','mjpeg','-video_size','1280x720','-framerate','30.000']),patch.object(camera.subprocess,'run',side_effect=synthesize) as captured:
                        child=real_run([sys.executable,'-c',code,str(P/'checks'),str(broker.socket_path)],
                                       input=payload,text=True,capture_output=True,check=True,timeout=12)
                        self.assertEqual(captured.call_count,1)
                    tools,first,duplicate=[json.loads(line)['result'] for line in child.stdout.splitlines()]
                    tool=next(t for t in tools['tools'] if t['name']=='workspace')
                    self.assertIn('camera_observe',tool['inputSchema']['properties']['action']['enum'])
                    self.assertFalse(first['isError'])
                    metadata,image=first['content']
                    self.assertNotIn('data_url',metadata['text'])
                    self.assertEqual(image['type'],'image')
                    self.assertEqual(image['mimeType'],'image/jpeg')
                    frame=base64.b64decode(image['data'],validate=True)
                    self.assertTrue(frame.startswith(b'\xff\xd8') and frame.endswith(b'\xff\xd9'))
                    self.assertTrue(duplicate['isError'])
                    audit=(root/'ui-workbench/reports/workspace-capability-audit.jsonl').read_text()
                    self.assertNotIn(image['data'][:64],audit)
                finally:
                    broker.close()
