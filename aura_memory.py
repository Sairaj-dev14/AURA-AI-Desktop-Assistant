"""aura_memory.py - AURA remembers you and everything she has made for you. Stored locally in aura_data/memory.json.
 - facts : things about you (told directly, or picked up automatically from what you say)
 - works : history of presentations / websites she built (title, folder, the info you gave) + notable commands
Secrets are never stored (passwords, OTPs, card or ID numbers)."""
import datetime as dt
import json
import os
import re
import threading
import time

import aura_config as cfg
import aura_dates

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
        self.facts_full, self.works, self._turns, self._lock = [], [], [], threading.RLock()
        self.deadlines, self.episodes = [], []
        try:
            d = json.loads(self.path.read_text(encoding="utf-8"))
            old = d.get("facts", [])
            self.facts_full = [f if isinstance(f, dict) else {"t": 0, "text": str(f)} for f in old]
            self.works = d.get("works", [])
            self.deadlines = [x for x in d.get("deadlines", []) if isinstance(x, dict) and x.get("due") and x.get("title")]
            self.episodes = [x for x in d.get("episodes", []) if isinstance(x, dict) and x.get("text")]
        except Exception:
            pass

    # list of plain strings (old code reads .facts)
    @property
    def facts(self):
        return [f["text"] for f in self.facts_full]

    def _save(self):
        """Atomic: write a temp file then swap, so a crash or power cut can never leave a half-written (empty) memory."""
        try:
            with self._lock:
                data = {"facts": self.facts_full, "works": self.works[-300:], "deadlines": self.deadlines[-200:], "episodes": self.episodes[-400:]}
                tmp = self.path.with_name(self.path.name + ".tmp")
                tmp.write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")
                os.replace(str(tmp), str(self.path))
        except Exception as e:
            print("memory save failed:", repr(e)[:80])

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
        dl = [x for x in self.deadlines if not hit(x["title"].lower())]
        n += len(self.deadlines) - len(dl)
        self.deadlines = dl
        self._save()
        return n

    def clear(self):
        self.facts_full, self.works, self.deadlines, self.episodes = [], [], [], []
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
        if len(self._turns) >= 10 and getattr(brain, "ok", False):
            batch, self._turns = self._turns[-10:], []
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
        with self._lock:
            self.works.append({"t": time.time(), "kind": kind, "title": title, "path": str(path), "info": (info or "")[:1500], "hint": (hint or "")[:200]})
        nm = {"deck": "Made a presentation", "site": "Built a website", "code": "Built a coding project"}.get(kind, "Made " + str(kind))
        self.log_episode("%s: %s" % (nm, title), save=False)
        self._save()

    def touch_work(self, path, note=None):
        """A project was edited: bump its time (so 'untouched for days' nudges reset) and log what changed."""
        with self._lock:
            for w in self.works:
                if w.get('path') == str(path):
                    w['t'] = time.time()
        if note:
            self.log_episode(note, save=False)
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
        nm = {"deck": "presentation", "site": "website", "code": "coding project"}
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

    # ---------------------------------------------------------------- deadlines
    _DL_WORDS = re.compile(r"\b(?:exam|exams|test|quiz|viva|submission|submit|assignment|deadline|due|presentation|interview|practical|"
                           r"internal|midterm|mid-sem|midsem|end-sem|endsem|semester exam|hackathon|demo|review|lab record|record|contest|match|trip|appointment|meeting)\b", re.I)
    _DL_STMT = re.compile(r"^\s*(?:(?:hey\s+)?aura[, ]+)?(?:i|we|my|our|the|there(?:'s| is| are)|it(?:'s| is)|also|oh|and|btw|by the way|"
                          r"exam|test|quiz|viva|submission|assignment|deadline|presentation|interview|practical|internal|midterm|hackathon|demo)\b", re.I)
    _DL_NOT = re.compile(r"^\s*(?:(?:hey\s+)?aura[, ]+)?(?:open|search|play|find|show|tell|what|when|where|why|how|who|is|are|do|does|did|can|could|will|would|"
                         r"set|create|make|write|send|call|add|remind|cancel|delete|remove|forget|stop|go|take|read|check|list|put)\b", re.I)

    def parse_deadline(self, text, today=None):
        """'I have my physics exam on 5th jan' -> {'title': 'Physics exam', 'due': '2027-01-05'} (None if it is not a clear statement)."""
        t = re.sub(r"\s+", " ", (text or "")).strip()
        if len(t) < 10 or "?" in t or _SECRET.search(re.sub(r"\d{1,2}[/-]\d{1,2}(?:[/-]\d{2,4})?", "", t)):
            return None
        if self._DL_NOT.match(t) or not self._DL_STMT.match(t) or not self._DL_WORDS.search(t):
            return None
        today = today or dt.date.today()
        if re.search(r"\b(?:had|was|were|did|didn'?t|finished|completed|submitted|gave|wrote|attended|missed|passed|failed|cleared)\b", t, re.I):
            return None
        r = aura_dates.parse_date(t, today, lookback=60)
        if not r or r[0] < today:
            return None
        d, (a, b) = r
        title = (t[:a] + t[b:])
        title = re.sub(r"^(?:(?:hey\s+)?aura[, ]+)?(?:also |oh |and |btw |by the way )?(?:i have|i've got|i got|we have|we've got|there(?:'s| is| are)|my|our|the|it(?:'s| is))\s+", "", title, flags=re.I)
        title = re.sub(r"\b(?:on|by|before|due|is|are|will be|coming|scheduled|is on|is due|due on|this|next|at)\b\s*$", "", title.strip(" ,.;-"), flags=re.I)
        title = re.sub(r"\b(?:on|by|before|due|is|are|is on|is due|due on)\s*$", "", title.strip(" ,.;-"), flags=re.I)
        title = re.sub(r"\s{2,}", " ", title).strip(" ,.;-")
        title = re.sub(r"^(?:my|our|the|a|an)\s+", "", title, flags=re.I)
        if len(title) < 3:
            return None
        return {"title": title[:1].upper() + title[1:][:80], "due": d.isoformat()}

    def add_deadline(self, title, due):
        title = re.sub(r"\s+", " ", title or "").strip()
        try:
            dt.date.fromisoformat(due)
        except Exception:
            return None
        with self._lock:
            for x in self.deadlines:
                if x["due"] == due and x["title"].lower() == title.lower():
                    return x
            x = {"id": "d%d" % int(time.time() * 1000), "t": time.time(), "title": title[:90], "due": due, "done": False, "told": []}
            self.deadlines.append(x)
        self._save()
        return x

    def upcoming(self, days=14, today=None, include_today=True):
        today = today or dt.date.today()
        out = []
        for x in self.deadlines:
            if x.get("done"):
                continue
            d = dt.date.fromisoformat(x["due"])
            n = (d - today).days
            if (0 if include_today else 1) <= n <= days:
                out.append((n, x))
        out.sort(key=lambda p: (p[0], p[1]["title"]))
        return out

    def mark_done(self, query, today=None):
        q = re.sub(r"\s+", " ", (query or "").lower()).strip()
        words = [self._stem(w) for w in re.findall(r"[a-z0-9]+", q) if len(w) >= 3 and w not in self._STOP and w not in ("done", "finished", "submitted", "completed", "finish", "submit")]
        for n, x in self.upcoming(365, today):
            tl = x["title"].lower()
            tw = {self._stem(w) for w in re.findall(r"[a-z0-9]+", tl)}
            if (q and len(q) > 2 and q in tl) or (words and all(w in tw for w in words)):
                x["done"] = True
                self._save()
                return x
        return None

    def deadlines_text(self, days=30, today=None):
        today = today or dt.date.today()
        up = self.upcoming(days, today)
        if not up:
            return "You have nothing coming up that I know of."
        parts = ["%s %s" % (x["title"], aura_dates.nice(dt.date.fromisoformat(x["due"]), today)) for n, x in up[:6]]
        return "Coming up: " + "; ".join(parts) + "."

    # ---------------------------------------------------------------- episodes (what happened, day by day)
    def log_episode(self, text, save=True):
        text = re.sub(r"\s+", " ", text or "").strip()
        if not text or _SECRET.search(text):
            return
        with self._lock:
            self.episodes.append({"t": time.time(), "day": time.strftime("%Y-%m-%d"), "text": text[:160]})
        if save:
            self._save()

    def episodes_text(self, days=2, today=None):
        today = today or dt.date.today()
        cut = (today - dt.timedelta(days=days - 1)).isoformat()
        rows = [e for e in self.episodes if e.get("day", "") >= cut]
        if not rows:
            return ""
        out, last = [], None
        for e in rows[-8:]:
            d = e["day"]
            lab = "today" if d == today.isoformat() else "yesterday" if d == (today - dt.timedelta(days=1)).isoformat() else d
            out.append(("%s: " % lab if lab != last else "") + e["text"])
            last = lab
        return "; ".join(out)

    # ---------------------------------------------------------------- recall (only what matters to THIS message)
    _STOP = set("the a an and or but to of in on at for with is are was were be been am i me my you your it this that these those do does did can could "
                "will would should what which who when where why how about tell please aura hey just some any from have has had not no yes so as if then".split())
    _CORE = re.compile(r"^(?:name:|likes to be called|is |studies |lives in|from |working on)", re.I)

    @staticmethod
    def _stem(w):
        for suf in ("ing", "es", "s", "ed"):
            if len(w) > len(suf) + 3 and w.endswith(suf):
                return w[:-len(suf)]
        return w

    def recall(self, query, k=10):
        words = {self._stem(w) for w in re.findall(r"[a-z0-9]+", (query or "").lower()) if w not in self._STOP and len(w) > 2}
        core = [f for f in self.facts_full if self._CORE.match(f["text"])][-6:]
        rest = [f for f in self.facts_full if f not in core]
        scored = []
        for i, f in enumerate(rest):
            fw = {self._stem(w) for w in re.findall(r"[a-z0-9]+", f["text"].lower())}
            sc = len(words & fw) * 3 + (i / max(1, len(rest)))          # overlap first, recency as a tie-break
            if words & fw or i >= len(rest) - 4:
                scored.append((sc, f))
        scored.sort(key=lambda p: -p[0])
        out = [f["text"] for f in core]
        for _, f in scored:
            if f["text"] not in out and len(out) < k:
                out.append(f["text"])
        return out

    def prompt_context(self, query=""):
        s = ""
        if self.facts_full:
            s += " What you know about the user (use naturally, never recite): " + "; ".join(self.recall(query, 12)) + "."
        up = self.upcoming(10)
        if up:
            today = dt.date.today()
            s += " Their upcoming deadlines: " + "; ".join("%s %s" % (x["title"], aura_dates.nice(dt.date.fromisoformat(x["due"]), today)) for _, x in up[:4]) + "."
        h = self.history_text(5)
        if h:
            s += " Work you made for them recently: " + h + "."
        ep = self.episodes_text(2)
        if ep:
            s += " What happened lately: " + ep[:300] + "."
        return s
