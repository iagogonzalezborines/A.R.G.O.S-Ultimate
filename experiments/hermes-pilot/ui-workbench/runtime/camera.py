"""One explicitly requested webcam frame for the current General conversation."""
import base64
from collections import deque
import os
import re
import stat
import subprocess
import threading
import unicodedata
from pathlib import Path

FFMPEG = Path('/usr/bin/ffmpeg')
V4L2_CTL = Path('/usr/bin/v4l2-ctl')
MAX_JPEG = 512 * 1024

# A camera reference is the source of an observation. The rest of the
# request (object description, follow-up job, form of address) is independent.
_DEVICE = re.compile(
    r"\b(?:(?:the|my|your|la|mi|tu) )?(?:(?:vista|imagen|senal) de (?:la |mi |tu )?)?"
    r"(?:(?:physical|usb|live|fisica) )?(?:web ?cam|camera|camara(?: web)?)"
    r"(?: (?:feed|view|fisica))?\b"
)
_VIA = r"(?:on|in|through|at|into|from|with|using|en|por|desde|con|a|usando|a traves de)"
_OBJECT = r"(?:[a-z0-9'-]+ ){0,12}"
_LOOK = (r"(?:look|look at|take a look|have a look|peek|check|inspect|examine|analyze|see|watch|design|model|"
         r"mira(?:lo|la|me)?|observa(?:lo|la|me)?|fijate|fijarte|echale (?:un vistazo|un ojo)|echa un vistazo|"
         r"inspecciona|analiza|examina|disena|modela|recrea|ver(?:lo|la|me)|ves|ver|mirar|observar|"
         r"quiero que (?:mires|veas|observes|disenes)|necesito que (?:mires|veas|observes|disenes))")
_QUESTION = (r"(?:what (?:do|can) you see|(?:can|do) you (?:see|make out)|are you seeing|"
             r"que (?:ves|puedes ver)|(?:lo |la |me )?(?:ves|estas viendo|puedes ver(?:lo|la|me)?))")
# A fixed marker lets both word orders share the same device/preposition grammar.
_PATTERNS = (
    re.compile(rf"{_LOOK} {_OBJECT}{_VIA} @"),
    re.compile(rf"{_QUESTION} {_OBJECT}{_VIA} @"),
    re.compile(rf"{_VIA} @[ ,]+{_QUESTION}(?: (?:it|this|that|me|the object|the part|esto|la pieza))?"),
    re.compile(r"(?:use|open|check|usa|utiliza|activa|abre|mira|observa) @"),
    re.compile(rf"(?:te muestro|te enseno|te estoy (?:mostrando|ensenando)|i(?: am|'m) showing you) {_OBJECT}{_VIA} @"),
    re.compile(rf"(?:take|capture|toma|saca|haz) (?:a|one|una) (?:photo|picture|frame|foto|captura) {_VIA} @"),
)
_EXCLUDED = re.compile(
    r"\b(?:not|no|never|nunca|instead|rather|sin|without|unless|if|si|salvo|excepto|except|or|o|"
    r"tomorrow|later|manana|despues|when|cuando|hypothetically|virtual|game|juego|videojuego|visor|viewport|"
    r"blender|tutorial|instrucciones|instructions|articulo|manual|ejemplo|example|phrase|frase|script|"
    r"repeat|repite|translate|traduce|quote|cita|imagine|imagina|suppose|pretend|how to|como usar)\b"
)
_CANCEL = re.compile(
    r"\b(?:cancel(?:a|ar)?|espera|wait|stop|detente|basta|never ?mind|dont|don't|do not|"
    r"not now|ahora no|mejor no|no lo hagas|no (?:uses|captures|tomes|actives|abras|mires)|not yet)\b"
)
_PREFIX = re.compile(
    r"^(?:(?:(?:hey|oye|hola|okay|ok)[ ,]+(?:[a-z]+, )?|argos[, ]+|please[, ]+|por favor[, ]+|"
    r"(?:now|ahora)[ ,]+|(?:can|could|would|will) you (?:please )?|you can (?=(?:look|take a look|check)\b)|(?:puedes|podrias) )+)"
)
_ADDRESS = r"(?:sir|ma'am|mate|dude|bro|buddy|folks|amigo|amiga|tio|tia|colega|argos)"
_MANNER = (r"(?:otra vez|de nuevo|una vez mas|(?:un|por un) (?:segundo|momento)|"
           r"again|one more time|real quick|quickly|for me|for a (?:sec|second|moment))")


def requested(text):
    # Retain quotation marks during accent folding. A quoted command doesn't
    # match the request grammar; a quoted name in the follow-up is ordinary data.
    text = str(text).translate(str.maketrans('«»“”‘’', '""""\'\''))
    norm = unicodedata.normalize('NFKD', text).encode('ascii', 'ignore').decode().lower().strip(' ¿¡!?.,')
    if '@' in norm:  # Our grammar's marker cannot be supplied by a caller.
        return False
    sensor = _DEVICE.search(norm)
    if sensor is None:
        return False
    norm = norm[:sensor.start()] + '@' + norm[sensor.end():]
    norm = re.sub(r'\s+', ' ', norm)
    if _CANCEL.search(norm):
        return False
    command = _PREFIX.sub('', norm)
    command = re.sub(rf'^{_ADDRESS}[ ,]+', '', command)
    command = _PREFIX.sub('', command)
    for pattern in _PATTERNS:
        match = pattern.match(command)
        if not match or _EXCLUDED.search(command[:match.end()]) or re.search(r"""["`]|(?:^| )'""", command[:match.end()]):
            continue
        tail = command[match.end():]
        tail = re.sub(rf'^(?:[ ,]+{_MANNER}\b)+', '', tail)
        if not tail or re.fullmatch(rf'[., ]+{_QUESTION}(?: (?:it|this|that|me|the object|the part|esto|la pieza))?', tail):
            return True
        # An ordinary comma-set vocative can be anyone's name or nickname.
        # Conditions, alternatives and deferred/virtual actions are excluded.
        if re.fullmatch(r',\s*[a-z]+', tail) and not _EXCLUDED.search(tail):
            return True
        if re.fullmatch(rf'\s+{_ADDRESS}', tail):
            return True
        # Speech may contain a second, emphatic imperative after a complete
        # request. Accept only a restated look, never arbitrary later clauses.
        if re.fullmatch(rf'[.!]+\s*(?:you have eyes(?:,? {_ADDRESS})?[.!]+\s*)?'
                        r'(?:look(?: (?:in|again|now))?|mira(?: (?:ahora|otra vez))?)', tail):
            return True
        if re.match(r'^[., ]+(?:i am |i\x27m |it is |it\x27s |tengo |te estoy |te muestro |te enseno )', tail) and not _EXCLUDED.search(tail):
            return True
        if re.match(r'^[, ]+(?:y|para|ahora|and|to|now|please|por favor|porfa|que te|lo que|el objeto|la pieza|este|esta|this|at this)\b', tail):
            # A follow-up can ask “tell me if …” even when conditional camera
            # use itself (“look through the webcam if …”) isn't authorized.
            return True
    return False


def inputs():
    """Read kernel metadata only; alternate metadata-only V4L nodes are skipped."""
    devices = []
    for entry in Path('/sys/class/video4linux').glob('video*'):
        if not re.fullmatch(r'video[0-9]+', entry.name):
            continue
        device = Path('/dev') / entry.name
        try:
            info = device.lstat()
            if not stat.S_ISCHR(info.st_mode) or entry.joinpath('index').read_text().strip() != '0':
                continue
            if not os.access(device, os.R_OK | os.W_OK):
                continue
            devices.append(device)
        except OSError:
            continue
    return sorted(devices, key=lambda device: int(device.name[5:]))


def input_mode(device):
    """Prefer a supported MJPEG mode for this one-shot V4L2 capture."""
    if not V4L2_CTL.is_file():
        return []
    try:
        query = subprocess.run([str(V4L2_CTL), '--device', str(device), '--list-formats-ext'],
                               capture_output=True, timeout=1, env={'LC_ALL': 'C'}, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return []
    if query.returncode:
        return []
    inventory = query.stdout.decode('ascii', 'ignore')
    mjpeg = re.search(r"\[\d+\]: 'MJPG'(.+?)(?=\[\d+\]:|\Z)", inventory, re.S)
    if not mjpeg:
        return []
    modes = {}
    for block in mjpeg[1].split('Size: Discrete ')[1:]:
        size, _, intervals = block.partition('\n')
        modes[size.strip()] = set(re.findall(r'\(([\d.]+) fps\)', intervals))
    for size in ('1280x720', '960x720', '640x480'):
        for fps in ('30.000', '30', '29.970', '25.000', '25'):
            if fps in modes.get(size, ()):
                return ['-input_format', 'mjpeg', '-video_size', size, '-framerate', fps]
    return []


def capture():
    devices = inputs()
    if not devices:
        raise ValueError('No hay una cámara V4L2 accesible. Conecta la webcam y comprueba los permisos del dispositivo.')
    if not FFMPEG.is_file():
        raise ValueError('FFmpeg no está disponible para capturar la imagen.')
    device = devices[0]
    command = [str(FFMPEG), '-hide_banner', '-loglevel', 'error', '-nostdin',
               '-fpsprobesize', '0', '-analyzeduration', '1', '-probesize', '32768',
               '-f', 'video4linux2', *input_mode(device), '-i', str(device), '-an', '-frames:v', '1',
               '-vf', 'scale=960:720:force_original_aspect_ratio=decrease', '-threads', '1',
               '-c:v', 'mjpeg', '-q:v', '4', '-f', 'image2pipe', 'pipe:1']
    try:
        result = subprocess.run(command, stdin=subprocess.DEVNULL, capture_output=True,
                                env={'LC_ALL': 'C'}, timeout=6, check=False)
    except subprocess.TimeoutExpired as error:
        raise TimeoutError('La captura de la webcam no terminó en 6 segundos.') from error
    except OSError as error:
        raise ValueError('No se pudo iniciar FFmpeg para leer la webcam.') from error
    if result.returncode:
        detail = result.stderr.lower()
        for reason, kind, message in [(b'device or resource busy', OSError, 'La webcam está ocupada.'),
                                      (b'permission denied', PermissionError, 'El sistema denegó acceso a la webcam.'),
                                      (b'no space left on device', OSError, 'Faltan recursos del dispositivo para el modo de captura solicitado.'),
                                      (b'input/output error', OSError, 'El dispositivo devolvió un error de lectura.'),
                                      (b'no such device', OSError, 'El sistema ya no encuentra la webcam.')]:
            if reason in detail:
                raise kind(message)
        raise ValueError('FFmpeg no pudo capturar un fotograma de la webcam.')
    frame = result.stdout
    if len(frame) > MAX_JPEG or not frame.startswith(b'\xff\xd8') or not frame.endswith(b'\xff\xd9'):
        raise ValueError('La webcam no entregó una imagen válida. Comprueba que esté disponible.')
    return {'ok': True, 'status': 'captured', 'camera': device.name,
            'data_url': 'data:image/jpeg;base64,' + base64.b64encode(frame).decode('ascii')}


class OneShotObservation:
    """One current user request can authorize one sensor observation."""

    def __init__(self, scope, capture_frame, messages):
        self._scope = scope
        self._capture_frame = capture_frame
        self._messages = messages
        self.lock = threading.Lock()
        self.turn = None
        self.authorized = None
        self.revision = 0
        self.capturing = False
        self.request = None
        self.latest_input = None
        self.consumed = deque(maxlen=128)

    def begin(self, turn, text, *, scope=None):
        with self.lock:
            self.revision += 1
            self.turn = turn
            self.request = turn
            self.latest_input = None
            self.authorized = (scope if scope is not None else self._scope(text)) if turn and turn not in self.consumed else None

    def authorized_for(self, turn, request):
        with self.lock:
            return bool(self.turn == turn and self.request == request and self.authorized)

    def _new_steer(self, turn, request):
        # Called under self.lock, shared by steering admission and its preview.
        return bool(turn and self.turn == turn and request and request != self.request and self.latest_input in (None, request))

    def would_authorize_steer(self, turn, request, text, *, scope=None):
        with self.lock:
            return bool(self._new_steer(turn, request) and request not in self.consumed and (scope if scope is not None else self._scope(text)))

    def steer(self, turn, request, text, *, scope=None):
        with self.lock:
            if self._new_steer(turn, request):
                self.revision += 1
                self.request = request
                self.authorized = (scope if scope is not None else self._scope(text)) if request not in self.consumed else None

    def revoke(self, turn, new_input):
        with self.lock:
            if self.turn == turn:
                self.revision += 1
                self.authorized = None
                self.latest_input = new_input

    def end(self, turn):
        with self.lock:
            if self.turn == turn:
                self.revision += 1
                self.turn = None
                self.request = None
                self.latest_input = None
                self.authorized = None

    def observe(self, expected_request=None):
        with self.lock:
            if expected_request is not None and self.request != expected_request:
                raise PermissionError(self._messages[0])
            if not self.authorized:
                if self.request in self.consumed:
                    raise PermissionError(self._messages[1])
                raise PermissionError(self._messages[2])
            if self.capturing:
                raise ValueError(self._messages[3])
            revision = self.revision
            scope = self.authorized
            self.authorized = None
            self.consumed.append(self.request)
            self.capturing = True
        try:
            result = self._capture_frame(scope)
            with self.lock:
                if self.revision != revision:
                    raise ValueError(self._messages[4])
            return result
        finally:
            with self.lock:
                self.capturing = False


class CameraObservation(OneShotObservation):
    def __init__(self):
        super().__init__(requested, lambda _: capture(), (
            'La petición de cámara ya no está activa.',
            'Ya se intentó la captura de esta petición. Consulta el resultado de ese intento.',
            'Esta intervención no autoriza una foto nueva. Si hace falta una imagen, pregunta si quiere mirar por la webcam o en el workspace.',
            'La cámara ya está capturando una imagen.',
            'La petición cambió antes de completar la foto.',
        ))
