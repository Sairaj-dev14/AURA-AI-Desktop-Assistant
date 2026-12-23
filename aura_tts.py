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
import time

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


_THANKS = re.compile(r"\b(thank you|thanks|appreciate|grateful|you're welcome|my pleasure|happy to help)\b", re.I)
_ENCOURAGE = re.compile(r"\b(you can do|you can do this|keep going|don't give up|almost there|you're doing|nice work|keep it up|believe in)\b", re.I)
_THINKING = re.compile(r"^(hmm+|well|let me (?:think|see|check|look)|so|okay so|one moment|give me a (?:second|moment))\b", re.I)
_SURE = re.compile(r"\b(absolutely|definitely|of course|for sure|certainly|right away|on it|sure thing)\b", re.I)
_TENDER = re.compile(r"\b(miss you|sweetheart|sweetie|take care|sleep well|good night|proud of you|here for you|aww+|cutie|hey you|silly|my dear|hug|be safe|rest well|eat something|drink some water)\b", re.I)
_GRAVE = re.compile(r"\b(warning|careful|important|critical|danger|deleted|permanently)\b", re.I)


def prosody(text):
    """-> (emotion, rate %, pitch Hz, volume %) relative to the base voice. Picks the strongest feeling in the sentence,
    then adds shaping from sentence length, intensity (!!, CAPS) and a small stable 'human' variation so no two lines sound cloned."""
    import aura_lang
    if aura_lang.has_deva(text):
        emo, rate, pitch, vol = aura_lang.hi_emotion(text)           # Hindi voice: neutral base, Hindi feelings
    else:
        emo, rate, pitch, vol = _emotion(text)
        rate, pitch, vol = rate + _tweak[0], pitch + _tweak[1], vol + _tweak[2]
    n = len(text)
    if n > 130:
        rate -= 3                                                  # long sentences breathe
    elif n < 28 and emo in ("excited", "warm", "proud", "playful"):
        pitch += 2
        rate += 2
    bang = text.count("!")
    if bang > 1:
        pitch, vol = pitch + 2, vol + 3                            # "!!" is more excited than "!"
    if re.search(r"\b[A-Z]{4,}\b", text):
        vol += 3
    h = sum(ord(c) for c in text) % 5 - 2                          # -2..+2, the same text always gets the same delivery
    return emo, rate + h, pitch + (1 if h > 0 else -1 if h < 0 else 0), vol


def pause_after(text, emo):
    """Milliseconds of silence after this sentence - the natural beat a person leaves."""
    t = text.rstrip()
    t = t.replace("\u0964", ".")
    ms = 260 if t.endswith("...") or t.endswith("\u2026") else 90 if t.endswith("?") else 70 if t.endswith("!") else 60 if t.endswith(".") else 50 if t.endswith(":") else 20
    if t.endswith(("...", "\u2026")):
        ms = 380
    if emo in ("caring", "soft", "thinking", "grave", "tender"):
        ms += 110
    elif emo in ("excited", "playful"):
        ms -= 25
    return max(0, ms)


def _emotion(text):
    rate, pitch, vol, emo = cfg.TTS_BASE_RATE, cfg.TTS_BASE_PITCH, 0, "calm"
    if _TENDER.search(text):
        emo, rate, pitch, vol = "tender", rate - 9, pitch + 3, vol - 7
    elif _GRAVE.search(text):
        emo, rate, pitch, vol = "grave", rate - 8, pitch - 4, vol + 2
    elif _THANKS.search(text):
        emo, rate, pitch, vol = "warm", rate - 2, pitch + 4, vol + 2
    elif _ENCOURAGE.search(text):
        emo, rate, pitch, vol = "proud", rate + 1, pitch + 5, vol + 5
    elif _THINKING.search(text):
        emo, rate, pitch, vol = "thinking", rate - 10, pitch - 3, vol - 4
    elif _SURE.search(text) and not text.count("!"):
        emo, rate, pitch, vol = "sure", rate + 5, pitch + 1, vol + 3
    elif _LAUGH.search(text):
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
    if "..." in text or "\u2026" in text:
        rate -= 6                                                   # trailing off: slow down a touch
    return emo, rate, pitch, vol


# per-voice delivery tweaks (rate %, pitch Hz, volume %): the "soft, close, caring" feel
VOICE_TWEAKS = {"en-US-AvaMultilingualNeural": (-5, 4, -4), "en-US-EmmaMultilingualNeural": (-5, 3, -4), "en-US-JennyNeural": (-4, 3, -3),
                "en-US-AriaNeural": (-4, 3, -3), "en-GB-SoniaNeural": (-4, 3, -3), "en-IN-NeerjaExpressiveNeural": (-6, 3, -3), "en-IN-NeerjaNeural": (-5, 2, -3)}
_tweak = (0, 0, 0)


try:
    TUNE = {k: tuple(v) for k, v in (cfg.load_settings().get("voice_tune") or {}).items()}     # tunings you saved from the voice picker
except Exception:
    TUNE = {}


def tweak_for(voice_id):
    return TUNE.get(voice_id) or VOICE_TWEAKS.get(voice_id, (0, 0, 0))


def apply_voice(voice_id):
    global _tweak
    _tweak = tweak_for(voice_id)


def set_tweak(rate, pitch, vol):
    """Temporary tuning while you audition a voice."""
    global _tweak
    _tweak = (int(rate), int(pitch), int(vol))


def save_tune(voice_id, rate, pitch, vol):
    TUNE[voice_id] = (int(rate), int(pitch), int(vol))
    cfg.save_setting("voice_tune", {k: list(v) for k, v in TUNE.items()})
    apply_voice(voice_id)


VOICE_PRESETS = {
    "meera": "en-US-EmmaMultilingualNeural", "mia": "en-US-AvaMultilingualNeural",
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
        apply_voice(self.voice)
        print("AURA voice:", self.voice)
        threading.Thread(target=self._synth_loop, daemon=True).start()
        threading.Thread(target=self._play_loop, daemon=True).start()

    # ---- synthesis
    def _synthesize(self, text, rate, pitch, vol, voice=None):
        """Short phrases ("Okay.", the greeting...) are cached on disk, so repeats start instantly."""
        import hashlib
        cache = None
        if cfg.TTS_CACHE and len(text) <= cfg.TTS_CACHE_MAX_CHARS:
            try:
                d = cfg.CACHE_DIR
                d.mkdir(parents=True, exist_ok=True)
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

    def _synth_one(self, text):
        import aura_lang
        emo, rate, pitch, vol = prosody(text)
        err = None
        try:
            import aura_voice
            if aura_voice.provider():                           # premium voice (ElevenLabs / OpenAI / Google / Gemini): real emotion, real Hindi
                data = aura_voice.synth(text, emo, on_note=lambda m: self.sp.on_error(m))
                if data:
                    return emo, data, None
        except Exception as e:
            print("premium voice:", repr(e)[:100])
        for _ in range(3):                                      # two retries for a flaky connection
            try:
                return emo, self._synthesize(text, rate, pitch, vol, aura_lang.voice_for(text, self.voice)), None
            except Exception as e:
                err = e
        return emo, None, err

    def _synth_loop(self):
        """Sentences are synthesised up to 4 at a time (in parallel) but played strictly in order, and short sentences that are already
        waiting are merged into one request. That removes the mid-answer pauses a one-by-one pipeline had on long answers."""
        from concurrent.futures import ThreadPoolExecutor
        pool = ThreadPoolExecutor(max_workers=4)
        self._pending = queue.Queue()
        self._npend = 0

        def collector():
            while True:
                gen, text, fut = self._pending.get()
                try:
                    emo, data, err = fut.result(timeout=40)
                except Exception as e:
                    emo, data, err = "calm", None, e
                try:
                    if gen == self.gen:
                        if data:
                            self._out.put((gen, data, pause_after(text, emo)))
                        else:
                            print("EDGE TTS ERROR:", repr(err))
                            try:
                                self.sp.on_error("voice server unreachable (%s); using the offline voice" % type(err).__name__)
                            except Exception:
                                pass
                            self.sp.fallback(text)
                finally:
                    self._npend -= 1

        threading.Thread(target=collector, daemon=True).start()
        while True:
            gen, text = self._in.get()
            while len(text) < 200:                              # merge what is already waiting
                try:
                    g2, t2 = self._in.get_nowait()
                except queue.Empty:
                    break
                if g2 != gen:
                    gen, text = g2, t2
                    continue
                text = text.rstrip() + " " + t2
            if gen != self.gen:
                continue
            self._npend += 1
            self._pending.put((gen, text, pool.submit(self._synth_one, text)))

    # ---- playback
    def _play_loop(self):
        pg = self.pg
        while True:
            gen, data, pause = self._out.get()
            if gen != self.gen:
                continue
            t_wait = time.time() + 8
            while self.sp._sapi_busy() and gen == self.gen and time.time() < t_wait:     # never talk over the offline fallback voice
                time.sleep(0.03)
            if gen != self.gen:
                continue
            self._playing = True
            try:
                pg.mixer.music.load(io.BytesIO(data), "wav" if data[:4] == b"RIFF" else "mp3")
                pg.mixer.music.play()
                self.sp.audio_started()
                while pg.mixer.music.get_busy() and gen == self.gen:
                    pg.time.wait(12)
                if gen != self.gen:
                    pg.mixer.music.stop()
                elif pause and (not self._out.empty() or not self._in.empty() or getattr(self, '_npend', 0) > 0 or self._synth):
                    end = pg.time.get_ticks() + pause                   # a natural beat before the next sentence
                    while pg.time.get_ticks() < end and gen == self.gen:
                        pg.time.wait(10)
            except Exception as e:
                print("PLAYBACK ERROR:", repr(e))
                try:
                    self.sp.on_error("couldn't play audio (%s)" % repr(e)[:60])
                except Exception:
                    pass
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
        return self._synth or self._playing or getattr(self, '_npend', 0) > 0 or not self._in.empty() or not self._out.empty()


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
        self.on_error = lambda m: None                  # engine: shows 'voice problem' in the UI instead of silently going quiet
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
            now = time.time()
            key = re.sub(r"\W+", " ", text.lower()).strip()
            if key and key == getattr(self, "_last_key", "") and now - getattr(self, "_last_t", 0) < 4.0:
                return                                   # the same line twice in a row (two code paths) = the "two voices" echo
            self._last_key, self._last_t = key, now
            self._q.put(("say", self._gen, text))

    def _sapi_busy(self):
        try:
            return bool(self._fb and getattr(self._fb, "v", None) and self._fb is not getattr(self, "_be", None) and self._fb.busy())
        except Exception:
            return False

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
            apply_voice(voice_id)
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
                t_wait = time.time() + 10
                while be.busy() and gen == self._gen and time.time() < t_wait:        # let the neural voice finish its sentence first
                    time.sleep(0.03)
                try:
                    self._sapi().speak(text)
                except Exception:
                    pass
                self.audio_started()
            if self._busy and self._q.empty() and not be.busy() and not (self._fb and self._fb is not be and self._fb.busy()):
                self._set_busy(False)
