"""aura_voice.py - premium voices (the kind ChatGPT and Gemini use) for Hindi and English.

The free Microsoft voice can only change speed and pitch. These can act: warm, excited, worried, whispering, in real Hindi.
Add ONE key to .env (AURA picks it up by itself; the Microsoft voice stays as the automatic fallback):

  ELEVENLABS_API_KEY=...   best Hindi + emotion, quick sign-up, small free monthly quota        (AURA_ELEVEN_VOICE, AURA_ELEVEN_MODEL)
  OPENAI_API_KEY=...       gpt-4o-mini-tts, same voice family as ChatGPT, paid but cheap         (AURA_OPENAI_VOICE)
  GOOGLE_TTS_API_KEY=...   Google Cloud "Chirp 3 HD" voices, very natural, big free quota       (AURA_GOOGLE_VOICE)
  GEMINI_API_KEY=...       Gemini speech with emotion prompts (free tier is rate limited)       (AURA_GEMINI_VOICE)

AURA_PREMIUM=auto|elevenlabs|openai|google|gemini|off      AURA_PREMIUM_FOR=all|hindi
"""
import base64
import hashlib
import io
import os
import re
import time
import wave

import aura_config as cfg

KEYS = {"elevenlabs": "ELEVENLABS_API_KEY", "openai": "OPENAI_API_KEY", "google": "GOOGLE_TTS_API_KEY", "gemini": "GEMINI_API_KEY"}
ORDER = ["elevenlabs", "openai", "google", "gemini"]
_down = {}                                       # provider -> time until which it is paused after an error
_noted = set()

# emotion (from aura_tts / aura_lang) -> how to ask for it
STYLE = {
    "excited": "excitedly and happily, with a big smile", "warm": "warmly and kindly, with a smile", "tender": "softly, tenderly and affectionately",
    "caring": "gently and caringly, like comforting a close friend", "soft": "softly and quietly", "sad": "sadly and apologetically",
    "grave": "seriously and carefully", "surprised": "with surprise and delight", "proud": "proudly and encouragingly", "playful": "playfully, teasing a little",
    "thinking": "slowly and thoughtfully, like thinking aloud", "sure": "confidently and cheerfully", "curious": "with curiosity", "calm": "naturally and conversationally",
    "teasing": "playfully, teasing a little", "laugh": "with a little laugh",
}
# ElevenLabs: lower stability = more emotional range
_EL = {"excited": (0.25, 0.7), "warm": (0.4, 0.55), "tender": (0.45, 0.5), "caring": (0.45, 0.5), "sad": (0.4, 0.5), "grave": (0.6, 0.3), "surprised": (0.25, 0.7),
       "proud": (0.35, 0.6), "playful": (0.3, 0.7), "thinking": (0.5, 0.35), "curious": (0.4, 0.5), "calm": (0.5, 0.4)}


def provider():
    want = os.getenv("AURA_PREMIUM", "auto").lower()
    if want == "off":
        return None
    names = ORDER if want == "auto" else [want]
    for n in names:
        if n in KEYS and os.getenv(KEYS[n]) and time.time() > _down.get(n, 0):
            return n
    return None


def configured():
    want = os.getenv("AURA_PREMIUM", "auto").lower()
    return None if want == "off" else next((n for n in (ORDER if want == "auto" else [want]) if n in KEYS and os.getenv(KEYS[n])), None)


def _wav(pcm, rate=24000):
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm)
    return buf.getvalue()


def _eleven(text, emo, hindi):
    import requests
    voice = os.getenv("AURA_ELEVEN_VOICE", "cgSgspJ2msm6clMCkdW9")             # "Jessica": young, expressive; any voice speaks Hindi on the multilingual models
    model = os.getenv("AURA_ELEVEN_MODEL", "eleven_flash_v2_5")                 # eleven_multilingual_v2 = richer, a little slower; eleven_v3 = most emotional
    stab, style = _EL.get(emo, (0.45, 0.45))
    body = {"text": text, "model_id": model, "voice_settings": {"stability": stab, "similarity_boost": 0.8, "style": style, "use_speaker_boost": True}}
    if hindi and "flash" in model:
        body["language_code"] = "hi"
    r = requests.post("https://api.elevenlabs.io/v1/text-to-speech/%s?output_format=mp3_44100_64" % voice, timeout=20,
                      headers={"xi-api-key": os.environ["ELEVENLABS_API_KEY"]}, json=body)
    if r.status_code != 200:
        raise RuntimeError("ElevenLabs HTTP %s %s" % (r.status_code, r.text[:120]))
    return r.content


def _openai(text, emo, hindi):
    import requests
    r = requests.post("https://api.openai.com/v1/audio/speech", timeout=25,
                      headers={"Authorization": "Bearer " + os.environ["OPENAI_API_KEY"]},
                      json={"model": os.getenv("AURA_OPENAI_MODEL", "gpt-4o-mini-tts"), "voice": os.getenv("AURA_OPENAI_VOICE", "shimmer"), "input": text, "response_format": "mp3",
                            "instructions": "You are a warm, natural young woman talking to a close friend. Speak %s. %sNever sound robotic or like a news reader; "
                                            "use natural pauses and real emotion." % (STYLE.get(emo, STYLE["calm"]), "Speak in fluent, native-sounding Hindi with an Indian accent. " if hindi else "")})
    if r.status_code != 200:
        raise RuntimeError("OpenAI HTTP %s %s" % (r.status_code, r.text[:120]))
    return r.content


def _google(text, emo, hindi):
    import requests
    name = os.getenv("AURA_GOOGLE_VOICE", "Leda")
    lang = "hi-IN" if hindi else "en-US"
    rate = {"excited": 1.08, "playful": 1.08, "surprised": 1.06, "thinking": 0.92, "caring": 0.93, "tender": 0.92, "sad": 0.92, "grave": 0.94}.get(emo, 1.0)
    r = requests.post("https://texttospeech.googleapis.com/v1/text:synthesize?key=" + os.environ["GOOGLE_TTS_API_KEY"], timeout=20,
                      json={"input": {"text": text}, "voice": {"languageCode": lang, "name": "%s-Chirp3-HD-%s" % (lang, name)},
                            "audioConfig": {"audioEncoding": "MP3", "speakingRate": rate}})
    if r.status_code != 200:
        raise RuntimeError("Google TTS HTTP %s %s" % (r.status_code, r.text[:120]))
    return base64.b64decode(r.json()["audioContent"])


def _gemini(text, emo, hindi):
    import requests
    voice = os.getenv("AURA_GEMINI_VOICE", "Leda")
    model = os.getenv("AURA_GEMINI_MODEL", "gemini-2.5-flash-preview-tts")
    prompt = "Say this %s, as a warm young woman talking to a close friend%s: %s" % (STYLE.get(emo, STYLE["calm"]), ", in natural spoken Hindi" if hindi else "", text)
    r = requests.post("https://generativelanguage.googleapis.com/v1beta/models/%s:generateContent?key=%s" % (model, os.environ["GEMINI_API_KEY"]), timeout=30,
                      json={"contents": [{"parts": [{"text": prompt}]}],
                            "generationConfig": {"responseModalities": ["AUDIO"],
                                                 "speechConfig": {"voiceConfig": {"prebuiltVoiceConfig": {"voiceName": voice}}}}})
    if r.status_code != 200:
        raise RuntimeError("Gemini HTTP %s %s" % (r.status_code, r.text[:120]))
    part = r.json()["candidates"][0]["content"]["parts"][0]["inlineData"]
    return _wav(base64.b64decode(part["data"]))


_FN = {"elevenlabs": _eleven, "openai": _openai, "google": _google, "gemini": _gemini}


def synth(text, emo="calm", on_note=None):
    """-> audio bytes (mp3 or wav) from the premium provider, or None (never raises; the caller falls back to the Microsoft voice)."""
    import aura_lang
    hindi = aura_lang.deva_ratio(text) >= 0.25
    if os.getenv("AURA_PREMIUM_FOR", "all").lower() == "hindi" and not hindi:
        return None
    prov = provider()
    if not prov:
        return None
    cache = None
    if cfg.TTS_CACHE and len(text) <= cfg.TTS_CACHE_MAX_CHARS:
        try:
            d = cfg.CACHE_DIR
            d.mkdir(parents=True, exist_ok=True)
            cache = d / ("p_" + hashlib.md5(("%s|%s|%s" % (prov, emo, text)).encode()).hexdigest() + ".bin")
            if cache.exists():
                return cache.read_bytes()
        except Exception:
            cache = None
    try:
        data = _FN[prov](text, emo, hindi)
        if not data:
            raise RuntimeError("empty audio")
    except Exception as e:
        msg = str(e)
        _down[prov] = time.time() + (600 if re.search(r"HTTP (?:401|403)", msg) else 120 if "429" in msg else 20)
        if on_note and msg not in _noted:
            _noted.add(msg)
            on_note("(premium voice %s unavailable, using the standard voice: %s)" % (prov, msg[:140]))
        print("PREMIUM VOICE ERROR:", prov, msg[:160])
        return None
    if cache is not None:
        try:
            cache.write_bytes(data)
        except Exception:
            pass
    return data
