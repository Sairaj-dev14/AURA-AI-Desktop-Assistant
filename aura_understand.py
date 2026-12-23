"""aura_understand.py - understand the TASK, not the phrase.

The fast router (aura_router) handles exact commands instantly. When it finds nothing, this module runs before AURA falls back to chat:
  1. typo repair  - "makw the ppt" -> "make the ppt" (fuzzy match against her command vocabulary), then the router tries again.
  2. task reading - if the message smells like a job (presentation, website, message, email...), a small fast model reads the whole
                    sentence and decides what you actually want ("I need something to present my project tomorrow" = a presentation).
Questions and normal conversation are left alone and go to chat as before.
"""
import difflib
import json
import re

import aura_config as cfg
from aura_router import I

VOCAB = ("make create build generate prepare design write send text message whatsapp instagram email mail presentation presentations ppt pptx slides slide deck "
         "website webpage portfolio landing homepage page project classy professional modern simple minimal dark luxury elegant premium clean "
         "open search play pause volume screenshot remind timer call contact contacts sync").split()
_FIX_SKIP = {"a", "an", "the", "to", "of", "me", "my", "i", "it", "is", "in", "on", "at", "do", "go", "up", "no", "so", "or", "and", "for", "you", "this", "that", "with"}
TASKWORDS = re.compile(r"(?:present|slide|deck|ppt|pptx|pitch|website|web ?site|webpage|web page|landing|portfolio|homepage|site\b|"
                       r"whatsapp|whats app|insta|dm\b|e-?mail|mail\b|message|msg|text (?:him|her|them|my|to)|send|ship|publish|design|prepare|compose|draft|"
                       r"\bpage\b|\btell \w+|\bask \w+|\bping\b|\bdrop \w+|\blet \w+ know|\binform\b|\bnotify\b|\bshoot\b|\bwish\b|\bcongratulate)", re.I)
QUESTION = re.compile(r"^(?:how|what|why|which|where|who|when|is|are|does|do you|can you tell|explain|tell me|define|describe)\b", re.I)


def repair(text):
    """Fix typos by snapping each word to the nearest command word (only clear slips; real words are left alone)."""
    out, changed = [], False
    for w in text.split():
        core = re.sub(r"[^\w]", "", w).lower()
        fix = None
        if len(core) >= 5 and core not in VOCAB:
            m = difflib.get_close_matches(core, VOCAB, n=1, cutoff=0.82)
            if m and abs(len(m[0]) - len(core)) <= 2:
                fix = m[0]
        elif len(core) == 4 and core not in VOCAB and core not in _FIX_SKIP:
            m = difflib.get_close_matches(core, ["make", "send", "text", "mail", "call", "open", "play", "tell"], n=1, cutoff=0.7)
            if m and core[0] == m[0][0] and core not in ("make", "mark", "male", "made", "tell", "tall", "will", "well", "told", "tent", "past", "list", "plan", "pay"):
                fix = m[0]
        elif len(core) == 3 and core in ("mak", "mke", "sen", "snd", "mal", "mai"):
            fix = {"mak": "make", "mke": "make", "sen": "send", "snd": "send", "mal": "mail", "mai": "mail"}[core]
        if fix:
            w, changed = w.replace(re.sub(r"[^\w]", "", w), fix), True
        out.append(w)
    return " ".join(out), changed


PROMPT = """You decide what a user wants their desktop assistant to DO. Read the whole message, ignore exact wording and typos.
Reply with ONLY JSON: {"task":"presentation|website|message|email|chat","who":"","text":"","topic":"","slides":0,"style":"","channel":""}
- presentation: they want slides / a ppt / a deck / something to present or pitch. topic = what it is about (keep "my project" if they just say that), slides = number if given else 0, style = any look words (classy, dark, luxury, simple...).
- website: they want a site / web page / landing page / portfolio built. topic, style as above.
- message: they want a chat message sent (WhatsApp / text / DM / Instagram). who = recipient name(s), text = the exact message to send, channel = whatsapp|instagram.
- email: they want an email written or sent. who = recipient, topic = what it should say.
- chat: anything else, including questions ABOUT these things, general talk, advice, explanations, or unclear requests.
Only choose a task when they are asking you to produce or send it NOW.
Recent conversation (context): %s
Message: %s"""


def _json(raw):
    m = re.search(r"\{.*\}", raw, re.S)
    return json.loads(m.group(0)) if m else {}


def read_task(brain, text, history=None, timeout_models=True):
    ctx = " | ".join(("%s: %s" % (m.get("role", "?"), str(m.get("content", ""))[:160])) for m in (history or [])[-4:]) or "none"
    msgs = [{"role": "system", "content": "You classify requests. JSON only."}, {"role": "user", "content": PROMPT % (ctx, text[:600])}]
    raw = "".join(e[1] for e in brain.stream(msgs, num_predict=150, cloud_model=cfg.CLOUD_CHAT_MODEL) if e[0] == "text")
    return _json(raw)


def to_intents(d, original):
    t = (d.get("task") or "chat").lower()
    topic = (d.get("topic") or "").strip() or "my project"
    style = (d.get("style") or "").strip()
    if t == "presentation":
        n = int(d.get("slides") or 0)
        return [I("deck", text="make a %s%spresentation about %s" % ((style + " ") if style else "", ("%d slide " % n) if n else "", topic))]
    if t == "website":
        return [I("site", text="make a %swebsite for %s" % ((style + " ") if style else "", topic))]
    if t == "message" and d.get("who") and d.get("text"):
        ch = "ig" if str(d.get("channel", "")).lower().startswith(("insta", "ig")) else "msg"
        return [I(ch, who=str(d["who"]).strip().lower(), text=str(d["text"]).strip())]
    if t == "email" and d.get("who"):
        return [I("mail", who=str(d["who"]).strip().lower(), topic=str(d.get("topic") or "").strip(), raw=original.lower())]
    return None


def interpret(brain, text, route_fn, ctx, history=None):
    """-> list of Intents or None (None = normal chat)."""
    fixed, changed = repair(text)
    if changed:
        got = route_fn(fixed, ctx)
        if got:
            print("understood after typo repair: %r" % fixed)
            return got
    if len(text.split()) < 3 or QUESTION.match(text.strip()) or not TASKWORDS.search(fixed):
        return None
    if not brain.cloud_on():
        return None                                         # a small local model is too slow for this; the router already tried
    try:
        d = read_task(brain, fixed, history)
        got = to_intents(d, fixed)
        if got:
            print("understood task %r from: %r" % (d.get("task"), text))
        return got
    except Exception as e:
        print("task reading skipped:", repr(e)[:80])
        return None
