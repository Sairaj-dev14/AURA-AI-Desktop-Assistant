"""aura_memory.py - AURA remembers you and everything she has made for you. Stored locally in aura_data/memory.json.
 - facts : things about you (told directly, or picked up automatically from what you say)
 - works : history of presentations / websites she built (title, folder, the info you gave) + notable commands
Secrets are never stored (passwords, OTPs, card or ID numbers)."""
import json
import re
import threading
import time

import aura_config as cfg

_SECRET = re.compile(r"password|passcode|\botp\b|\bpin\b|cvv|card number|aadhaar|aadhar|\bssn\b|\d{6,}", re.I)
_AUTO = [  # (pattern, template)   - instant, no LLM
    (r"\bmy name is ([a-z][a-z .'-]{1,30})", "Name: {0}"),
    (r"\bcall me ([a-z][a-z .'-]{1,20})", "Likes to be called {0}"),
    (r"\bi(?: am|'m) (?:a |an )?((?:first|second|third|final)[- ]year [a-z ]{3,40}|student[a-z ]{0,30}|engineer[a-z ]{0,30}|developer[a-z ]{0,30})", "Is {0}"),
    (r"\bi (?:study|am studying) ([a-z ,&]{3,40})", "Studies {0}"),
    (r"\bi (?:live|stay) in ([a-z ,]{3,30})", "Lives in {0}"),
    (r"\bi(?: am|'m) from ([a-z ,]{3,30})", "From {0}"),
    (r"\bmy (?:favou?rite [a-z ]{3,20}) is ([a-z0-9 '&-]{2,40})", "Favourite: {0}"),
    (r"\bi (?:really )?(?:like|love|enjoy) ([a-z0-9 ,'&-]{3,40})", "Likes {0}"),
    (r"\bi (?:hate|dislike|can't stand) ([a-z0-9 ,'&-]{3,40})", "Dislikes {0}"),
    (r"\bi(?: am|'m) working on ([a-z0-9 ,'&-]{4,60})", "Working on {0}"),
    (r"\bmy (?:project|college|university|teacher|friend|brother|sister|dog|cat) (?:is|are|called|named) ([a-z0-9 ,'&-]{2,50})", "My {k}: {0}"),
]
EXTRACT_PROMPT = ("From the user's messages below, list NEW lasting facts about the user (name, studies, projects, preferences, people, goals). "
                  "Ignore commands, questions and small talk. Never include passwords, numbers like OTP/card/ID. "
                  'Return ONLY a JSON list of short strings like ["Studies ECE","Building a weather station"], or [] if none.\nMessages:\n%s')


class Memory:
    def __init__(self, path=None):
        self.path = path or (cfg.DATA / "memory.json")
        self.facts_full, self.works, self._turns, self._lock = [], [], [], threading.Lock()
        try:
            d = json.loads(self.path.read_text(encoding="utf-8"))
            old = d.get("facts", [])
            self.facts_full = [f if isinstance(f, dict) else {"t": 0, "text": str(f)} for f in old]
            self.works = d.get("works", [])
        except Exception:
            pass

    # list of plain strings (old code reads .facts)
    @property
    def facts(self):
        return [f["text"] for f in self.facts_full]

    def _save(self):
        try:
            with self._lock:
                self.path.write_text(json.dumps({"facts": self.facts_full, "works": self.works[-300:]}, indent=1, ensure_ascii=False), encoding="utf-8")
        except Exception:
            pass

    # ---------------------------------------------------------------- facts
    def add(self, fact):
        fact = re.sub(r"\s+", " ", (fact or "")).strip(" .,")
        if len(fact) < 3 or _SECRET.search(fact):
            return False
        low = fact.lower()
        for f in self.facts_full:
            if f["text"].lower() == low:
                return False
        if ":" in fact[:20]:                       # "Name: X" replaces an older "Name: Y"
            key = fact.split(":")[0].lower()
            self.facts_full = [f for f in self.facts_full if not f["text"].lower().startswith(key + ":")]
        self.facts_full = (self.facts_full + [{"t": time.time(), "text": fact[:160]}])[-150:]
        self._save()
        return True

    def forget(self, query):
        q = (query or "").lower().strip()
        if not q:
            return 0
        words = [x for x in re.findall(r"[a-z0-9]+", q) if len(x) >= 4 and x not in ("that", "about", "like", "love", "have", "with")] or [q]
        hit = lambda txt: q in txt or any(x in txt for x in words)
        keep = [f for f in self.facts_full if not hit(f["text"].lower())]
        n = len(self.facts_full) - len(keep)
        w = [x for x in self.works if not hit((x.get("title", "") + " " + x.get("info", "")).lower())]
        n += len(self.works) - len(w)
        self.facts_full, self.works = keep, w
        self._save()
        return n

    def clear(self):
        self.facts_full, self.works = [], []
        self._save()

    def observe(self, text):
        """Instant pattern learning from a sentence the user said."""
        t = (text or "").strip()
        if len(t) < 8 or _SECRET.search(t) or re.search(r"\b(?:you|aura)\b.*\?$", t, re.I):
            return
        for pat, tpl in _AUTO:
            m = re.search(pat, t, re.I)
            if m:
                v = m.group(1).strip(" .,")
                if tpl.startswith("My {k}"):
                    kk = re.search(r"my (project|college|university|teacher|friend|brother|sister|dog|cat)", t, re.I).group(1).lower()
                    self.add("My %s: %s" % (kk, v))
                else:
                    self.add(tpl.format(v[:1].upper() + v[1:] if tpl.startswith(("Name", "Likes to")) else v))

    def note_turn(self, brain, text):
        """Every few messages a background LLM pass picks up facts patterns miss."""
        self.observe(text)
        self._turns.append(text[:300])
        if len(self._turns) >= 6 and getattr(brain, "ok", False):
            batch, self._turns = self._turns[-6:], []
            threading.Thread(target=self._extract, args=(brain, batch), daemon=True).start()

    def _extract(self, brain, batch):
        try:
            msgs = [{"role": "system", "content": "You extract facts. Output JSON only."},
                    {"role": "user", "content": EXTRACT_PROMPT % "\n".join("- " + b for b in batch)}]
            raw = "".join(e[1] for e in brain.stream(msgs, num_predict=200, cloud_model=cfg.CLOUD_CHAT_MODEL) if e[0] == "text")
            m = re.search(r"\[.*\]", raw, re.S)
            for f in (json.loads(m.group(0)) if m else [])[:5]:
                if isinstance(f, str):
                    self.add(f)
        except Exception:
            pass

    # ---------------------------------------------------------------- works (history)
    def add_work(self, kind, title, path, info="", hint=""):
        self.works.append({"t": time.time(), "kind": kind, "title": title, "path": str(path), "info": (info or "")[:1500], "hint": (hint or "")[:200]})
        self._save()

    def last_work(self, kind=None):
        for w in reversed(self.works):
            if kind in (None, w.get("kind")):
                return w
        return None

    @staticmethod
    def _when(t):
        d = (time.time() - t) / 86400
        if d < 1 / 24:
            return "a few minutes ago"
        if d < 1:
            return "today" if time.strftime("%d", time.localtime(t)) == time.strftime("%d") else "yesterday"
        if d < 2:
            return "yesterday"
        return "%d days ago" % int(d) if d < 14 else time.strftime("%d %b", time.localtime(t))

    def history_text(self, n=5, kind=None):
        ws = [w for w in self.works if kind in (None, w["kind"])][-n:][::-1]
        if not ws:
            return ""
        nm = {"deck": "presentation", "site": "website"}
        return "; ".join("%s: %s (%s)" % (nm.get(w["kind"], w["kind"]), w["title"], self._when(w["t"])) for w in ws)

    def summary(self):
        f = "; ".join(self.facts[-12:])
        h = self.history_text(4)
        out = ""
        if f:
            out += "Here's what I know about you: %s. " % f
        if h:
            out += "Recently I made: %s." % h
        return out.strip() or "I don't have anything saved about you yet. Tell me about yourself and I'll remember."

    def prompt_context(self):
        s = ""
        if self.facts_full:
            s += " What you know about the user (use naturally, never recite): " + "; ".join(self.facts[-30:]) + "."
        h = self.history_text(5)
        if h:
            s += " Work you made for them recently: " + h + "."
        return s
