"""aura_engine.py - the orchestrator.

voice/text -> instant router -> (whisper second opinion) -> router again -> LLM with tools
Each stage only runs if the previous one could not answer, so the common commands cost milliseconds.
"""
import threading
import time

import os
import re

import aura_comms as comms
import aura_config as cfg
from aura_actions import QUIET_KINDS, Actions
from aura_boot import ensure_ollama, ensure_spk_model, ensure_vosk_model
from aura_brain import Brain, tool_to_intent
import aura_plugins
from aura_router import Ctx, Intent, route, strip_wake_fuzzy
from aura_stt import SpeechRefiner, VoiceListener
from aura_tts import Speaker
from aura_utils import SentenceChunker, clean_for_speech
from aura_vision import Vision

KEYISH = {"write", "keys", "hotkey", "type_into", "click", "scroll"}
OPENISH = {"open", "focus", "play", "search"}


class _Speakable:
    """Feeds the sentence chunker prose only: fenced code blocks are not read aloud."""

    def __init__(self):
        self.full, self.fed = "", 0

    def feed(self, delta):
        self.full += delta
        text = re.sub(r"```.*?```", " ", self.full, flags=re.S)
        i = text.find("```")
        if i != -1:
            text = text[:i]
        text = text.rstrip("`")
        out, self.fed = text[self.fed:], len(text)
        return out


class Engine:
    def __init__(self, post):
        self.post = post                                   # post(event_tuple) -> UI thread
        self.ctx = Ctx()
        self.brain = Brain()
        self.mode = cfg.LISTEN_MODE
        self.refiner = SpeechRefiner(cfg.WHISPER_MODEL, cfg.STT_ENGINE, cfg.STT_LANG)
        self.speaker = Speaker(on_start=self._speech_start, on_end=self._speech_end, on_audio=self._audio_start,
                               rate=cfg.TTS_RATE, voice_hint=cfg.TTS_VOICE_HINT)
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
        comms.ensure_file()

    # ------------------------------------------------------------ lifecycle
    def start(self):
        threading.Thread(target=self._greet, daemon=True).start()     # greet first: loading models can take a minute at login
        threading.Thread(target=self._boot, daemon=True).start()

    def _greet(self):
        if not cfg.GREETING:
            return
        t0 = time.time()
        while self.speaker.backend_name == "starting" and time.time() - t0 < 25:
            time.sleep(0.15)
        self.say(cfg.GREETING)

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
                path, outline = aura_site.make_site(self.brain, info, log=logf)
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
        self.post(("log", "aura", text))
        self._speak(text)

    def stop_all(self):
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
        self.speaker.stop()
        self.post(("log", "you", text))
        self.post(("status", "thinking"))
        try:
            strip = (lambda x: strip_wake_fuzzy(x)) if self.mode in ("wake", "casual", "lockin") else (lambda x: x)
            text = strip(text) or text
            intents = None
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
            if intents:
                self._run_intents(intents, gen)
            else:
                self._route = "llm"
                self._ask_llm(text, gen)
        except Exception as e:
            print("HANDLE ERROR:", repr(e))
            self.say("Sorry, something went wrong.")
        finally:
            if gen == self._gen and not self.speaker.busy:
                self.post(("status", "listening" if (self.listener and self.listener.awake) else "ready"))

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
        if k in ("deck", "site"):
            return self._create(k, it.get("text", ""), gen)
        if k == "voice_set":
            from aura_tts import VOICE_PRESETS
            name = it.get("name")
            order = ["ava", "emma", "aria", "jenny", "michelle", "sonia", "neerja", "natasha"]
            if name == "next":
                cur = cfg.TTS_VOICE.lower()
                idx = next((i for i, n in enumerate(order) if n in cur.replace("-", "")), -1)
                name = order[(idx + 1) % len(order)]
            vid = VOICE_PRESETS[name]
            if not self.speaker.change_voice(vid):
                return "I can only switch voices when the neural voice is active. It needs internet."
            cfg.TTS_VOICE = vid
            cfg.save_setting("voice", vid)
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
            w = self.brain.mem.last_work({"presentation": "deck", "ppt": "deck", "deck": "deck", "website": "site", "site": "site"}.get(it.get("what", ""), None))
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
        if k in ("mail", "msg", "call", "send_pending", "discard", "add_contact", "contacts_file"):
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
    def _mail(self, it):
        who = it.get("who", "")
        c = comms.find(who)
        if not c:
            return "I don't have %s in your contacts. Say open contacts to add them." % who
        if not c["email"]:
            return "I don't have an email address for %s. Say open contacts to add it." % c["name"]
        topic = (it.get("topic") or "").strip()
        subject, body = "", ""
        if topic:
            self.post(("status", "writing"))
            msgs = [{"role": "system", "content": "You write short, polite, ready-to-send emails. Output exactly: a first line "
                     "'SUBJECT: <subject>', a blank line, then the email body. No placeholders, no brackets, no markdown. "
                     "Sign off with 'Regards,' and the name %s." % comms.USER_NAME},
                    {"role": "user", "content": "Write an email to %s. Request: %s" % (c["name"].title(), it.get("raw") or topic)}]
            text = "".join(e[1] for e in self.brain.stream(msgs, num_predict=260) if e[0] == "text")
            subject, body = comms.parse_draft(text)
        self.actions._open_url(comms.gmail_url(c["email"], subject, body))
        self.pending = {"kind": "mail", "who": c["name"]}
        return ("Draft to %s is ready. Say send to send it." % c["name"].title()) if topic else \
               "Opened a blank email to %s." % c["name"].title()

    def _msg(self, it):
        who, text = it.get("who", ""), (it.get("text") or "").strip()
        if not who:
            who, text = comms.split_name_text(text)
        c = comms.find(who)
        if not c or not c["phone"]:
            return "I don't have a phone number for %s. Say open contacts to add it." % (who or "that person")
        text = text[:1].upper() + text[1:]
        self._launch(comms.whatsapp_url(c["phone"], text))
        self.pending = {"kind": "msg", "who": c["name"]}
        if os.getenv("AURA_AUTO_SEND") == "1":
            threading.Timer(3.5, self._press_send, args=("msg",)).start()
            return "Sending to %s." % c["name"].title()
        return "WhatsApp to %s is ready. Say send to send it." % c["name"].title()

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
        if not self.pending:
            return "There's nothing waiting to be sent."
        kind, who = self.pending["kind"], self.pending["who"]
        self._press_send(kind)
        return "Sent to %s." % who.title()

    def _discard(self, it):
        self.pending = None
        return "Draft discarded."

    def _add_contact(self, it):
        comms.add(it.get("name", ""), it.get("phone", ""), it.get("email", ""))
        return "Saved %s." % it.get("name", "").title()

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
        chunker, shown = SentenceChunker(), []
        try:
            for ev in self.vision.describe_stream(question):
                if ev[0] != "text":
                    continue
                if gen is not None and gen != self._gen:
                    break
                shown.append(ev[1])
                self.post(("stream", ev[1]))
                for s in chunker.feed(ev[1]):
                    self._speak(s)
            for s in chunker.flush():
                self._speak(s)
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
        if re.search(r"\b(this|here|current|working on|my code|my file|the page|window|that)\b", text, re.I):
            from aura_winapi import foreground
            fg = foreground()
            if fg and not fg[1].startswith(cfg.OWN_TITLE):
                return "active window: %s (%s)" % (fg[1][:70], fg[2])
        return ""

    def _ask_llm(self, text, gen):
        spoken, tools_done = self._llm_turn(text, gen, None)
        if gen != self._gen:
            return
        if not spoken and not tools_done and self.brain.wants_tools(text):      # every tool call was rejected: just answer
            spoken, tools_done = self._llm_turn(text, gen, False)
        if gen != self._gen:
            return
        if tools_done:
            self._route = "llm+tool"
            self._run_intents(tools_done, gen)
            spoken = spoken or self.ctx.last_reply
        if spoken:
            self.ctx.last_reply = spoken
            self.brain.remember_turn(text, spoken)

    def _llm_turn(self, text, gen, use_tools):
        self.post(("stream_start",))
        chunker, speakable, shown, tools_done = SentenceChunker(), _Speakable(), [], []
        said, capped = 0, False
        events = self.brain.chat(text, self._ctx_line(text), use_tools=use_tools)
        got = threading.Event()

        def ack():                                          # the model is slow on CPU: a short natural filler beats silence
            if not got.is_set() and gen == self._gen:
                import random
                self._speak(random.choice(("On it.", "Sure, one sec.") if self.brain.wants_tools(text)
                                          else ("Hmm, let me think.", "Okay, one sec.", "Let me see.")))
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
                speak(chunker.flush())
                if capped:
                    self._speak("The rest is on your screen.")
        finally:
            got.set()
            timer.cancel()
            events.close()
            self.post(("stream_end",))
        return "".join(shown).strip(), tools_done
