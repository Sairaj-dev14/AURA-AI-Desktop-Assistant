"""aura_tts.py - natural, emotional, instantly-interruptible speech.

Primary voice : Microsoft neural voice via edge-tts (young female, expressive). Each sentence is
                synthesised one ahead of playback, so there is no gap between sentences, and the
                pitch / speed / volume of every sentence follows its emotion (excited, curious, soft...).
Playback      : pygame mixer; stop() cuts the audio instantly.
Fallbacks     : offline Windows SAPI -> pyttsx3 -> console, so AURA always answers.
"""
import asyncio
import io
import os
import queue
import re
import threading

import aura_config as cfg

# ------------------------------------------------------------------ emotion -> prosody
_EXCITED = re.compile(r"\b(awesome|amazing|great|yay|love|wow|congrats|congratulations|nice|perfect|fantastic|excellent|done|success|woohoo|brilliant)\b", re.I)
_SAD = re.compile(r"\b(sorry|unfortunately|can't|cannot|couldn't|failed|failure|error|oops|problem|sad|missing|didn't work|not able)\b", re.I)
_LAUGH = re.compile(r"\b(haha|hehe|lol|funny|joke)\b", re.I)
_GREET = re.compile(r"^(hi|hey|hello|good (?:morning|evening|afternoon))\b", re.I)


_SURPRISE = re.compile(r"\b(whoa|no way|really|seriously|oh my|oh wow|you don't say|unbelievable)\b|^oh[!,]", re.I)
_EMPATHY = re.compile(r"\b(sorry to hear|that sounds (?:hard|tough|rough)|hope you|take care|don't worry|it's okay|no worries|i understand)\b", re.I)
_PROUD = re.compile(r"\b(well done|good job|great job|you did it|you've got this|you got this|proud|crush it)\b", re.I)
_TEASE = re.compile(r"\b(hmm+|well well|oh really|is that so|blush|hehe)\b", re.I)


def prosody(text):
    """-> (emotion, rate %, pitch Hz, volume %) relative to the base voice. Picks the strongest feeling in the sentence."""
    rate, pitch, vol, emo = cfg.TTS_BASE_RATE, cfg.TTS_BASE_PITCH, 0, "calm"
    if _LAUGH.search(text):
        emo, rate, pitch, vol = "playful", rate + 8, pitch + 9, vol + 4
    elif _EMPATHY.search(text):
        emo, rate, pitch, vol = "caring", rate - 12, pitch - 2, vol - 6
    elif _SAD.search(text):
        emo, rate, pitch, vol = "soft", rate - 10, pitch - 5, vol - 8
    elif _SURPRISE.search(text):
        emo, rate, pitch, vol = "surprised", rate + 6, pitch + 12, vol + 6
    elif _PROUD.search(text):
        emo, rate, pitch, vol = "proud", rate + 2, pitch + 4, vol + 5
    elif text.count("!") or _EXCITED.search(text):
        emo, rate, pitch, vol = "excited", rate + 9, pitch + 7, vol + 6
    elif _TEASE.search(text):
        emo, rate, pitch, vol = "teasing", rate - 3, pitch + 5, vol
    elif _GREET.search(text):
        emo, rate, pitch, vol = "warm", rate + 3, pitch + 5, vol + 3
    elif text.rstrip().endswith("?"):
        emo, rate, pitch = "curious", rate + 2, pitch + 6
    if "..." in text or "…" in text:
        rate -= 6                                                   # trailing off: slow down a touch
    return emo, rate, pitch, vol


VOICE_PRESETS = {
    "ava": "en-US-AvaMultilingualNeural", "emma": "en-US-EmmaMultilingualNeural", "aria": "en-US-AriaNeural",
    "jenny": "en-US-JennyNeural", "michelle": "en-US-MichelleNeural", "sonia": "en-GB-SoniaNeural",
    "libby": "en-GB-LibbyNeural", "neerja": "en-IN-NeerjaNeural", "natasha": "en-AU-NatashaNeural",
    "andrew": "en-US-AndrewMultilingualNeural", "brian": "en-US-BrianMultilingualNeural",
    "american": "en-US-AvaMultilingualNeural", "british": "en-GB-SoniaNeural", "english": "en-GB-SoniaNeural",
    "indian": "en-IN-NeerjaNeural", "australian": "en-AU-NatashaNeural", "default": "en-US-AvaMultilingualNeural",
    "female": "en-US-AvaMultilingualNeural", "male": "en-US-AndrewMultilingualNeural",
}


def _fmt(n, unit):
    n = int(max(-50, min(50, n)))
    return "%+d%s" % (n, unit)


# ------------------------------------------------------------------ backends
class _EdgeBackend:
    """Streaming neural voice. speak() never blocks; stop() is instant."""

    def __init__(self, speaker):
        import edge_tts                                     # noqa: F401  (ImportError -> fallback)
        os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")
        import pygame
        pygame.mixer.pre_init(24000, -16, 1, 512)
        pygame.mixer.init()
        self.pg = pygame
        self.sp = speaker
        self.gen = 0
        self._in, self._out = queue.Queue(), queue.Queue()
        self._synth, self._playing = False, False
        self.failed = False
        # probe the preferred voice, then natural alternatives; no internet -> raise so the Speaker falls back to SAPI
        self.voice, last = None, None
        for v in dict.fromkeys([cfg.TTS_VOICE, "en-US-AvaMultilingualNeural", "en-US-EmmaMultilingualNeural",
                                "en-US-AriaNeural", "en-US-JennyNeural", "en-IN-NeerjaNeural"]):
            try:
                self._synthesize("Hi", 0, 0, 0, v)
                self.voice = v
                break
            except Exception as e:
                last = e
        if not self.voice:
            raise last or RuntimeError("no neural voice available")
        print("AURA voice:", self.voice)
        threading.Thread(target=self._synth_loop, daemon=True).start()
        threading.Thread(target=self._play_loop, daemon=True).start()

    # ---- synthesis
    def _synthesize(self, text, rate, pitch, vol, voice=None):
        """Short phrases ("Okay.", the greeting...) are cached on disk, so repeats start instantly."""
        import hashlib
        cache = None
        if len(text) <= 90:
            try:
                d = cfg.DATA / "tts_cache"
                d.mkdir(exist_ok=True)
                cache = d / (hashlib.md5(("%s|%s|%s|%s|%s" % (voice or self.voice, text, rate, pitch, vol)).encode()).hexdigest() + ".mp3")
                if cache.exists():
                    return cache.read_bytes()
            except Exception:
                cache = None
        data = self._synthesize_net(text, rate, pitch, vol, voice)
        if cache is not None:
            try:
                cache.write_bytes(data)
            except Exception:
                pass
        return data

    def _synthesize_net(self, text, rate, pitch, vol, voice=None):
        import edge_tts

        async def go():
            com = edge_tts.Communicate(text, voice or self.voice, rate=_fmt(rate, "%"), volume=_fmt(vol, "%"), pitch=_fmt(pitch, "Hz"))
            buf = bytearray()
            async for ch in com.stream():
                if ch["type"] == "audio":
                    buf += ch["data"]
            return bytes(buf)

        data = asyncio.run(asyncio.wait_for(go(), 8))
        if not data:
            raise RuntimeError("empty audio")
        return data

    def _synth_loop(self):
        while True:
            gen, text = self._in.get()
            self._synth = True
            try:
                if gen == self.gen:
                    _, rate, pitch, vol = prosody(text)
                    data = None
                    for _ in range(2):                                  # one retry for a flaky connection
                        try:
                            data = self._synthesize(text, rate, pitch, vol)
                            break
                        except Exception as e:
                            err = e
                    if data and gen == self.gen:
                        self._out.put((gen, data))
                    elif not data:
                        print("EDGE TTS ERROR:", repr(err))
                        self.sp.fallback(text)                          # speak this one offline
            finally:
                self._synth = False

    # ---- playback
    def _play_loop(self):
        pg = self.pg
        while True:
            gen, data = self._out.get()
            if gen != self.gen:
                continue
            self._playing = True
            try:
                pg.mixer.music.load(io.BytesIO(data), "mp3")
                pg.mixer.music.play()
                self.sp.audio_started()
                while pg.mixer.music.get_busy() and gen == self.gen:
                    pg.time.wait(12)
                if gen != self.gen:
                    pg.mixer.music.stop()
            except Exception as e:
                print("PLAYBACK ERROR:", repr(e))
            finally:
                self._playing = False

    # ---- backend interface
    def speak(self, text):
        self._in.put((self.gen, text))

    def stop(self):
        self.gen += 1
        for q in (self._in, self._out):
            try:
                while True:
                    q.get_nowait()
            except queue.Empty:
                pass
        try:
            self.pg.mixer.music.stop()
        except Exception:
            pass

    def busy(self):
        return self._synth or self._playing or not self._in.empty() or not self._out.empty()


class _SapiBackend:
    def __init__(self, speaker=None, rate=2, hint=""):
        import pythoncom
        import win32com.client
        pythoncom.CoInitialize()
        self.v = win32com.client.Dispatch("SAPI.SpVoice")
        self.v.Rate = max(-10, min(10, rate))
        self.v.Volume = 100
        self._pick_voice(hint)

    def _pick_voice(self, hint):
        try:
            voices = self.v.GetVoices()
            names = [voices.Item(i).GetDescription() for i in range(voices.Count)]
            for h in (x.strip().lower() for x in hint.split("|") if x.strip()):
                for i, n in enumerate(names):
                    if h in n.lower():
                        self.v.Voice = voices.Item(i)
                        return
        except Exception:
            pass

    def speak(self, text):
        self.v.Speak(text, 1)               # async: queue inside SAPI, return at once

    def stop(self):
        self.v.Speak("", 3)                 # async | purge

    def busy(self):
        try:
            return not self.v.WaitUntilDone(1)
        except Exception:
            return False


class _Pyttsx3Backend:
    def __init__(self, speaker=None, rate=2, hint=""):
        import pyttsx3
        self.e = pyttsx3.init()
        self.e.setProperty("rate", 175 + rate * 8)

    def speak(self, text):
        self.e.say(text)
        self.e.runAndWait()

    def stop(self):
        try:
            self.e.stop()
        except Exception:
            pass

    def busy(self):
        return False


class _NullBackend:
    def __init__(self, *a, **k):
        pass

    def speak(self, text):
        print("[tts]", text)

    def stop(self):
        pass

    def busy(self):
        return False


# ------------------------------------------------------------------ speaker
class Speaker:
    def __init__(self, on_start=None, on_end=None, on_audio=None, rate=2, voice_hint=""):
        self.on_start = on_start or (lambda: None)
        self.on_end = on_end or (lambda: None)
        self.on_audio = on_audio or (lambda: None)      # first real audio of an utterance (latency measurement)
        self._rate, self._hint = rate, voice_hint
        self._q = queue.Queue()
        self._gen = 0
        self._busy = False
        self._audio_flag = False
        self.backend_name = "starting"
        self.last_spoken = ""                           # what AURA is saying now (echo / barge-in checks)
        self._enabled = True
        self._fb = None
        threading.Thread(target=self._run, daemon=True).start()

    # ------------------------------------------------------------ public
    def say(self, text):
        if self._enabled and text and text.strip():
            self._q.put(("say", self._gen, text))

    def stop(self):
        self._gen += 1
        self._q.put(("stop", self._gen, ""))

    def set_enabled(self, on):
        self._enabled = on
        if not on:
            self.stop()

    @property
    def busy(self):
        return self._busy or not self._q.empty()

    # called from the backend threads
    def audio_started(self):
        if not self._audio_flag:
            self._audio_flag = True
            try:
                self.on_audio()
            except Exception:
                pass

    def fallback(self, text):
        self._q.put(("sapi", self._gen, text))

    # ------------------------------------------------------------ worker
    def _make_backend(self):
        order = []
        if cfg.TTS_ENGINE == "edge":
            order.append(_EdgeBackend)
        order += [_SapiBackend, _Pyttsx3Backend]
        for cls in order:
            try:
                b = cls(self) if cls is _EdgeBackend else cls(self, self._rate, self._hint)
                self.backend_name = cls.__name__.strip("_").replace("Backend", "").lower()
                return b
            except Exception as e:
                print("TTS backend %s unavailable: %r" % (cls.__name__, e))
        self.backend_name = "console"
        return _NullBackend()

    def _set_busy(self, value):
        if value and not self._busy:
            self._busy = True
            self._audio_flag = False
            try:
                self.on_start()
            except Exception:
                pass
        elif not value and self._busy:
            self._busy = False
            self.last_spoken = ""
            try:
                self.on_end()
            except Exception:
                pass

    def _sapi(self):
        if self._fb is None:
            try:
                self._fb = _SapiBackend(self, self._rate, self._hint)
            except Exception:
                self._fb = _NullBackend()
        return self._fb

    def change_voice(self, voice_id):
        """Switch the neural voice live. Returns True when the neural backend accepted it."""
        be = getattr(self, "_be", None)
        if be is not None and hasattr(be, "voice"):
            be.voice = voice_id
            return True
        return False

    def _run(self):
        be = self._be = self._make_backend()
        if isinstance(be, (_SapiBackend, _Pyttsx3Backend, _NullBackend)):
            self._fb = be if isinstance(be, _SapiBackend) else None
        while True:
            try:
                kind, gen, text = self._q.get(timeout=0.04)
            except queue.Empty:
                kind = None
            if kind == "stop":
                for b in (be, self._fb):
                    try:
                        b and b.stop()
                    except Exception:
                        pass
                if self._q.empty():
                    self._set_busy(False)
            elif kind == "say" and gen == self._gen:
                self._set_busy(True)
                self.last_spoken = (self.last_spoken + " " + text)[-400:]
                try:
                    be.speak(text)
                except Exception:
                    pass
                if not isinstance(be, _EdgeBackend):
                    self.audio_started()
            elif kind == "sapi" and gen == self._gen:
                self._set_busy(True)
                try:
                    self._sapi().speak(text)
                except Exception:
                    pass
                self.audio_started()
            if self._busy and self._q.empty() and not be.busy() and not (self._fb and self._fb is not be and self._fb.busy()):
                self._set_busy(False)
