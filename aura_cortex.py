"""aura_cortex.py - the understanding layer. She works out what you MEAN, then acts. Keywords alone never trigger an action.

Old way:  a regex saw the word "open" in "I was reading about how to open a bank account" and opened something.
New way:  a strong model reads the sentence + the last few turns + what she knows about you, and decides ONE of
   chat   - conversation, a question, advice, an opinion (answered by the normal streaming brain, with tools switched off)
   do     - a task for her to carry out. The model writes it as clean commands; the existing, tested executors run them
   ask    - something needed is missing or risky: she asks ONE short question first (your next words answer it)
   agent  - a multi-step goal (find X then tell me Y; research then make slides)
Every command the model writes must parse through the deterministic router, or nothing runs and the old path takes over. Anything
destructive is double-checked against what you actually said. If the model is unreachable the old pipeline runs unchanged.
"""
import json
import os
import re
import time

import requests

import aura_config as cfg

ENABLED = os.getenv("AURA_CORTEX", "1") != "0"
MODEL = os.getenv("AURA_CORTEX_MODEL", "") or cfg.CLOUD_MODEL
TIMEOUT = (3.5, 9.0)

# (command template the executors understand, expected router kind). Tests run every example below through the real router,
# so this table can never drift from what the executors really accept.
CAPS = [
    ("open <app or website>", "open", "open chrome"),
    ("close <app>", "close_app", "close chrome"),
    ("search <query> on google|youtube", "search", "search python tutorials on youtube"),
    ("play <song or video> on youtube|spotify", "play", "play kesariya on youtube"),
    ("pause the music | next song | previous song", "media", "pause the music"),
    ("volume up | volume down | set volume to <0-100> | mute | unmute", "volume", "set volume to 40"),
    ("take a screenshot", "screenshot", "take a screenshot"),
    ("what's on my screen | explain what's on my screen | summarize this page | read my screen", "vision", "explain what's on my screen"),
    ("write an email to <person> about <topic>", "mail", "write an email to rahul about the meeting"),
    ("whatsapp <person> saying <message>", "msg", "whatsapp mom saying i'll be late"),
    ("message <person> on instagram <message>", "ig", "message priya on instagram hi"),
    ("call <person>", "call", "call dad"),
    ("check my mail", "mail_check", "check my mail"),
    ("set a timer for <n> minutes | remind me in <n> minutes to <thing>", "timer", "remind me in 10 minutes to drink water"),
    ("what's the weather in <city>", "weather", "what's the weather in pune"),
    ("latest news", "news_brief", "latest news"),
    ("what's on my calendar today", "calendar", "what's on my calendar today"),
    ("show my timetable | when is my next class", "tt_show", "show my timetable"),
    ("add timetable <day> <subject> <start>-<end>", "tt_add", "add timetable monday physics 9-10"),
    ("import my timetable from the screen", "tt_import", "import my timetable from the screen"),
    ("clean my downloads | organize my desktop | delete old screenshots | find duplicates in my downloads", "file_clean", "clean my downloads"),
    ("how much space can i free up", "file_report", "how much space can i free up"),
    ("build me a <language> <program description> | write a python script that <does something>", "code_build", "build me a python script that renames files"),
    ("continue my last project", "code_edit", "continue my last project"),
    ("what are my deadlines", "deadlines", "what are my deadlines"),
    ("focus mode for <n> hours", "focus", "focus mode for 2 hours"),
    ("remember that <fact>", "remember", "remember that my exam is on friday"),
    ("forget <fact>", "forget", "forget my exam"),
    ("note down <text>", "note", "note down buy milk"),
    ("make a presentation about <topic>", "deck", "make a presentation about solar energy"),
    ("make a website for <what>", "site", "make a website for my portfolio"),
    ("what did we do yesterday", "recap", "what did we do yesterday"),
    ("battery | system status", "battery", "how much battery is left"),
    ("lock the screen", "lock", "lock the screen"),
    ("new tab | close tab | switch window | go back | refresh the page | show desktop", "hotkey", "new tab"),
    ("minimize | maximize", "winstate", "minimize"),
    ("scroll down | scroll up", "scroll", "scroll down"),
    ("click <visible text>", "click", "click submit"),
    ("what time is it | what's the date", "time", "what time is it"),
    ("start vision mode | stop vision mode", "gestures", "start vision mode"),
    ("shut down the laptop | restart the laptop", "power", "shut down the laptop"),
]
# words in a command that require the USER to have said the matching thing themselves (so a model slip can never power off the PC)
DANGER = [(re.compile(r"\b(?:shut ?down|power off|restart|reboot|log ?off|sign out)\b", re.I), re.compile(r"shut|power|restart|reboot|log ?off|sign out|band|bandh|बंद|रीस्टार्ट", re.I)),
          (re.compile(r"\b(?:delete|erase|wipe|empty|remove)\b", re.I), re.compile(r"delet|erase|wipe|empty|remove|clean|clear|hata|मिटा|साफ", re.I))]

PROMPT = """You are the understanding part of AURA, a desktop assistant on %(owner)s's Windows laptop. Work out what the user REALLY wants, then decide.
Reply with ONLY one JSON object: {"understanding": "<one short sentence>", "action": "chat|do|ask|agent", "text": "<the user's request rewritten to stand on its own>", "commands": [], "question": ""}

action:
- "chat": talking, questions, advice, opinions, explanations, facts, jokes, feelings, anything that is not a job for the computer. Also when a keyword appears but they are not asking you to act ("I was reading about how to open a bank account", "that play was great", "my phone call went badly").
- "do": they want the computer to carry something out NOW. Put 1 to 4 commands in "commands", each phrased EXACTLY like one of these templates (fill the <blanks>):
%(caps)s
  Copy names, numbers and message wording from what the user said. Never invent a recipient, number, file or message. For several steps, list the commands in order.
- "ask": a needed detail is missing or unclear (who? which file? what time?) or the action is risky or big. Put ONE short question in "question". Do not ask when you can reasonably infer it from the conversation.
- "agent": a multi-step goal where you must see a result before the next step ("find my resume and tell me where it is", "research X then make slides"). Put the whole goal in "text".
- Something "on my screen", "this", "that error", "solve this": use the screen command, e.g. "explain what's on my screen".
- For a one-word reply that answers your earlier question, use the recent conversation to finish the job.
- "text" must resolve pronouns (it, that, he) from the conversation, fix obvious speech-recognition mistakes, and be in English even if the user spoke Hindi or Hinglish.
Be decisive. Prefer "chat" over "do" when unsure, and "ask" over a risky guess.

Recent conversation (oldest first):
%(history)s
What you know about the user:%(memory)s
Now: %(now)s
User said: %(text)s"""


def _caps_text():
    return "\n".join("  - " + c[0] for c in CAPS)


def build_prompt(text, history, memory_ctx, now=None):
    hist = "\n".join("%s: %s" % ("User" if m.get("role") == "user" else "AURA", str(m.get("content", ""))[:200].replace("\n", " ")) for m in (history or [])[-6:]) or "(none)"
    return PROMPT % {"owner": cfg.OWNER, "caps": _caps_text(), "history": hist, "memory": (memory_ctx or " nothing yet.")[:700],
                     "now": now or time.strftime("%A %d %B %Y, %H:%M"), "text": text[:700]}


def _json_obj(raw):
    m = re.search(r"\{.*\}", raw or "", re.S)
    if not m:
        return None
    try:
        return json.loads(m.group(0))
    except Exception:
        return None


class Decision:
    def __init__(self, action, understanding="", text="", commands=None, question=""):
        self.action, self.understanding, self.text, self.commands, self.question = action, understanding, text, commands or [], question

    def __repr__(self):
        return "Decision(%s, %r, cmds=%r, q=%r)" % (self.action, self.text[:50], self.commands, self.question[:40])


def parse(raw):
    d = _json_obj(raw)
    if not isinstance(d, dict):
        return None
    act = str(d.get("action", "")).strip().lower()
    if act not in ("chat", "do", "ask", "agent"):
        return None
    cmds = [re.sub(r"\s+", " ", str(c)).strip() for c in (d.get("commands") or []) if isinstance(c, (str, int)) and str(c).strip()][:4]
    cmds = [c for c in cmds if 2 <= len(c) <= 200]
    q = re.sub(r"\s+", " ", str(d.get("question") or "")).strip()[:200]
    if act == "do" and not cmds:
        return None
    if act == "ask" and not q:
        return None
    return Decision(act, str(d.get("understanding") or "")[:160], str(d.get("text") or "").strip()[:500], cmds, q)


_fail = {"n": 0, "until": 0.0}


def _post(messages):
    s = requests.Session()
    s.trust_env = False
    body = {"model": MODEL, "messages": messages, "temperature": 0.1, "max_tokens": 380, "response_format": {"type": "json_object"}}
    return s.post(cfg.CLOUD_BASE + "/chat/completions", json=body, headers={"Authorization": "Bearer " + cfg.CLOUD_KEY, "Content-Type": "application/json"}, timeout=TIMEOUT)


post = _post                                                   # tests replace this


def think(text, history=None, memory_ctx=""):
    """-> Decision or None (None = could not decide: the caller uses the old pipeline). Never raises."""
    if not ENABLED or not cfg.CLOUD_KEY or time.time() < _fail["until"]:
        return None
    try:
        r = post([{"role": "system", "content": "You output a single JSON object and nothing else."},
                  {"role": "user", "content": build_prompt(text, history, memory_ctx)}])
        if r.status_code >= 400:
            raise RuntimeError("HTTP %d" % r.status_code)
        dec = parse(r.json()["choices"][0]["message"].get("content"))
        if dec is None:
            raise ValueError("unusable answer")
        _fail["n"] = 0
        return dec
    except Exception as e:
        _fail["n"] += 1
        if _fail["n"] >= 2:
            _fail["until"] = time.time() + 60                  # two misses in a row: leave her old pipeline in charge for a minute
        print("cortex skipped:", repr(e)[:80])
        return None


def commands_safe(commands, user_text):
    """A command that powers off / deletes is only allowed if the user's own words asked for something like it."""
    for cmd_rx, said_rx in DANGER:
        if any(cmd_rx.search(c) for c in commands) and not said_rx.search(user_text or ""):
            return False
    return True
