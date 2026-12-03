"""Lower thinking effort for complete, low-stakes conversational turns."""
import re
from argos.language import voice_invocation
from pilot import conversation_profile


_SOCIAL = re.compile(
    r"(?:hi|hey|hello|hola|buenas|good morning|good evening|buenos dias|buenas tardes|"
    r"thanks|thank you|gracias|how are you(?: (?:doing|feeling))?(?: (?:today|now|after the update))?|"
    r"how do you feel(?: (?:today|now|after the update))?|how is it going|"
    r"como (?:estas|te sientes)(?: (?:hoy|ahora|despues de la actualizacion))?|que tal(?: (?:estas|hoy))?|"
    r"are you (?:operative|operational|online|ready|working)(?: now)?|"
    r"estas (?:operativo|en linea|listo|funcionando)(?: ahora)?|"
    r"(?:what are you|who are you|what are you made of|what can you do)|"
    r"(?:que eres|quien eres|de que estas hecho|como estas hecho|que puedes hacer))"
)
_DEEP_REQUEST = re.compile(
    r"(?:^|\b(?:and|then|y|luego) )\s*(?:(?:please|por favor) )?"
    r"(?:(?:can you|could you|would you|puedes|podrias) )?"
    r"(?:investigate|research|debug|diagnose|implement|refactor|design|build|analyse|analyze|"
    r"benchmark|investiga(?:r)?|disena(?:r)?|analiza(?:r)?|depura(?:r)?|implementa(?:r)?|"
    r"construye|construir|diagnostica(?:r)?)\b"
)
_SIMPLE_QUESTION = re.compile(
    r"(?:what (?:is|are|was|were|do you think|does)|who (?:is|was)|how (?:many|much|long)|"
    r"where (?:is|are)|when (?:is|was)|que (?:es|son|significa|te parece|opinas)|"
    r"quien (?:es|era|fue)|donde (?:esta|estan)|cuando (?:es|fue)|cuanto (?:es|mide)) .+"
)
_MIXED = re.compile(r"[.;]|\b(?:and then|then|also|while|luego|despues|ademas|mientras)\b")


def quick_dialogue(normalized_text):
    """Whole clauses only, so a greeting followed by a task retains full effort."""
    text = (voice_invocation(normalized_text) or normalized_text).removesuffix(' argos').strip(' ,')
    return bool(_SOCIAL.fullmatch(text) or (
        len(text.split()) <= 16 and _SIMPLE_QUESTION.fullmatch(text)
        and not _MIXED.search(text) and not _DEEP_REQUEST.search(text)
    ))


def select_profile(mode, normalized_text, observation=False):
    model, effort = conversation_profile(mode)
    if mode == 'auto' and not observation and _DEEP_REQUEST.search(voice_invocation(normalized_text) or normalized_text):
        return model, 'low'
    return model, effort


def _panels(workspace):
    windows = getattr(workspace, 'windows', ()) or ()
    ordered = sorted(windows, key=lambda row: (bool(row.get('minimized')), not row.get('focused')))
    return [{**{key: str(row[key])[:80] for key in ('id', 'kind', 'title', 'project', 'surface') if row.get(key)},
             **{key: True for key in ('focused', 'pinned', 'minimized') if row.get(key)}}
            for row in ordered[:10]]


def runtime_observation(host, model, effort, frame_available):
    status = host.status
    visual = getattr(host.workspace, 'visual', None) or {}
    return {
        'assistant': 'ARGOS',
        'orchestration': 'Hermes with Codex App Server',
        'reasoning': {'model': model, 'effort_this_turn': effort, 'profile': status.get('conversation_mode')},
        'conversation_ready': bool(status.get('ready')),
        'codex_availability': status.get('codex_availability'),
        'speech': {
            'output': status.get('speech_provider'), 'recognizer': status.get('recognition_model'),
            'microphone_active': bool(status.get('listening')),
        },
        'registered_capabilities': list(getattr(host.workspace, 'registered_tools', ()) or ())[:25],
        'displays_observed': len(visual.get('displays', [])),
        'workspace_panels': _panels(host.workspace),
        'image_attached_this_turn': frame_available,
    }
