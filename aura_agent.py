"""aura_agent.py - multi-step goals: plan -> act -> look at the result -> fix -> finish.

"Find my timetable, tell me tomorrow's classes and note them down."  "Research three robotics internships and write me the emails."
One command used to be one action. The agent works like a person would: it picks ONE tool, sees what came back, and decides the next step,
until the goal is done (max AURA_AGENT_STEPS steps / AURA_AGENT_SECONDS seconds). Saying "stop" cancels it between steps.

Safety (inherited, not re-invented):
  * sending mail / WhatsApp goes through the normal send path with its cancel window, and at most ONE message is sent per run
  * file cleaning only STAGES a plan; nothing moves until you say yes
  * no delete / shutdown / close-app tools exist for the agent at all
"""
import json
import os
import re
import time
from pathlib import Path

import aura_config as cfg
import aura_lang

MAX_STEPS = int(os.getenv("AURA_AGENT_STEPS", "8"))
MAX_SECONDS = int(os.getenv("AURA_AGENT_SECONDS", "110"))
ENABLED = os.getenv("AURA_AGENT", "1") != "0"
NOTES = cfg.DATA / "agent_notes"

_ACTION = r"(?:find|open|search|look ?up|research|write|draft|make|create|send|check|tell|show|compare|collect|summari[sz]e|read|note|save|put|list|plan|prepare|organi[sz]e|gather|go through|figure)"
_SEQ = re.compile(r"\b(?:and then|then|after that|afterwards|next|first|finally|once (?:that|you|it)|before that|also|and also|step by step)\b|,\s*(?:and\s+)?" + _ACTION + r"\b|\band\s+" + _ACTION + r"\b", re.I)
_EXPLICIT = re.compile(r"^\s*(?:(?:hey\s+)?aura[, ]+)?(?:agent(?: mode)?[:,]?|plan (?:this|it)|figure (?:it|this) out|handle (?:this|it)|take care of (?:this|it)|do (?:this|it) (?:for me|yourself|on your own)|on your own)\b", re.I)
_ONLY_Q = re.compile(r"^\s*(?:what|who|when|where|why|how|which|is|are|do|does|did|can|could|will|would|tell me (?:about|what|who|why|how))\b", re.I)


def wants_agent(text):
    """True for goals that need several steps. Single commands never reach here (the instant router handles them)."""
    if not ENABLED:
        return False
    t = (text or "").strip()
    if _EXPLICIT.match(t):
        return True
    words = t.split()
    if len(words) < 7:
        return False
    if re.search(r"\b" + _ACTION + r"\b", t, re.I) and _SEQ.search(t):
        return not (_ONLY_Q.match(t) and not re.search(r"\b(?:and then|then|after that)\b", t, re.I))
    return False


TOOLS = {
    "open_app": ("target", "Open an app, website or folder by name."),
    "web_search": ("query, site(optional)", "Search in the browser (site: google|youtube|...). Shows results to the user."),
    "lookup": ("query", "Get fresh facts from the web as text for YOU to read and use."),
    "read_screen": ("question(optional)", "Read the text currently on the user's screen."),
    "find_file": ("name", "Find files on the laptop by (part of) the name. Returns paths."),
    "stage_file_cleanup": ("what: default|duplicates|screenshots|installers|junk|photos|videos|blurry, scope(optional): downloads|desktop|pictures|videos|documents",
                           "Scan and PREPARE a cleanup plan. Nothing is deleted until the user says yes."),
    "calendar": ("when: today|tomorrow|monday..|week", "Read the user's calendar and timetable."),
    "weather": ("place(optional)", "Current weather."),
    "write_email": ("to, topic", "Write and prepare an email to a contact (sent after a short cancel window). Use at most once."),
    "send_message": ("to, text", "WhatsApp message to a contact (after a short cancel window). Use at most once."),
    "draft_internship_emails": ("companies(optional list)", "Write tailored internship emails for companies and save them in a file."),
    "create": ("kind: deck|site, topic", "Build a presentation (deck) or website (site) and open it."),
    "save_note": ("title, text", "Save text to a note file for the user. Returns the file path."),
    "type_text": ("text", "Type text into the window that is in front."),
    "press_keys": ("keys: list like [\"ctrl\",\"s\"]", "Press a keyboard shortcut."),
    "wait": ("seconds (1-5)", "Wait a little, e.g. for an app to open."),
    "finish": ("answer", "Done. 'answer' is what you say to the user: 1-3 short spoken sentences with the actual result."),
}


def _catalog():
    return "\n".join("- %s(%s): %s" % (k, a, d) for k, (a, d) in TOOLS.items())


def _system(goal):
    lang = aura_lang.tail_directive(aura_lang.reply_lang(goal)) if aura_lang.reply_lang(goal) == "hi" else ""
    return ("You are the planning brain of AURA, a voice assistant on the user's Windows laptop. Achieve the user's goal by calling ONE tool at a time. "
            "After each tool you see its result, then choose the next tool. Reply with ONLY a JSON object, nothing else:\n"
            '{"say": "<5 words on what you are doing>", "tool": "<tool name>", "args": {...}}\n'
            "Tools:\n%s\n"
            "Rules: use the fewest steps. Prefer lookup for facts you need yourself; use web_search/open_app only to SHOW something to the user. "
            "Never invent results; if a tool fails, try another way or say what failed. Never repeat the same call. Do not send anything the user did not ask you to send. "
            "When the goal is done, or cannot be done, call finish with a short spoken summary containing the real result (names, times, paths). %s"
            % (_catalog(), lang))


def _parse(text):
    text = (text or "").strip()
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        return None
    raw = m.group(0)
    for cand in (raw, re.sub(r",\s*([}\]])", r"\1", raw)):
        try:
            d = json.loads(cand)
            if isinstance(d, dict) and d.get("tool"):
                d.setdefault("args", {})
                if not isinstance(d["args"], dict):
                    d["args"] = {}
                return d
        except Exception:
            continue
    return None


class Agent:
    def __init__(self, engine):
        self.e = engine
        self.sent = 0

    # ------------------------------------------------------------------ tool execution (each returns a short text observation)
    def _intent(self, kind, **args):
        from aura_router import Intent
        return Intent(kind, args)

    def _exec(self, intent, gen):
        r = self.e.execute(intent, gen)
        return (r or "Done.") if isinstance(r, str) or r is None else str(r)

    def call(self, tool, a, gen):
        e = self.e
        if tool == "open_app":
            return self._exec(self._intent("open", target=str(a.get("target", "")), browser=None), gen)
        if tool == "web_search":
            return self._exec(self._intent("search", query=str(a.get("query", "")), site=str(a.get("site") or "google").lower()), gen)
        if tool == "lookup":
            import aura_live
            q = str(a.get("query", "")).strip()
            block = aura_live.lookup(q, budget=8.0, rewrite=e._search_query) if q else ""
            return block[:1800] if block else "I couldn't fetch anything for that."
        if tool == "read_screen":
            if not e.vision.ocr_ok():
                return "I can't read the screen right now."
            text, title, app = e.vision.read_screen(str(a.get("question", "")))
            return ("Window: %s (%s)\n%s" % (title, app, text))[:1800]
        if tool == "find_file":
            import aura_files
            hits = aura_files.find(str(a.get("name", "")))
            return "\n".join("%s (%s)" % (p, aura_files.human(s)) for _t, p, s in hits) if hits else "No file with that name."
        if tool == "stage_file_cleanup":
            return self._exec(self._intent("file_clean", what=str(a.get("what") or "default"), scope=str(a.get("scope") or "everything")), gen)[:900] \
                + "\n(Nothing was deleted; the user must say yes.)"
        if tool == "calendar":
            return self._exec(self._intent("calendar", when=str(a.get("when") or "today").lower()), gen)
        if tool == "weather":
            return self._exec(self._intent("weather", place=str(a.get("place") or "")), gen)
        if tool in ("write_email", "send_message"):
            if self.sent >= 1:
                return "Refused: only one outgoing message per request. Tell the user what is left."
            self.sent += 1
            if tool == "write_email":
                topic = str(a.get("topic", ""))
                return self._exec(self._intent("mail", who=str(a.get("to", "")), topic=topic, raw=topic), gen)
            return self._exec(self._intent("msg", who=str(a.get("to", "")), text=str(a.get("text", ""))), gen)
        if tool == "draft_internship_emails":
            cos = a.get("companies") or []
            if isinstance(cos, str):
                cos = [c.strip() for c in re.split(r",| and ", cos) if c.strip()]
            return self.e._mail_draft({"companies": cos, "many": not cos})[:700]
        if tool == "create":
            kind = "deck" if str(a.get("kind", "")).lower().startswith(("deck", "ppt", "pres", "slide")) else "site"
            topic = str(a.get("topic", "")).strip()
            return str(e._create(kind, topic, gen, info=topic, hint=topic) or "Started.")[:500]
        if tool == "save_note":
            NOTES.mkdir(parents=True, exist_ok=True)
            name = re.sub(r"[^\w\- ]+", "", str(a.get("title") or "note")).strip().replace(" ", "_")[:50] or "note"
            p = NOTES / ("%s_%s.md" % (name, time.strftime("%Y%m%d_%H%M%S")))
            p.write_text("# %s\n\n%s\n" % (a.get("title") or "Note", a.get("text") or ""), encoding="utf-8")
            return "Saved: %s" % p
        if tool == "type_text":
            return self._exec(self._intent("write", mode="literal", payload=str(a.get("text", ""))), gen)
        if tool == "press_keys":
            keys = a.get("keys") or []
            if isinstance(keys, str):
                keys = [k.strip() for k in re.split(r"[+,]", keys) if k.strip()]
            keys = tuple(str(k).lower() for k in keys)[:4]
            if not keys or keys in (("alt", "f4"), ("ctrl", "alt", "delete")):
                return "That key combination isn't allowed."
            return self._exec(self._intent("keys", keys=keys), gen)
        if tool == "wait":
            time.sleep(max(1, min(5, float(a.get("seconds") or 2))))
            return "Waited."
        return "Unknown tool: %s" % tool

    # ------------------------------------------------------------------ the loop
    def _ask(self, goal, trail):
        msgs = [{"role": "system", "content": _system(goal)},
                {"role": "user", "content": "GOAL: %s\n\n%s\n\nNext JSON:" % (goal, "\n".join(trail) if trail else "(no steps yet)")}]
        raw = "".join(ev[1] for ev in self.e.brain.stream(msgs, num_predict=380, cloud_model=cfg.CLOUD_MODEL) if ev[0] == "text")
        return _parse(raw), raw

    def run(self, goal, gen):
        e = self.e
        t0, trail, seen = time.time(), [], set()
        e.post(("log", "system", "(working on it, up to %d steps)" % MAX_STEPS))
        e.post(("status", "thinking"))
        final = ""
        for step in range(1, MAX_STEPS + 1):
            if gen != e._gen:
                return None                                         # the user said stop / started something else
            if time.time() - t0 > MAX_SECONDS:
                final = "That's taking too long, so I stopped. " + (self._summary(trail) or "")
                break
            try:
                plan, raw = self._ask(goal, trail)
                if plan is None:                                    # one retry with a reminder
                    trail.append("(your last reply was not valid JSON; reply with only the JSON object)")
                    plan, raw = self._ask(goal, trail)
            except Exception as ex:
                print("AGENT ASK ERROR:", repr(ex)[:100])
                plan = None
            if gen != e._gen:
                return None
            if plan is None:
                final = self._summary(trail) or "I couldn't work out the steps for that."
                break
            tool, args = str(plan.get("tool", "")), plan.get("args") or {}
            if tool == "finish":
                final = str(args.get("answer") or plan.get("say") or "").strip() or self._summary(trail)
                break
            key = tool + json.dumps(args, sort_keys=True, ensure_ascii=False)
            if key in seen:
                trail.append("(you already did exactly that; do something different or finish)")
                if sum(1 for t_ in trail if t_.startswith("(you already")) >= 2:
                    final = self._summary(trail)
                    break
                continue
            seen.add(key)
            e.post(("log", "system", "Step %d: %s" % (step, plan.get("say") or tool)))
            try:
                obs = self.call(tool, args, gen)
            except Exception as ex:
                print("AGENT TOOL ERROR:", tool, repr(ex)[:120])
                obs = "Failed: %s" % repr(ex)[:100]
            obs = re.sub(r"\s+", " ", str(obs)).strip()[:700]
            trail.append("%d. %s(%s) -> %s" % (step, tool, json.dumps(args, ensure_ascii=False)[:160], obs))
        else:
            final = self._summary(trail) or "I got partway but ran out of steps."
        if gen != e._gen:
            return None
        return final or "Done."

    @staticmethod
    def _summary(trail):
        if not trail:
            return ""
        last = [t for t in trail if re.match(r"\d+\. ", t)][-2:]
        return ("Here's where I got to: " + " ".join(re.sub(r"^\d+\. \w+\(.*?\) -> ", "", t)[:160] for t in last)) if last else ""
