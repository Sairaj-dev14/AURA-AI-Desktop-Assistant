"""aura_config.py - every tunable in one place.

Override anything with an environment variable (AURA_<NAME>) or by saving it
in aura_data/settings.json (the UI does this for the listening mode).
"""
import json
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "aura_data"
DATA.mkdir(exist_ok=True)
MODELS_DIR = ROOT / "models"
SETTINGS_FILE = DATA / "settings.json"

def _load_dotenv():
    """Tiny .env reader (no extra package): KEY=value lines next to main.py. Real environment variables win."""
    try:
        for line in (ROOT / ".env").read_text(encoding="utf-8-sig").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))
    except Exception:
        pass


_load_dotenv()

OWN_TITLE = "AURA | Neural Workspace"      # window title; used so AURA never types into itself


def _env(name, default):
    return os.getenv("AURA_" + name, default)


def load_settings():
    try:
        return json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def save_setting(key, value):
    s = load_settings()
    s[key] = value
    try:
        SETTINGS_FILE.write_text(json.dumps(s, indent=2), encoding="utf-8")
    except Exception:
        pass


_S = load_settings()

# ------------------------------------------------------------------ brain (Ollama)
OLLAMA_HOST = _env("OLLAMA_HOST", "http://127.0.0.1:11434")     # 127.0.0.1: avoids the slow IPv6 'localhost' lookup on Windows
LLM_MODEL = _env("MODEL", "qwen2.5:3b")                         # fastest good model on a laptop CPU; qwen2.5:7b = smarter but ~2x slower
VISION_MODEL = _env("VISION_MODEL", "qwen2.5vl:3b")
USE_OCR = _env("OCR", "1") == "1"                               # fast screen reading + clicking via on-device OCR (rapidocr); the vision model is only used for pictures
NUM_CTX = int(_env("NUM_CTX", "3072"))                          # smaller context = faster prompt processing
NUM_PREDICT = int(_env("NUM_PREDICT", "260"))                   # room for a short structured answer
TEMPERATURE = float(_env("TEMP", "0.4"))
KEEP_ALIVE = -1                                                 # keep the model in RAM forever -> no reload delay
# Fast cloud brain (optional but strongly recommended: answers start in ~0.3 s instead of several seconds on a laptop CPU).
# Free key: https://console.groq.com/keys  -> put  GROQ_API_KEY=gsk_...  in .env . If the cloud is down AURA falls back to Ollama by itself.
CLOUD_KEY = os.getenv("GROQ_API_KEY", "") or _env("CLOUD_API_KEY", "")
CLOUD_BASE = _env("CLOUD_BASE_URL", "https://api.groq.com/openai/v1").rstrip("/")
CLOUD_CHAT_MODEL = _env("CLOUD_CHAT_MODEL", "llama-3.1-8b-instant")    # plain chat/questions: fastest model (first word in ~0.2 s)
CLOUD_MODEL = _env("CLOUD_MODEL", "llama-3.3-70b-versatile")     # fastest small alternative: llama-3.1-8b-instant
OWNER = _env("OWNER", "Sairaj")                                  # who AURA says built her
USE_TOOLS = _env("TOOLS", "1") == "1"                           # let the LLM call computer tools for requests the fast router missed

# ------------------------------------------------------------------ voice input
VOSK_MODEL_NAME = _env("VOSK_MODEL", "vosk-model-small-en-in-0.4")
VOSK_MODEL_PATH = Path(_env("VOSK_PATH", str(MODELS_DIR / VOSK_MODEL_NAME)))
_mic = _env("MIC", "")
MIC_DEVICE = int(_mic) if _mic.strip().lstrip("-").isdigit() else None   # None = system default microphone
WAKE_ALIASES = tuple(a.strip() for a in _env("WAKE", "aura,aurora,ora,ara,aaura").split(",") if a.strip())
LISTEN_MODE = {"direct": "lockin", "auto": "casual"}.get(_S.get("listen_mode") or _env("LISTEN_MODE", "casual"), _S.get("listen_mode") or _env("LISTEN_MODE", "casual"))        # "auto" (she decides if you are talking to her) | "wake" (say Aura) | "direct"
FOLLOWUP_SECONDS = float(_env("FOLLOWUP", "8"))                 # after AURA answers you can keep talking without the wake word
USE_WHISPER_REFINE = _env("WHISPER", "1") == "1"                # second opinion from faster-whisper, only when the fast router can't understand Vosk's text
WHISPER_MODEL = _env("WHISPER_MODEL", "small.en")               # base.en = faster, small.en = noticeably more accurate
STT_MODE = _env("STT_MODE", "fast")                             # "fast": commands the router understands run at once; only unclear speech gets a second transcription | "accurate": always re-transcribe (+0.4-1 s)
STT_ENGINE = _env("STT_ENGINE", "auto")                         # "auto": Google speech first (best accuracy, needs internet), then Whisper offline | "whisper" | "vosk"
STT_GROQ_MODEL = _env("STT_GROQ_MODEL", "whisper-large-v3")      # Groq-hosted OpenAI Whisper: "whisper-large-v3" (most accurate) | "whisper-large-v3-turbo" (a little faster)
STT_LANG = _env("STT_LANG", "en-IN")                            # Google speech language (en-IN understands Indian English best)
VOICE_LOCK = _env("VOICE_LOCK", "1") == "1"                     # once you enrol your voice ("learn my voice"), ignore other speakers
VOICE_LOCK_THRESHOLD = float(_env("VOICE_LOCK_THRESHOLD", "0.6"))   # lower = stricter (0.45 strict .. 0.75 lenient)
SPK_MODEL_NAME = "vosk-model-spk-0.4"
SPK_MODEL_PATH = MODELS_DIR / SPK_MODEL_NAME
VOICEPRINT_FILE = DATA / "voiceprint.json"

# ------------------------------------------------------------------ voice output
TTS_ENGINE = _env("TTS_ENGINE", "edge")                         # "edge" = natural neural voice (needs internet) | "sapi" = offline Windows voice
TTS_VOICE = _S.get("voice") or _env("VOICE", "en-US-AvaMultilingualNeural")           # the most natural (ChatGPT-like) young female voice. Others: en-US-EmmaMultilingualNeural, en-US-AriaNeural, en-US-JennyNeural, en-IN-NeerjaNeural
TTS_BASE_PITCH = int(_env("VOICE_PITCH", "2"))                  # Hz offset; a little above neutral sounds younger
TTS_BASE_RATE = int(_env("VOICE_RATE", "10"))                    # % offset
MAX_SPOKEN_SENTENCES = int(_env("MAX_SPOKEN", "5"))             # long answers: speak the first few, the rest stays on screen
TTS_RATE = int(_env("TTS_RATE", "2"))                           # SAPI scale -10..10
TTS_VOICE_HINT = _env("TTS_VOICE", "heera|zira|david")          # first installed voice containing one of these wins
CONFIRM_SPEECH = _env("CONFIRM_SPEECH", "0") == "1"             # speak "New tab." style confirmations too

GREETING = _env("GREETING", "Hello sir. AURA is online and ready.")   # spoken once when AURA starts; empty = silent

# ------------------------------------------------------------------ misc
SAFE_FOLDER_NAME = "AURA_Created"
