"""aura_plugins.py - instant answers + drop-in plugins.

Anything matched here is answered in milliseconds with no LLM, so small talk can never be slow or fail.

ADD YOUR OWN: create a .py file in the  plugins/  folder:

    # plugins/coin.py
    import random
    PATTERNS = [
        (r"flip a coin", lambda m, ctx: random.choice(["Heads!", "Tails!"])),
    ]

A handler gets (regex_match, ctx) and returns a string, a list of strings (one is picked at random) or None to pass.
Restart AURA (or say "reload plugins") to load new files.
"""
import datetime
import importlib.util
import random
import re
import traceback
from pathlib import Path

import aura_config as cfg

PLUGIN_DIR = Path(__file__).resolve().parent / "plugins"
_extra = []          # (compiled regex, handler, source)
llm_ready = lambda: False   # the engine sets this: canned small talk is skipped only while the language model is reachable


def _pick(x):
    return random.choice(x) if isinstance(x, (list, tuple)) else x


def _clock(m, ctx):
    return datetime.datetime.now().strftime("It's %I:%M %p.").replace("It's 0", "It's ")


def _date(m, ctx):
    d = datetime.datetime.now()
    return "Today is %s, %s %d." % (d.strftime("%A"), d.strftime("%B"), d.day)


JOKES = [
    "Why do programmers prefer dark mode? Because light attracts bugs! Haha.",
    "I told my computer I needed a break. Now it won't stop sending me Kit-Kat ads. Hehe.",
    "Why did the scarecrow get promoted? He was outstanding in his field! Haha.",
    "There are ten kinds of people: those who understand binary, and those who don't. Hehe.",
    "I would tell you a UDP joke, but you might not get it. Haha.",
    "Why was the laptop cold? It left its Windows open! Hehe.",
    "A SQL query walks into a bar, goes up to two tables and asks: can I join you? Haha!",
    "Why don't skeletons fight each other? They don't have the guts. Hehe.",
]

_BUILT = [
    (r"(?:hello|hi|hey|yo|hii+|namaste|hello there|hi there)", ["Hey %s! What's up?" % cfg.OWNER, "Hi you! I'm all ears.", "Hello, %s! What are we doing?" % cfg.OWNER]),
    (r"good morning", ["Good morning, %s! Did you sleep okay?" % cfg.OWNER, "Morning, you! Let's make today a good one."]),
    (r"good afternoon", ["Good afternoon! What shall we do?", "Hey, good afternoon!"]),
    (r"good evening", ["Good evening! How can I help?", "Hey, good evening!"]),
    (r"good night|night night", ["Good night, %s. Sleep well, okay? You did great today." % cfg.OWNER, "Night night! Sweet dreams. Rest well."]),
    (r"how are you(?: doing| today)?|how're you|how r u|what's up|whats up|sup", [
        "I'm doing great, thanks for asking! How about you?", "Feeling sharp and ready! What are we doing today?",
        "Pretty good! Ready to help."]),
    (r"i(?:'m| am) (?:good|fine|great|okay|ok|doing well|doing great)", ["That's great to hear!", "Nice! Glad you're good."]),
    (r"(?:thanks|thank you|thank you so much|thanks a lot|thx|ty)(?: aura)?", ["Anytime!", "You're welcome!", "Happy to help!"]),
    (r"(?:sorry|my bad|oops)(?: aura)?", ["No worries at all!", "It's totally fine."]),
    (r"(?:good job|well done|nice work|great job|awesome|you(?:'re| are) (?:awesome|amazing|great|the best|smart|cool|good))", [
        "Aww, thank you! That made my day!", "Thanks! You're pretty awesome yourself!", "Hehe, thank you! I try my best!"]),
    (r"(?:i love you|love you)(?: aura)?", ["Aww, you're so sweet, %s. I really enjoy talking with you." % cfg.OWNER, "Hehe, you're making me blush! You're really special to me."]),
    (r"(?:who are you|what are you|what is your name|what's your name|whats your name|tell me about yourself)", [
        "I'm AURA, your personal desktop assistant. I can open apps, search, play music, write emails, read your screen, and chat."]),
    (r"(?:who made you|who built you|who created you|who is your (?:creator|owner|maker)|who programmed you)", [
        "I was built by %s. He's my creator, and I'm pretty proud of that!" % cfg.OWNER]),
    (r"(?:what can you do|what are your features|what are your abilities|help me|help)", [
        "Lots! I can open any app, search and play on YouTube, write and send emails and WhatsApp messages, call your contacts, set timers, read your screen, control your mouse with hand gestures, and answer questions."]),
    (r"(?:introduce yourself|introduce yourself to (?:my )?(?:friends|everyone|them|the guys|the class)|say hi to (?:my )?(?:friends|everyone|them))", [
        "Hello everyone! I'm AURA, a personal assistant built by %s. I can open apps, search, play music, write emails, read the screen, and even be controlled with hand gestures. Nice to meet you all!" % cfg.OWNER]),
    (r"(?:are you (?:there|listening|awake|online|ready)|can you hear me|do you hear me|hello are you there)", ["Right here! Loud and clear.", "Yep, I'm listening!", "Always. What do you need?"]),
    (r"(?:tell me a joke|say a joke|make me laugh|another joke|one more joke|joke)", JOKES),
    (r"(?:flip a coin|toss a coin|heads or tails)", lambda m, c: random.choice(["Heads!", "Tails!"])),
    (r"(?:roll (?:a )?(?:dice|die))", lambda m, c: "You rolled a %d!" % random.randint(1, 6)),
    (r"(?:pick a number|random number)(?: between (\d+) and (\d+))?", lambda m, c: "How about %d?" % (
        random.randint(int(m.group(1)), int(m.group(2))) if m.group(1) and int(m.group(1)) < int(m.group(2)) else random.randint(1, 100))),
    (r"(?:what(?:'s| is) the time|what time is it|tell me the time|current time|time (?:now|please))", _clock),
    (r"(?:what(?:'s| is) the date|what(?:'s| is) today(?:'s date)?|what day is it|today's date|current date)", _date),
]
_compiled = [(re.compile(r"^(?:%s)$" % p, re.I), h, "built-in") for p, h in _BUILT]


def load_plugins(log=print):
    """(Re)load every plugins/*.py file. A broken plugin is skipped, never fatal."""
    _extra.clear()
    PLUGIN_DIR.mkdir(exist_ok=True)
    n = 0
    for f in sorted(PLUGIN_DIR.glob("*.py")):
        if f.name.startswith("_"):
            continue
        try:
            spec = importlib.util.spec_from_file_location("aura_plugin_" + f.stem, f)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            for pat, handler in getattr(mod, "PATTERNS", []):
                _extra.append((re.compile(r"^(?:%s)$" % pat, re.I), handler, f.name))
                n += 1
        except Exception:
            log("Plugin %s failed to load: %s" % (f.name, traceback.format_exc(limit=1).strip().splitlines()[-1]))
    return n


def _clean(text):
    t = text.lower().strip()
    t = re.sub(r"[^\w\s'’]", " ", t).replace("’", "'")
    t = re.sub(r"^(?:(?:hey|hi|ok|okay|yo)\s+)?(?:aura\s+)?(?:(?:please|kindly)\s+)?", "", t)
    t = re.sub(r"\s+(?:please|aura|for me)$", "", t)
    return re.sub(r"\s+", " ", t).strip()


def match(text, ctx=None):
    """-> reply string or None. User plugins are tried first so they can override built-ins."""
    t = _clean(text)
    if not t:
        return None
    for rx, handler, src in _extra + _compiled:
        m = rx.match(t)
        if m:
            if cfg.THINK and src == "built-in" and not callable(handler) and llm_ready():
                continue                          # canned small talk: the language model answers it for real (it knows you and the mood)
            try:
                r = handler(m, ctx) if callable(handler) else handler
                r = _pick(r)
                if r:
                    return r
            except Exception:
                traceback.print_exc()
    return None
