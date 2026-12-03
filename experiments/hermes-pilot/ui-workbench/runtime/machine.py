"""Controller-owned installation paths; never derived from model/tool arguments."""
import json
from pathlib import Path
import pwd
import os
import re

PILOT = Path(__file__).resolve().parents[2]
CONFIG_PATH = PILOT / 'installation.json'
CONFIG = json.loads(CONFIG_PATH.read_text()) if CONFIG_PATH.exists() else {}
USER_HOME = Path(CONFIG.get('user_home', pwd.getpwuid(os.getuid()).pw_dir))
OPERATIONAL_ROOT = Path(CONFIG.get('operational_root', PILOT.parents[1]))
ARGOS_SRC = OPERATIONAL_ROOT / 'src'
PROTECTED_ROOTS = (OPERATIONAL_ROOT.resolve(), PILOT.resolve())
STT_PYTHON = Path(CONFIG.get('stt_python', USER_HOME / '.local/share/argos/voice-env/bin/python'))
MICROPHONE = CONFIG.get('microphone', 'alsa_input.usb-SteelSeries_SteelSeries_Arctis_Nova_5X-00.mono-fallback')

# Explicit device selection preserves the existing CUDA path on the original host.
SPEECH_DEVICE = CONFIG.get('speech_device', 'cuda')
if SPEECH_DEVICE not in {'cpu', 'cuda'}:
    raise ValueError('speech_device must be cpu or cuda')

def recognition_device(configured, override=PILOT/'private/stt-cpu-boot', boot=Path('/proc/sys/kernel/random/boot_id')):
    """An explicit CPU choice for recognition expires with the Linux boot."""
    try:
        selected=override.read_text().strip()
        if selected and selected==boot.read_text().strip():
            return 'cpu'
    except FileNotFoundError:
        pass
    return configured


SPEECH_PROVIDER = CONFIG.get('speech_provider', 'qwen')
if SPEECH_PROVIDER not in {'qwen', 'fish'}:
    raise ValueError('speech_provider must be qwen or fish')
SPEECH_LOCAL_FALLBACK = CONFIG.get('speech_local_fallback', True)
if type(SPEECH_LOCAL_FALLBACK) is not bool:
    raise ValueError('speech_local_fallback must be a boolean')

# Opt-in spellings explicitly corrected by this user; not guessed homophones or
# a global rewrite of arbitrary people. Typed input and literal/code spelling
# instructions are left untouched. This runs inside STT, once per decode.
SPEECH_SPELLINGS={}
_configured_spellings=CONFIG.get('speech_confirmed_spellings',{})
if not isinstance(_configured_spellings,dict):_configured_spellings={}
for heard,written in list(_configured_spellings.items())[:16]:
    if all(isinstance(v,str) and 1<len(v)<=40 and all(c.isalpha() or c in " -'" for c in v) for v in (heard,written)):
        SPEECH_SPELLINGS[heard]=written
SPEECH_NAME_HINTS=list(dict.fromkeys(SPEECH_SPELLINGS.values()))

def confirmed_speech_names(text):
    if not SPEECH_SPELLINGS or re.search(r'(?i)\b(?:spell|spelled|spelling|letter|letra|deletrea|identifier|variable|literal|codigo|código)\b|\b(?:with|con)\s+(?:an?\s+)?(?:[a-z]|eye|why)\b',text):return text,0
    lookup={k.casefold():v for k,v in SPEECH_SPELLINGS.items()}
    pattern=r"(?<![\w@./:-])(?:"+'|'.join(re.escape(k) for k in lookup)+r")(?![\w./:-])"
    return re.subn(pattern,lambda m:lookup[m[0].casefold()],text,flags=re.I)
