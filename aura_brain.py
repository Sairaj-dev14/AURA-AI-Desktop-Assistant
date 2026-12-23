"""aura_brain.py - the LLM: streaming Ollama client, tool calling, persistent memory.

Speed design
  * one streaming /api/chat call; tokens go to the speaker sentence-by-sentence
  * model pinned in RAM (keep_alive=-1) and warmed with the *real* prompt, so Ollama's prompt cache is hot
  * the system prompt + tool list never change between turns -> cached prefix; only the short tail is new
  * when the model calls a tool we speak the tool's own result instead of paying for a second LLM pass
"""
import datetime
import json
import re
import threading
import time

import requests

import aura_config as cfg

import aura_persona  # noqa: E402
import aura_news  # noqa: E402


# Tools are only offered when the sentence looks like a request to act. Chat turns skip them: a much shorter prompt (faster)
# and the model can no longer fire a random tool (it used to answer everything with set_timer).
_ACTION = re.compile(
    r"\b(open|launch|start|close|quit|exit|play|pause|resume|search|google|look ?up|find|browse|type|write|dictate|click|press|tap|scroll|"
    r"volume|mute|unmute|louder|quieter|screenshot|battery|cpu|ram|minimi[sz]e|maximi[sz]e|switch|focus|call|dial|phone|email|e-?mail|"
    r"mail|message|whatsapp|text|remind|reminder|timer|alarm|countdown|remember|tab|window|show me|take a|turn (?:on|off|up|down)|"
    r"set (?:a|an|the)|lock|shut ?down|restart|look at|read (?:my|the) screen|what(?:'s| is) on (?:my )?screen|weather|news|score|price)\b", re.I)
_REQ = re.compile(r"\b(?:can you|could you|would you|will you|please|i want (?:to|you to)|i wanna|i need|i(?:'d| would) like|let'?s|help me|go ahead|take me|get me|bring up|pull up|put on|make sure|show me|set up|sort out|do (?:it|that|this))\b", re.I)
_QSTART = re.compile(r"^(?:what|who|when|where|why|how|which|is|are|do|does|did|was|were|tell me|explain|define|describe)\b", re.I)
_TIMEY = re.compile(r"\b(timer|remind|reminder|alarm|countdown|minutes?|seconds?|hours?|in \d+)\b", re.I)
_NOWY = re.compile(r"\b(time|date|today|tonight|tomorrow|yesterday|day|week|month|year|schedule|deadline|morning|evening|now|remind|timer|alarm)\b", re.I)


def _tool(name, desc, props=None, required=None):
    return {"type": "function", "function": {
        "name": name, "description": desc,
        "parameters": {"type": "object", "properties": props or {}, "required": required or []}}}


S = {"type": "string"}
TOOLS = [
    _tool("open_target", "Open an app, website, folder, file or Windows settings page.", {"target": S}, ["target"]),
    _tool("web_search", "Search the web (optionally on a specific site like youtube, wikipedia, amazon).",
          {"query": S, "site": S}, ["query"]),
    _tool("play", "Play music or a video (YouTube by default, or spotify).", {"query": S, "service": S}, ["query"]),
    _tool("communicate", "Send an email or WhatsApp message to a contact, or call them.",
          {"kind": {"type": "string", "enum": ["mail", "whatsapp", "call"]}, "to": S, "text": S}, ["kind", "to"]),
    _tool("media", "Control media playback.", {"action": {"type": "string", "enum": ["playpause", "next", "prev"]}}, ["action"]),
    _tool("volume", "Change the system volume.",
          {"action": {"type": "string", "enum": ["up", "down", "mute", "set"]}, "level": {"type": "integer"}}, ["action"]),
    _tool("system_info", "Read battery, CPU/RAM/disk status, open windows or the active window.",
          {"what": {"type": "string", "enum": ["battery", "system", "windows", "active"]}}, ["what"]),
    _tool("window_control", "Browser tabs and window management.",
          {"action": {"type": "string", "enum": ["new_tab", "close_tab", "next_tab", "previous_tab", "refresh", "minimize",
                                                 "maximize", "close_window", "show_desktop", "switch_window",
                                                 "scroll_up", "scroll_down"]}}, ["action"]),
    _tool("type_text", "Type text into whatever window the user is working in.", {"text": S}, ["text"]),
    _tool("look_at_screen", "Look at the screen and answer a question about it.", {"question": S}, ["question"]),
    _tool("click", "Click a button, link or element visible on screen.", {"target": S}, ["target"]),
    _tool("remember", "Remember a fact about the user for future conversations.", {"fact": S}, ["fact"]),
    _tool("set_timer", "Set a timer or reminder.", {"seconds": {"type": "integer"}, "label": S}, ["seconds"]),
]


from aura_memory import Memory  # noqa: E402


class Brain:
    def __init__(self):
        self.s = requests.Session()
        self.s.trust_env = False                      # never route localhost through a system proxy
        self.mem = Memory()
        self.history = []
        self.ok = True

    # ------------------------------------------------------------ prompts
    def system_prompt(self, query=""):
        try:
            ctx = self.mem.prompt_context(query)
        except TypeError:
            ctx = self.mem.prompt_context()
        return aura_persona.system_text() + ctx + aura_news.prompt_line()

    def new_session(self):
        self.history = []

    @staticmethod
    def _chat_model(text):
        try:
            import aura_lang
            if aura_lang.reply_lang(text) == "hi":
                return aura_lang.HI_MODEL
        except Exception:
            pass
        return cfg.CLOUD_CHAT_MODEL

    def _tail(self, text, ctx_line=""):
        parts = []
        if _NOWY.search(text):                            # the clock in every prompt used to bias the model towards timers
            parts.append("now: " + datetime.datetime.now().strftime("%A %d %B %Y, %I:%M %p"))
        if ctx_line:
            parts.append(ctx_line)
        try:
            import aura_lang
            d = aura_lang.tail_directive(aura_lang.reply_lang(text))
            if d:
                parts.append(d)
        except Exception:
            pass
        return ("[%s]\n%s" % ("; ".join(parts), text)) if parts else text

    @staticmethod
    def wants_tools(text):
        if _ACTION.search(text):
            return True
        if cfg.THINK:                                   # she decides: anything phrased as a request gets the tools; chit-chat and plain questions stay fast
            t = text.strip()
            return len(t.split()) >= 4 and bool(_REQ.search(t)) and not t.endswith("?") and not _QSTART.match(t)
        return False

    @staticmethod
    def tool_ok(name, text):
        """Reject tool calls the sentence does not justify (e.g. set_timer when nobody mentioned time)."""
        if name == "set_timer":
            return bool(_TIMEY.search(text))
        return True

    # ------------------------------------------------------------ cloud (fast) brain
    _cloud_down_until = 0.0
    provider = "local"

    def cloud_on(self):
        return bool(cfg.CLOUD_KEY) and time.time() >= self._cloud_down_until

    def _stream_cloud(self, messages, tools=None, num_predict=None, model=None):
        """OpenAI-compatible streaming (Groq by default). Same events as the local stream."""
        payload = {"model": model or cfg.CLOUD_MODEL, "messages": messages, "stream": True,
                   "temperature": cfg.TEMPERATURE, "max_tokens": num_predict or cfg.NUM_PREDICT}
        if tools:
            payload["tools"] = tools
        hdr = {"Authorization": "Bearer " + cfg.CLOUD_KEY, "Content-Type": "application/json"}
        calls = {}
        with self.s.post(cfg.CLOUD_BASE + "/chat/completions", json=payload, headers=hdr, stream=True, timeout=(4, 30)) as r:
            if r.status_code >= 400:
                raise requests.exceptions.HTTPError("cloud %s: %s" % (r.status_code, r.text[:160]))
            for line in r.iter_lines():
                if not line or not line.startswith(b"data:"):
                    continue
                body = line[5:].strip()
                if body == b"[DONE]":
                    break
                try:
                    d = json.loads(body)
                except Exception:
                    continue
                for ch in d.get("choices") or []:
                    delta = ch.get("delta") or {}
                    if delta.get("content"):
                        yield ("text", delta["content"])
                    for tc in delta.get("tool_calls") or []:
                        c = calls.setdefault(tc.get("index", 0), {"name": "", "args": ""})
                        fn = tc.get("function") or {}
                        c["name"] += fn.get("name") or ""
                        c["args"] += fn.get("arguments") or ""
        for c in calls.values():
            try:
                args = json.loads(c["args"] or "{}")
            except Exception:
                args = {}
            if c["name"]:
                yield ("tool", c["name"], args)

    def stream(self, messages, tools=None, model=None, num_predict=None, keep_alive=None, cloud_model=None):
        """Cloud first when a key is set; on any cloud failure (before text arrived) fall back to the local model."""
        if self.cloud_on() and model is None and keep_alive is None:
            started = False
            try:
                for ev in self._stream_cloud(messages, tools, num_predict, cloud_model):
                    started = True
                    self.provider = "cloud"
                    yield ev
                return
            except Exception as e:
                print("Cloud brain failed:", repr(e))
                if started:
                    return
                if tools and "tool_use_failed" in str(e):          # the model garbled a tool call: answer in plain words instead
                    try:
                        for ev in self._stream_cloud(messages, None, num_predict, cloud_model):
                            self.provider = "cloud"
                            yield ev
                        return
                    except Exception as e2:
                        print("Cloud retry failed:", repr(e2))
                if "cloud 429" in str(e) and (cloud_model or cfg.CLOUD_MODEL) != cfg.CLOUD_CHAT_MODEL:
                    # rate limit is per model on Groq: the small model has its own quota, so use it before giving up on the cloud
                    try:
                        print("Rate limit on the big model - switching to", cfg.CLOUD_CHAT_MODEL)
                        for ev in self._stream_cloud(messages, tools, num_predict, cfg.CLOUD_CHAT_MODEL):
                            self.provider = "cloud"
                            yield ev
                        return
                    except Exception as e3:
                        print("Small model also limited:", repr(e3))
                self._cloud_down_until = time.time() + (90 if "429" in str(e) else 45)          # skip the cloud for a bit, don't make every question wait
        self.provider = "local"
        yield from self._stream_local(messages, tools, model, num_predict, keep_alive)

    def health(self):
        """-> (cloud_ok, local_ok) with short timeouts."""
        cloud = local = False
        if cfg.CLOUD_KEY:
            try:
                r = self.s.get(cfg.CLOUD_BASE + "/models", headers={"Authorization": "Bearer " + cfg.CLOUD_KEY}, timeout=4)
                cloud = r.status_code == 200
                if r.status_code in (401, 403):
                    print("Cloud key rejected:", r.status_code)
            except Exception:
                pass
        try:
            local = self.s.get(cfg.OLLAMA_HOST + "/api/tags", timeout=2).status_code == 200
        except Exception:
            pass
        return cloud, local

    # ------------------------------------------------------------ low level stream (local Ollama)
    def _stream_local(self, messages, tools=None, model=None, num_predict=None, keep_alive=None):
        """Yields ('text', str) and ('tool', name, args). Closing the generator aborts generation."""
        payload = {
            "model": model or cfg.LLM_MODEL, "messages": messages, "stream": True,
            "keep_alive": cfg.KEEP_ALIVE if keep_alive is None else keep_alive,
            "options": {"num_ctx": cfg.NUM_CTX, "temperature": cfg.TEMPERATURE,
                        "num_predict": num_predict or cfg.NUM_PREDICT},
        }
        if tools:
            payload["tools"] = tools
        with self.s.post(cfg.OLLAMA_HOST + "/api/chat", json=payload, stream=True, timeout=(3, 120)) as r:
            r.raise_for_status()
            for line in r.iter_lines():
                if not line:
                    continue
                d = json.loads(line)
                msg = d.get("message", {})
                if msg.get("content"):
                    yield ("text", msg["content"])
                for tc in msg.get("tool_calls") or []:
                    fn = tc.get("function", {})
                    args = fn.get("arguments", {})
                    if isinstance(args, str):
                        try:
                            args = json.loads(args)
                        except Exception:
                            args = {}
                    yield ("tool", fn.get("name", ""), args)
                if d.get("done"):
                    break

    def warmup(self):
        def go():
            try:
                msgs = [{"role": "system", "content": self.system_prompt()}, {"role": "user", "content": self._tail("hi")}]
                for use in ((False, True) if cfg.USE_TOOLS else (False,)):     # warm both prompt prefixes
                    for _ in self._stream_local(msgs, tools=TOOLS if use else None, num_predict=1):
                        pass
            except Exception as e:
                self.ok = False
                print("Brain warm-up failed:", repr(e))
        threading.Thread(target=go, daemon=True).start()

    # ------------------------------------------------------------ chat
    def chat(self, text, ctx_line="", generate=False, use_tools=None):
        """Generator of ('text', str) / ('tool', name, args) for one user turn."""
        msgs = [{"role": "system", "content": self.system_prompt(text)}] + self.history[-8:]
        msgs.append({"role": "user", "content": self._tail(text, ctx_line)})
        if use_tools is None:
            use_tools = self.wants_tools(text)
        tools = TOOLS if cfg.USE_TOOLS and use_tools and not generate else None
        head, decided, full = "", None, []
        try:
            for ev in self.stream(msgs, tools=tools, num_predict=500 if generate else None,
                                  cloud_model=self._chat_model(text) if (not tools and not generate) else None):
                if ev[0] == "tool":
                    yield ev
                    continue
                full.append(ev[1])
                if decided is None:                           # hold the first few chars: some models print tool calls as text
                    head += ev[1]
                    if len(head.lstrip()) >= 12 or "\n" in head:
                        decided = "tooltext" if re.match(r"\s*(?:<tool_call|\{\s*\"name\")", head) else "speech"
                        if decided == "speech":
                            yield ("text", head)
                    continue
                if decided == "speech":
                    yield ev
        except requests.exceptions.RequestException:
            self.ok = False
            yield ("text", "My brain is offline right now, but I can still open apps, search, play music and run commands.")
            return
        if decided is None and head:
            if re.match(r"\s*(?:<tool_call|\{\s*\"name\")", head):
                decided = "tooltext"
            else:
                yield ("text", head)
        if decided == "tooltext" or (decided is None and "<tool_call>" in head):
            raw = "".join(full)
            m = re.search(r"\{.*\}", raw, re.S)
            if m:
                try:
                    d = json.loads(m.group(0))
                    yield ("tool", d.get("name", ""), d.get("arguments", {}) or {})
                except Exception:
                    pass
        self._last_reply = "".join(full)

    def remember_turn(self, user, assistant):
        self.history += [{"role": "user", "content": user[:400]}, {"role": "assistant", "content": assistant[:600]}]
        self.history = self.history[-12:]
        try:
            self.mem.note_turn(self, user)
        except Exception:
            pass


def tool_to_intent(name, args):
    """Map an LLM tool call onto the same Intents the instant router produces."""
    from aura_router import Intent
    a = args or {}
    if name == "open_target":
        return Intent("open", {"target": str(a.get("target", "")), "browser": None})
    if name == "web_search":
        return Intent("search", {"query": str(a.get("query", "")), "site": str(a.get("site") or "google").lower()})
    if name == "play":
        return Intent("play", {"query": str(a.get("query", "")), "service": str(a.get("service") or "youtube").lower()})
    if name == "communicate":
        kind = a.get("kind")
        who, text = str(a.get("to", "")), str(a.get("text", ""))
        if kind == "mail":
            return Intent("mail", {"who": who, "topic": text, "raw": text})
        if kind == "whatsapp":
            return Intent("msg", {"who": who, "text": text})
        return Intent("call", {"who": who})
    if name == "media":
        return Intent("media", {"action": a.get("action", "playpause")})
    if name == "volume":
        act = a.get("action", "up")
        return Intent("volume", {"action": act, "level": a.get("level", 50), "step": 10})
    if name == "system_info":
        return Intent({"battery": "battery", "system": "system", "windows": "windows", "active": "active"}.get(a.get("what"), "system"), {})
    if name == "window_control":
        act = a.get("action", "")
        hot = {"new_tab": (("ctrl", "t"), "New tab."), "close_tab": (("ctrl", "w"), "Closed the tab."),
               "next_tab": (("ctrl", "tab"), "Next tab."), "previous_tab": (("ctrl", "shift", "tab"), "Previous tab."),
               "refresh": (("f5",), "Refreshing."), "close_window": (("alt", "f4"), "Closed the window."),
               "show_desktop": (("win", "d"), "Showing the desktop."), "switch_window": (("alt", "tab"), "Switched.")}
        if act in hot:
            return Intent("hotkey", {"keys": hot[act][0], "say": hot[act][1]})
        if act in ("minimize", "maximize"):
            return Intent("winstate", {"state": act[:3]})
        if act in ("scroll_up", "scroll_down"):
            return Intent("scroll", {"direction": act.split("_")[1], "amount": 5})
    if name == "type_text":
        return Intent("write", {"mode": "literal", "payload": str(a.get("text", ""))})
    if name == "look_at_screen":
        return Intent("vision", {"question": str(a.get("question", "What is on my screen?"))})
    if name == "click":
        return Intent("click", {"target": str(a.get("target", ""))})
    if name == "remember":
        return Intent("remember", {"fact": str(a.get("fact", ""))})
    if name == "set_timer":
        return Intent("timer", {"seconds": int(a.get("seconds", 0) or 0), "label": str(a.get("label", ""))})
    return None
