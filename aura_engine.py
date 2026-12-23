"""aura_engine.py - the orchestrator.

voice/text -> instant router -> (whisper second opinion) -> router again -> LLM with tools
Each stage only runs if the previous one could not answer, so the common commands cost milliseconds.
"""
import threading
import time

import os
import random
import re

import aura_comms as comms
import aura_config as cfg
from aura_actions import QUIET_KINDS, Actions
from aura_boot import ensure_ollama, ensure_spk_model, ensure_vosk_model
from aura_brain import Brain, tool_to_intent
import aura_plugins
import aura_power
from aura_router import Ctx, Intent, route as _route_core_fn, strip_wake_fuzzy
import aura_lang
import aura_cortex

aura_lang.install_live_wrapper()
from aura_stt import SpeechRefiner, VoiceListener
from aura_tts import Speaker
from aura_utils import SentenceChunker, clean_for_speech
from aura_vision import Vision

KEYISH = {"write", "keys", "hotkey", "type_into", "click", "scroll"}
OPENISH = {"open", "focus", "play", "search"}
SCREEN_KINDS = KEYISH | OPENISH | {"msg", "ig", "call", "screenshot", "mouse", "mousemove", "mousenudge", "windows", "winstate", "close_app", "quit_app",
                                    "vision", "gestures", "media", "ui", "pick", "open_last", "mail_reply_ui"}      # need a visible, unlocked screen


class _Speakable:
    """Turns the streamed answer into what she says out loud: prose as it comes, bullet and numbered items as plain sentences,
    nothing for code blocks, tables and headings. So she tells you the content instead of pointing at the screen."""

    _ITEM = re.compile(r"^\s*(?:[-*+\u2022]\s+|\d+[.)]\s+)")
    _STRUCT = re.compile(r"^\s*(?:#{1,6}\s|[-*+\u2022]\s|\d+[.)]\s|\||```|>\s?)")

    def __init__(self):
        self.full, self.pos, self.mode, self.emitted = "", 0, None, 0
        self.in_code, self.cut = False, False

    def feed(self, delta):
        self.full += delta
        out = ""
        while True:
            nl = self.full.find("\n", self.pos)
            if nl == -1:
                break
            out += self._line(self.full[self.pos:nl])
            self.pos, self.mode, self.emitted = nl + 1, None, 0
        return out + self._partial(self.full[self.pos:])

    def finish(self):
        """Flush a last line that had no newline."""
        rest = self.full[self.pos:]
        if not rest.strip():
            return ""
        out = self._line(rest, tail=True)
        self.pos, self.mode, self.emitted = len(self.full), None, 0
        return out

    def _partial(self, rest):
        if self.in_code or self.mode == "buffer":
            return ""
        if self.mode is None:
            st = rest.lstrip()
            if not st:
                return ""
            if len(st) < 3 and re.match(r"^[-*+\u2022#>|`\d.)]+$", st):
                return ""                                           # could still turn into a list marker
            self.mode = "buffer" if self._STRUCT.match(rest) else "prose"
            if self.mode == "buffer":
                return ""
        out = rest[self.emitted:]
        self.emitted = len(rest)
        return out

    def _line(self, line, tail=False):
        if line.strip().startswith("```"):
            self.in_code = not self.in_code
            self.cut = True
            return ""
        if self.in_code:
            return ""
        if self.mode == "prose":
            return line[self.emitted:] + "\n"
        if not line.strip():
            return "\n"
        if re.match(r"^\s*#{1,6}\s", line) or line.lstrip().startswith("|"):
            self.cut = True
            return ""
        m = self._ITEM.match(line)
        if m:
            t = line[m.end():].strip()
            t = re.sub(r"\s*[:\u2013-]\s*$", "", t)
            return t + ("" if t.endswith((".", "!", "?", "\u0964")) else ".") + "\n"
        return re.sub(r"^\s*>\s?", "", line) + "\n"


def route_any(text, ctx=None):
    """Router that also understands Hindi / Hinglish commands (they are turned into English commands first)."""
    import aura_lang
    if aura_lang.looks_hindi_command(text):
        en = aura_lang.to_english(aura_lang.fix_wake(text))
        r = _route_core_fn(en, ctx) if en else None
        if r:
            return r
    return _route_core_fn(text, ctx)


route = route_any

DEICTIC_HI = re.compile(r"इस (?:पर|को|में|का)|यह क्या|ये क्या|स्क्रीन पर|हल कर|सॉल्व|कौन सा (?:लूँ|लूं|खरीदूँ|खरीदूं)|क्या ग़लत|क्या गलत")
DEICTIC = re.compile(r"\b(this|these|those|that one|which (?:one|of)|on (?:my |the )?screen|right here|solve|the (?:question|problem|quiz|page|error|price|options?)|"
                     r"should i (?:buy|pick|choose|get|go with)|what(?:'s| is) wrong with)\b", re.I)


def aura_live_needs(text):
    try:
        import aura_live
        return bool(aura_live.needs_live(text))
    except Exception:
        return False



def aura_understand_task(text):
    try:
        import aura_understand
        return bool(aura_understand.TASKWORDS.search(text))
    except Exception:
        return False


_YES_WORDS = {"yes", "yeah", "yep", "yup", "sure", "ok", "okay", "please", "do it", "go ahead", "yes please", "sure thing", "haan", "han", "ha", "haan karo", "\u0939\u093e\u0901", "\u0939\u093e\u0902", "\u0920\u0940\u0915 \u0939\u0948"}
_NO_WORDS = {"no", "nope", "nah", "not now", "later", "no thanks", "no thank you", "nahi", "nahin", "\u0928\u0939\u0940\u0902", "\u0928\u0939\u0940"}


class Engine:
    def __init__(self, post):
        self.alert_min = int(os.getenv("AURA_ALERT_MIN", "10") or 0)
        self._say_hint = None
        self._ui_post = post                               # post(event_tuple) -> UI thread
        self.post = self._post_mirror                      # ...and the floating card sees the same events
        self.card, self._streaming, self._streamed = None, False, False
        self.ctx = Ctx()
        self.brain = Brain()
        self.mode = cfg.LISTEN_MODE
        self.refiner = SpeechRefiner(cfg.WHISPER_MODEL, cfg.STT_ENGINE, cfg.STT_LANG)
        self.speaker = Speaker(on_start=self._speech_start, on_end=self._speech_end, on_audio=self._audio_start,
                               rate=cfg.TTS_RATE, voice_hint=cfg.TTS_VOICE_HINT)
        self.speaker.on_error = lambda m: self.post(("log", "system", "(voice problem: %s)" % m))
        self.listener = None
        self.gestures = None
        self.actions = Actions(say_cb=self.say, vision=None)
        self.vision = Vision(self.brain, lambda: self.actions.pg)
        self.actions.vision = self.vision
        self._gen = 0
        self._t0 = None
        self._route = ""
        self._reported = True
        self._lock = threading.Lock()
        self.pending = None                                # draft waiting for 'send'
        self.pro = None                                    # proactive mode (aura_proactive)
        aura_plugins.llm_ready = lambda: bool(cfg.CLOUD_KEY and self.brain.cloud_on() and getattr(self.brain, 'ok', True))
        self._offer = None                                 # (command, expiry): something she offered and is waiting for a yes to
        self._code_busy = False
        self._code_cancel = threading.Event()
        comms.ensure_file()

    # ------------------------------------------------------------ floating answer card
    def _deva_ok_blocked(self, ev):
        """Pillow without raqm cannot shape Devanagari: leave Hindi text to the main window instead of drawing broken letters on the card."""
        if getattr(self, "_deva_ok", "yes") != "no":
            return False
        return any(isinstance(x, str) and aura_lang.has_deva(x) for x in ev)

    def _post_mirror(self, ev):
        self._ui_post(ev)
        c = self.card
        if c is None:
            return
        try:
            t = ev[0]
            show = getattr(self.ctx, "source", "voice") != "text"           # typed in the AURA window: that window is the answer
            if show and aura_lang.mode() != "en" and not getattr(self, "_deva_ok", None):
                try:
                    import aura_card
                    self._deva_ok = "yes" if aura_card.can_deva() else "no"
                except Exception:
                    self._deva_ok = "no"
            if self._deva_ok_blocked(ev):
                show = False
            if t == "stream_start":
                self._streaming, self._streamed = True, False
                if show:
                    c.clear()
                    c.thinking("")
            elif t == "stream" and show and self._streaming:
                c.stream(ev[1])
            elif t == "stream_end":
                if self._streaming and show:
                    c.done()
                self._streaming, self._streamed = False, True
            elif t == "log" and ev[1] == "aura" and show and not self._streaming and not self._streamed:
                c.say(ev[2])
            elif t == "log" and ev[1] == "you" and show:
                self._streamed = False
        except Exception as e:
            print("card:", repr(e)[:80])

    def _live(self, text):
        self._ui_post(("live", text))
        if self.card and self.listener and self.listener.ptt:
            self.card.live(text)

    def _filler(self, phrases, hint):
        """A wait cue. Silent by default (shown on the card and status line); spoken only with AURA_FILLER=1."""
        if os.getenv("AURA_FILLER") == "1":
            self._speak(random.choice(phrases))
        if self.card:
            self.card.thinking(hint)
        self.post(("log", "system", "(%s)" % hint.rstrip("\u2026").lower()))

    def _ptt_down(self):
        try:
            if self.vision.ocr_ok():
                self.vision.prefetch(self.vision.snap())          # read the screen while you talk
        except Exception as ex:
            print("snap:", repr(ex)[:80])
        self._gen += 1
        self.speaker.stop()
        if self.pro:
            self.pro.touch()
        self.ctx.source = "voice"
        if self.card:
            self.card.listening()
        if self.listener:
            self.listener.ptt_down()

    def _ptt_up(self, held):
        if not self.listener:
            return
        if held < 0.25:                                           # a tap, not a hold
            self.listener.ptt = False
            if self.card:
                self.card.hide()
            return
        if self.card:
            self.card.thinking("")
        self.listener.ptt_up()

    def _ptt_done(self, text):
        if not text:
            if self.card:
                self.card.say("I didn't catch that. Hold the key and speak.", "error", 3)
            return
        self.ptt_text = text
        threading.Thread(target=self.handle, args=(text, None, "ptt"), daemon=True).start()

    # ------------------------------------------------------------ lifecycle
    def _on_unlock(self):
        q, self.locked_queue = self.locked_queue, []
        if q:
            self.say("Welcome back. Finishing what I held for you.")
            time.sleep(1.2)
            self._run_intents(q, self._gen)

    def start(self):
        self.locked_queue = []
        self.alert_min = int(os.getenv("AURA_ALERT_MIN", "10") or 0)
        threading.Thread(target=cfg.prune_cache, daemon=True).start()          # old audio cache out of OneDrive + size cap
        threading.Thread(target=self._class_alerts, daemon=True).start()
        try:
            import aura_proactive
            self.pro = aura_proactive.Proactive(self, mem=self.brain.mem)
            self.pro.start()
        except Exception as e:
            print("proactive not started:", repr(e)[:80])
        threading.Thread(target=self._briefing, daemon=True).start()
        try:
            if os.getenv("AURA_KEEP_AWAKE", "1") == "1" and cfg.load_settings().get("keep_awake", True):
                aura_power.keep_awake(True)                          # never sleep while AURA runs; talk to her from the lock screen
            aura_power.watch(self._on_unlock)
        except Exception as e:
            print("power:", repr(e)[:80])
        try:
            if os.getenv("AURA_CARD", "1") == "1" and cfg.load_settings().get("card", True):
                import aura_card
                self.card = aura_card.Card()
            import aura_ptt
            spec = aura_ptt.start(self._ptt_down, self._ptt_up)
            if spec:
                self.post(("log", "system", "Hold %s to talk to me from any app." % spec.replace("+", " + ").title()))
        except Exception as e:
            print("card/ptt:", repr(e)[:80])
        try:
            threading.Thread(target=lambda: comms.sync(), daemon=True).start()     # pick up any new contacts export silently
        except Exception:
            pass
        try:
            import aura_news
            aura_news.start()                                  # headlines refresh in the background, always fresh
        except Exception as e:
            print("news feed not started:", repr(e)[:60])
        threading.Thread(target=self._greet, daemon=True).start()     # greet first: loading models can take a minute at login
        threading.Thread(target=self._boot, daemon=True).start()

    def _greet(self):
        if not cfg.GREETING:
            return
        t0 = time.time()
        while self.speaker.backend_name == "starting" and time.time() - t0 < 25:
            time.sleep(0.15)
        g = cfg.GREETING
        if g == "auto":
            import aura_persona
            h = time.localtime().tm_hour
            part = "morning" if 4 <= h < 12 else "afternoon" if 12 <= h < 17 else "evening" if 17 <= h < 22 else "night"
            g = {"pro": "Good %s, %s. AURA is online." % (part, cfg.OWNER),
                 "friend": "Hey %s! Good %s. I'm up and ready." % (cfg.OWNER, part)}.get(
                aura_persona.STYLE, "Hey %s, good %s! I'm here whenever you need me." % (cfg.OWNER, part))
        self.say(g)

    def _boot(self):
        log = lambda s: self.post(("log", "system", s))
        self.post(("status", "starting"))
        aura_plugins.load_plugins(log=log)
        self.actions.preload()
        threading.Thread(target=self._selfcheck, daemon=True).start()
        if ensure_ollama(log=log):
            self.brain.warmup()
        self.vision.warm_ocr()
        if cfg.USE_WHISPER_REFINE:
            try:
                self.refiner.extra_prompt = ", ".join(k for k in comms._load() if not k.startswith("_") and k != "example person")
            except Exception:
                pass
            self.refiner.load_async()
        ensure_vosk_model(log=log)
        self.listener = VoiceListener(cfg.VOSK_MODEL_PATH, cfg.WAKE_ALIASES, on_command=self.on_voice,
                                      on_wake=lambda: self.post(("status", "listening")), mode=self.mode,
                                      device=cfg.MIC_DEVICE, followup=cfg.FOLLOWUP_SECONDS,
                                      on_barge=self._barge, on_note=lambda m: self.post(("log", "system", m)))
        self.listener.speaking_text = lambda: self.speaker.last_spoken
        self.listener.is_command = self._is_command
        self.listener.router_hit = self._router_hit
        self.listener.recheck = lambda audio: self.refiner.transcribe(audio) if self.refiner.best_online else ""
        from aura_winapi import audio_playing
        self.listener.music_playing = audio_playing
        self.listener.on_ptt_done = self._ptt_done
        self.listener.on_live = self._live
        self.listener.on_level = lambda v: self._ui_post(("level", round(v, 2)))
        self.listener.start()
        self.listener.ready.wait(timeout=30)
        if self.listener.error:
            log("Voice input unavailable (%s). Typing still works." % self.listener.error)
        else:
            log({"wake": "Voice ready - say 'Aura' then your command.", "casual": "Casual mode - just talk; I only react when it's meant for me.", "lockin": "Lock-in mode - I'm listening to every word."}.get(self.mode, "Voice ready."))
        self.post(("mode", self.mode))
        self.post(("status", "ready"))

    def _selfcheck(self):
        """Tell the user plainly what works, so nothing fails silently in front of people."""
        log = lambda s_: self.post(("log", "system", s_))
        time.sleep(1.5)
        cloud, local = self.brain.health()
        if cfg.CLOUD_KEY and cloud:
            log("Brain: fast cloud (%s)%s" % (cfg.CLOUD_MODEL, " + local backup" if local else ""))
        elif cfg.CLOUD_KEY and not cloud:
            log("Brain: cloud key set but unreachable - using %s" % ("local model" if local else "NOTHING (commands + small talk only)"))
        elif local:
            log("Brain: local model %s (add GROQ_API_KEY to .env for much faster answers)" % cfg.LLM_MODEL)
        else:
            log("Brain: OFFLINE - commands and small talk still work. Start Ollama or add GROQ_API_KEY.")
        t0 = time.time()
        while self.speaker.backend_name == "starting" and time.time() - t0 < 20:
            time.sleep(0.2)
        log("Voice: %s%s" % (self.speaker.backend_name, "" if self.speaker.backend_name == "edge" else " (offline voice - neural needs internet)"))
        if not (cloud or local):
            self.brain.ok = False

    # ------------------------------------------------------------ presentations and websites
    def _create(self, kind, request, gen, info=None, n=8, hint=""):
        """Build a presentation (kind='deck') or website (kind='site') in its own folder on the Desktop and open it."""
        if info is None:
            if kind == "deck":
                import aura_deck
                info, n = aura_deck.parse_request(request)
            else:
                info = re.sub(r"^.*?\b(?:website|web ?site|web ?page|landing page|site|homepage|home page|portfolio)\b\s*(?:on|about|for|of|from|called|named)?\s*",
                              "", request, flags=re.I).strip(" .,")
                info = re.sub(r"\b(?:all )?by yourself\b|\bon your own\b|\bautomatically\b|\byourself\b", "", info, flags=re.I).strip(" .,")
            hint = request
            if not info or "clipboard" in info.lower():
                try:
                    import pyperclip
                    clip = pyperclip.paste().strip()
                    if len(clip) > 40:
                        info = clip
                except Exception:
                    pass
            if info and re.match(r"(?:my|our|the|this)\b", info.lower()) and len(info.split()) < 8:
                try:                                                          # "this project": use what you told me earlier in this chat
                    turns = [m_["content"] for m_ in (self.brain.history or [])[-12:] if m_.get("role") == "user" and isinstance(m_.get("content"), str)]
                    earlier = " ".join(t_ for t_ in turns if len(t_.split()) >= 6 and not re.search(r"\b(?:ppts?|presentation|slides?|website)\b", t_.lower()))
                    if len(earlier.split()) >= 25:
                        self.say("Using what you told me about the project.")
                        info = earlier[-3500:]
                except Exception:
                    pass
            if info and re.match(r"(?:my|our|the|this)\b", info.lower()) and len(info.split()) < 8:
                lw = self.brain.mem.last_work()
                if lw and lw.get("info") and time.time() - lw["t"] < 7 * 86400:      # "my project" = the one from last time
                    self.say("Using the details from %s." % lw["title"])
                    info = lw["info"]
            if not info or (re.match(r"(?:my|our|the|this)\b", info.lower()) and len(info.split()) < 8):
                self.deck_wait = (time.time() + 120, n, kind, hint)     # the next thing you say becomes the info
                if self.listener:
                    self.listener.accept_all_until = time.time() + 120
                    self.listener.keep_awake(120)
                what = "your project" if kind == "deck" else "the website: what it is for, what it offers, and anything it should say"
                return "Sure! Tell me about %s. Take your time, I'm listening." % what
        word = "presentation" if kind == "deck" else "website"
        self.say("On it. Designing your %s now. Give me a minute." % word)
        self.post(("status", "thinking"))
        logf = lambda s_: self.post(("log", "system", s_))
        try:
            if kind == "deck":
                import aura_deck
                path, outline = aura_deck.make_deck(self.brain, info, n, log=logf, say=self.say, style_hint=hint)
                detail = "%d slides" % (len(outline.get("slides", [])) + 2)
            else:
                import aura_site
                path, outline = aura_site.make_site(self.brain, info, log=logf, style_hint=hint)
                detail = "ready to open or upload anywhere"
        except ImportError:
            return "I need python-pptx for that. Run: pip install python-pptx"
        except Exception as e:
            print("CREATE ERROR:", repr(e))
            return "Sorry, I couldn't build the %s. %s" % (word, repr(e)[:80])
        self.post(("log", "system", "Saved: %s" % path))
        try:
            self.brain.mem.add_work(kind, (outline.get("title") if isinstance(outline, dict) else "") or word, path, info, hint)
        except Exception:
            pass
        try:
            os.startfile(str(path))
        except Exception:
            pass
        return "Your %s is ready: %s. I saved it in a new folder called AURA Creations on your Desktop and opened it for you." % (word, detail)

    def shutdown(self):
        if self.listener:
            self.listener.stop()
        self.set_gestures(False)
        self.speaker.stop()

    # ------------------------------------------------------------ speaker callbacks
    def _speech_start(self):
        if self.listener:
            self.listener.mute()
        self.post(("status", "speaking"))

    def _audio_start(self):
        if self._t0 and not self._reported:
            self._reported = True
            ms = int((time.perf_counter() - self._t0) * 1000)
            m = getattr(self, "_marks", {})
            print("LATENCY %d ms to first audio | route=%s brain=%s | 2nd-transcribe=%sms first-token=%sms (after this the rest is voice synthesis)"
                  % (ms, self._route, self.brain.provider, m.get("stt2", "-"), m.get("llm1", "-")))
            self.post(("latency", ms, self._route))

    _CMD_START = re.compile(
        r"^(?:please |hey |ok |okay |can you |could you |will you |would you |just )*(?:open|launch|start|close|quit|exit|play|pause|resume|stop|"
        r"search|google|look|find|type|write|click|press|scroll|turn|set|show|take|call|dial|email|mail|message|whatsapp|text|remind|remember|"
        r"switch|go|lock|shut|restart|read|volume|mute|unmute|increase|decrease|minimi[sz]e|maximi[sz]e|next|previous|skip|repeat|"
        r"what|what's|who|when|where|why|how|tell|explain|define|translate|calculate|is|are|do|does|did|which|summari[sz]e|learn|forget|add)\b", re.I)

    def _router_hit(self, text):
        try:
            return route(text, self.ctx) is not None
        except Exception:
            return False

    def _is_command(self, text):
        """Does this unprompted speech sound like something said TO AURA (not singing or chatter)?"""
        try:
            if route(text, self.ctx) is not None:
                return True
        except Exception:
            pass
        return bool(self._CMD_START.match(text.strip()))

    def _barge(self):
        """The user said 'stop' / 'Aura' over AURA's voice."""
        self.stop_all()
        if self.listener:
            self.listener.keep_awake(cfg.FOLLOWUP_SECONDS)
        self.post(("log", "system", "(interrupted)"))

    def _speech_end(self):
        if self.listener:
            self.listener.unmute()
        self.post(("status", "listening" if (self.listener and self.listener.awake) else "ready"))

    # ------------------------------------------------------------ public controls
    def _speak(self, text):
        t = clean_for_speech(text)
        if t:
            if self.listener:
                self.listener.add_echo(t)
            self.speaker.say(t)

    def say(self, text):
        hint, self._say_hint = getattr(self, "_say_hint", None), None
        self._last_full = text
        self._last_full_t = time.time()
        spoken = hint or self._voice_version(text)
        shown, translated = text, False
        if aura_lang.reply_lang() == "hi" and spoken and not aura_lang.has_deva(spoken):
            tr = self._to_hindi(spoken)
            if tr:
                spoken, translated = tr, True
                if not hint and "\n" not in text and len(text) < 300:
                    shown = tr
        self.post(("log", "aura", shown))
        self._speak(spoken)

    def _to_hindi(self, text):
        """Speak handler messages ('Done, I moved 12 files...') in Hindi when she is in Hindi mode."""
        text = (text or "").strip()
        if not text or len(re.findall(r"[A-Za-z]", text)) < 3:
            return ""
        cache = self.__dict__.setdefault("_hi_cache", {})
        if text in cache:
            return cache[text]
        try:
            msgs = [{"role": "system", "content": "Translate into natural, warm, SPOKEN Hindi written in Devanagari, as a young woman talking to a close friend "
                     "(feminine verb forms). Keep numbers, file names, app names and sizes (like 2.1 GB) as they are. Short sentences ending with \u0964. "
                     "Output ONLY the translation."},
                    {"role": "user", "content": text[:500]}]
            out = "".join(e[1] for e in self.brain.stream(msgs, num_predict=220, cloud_model=aura_lang.HI_MODEL) if e[0] == "text").strip()
        except Exception:
            return ""
        out = out.strip("\"' \n")
        if not aura_lang.has_deva(out):
            return ""
        cache[text] = out
        if len(cache) > 200:
            cache.pop(next(iter(cache)))
        return out

    @staticmethod
    def _flatten(text):
        """Full reply as sentences: prose as written, list items as sentences, no code / tables / headings."""
        sp = _Speakable()
        t = sp.feed((text or "") + "\n") + sp.finish()
        t = re.sub(r"\n+", " ", t)
        return [x.strip() for x in re.split(r"(?<=[.!?\u0964])\s+", t) if x.strip()]

    @staticmethod
    def _voice_version(text):
        """What she says out loud: the actual content in a natural flow (up to a few sentences), never 'it's on your screen'."""
        sents = Engine._flatten(text)
        cap = max(2, cfg.MAX_SPOKEN_SENTENCES)
        out = " ".join(sents[:cap])
        if len(sents) > cap:
            out += " " + ("\u0906\u0917\u0947 \u092c\u0924\u093e\u090a\u0901?" if aura_lang.has_deva(out) else "Want me to keep going?")
        return out or (text or "").strip()

    def _read_more(self, hindi=False):
        full = getattr(self, "_last_full", "")
        if not full or time.time() - getattr(self, "_last_full_t", 0) > 180:
            return False
        sents = self._flatten(full)
        if not sents:
            return False
        self.post(("log", "system", "(reading the full answer)"))
        for i in range(0, len(sents), 3):
            self._speak(" ".join(sents[i:i + 3]))
        return True

    def _set_lang(self, m):
        aura_lang.set_mode(m)
        try:
            if self.listener and getattr(self.listener, "_dg", None):
                self.listener._dg.set_lang(aura_lang.stt_code())
        except Exception as e:
            print("lang switch:", repr(e)[:80])
        msg = aura_lang.switch_reply(m)
        self.ctx.last_reply = msg
        self.post(("lang", m))
        self.post(("log", "aura", msg))
        self._speak(msg)

    def stop_all(self):
        self._code_cancel.set()
        self._gen += 1
        self.speaker.stop()
        if self.actions.cancel_power():
            self.post(("log", "aura", "Shutdown cancelled."))
        self.post(("status", "ready"))

    def set_mode(self, mode):
        mode = {"direct": "lockin", "auto": "casual"}.get(mode, mode)
        self.mode = mode
        cfg.save_setting("listen_mode", mode)
        if self.listener:
            self.listener.mode = mode
            self.listener.keep_awake(cfg.FOLLOWUP_SECONDS)
        self.post(("mode", mode))

    def _gesture_event(self, msg):
        self.post(("log", "system", msg))
        if msg in ("Gestures off",) or msg.startswith(("Gesture dependencies", "Could not open camera")):
            self.post(("gestures", False))

    def set_gestures(self, on):
        """Vision mode: webcam hand tracking with a live preview window (press q in it, or say 'stop vision mode')."""
        try:
            if on:
                if self.gestures is None:
                    from aura_gestures import GestureController
                    self.gestures = GestureController(preview=True, on_event=self._gesture_event)
                self.gestures.start()
                self.post(("log", "system", "Vision mode on - show one hand to the camera. Index finger moves, pinch clicks."))
            elif self.gestures:
                self.gestures.stop()
            self.post(("gestures", bool(on)))
        except Exception as e:
            self.post(("log", "system", "Vision mode unavailable: %r" % e))
            self.post(("gestures", False))

    def new_session(self):
        self.brain.new_session()
        self.ctx = Ctx()

    def set_voice(self, on):
        self.speaker.set_enabled(on)

    # ------------------------------------------------------------ entry points
    def submit_text(self, text):
        threading.Thread(target=self.handle, args=(text, None, "text"), daemon=True).start()

    def on_voice(self, text, audio):
        self.handle(text, audio, "voice")

    # ------------------------------------------------------------ main pipeline
    def handle(self, text, audio=None, source="voice"):
        text = text.strip()
        if not text:
            return
        self._gen += 1
        gen = self._gen
        self._t0, self._reported, self._route = time.perf_counter(), False, "fast"
        self._marks = {}
        self.ctx.source = source
        if self.pro:
            self.pro.touch()
        if self.speaker.busy:
            self.post(("log", "system", "(stopped speaking: new input \"%s\" from %s)" % (text[:50], source)))
        self.speaker.stop()
        self.post(("log", "you", text))
        self.post(("status", "thinking"))
        try:
            strip = (lambda x: strip_wake_fuzzy(x)) if self.mode in ("wake", "casual", "lockin") else (lambda x: x)
            text = strip(text) or text
            text = aura_lang.fix_wake(text)
            lm = aura_lang.detect_switch(text)
            if lm:
                self._set_lang(lm)
                return
            aura_lang.note_user(text)
            off, self._offer = self._offer, None
            if off and time.time() < off[1] and not self.ctx.file_plan:
                low = re.sub(r"[^a-z\u0900-\u097f ]", "", text.lower()).strip()
                if low in _YES_WORDS:
                    text = off[0]
                elif low in _NO_WORDS:
                    self.say("Okay.")
                    return
            if not self.ctx.file_plan and len(text) < 160:
                try:
                    dl = self.brain.mem.parse_deadline(text)
                except Exception:
                    dl = None
                if dl:
                    self.brain.mem.add_deadline(dl["title"], dl["due"])
                    import aura_dates
                    when = aura_dates.nice(__import__("datetime").date.fromisoformat(dl["due"]))
                    r_ = "Noted: %s %s. I'll remind you before it." % (dl["title"], when)
                    self.ctx.last_reply = r_
                    self.say(r_)
                    return
            if re.match(r"^\s*(?:read (?:it|that|this|the rest|the full answer|the whole (?:thing|answer))(?: (?:all|out|aloud|again|to me))*|go on|continue|keep going|tell me more|say (?:it|that) again|repeat(?: that| it)?|the rest|"
                        r"पूरा (?:पढ़ो|पढ़ कर सुनाओ|सुनाओ|बताओ)|आगे (?:बताओ|बोलो|पढ़ो)|और बताओ|फिर से बोलो|दोबारा बोलो|दोहराओ|pura padho|aage batao)\s*[.!?\u0964]*\s*$", text, re.I) \
                    and getattr(self, "_last_full", "") and time.time() - getattr(self, "_last_full_t", 0) < 180:
                if self._read_more():
                    return
            intents = None
            if getattr(self, "pending_send", None) and len(text.split()) <= 7 and re.match(
                    r"(?:no[,. ]+)?(?:wait|hold on|hold up|stop|cancel|abort|don'?t send|do not send|never ?mind|not yet)\b", text.strip(), re.I):
                self._cancel_pending()
                return
            if getattr(self, "deck_wait", None) and time.time() < self.deck_wait[0] and len(text.split()) >= 4:
                _, n_wait, kind_wait, hint_wait = self.deck_wait
                self.deck_wait = None
                if self.listener:
                    self.listener.accept_all_until = 0
                r_ = self._create(kind_wait, "", gen, info=text, n=n_wait, hint=hint_wait)
                if r_ and gen == self._gen:
                    self.ctx.last_reply = r_
                    self.say(r_)
                return
            quick = aura_plugins.match(text, self.ctx)             # small talk / plugins: instant, no LLM, can't fail
            if quick and gen == self._gen:
                self._route = "instant"
                self.ctx.last_reply = quick
                self.say(quick)
                return
            can_refine = bool(audio and self.refiner.ready)
            if cfg.STT_MODE == "accurate" and can_refine:
                text = self._refine(text, audio, strip)
                intents = route(text, self.ctx)
            else:
                intents = route(text, self.ctx)                    # instant path: no second transcription
                # names / numbers must be exact, and unclear speech deserves a better transcript
                kinds = ("mail", "msg", "call", "add_contact", "write")
                if self.refiner.best_online:                       # Whisper large-v3 is ~0.4 s: also double-check anything with free text
                    kinds += ("search", "play", "type_into", "keys", "remember", "timer")
                careful = intents and any(i.kind in kinds for i in intents)
                if can_refine and (intents is None or careful):
                    better = self._refine(text, audio, strip)
                    if better != text:
                        text, intents = better, route(better, self.ctx)
                        quick = aura_plugins.match(text, self.ctx)
                        if quick and gen == self._gen:
                            self._route = "instant"
                            self.ctx.last_reply = quick
                            self.say(quick)
                            return
            if gen != self._gen:
                return
            if self._cortex_applies(text, intents) and self._cortex_run(text, intents, gen):
                return                                         # she understood it (chat / did it / asked / planned it)
            if gen != self._gen:
                return
            if not intents:
                try:
                    import aura_understand
                    intents = aura_understand.interpret(self.brain, text, route, self.ctx, self.brain.history)     # typos + meaning, not exact phrases
                except Exception as e:
                    print("understand error:", repr(e)[:80])
            if intents and len(intents) == 1 and intents[0].kind in ("search", "open", "write", "play") and self._wants_agent(text) \
                    and re.search(r"\b(?:and then|then|after that|afterwards)\b", text, re.I):
                intents = None                                     # "find X and then tell me Y" is a goal, not a web search for that sentence
            if intents and self._think_first(text, intents):
                self._route = "think"
                self._ask_llm(text, gen)                       # she thinks it through; the rule result is only the fallback
                if not self._ask_ok and gen == self._gen:
                    self._run_intents(intents, gen)
            elif intents:
                self._run_intents(intents, gen)
            elif self._wants_agent(text):
                self._route = "agent"
                final = self._run_agent(text, gen)
                if final and gen == self._gen:
                    self.ctx.last_reply = final
                    self.say(final)
            elif (DEICTIC.search(text) or (aura_lang.has_deva(text) and DEICTIC_HI.search(text))) and not aura_live_needs(text):      # "which one should I buy", "solve this": look at the screen
                self._route = "vision"
                self._filler(("Let me see.", "One moment.", "Let me look."), "Looking at your screen\u2026")
                self._vision(text, gen, "answer")
            else:
                self._route = "llm"
                self._ask_llm(text, gen)
        except Exception as e:
            print("HANDLE ERROR:", repr(e))
            self.say("Sorry, something went wrong.")
        finally:
            if gen == self._gen and not self.speaker.busy:
                self.post(("status", "listening" if (self.listener and self.listener.awake) else "ready"))

    _SOFT = ("search", "play", "write", "type_into", "open")
    _CONVO = re.compile(r"^(?:can you|could you|would you|should|tell me|explain|which|what|why|how|who|is|are|do you)\b", re.I)

    def _think_first(self, text, intents):
        """Rules are reflexes (stop, volume, 'open chrome'). A longer, conversational sentence that a rule only half-understood goes to the
        language model, which can answer, ask, or call the right tool. If the model gives nothing the rule result still runs."""
        try:
            if not cfg.THINK or len(intents) != 1 or intents[0].kind not in self._SOFT or self.ctx.file_plan:
                return False
            if not (cfg.CLOUD_KEY and self.brain.cloud_on()) or self._wants_agent(text):
                return False
            n = len(text.split())
            if intents[0].kind in ("open", "play"):
                return n >= 8 or "?" in text
            return n >= 7 or "?" in text or bool(self._CONVO.match(text.strip()))
        except Exception:
            return False

    def _wants_agent(self, text):
        import aura_agent
        if getattr(self.brain, "ok", True) is False:
            return False
        return aura_agent.wants_agent(text) or (aura_lang.looks_hindi_command(text) and aura_agent.wants_agent(aura_lang.to_english(text)))

    def _run_agent(self, text, gen):
        import aura_agent
        ag = aura_agent.Agent(self)
        return ag.run(text, gen)

    def _refine(self, text, audio, strip):
        _t = time.perf_counter()
        w = self.refiner.transcribe(audio)
        self._marks["stt2"] = int((time.perf_counter() - _t) * 1000)
        w = strip(w) if w else w
        if w and w.lower().strip(" .") != text.lower().strip(" ."):
            self.post(("log", "system", "(heard: %s)" % w))
            self._route = "whisper"
            return w
        return text

    # ------------------------------------------------------------ intents
    def _run_intents(self, intents, gen):
        replies, prev, quiet = [], None, True
        if aura_power.locked():                                      # the lock screen can't be typed into: do what works, hold the rest for unlock
            wait = [i for i in intents if i.kind in SCREEN_KINDS]
            if wait:
                self.locked_queue.extend(wait)
                intents = [i for i in intents if i.kind not in SCREEN_KINDS]
                self.say("The screen is locked, so I'll do that the moment you unlock." if not intents else "Some of that needs the screen. I'll finish it when you unlock.")
                if not intents:
                    return
        for it in intents:
            if gen != self._gen:
                return
            before = self.actions.snapshot_foreground() if it.kind in OPENISH else None
            if prev is not None and prev[0].kind in OPENISH and it.kind in KEYISH:
                self.actions.wait_new_window(prev[1])             # let the app we just launched take focus
            r = self.execute(it, gen)
            if r:
                replies.append(r)
                if r.startswith(("I couldn't", "I can't")) and it.kind not in ("again",):
                    break                                   # don't press keys / continue a chain after a failed step
                if it.kind not in QUIET_KINDS or r.startswith(("I couldn't", "Sorry", "I can't")):
                    quiet = False
            if it.kind not in ("again", "repeat_speech"):
                self.ctx.last_intent = it
            prev = (it, before)
        reply = " ".join(replies).strip()
        if reply:
            self.ctx.last_reply = reply
            if quiet and not cfg.CONFIRM_SPEECH:
                self.post(("log", "aura", reply))
                self.post(("status", "listening" if (self.listener and self.listener.awake) else "ready"))
            else:
                self.say(reply)

    def execute(self, it, gen=None):
        k = it.kind
        if k == "stop":
            self.stop_all()
            return ""
        if k == "sleep":
            if self.mode in ("lockin", "casual"):
                self.set_mode("wake")
            if self.listener:
                self.listener.sleep()
            return "Okay. Say Aura when you need me."
        if k == "keep_awake":
            on = bool(it.get("on"))
            aura_power.keep_awake(on)
            cfg.save_setting("keep_awake", on)
            return "Okay, I'll keep the laptop awake so I can work while it's locked." if on else "Okay, the laptop can sleep normally now."
        if k in ("deck", "site"):
            return self._create(k, it.get("text", ""), gen)
        if k == "voice_set":
            from aura_tts import VOICE_PRESETS
            name = it.get("name")
            order = ["meera", "mia", "ava", "emma", "aria", "jenny", "michelle", "sonia", "neerja", "natasha"]
            if name == "next":
                cur = cfg.TTS_VOICE.lower()
                idx = next((i for i, n in enumerate(order) if n in cur.replace("-", "")), -1)
                name = order[(idx + 1) % len(order)]
            vid = VOICE_PRESETS[name]
            if not self.speaker.change_voice(vid):
                return "I can only switch voices when the neural voice is active. It needs internet."
            cfg.TTS_VOICE = vid
            cfg.save_setting("voice2", vid)
            return "Okay! This is my %s voice. How do I sound?" % name.title()
        if k == "reload_plugins":
            n = aura_plugins.load_plugins(log=lambda s_: self.post(("log", "system", s_)))
            return "Reloaded. %d plugin phrases loaded." % n
        if k == "mode":
            self.set_mode(it.get("mode"))
            return {"lockin": "Lock-in mode on. I'm listening to everything you say.", "casual": "Casual mode. I'll only react when you're talking to me."}.get(it.get("mode"), "Wake word mode on. Say Aura first.")
        if k == "gestures":
            self.set_gestures(it.get("on"))
            return "Vision mode on." if it.get("on") else "Vision mode off."
        if k == "strict":
            if self.listener:
                self.listener.strict = bool(it.get("on"))
                self.listener.sleep() if it.get("on") else self.listener.keep_awake(cfg.FOLLOWUP_SECONDS)
            return "Okay, I'll only react when you say Aura." if it.get("on") else "Okay, back to normal listening."
        if k == "ui":
            self.post(("ui", it.get("action")))
            return "" if it.get("action") == "hide" else "Here I am."
        if k == "autostart":
            import startup
            (startup.install if it.get("on") else startup.remove)()
            return "I'll start with Windows." if it.get("on") else "I won't start with Windows anymore."
        if k == "quit_app":
            self.post(("quit",))
            return "Goodbye."
        if k == "repeat_speech":
            return self.ctx.last_reply or "I haven't said anything yet."
        if k == "again":
            li = self.ctx.last_intent
            return self.execute(li, gen) if li else "There's nothing to repeat."
        if k == "remember":
            ok = self.brain.mem.add(it.get("fact", ""))
            return "Got it, I'll remember that." if ok else "I already know that."
        if k == "recall":
            return self.brain.mem.summary()
        if k == "history":
            h = self.brain.mem.history_text(6)
            return ("Here's what I've made for you: %s." % h) if h else "We haven't made anything together yet. Ask me for a presentation or a website."
        if k == "open_last":
            w = self.brain.mem.last_work({"presentation": "deck", "ppt": "deck", "deck": "deck", "website": "site", "site": "site", "project": "code"}.get(it.get("what", ""), None))
            if not w or not os.path.exists(w["path"]):
                return "I can't find one to open."
            try:
                os.startfile(w["path"])
            except Exception:
                return "I found it but couldn't open it: " + w["path"]
            return "Opening %s." % w["title"]
        if k == "forget":
            n = self.brain.mem.forget(it.get("what", ""))
            return "Done, I've forgotten that." if n else "I don't have anything about that."
        if k == "forget_all":
            if time.time() < getattr(self, "forget_ok", 0):
                self.forget_ok = 0
                self.brain.mem.clear()
                return "Everything is wiped. I'm starting fresh."
            self.forget_ok = time.time() + 30
            return "That erases everything I know about you and your work history. Say forget everything again to confirm."
        if k in ("voice_enroll", "voice_forget", "voice_lock"):
            return getattr(self, "_" + k)(it)
        if k == "news_brief":
            return self._news_brief()
        if k in ("mail", "msg", "call", "send_pending", "discard", "add_contact", "sync_contacts", "set_create_model", "contacts_file", "ig", "mail_check", "mail_read", "mail_reply", "calendar", "apps_status", "tt_import", "tt_add", "tt_show", "tt_clear", "cal_connect", "file_clean", "file_organize", "file_confirm", "file_cancel", "file_skip", "file_undo", "file_empty", "file_report", "file_big", "file_find", "file_named", "mail_draft", "code_build", "code_edit", "focus", "focus_off", "proactive", "deadlines", "deadline_add", "deadline_done", "recap"):
            return getattr(self, "_" + k)(it)
        if k == "write":
            return self._write(it)
        if k == "vision":
            return self._vision(it.get("question"), gen, it.get("mode"))
        return self.actions.run(it, self.ctx)

    # ------------------------------------------------------------ voice profile
    def _voice_enroll(self, it):
        if not self.listener:
            return "Voice input isn't running."

        def go():
            if not ensure_spk_model(log=lambda m: self.post(("log", "system", m))):
                self.say("I couldn't download the voice model. Check your internet and try again.")
                return
            self.listener.start_enroll(14, lambda ok, msg: self.say(msg))
            self.say("Okay. Talk normally for about ten seconds. Tell me about your day.")
        threading.Thread(target=go, daemon=True).start()
        return ""

    def _voice_forget(self, it):
        if self.listener:
            self.listener.forget_print()
        return "Okay, I'll listen to everyone again."

    def _voice_lock(self, it):
        if self.listener:
            self.listener.lock_on = bool(it.get("on"))
        return "Voice lock on." if it.get("on") else "Voice lock off."

    # ------------------------------------------------------------ communication
    # ---- one-command sending: every send is armed with a short "say cancel" window, then done by herself
    def _arm(self, kind, who, preview, fn, delay=None):
        """preview: what she says first. fn: does the actual sending (runs on a thread). Returns the spoken line."""
        delay = float(os.getenv("AURA_SEND_DELAY", "5")) if delay is None else delay
        self._cancel_pending(quiet=True)

        def run():
            self.pending_send = None
            try:
                res = fn()
                self.say(res or "Sent to %s." % who.title())
            except Exception as e:
                print("SEND ERROR:", kind, repr(e))
                self.say("I couldn't send it. %s" % str(e)[:90])
        if delay <= 0:
            threading.Thread(target=run, daemon=True).start()
            return preview
        t = threading.Timer(delay, run)
        t.daemon = True
        self.pending_send = {"timer": t, "kind": kind, "who": who, "run": run}
        t.start()
        return "%s Sending in %d seconds. Say cancel to stop." % (preview, int(delay))

    def _cancel_pending(self, quiet=False):
        ps = getattr(self, "pending_send", None)
        if not ps:
            return False
        ps["timer"].cancel()
        self.pending_send = None
        if not quiet:
            self.say("Okay, cancelled. I didn't send it.")
        return True

    def _draft(self, system, user, tokens=260):
        self.post(("status", "writing"))
        msgs = [{"role": "system", "content": system}, {"role": "user", "content": user}]
        return "".join(e[1] for e in self.brain.stream(msgs, num_predict=tokens) if e[0] == "text").strip()

    def _email_system(self):
        return ("You write short, warm, polite, ready-to-send emails as %s. Output exactly: a first line 'SUBJECT: <subject>', a blank line, "
                "then the email body. No placeholders, no brackets, no markdown. Sign off with 'Regards,' and the name %s." % (comms.USER_NAME, comms.USER_NAME))

    def _mail(self, it):
        import aura_mail
        who = it.get("who", "")
        c = comms.find(who)
        if not c:
            return "I don't have %s in your contacts. Say open contacts to add them, or give me their email address." % who
        if not c["email"]:
            return "I don't have an email address for %s. Say open contacts to add it." % c["name"]
        topic = (it.get("topic") or "").strip()
        subject, body = "", ""
        if topic:
            text = self._draft(self._email_system(), "Write an email to %s. Request: %s" % (c["name"].title(), it.get("raw") or topic))
            subject, body = comms.parse_draft(text)
        if aura_mail.configured() and topic:
            nm = c["name"].title()
            return self._arm("mail", nm, "Email to %s about %s is ready." % (nm, subject[:60] or topic[:40]),
                             lambda: (aura_mail.send(c["email"], subject, body, comms.USER_NAME) or "Email sent to %s." % nm))
        self.actions._open_url(comms.gmail_url(c["email"], subject, body))
        self.pending = {"kind": "mail", "who": c["name"]}
        hint = "" if aura_mail.configured() else " To send mail by myself, add your Gmail address and an app password to the dot env file."
        return (("Draft to %s is ready. Say send to send it." % c["name"].title()) if topic else "Opened a blank email to %s." % c["name"].title()) + hint


    def _mail_draft(self, it):
        """Write one tailored internship email per company and save them all in one file. Nothing is sent: big companies have no
        public inbox for this, so the honest route is the careers portal / a recruiter's email you add yourself."""
        import aura_router
        cos = list(it.get("companies") or [])
        if it.get("many") or not cos:
            cos += [c for c in aura_router._DEFAULT_COS if c.lower() not in [x.lower() for x in cos]]
        cos = cos[:12]
        self.ctx.last_kind = "mail_draft"
        me = comms.USER_NAME
        who = ("%s: first-year B.Tech Electronics and Communication Engineering (ECE) student in India. Did a content-writing internship at InAmigos Foundation "
               "(animal welfare NGO, Project Jeev). Builds software projects: AURA (a voice AI desktop assistant in Python), MediNear (web app to find medicine "
               "availability at nearby pharmacies), PyOS (an operating-system simulator). Interests: electronics, web development, AI, writing." % me)
        system = ("You write a short, honest, polite internship-enquiry email (110 to 150 words) from a first-year engineering student to a company. "
                  "Use ONLY the facts given about the student; do not invent skills, grades or experience. Mention one concrete, believable reason this company "
                  "interests him, ask about first-year / summer internship or student programs and how to apply, offer to share a resume. "
                  "Output exactly: a first line 'SUBJECT: <subject>', a blank line, then the body. No placeholders, no brackets, no markdown. "
                  "Sign off with 'Regards,' then the name %s." % me)
        self.post(("log", "system", "Writing %d emails..." % len(cos)))
        blocks = []
        for c in cos:
            try:
                text = self._draft(system, "Student facts: %s\nCompany: %s" % (who, c), tokens=300)
                subj, body = comms.parse_draft(text)
            except Exception:
                continue
            if body:
                blocks.append((c, subj, body))
        if not blocks:
            return "I couldn't write them right now. Check your internet and try again."
        import datetime as _dt
        path = cfg.DATA / ("internship_emails_%s.txt" % _dt.date.today().strftime("%Y%m%d"))
        with open(path, "w", encoding="utf-8") as f:
            for c, subj, body in blocks:
                f.write("=" * 60 + "\nTO: %s (add the recruiter / careers email)\nSUBJECT: %s\n\n%s\n\n" % (c, subj, body))
        out = ["Wrote **%d internship emails**: %s." % (len(blocks), ", ".join(b[0] for b in blocks)), ""]
        for c, subj, body in blocks[:3]:
            out += ["**%s**" % c, "Subject: " + subj, body, ""]
        if len(blocks) > 3:
            out.append("The other %d are in the file." % (len(blocks) - 3))
        out += ["", "Saved to: " + str(path),
                "I haven't sent any: big companies don't take internship mails at one public address. Apply on their careers pages (Google STEP, Microsoft Explore, "
                "Amazon, Intel and others have student programs) and send these to a recruiter's email. Say **email <name>** after adding the address with add contact, and I'll send it."]
        self._say_hint = "Done. I wrote %d internship emails and saved them in one file. I haven't sent any, because I need each recruiter's address." % len(blocks)
        return "\n".join(out)

    def _mail_check(self, it):
        import aura_mail
        if not aura_mail.configured():
            return "I can't read your mail yet. Add GMAIL_ADDRESS and GMAIL_APP_PASSWORD to the dot env file. The README shows how."
        try:
            n, rows = aura_mail.unread(5)
        except Exception as e:
            return "I couldn't reach your inbox. %s" % str(e)[:80]
        if not n:
            return "Your inbox is clear. No new mail."
        for r in rows:
            self.post(("log", "system", "%s - %s" % (r["from"], r["subject"])))
        top = "; ".join("%s about %s" % (r["from"].split("<")[0].strip(), r["subject"][:50]) for r in rows[:3])
        return "You have %d unread. Latest: %s." % (n, top)

    def _mail_read(self, it):
        import aura_mail
        if not aura_mail.configured():
            return "Add GMAIL_ADDRESS and GMAIL_APP_PASSWORD to the dot env file and I can read your mail."
        who = it.get("who", "")
        c = comms.find(who)
        try:
            m = aura_mail.latest_from((c or {}).get("email") or who)
        except Exception as e:
            return "I couldn't reach your inbox. %s" % str(e)[:80]
        if not m:
            return "I couldn't find any mail from %s." % who
        self.last_mail = m
        gist = self._draft("You summarise an email for someone listening. Two or three short spoken sentences: who it's from, what they want, and any action or deadline. No markdown.",
                           "From: %s\nSubject: %s\n\n%s" % (m["from"], m["subject"], m["body"]), 200)
        return gist or "Mail from %s: %s." % (m["from"], m["subject"])

    def _mail_reply(self, it):
        import aura_mail
        if not aura_mail.configured():
            return "Add GMAIL_ADDRESS and GMAIL_APP_PASSWORD to the dot env file and I can reply to mail."
        who = it.get("who", "")
        c = comms.find(who)
        try:
            m = aura_mail.latest_from((c or {}).get("email") or who)
        except Exception as e:
            return "I couldn't reach your inbox. %s" % str(e)[:80]
        if not m:
            return "I couldn't find any mail from %s to reply to." % who
        intent = it.get("text") or "Reply politely and sensibly to what they asked."
        text = self._draft(self._email_system(), "Write a reply to this email from %s.\nSubject: %s\nTheir message: %s\n\nMy reply should: %s" % (m["from"], m["subject"], m["body"][:1200], intent))
        _, body = comms.parse_draft(text)
        subj = m["subject"] if m["subject"].lower().startswith("re:") else "Re: " + m["subject"]
        nm = m["from"].split("<")[0].strip().title() or who.title()
        return self._arm("mail", nm, "Reply to %s is ready." % nm,
                         lambda: (aura_mail.send(m["email"], subj, body, comms.USER_NAME, reply_to_msg=m["msg"]) or "Reply sent to %s." % nm))

    def _wait_window(self, name, secs):
        t0 = time.time()
        while time.time() - t0 < secs:
            w = self.actions._find_windows(name)
            if w:
                return w[0]["hwnd"]
            time.sleep(0.5)
        return None

    def _msg(self, it):
        who, text = it.get("who", ""), (it.get("text") or "").strip()
        if not who:
            who, text = comms.split_name_text(text)
        names = [x.strip() for x in re.split(r"\s*(?:,|&|\band\b)\s*", who) if x.strip()] if who else []
        found, missing = [], []
        for n_ in names or [who]:
            c = comms.find(n_, strict=True) if " " in n_ else comms.find(n_)
            if not (c and c["phone"]) and " " in n_:                      # "riya sam" (commas get dropped by speech): try each word
                parts = [comms.find(w) for w in n_.split()]
                if all(p_ and p_["phone"] for p_ in parts):
                    found.extend(parts)
                    continue
                c = comms.find(n_)
            (found if c and c["phone"] else missing).append(c if c and c["phone"] else n_)
        if not found:
            m_ = ", ".join(missing) or "that person"
            return "I don't have %s in my contacts. Say sync contacts to import your phone contacts, or add contact %s phone, then the number." % (m_, (missing or ["name"])[0])
        text = text[:1].upper() + text[1:]
        nm = " and ".join(c["name"].title() for c in found)
        skip = (" I couldn't find %s, so I'm skipping them." % " and ".join(missing)) if missing else ""
        if os.getenv("AURA_AUTO_SEND", "1") != "1":
            c = found[0]
            self._launch(comms.whatsapp_url(c["phone"], text))
            self.pending = {"kind": "msg", "who": c["name"]}
            return "WhatsApp to %s is ready. Say send to send it." % c["name"].title()

        def go():
            for i, c in enumerate(found):
                self._launch(comms.whatsapp_url(c["phone"], text))
                if not self._wait_window("whatsapp", 12):
                    raise RuntimeError("WhatsApp didn't open for %s." % c["name"].title())
                time.sleep(2.2)
                self.actions.pg.press("enter")
                if i < len(found) - 1:
                    time.sleep(2.5)
            return "Sent to %s on WhatsApp." % nm
        return self._arm("msg", nm, "WhatsApp to %s: %s.%s" % (nm, text[:80], skip), go)

    def _ig(self, it):
        who, text = it.get("who", ""), (it.get("text") or "").strip()
        handle = comms.ig_handle(who)
        if not handle:
            return "I don't have an Instagram handle for %s. Say: add %s instagram, then the handle." % (who, who)
        text = text[:1].upper() + text[1:]

        def go():
            self._launch(comms.ig_url(handle))
            hwnd = self._wait_window("instagram", 18)
            if not hwnd:
                raise RuntimeError("Instagram didn't open. Make sure you're logged in on your browser.")
            time.sleep(3.2)
            try:
                self.vision.uia_focus("Message", hwnd)
            except Exception:
                pass
            time.sleep(0.4)
            import pyperclip
            pyperclip.copy(text)
            pg = self.actions.pg
            pg.hotkey("ctrl", "v")
            time.sleep(0.6)
            pg.press("enter")
            return "Sent your Instagram message to %s." % who.title()
        return self._arm("ig", who, "Instagram message to %s: %s." % (who.title(), text[:80]), go)

    def _news_brief(self):
        import aura_news
        top = aura_news.brief(5)
        if not top:
            return "I couldn't reach the news right now."
        for i in top:
            self.post(("log", "system", "%s: %s" % (i["source"] or "News", i["title"])))
        return "Here's what's happening. " + " ".join(i["title"].rstrip(".") + "." for i in top[:4])

    def _call(self, it):
        who = it.get("who", "")
        c = comms.find(who)
        if not c or not c["phone"]:
            return "I don't have a phone number for %s. Say open contacts to add it." % (who or "that person")
        video = bool(it.get("video"))
        use_wa = os.getenv("AURA_CALL_METHOD", "whatsapp") == "whatsapp"
        threading.Thread(target=self._place_call, args=(c, video, use_wa), daemon=True).start()
        return "%s %s%s." % ("Video calling" if video else "Calling", c["name"].title(), " on WhatsApp" if use_wa else "")

    def _place_call(self, c, video, use_wa):
        """WhatsApp desktop: open the chat, then press its Voice/Video call button (UI Automation).
        Falls back to the Windows dialer (Phone Link) if WhatsApp isn't installed or the button isn't found."""
        try:
            if use_wa:
                self._launch(comms.whatsapp_url(c["phone"], ""))
                hwnd, t0 = None, time.time()
                while time.time() - t0 < 9 and not hwnd:
                    time.sleep(0.5)
                    w = self.actions._find_windows("whatsapp")
                    hwnd = w[0]["hwnd"] if w else None
                if hwnd:
                    time.sleep(2.0)                                     # let the chat load
                    names = ("video call", "video") if video else ("voice call", "audio call", "call")
                    for n in names:
                        if self.vision.uia_click(n, hwnd):
                            return
                self.say("I opened the chat, but couldn't press the call button. Tap it yourself, or set the dialer method.")
                return
            self._launch("tel:" + c["phone"])
        except Exception as e:
            print("CALL ERROR:", repr(e))
            self.say("I couldn't place the call.")

    def _press_send(self, kind):
        pg = self.actions.pg
        pg.hotkey("ctrl", "enter") if kind == "mail" else pg.press("enter")
        self.pending = None

    def _send_pending(self, it):
        ps = getattr(self, "pending_send", None)
        if ps:
            ps["timer"].cancel()
            threading.Thread(target=ps["run"], daemon=True).start()
            return "Sending now."
        if not self.pending:
            return "There's nothing waiting to be sent."
        kind, who = self.pending["kind"], self.pending["who"]
        self._press_send(kind)
        return "Sent to %s." % who.title()

    def _discard(self, it):
        self.pending = None
        return "Draft discarded."

    def _add_contact(self, it):
        comms.add(it.get("name", ""), it.get("phone", ""), it.get("email", ""), it.get("instagram", ""))
        return "Saved %s." % it.get("name", "").title()

    def _set_create_model(self, it):
        import aura_models
        nm = (it.get("name") or "").strip()
        if not nm:
            cur = aura_models.spec()
            return ("I'm using %s for presentations and websites." % cur) if cur else "I'm using my built-in brain for presentations and websites."
        sp = aura_models.set_spec(nm)
        if not sp:
            return "Okay, back to my built-in brain for presentations and websites."
        if aura_models.ready(sp):
            return "Done. I'll use %s for presentations and websites." % sp.split(":")[0].title()
        var = aura_models.KEYVAR.get(sp.split(":")[0], "an API key")
        return "Saved, but I need %s in your .env file first. Until then I'll use my built-in brain." % var

    def _tt_import(self, it):
        import aura_timetable as tt
        text = it.get("text") or ""
        if not text and it.get("screen"):
            if not self.vision.ocr_ok():
                return "I can't read the screen right now. Copy the timetable text and say import timetable from clipboard."
            self.post(("log", "system", "(reading the timetable off your screen)"))
            import aura_screen
            with self.vision._clear_own():                                   # hide AURA's own window so it isn't in the picture
                img = aura_screen.grab(max_side=2200)
            vis = tt.from_image(aura_screen.to_b64(img, 88), log=lambda m: self.post(("log", "system", "(" + m[:150] + ")")))
            if vis:
                cl = tt.add(vis, replace=True)
                days = len({c["day"] for c in cl})
                self._say_hint = "Saved. I got %d classes across %d day%s. Please check them on your screen, and tell me if anything is wrong." % (len(cl), days, "" if days == 1 else "s")
                return "Saved **%d classes** across %d day%s from your screen. Check them:\n\n%s" % (len(cl), days, "" if days == 1 else "s", tt.week_text())
            with self.vision._clear_own():
                lines = self.vision.ocr_lines(max_side=1800)
            text = self.vision.screen_text(6000, lines)
        text = text or tt.clipboard()
        items = tt.parse_text(text) if text else []
        if len(items) < 2 and text and len(text) > 30:                  # messy OCR / table copy: let the model tidy it into lines the parser knows
            try:
                msgs = [{"role": "system", "content": "Rewrite this messy timetable text (copied or read from a screenshot) as plain lines, one line per day, exactly like: "
                         "'Monday: Physics 9:00-10:00, Maths 10:00-11:00'. Use only classes that are in the text; never invent any. Use 24-hour or am/pm times. Output only the lines."},
                        {"role": "user", "content": text[:5000]}]
                tidy = "".join(ev[1] for ev in self.brain.stream(msgs, num_predict=700, cloud_model=cfg.CLOUD_MODEL) if ev[0] == "text")
                items = tt.parse_text(tidy) or items
            except Exception as ex:
                print("timetable tidy failed:", repr(ex)[:80])
        if not items:
            return ("I couldn't find classes in that. Try: timetable: monday physics 9-10, maths 10-11; tuesday programming 9-11. "
                    "Or copy your timetable text and say import timetable from clipboard.")
        cl = tt.add(items, replace=True)
        days = len({c["day"] for c in cl})
        self._say_hint = "Saved. I got %d classes across %d day%s. Please check them on your screen, and tell me if anything is wrong." % (len(cl), days, "" if days == 1 else "s")
        return "Saved **%d classes** across %d day%s. I'll warn you %d minutes before each one. Check them:\n\n%s" % (len(cl), days, "" if days == 1 else "s", self.alert_min, tt.week_text())

    def _tt_add(self, it):
        import aura_timetable as tt
        items = tt.parse_text(it.get("text", ""))
        if not items:
            return "I didn't catch the day and time. Say it like: add physics on monday from 9 to 10."
        tt.add(items)
        x = items[0]
        return "Added %s on %s, %s to %s." % (x["title"], ", ".join(tt.DAYS[i["day"]].title() for i in items), tt._12(x["start"]), tt._12(x["end"]))

    def _tt_show(self, it):
        import aura_timetable as tt
        import aura_calendar
        self._say_hint = "Here's your week. " + aura_calendar.spoken("today", tt.events()) if tt.load() else None
        return tt.week_text()


    # ------------------------------------------------------------ files (always two steps: plan, then yes)
    def _file_plan_set(self, plan):
        self.ctx.file_plan = plan
        self._fplan_t = time.time()

    def _file_plan_get(self):
        p = getattr(self.ctx, "file_plan", None)
        if p is not None and time.time() - getattr(self, "_fplan_t", 0) > 600:
            self.ctx.file_plan = None
            return None
        return p

    def _file_show(self, plan):
        import aura_files as F
        text, spoken = F.summarize(plan)
        if plan["items"]:
            self._file_plan_set(plan)
            self._say_hint = spoken
        else:
            self.ctx.file_plan = None
            self._say_hint = spoken
        return text

    def _file_clean(self, it):
        import aura_files as F
        self.post(("log", "system", "Scanning your files... (nothing is changed yet)"))
        plan = F.build_plan(it.get("scope") or "everything", it.get("what") or "default")
        if not plan["roots"]:
            return "I couldn't find those folders."
        return self._file_show(plan)

    def _file_organize(self, it):
        import aura_files as F
        plan = F.build_organize(it.get("scope") or "downloads")
        return self._file_show(plan)

    def _file_named(self, it):
        import aura_files as F
        plan = F.build_named(it.get("name"))
        if not plan["items"]:
            self._say_hint = "I couldn't find that file in your folders."
            return "I couldn't find **%s** in your Downloads, Desktop, Pictures, Videos or Documents." % it.get("name")
        return self._file_show(plan)

    def _file_skip(self, it):
        plan = self._file_plan_get()
        if plan is None:
            return "There's nothing waiting."
        import aura_files as F
        key = it.get("what", "").rstrip("s")
        m = {"duplicate": "duplicate", "screenshot": "screenshot", "installer": "installer", "junk": "junk", "blurry": "blurry",
             "recording": "recording", "video": "bigvideo", "photo": "blurry"}
        cat = m.get(key)
        plan["items"] = [i for i in plan["items"] if i["cat"] != cat]
        plan["bytes"] = sum(i["size"] for i in plan["items"])
        return self._file_show(plan)

    def _file_cancel(self, it):
        self.ctx.file_plan = None
        self._say_hint = "Okay, I won't touch anything."
        return "Cancelled. Nothing was changed."

    def _file_confirm(self, it):
        import aura_files as F
        plan = self._file_plan_get()
        if plan is None:
            return "There's nothing waiting for a yes."
        self.ctx.file_plan = None
        res = F.apply(plan)
        if plan["kind"] == "organize":
            msg = "Sorted **%d files** into folders. Say undo to put them back." % res["done"]
            self._say_hint = "Done. I sorted %d files. Say undo if you change your mind." % res["done"]
        else:
            msg = "Moved **%d files (%s)** to your AURA trash. Say **undo** to put them back, or **empty AURA trash** to free the space for good." % (res["done"], F.human(res["bytes"]))
            self._say_hint = "Done. I moved %d files, about %s, to the AURA trash. Say undo to bring them back." % (res["done"], F.human(res["bytes"]))
        if res["skipped"]:
            msg += "\n\nSkipped %d: %s" % (len(res["skipped"]), "; ".join("%s (%s)" % x for x in res["skipped"][:6]))
        if res["done"] == 0:
            self._say_hint = "I didn't move anything. The files had changed or were in use."
        return msg

    def _file_undo(self, it):
        import aura_files as F
        r = F.undo_last()
        if not r:
            self._say_hint = "There's nothing to undo."
            return "There's nothing to undo."
        msg = "Restored **%d of %d files** to where they were." % (r["restored"], r["count"])
        if r["missing"]:
            msg += " %d couldn't be restored (already gone from the trash)." % r["missing"]
        self._say_hint = "Done. I put %d files back." % r["restored"]
        return msg

    def _file_empty(self, it):
        import aura_files as F
        n, size = F.trash_size()
        if n == 0:
            self._say_hint = "The AURA trash is already empty."
            return "The AURA trash is already empty."
        if time.time() < getattr(self, "trash_ok", 0):
            self.trash_ok = 0
            r = F.empty_trash()
            self._say_hint = "Done. I freed %s." % F.human(r["bytes"])
            return "Emptied the AURA trash: **%d files, %s** freed. This can't be undone." % (r["deleted"], F.human(r["bytes"]))
        self.trash_ok = time.time() + 30
        self._say_hint = "The AURA trash has %d files, %s. This can't be undone. Say empty AURA trash again to confirm." % (n, F.human(size))
        return "The AURA trash holds **%d files (%s)**. Emptying it is permanent. Say **empty AURA trash** again to confirm." % (n, F.human(size))

    def _file_report(self, it):
        import aura_files as F
        rows, (tn, ts) = F.space_report()
        lines = ["**Your storage**"]
        big = []
        for name, total, cnt, top in rows:
            lines.append("- %s: %s in %d files%s" % (name, F.human(total), cnt, " (mostly %s)" % ", ".join(k + "s" for k, _ in top) if top else ""))
            big.append((total, name))
        if tn:
            lines.append("- AURA trash: %s in %d files" % (F.human(ts), tn))
        big.sort(reverse=True)
        self._say_hint = ("%s is the biggest, at %s. Say clean my %s and I'll look for things to remove." % (big[0][1], F.human(big[0][0]), big[0][1].lower())) if big else "I couldn't find your folders."
        return "\n".join(lines)

    def _file_big(self, it):
        import aura_files as F
        rows = F.biggest(it.get("scope") or "everything", it.get("kinds"))
        if not rows:
            self._say_hint = "I didn't find any."
            return "No files found."
        self._say_hint = "The biggest is %s, at %s. The rest are on your screen." % (os.path.basename(rows[0][1]), F.human(rows[0][0]))
        return "**Biggest files**\n" + "\n".join("- %s (%s)" % (p, F.human(s)) for s, p in rows)

    def _file_find(self, it):
        import aura_files as F
        hits = F.find(it.get("name", ""))
        if not hits:
            self._say_hint = "I couldn't find that file."
            return "I couldn't find a file called **%s**." % it.get("name")
        self._say_hint = "I found %d. The newest is %s. The paths are on your screen." % (len(hits), os.path.basename(hits[0][1]))
        return "**Found**\n" + "\n".join("- %s (%s)" % (p, F.human(s)) for _t, p, s in hits)

    # ------------------------------------------------------------ cortex: understand first, then act
    _REFLEX = {"stop", "sleep", "volume", "media", "hotkey", "scroll", "winstate", "screenshot", "lock", "battery", "time", "date", "system", "timer",
               "file_confirm", "file_skip", "file_cancel", "file_undo", "file_empty", "focus_off", "gestures"}
    _TASKISH = re.compile(r"\b(?:open|launch|close|quit|play|pause|search|google|find|look|show|tell|ask|send|text|message|mail|email|call|dial|remind|reminder|timer|"
                          r"alarm|schedule|plan|set|turn|take|make|create|build|write|code|script|program|app|bot|game|clean|organi[sz]e|delete|remove|move|copy|rename|"
                          r"download|install|update|save|note|remember|forget|import|export|sync|summari[sz]e|explain|solve|translate|check|read|type|click|scroll|"
                          r"switch|go|start|stop|add|change|fix|edit|continue|resume|present|slides?|deck|website|page|timetable|calendar|class|deadline|exam|"
                          r"weather|news|battery|volume|screen|this|that|these|it|please|help|need|want|can|could|would|get|give|do|let|use|try|prepare|draft|compose|"
                          r"research|compare|analy[sz]e|calculate|convert|record|capture|list|sort|tidy|arrange|fetch|bring|pull|put|run|execute|share|post|upload|print|"
                          r"files?|folders?|photos?|videos?|music|song|email|mails?|shut|restart|reboot|power|lock|sleep|shutdown)\b", re.I)

    def _cortex_applies(self, text, intents):
        try:
            if not (aura_cortex.ENABLED and cfg.CLOUD_KEY and self.brain.cloud_on()) or self.ctx.file_plan:
                return False
            if len(text.split()) < 3:
                return False
            if intents:
                kinds = {i.kind for i in intents}
                return not (kinds <= self._REFLEX and len(text.split()) <= 6)
            return bool(self._TASKISH.search(text) or aura_understand_task(text))
        except Exception:
            return False

    def _cortex_run(self, text, intents, gen):
        """True when the cortex fully handled the turn. False = fall back to the old pipeline unchanged."""
        dec = aura_cortex.think(text, self.brain.history, self.brain.mem.prompt_context(text))
        if dec is None or gen != self._gen:
            return False
        self.post(("log", "system", "(understood: %s -> %s)" % (dec.understanding[:90], dec.action)))
        say_text = dec.text if 3 <= len(dec.text) <= 400 else text
        if dec.action == "chat":
            self._route = "cortex-chat"
            self._ask_llm(say_text, gen, tools=False)
            return True
        if dec.action == "ask":
            self._route = "cortex-ask"
            self.ctx.last_reply = dec.question
            self.brain.history += [{"role": "user", "content": text[:400]}, {"role": "assistant", "content": dec.question[:300]}]
            self.brain.history = self.brain.history[-12:]
            self.say(dec.question)
            return True
        if dec.action == "agent":
            self._route = "cortex-agent"
            final = self._run_agent(say_text, gen)
            if final and gen == self._gen:
                self.ctx.last_reply = final
                self.say(final)
            return True
        # do: every command must parse through the deterministic router, or nothing runs
        if not aura_cortex.commands_safe(dec.commands, text):
            self.post(("log", "system", "(blocked a risky command the model suggested)"))
            return False
        planned = []
        for c in dec.commands:
            got = route(c, self.ctx)
            if not got:
                self.post(("log", "system", "(couldn't turn %r into an action; using the normal path)" % c[:60]))
                return False
            planned += got
        self._route = "cortex-do"
        self._run_intents(planned, gen)
        try:
            self.brain.history += [{"role": "user", "content": text[:400]}, {"role": "assistant", "content": (self.ctx.last_reply or "Done.")[:300]}]
            self.brain.history = self.brain.history[-12:]
        except Exception:
            pass
        return True

    # ------------------------------------------------------------ v5: proactive, deadlines, coding projects
    def proactive_say(self, text, offer=None):
        """Called by aura_proactive. Goes through say() so Hindi mode, the card and the log all work like any reply."""
        self.ctx.source = "voice"
        self.ctx.last_reply = text
        self._offer = (offer, time.time() + 120) if offer else None
        self.say(text)

    def _focus(self, it):
        m = int(it.get("minutes", 60))
        if self.pro:
            self.pro.focus(m)
        label = ("%d hour%s" % (m // 60, "" if m // 60 == 1 else "s")) if m % 60 == 0 and m >= 60 else "%d minutes" % m
        return "Focus mode on for %s. I won't say anything on my own. Say end focus mode whenever." % label

    def _focus_off(self, it):
        if self.pro and self.pro.focus_until > time.time():
            self.pro.focus_off()
            return "Focus mode is off. Welcome back!"
        return "Welcome back!"

    def _proactive(self, it):
        on = bool(it.get("on"))
        if self.pro:
            self.pro.set_enabled(on)
        else:
            cfg.save_setting("proactive", on)
        return "Okay, I'll speak up when something matters: deadlines, long sessions, low battery." if on else "Okay, I'll only talk when you talk to me."

    def _deadlines(self, it):
        mem = self.brain.mem
        up = mem.upcoming(60)
        if not up:
            return "You have nothing coming up that I know of. Tell me things like: I have my physics exam on 5th January, and I'll remember."
        import aura_dates
        today = __import__("datetime").date.today()
        rows = ["- **%s**: %s" % (x["title"], aura_dates.nice(__import__("datetime").date.fromisoformat(x["due"]), today)) for _, x in up[:10]]
        n, x = up[0]
        self._say_hint = "%s. Next up is %s, %s." % ("You have %d things coming up" % len(up) if len(up) > 1 else "You have one thing coming up", x["title"], aura_dates.nice(__import__("datetime").date.fromisoformat(x["due"]), today))
        return "Coming up:\n\n" + "\n".join(rows)

    def _deadline_add(self, it):
        import aura_dates
        text = it.get("text", "")
        r = aura_dates.parse_date(text, lookback=0)
        if not r:
            return "I couldn't read the date. Try: add deadline physics lab on 3 January."
        d, (a, b) = r
        title = re.sub(r"\s{2,}", " ", (text[:a] + text[b:])).strip(" ,.;-")
        title = re.sub(r"\b(?:on|by|due|for|is|before)\s*$", "", title, flags=re.I).strip(" ,.;-")
        title = re.sub(r"^(?:for|of|that|is)\s+", "", title, flags=re.I)
        if len(title) < 3:
            return "What is it for? Say it again with a name, like: add deadline physics lab on 3 January."
        x = self.brain.mem.add_deadline(title[:1].upper() + title[1:], d.isoformat())
        return "Saved: %s %s." % (x["title"], aura_dates.nice(d)) if x else "I couldn't save that."

    def _deadline_done(self, it):
        x = self.brain.mem.mark_done(it.get("what", ""))
        if x:
            return "Nice, I've marked %s as done." % x["title"]
        raw = it.get("raw", "")
        if raw and re.match(r"\s*i", raw, re.I):               # "I finished my homework" is just chat if it isn't a deadline
            self._ask_llm(raw, self._gen)
            return ""
        return "I don't have a deadline like that."

    def _recap(self, it):
        mem = self.brain.mem
        ep = mem.episodes_text(3)
        if not ep:
            h = mem.history_text(5)
            return ("Here's what we've made: %s." % h) if h else "We haven't done anything together yet. Ask me to build something!"
        self._say_hint = "Here's what we've been up to: " + ep[:220]
        return "Here's what we've been up to:\n\n" + "\n".join("- " + p for p in ep.split("; "))

    def _code_project_pick(self, name):
        import aura_coder
        if name:
            return aura_coder.find_project(name)
        w = self.brain.mem.last_work("code")
        if w and os.path.isdir(w["path"]):
            return __import__("pathlib").Path(w["path"])
        return aura_coder.find_project(None)

    def _code_build(self, it):
        import aura_coder
        if self._code_busy:
            return "I'm still working on the last one. Say stop to cancel it."
        if not cfg.CLOUD_KEY:
            return "I need the cloud key in your .env to write code properly. Add GROQ_API_KEY, then ask me again."
        req = it.get("request", "")
        self._code_busy = True
        self._code_cancel.clear()
        threading.Thread(target=self._code_job, args=("build", req, None), daemon=True).start()
        self._say_hint = "On it. This takes about a minute, I'll tell you when it's done."
        return "Okay, building that now. I'll write it, check it, and run it if it's safe."

    def _code_edit(self, it):
        import aura_coder
        req = (it.get("request") or "").strip()
        proj = self._code_project_pick(it.get("name", ""))
        if not proj:
            return "I couldn't find that project. Ask me to build something first." if not it.get("name") else "I couldn't find a project called %s." % it.get("name")
        if not req:
            used = aura_coder.open_project(proj)
            self.ctx.last_code_t = time.time()
            return ("Opened %s in %s. Tell me what to change." % (proj.name, used)) if used else "Your project is in %s. Tell me what to change." % proj
        if self._code_busy:
            return "I'm still working on the last one. Say stop to cancel it."
        if not cfg.CLOUD_KEY:
            return "I need the cloud key in your .env to edit code properly."
        self._code_busy = True
        self._code_cancel.clear()
        threading.Thread(target=self._code_job, args=("edit", req, proj), daemon=True).start()
        self._say_hint = "Okay, changing %s. Back in a moment." % proj.name
        return "Okay, changing %s. I keep a backup of the old files." % proj.name

    def _code_job(self, mode, req, proj):
        import aura_coder
        try:
            coder = aura_coder.Coder(say=lambda m: self.post(("log", "system", "(" + m + ")")), alive=lambda: not self._code_cancel.is_set())
            res = coder.build(req) if mode == "build" else coder.modify(proj, req)
            d = res["dir"]
            self.ctx.last_code_t = time.time()
            if mode == "build":
                self.brain.mem.add_work("code", res["name"], d, req)
            else:
                self.brain.mem.touch_work(d, "Changed %s: %s" % (res["name"], req[:70]))
            how = ""
            if res.get("entry", "") and res["entry"].endswith(".py"):
                how = "\n\nRun it: `python %s` inside that folder." % res["entry"]
            elif res.get("entry"):
                how = "\n\nOpen `%s` in your browser." % res["entry"]
            files = res.get("changed") or res.get("files") or []
            body = "**%s** is in `%s`\n\n- Files: %s\n- Checked: %s%s%s" % (
                res["name"], d, ", ".join(files), res["status"], ("\n- Output: `%s`" % res["output"].replace("`", "'")[:160]) if res.get("output") else "", how)
            line = aura_coder.summary_line(res)
            if mode == "edit":
                line = ("Done. I changed %s." % ", ".join(res.get("changed") or ["the project"]) if res["ok"] else line)
            if res["ok"]:
                self._offer = ("continue my last project", time.time() + 120)
                line += " Want me to open it?"
            self._say_hint = line
            self.ctx.last_reply = body
            self.say(body)
        except aura_coder.CoderError as e:
            self.say(str(e) if str(e) != "Stopped." else "Okay, stopped.")
        except Exception as e:
            print("code job error:", repr(e)[:200])
            self.say("Sorry, that build hit a problem and I stopped. Nothing of yours was changed.")
        finally:
            self._code_busy = False

    def _tt_clear(self, it):
        import aura_timetable as tt
        tt.clear()
        return "Your timetable is cleared."

    def _cal_connect(self, it):
        import aura_calendar
        import aura_timetable as tt
        url = it.get("url") or tt.clipboard()
        ok, msg = aura_calendar.connect(url)
        return msg

    def _class_alerts(self):
        import aura_calendar
        import datetime as dtm
        told = set()
        while True:
            time.sleep(20)
            try:
                if not cfg.load_settings().get("class_alerts", True) or not self.alert_min:
                    continue
                now = dtm.datetime.now().astimezone()
                evs = aura_calendar.all_events()
                for ev in aura_calendar.between(evs, now, now + dtm.timedelta(minutes=self.alert_min, seconds=30)):
                    if ev["all_day"]:
                        continue
                    key = (ev["title"], ev["start"].isoformat())
                    if key in told:
                        continue
                    told.add(key)
                    mins = max(1, int(round((ev["start"] - now).total_seconds() / 60)))
                    msg = "Heads up: %s starts in %d minute%s%s." % (ev["title"], mins, "" if mins == 1 else "s", (" in " + ev["where"]) if ev.get("where") else "")
                    self.ctx.source = "voice"
                    self.say(msg)
            except Exception as ex:
                print("alerts:", repr(ex)[:80])

    def _briefing(self):
        import aura_calendar
        import aura_timetable as tt
        if not (aura_calendar.configured() or tt.load()):
            return
        today = time.strftime("%Y-%m-%d")
        if cfg.load_settings().get("brief_day") == today or time.localtime().tm_hour < 5:
            return
        cfg.save_setting("brief_day", today)
        time.sleep(4)
        text = aura_calendar.agenda("today")
        self.ctx.source = "voice"
        self.post(("log", "aura", text))
        self._speak(text.split("\n")[0])

    def _calendar(self, it):
        import aura_calendar
        w = it.get("when", "today")
        self._say_hint = aura_calendar.spoken(w)
        return aura_calendar.agenda(w)

    def _apps_status(self, it):
        import aura_calendar
        rows = aura_calendar.apps()
        on = [n for n, o, _ in rows if o]
        off = [n for n, o, _ in rows if not o]
        self._say_hint = ("%s %s connected." % (", ".join(on[:-1]) + (" and " if len(on) > 1 else "") + on[-1], "are" if len(on) > 1 else "is") if on else "Nothing is connected yet.") \
            + ((" Still missing: %s." % ", ".join(off[:3])) if off else "")
        return aura_calendar.apps_text()

    def _sync_contacts(self, it):
        f, n = comms.sync()
        total = len([k for k in comms._load() if not k.startswith("_")])
        if f:
            return "Done. I imported %d contacts, so I now know %d people." % (n, total)
        if total > 1:
            return "I have %d contacts and nothing new to import. Export again from Google Contacts and say sync contacts." % total
        return ("I couldn't find a contacts export. Open contacts.google.com, choose Export, pick vCard or Google CSV, "
                "save it in Downloads, then say sync contacts.")

    def _contacts_file(self, it):
        comms.ensure_file()
        self._launch(str(comms.PATH))
        return "Opening your contacts."

    @staticmethod
    def _launch(target):
        if hasattr(os, "startfile"):
            os.startfile(target)
        else:
            import webbrowser
            webbrowser.open(target)

    def _write(self, it):
        import aura_writer as writer
        self.post(("status", "writing"))
        if it.get("mode") == "literal":
            writer.write_text(it.get("payload", ""), cfg.OWN_TITLE)
        else:
            msgs = [{"role": "system", "content": "Write exactly what is asked, ready to paste. No preface, no markdown."},
                    {"role": "user", "content": "Write " + it.get("payload", "")}]
            writer.write_stream((e[1] for e in self.brain.stream(msgs, num_predict=500) if e[0] == "text"), cfg.OWN_TITLE)
        return "Written."

    def _vision(self, question, gen, mode=None):
        self.post(("log", "system", "(reading your screen)"))
        if mode == "read":                                          # "read my screen": speak the text itself, no LLM
            try:
                text = self.vision.read_aloud_text(question)
            except Exception as e:
                print("READ ERROR:", repr(e))
                self.post(("log", "system", "Screen reading failed: %r" % (e,)))
                text = ""
            if text:
                self.post(("log", "aura", text))
                self.ctx.last_reply = text
                chunker = SentenceChunker()
                for sent in chunker.feed(text + " ") + chunker.flush():
                    self._speak(sent)
                return ""
            return "I couldn't read any text on the screen. Run doctor dot py to test screen reading."
        self.post(("stream_start",))
        chunker, shown, speakable, said = SentenceChunker(), [], _Speakable(), 0
        rich = mode == "answer"
        try:
            for ev in self.vision.describe_stream(question, rich=rich):
                if ev[0] != "text":
                    continue
                if gen is not None and gen != self._gen:
                    break
                shown.append(ev[1])
                self.post(("stream", ev[1]))
                for s in chunker.feed(speakable.feed(ev[1]) if rich else ev[1]):
                    if said < cfg.MAX_SPOKEN_SENTENCES or not rich:
                        said += 1
                        self._speak(s)
            for s in chunker.flush():
                if said < cfg.MAX_SPOKEN_SENTENCES or not rich:
                    said += 1
                    self._speak(s)
            if rich and (speakable.cut or said >= cfg.MAX_SPOKEN_SENTENCES) and gen == self._gen:
                self._speak("The rest is on your screen.")
        except Exception as e:
            print("VISION ERROR:", repr(e))
            self.post(("stream_end",))
            self.post(("log", "system", "Screen reading failed: %r. Install the fast reader with: pip install rapidocr-onnxruntime" % (e,)))
            return "I couldn't read the screen. Check the message in the chat."
        self.post(("stream_end",))
        self.ctx.last_reply = "".join(shown)
        return ""

    # ------------------------------------------------------------ LLM
    def _ctx_line(self, text):
        import re
        try:
            import aura_live
            if aura_live.needs_live(text):                       # news, scores, results, prices...: look it up first, then answer
                self.post(("log", "system", "Checking the web..."))
                return aura_live.lookup(text, rewrite=self._search_query)
        except Exception as e:
            print("live lookup error:", repr(e)[:100])
        if re.search(r"\b(this|here|current|working on|my code|my file|the page|window|that)\b", text, re.I):
            from aura_winapi import foreground
            fg = foreground()
            if fg and not fg[1].startswith(cfg.OWN_TITLE):
                return "active window: %s (%s)" % (fg[1][:70], fg[2])
        return ""

    def _search_query(self, text):
        """Turn a spoken question into the query a person would type into Google (fast small model, ~0.3 s)."""
        today = time.strftime("%d %B %Y")
        msgs = [{"role": "system", "content": "You write web search queries. Output ONLY the query: 3 to 9 words, no quotes, no explanation. "
                 "Keep names, teams, events. Today is %s; include the year or month only if the question is about a specific recent period." % today},
                {"role": "user", "content": text}]
        out = "".join(e[1] for e in self.brain.stream(msgs, num_predict=30, cloud_model=cfg.CLOUD_CHAT_MODEL) if e[0] == "text")
        return out.strip().split("\n")[0]

    @staticmethod
    def _live_now(text):
        try:
            import aura_live
            return aura_live.needs_live(text)
        except Exception:
            return False

    def _ask_llm(self, text, gen, tools=None):
        self._ask_ok = False
        try:
            import aura_live
            live = aura_live.needs_live(text)
        except Exception:
            live = False
        spoken, tools_done = self._llm_turn(text, gen, False if (live or tools is False) else None)       # live question: answer from the lookup, don't open a browser
        if gen != self._gen:
            return
        if not spoken and not tools_done and tools is not False and self.brain.wants_tools(text):      # every tool call was rejected: just answer
            spoken, tools_done = self._llm_turn(text, gen, False)
        if gen != self._gen:
            return
        if tools_done:
            self._route = "llm+tool"
            self._ask_ok = True
            self._run_intents(tools_done, gen)
            spoken = spoken or self.ctx.last_reply
        if spoken:
            self._ask_ok = True
            self.ctx.last_reply = spoken
            self._last_full, self._last_full_t = spoken, time.time()
            self.brain.remember_turn(text, spoken)

    def _llm_turn(self, text, gen, use_tools):
        self.post(("stream_start",))
        chunker, speakable, shown, tools_done = SentenceChunker(), _Speakable(), [], []
        said, capped = 0, False
        if self._live_now(text):                            # the lookup takes a few seconds: show it, don't say it
            self._filler(("Let me check that.", "One sec, checking live.", "Okay, looking it up."), "Searching live\u2026")
        events = self.brain.chat(text, self._ctx_line(text), use_tools=use_tools)
        got = threading.Event()

        def ack():                                          # the model is slow on CPU: a short natural filler beats silence
            if not got.is_set() and gen == self._gen:
                import random
                self._speak(random.choice(("On it.", "Sure, one sec.") if self.brain.wants_tools(text)
                                          else ("Let me check that for you.", "One sec, checking.") if self._live_now(text) else ("Hmm, let me think.", "Okay, one sec.", "Let me see.")))
        timer = threading.Timer(1.6, ack)
        timer.daemon = True
        if os.getenv("AURA_FILLER") == "1":                 # off by default: no "let me think" fillers
            timer.start()

        def speak(sentences):
            nonlocal said, capped
            for sent in sentences:
                if said >= cfg.MAX_SPOKEN_SENTENCES:
                    capped = True
                    return
                said += 1
                self._speak(sent)
        try:
            for ev in events:
                got.set()
                self._marks.setdefault("llm1", int((time.perf_counter() - self._t0) * 1000))
                if gen != self._gen:
                    break
                if ev[0] == "text":
                    shown.append(ev[1])
                    self.post(("stream", ev[1]))
                    speak(chunker.feed(speakable.feed(ev[1])))
                elif ev[0] == "tool":
                    if not self.brain.tool_ok(ev[1], text):
                        continue
                    it = tool_to_intent(ev[1], ev[2])
                    if it:
                        tools_done.append(it)
            if gen == self._gen:
                speak(chunker.feed(speakable.finish()))
                speak(chunker.flush())
                import random
                hi = aura_lang.reply_lang(text) == "hi"
                if said == 0 and shown:                                       # the answer was all code / table: say something short
                    self._speak(random.choice(("\u092f\u0947 \u0932\u094b\u0964", "\u0932\u094b, \u0939\u094b \u0917\u092f\u093e\u0964") if hi else ("Here you go.", "Okay, here it is.")))
                elif capped:
                    self._speak("\u0906\u0917\u0947 \u092c\u0924\u093e\u090a\u0901?" if hi else "Want me to keep going?")
        finally:
            got.set()
            timer.cancel()
            events.close()
            self.post(("stream_end",))
        return "".join(shown).strip(), tools_done
