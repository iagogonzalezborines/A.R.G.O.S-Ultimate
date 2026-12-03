"""Derive one explicit live-image scope from the current user input."""
import base64
import re
import unicodedata

from .camera import OneShotObservation, requested as camera_requested

JPEG_PREFIX = 'data:image/jpeg;base64,'
MAX_JPEG = 512 * 1024
_PREFIX = re.compile(r'^(?:(?:hey argos|oye argos|argos|please|por favor)[, :]+|(?:can|could|would) you (?:please )?|(?:puedes|podrias) )+')
_SEE = (
    r'(?:look at|take a look at|have a look at|inspect|check|describe|analyze|see|view|'
    r'tell me what you see (?:in|on)|what (?:can|do) you see (?:in|on)|what is (?:in|on)|'
    r'mira|ver|ves|observa|inspecciona|revisa|describe|analiza|fijate en|'
    r'dime que ves en|que ves en|que hay en)'
)
_INTERFACE = (
    r'(?:(?:your|the|argos(?:\x27s)?|tu|la|el) )?(?:new |nueva |nuevo )?'
    r'(?:interface|ui|workspace|layout|interfaz|espacio de trabajo|escritorio de argos)'
    r'(?: (?:of argos|de argos|actual|current|ahora mismo|right now))?'
)
_OPINION = r'(?:what (?:do you think|is your opinion) (?:of|about|on)|tell me what you think (?:of|about)|que (?:opinas de|te parece)|dime que te parece)'
_DISPLAY = r'(?:(?:the|my|la|el|mi) )?(?:monitor|screen|display|pantalla)(?: (?:number|numero))? (?P<ordinal>[1-9][0-9]?)'
_CONNECTOR = r'(?:(?:the|my|la|el|mi) )?(?:(?:monitor|screen|display|pantalla) )?(?P<connector>(?:dp|hdmi(?:-a)?|edp|dvi(?:-d)?)-[1-9][0-9]*(?:-[1-9][0-9]*)?)'
_ALL = r'(?:all (?:my |the )?(?:monitors|screens|displays)|todas (?:mis |las )?pantallas|todos (?:mis |los )?monitores)'
_CURRENT = r'(?:my (?:screen|desktop)|(?:the )?(?:current|active) (?:monitor|screen|display)|mi (?:pantalla|escritorio)|la pantalla (?:actual|activa))'
_FOLLOWUP = r'(?:(?:,? and tell me what you see|,? y dime que ves|,? please|,? por favor| right now| ahora mismo))?'

_VISUAL = re.compile(
    r"\b(?:look|see|watch|visible|inspect|showing|check|describe|identify|recognize|"
    r"mira\w*|ver(?:lo|la|me)?|ves|viendo|veas|visible|fija\w*|observ\w*|"
    r"mostrando|ensenando|describe|identifica|reconoce|revisa|que (?:es|pone|dice))\b"
)
_REFERENT = re.compile(
    r"\b(?:this|that|it|here|now|again|these|those|i am showing you|i'm showing you|"
    r"esto|eso|aqui|ahi|ahora|otra vez|lo ves|la ves|te (?:estoy )?(?:mostrando|ensenando))\b"
)
_DEICTIC_LOOK = re.compile(r"\b(?:look|see|visible|mira\w*|ver(?:lo|la|me)?|ves|viendo|observ\w*)\b")
_DIGITAL_REFERENT = re.compile(r"\b(?:this (?:code|file|message|pdf|document|diagram|screenshot)|"
                              r"(?:este|esta) (?:codigo|archivo|mensaje|pdf|documento|diagrama|captura))\b")
_SHOWING = re.compile(r"\b(?:(?:i'm|i am) showing you|te estoy (?:mostrando|ensenando))\b")
_PHYSICAL_OBJECT = re.compile(r"\b(?:part|piece|bracket|screw|print|object|pieza|soporte|tornillo|impresion|objeto|medidor)\b")
_PHYSICAL = re.compile(
    r"\b(?:in (?:my|our) hands?|i(?:'m| am) holding|holding (?:this|it|the)|"
    r"in front of (?:me|the camera)|"
    r"on the (?:desk|table) in front of me|en (?:mi |la )?mano|en mis manos|"
    r"(?:tengo|sujeto) .*? delante|"
    r"esta (?:mas )?cerca de (?:la|mi) (?:webcam|camara)|(?:it's|it is) (?:close|closer) to (?:the|my) (?:webcam|camera))\b"
)
_ARGOS_VIEW = re.compile(r"\b(?:this (?:tab|panel|viewer)|your interface|argos(?:'s)? (?:interface|workspace)|"
                        r"in (?:my|your|the|this) workspace|en (?:mi|tu|el|este) workspace|"
                        r"(?:esta|esa) (?:pestana|ventana|interfaz)|(?:este|ese) (?:panel|visor)|tu interfaz|interfaz de argos)\b")
_DESKTOP_VIEW = re.compile(r"\b(?:on (?:my|the|this) screen|on (?:my|the) desktop|on this monitor|"
                          r"(?:en|de) (?:mi|la|esta) pantalla|(?:en|de) (?:mi|el) escritorio)\b")
_NAMED_DISPLAY = re.compile(rf'\b(?:{_DISPLAY}|{_CONNECTOR})\b')
_RESTRICTED = re.compile(
    r"^(?:if |si |imagina |imagine |suppose |repite |repeat |translate |traduce |how to |como usar )|"
    r"^(?:i (?:can )?see|(?:ya )?(?:lo |la )?veo)\b|"
    r"\b(?:tomorrow|manana|later|despues|never|nunca|virtual|game|videojuego|juego|tutorial|"
    r"(?:do not|don't|no) (?:look|see|capture|open|use|mires?|veas|uses?|captures?|abras?)|"
    r"without (?:the |my )?(?:camera|webcam)|sin (?:la )?(?:camara|webcam))\b"
)


def requested_scope(text):
    value = unicodedata.normalize('NFKD', str(text)).encode('ascii', 'ignore').decode().casefold()
    value = ' '.join(value.strip(' .!?').split())
    value = _PREFIX.sub('', value)
    value = re.sub(r'^(?:i want you to|quiero que|necesito que) ', '', value)
    if re.fullmatch(rf'(?:{_SEE}|{_OPINION}) {_INTERFACE}{_FOLLOWUP}', value):
        return 'argos_window'
    if re.fullmatch(rf'{_SEE} {_ALL}{_FOLLOWUP}', value):
        return 'all'
    if re.fullmatch(rf'{_SEE} {_CURRENT}{_FOLLOWUP}', value):
        return 'active'
    monitor = re.fullmatch(rf'{_SEE} (?:{_DISPLAY}|{_CONNECTOR}){_FOLLOWUP}', value)
    if monitor:
        return int(monitor['ordinal']) if monitor['ordinal'] else monitor['connector'].upper().replace('EDP-', 'eDP-')
    return None


def visual_intent(text, *, recent=None, focused=False):
    """Resolve a fresh look from user wording and the last confirmed source.

    Return an inferred source and whether an unresolved reference needs a choice.
    Explicit requests retain their existing per-source grants in the broker.
    """
    if camera_requested(text) or requested_scope(text) is not None:
        return None, False
    value = unicodedata.normalize('NFKD', text.replace('’', "'")).encode('ascii', 'ignore').decode().casefold()
    value = ' '.join(value.strip(' .!?').split())
    value = _PREFIX.sub('', value)
    if not value or any(mark in text for mark in '"`«»“”') or _RESTRICTED.search(value):
        return None, False
    physical = bool(_PHYSICAL.search(value))
    showing = bool(_SHOWING.search(value))
    visual = bool(_VISUAL.search(value))
    if not visual and not physical:
        return None, False
    argos = bool(_ARGOS_VIEW.search(value))
    named_displays = {match[0] for match in _NAMED_DISPLAY.finditer(value)} if visual else set()
    desktop = bool(named_displays or _DESKTOP_VIEW.search(value))
    if sum((physical, argos, desktop)) > 1:
        return None, True
    if physical and (visual or showing):
        return 'camera', False
    if desktop:
        if len(named_displays) > 1:
            return None, True
        if named_displays:
            return requested_scope('look at ' + next(iter(named_displays))), False
        return 'active', False
    if argos:
        return 'argos_window', False
    if showing and _PHYSICAL_OBJECT.search(value):
        return 'camera', False
    if showing or (_DEICTIC_LOOK.search(value) and _REFERENT.search(value)):
        # A recently observed source wins over an unrelated focused panel.
        if recent is not None and not (recent == 'camera' and _DIGITAL_REFERENT.search(value)):
            return recent, False
        return ('argos_window', False) if focused else (None, True)
    return None, False


def chosen_source(text):
    """Resolve a short source selection as an answer to a current question."""
    text = re.sub(r'(?:,? (?:please|por favor|now|ahora))+$', '', text).strip()
    text = re.sub(r'^(?:por|on|through) ', '', text)
    if text in {'camera', 'the camera', 'webcam', 'the webcam', 'camara', 'la camara', 'la webcam'}:
        return 'camera'
    if text in {'workspace', 'the workspace', 'interfaz', 'la interfaz', 'el workspace'}:
        return 'argos_window'
    if text in {'screen', 'the screen', 'desktop', 'the desktop', 'pantalla', 'la pantalla', 'el escritorio'}:
        return 'active'
    return requested_scope('look at ' + text)


def validate_image(frame):
    if not isinstance(frame, str) or not frame.startswith(JPEG_PREFIX) or len(frame) > len(JPEG_PREFIX) + 699052:
        raise ValueError('The desktop did not return a bounded JPEG frame.')
    data = base64.b64decode(frame[len(JPEG_PREFIX):], validate=True)
    if len(data) > MAX_JPEG or not (data.startswith(b'\xff\xd8') and data.endswith(b'\xff\xd9')):
        raise ValueError('The desktop did not return a valid JPEG frame.')
    return frame


class WorkspaceObservation(OneShotObservation):
    def __init__(self, capture_frame):
        super().__init__(requested_scope, capture_frame, (
            'That live-image request is no longer active.',
            'This request already used its live screenshot.',
            'Ask the user to name the ARGOS interface or a monitor in the current request.',
            'A live screenshot is already being captured.',
            'The user input changed before the screenshot finished.',
        ))
