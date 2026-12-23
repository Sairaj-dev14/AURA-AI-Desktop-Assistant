"""aura_timetable.py - your weekly timetable, kept on disk so AURA remembers it. Add by voice ("add physics on monday 9 to 10"),
paste a whole week ("timetable: monday physics 9-10, maths 10-11; tuesday ..."), or copy text and say "import timetable from clipboard".
Classes are exposed as weekly-recurring events, so they merge with Google Calendar in one agenda."""
import datetime as dt
import json
import re
import subprocess
import sys

import aura_config as cfg

FILE = cfg.DATA / "timetable.json"
DAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
_ABBR = {"mon": 0, "tue": 1, "tues": 1, "wed": 2, "thu": 3, "thur": 3, "thurs": 3, "fri": 4, "sat": 5, "sun": 6}
CODES = ["MO", "TU", "WE", "TH", "FR", "SA", "SU"]


def day_index(word):
    w = word.lower().strip(" .,:;")
    if w in DAYS:
        return DAYS.index(w)
    return _ABBR.get(w)


def load():
    try:
        return json.loads(FILE.read_text(encoding="utf-8")).get("classes", [])
    except Exception:
        return []


def save(classes):
    FILE.write_text(json.dumps({"classes": classes}, indent=1), encoding="utf-8")


_T = r"(\d{1,2})(?::(\d{2}))?\s*(am|pm|a\.m\.|p\.m\.)?"
_RANGE = re.compile(_T + r"\s*(?:-|–|to|till|until)\s*" + _T, re.I)
_DAYRE = r"(?:monday|mon|tuesday|tues|tue|wednesday|wed|thursday|thurs|thur|thu|friday|fri|saturday|sat|sunday|sun)\b"


def _hm(h, m, ap, other_ap=None, ref=None):
    h, m = int(h), int(m or 0)
    ap = (ap or "").lower().replace(".", "")
    if not ap and other_ap and ref is None:
        ap = other_ap.lower().replace(".", "")
    if ap == "pm" and h < 12:
        h += 12
    elif ap == "am" and h == 12:
        h = 0
    elif not ap and 1 <= h <= 6:                       # "2-3" in a class timetable means the afternoon
        h += 12
    return h, m


def parse_range(text):
    m = _RANGE.search(text)
    if not m:
        return None
    h1, m1, a1, h2, m2, a2 = m.groups()
    s = _hm(h1, m1, a1 or a2)
    e = _hm(h2, m2, a2 or a1)
    if (e[0], e[1]) <= (s[0], s[1]):
        e = (e[0] + 12, e[1]) if e[0] < 12 else e
    return "%02d:%02d" % s, "%02d:%02d" % e, m.span()


def _title(chunk, span):
    t = (chunk[:span[0]] + " " + chunk[span[1]:])
    t = re.sub(r"\b(?:from|at|in|on|is|has|have)\b(?=\s*$)", "", t, flags=re.I)
    t = re.sub(r"\b%s\b" % _DAYRE, " ", t, flags=re.I)
    t = re.sub(r"[,;:|–\-]+", " ", t)
    t = re.sub(r"^\s*(?:from|at|in|on|and|the)\s+|\s+(?:from|at|in|on|and)\s*$", " ", t, flags=re.I)
    t = re.sub(r"\s+", " ", t).strip(" .")
    while True:
        n = re.sub(r"\s+(?:on|and|from|at|in)$", "", t, flags=re.I)
        if n == t:
            return t
        t = n


def parse_text(text):
    """-> list of {day,start,end,title}. Understands 'Monday: Physics 9-10, Maths 10:30-11:30', one-per-line tables, 'Mon Wed Fri 9-10 Physics'."""
    out, cur_days = [], []
    lines = [l for l in re.split(r"[\n;]+", text) if l.strip()]
    for line in lines:
        line = line.strip()
        lead = re.match(r"^((?:%s[\s,/&]*(?:and\s+)?)+)[:\-–]*\s*(.*)$" % _DAYRE, line, re.I)
        if lead:
            cur_days = [day_index(w) for w in re.findall(_DAYRE, lead.group(1), re.I)]
            rest = lead.group(2)
            if not rest:
                continue
        else:
            rest = line
        chunks = re.split(r",(?=\s*[A-Za-z])", rest) if len(_RANGE.findall(rest)) > 1 else [rest]
        for ch in chunks:
            r = parse_range(ch)
            if not r or not cur_days:
                continue
            s, e, span = r
            title = _title(ch, span)
            if not title:
                continue
            for d in cur_days:
                if d is not None:
                    out.append({"day": d, "start": s, "end": e, "title": title.title() if title.islower() else title})
    if not out:                                          # a plain sentence: "physics on monday from 9 to 10"
        r = parse_range(text)
        days = [day_index(w) for w in re.findall(_DAYRE, text, re.I)]
        if r and days:
            title = _title(text, r[2])
            title = re.sub(r"^(?:add|put|set|new|schedule|save|remember)\s+(?:a\s+|an\s+|my\s+)?(?:class\s+|lecture\s+)?(?:called\s+|named\s+|of\s+|for\s+)?", "", title, flags=re.I).strip()
            if title:
                out = [{"day": d, "start": r[0], "end": r[1], "title": title.title() if title.islower() else title} for d in days]
    return out


def add(items, replace=False):
    cl = [] if replace else load()
    for it in items:
        if not any(c["day"] == it["day"] and c["start"] == it["start"] for c in cl):
            cl.append(it)
        else:
            for c in cl:
                if c["day"] == it["day"] and c["start"] == it["start"]:
                    c.update(it)
    cl.sort(key=lambda c: (c["day"], c["start"]))
    save(cl)
    return cl


def clear():
    save([])


def events():
    """Weekly-recurring event dicts in aura_calendar's format."""
    out = []
    today = dt.date.today()
    for c in load():
        d0 = today - dt.timedelta(days=today.weekday()) + dt.timedelta(days=c["day"])
        sh, sm = map(int, c["start"].split(":"))
        eh, em = map(int, c["end"].split(":"))
        s = dt.datetime.combine(d0 - dt.timedelta(days=14), dt.time(sh, sm)).astimezone()
        e = dt.datetime.combine(d0 - dt.timedelta(days=14), dt.time(eh, em)).astimezone()
        out.append({"title": c["title"], "start": s, "end": e, "all_day": False, "where": c.get("where", ""),
                    "rrule": {"FREQ": "WEEKLY", "BYDAY": CODES[c["day"]]}, "exdates": []})
    return out


def week_text():
    cl = load()
    if not cl:
        return "I don't have your timetable yet."
    lines, last = [], None
    for c in cl:
        if c["day"] != last:
            lines.append("**%s**" % DAYS[c["day"]].title())
            last = c["day"]
        lines.append("- %s to %s: %s" % (_12(c["start"]), _12(c["end"]), c["title"]))
    return "\n".join(lines)


def _12(hm):
    h, m = map(int, hm.split(":"))
    return "%d:%02d %s" % (h % 12 or 12, m, "am" if h < 12 else "pm")


def clipboard():
    if sys.platform != "win32":
        return ""
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-Command", "Get-Clipboard -Raw"], capture_output=True, text=True, timeout=6,
                           creationflags=0x08000000)
        return r.stdout.strip()
    except Exception:
        return ""


_PROMPT = ("This image is a class timetable (a weekly grid or list). Extract EVERY class. Days may be rows or columns, and one cell may span several periods; "
           "read the time header carefully and use the time range of each cell. Skip breaks, lunch, empty cells. If a cell has a subject code and a name, use the subject name. "
           "Reply with ONLY JSON: {\"classes\": [{\"day\": \"Monday\", \"start\": \"09:00\", \"end\": \"10:00\", \"title\": \"Physics\"}]} using 24-hour HH:MM times. "
           "Never invent a class that is not in the image.")


def from_image(b64, log=print):
    """Read a timetable screenshot/photo with a cloud vision model (far better at grids than plain OCR). -> list of items or []."""
    import os
    import requests
    if not cfg.CLOUD_KEY:
        return []
    models = [m for m in (os.getenv("AURA_CLOUD_VISION"), "meta-llama/llama-4-scout-17b-16e-instruct", "meta-llama/llama-4-maverick-17b-128e-instruct") if m]
    for model in models:
        try:
            r = requests.post(cfg.CLOUD_BASE + "/chat/completions", timeout=45,
                              headers={"Authorization": "Bearer " + cfg.CLOUD_KEY},
                              json={"model": model, "temperature": 0, "max_tokens": 2500,
                                    "messages": [{"role": "user", "content": [{"type": "text", "text": _PROMPT},
                                                                              {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + b64}}]}]})
            if r.status_code != 200:
                log("vision model %s: HTTP %s %s" % (model, r.status_code, r.text[:120]))
                continue
            txt = r.json()["choices"][0]["message"]["content"]
            m = re.search(r"\{.*\}", txt, re.S)
            data = json.loads(m.group(0)) if m else {}
            out = []
            for c in data.get("classes", []):
                d = day_index(str(c.get("day", "")))
                s_, e_ = str(c.get("start", "")), str(c.get("end", ""))
                ms, me = re.match(r"^(\d{1,2}):(\d{2})", s_), re.match(r"^(\d{1,2}):(\d{2})", e_)
                title = str(c.get("title", "")).strip()
                if d is None or not ms or not me or not title:
                    continue
                out.append({"day": d, "start": "%02d:%02d" % (int(ms.group(1)), int(ms.group(2))), "end": "%02d:%02d" % (int(me.group(1)), int(me.group(2))), "title": title})
            if out:
                return out
        except Exception as ex:
            log("vision model %s failed: %r" % (model, ex))
    return []
