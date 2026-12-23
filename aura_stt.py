"""aura_stt.py - speech input.

VoiceListener : offline streaming Vosk. Wake word is caught on the *partial* transcript. Extras:
  * echo guard   - while AURA talks the mic is not transcribed; afterwards a short deaf window and a text
                   check drop anything that merely repeats what AURA just said
  * barge-in     - while AURA talks, a tiny keyword recogniser listens for "Aura / stop / wait / hold on"
                   and cuts her off instantly
  * voice lock   - "learn my voice" stores a voiceprint (Vosk speaker model); other speakers are ignored
WhisperRefiner: faster-whisper second opinion for commands the instant router could not understand.
"""
import difflib
import json
import math
import os
import queue
import re
import threading
import time
from collections import deque

import aura_config as cfg

IGNORED = {"hey", "yeah", "yes", "no", "ah", "uh", "hmm", "um", "okay", "ok", "the", "a", "huh", "oh", "uh huh", "mm"}
BARGE_WORDS = ["aura", "stop", "wait", "hold on", "cancel", "enough", "quiet", "shut up", "[unk]"]
MIN_SPK_FRAMES = 100          # ~1 s of speech is needed for a reliable voiceprint comparison


def split_wake(text, aliases, window=3):
    """-> (found, command). The wake word must be among the first `window` words."""
    toks = text.lower().split()
    for i, tok in enumerate(toks[:window]):
        if tok in aliases:
            return True, " ".join(toks[i + 1:])
    return False, text.strip()


def _cos_dist(a, b):
    na, nb = math.sqrt(sum(x * x for x in a)), math.sqrt(sum(x * x for x in b))
    if not na or not nb:
        return 1.0
    return 1.0 - sum(x * y for x, y in zip(a, b)) / (na * nb)


class VoiceListener:
    def __init__(self, model_path, aliases, on_command, on_wake=None, mode="wake",
                 device=None, followup=6.0, samplerate=16000, on_barge=None, on_note=None):
        self.model_path = str(model_path)
        self.aliases = tuple(a.lower() for a in aliases)
        self.on_command = on_command            # fn(text, audio_bytes)
        self.on_wake = on_wake or (lambda: None)
        self.on_barge = on_barge or (lambda: None)
        self.on_note = on_note or (lambda s: None)
        self.mode = {"direct": "lockin", "auto": "casual"}.get(mode, mode)   # lockin | casual | wake
        self.device = device
        self.followup = followup
        self.samplerate = samplerate
        self.muted = threading.Event()
        self.awake_until = 0.0
        self.ready = threading.Event()
        self.error = None
        self.speaking_text = lambda: ""         # set by the engine: what AURA is saying right now
        self.accept_all_until = 0.0
        self.recheck = None                     # engine: fn(audio) -> better transcript from the strong cloud recogniser ("" if unavailable)
        self.router_hit = None                  # engine: fn(text) -> True when the instant router understands it
        self.is_command = None                  # engine: fn(text) -> does this sound like a command / question for AURA?
        self.music_playing = None               # engine: fn() -> is another app playing sound?
        self.ptt = False                        # hold-to-talk is down: everything heard belongs to the command
        self._ptt_parts, self._ptt_last, self._dg = [], 0.0, None
        self._barge_seen = 0.0
        self.on_level, self._lvl_t = None, 0.0
        self.on_live = None                     # engine: fn(text) live transcript while the key is held
        self.on_ptt_done = None                 # engine: fn(text) called after release with the whole sentence
        self.strict = False                     # "sing mode": only react after the wake word
        self._noise = deque(maxlen=8)
        self.echo_texts = deque(maxlen=8)       # (time, text) of recent AURA speech
        self.voiceprint = self._load_print()
        self.lock_on = cfg.VOICE_LOCK
        self._enroll = None
        self._reload = False
        self._last_note = 0.0
        self._running = False
        self._q = queue.Queue()
        self._buf = deque(maxlen=400)           # ~20 s of 50 ms blocks

    # ------------------------------------------------------------ control
    def start(self):
        if not self._running:
            self._running = True
            threading.Thread(target=self._run, daemon=True).start()

    def stop(self):
        self._running = False

    def mute(self):
        self._muted_at = time.time()
        self.muted.set()

    def unmute(self):
        self.muted.clear()
        self.keep_awake(self.followup)

    def keep_awake(self, seconds):
        self.awake_until = max(self.awake_until, time.time() + seconds)

    def sleep(self):
        self.awake_until = 0.0

    @property
    def awake(self):
        return (self.mode in ("lockin", "casual") and not self.strict) or time.time() < self.awake_until

    # ------------------------------------------------------------ when to react
    def _music(self):
        try:
            return bool(self.music_playing and self.music_playing())
        except Exception:
            return False

    def _needs_wake(self):
        return self.mode == "wake" or self.strict

    # words that mean "this is for a person in the room, not for me"
    _HUMAN = re.compile(r"\b(bro|bhai|yaar|dude|mom|mum|dad|mummy|papa|guys|bruh|sis|didi|anna|machan|maa|dear|babe|sir ji)\b|^(?:hey|hi|hello)\s+(?!aura)\w+\s", re.I)
    _FIRST = re.compile(r"^(?:i|i'm|i am|i was|i'll|we|we're|they|he|she|it's|that's|there's|my|our|his|her|so|and|but|because|like|then|yeah|lol|haha)\b", re.I)
    _VERB = re.compile(r"^(?:please |hey |ok |okay |just )*(?:open|launch|start|close|quit|play|pause|resume|stop|search|google|find|type|write|click|press|"
                       r"scroll|turn|set|show|take|call|dial|email|mail|message|whatsapp|text|remind|remember|switch|lock|shut|restart|read|volume|mute|"
                       r"unmute|increase|decrease|minimi[sz]e|maximi[sz]e|next|previous|skip|repeat|tell|explain|define|translate|calculate|summari[sz]e|"
                       r"look|go|add|forget|learn|send|create|make|generate|draft|search|introduce|say|flip|toss|roll|pick|change|use|speak|reload)\b", re.I)
    _QUESTION = re.compile(r"^(?:what|what's|whats|who|when|where|why|how|which|is|are|do|does|did|can|could|will|would|should)\b", re.I)
    _POLITE = re.compile(r"\b(can|could|would|will) you\b|\bplease\b|\btell me\b|\bfor me\b|\bhelp me\b|\bi want you\b|\bi need you\b|\bi'd like you\b", re.I)

    def addressed_score(self, text, routed=False):
        """How likely is it that this speech is meant for AURA? (used when no wake word was said)"""
        t = text.strip()
        n = len(t.split())
        if n == 0:
            return -9
        s = 0
        if routed:
            s += 3                                   # the instant router understood it as a real command
        if self._VERB.match(t):
            s += 2
        elif self._QUESTION.match(t):
            s += 1 + (1 if n >= 3 else 0)
        if self._POLITE.search(t):
            s += 2
        if self._HUMAN.search(t):
            s -= 3
        if self._FIRST.match(t) and not self._POLITE.search(t):
            s -= 2
        if n > 16:
            s -= 2
        elif n > 11:
            s -= 1
        if time.time() < self.awake_until:
            s += 2                                   # we are mid-conversation: a reply is likely for me
        return s

    def _aliases_now(self):
        """While music plays (or in sing mode) only the exact word 'Aura' counts: 'ora' / 'ara' turn up in lyrics."""
        return ("aura",) if (self.strict or self._music()) else self.aliases

    def _accept_unprompted(self, text):
        """Speech WITHOUT the wake word (casual / lock-in / follow-up): react only if it really is a command.
        Singing, humming, a song on the speakers or a conversation with someone else is ignored."""
        n = len(text.split())
        if time.time() < self.accept_all_until:
            return True                                # AURA just asked you a question: whatever you say next is the answer
        routed = False
        try:
            routed = bool(self.router_hit(text)) if self.router_hit else False
        except Exception:
            pass
        if self.mode == "lockin":
            ok = n >= 1                                # lock-in means every sentence is a command, music or not
        elif self._music():
            ok = routed and n <= 7                     # music playing: only clear commands ("pause", "volume down", "next")
        elif self.mode == "casual":
            ok = self.addressed_score(text, routed) >= 1
        elif self.mode == "lockin":
            ok = n >= 1                                # lock-in: every sentence you say is a command
        else:
            ok = n <= 12 and (self.is_command(text) if self.is_command else True)
        if not ok:
            now = time.time()
            self._noise.append(now)
            if self.mode != "lockin" and sum(1 for t in self._noise if now - t < 20) >= 3:
                self.awake_until = 0.0                 # singing / chatter: close the follow-up window until "Aura"
            try:
                self.on_note("(ignored: \"%s\" - start with Aura)" % text[:60])
            except Exception:
                pass
        return ok

    def _second_look(self, text, audio):
        """Vosk may have garbled the first words ("meek a p p t"), which makes a real command look like chatter.
        If the strong recogniser is online, let it re-listen before we decide to ignore."""
        n = len(text.split())
        if not (self.recheck and audio and self.mode == "casual" and not self._music() and 2 <= n <= 18):
            return False
        if self._HUMAN.search(text) or time.time() - getattr(self, "_last_look", 0) < 1.2:
            return False
        self._last_look = time.time()

        def go():
            try:
                better = (self.recheck(audio) or "").strip()
                if not better or better.lower().strip(" .") == text.lower().strip(" ."):
                    return
                routed = bool(self.router_hit(better)) if self.router_hit else False
                if self.addressed_score(better, routed) >= 1 and len(better.split()) <= 18:
                    self.on_note('(heard better: "%s")' % better[:60])
                    self._dispatch(better, None)
            except Exception as e:
                print("second look failed:", repr(e)[:100])
        threading.Thread(target=go, daemon=True).start()
        return True

    def add_echo(self, text):
        self.echo_texts.append((time.time(), text))

    # ------------------------------------------------------------ voiceprint
    @staticmethod
    def _load_print():
        try:
            return json.loads(cfg.VOICEPRINT_FILE.read_text(encoding="utf-8"))["vec"]
        except Exception:
            return None

    def start_enroll(self, seconds, done):
        """Collect speech for `seconds`, average the speaker vectors, save them. done(ok, message)."""
        self._reload = True                     # make sure the speaker model is loaded
        self._enroll = {"end": time.time() + seconds + 1.0, "vecs": [], "done": done}

    def forget_print(self):
        self.voiceprint = None
        try:
            cfg.VOICEPRINT_FILE.unlink()
        except Exception:
            pass

    def _finish_enroll(self):
        e, self._enroll = self._enroll, None
        vecs = e["vecs"]
        if len(vecs) < 2:
            e["done"](False, "I didn't catch enough speech. Try again and talk for a few seconds.")
            return
        n = len(vecs[0])
        mean = [sum(v[i] for v in vecs) / len(vecs) for i in range(n)]
        try:
            cfg.VOICEPRINT_FILE.write_text(json.dumps({"vec": mean}), encoding="utf-8")
        except Exception:
            pass
        self.voiceprint = mean
        e["done"](True, "Got it. I'll only listen to you now.")

    def _note(self, msg):
        if time.time() - self._last_note > 4:
            self._last_note = time.time()
            self.on_note(msg)

    # ------------------------------------------------------------ internals
    @staticmethod
    def _beep():
        try:
            import winsound
            threading.Thread(target=winsound.Beep, args=(1100, 50), daemon=True).start()
        except Exception:
            pass

    def _wake(self):
        self.awake_until = time.time() + 7.0
        self._beep()
        try:
            self.on_wake()
        except Exception:
            pass

    def _dispatch(self, cmd, audio):
        self.keep_awake(self.followup)
        threading.Thread(target=self.on_command, args=(cmd, audio), daemon=True).start()

    def _partial(self, text):
        if text and self._needs_wake() and time.time() >= self.awake_until:
            found, _ = split_wake(text, self._aliases_now())
            if found:
                self._wake()

    def _is_echo(self, text):
        t, now = text.lower().strip(), time.time()
        if len(t) < 6:
            return False
        recent = " ".join(p.lower() for ts, p in self.echo_texts if now - ts < 25)
        if not recent:
            return False
        if t in recent or difflib.SequenceMatcher(None, t, recent).find_longest_match(0, len(t), 0, len(recent)).size >= 0.8 * len(t):
            return True
        words, heard = re.findall(r"[a-z0-9']+", t), set(re.findall(r"[a-z0-9']+", recent))
        return len(words) >= 3 and sum(1 for w in words if w in heard) >= 0.75 * len(words)      # her own voice, transcribed a bit differently

    def _speaker_ok(self, spk, frames):
        if not (self.voiceprint and self.lock_on and spk):
            return True
        if frames < MIN_SPK_FRAMES:
            return True                         # too short to judge reliably: fail open
        ok = _cos_dist(spk, self.voiceprint) <= cfg.VOICE_LOCK_THRESHOLD
        if not ok:
            self._note("(ignored: not your voice)")
        return ok

    def _final(self, text, audio, spk=None, frames=0, trusted=False):
        if self._enroll is not None:
            if spk and frames >= MIN_SPK_FRAMES:
                self._enroll["vecs"].append(spk)
            return
        if not text:
            return
        if self.ptt:                                                # hold-to-talk: no wake word, no gating, no echo guesses
            self._ptt_parts.append(text)
            self._ptt_last = time.time()
            return
        if self._is_echo(text):
            return
        if not self._speaker_ok(spk, frames):
            return
        found, cmd = split_wake(text, self._aliases_now())
        if self.mode in ("lockin", "casual") and not self.strict:
            if found and not cmd:                                   # just "Aura": wait for the sentence
                self._wake()
                self.awake_until = time.time() + 7.0
                return
            c = cmd if found else text
            if c.strip().lower() in IGNORED or len(c.strip()) < 3:
                self._note('(too short to be a command: "%s")' % c.strip()[:30])
                return
            if not found and not self._accept_unprompted(c):
                self._second_look(c, audio)
                return
            self._dispatch(c, None if trusted else audio)
        elif found:
            if time.time() >= self.awake_until:
                self._wake()
            if cmd:
                self._dispatch(cmd, None if trusted else audio)
            else:
                self.awake_until = time.time() + 7.0      # just "Aura": wait for the next sentence
        elif time.time() < self.awake_until and not self.strict:
            if self._accept_unprompted(text.strip()):
                self._dispatch(text.strip(), None if trusted else audio)

    def ptt_down(self):
        self._ptt_parts, self._ptt_last = [], 0.0
        self.ptt = True
        self.muted.clear()

    def ptt_up(self):
        """Key released: let the recogniser finish the last words, then hand over the whole sentence."""
        def finish():
            t0 = time.time()
            try:
                if self._dg is not None:
                    self._dg.flush()
            except Exception:
                pass
            while time.time() - t0 < 2.2:
                time.sleep(0.05)
                if time.time() - t0 > 0.35 and (self._ptt_parts and time.time() - self._ptt_last > 0.45):
                    break
            self.ptt = False
            text = " ".join(self._ptt_parts).strip()
            self._ptt_parts = []
            if self.on_ptt_done:
                self.on_ptt_done(text)
        threading.Thread(target=finish, daemon=True).start()

    def _barge_check(self, kw, final=False):
        """kw: text from the keyword recogniser while AURA is speaking. Her own voice used to be decoded as "wait" / "stop" and cut her off
        mid-sentence, so a barge-in now needs a CLEAN stop phrase: only barge words (no [unk] noise), at most 3 words, heard twice 0.3 s apart (or as a final)."""
        if not kw or os.getenv("AURA_BARGE", "0") != "1":
            return False
        toks = kw.split()
        vocab = {w for p in BARGE_WORDS if p != "[unk]" for w in p.split()}
        if not toks or len(toks) > 3 or "[unk]" in toks or any(t not in vocab for t in toks):
            self._barge_seen = 0.0
            return False
        spoken = self.speaking_text().lower().split()
        if all(t in spoken for t in toks):                  # the words are part of what AURA herself is saying
            return False
        now = time.time()
        if final:
            return True
        if self._barge_seen and 0.3 <= now - self._barge_seen <= 2.0:
            self._barge_seen = 0.0
            return True
        if not self._barge_seen or now - self._barge_seen > 2.0:
            self._barge_seen = now
        return False

    @staticmethod
    def _plain(text):
        """Deepgram returns 'Aura, open Chrome.' - the router and wake word expect plain lowercase words."""
        t = text.lower().replace("\u2019", "'")
        t = re.sub(r"(?<=\d)[,](?=\d{3}\b)", "", t)                    # 1,000 -> 1000
        t = t.replace("\u0964", " ")                                      # Hindi full stop
        t = re.sub(r"[^\w\s\u0900-\u097F'@.\-]", " ", t)                # drop , ! ? ; : quotes etc. (keep Devanagari)
        if re.search(r"[\u0900-\u097F]", t):
            import aura_lang
            t = aura_lang.fix_wake(t)
        t = re.sub(r"\.(?=\s|$)", " ", t)                                 # sentence dots only; keep 3.5 and name@gmail.com
        return re.sub(r"\s+", " ", t).strip(" -")

    # ---- Deepgram Nova-3 (streaming cloud recogniser): its finals are accurate enough that the engine skips the slow second transcription
    def _dg_interim(self, text):
        if self.on_live:
            self.on_live(" ".join((self._ptt_parts if self.ptt else []) + [self._plain(text)]).strip())
        if not self.muted.is_set():
            self._partial(self._plain(text))

    def _dg_final(self, text):
        audio = b"".join(self._buf)
        self._buf.clear()
        if self.muted.is_set() or self._enroll is not None:
            return
        text = self._plain(text)
        if text:
            self.on_note('(heard: "%s")' % text[:90])
            self._final(text, audio, None, 0, trusted=True)

    def _run(self):
        try:
            import sounddevice as sd
            from vosk import KaldiRecognizer, Model, SetLogLevel
            SetLogLevel(-1)
            model = Model(self.model_path)
            spk = None

            def make_rec():
                r = KaldiRecognizer(model, self.samplerate)
                try:
                    from vosk import EndpointerMode
                    r.SetEndpointerMode(EndpointerMode.SHORT)
                    r.SetEndpointerDelays(0.25, 0.4, 8.0)
                except Exception:
                    pass
                if spk is not None:
                    r.SetSpkModel(spk)
                return r

            def load_spk():
                if cfg.SPK_MODEL_PATH.exists():
                    from vosk import SpkModel
                    return SpkModel(str(cfg.SPK_MODEL_PATH))
                return None

            if self.voiceprint or self._enroll:
                spk = load_spk()
            rec = make_rec()
            kw = KaldiRecognizer(model, self.samplerate, json.dumps(BARGE_WORDS))
            dg, on_dg = None, False
            try:
                import aura_deepgram
                if aura_deepgram.available() and cfg.STT_ENGINE != "vosk":
                    dg = aura_deepgram.DeepgramStream(self._dg_interim, self._dg_final, self._note, self.samplerate)
                    try:
                        import aura_lang
                        dg.lang = aura_lang.stt_code()
                    except Exception:
                        pass
                    dg.start()
                    self._dg = dg
            except Exception as e:
                print("Deepgram unavailable:", repr(e)[:80])

            def cb(indata, frames, t, status):
                self._q.put(bytes(indata))

            was_muted, ignore_until, barge_cool = False, 0.0, 0.0
            with sd.RawInputStream(samplerate=self.samplerate, blocksize=800, dtype="int16",
                                   channels=1, device=self.device, callback=cb):
                self.ready.set()
                while self._running:
                    try:
                        data = self._q.get(timeout=0.3)
                    except queue.Empty:
                        data = None
                    if self._enroll is not None and time.time() > self._enroll["end"]:
                        self._finish_enroll()
                    if self._reload:
                        self._reload = False
                        spk = load_spk() or spk
                        rec = make_rec()
                    if data is None:
                        continue
                    if self.on_level and time.time() - self._lvl_t > 0.06:           # mic level for the orb
                        self._lvl_t = time.time()
                        try:
                            import array
                            a = array.array("h", bytes(data)[: len(data) // 2 * 2])
                            self.on_level(0.0 if self.muted.is_set() else min(1.0, (max(a) - min(a)) / 2 / 9000.0))
                        except Exception:
                            pass
                    if self.muted.is_set() and time.time() - getattr(self, "_muted_at", time.time()) > 25:
                        self.muted.clear()                                       # a stuck mute is the classic 'she ignores everything'
                        self._note("(mic was stuck muted; reopened)")
                    if self.muted.is_set():                  # AURA is talking: only listen for "stop"/"Aura"
                        was_muted = True
                        is_final = kw.AcceptWaveform(data)
                        if is_final:
                            text = json.loads(kw.Result()).get("text", "")
                        else:
                            text = json.loads(kw.PartialResult()).get("partial", "")
                        if time.time() > barge_cool and self._barge_check(text, final=is_final):
                            barge_cool = time.time() + 1.2
                            kw.Reset()
                            try:
                                self.on_barge()
                            except Exception:
                                pass
                        continue
                    if was_muted:
                        rec.Reset()
                        kw.Reset()
                        self._buf.clear()
                        was_muted, ignore_until = False, time.time() + 0.6     # let the room echo die away
                    if time.time() < ignore_until:
                        continue
                    self._buf.append(data)
                    if dg is not None and dg.feed(data):         # cloud recogniser is live: Vosk rests
                        on_dg = True
                        continue
                    if on_dg:                                    # cloud dropped out: offline Vosk takes over without a gap
                        on_dg = False
                        rec.Reset()
                    if rec.AcceptWaveform(data):
                        res = json.loads(rec.Result())
                        audio = b"".join(self._buf)
                        self._buf.clear()
                        self._final(res.get("text", ""), audio, res.get("spk"), res.get("spk_frames", 0))
                    else:
                        self._partial(json.loads(rec.PartialResult()).get("partial", ""))
        except Exception as e:
            self.error = e
            print("VOICE ERROR:", repr(e))
            self.ready.set()


class WhisperRefiner:
    BASE_PROMPT = "Open, close, search, play, scroll, volume, YouTube, Chrome, Gmail, WhatsApp, Aura, tab, window, write, email, call, type, click."

    def __init__(self, model_name="small.en"):
        self.model_name = model_name
        self.model = None
        self.ready = False
        self.extra_prompt = ""

    def load_async(self):
        threading.Thread(target=self._load, daemon=True).start()

    def _load(self):
        try:
            from faster_whisper import WhisperModel
            self.model = WhisperModel(self.model_name, device="cpu", compute_type="int8", cpu_threads=4)
            self.ready = True
        except Exception as e:
            print("Whisper refine disabled:", repr(e))

    def transcribe(self, pcm_bytes):
        if not self.ready or len(pcm_bytes) < 3200:
            return ""
        try:
            import numpy as np
            audio = np.frombuffer(pcm_bytes, dtype=np.int16).astype(np.float32) / 32768.0
            segs, _ = self.model.transcribe(
                audio, language="en", beam_size=1, condition_on_previous_text=False, vad_filter=True,
                without_timestamps=True, initial_prompt=(self.BASE_PROMPT + " " + self.extra_prompt).strip())
            return " ".join(s.text.strip() for s in segs).strip()
        except Exception as e:
            print("Whisper error:", repr(e))
            return ""


class GoogleRefiner:
    """Google's speech recogniser (what Gemini-style assistants feel like): far more accurate than Vosk or small
    Whisper, ~0.4-0.9 s per command. Needs internet; after repeated failures it steps aside for a minute."""

    def __init__(self, language="en-IN"):
        self.language = language
        self.ready = False
        self._fails, self._block_until = 0, 0.0
        try:
            import speech_recognition as sr
            self.sr = sr
            self.rec = sr.Recognizer()
            self.rec.operation_timeout = 5
            self.ready = True
        except Exception as e:
            print("Google speech unavailable (pip install SpeechRecognition):", repr(e))

    @property
    def online(self):
        return self.ready and time.time() >= self._block_until

    def transcribe(self, pcm_bytes):
        if not self.online or len(pcm_bytes) < 3200:
            return ""
        try:
            audio = self.sr.AudioData(pcm_bytes, 16000, 2)
            text = self.rec.recognize_google(audio, language=self.language)
            self._fails = 0
            return text.strip()
        except self.sr.UnknownValueError:
            return ""
        except Exception as e:
            self._fails += 1
            print("Google speech error:", repr(e))
            if self._fails >= 2:
                self._block_until = time.time() + 60
                self._fails = 0
            return ""


class GroqRefiner:
    """OpenAI Whisper large-v3 running on Groq's servers (the same model family behind ChatGPT voice).
    Much more accurate than Vosk / Google / small local Whisper, usually 0.3-0.6 s. Uses the same GROQ_API_KEY as the brain."""
    HALLUCINATIONS = {"thank you", "thanks for watching", "thank you for watching", "you", "bye", "okay", "the end", "so"}

    def __init__(self, model="whisper-large-v3"):
        self.model = model
        self.url = cfg.CLOUD_BASE + "/audio/transcriptions"
        self.ready = bool(cfg.CLOUD_KEY)
        self.extra_prompt = ""
        self._fails, self._block_until = 0, 0.0
        self.s = None
        if self.ready:
            threading.Thread(target=self._warm, daemon=True).start()

    def _warm(self):
        """Open the HTTPS connection now so the first real command doesn't pay for the handshake."""
        try:
            import requests
            self.s = requests.Session()
            self.s.trust_env = False
            self.s.get(cfg.CLOUD_BASE + "/models", headers={"Authorization": "Bearer " + cfg.CLOUD_KEY}, timeout=5)
        except Exception:
            pass

    @property
    def online(self):
        return self.ready and time.time() >= self._block_until

    @staticmethod
    def _wav(pcm):
        import io
        import wave
        b = io.BytesIO()
        with wave.open(b, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(16000)
            w.writeframes(pcm)
        return b.getvalue()

    def transcribe(self, pcm_bytes):
        if not self.online or len(pcm_bytes) < 6400:                 # < 0.2 s
            return ""
        try:
            import array
            a = array.array("h", pcm_bytes[: len(pcm_bytes) // 2 * 2])
            if max(abs(x) for x in a[:: max(1, len(a) // 4000)]) < 400:      # essentially silence: Whisper would invent words
                return ""
            if self.s is None:
                import requests
                self.s = requests.Session()
                self.s.trust_env = False
            prompt = (WhisperRefiner.BASE_PROMPT + " " + self.extra_prompt).strip()
            r = self.s.post(self.url, headers={"Authorization": "Bearer " + cfg.CLOUD_KEY},
                            files={"file": ("speech.wav", self._wav(pcm_bytes), "audio/wav")},
                            data={"model": self.model, "language": "en", "prompt": prompt[:600],
                                  "response_format": "json", "temperature": "0"}, timeout=(3, 8))
            if r.status_code in (401, 403):
                print("Groq speech: key rejected")
                self.ready = False
                return ""
            r.raise_for_status()
            text = (r.json().get("text") or "").strip()
            self._fails = 0
            if text.lower().strip(" .!?,") in self.HALLUCINATIONS and len(pcm_bytes) < 48000:
                return ""
            return text
        except Exception as e:
            self._fails += 1
            print("Groq speech error:", repr(e)[:160])
            if self._fails >= 2:
                self._block_until = time.time() + 45
                self._fails = 0
            return ""


class SpeechRefiner:
    """Second-opinion transcriber used by the engine: Google first, then local Whisper (offline)."""

    def __init__(self, whisper_model="small.en", engine="auto", language="en-IN"):
        self.engine = engine
        self.whisper = WhisperRefiner(whisper_model)
        self.google = GoogleRefiner(language) if engine in ("auto", "google", "groq") else None
        self.groq = GroqRefiner(cfg.STT_GROQ_MODEL) if (cfg.CLOUD_KEY and engine in ("auto", "groq")) else None
        self._whisper_started = False

    @property
    def best_online(self):
        """True when the strong cloud recogniser (Groq Whisper large-v3) is available right now."""
        return bool(self.groq and self.groq.online)

    @property
    def extra_prompt(self):
        return self.whisper.extra_prompt

    @extra_prompt.setter
    def extra_prompt(self, v):
        self.whisper.extra_prompt = v
        if self.groq:
            self.groq.extra_prompt = v

    @property
    def ready(self):
        if self.engine == "vosk":
            return False
        return bool((self.groq and self.groq.ready) or (self.google and self.google.ready) or self.whisper.ready)

    def load_async(self):
        """Whisper is the offline fallback: load it now only if Google isn't available, else on first failure."""
        if self.engine == "whisper" or not (self.google and self.google.ready):
            self._whisper_started = True
            self.whisper.load_async()

    def transcribe(self, pcm_bytes):
        if self.groq and self.groq.online:
            t = self.groq.transcribe(pcm_bytes)
            if t:
                return t
            if self.groq.online:                           # online but heard only silence / noise
                return ""
        if self.google and self.google.online:
            t = self.google.transcribe(pcm_bytes)
            if t:
                return t
            if self.google.online:                         # online but heard nothing: don't waste time on Whisper
                return ""
        if not self._whisper_started:
            self._whisper_started = True
            self.whisper.load_async()
        return self.whisper.transcribe(pcm_bytes) if self.whisper.ready else ""
