"""aura_router.py - the instant, no-LLM command brain.

route(text, ctx) -> list[Intent] | None
    * list  : fully understood; execute directly (milliseconds, no model call)
    * None  : not a command we know; hand it to the LLM

Pure functions only (no OS access) so every rule can be unit-tested.
This one table-driven file replaces ~600 lines of duplicated regex that lived
in three different UI scripts.
"""
import re
import time
from dataclasses import dataclass, field

from aura_tables import FOLDERS, SEARCH_SITE_WORDS, SETTINGS, SITE_ALIASES, SITES
from aura_utils import parse_duration, replace_number_words, spoken_math


@dataclass
class Intent:
    kind: str
    args: dict = field(default_factory=dict)

    def get(self, key, default=None):
        return self.args.get(key, default)

    def __repr__(self):
        return "Intent(%s, %s)" % (self.kind, self.args)


@dataclass
class Ctx:
    """Tiny short-term memory so follow-ups like 'open it' or 'search there' work."""
    last_kind: str = ""
    last_site: str = ""
    last_url: str = ""
    last_target: str = ""
    last_intent: Intent = None
    last_reply: str = ""
    source: str = "voice"          # "voice" | "text"
    file_plan: object = None       # pending file-cleanup plan waiting for yes / no
    last_code_t: float = 0.0       # when AURA last built / edited a coding project (so "add a score to it" knows what "it" is)


def I(kind, **args):
    return Intent(kind, args)


# ---------------------------------------------------------------- normalisation
_LEAD = re.compile(r"^(?:(?:hey|hi|ok|okay|yo)\s+)?(?:aura\s+)?(?:(?:please|kindly)\s+)?"
                   r"(?:(?:can|could|would|will)\s+you\s+)?(?:(?:i|we)\s+(?:want|need|wanna|would like|'d like|have)\s+(?:you\s+)?to\s+)?(?:let's\s+|lets\s+)?(?:(?:please|kindly)\s+)?(?:just\s+)?", re.I)
_TRAIL = re.compile(r"\s+(?:please|for me|right now|now|quickly|thanks|thank you)$", re.I)
_CANON = (("chat gpt", "chatgpt"), ("vs code", "vscode"), ("you tube", "youtube"), ("g mail", "gmail"),
          ("whats app", "whatsapp"), ("what's app", "whatsapp"), ("note pad", "notepad"),
          ("power point", "powerpoint"), ("file manager", "file explorer"), ("stack overflow", "stackoverflow"))


# speech-to-text often mangles "YouTube": "you tube", "u tube", "youtub", "you to", "you two", "utube"
_SITE_FUZZ = re.compile(r"(?:(?<=\bon)|(?<=\bin)|(?<=\bat)|(?<=\bopen)|(?<=\bsearch)|(?<=\bwatch)|(?<=\bplay))\s+"
                        r"(?:you ?tube|u ?tube|you ?tub|youtub|yutube|you ?too|you ?to|you ?two|u ?2|you ?tv)\b(?!\w)")


def normalize(raw):
    """-> (t, core): t = lowercase canonical text for matching, core = original-case text
    with the polite filler removed (used where case matters: notes, dictation)."""
    s = raw.strip().replace("’", "'")
    s = _LEAD.sub("", s, count=1)
    while True:
        n = _TRAIL.sub("", s)
        if n == s:
            break
        s = n
    core = s.strip().rstrip(".!?,")
    if not core:
        core = raw.strip().rstrip(".!?,")
    t = re.sub(r"[^\w\s\u0900-\u097F'.:/+\-*%^()@]", " ", core.lower())
    t = re.sub(r"\s+", " ", t).strip(" .")
    for a, b in _CANON:
        t = t.replace(a, b)
    t = _SITE_FUZZ.sub(" youtube", t)
    t = re.sub(r"\s*\bdot (com|in|org|net|io|ai|co|dev)\b", r".\1", t)
    return t, core


_SPLIT = re.compile(
    r"\s*(?:,\s*)?\b(?:and then|and|then|after that|also)\b\s+(?=(?:open|launch|start|search|google|play|watch|close|"
    r"type|write|scroll|switch|minimi[sz]e|maximi[sz]e|volume|mute|unmute|pause|resume|new|next|previous|take|go|"
    r"click|set|lock|press|copy|paste|save|zoom|refresh|reload)\b)", re.I)

# ---------------------------------------------------------------- tables
_SAY = {
    "hello": "Hello!", "hi": "Hi there!", "hey": "Hey!", "good morning": "Good morning!",
    "good afternoon": "Good afternoon!", "good evening": "Good evening!", "good night": "Good night!",
    "thanks": "Anytime.", "thank you": "Anytime.", "who are you": "I'm AURA, your desktop assistant.",
    "what is your name": "I'm AURA.", "what's your name": "I'm AURA.", "introduce yourself":
        "I'm AURA. I listen, see your screen, and control your computer.",
    "are you there": "Always.", "test": "Loud and clear.", "testing": "Loud and clear.",
}

_HOTKEYS = [
    (r"(?:open |create |make )?(?:a )?new tab", ("ctrl", "t"), "New tab."),
    (r"(?:close|shut)(?: the| this| current)?(?: browser)? (?:tab|page)", ("ctrl", "w"), "Closed the tab."),
    (r"(?:reopen|restore|undo close)(?: the)?(?: last| closed)? tab|reopen closed tab", ("ctrl", "shift", "t"), "Reopened."),
    (r"(?:go to |switch to )?(?:the )?next tab|tab right", ("ctrl", "tab"), "Next tab."),
    (r"(?:go to |switch to |go back to )?(?:the )?(?:previous|prev|last) tab|tab left", ("ctrl", "shift", "tab"), "Previous tab."),
    (r"(?:focus |open |select |go to )(?:the )?(?:address|search|url) bar", ("ctrl", "l"), "Address bar."),
    (r"(?:refresh|reload)(?: the)?(?: page| tab)?", ("f5",), "Refreshing."),
    (r"go back|navigate back|previous page", ("alt", "left"), "Back."),
    (r"go forward|navigate forward|next page", ("alt", "right"), "Forward."),
    (r"(?:open |create |make )?(?:a )?new window", ("ctrl", "n"), "New window."),
    (r"(?:open )?(?:an? )?(?:incognito|private)(?: window| tab| mode)?", ("ctrl", "shift", "n"), "Private window."),
    (r"(?:exit )?full ?screen", ("f11",), "Toggled full screen."),
    (r"zoom in", ("ctrl", "="), "Zooming in."),
    (r"zoom out", ("ctrl", "-"), "Zooming out."),
    (r"reset zoom|actual size", ("ctrl", "0"), "Zoom reset."),
    (r"(?:show|go to) (?:the )?(?:desktop|home screen)|minimi[sz]e (?:all|everything)", ("win", "d"), "Showing the desktop."),
    (r"(?:switch|change|next) window|alt tab", ("alt", "tab"), "Switched."),
    (r"task view|show (?:all )?windows|overview", ("win", "tab"), "Task view."),
    (r"snap(?: this| the)?(?: window)? left|move(?: this| the)? window left", ("win", "left"), "Snapped left."),
    (r"snap(?: this| the)?(?: window)? right|move(?: this| the)? window right", ("win", "right"), "Snapped right."),
    (r"close(?: the| this| current)? (?:window|app|application|program)", ("alt", "f4"), "Closed the window."),
    (r"(?:open )?(?:the )?start menu", ("win",), "Start menu."),
    (r"(?:open )?(?:the )?clipboard history", ("win", "v"), "Clipboard history."),
    (r"(?:open )?(?:the )?emoji (?:picker|panel|keyboard)", ("win", "."), "Emoji picker."),
]
_HOTKEYS = [(re.compile(p), k, s) for p, k, s in _HOTKEYS]

_ORD = {"first": 1, "1st": 1, "top": 1, "second": 2, "2nd": 2, "third": 3, "3rd": 3,
        "fourth": 4, "4th": 4, "fifth": 5, "5th": 5}

_WRITER = None


def _writer():
    global _WRITER
    if _WRITER is None:
        try:
            import aura_writer
            _WRITER = aura_writer
        except Exception:
            _WRITER = False
    return _WRITER or None


# ---------------------------------------------------------------- helpers
def _volume(t):
    t2 = replace_number_words(t)
    if re.fullmatch(r"(?:un)?mute(?: (?:the )?(?:volume|sound|audio|speakers|computer|pc|laptop))?", t2):
        return I("volume", action="mute")
    if re.fullmatch(r"(?:max|maximum|full) volume|volume (?:to )?(?:max|maximum|full)", t2):
        return I("volume", action="set", level=100)
    m = re.fullmatch(r"(?:set |change |put |turn )?(?:the )?(?:volume|sound)(?: level)?(?: to| at)? (\d{1,3})(?: percent| %|%)?", t2)
    if m:
        return I("volume", action="set", level=min(100, int(m.group(1))))
    word = amt = None
    for pat in (r"(?:turn|make|put)(?: it| the volume| the sound| the music| the audio)? (up|down|louder|quieter|softer)(?: a (bit|little|lot))?",
                r"(?:volume|sound) (up|down)(?: a (bit|little|lot))?",
                r"(louder|quieter|softer)()",
                r"(increase|raise|decrease|lower|reduce)(?: the)? (?:volume|sound)(?: by (\d+))?"):
        m = re.fullmatch(pat, t2)
        if m:
            word, amt = m.group(1), m.group(2)
            break
    if not word:
        return None
    step = 10
    if amt == "bit" or amt == "little":
        step = 6
    elif amt == "lot":
        step = 25
    elif amt and amt.isdigit():
        step = int(amt)
    up = word in ("up", "louder", "increase", "raise")
    return I("volume", action="up" if up else "down", step=step)


def _scroll(t):
    if not (t.startswith("scroll") or re.fullmatch(r"page (?:up|down)", t)):
        return None
    t2 = replace_number_words(t)
    if re.search(r"\b(?:top|beginning)\b", t2):
        return I("scroll", direction="top")
    if re.search(r"\b(?:bottom|end)\b", t2):
        return I("scroll", direction="bottom")
    m = re.search(r"\b(up|down)\b", t2)
    if not m:
        return None
    amt = 5
    n = re.search(r"\b(\d+)\b", t2)
    if n:
        amt = int(n.group(1))
    elif re.search(r"\b(?:lot|far|much)\b", t2):
        amt = 15
    elif re.search(r"\b(?:bit|little|slightly)\b", t2):
        amt = 3
    elif t2.startswith("page"):
        amt = 10
    return I("scroll", direction=m.group(1), amount=amt)


def _timer(t, core):
    t2 = replace_number_words(t)
    if re.fullmatch(r"(?:cancel|stop|clear|delete)(?: all| the| my)?(?: timers?| alarms?| reminders?)", t2):
        return I("timer_cancel")
    m = re.fullmatch(r"remind me (?:in|after) (.+?) (?:to|that|about) (.+)", t2)
    if m:
        secs = parse_duration(m.group(1))
        return I("timer", seconds=secs, label=m.group(2)) if secs else None
    m = re.fullmatch(r"remind me (?:to|that|about) (.+?) (?:in|after) (.+)", t2)
    if m:
        secs = parse_duration(m.group(2))
        return I("timer", seconds=secs, label=m.group(1)) if secs else None
    m = re.fullmatch(r"(?:set |start |create )?(?:a |an )?(?:(.*?) )?(?:timer|alarm|countdown)(?: for| of| in)?(?: (.+))?", t2)
    if m:
        secs = parse_duration(m.group(2) or m.group(1) or "")
        if secs:
            return I("timer", seconds=secs, label="")
    return None


def _strip_target(x):
    x = re.sub(r"\s+(?:app|application|website|site|page|folder|directory|program|window|settings page)$", "", x).strip()
    return x


def _open(t):
    m = re.fullmatch(r"(?:open|launch|start|run|go to|visit|take me to|navigate to|show me|bring up|pull up|fire up|load)"
                     r"\s+(?:the |my |a |an )?(.+)", t)
    if not m:
        return None
    target = m.group(1).strip()
    if re.fullmatch(r"(?:it|that|there|that site|that website|the site|the website|this)", target):
        return I("open_last")
    browser = None
    mb = re.fullmatch(r"(.+?)\s+(?:on|in|with|using)\s+(?:the )?(chrome|google chrome|edge|microsoft edge|firefox|brave)", target)
    if mb:
        target, browser = mb.group(1).strip(), mb.group(2)
    target = _strip_target(target)
    return I("open", target=target, browser=browser) if target else None


def _search(t, core, ctx):
    m = re.fullmatch(r"(?:search|find|look up|lookup|google|bing|browse)(?: for| about| up| on)?\s+(.+)", t)
    if not m:
        return None
    q = m.group(1).strip()
    mf = re.fullmatch(r"(?:there|on it|on that|here)(?: for)?\s+(.+)", q)
    if mf and ctx and ctx.last_site:
        return I("search", query=mf.group(1).strip(), site=ctx.last_site)
    site = "google"
    ms = re.fullmatch(r"(.+?)\s+(?:on|in|at|using|from)\s+(?:the )?(%s)" % SEARCH_SITE_WORDS, q)
    if ms:
        q, site = ms.group(1).strip(), ms.group(2).replace(" ", "")
        site = SITE_ALIASES.get(ms.group(2), site)
    q = re.sub(r"\s+(?:on the web|on the internet|online)$", "", q).strip()
    if site == "google" and not ms:
        mk = re.fullmatch(r"(?:youtube|you tube)\s+(?:for\s+)?(.+)|(.+?)\s+(?:on|in)\s+(?:you ?tube|u ?tube)", q)
        if mk:
            q, site = (mk.group(1) or mk.group(2)).strip(), "youtube"
    if t.startswith("find") and not ms and re.match(r"(?:my |the )?(?:file|files|folder|document)", q):
        return None
    return I("search", query=q, site=site) if q else None


def _play(t, ctx):
    m = re.fullmatch(r"(?:play|open|select|click|choose|watch)(?: the)? (first|second|third|fourth|fifth|1st|2nd|3rd|4th|5th|top)"
                     r"(?: one| video| result| link)?(?: on (?:the )?(?:screen|page))?", t)
    if m and (re.search(r"video|result|link|one", t) or (ctx and ctx.last_kind in ("search", "play"))):
        return I("pick", n=_ORD[m.group(1)])
    m = re.fullmatch(r"(?:play|watch|stream|put on|listen to)\s+(?:some |the |a |an |my )?(.+?)"
                     r"(?:\s+(?:on|in|from|using)\s+(youtube music|youtube|spotify))?", t)
    if m:
        svc = (m.group(2) or "youtube").replace(" music", "")
        return I("play", query=m.group(1).strip(), service=svc)
    return None


# ---------------------------------------------------------------- single-command router
def _single(t, core, ctx):
    if not t:
        return None

    # ---- instant canned answers
    if t in _SAY:
        return I("say", text=_SAY[t])
    if re.fullmatch(r"(?:what(?:'s| is)? (?:the )?(?:current )?time|what time is it(?: now)?|current time|time|tell me the time|what's the time)", t):
        return I("time")
    if re.fullmatch(r"(?:what(?:'s| is)? (?:the )?(?:today's |current )?date(?: today)?|what day is (?:it|today)|today's date|current date|date|which day is it)", t):
        return I("date")

    # ---- timers/reminders first ("stop timer" must not hit plain 'stop')
    it = _timer(t, core)
    if it:
        return it

    # ---- media
    if re.fullmatch(r"(?:pause|resume|continue|play|stop)(?: the| my)?(?: music| song| video| media| playback| audio| track)?"
                    r"|(?:pause|resume) it", t) and t not in ("stop", "play"):
        return I("media", action="playpause")
    if t == "play":
        return I("media", action="playpause")
    if re.fullmatch(r"(?:next|skip)(?: the| this)?(?: song| track| video)?|play next(?: song| track)?", t):
        return I("media", action="next")
    if re.fullmatch(r"(?:previous|prev|last)(?: the)? (?:song|track)|go back a song|play previous(?: song| track)?|previous", t):
        return I("media", action="prev")
    it = _volume(t)
    if it:
        return it

    # ---- websites: "make a website for my project", "build me a landing page"
    if (re.search(r"\b(?:mak\w{0,2}|made|cre\w{2,5}|build|gen\w{3,7}|design|develop|code|produce|do|need|want|wanna|prep\w+)\b", t)
            and re.search(r"\b(?:website|web ?site|web ?page|landing page|homepage|home page|portfolio site|portfolio)\b", t)
            and not re.match(r"(?:how|what|why|which|where|who|when)\b|(?:can|could) (?:i|we)\b|explain|teach|tell me how|show me how|open\b|go to\b", t)):
        return I("site", text=t)

    # ---- presentations: "make a 3D ppt", "i need a presentation on X", "do the slides for my project"...
    _NOUN = (r"\b(?:ppts?|p\.? ?p\.? ?t|pee pee tee|pptx|power ?point|presentations?|presenta\w+|slide ?show|slides|slide deck|deck)\b")
    if (re.search(r"\b(?:mak\w{0,2}|made|cre\w{2,5}|build|gen\w{3,7}|prep\w+|design|produce|do|write|give me|get me|need|want|wanna)\b", t) and re.search(_NOUN, t)
            and not re.match(r"(?:how|what|why|which|where|who|when)\b|(?:can|could) (?:i|we)\b|explain|teach|tell me how|show me how", t)):
        return I("deck", text=t)

    # ---- voice
    m = re.fullmatch(r"(?:change|switch|set|use|make)(?: your| the| my)?(?: voice| accent)?(?: to| into)?(?: the)? (\w+)(?: voice| accent)?|"
                     r"(?:speak|talk)(?: in| with)(?: a| an| the)? (\w+)(?: voice| accent)?|(?:change|switch) (?:your |the )?voice", t)
    if m:
        from aura_tts import VOICE_PRESETS
        name = (m.group(1) or m.group(2) or "").lower()
        if name in VOICE_PRESETS:
            return I("voice_set", name=name)
        if re.fullmatch(r"(?:change|switch) (?:your |the )?voice", t):
            return I("voice_set", name="next")
    if re.fullmatch(r"reload plugins?|refresh plugins?", t):
        return I("reload_plugins")

    # ---- stop / sleep / modes
    if re.fullmatch(r"stop|quiet|be quiet|shut up|cancel|never ?mind|enough|stop talking|stop speaking|that's enough|silence", t):
        return I("stop")
    if re.fullmatch(r"(?:exit|quit|close|shut ?down|terminate) aura", t):
        return I("quit_app")
    if re.fullmatch(r"go to sleep|go sleep|sleep aura|sleep|stop listening|deactivate(?: aura)?|goodbye|bye|bye bye", t):
        return I("sleep")
    if re.fullmatch(r"always listen|listen all the time|listen to everything|listen to every ?thing i say", t):
        return I("mode", mode="lockin")
    if re.fullmatch(r"no wake ?word|(?:stop|don't|do not) need (?:to say )?(?:the )?wake ?word", t):
        return I("mode", mode="casual")
    if re.fullmatch(r"(?:(?:enable|turn on|start|activate|switch to|go to|enter|engage) )?(?:the )?(?:lock ?in|locked ?in|direct)(?: listening)? mode|"
                    r"(?:(?:enable|turn on|activate|switch to|go to|enter|engage) )?lock ?in|direct listening", t):
        return I("mode", mode="lockin")
    if re.fullmatch(r"(?:(?:enable|turn on|start|activate|switch to|go to|enter|back to) )?(?:the )?(?:casual|normal|chill|relaxed?|auto|smart)(?: listening)? mode|"
                    r"(?:(?:switch|go|back) to )?(?:casual|normal) listening|(?:(?:switch|go|back) to )casual|casual", t):
        return I("mode", mode="casual")
    if re.fullmatch(r"(?:disable|turn off|stop|deactivate) direct (?:listening|mode)|(?:switch to )?wake ?word mode|switch to wake word", t):
        return I("mode", mode="wake")
    m = re.fullmatch(r"(start|enable|turn on|activate|begin|launch|open|run|switch to|go to|stop|disable|turn off|deactivate|end|exit|close|quit)"
                     r"(?: the| my)? (?:vision|gestures?|hand|hands|hand gestures?)(?: control| tracking| mode)*(?: on| off)?", t)
    if m:
        return I("gestures", on=m.group(1) in ("start", "enable", "turn on", "activate", "begin", "launch", "open", "run", "switch to", "go to"))
    if re.fullmatch(r"(?:vision|gesture|hand) mode(?: on)?", t):
        return I("gestures", on=True)
    if re.fullmatch(r"(?:vision|gesture|hand) mode off", t):
        return I("gestures", on=False)

    # ---- power
    m = re.fullmatch(r"(?:please )?(shut ?down|power off|power down|turn off|switch off|restart|reboot)"
                     r"(?: the| my)? (?:laptop|pc|computer|system|machine|windows)(?: now)?", t)
    if m:
        return I("power", action="restart" if m.group(1) in ("restart", "reboot") else "shutdown")
    if re.fullmatch(r"(?:shut ?down|restart|reboot)(?: now)?", t):
        return I("power", action="restart" if t.startswith(("restart", "reboot")) else "shutdown")
    if re.fullmatch(r"(?:cancel|abort|stop|undo)(?: the)? (?:shut ?down|restart|reboot)", t):
        return I("power_cancel")

    # ---- math (exact, instant)
    m = re.fullmatch(r"(?:what(?:'s| is)|calculate|compute|how much is|solve)\s+(.+)", t)
    if m:
        ans = spoken_math(m.group(1))
        if ans is not None:
            return I("say", text="That's %s." % ans)

    # ---- repeat / again
    if re.fullmatch(r"say that again|repeat that|what did you say|repeat it|repeat", t):
        return I("repeat_speech")
    if re.fullmatch(r"do it again|again|one more time|same again|do that again", t):
        return I("again")

    # ---- sing / music mode: only react after "Aura"
    if re.fullmatch(r"(?:sing|singing|music|party|quiet|silent|focus|do not disturb|dnd) mode(?: on)?|(?:turn on|start|enable|activate) (?:sing|singing|music|party|quiet|silent) mode|"
                    r"i(?:'m| am) (?:going to|gonna) sing|don'?t (?:react|listen|respond) (?:to me|unless i say aura)|ignore me|only (?:listen|react|respond) (?:when i say|to) aura", t):
        return I("strict", on=True)
    if re.fullmatch(r"(?:(?:sing|singing|music|party|quiet|silent|focus|normal|dnd) mode off)|(?:turn off|stop|disable|exit|end) (?:sing|singing|music|party|quiet|silent|focus) mode|"
                    r"normal mode|listen normally|i(?:'m| am) done(?: singing)?|stop ignoring me", t):
        return I("strict", on=False)

    # ---- window / startup
    if re.fullmatch(r"(?:hide|minimi[sz]e|close)(?: the)? aura(?: window)?|(?:go to|run in|stay in|move to) (?:the )?background|run in (?:the )?tray|go to (?:the )?tray", t):
        return I("ui", action="hide")
    if re.fullmatch(r"(?:show|open|bring up|bring back|unhide|maximi[sz]e)(?: the)? aura(?: window)?|show yourself|come back", t):
        return I("ui", action="show")
    m = re.fullmatch(r"(?:(?:enable|turn on|add|set|start|run)(?: aura)?|(stop|disable|turn off|remove|don't|do not|dont))"
                     r"(?: aura)?(?: from)? (?:auto ?start|(?:at|on|with|when) (?:start ?up|windows(?: starts?| start ?up)?|boot|login|log in|sign in)|"
                     r"(?:starting|launching|running) (?:at|on|with|when) (?:start ?up|windows(?: starts?| start ?up)?|boot|login))", t)
    if m:
        return I("autostart", on=not m.group(1))

    # ---- voice profile
    if re.fullmatch(r"(?:learn|enroll|register|remember|record|save|train)(?: to recogni[sz]e)? my voice|(?:set up|setup) (?:my )?voice(?: lock| profile)?", t):
        return I("voice_enroll")
    if re.fullmatch(r"(?:forget|delete|remove|reset|clear) my voice(?: profile| lock)?", t):
        return I("voice_forget")
    m = re.fullmatch(r"(?:turn |switch )?(on|off|enable|disable) (?:the )?voice lock|voice lock (on|off)", t)
    if m:
        return I("voice_lock", on=(m.group(1) or m.group(2)) in ("on", "enable"))

    # ---- communication: mail / whatsapp / call / send
    if re.fullmatch(r"(?:yes |ok |okay )?(?:go ahead and )?send(?: it| that| the (?:mail|email|message|draft))?(?: now)?|confirm send", t):
        return I("send_pending")
    if re.fullmatch(r"(?:discard|delete|cancel|drop)(?: the| that| this)? (?:draft|mail|email|message)", t):
        return I("discard")
    if re.fullmatch(r"(?:open|show|edit)(?: my)? contacts(?: list| file)?", t):
        return I("contacts_file")
    m = re.fullmatch(r"(?:add|save)(?: a| new)? contact (.+?) (?:phone|number|mobile)(?: number)? ([\d\s]+?)(?: (?:and )?e-?mail (.+))?", replace_number_words(t))
    if m:
        return I("add_contact", name=m.group(1).strip(), phone=m.group(2).strip(), email=(m.group(3) or "").strip())
    # ---- news (instant, from the always-fresh cache)
    if re.fullmatch(r"(?:what(?:'s| is) )?(?:the )?(?:latest |top |today's )?(?:news|headlines)(?: (?:today|now|please|for today))?|what(?:'s| is) (?:happening|going on)(?: (?:today|now|in the world|out there))?|"
                    r"(?:any|give me|tell me|read(?: me)?|what are) (?:the )?(?:latest |top |today's )?(?:news|headlines)(?: (?:today|now))?|news (?:briefing|update)|brief me|catch me up|what did i miss", t):
        return I("news_brief")

    # ---- mail inbox: check / read / reply
    if re.fullmatch(r"(?:check|read|open|show)(?: me)?(?: my| the)? (?:new |unread |latest )?(?:e-?mails?|mails?|inbox|gmail)(?: please| now| today)?|"
                    r"(?:do i have|have i got|is there|are there)(?: any)?(?: new| unread)?(?: e-?mails?| mails?)(?: for me| today| now)?|any (?:new |unread )?(?:e-?mails?|mails?)(?: for me| today)?|"
                    r"what(?:'s| is| are) (?:in )?my (?:new |unread )?(?:e-?mails?|mails?|inbox)", t):
        return I("mail_check")
    m = re.fullmatch(r"(?:read|open|show|summari[sz]e)(?: me)?(?: the)? (?:(?:last|latest|newest|recent|new) )?(?:e-?mail|mail|message) from (.+)|what did (.+?) (?:e-?mail|mail|write|send) me", t)
    if m:
        return I("mail_read", who=(m.group(1) or m.group(2)).strip())
    m = re.fullmatch(r"reply to (.+?)(?:'s)? (?:e-?mail|mail)(?: (?:and say|saying|with|that|telling (?:him|her|them)(?: that)?)\s+(.+))?|"
                     r"(?:e-?mail|mail) (?:back|reply to) (.+?)(?: (?:and say|saying|with|that)\s+(.+))?", t)
    if m:
        return I("mail_reply", who=(m.group(1) or m.group(3)).strip(), text=(m.group(2) or m.group(4) or "").strip())

    # "text hii to anand on whatsapp" / "send good morning to riya" / "message hello to sam on instagram"
    m = re.fullmatch(r"(?:send(?: an?)?\s+|please\s+)?(?:whats ?app|whatsapp|message|text|msg|dm|send)\s+(?:a\s+)?(?:message\s+)?(.+)\s+to\s+(\w[\w .,&'-]*?)"
                     r"(?:\s+(?:on|in|via|through|over|using)\s+(whats ?app|whatsapp|insta(?:gram)?|ig))?", t)
    if m and m.group(1).strip() not in ("a", "an", "message", "text"):
        txt, who, ch = m.group(1).strip(), m.group(2).strip(), (m.group(3) or "")
        txt = re.sub(r"^(?:saying|that says|that|:)\s+", "", txt).strip().strip("\"'\u201c\u201d").strip()
        return I("ig" if ch.startswith(("insta", "ig")) else "msg", who=who, text=txt)
    if re.fullmatch(r"(?:(?:what(?:'s| is)|show|tell me|check|read)(?: me)?(?: on)?(?: my)? )?(?:my )?(?:calendar|schedule|agenda|meetings?|events?)(?: for)? ?(today|tomorrow|this week|the week)?"
                    r"|what(?:'s| is| do i have)(?: on| happening)?(?: my)?(?: calendar| schedule)? ?(?:for )?(today|tomorrow|this week)|what do i have (today|tomorrow|this week)"
                    r"|do i have (?:any )?(?:meetings?|classes|events?) (today|tomorrow)", t):
        w = re.search(r"tomorrow|this week|the week", t)
        return I("calendar", when="tomorrow" if w and w.group(0) == "tomorrow" else "week" if w else "today")
    if re.fullmatch(r"(?:when(?:'s| is) )?(?:my )?next (?:meeting|class|event|appointment)(?: is)?|what(?:'s| is) next on my (?:calendar|schedule)", t):
        return I("calendar", when="next")
    if re.fullmatch(r"(?:show |open |list )?(?:my )?(?:connected apps|connections|integrations|apps connected|what(?:'s| is| are) (?:you )?connected)", t):
        return I("apps_status")
    if re.fullmatch(r"(?:import|sync|load|connect|get|update|refresh)(?: all)?(?: my| the)?(?: phone)?(?: contacts?| phonebook| phone book| address book)(?: from (?:my )?(?:phone|google|gmail|file))?", t):
        return I("sync_contacts")
    m = re.fullmatch(r"(?:use|switch to|change to|set|make it use|build (?:them )?with)\s+(claude|anthropic|gpt|chatgpt|openai|gemini|google|deepseek|llama|groq|grok|mistral|local|default)(?: model)?"
                     r"(?: for| in| on)? (?:the )?(?:presentations?|ppts?|websites?|sites?|creations?|slides?|decks?)(?: and (?:the )?(?:presentations?|ppts?|websites?|sites?))?", t)
    if m:
        return I("set_create_model", name=m.group(1))
    if re.fullmatch(r"(?:which|what) (?:model|ai) (?:are you using|do you use|is used) for (?:presentations?|ppts?|websites?|creations?)", t):
        return I("set_create_model", name="")
    if re.fullmatch(r"(?:keep|stay|stop)(?: the| my)?(?: laptop| pc| computer| system)?(?: it)? (?:awake|from sleeping)|(?:never|don'?t) (?:let (?:the |my )?(?:laptop|pc|computer) )?sleep|(?:turn on|enable) keep awake", t):
        return I("keep_awake", on=True)
    if re.fullmatch(r"(?:let|allow)(?: the| my)?(?: laptop| pc| computer| system| it)? (?:go to )?sleep(?: again| normally)?|(?:turn off|disable) keep awake", t):
        return I("keep_awake", on=False)
    # ---- instagram DM
    m = (re.fullmatch(r"(?:send(?: an?)?\s+)?(?:instagram|insta|ig)(?: dm| message| msg| text)?(?: to)?\s+(@?[\w. ]+?)\s+(?:saying|that says|that|to say|:)\s+(.+)", t)
         or re.fullmatch(r"(?:dm|message|text|msg)\s+(@?[\w. ]+?)\s+(?:on|in|via|through)\s+(?:instagram|insta|ig)\s*(?:saying|that says|that|to say|:)?\s*(.+)", t)
         or re.fullmatch(r"send\s+(@?[\w. ]+?)\s+(?:a |an )?(?:dm|instagram message|insta message)\s*(?:on (?:instagram|insta|ig) )?(?:saying|that says|that|to say|:)\s+(.+)", t))
    if m:
        return I("ig", who=m.group(1).strip(), text=m.group(2).strip())
    m = (re.fullmatch(r"(?:add|save|set)(?: a| new)?(?: contact)? (.+?) (?:instagram|insta|ig)(?: handle| id| username| account)?(?: is| to)? @?([\w.]+)", t)
         or re.fullmatch(r"(.+?)'s (?:instagram|insta|ig)(?: handle| id| username| account)? is @?([\w.]+)", t))
    if m:
        return I("add_contact", name=m.group(1).strip(), phone="", email="", instagram=m.group(2).strip())

    m = re.fullmatch(r"(?:(?:send|write|compose|draft|create)(?: an?)?\s+)?(?:e-?mail|mail|gmail)(?: message)?(?: to)?\s+(.+?)"
                     r"(?:\s+(?:about|regarding|saying|that|telling (?:him|her|them)(?: that)?|asking(?: (?:him|her|them))?(?: to| for| if)?|"
                     r"for|to say)\s+(.+))?", t)
    if m:
        return I("mail", who=m.group(1).strip(), topic=(m.group(2) or "").strip(), raw=t)
    m = re.fullmatch(r"(?:send(?: an?)?\s+)?(?:whats ?app|whatsapp|message|text|msg|dm)(?: message)?(?: to)?\s+(.+?)"
                     r"\s+(?:saying|that says|that|to say|:)\s+(.+)", t)
    if m:
        return I("msg", who=m.group(1).strip(), text=m.group(2).strip())
    m = re.fullmatch(r"(?:send(?: an?)?\s+)?(?:whats ?app|whatsapp|message|text|msg)(?: message)?(?: to)?\s+(\w.+)", t)
    if m and len(m.group(1).split()) >= 2:
        return I("msg", who="", text=m.group(1).strip())
    m = re.fullmatch(r"(?:make a )?video call(?: to| with)?\s+(.+)|(?:video call|facetime)\s+(.+)", t)
    if m:
        return I("call", who=(m.group(1) or m.group(2)).strip(), video=True)
    m = re.fullmatch(r"(?:make a (?:phone |voice )?call to|call up|call|phone|ring|dial|voice call)\s+(?!me\b)(.+)", t)
    if m and not re.match(r"(?:it|that|this|back)\b", m.group(1)):
        return I("call", who=m.group(1).strip())

    # ---- typing into a named box, dictation, editing keys
    m = re.fullmatch(r"(?:write|type|enter)\s+(.+?)\s+(?:in|into|on|inside)\s+(?:the\s+)?"
                     r"(.+?(?:box|field|bar|textbox|composer|chatgpt|text area|input|prompt|search))", t)
    if m:
        # recover original-case text
        mc = re.match(r"(?:write|type|enter)\s+(.+?)\s+(?:in|into|on|inside)\s+(?:the\s+)?.+$", core, re.I)
        return I("type_into", text=(mc.group(1) if mc else m.group(1)).strip(), target=m.group(2).strip())
    w = _writer()
    if w:
        key = w.KEY_COMMANDS.get(t)
        if key:
            return I("keys", keys=tuple(key))
        if not (ctx and ctx.source == "text" and not re.match(r"(?:type|dictate)\b", t)):
            parsed = w.parse_write_command(core)
            if parsed:
                return I("write", mode=parsed[0], payload=parsed[1])

    # ---- screen reading
    if re.search(r"\b(?:read|read out|read aloud|read out loud)\b.*\b(?:screen|page|window|this|article|text|email|message|document)\b|"
                 r"\bread (?:it|that|this)(?: (?:out|aloud|out loud))?\b", t) and not re.match(r"read (?:me )?(?:a|an|some)\b", t):
        return I("vision", question=core, mode="read")
    if (re.search(r"\b(?:look at|look on|check|see|analy[sz]e|describe|scan|explain|understand)\s+(?:my |the |this |what(?:'s| is) on )?(?:screen|display|monitor|page|window)\b", t)
            or re.search(r"\bwhat(?:'s| is| am i| do you see)\s*(?:on|in|looking at|seeing|watching|written)?\b.*\b(?:screen|display|monitor|page|here)\b", t)
            or re.search(r"\bwhat am i (?:looking at|seeing|doing|working on)\b|\bwhat do you see\b|\bcan you see (?:my|the) screen\b", t)
            or re.search(r"\b(?:summari[sz]e|explain|tell me about)\s+(?:this|the|my|what(?:'s| is) on)\s*(?:page|screen|article|window|tab|email|document|website)?\b", t) and re.search(r"\b(?:this|screen|page|article|window|tab|email|document|website)\b", t)
            or re.fullmatch(r"what is this|what's this|describe this|explain this(?: screen| page)?|what does this (?:say|mean)|what is written here", t)):
        return I("vision", question=core)

    # ---- window / browser hotkeys
    for rx, keys, say in _HOTKEYS:
        if rx.fullmatch(t):
            return I("hotkey", keys=keys, say=say)
    m = re.fullmatch(r"(minimi[sz]e|maximi[sz]e|restore)(?: this| the| current)?(?: window| app)?", t)
    if m:
        return I("winstate", state={"min": "min", "max": "max", "res": "restore"}[m.group(1)[:3]])
    it = _scroll(t)
    if it:
        return it

    # ---- system
    if re.fullmatch(r"(?:what(?:'s| is) (?:my |the )?)?battery(?: level| percentage| percent| status| left)?|how much battery(?: do i have| is left| left)?", t):
        return I("battery")
    if re.fullmatch(r"(?:system|computer|pc|laptop) (?:status|info|information|health|usage)|(?:cpu|ram|memory|disk|storage) (?:usage|status|info)|"
                    r"how much (?:cpu|ram|memory|disk|storage)(?: am i using| is being used| is used| is free)?|how(?:'s| is) my (?:computer|pc|laptop|system)(?: doing)?", t):
        return I("system")
    if re.fullmatch(r"(?:list|show|what)(?: are)?(?: the)?(?: open| running)? (?:windows|apps|applications)(?: are open| are running| do i have open)?|"
                    r"what(?:'s| is) open|which (?:windows|apps) are open", t):
        return I("windows")
    if re.fullmatch(r"what(?:'s| is) (?:the )?(?:active|current|foreground) (?:window|app|application)|what am i (?:working on|doing)|"
                    r"what (?:app|application) am i using", t):
        return I("active")
    if re.fullmatch(r"take (?:a )?screenshot|screenshot|capture (?:the |my )?screen", t):
        return I("screenshot")
    if re.fullmatch(r"lock (?:the |my )?(?:pc|computer|laptop|screen|system|workstation)|lock", t):
        return I("lock")
    m = re.fullmatch(r"(?:what(?:'s| is) the )?weather(?: like)?(?: (?:in|at|for) (.+?))?(?: today| now| right now| outside)?", t)
    if m:
        return I("weather", place=(m.group(1) or "").strip())

    # ---- memory / notes / files
    m = re.match(r"(?:remember|keep in mind|don't forget|dont forget)(?: that)?\s+(.+)", core, re.I)
    if m and len(m.group(1)) > 3:
        return I("remember", fact=m.group(1).strip())
    if re.fullmatch(r"what do you (?:remember|know) about me|what (?:have )?you remembered|show (?:my )?memory|what do you remember|tell me about myself", t):
        return I("recall")
    if re.fullmatch(r"(?:what|which) (?:did|have) (?:you|we) (?:make|made|build|built|create|created|do|done)(?: for me)?(?: (?:so far|before|earlier|last time|yesterday|today|recently))?|"
                    r"(?:show|tell|read)(?: me)? (?:my |our )?(?:history|work history|history of (?:my )?works?|past works?|previous works?|projects)|what (?:have )?we (?:worked on|done)(?: so far)?|my history", t):
        return I("history")
    m = re.fullmatch(r"open (?:my |the )?(?:last|latest|previous) (presentation|ppt|deck|website|site|creation|project|work)", t)
    if m:
        return I("open_last", what=m.group(1))
    if re.fullmatch(r"forget everything|forget all(?: about me)?|clear (?:your )?memory|wipe (?:your )?memory|delete (?:your )?memory", t):
        return I("forget_all")
    m = re.match(r"forget (?:that |about |my )?(.{3,60})", core, re.I)
    if m and not re.match(r"it$|that$|this$", m.group(1).strip(), re.I):
        return I("forget", what=m.group(1).strip())
    m = re.match(r"(?:(?:take|make|add|write|save)(?: a| down)?(?: quick)? note|note down|note)(?: that| saying)?:?\s+(.+)", core, re.I)
    if m:
        return I("note", text=m.group(1).strip())
    m = re.fullmatch(r"(?:create|make|new)(?: a| an)?(?: new)?(?: text| txt)? file(?: called| named)? (.+)", t)
    if m:
        return I("create_file", name=m.group(1).strip())

    # ---- follow-ups
    m = re.fullmatch(r"(?:switch|jump|change|swap)(?: back)? to (?:the )?(.+?)(?: window| app| tab)?|focus(?: on)? (?:the )?(.+?)(?: window| app)?", t)
    if m:
        return I("focus", target=(m.group(1) or m.group(2)).strip())
    m = re.fullmatch(r"(?:close|quit|exit|end)(?: the| my)? (.+?)(?: app| application| window| program)?", t)
    if m and m.group(1) not in ("this", "it", "that", "current", "everything", "all", "all tabs", "tab", "page", "window", "app"):
        return I("close_app", target=m.group(1).strip())
    if re.fullmatch(r"close(?: all| the| this| current)? (?:browser )?(?:tabs?|page|window)s?", t) and "all" in t:
        return I("hotkey", keys=("alt", "f4"), say="Closed the window.")

    # ---- mouse (instant, no vision): click where the pointer is, or park it somewhere
    m = re.fullmatch(r"(double|right|middle|triple|left)?\s?click(?: here| now| there)?|(double|right) click (?:here|now)", t)
    if m:
        return I("mouse", action=(m.group(1) or m.group(2) or "left"))
    m = re.fullmatch(r"(?:move|put|take|bring)(?: the)? (?:mouse|cursor|pointer)(?: to)?(?: the)? (center|middle|top left|top right|"
                     r"bottom left|bottom right|top|bottom|left|right)(?: of the screen)?", t)
    if m:
        return I("mousemove", where=m.group(1))
    m = re.fullmatch(r"(?:move )?(?:the )?(?:mouse|cursor|pointer) (up|down|left|right)(?: (\d+))?", replace_number_words(t))
    if m:
        return I("mousenudge", direction=m.group(1), px=int(m.group(2) or 150))

    # ---- open / play / search
    it = _play(t, ctx)
    if it:
        return it
    it = _open(t)
    if it:
        return it
    it = _search(t, core, ctx)
    if it:
        return it
    m = re.fullmatch(r"(youtube|amazon|flipkart|github|reddit|wikipedia|spotify)\s+(?:search\s+(?:for\s+)?)?(.+)", t)
    if m and t not in SITES:
        return I("search", query=m.group(2).strip(), site=m.group(1))
    m = re.fullmatch(r"(.+?)\s+(?:on|in)\s+(youtube|amazon|flipkart|github|reddit|wikipedia)", t)
    if m and not re.match(r"(?:open|go|switch|close)\b", t):
        return I("search", query=m.group(1).strip(), site=m.group(2))
    if t in SITES or t in FOLDERS or (t in SETTINGS and t != "time"):
        return I("open", target=t, browser=None)
    m = re.fullmatch(r"(.+?) settings", t)
    if m and m.group(1) in SETTINGS:
        return I("open", target=m.group(1), browser=None)
    m = re.fullmatch(r"(?:click|press|tap|hit)(?: on)?(?: the)? (.+?)(?: button| link| icon| option)?(?: on (?:the |my )?screen)?", t)
    if m:
        return I("click", target=m.group(1).strip())
    return None


def _route_core(raw, ctx=None):
    t, core = normalize(raw)
    if not t:
        return None
    parts = _SPLIT.split(core)
    if len(parts) > 1:
        intents = []
        for p in parts:
            pt, pc = normalize(p)
            it = _single(pt, pc, ctx)
            if it is None:
                intents = None
                break
            intents.append(it)
        if intents:
            # "open youtube and play X": opening the site first would just add a useless tab
            out = []
            for i, it in enumerate(intents):
                nxt = intents[i + 1] if i + 1 < len(intents) else None
                # "open youtube and search lofi": the search belongs to that site, not Google
                if (it.kind == "open" and nxt and nxt.kind == "search" and nxt.get("site") == "google"
                        and it.get("target") in ("youtube", "spotify", "amazon", "github", "reddit", "wikipedia", "flipkart")):
                    nxt.args["site"] = it.get("target")
                if (it.kind == "open" and nxt and it.get("target") in ("youtube", "spotify", "google", "amazon", "github", "reddit", "wikipedia", "flipkart")
                        and ((nxt.kind == "play" and nxt.get("service") == it.get("target"))
                             or (nxt.kind == "search" and nxt.get("site") == it.get("target")))):
                    continue
                out.append(it)
            return out
    it = _single(t, core, ctx)
    return [it] if it else None


_TYPE_ENTER = re.compile(r"^((?:type|write|enter)\b.+?)[,.]?\s+(?:and|then|and then)\s+(?:(?:hit|press)\s+enter|search(?: it| for it)?|submit|send(?: it)?|go)\s*[.!]?\s*$", re.I)


_TT_INLINE = re.compile(r"^\s*(?:(?:hey\s+)?aura[, ]+)?(?:(?:set|save|remember|import|update|here(?:'s| is))\s+)?(?:my\s+)?(?:time ?table|class schedule|classes)\s*(?:is|are|:)\s*(.+)$", re.I | re.S)
_TT_CLIP = re.compile(r"^\s*(?:(?:hey\s+)?aura[, ]+)?(?:import|load|save|remember|set|update|use|read)\s+(?:my\s+)?(?:time ?table|class schedule)(?:\s+(?:from|with)\s+(?:the\s+)?(?:clipboard|what i copied|copied text))?\s*$", re.I)
_CAL_CONN = re.compile(r"^\s*(?:(?:hey\s+)?aura[, ]+)?(?:connect|link|add|set ?up|use|sync|import)\s+(?:my\s+)?(?:google\s+)?calendar(?:\s+(?:from|with|using|via)\s+(?:the\s+)?(?:clipboard|link|what i copied))?\s*(https?://\S+)?\s*$", re.I)
_TT_ADD = re.compile(r"^\s*(?:(?:hey\s+)?aura[, ]+)?(?:add|put|new|schedule|remember)\b.*\b(?:mon|tue|wed|thu|fri|sat|sun)\w*\b.*\d", re.I)
_TT_SHOW = re.compile(r"^\s*(?:(?:hey\s+)?aura[, ]+)?(?:(?:show|tell|read|give)(?: me)?|what(?:'s| is| are))?\s*(?:my\s+)?(?:whole |full |complete |weekly |entire )?(?:time ?table|class schedule|classes)(?: for the week| this week)?\s*\??$", re.I)
_TT_DAY = re.compile(r"^\s*(?:(?:hey\s+)?aura[, ]+)?(?:what(?:'s| is| are)|show|tell me|do i have|have i got)?\s*(?:my\s+)?(?:any\s+)?(?:time ?table|classes|class schedule|class|lectures?)\s*(?:do i have |i have )?(?:for\s+|on\s+)?(today|tomorrow|monday|tuesday|wednesday|thursday|friday|saturday|sunday|mon|tue|wed|thu|fri|sat|sun)\s*\??$|^\s*(?:what|which) (?:classes|lectures) do i have (today|tomorrow|on \w+|\w+day)\s*\??$|^\s*do i have (?:any )?(?:class|classes|lectures?) (today|tomorrow|on \w+)\s*\??$", re.I)
_TT_CLEAR = re.compile(r"^\s*(?:(?:hey\s+)?aura[, ]+)?(?:clear|delete|erase|reset|forget)\s+(?:my\s+)?(?:whole\s+)?time ?table\s*$", re.I)


_TT_SCREEN = re.compile(r"^\s*(?:(?:hey\s+)?aura[, ]+)?(?:import|read|get|save|take|scan|copy|add|load|set|remember)\s+(?:my\s+)?(?:time ?table|class schedule|classes)\s+(?:from|off|on|in)\s+(?:the\s+|my\s+|this\s+)?(?:screen|image|photo|picture|pdf|page|window|file)\s*$", re.I)


def _tt_route(raw):
    if _TT_SCREEN.match(raw):
        return [I("tt_import", text="", screen=True)]
    m = _CAL_CONN.match(raw)
    if m:
        return [I("cal_connect", url=m.group(1) or "")]
    if _TT_CLEAR.match(raw):
        return [I("tt_clear")]
    if _TT_CLIP.match(raw):
        return [I("tt_import", text="")]
    m = _TT_INLINE.match(raw)
    if m and len(m.group(1)) > 8:
        return [I("tt_import", text=m.group(1))]
    if _TT_ADD.match(raw) and re.search(r"\d\s*(?:am|pm|:|-|to|till)", raw, re.I):
        return [I("tt_add", text=raw)]
    if _TT_SHOW.match(raw):
        return [I("tt_show")]
    m = _TT_DAY.match(raw)
    if m:
        w = next(g for g in m.groups() if g).lower().replace("on ", "").strip()
        return [I("calendar", when=w)]
    return None


# ---------------------------------------------------------------- file management (pre-route on the raw text)
_FSCOPE = r"(downloads?|desktop|pictures?|photos?|videos?|documents?|music|everything|my laptop|my computer|my pc|laptop|computer|pc|files|storage|disk|drive)"
_F_YES = re.compile(r"^\s*(?:(?:hey\s+)?aura[, ]+)?(?:yes|yeah|yep|yup|sure|confirm|do it|go ahead|proceed|ok do it|okay do it|yes please|yes do it|haan|ha)\s*[.!]*\s*$", re.I)
_F_NO = re.compile(r"^\s*(?:(?:hey\s+)?aura[, ]+)?(?:no|nope|nah|cancel|stop|don'?t|do not|keep (?:them|everything|all)|leave (?:them|it)|never ?mind|nahi|mat kar)\s*[.!]*\s*$", re.I)
_F_SKIP = re.compile(r"^\s*(?:(?:hey\s+)?aura[, ]+)?(?:skip|keep|leave|exclude|don'?t (?:touch|delete|remove))\s+(?:the\s+)?(duplicates?|screenshots?|installers?|junk|blurry|videos?|photos?|recordings?)\b", re.I)
_F_UNDO = re.compile(r"^\s*(?:(?:hey\s+)?aura[, ]+)?(?:undo|revert|restore|bring back|put back)(?:\s+(?:the\s+|that\s+|my\s+)?(?:last\s+)?(?:clean(?:up|ing)?|delete[ds]?|files?|move|organi[sz]e|changes?|it|them|everything)?)?\s*[.!]*\s*$", re.I)
_F_EMPTY = re.compile(r"^\s*(?:(?:hey\s+)?aura[, ]+)?(?:empty|clear|clean|flush)\s+(?:the\s+|my\s+)?(?:aura\s*)?(?:trash|recycle bin)\s*$", re.I)
_F_ORG = re.compile(r"^\s*(?:(?:hey\s+)?aura[, ]+)?(?:please\s+)?(?:organi[sz]e|sort|arrange|tidy(?: up)?|manage)\s+(?:my\s+|the\s+)?" + _FSCOPE + r"?(?:\s+folder)?\s*$", re.I)
_F_REPORT = re.compile(r"^\s*(?:(?:hey\s+)?aura[, ]+)?(?:(?:show|tell|give)(?: me)?\s+)?(?:my\s+)?(?:storage|disk|space)\s*(?:report|usage|status|left)?\s*\??$|^\s*(?:how much|what(?:'s| is))\s+(?:space|storage)\b.*$|^\s*what(?:'s| is)\s+(?:taking|eating|using)\s+(?:up\s+)?(?:my\s+)?(?:space|storage)\s*\??$", re.I)
_F_BIG = re.compile(r"^\s*(?:(?:hey\s+)?aura[, ]+)?(?:(?:show|find|list|tell|give)(?: me)?\s+)?(?:my\s+|the\s+)?(?:biggest|largest|heaviest)\s+(?:(videos?|photos?|images?|files?|pictures?)\s*)?(?:files?\s*)?(?:in\s+(?:my\s+)?" + _FSCOPE + r")?\s*$", re.I)
_F_DUPS = re.compile(r"^\s*(?:(?:hey\s+)?aura[, ]+)?(?:(?:find|show|list|check|scan(?: for)?|look for)(?: me)?\s+)(?:all\s+|my\s+|the\s+)?(?:duplicates?|duplicate files|same files|copies)(?:\s+(?:in|on|from)\s+(?:my\s+)?" + _FSCOPE + r")?\s*$", re.I)
_F_FIND = re.compile(r"^\s*(?:(?:hey\s+)?aura[, ]+)?(?:find|locate|where(?:'s| is| are))\s+(?:my\s+|the\s+)?(?:file\s+)?(?:named\s+|called\s+)?(.+?)\s+(?:file|files|pdf|document|photo|video)?\s*(?:on (?:my )?(?:laptop|computer|pc))?\s*\??$", re.I)
_F_VERB = re.compile(r"^\s*(?:(?:hey\s+)?aura[, ]+)?(?:please\s+)?(?:(?:can|could|would) you\s+)?(?:please\s+)?(?:clean(?: ?up)?|clear(?: ?out)?|tidy(?: ?up)?|declutter|free(?: ?up)?|delete|remove|get rid of|trash|wipe)\s+(.+?)\s*$", re.I)

_F_NAMED = re.compile(r"^\s*(?:(?:hey\s+)?aura[, ]+)?(?:delete|remove|trash)\s+(?:the\s+|my\s+)?(?:file\s+)?(?:named\s+|called\s+)?([\w .()\-]+\.[a-z0-9]{2,5})\s*$", re.I)


_FOLDER = re.compile(r"\b(downloads?|desktop|documents?|music|pictures? folder|videos? folder|photos? folder)\b", re.I)


def _scope_word(s):
    s = (s or "").lower().strip()
    for k, v in (("download", "downloads"), ("desktop", "desktop"), ("document", "documents"), ("music", "music"),
                 ("picture", "pictures"), ("video", "videos"), ("photo", "pictures")):
        if s.startswith(k):
            return v
    return "everything"


def _recent_file_op(minutes=30):
    try:
        import json, time
        import aura_config as cfg
        ops = json.loads((cfg.DATA / "file_ops.json").read_text(encoding="utf-8"))
        return any(not o.get("undone") and time.time() - o.get("time", 0) < minutes * 60 for o in ops)
    except Exception:
        return False


def _file_route(raw, ctx):
    t = raw.strip()
    plan = getattr(ctx, "file_plan", None) if ctx is not None else None
    if plan is not None:
        if _F_YES.match(t):
            return [I("file_confirm")]
        if _F_NO.match(t):
            return [I("file_cancel")]
        m = _F_SKIP.match(t)
        if m:
            return [I("file_skip", what=m.group(1).lower())]
    if _F_EMPTY.match(t):
        return [I("file_empty")]
    if _F_UNDO.match(t) and re.search(r"undo|revert|restore|bring back|put back", t, re.I):
        if re.match(r"^\s*(?:(?:hey\s+)?aura[, ]+)?undo\s*[.!]*\s*$", t, re.I) and not _recent_file_op():
            return None                                   # a bare "undo" only means files if AURA just moved some
        return [I("file_undo")]
    m = _F_NAMED.match(t)
    if m:
        return [I("file_named", name=m.group(1).strip())]
    if _F_REPORT.match(t):
        return [I("file_report")]
    m = _F_BIG.match(t)
    if m:
        k = (m.group(1) or "").lower()
        kinds = ("video",) if k.startswith("video") else ("image",) if k.startswith(("photo", "image", "picture")) else None
        return [I("file_big", kinds=kinds, scope=_scope_word(m.group(2)))]
    m = _F_DUPS.match(t)
    if m:
        return [I("file_clean", what="duplicates", scope=_scope_word(m.group(1)))]
    m = _F_ORG.match(t)
    if m:
        return [I("file_organize", scope=_scope_word(m.group(1)) if m.group(1) else "downloads")]
    m = _F_VERB.match(t)
    if m:
        rest = m.group(1).lower()
        words = set(re.findall(r"[a-z]+", rest))
        scope_m = _FOLDER.search(rest)
        scope = _scope_word(scope_m.group(1)) if scope_m else "everything"
        junkish = words & {"unnecessary", "unwanted", "unneeded", "useless", "junk", "old", "extra", "duplicate", "duplicates", "repeated",
                           "blurry", "bad", "waste", "garbage", "temporary", "temp", "clutter", "space", "storage", "screenshots", "screenshot",
                           "installers", "installer", "setups", "recordings", "big", "large", "huge", "heavy"}
        target = words & {"files", "file", "photos", "photo", "pictures", "picture", "images", "image", "videos", "video", "everything", "stuff",
                          "laptop", "computer", "pc", "downloads", "download", "desktop", "documents", "storage", "space", "clutter", "junk", "videos", "video"}
        verb = re.match(r"\s*(?:please\s+)?(?:(?:can|could|would) you\s+)?(?:please\s+)?(\w+)", t.lower().replace("hey aura", "").replace("aura", "")).group(1) if True else ""
        if (junkish or verb in ("clean", "declutter", "tidy")) and (target or junkish) and not re.search(r"\.(?:\w{2,5})\b", rest):
            if words & {"blurry", "bad"}:
                what = "blurry"
            elif words & {"duplicate", "duplicates", "repeated", "copies"}:
                what = "duplicates"
            elif words & {"screenshots", "screenshot"}:
                what = "screenshots"
            elif words & {"installers", "installer", "setups"}:
                what = "installers"
            elif re.search(r"\b(?:big|large|huge|heavy)\b", rest):
                what = "big"
            elif words & {"junk", "temp", "temporary", "garbage", "waste"} and not words & {"photos", "photo", "pictures", "picture", "images", "image", "videos", "video"}:
                what = "junk"
            elif words & {"photos", "photo", "pictures", "picture", "images", "image"} and words & {"videos", "video"}:
                what = "mediaboth"
            elif words & {"photos", "photo", "pictures", "picture", "images", "image"}:
                what = "photos"
            elif words & {"videos", "video"}:
                what = "videos"
            else:
                what = "default"
            return [I("file_clean", what=what, scope=scope)]
    if (re.match(r"^\s*(?:(?:hey\s+)?aura[, ]+)?(?:find|locate|where(?:'s| is))\b", t, re.I) and not re.search(r"\b(?:app|website|site|video|song|music|on youtube|online)\b", t, re.I)
            and re.search(r"\b(?:file|pdf|doc|document|docx|ppt|excel|photo|picture|laptop|computer|pc)\b", t, re.I)):
        m = _F_FIND.match(t)
        if m:
            return [I("file_find", name=m.group(1).strip())]
    return None


# ---------------------------------------------------------------- "write internship emails to companies" (drafts, never mass-sends)
_CO_NAMES = ("google", "microsoft", "apple", "amazon", "meta", "facebook", "nvidia", "intel", "qualcomm", "texas instruments", "samsung", "bosch", "siemens",
             "tcs", "infosys", "wipro", "hcl", "tech mahindra", "cisco", "ibm", "adobe", "oracle", "netflix", "tesla", "isro", "drdo", "flipkart", "zomato",
             "swiggy", "paytm", "razorpay", "cred", "atlassian", "salesforce", "uber", "sony", "lg", "honeywell", "l&t", "tata", "reliance", "mediatek", "broadcom", "amd")
_DEFAULT_COS = ["Google", "Microsoft", "Amazon", "Apple", "Nvidia", "Intel", "Qualcomm", "Texas Instruments", "Samsung", "Bosch", "Siemens", "TCS", "Infosys", "Cisco"]
_MD_VERB = re.compile(r"\b(?:write|draft|compose|prepare|make|create|generate|send|mail|email)\b", re.I)
_MD_OBJ = re.compile(r"\b(?:e-?mails?|mails?|applications?|cover letters?|letters?)\b", re.I)


def _mail_draft_route(raw, ctx):
    t = raw.lower()
    if not (_MD_VERB.search(t) and _MD_OBJ.search(t)):
        return None
    cos = [c for c in _CO_NAMES if re.search(r"\b" + re.escape(c) + r"\b", t)]
    many = re.search(r"\b(?:compan(?:y|ies)|every|all|firms?|organi[sz]ations?)\b", t)
    intern = re.search(r"\bintern(?:ship)?s?\b", t)
    follow = re.search(r"\b(?:them|those|these|all of them)\b", t) and getattr(ctx, "last_kind", "") == "mail_draft"
    if not (cos or many or intern or follow):
        return None
    if re.search(r"\bto (?:my )?(?:mom|dad|mother|father|bro|sis|friend|sir|madam)\b", t):
        return None
    names = [c.title() if c not in ("tcs", "ibm", "hcl", "amd", "lg", "l&t", "drdo", "isro", "cred") else c.upper() for c in cos]
    return [I("mail_draft", companies=names, many=bool(re.search(r"\b(?:every|all)\b.*\bcompan|\bcompanies\b", t)), raw=raw)]


# ---------------------------------------------------------------- v5: coding projects, deadlines, focus mode
_CODE_VERB = re.compile(r"^(?:build|make|create|write|code|develop|program|generate|design|script|implement)\b", re.I)
_CODE_NOUN = re.compile(r"\b(?:script|program|app|application|tool|bot|game|cli|api|scraper|crawler|module|function|class|software|python|javascript|"
                        r"java|c\+\+|code|algorithm|simulation|simulator|chatbot|backend|server|extension|plugin|library|package|snake|tetris|calculator app|todo app)\b", re.I)
_NOT_CODE = re.compile(r"\b(?:presentations?|ppt|decks?|slides?|web ?sites?|landing page|portfolio|e-?mails?|mails?|letters?|essays?|reports?|poems?|stories|story|"
                       r"notes?|text file|folders?|playlists?|spreadsheets?|images?|photos?|logos?|posters?|time ?tables?|schedules?|resumes?|cv|messages?|"
                       r"timers?|reminders?|alarms?|shortcuts?|desktop app|whatsapp|instagram|(?:in|into|on) (?:notepad|ms word|word|excel|powerpoint|chrome|the browser|google|the search))\b", re.I)
_CODE_EDIT = re.compile(r"^(?:add|change|modify|update|fix|improve|extend|refactor|remove|rename|make|put|include|support|handle|also|now|then)\b.*", re.I)
_CODE_REF = re.compile(r"\b(?:it|this|that|the (?:project|app|game|script|program|code|bot|tool|scraper|api)|my (?:last |latest )?(?:project|app|game|script|program|code|bot|tool))\b", re.I)
_CODE_NAMED = re.compile(r"\b(?:in|to|on|for|of) (?:my |the )?([a-z0-9][a-z0-9 -]{2,40}?) (?:project|app|game|script|program|bot|tool)\b", re.I)
_CODE_CONTINUE = re.compile(r"^(?:continue|resume|reopen|open|pick up|carry on(?: with)?)\s+(?:with\s+)?(?:my |the |our )?(?:last |latest |previous )?(?:coding )?project(?: we (?:were|was) (?:working|building)(?: on)?)?$|"
                            r"^(?:continue|resume|pick up) (?:where|from where) (?:we|i) left off$|^continue (?:with )?(?:my |the |our )?(?:last|latest) (?:app|game|script|program|bot|tool)$", re.I)


def _code_route(raw, ctx):
    t, core = normalize(raw)
    c = re.sub(r"^(?:hey\s+)?aura[,:]?\s+", "", core.strip(), flags=re.I)
    if _CODE_CONTINUE.match(c):
        return [I("code_edit", request="", name="", raw=raw)]
    if _CODE_VERB.match(c) and _CODE_NOUN.search(c) and not _NOT_CODE.search(c) and len(c.split()) >= 3:
        if not re.match(r"^(?:write|make|create)\s+(?:a |an |the )?(?:note|file)\b", c, re.I):
            return [I("code_build", request=c, raw=raw)]
    recent = getattr(ctx, "last_code_t", 0) and time.time() - ctx.last_code_t < 7200
    if _CODE_EDIT.match(c) and len(c.split()) >= 4 and not _NOT_CODE.search(c):
        nm = _CODE_NAMED.search(c)
        if recent and _CODE_REF.search(c):
            return [I("code_edit", request=c, name="", raw=raw)]
        if nm and re.search(r"\b(?:add|change|modify|update|fix|improve|extend|refactor|remove)\b", c, re.I):
            return [I("code_edit", request=c, name=nm.group(1).strip(), raw=raw)]
    return None


_FOCUS_ON = re.compile(r"^(?:(?:turn on|start|enable|go into|enter|switch to|activate)\s+)?(?:focus mode|do not disturb|don'?t disturb me|dnd mode|dnd|let me focus|leave me alone|quiet mode)"
                       r"(?:\s+for\s+(an?|one|two|three|four|\d{1,3})\s*(minutes?|mins?|hours?|hrs?|h)\b)?\s*(?:please)?$", re.I)
_FOCUS_OFF = re.compile(r"^(?:(?:end|stop|exit|turn off|disable|cancel|leave) (?:the )?(?:focus mode|do not disturb|dnd(?: mode)?|quiet mode)|"
                        r"you can (?:talk|speak|disturb me|bother me) (?:now|again)|i(?:'m| am) back)$", re.I)
_PRO_SW = re.compile(r"^(?:(?:turn|switch) (on|off) (?:the )?(?:proactive(?: mode)?|nudges|check-?ins|suggestions from you)|"
                     r"(?:stop|don'?t|do not) (nudg\w+|check(?:ing)? in on) me(?: on your own)?|(?:start|begin) (?:nudging|checking in on) me)$", re.I)
_DL_LIST = re.compile(r"^(?:what(?:'s| is| are)(?: my| the)? (?:upcoming |next )?(?:deadlines?|exams?|tests?|due(?: dates?)?|submissions?)(?: coming up| this week| soon)?|"
                      r"what do i have (?:coming up|due|this week|next)|any (?:deadlines?|exams?) (?:coming up|soon)|(?:show|tell me|list|read)(?: me)?(?: my)? (?:upcoming )?(?:deadlines?|exams?)|"
                      r"what(?:'s| is) coming up|my deadlines?)$", re.I)
_DL_DONE = re.compile(r"^(?:mark (.{3,50}?) (?:as )?(?:done|finished|completed|submitted)|i(?:'ve| have)? (?:just )?(?:submitted|finished|completed|cleared) (?:my |the )?(.{3,50}?))$", re.I)
_DL_ADD = re.compile(r"^(?:add|save|set|note) (?:a |an )?(?:deadline|due date|exam date)(?: for| of| that| is)?:?\s+(.{4,100})$", re.I)
_RECAP = re.compile(r"^(?:what did we do(?: today| yesterday| lately| recently| last time)?|recap(?: my| our)?(?: day| yesterday| work| week)?|what happened (?:today|yesterday|lately)|"
                    r"where did we (?:stop|leave off|end)|what(?:'s| is) (?:my|our) progress)$", re.I)
_NUMW5 = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4}


def _life_route(raw, ctx):
    t, core = normalize(raw)
    c = re.sub(r"^(?:hey\s+)?aura[,:]?\s+", "", core.strip(), flags=re.I).rstrip("?.! ")
    if _FOCUS_OFF.match(c):
        return [I("focus_off")]
    m = _FOCUS_ON.match(c)
    if m:
        n = m.group(1)
        mins = 60
        if n:
            q = _NUMW5.get(n.lower(), None) or int(n)
            mins = q * (60 if m.group(2).lower().startswith(("h", "hr")) else 1)
        return [I("focus", minutes=max(1, min(mins, 720)))]
    m = _PRO_SW.match(c)
    if m:
        on = (m.group(1) or "").lower() == "on" or c.lower().startswith(("start", "begin"))
        return [I("proactive", on=on)]
    if _DL_LIST.match(c):
        return [I("deadlines")]
    m = _DL_ADD.match(c)
    if m:
        return [I("deadline_add", text=m.group(1).strip())]
    m = _DL_DONE.match(c)
    if m:
        return [I("deadline_done", what=(m.group(1) or m.group(2)).strip(), raw=raw)]
    if _RECAP.match(c):
        return [I("recap")]
    return None


def route(raw, ctx=None):
    """Public entry. Returns a list of Intents or None.
    "type cats in the search box and search" -> type it, then press Enter."""
    tt = _tt_route(raw)
    if tt:
        return tt
    fr = _file_route(raw, ctx)
    if fr:
        return fr
    md = _mail_draft_route(raw, ctx)
    if md:
        return md
    lf = _life_route(raw, ctx)
    if lf:
        return lf
    cd = _code_route(raw, ctx)
    if cd:
        return cd
    m = _TYPE_ENTER.match(raw.strip())
    if m:
        out = _route_core(m.group(1), ctx)
        if out and out[-1].kind in ("type_into", "write", "keys"):
            return out + [I("keys", keys=("enter",))]
    return _route_core(raw, ctx)


# ---------------------------------------------------------------- wake-word cleanup for second-opinion transcripts
def strip_wake_fuzzy(text, aliases=("aura", "aurora", "ora", "ara", "laura", "aaura")):
    """Whisper may spell the wake word differently from Vosk; drop it if it is within the first 3 words."""
    from difflib import SequenceMatcher
    toks = text.split()
    for i, tok in enumerate(toks[:3]):
        w = re.sub(r"[^a-z]", "", tok.lower())
        if w in aliases or (3 <= len(w) <= 7 and SequenceMatcher(None, w, "aura").ratio() >= 0.7):
            rest = toks[i + 1:]
            return " ".join(rest).lstrip(",.! ")
    return text.strip()
