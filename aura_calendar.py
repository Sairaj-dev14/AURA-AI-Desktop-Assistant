"""aura_calendar.py - read-only Google Calendar (or Outlook/iCloud) through its private ICS link. No OAuth, no Google Cloud project.
Google Calendar -> Settings -> your calendar -> 'Secret address in iCal format' -> put it in .env as AURA_CALENDAR_ICS=https://...
Several calendars: separate the links with a space or comma."""
import datetime as dt
import os
import re
import time
import urllib.request

try:
    from zoneinfo import ZoneInfo
except Exception:                                   # pragma: no cover
    ZoneInfo = None

_FIXED = {"Asia/Kolkata": 330, "Asia/Calcutta": 330, "UTC": 0, "Etc/UTC": 0, "Asia/Dubai": 240, "Asia/Singapore": 480,
          "Europe/London": 0, "America/New_York": -300, "America/Los_Angeles": -480}
_cache = {"t": 0, "events": []}


def urls():
    import aura_config as cfg
    raw = os.getenv("AURA_CALENDAR_ICS", "") + " " + (cfg.load_settings().get("calendar_ics") or "")
    return [u.replace("webcal://", "https://") for u in re.split(r"[\s,]+", raw) if u.startswith(("http", "webcal"))]


def connect(url):
    """Save a calendar link (Google 'Secret address in iCal format') so AURA keeps it. Returns (ok, message)."""
    import aura_config as cfg
    url = (url or "").strip().replace("webcal://", "https://")
    m = re.search(r"https?://\S+", url)
    if not m or ("ical" not in m.group(0).lower() and ".ics" not in m.group(0).lower()):
        return False, "That doesn't look like a calendar link. In Google Calendar open Settings, pick your calendar, and copy the Secret address in iCal format."
    link = m.group(0)
    try:
        req = urllib.request.Request(link, headers={"User-Agent": "AURA"})
        with urllib.request.urlopen(req, timeout=12) as r:
            evs = parse(r.read().decode("utf-8", "replace"))
    except Exception as e:
        return False, "I couldn't open that link (%s)." % repr(e)[:50]
    old = cfg.load_settings().get("calendar_ics") or ""
    if link not in old:
        cfg.save_setting("calendar_ics", (old + " " + link).strip())
    _cache.update(t=0, events=[])
    return True, "Connected. I can see %d events." % len(evs)


def configured():
    return bool(urls())


def _unfold(text):
    return re.sub(r"\r?\n[ \t]", "", text)


def _dt(val, params):
    """-> aware datetime (local tz) or date for all-day"""
    val = val.strip()
    if re.fullmatch(r"\d{8}", val):
        return dt.date(int(val[:4]), int(val[4:6]), int(val[6:8]))
    m = re.fullmatch(r"(\d{8})T(\d{6})(Z?)", val)
    if not m:
        return None
    d = dt.datetime.strptime(m.group(1) + m.group(2), "%Y%m%d%H%M%S")
    if m.group(3):
        d = d.replace(tzinfo=dt.timezone.utc)
    else:
        tz = re.search(r"TZID=([^;:]+)", params or "")
        name = tz.group(1) if tz else ""
        try:
            d = d.replace(tzinfo=ZoneInfo(name) if (name and ZoneInfo) else None)
        except Exception:                                   # Windows without the tzdata package
            fixed = _FIXED.get(name)
            d = d.replace(tzinfo=dt.timezone(dt.timedelta(minutes=fixed)) if fixed is not None else None)
    return d.astimezone().replace(tzinfo=d.astimezone().tzinfo) if d.tzinfo else d.astimezone()


def parse(text):
    """-> list of {title, start, end, all_day, where, rrule, exdates}"""
    out, cur = [], None
    for line in _unfold(text).splitlines():
        if line == "BEGIN:VEVENT":
            cur = {"exdates": []}
        elif line == "END:VEVENT" and cur is not None:
            if cur.get("start") is not None:
                out.append(cur)
            cur = None
        elif cur is not None and ":" in line:
            head, val = line.split(":", 1)
            name, _, params = head.partition(";")
            name = name.upper()
            if name == "SUMMARY":
                cur["title"] = val.replace("\\,", ",").replace("\\n", " ").strip()
            elif name == "LOCATION":
                cur["where"] = val.replace("\\,", ",").strip()
            elif name == "DTSTART":
                cur["start"] = _dt(val, params)
                cur["all_day"] = isinstance(cur["start"], dt.date) and not isinstance(cur["start"], dt.datetime)
            elif name == "DTEND":
                cur["end"] = _dt(val, params)
            elif name == "RRULE":
                cur["rrule"] = dict(p.split("=", 1) for p in val.split(";") if "=" in p)
            elif name == "EXDATE":
                for v in val.split(","):
                    x = _dt(v, params)
                    if x is not None:
                        cur["exdates"].append(x if isinstance(x, dt.datetime) else x)
            elif name == "STATUS" and val.strip().upper() == "CANCELLED":
                cur["cancelled"] = True
    return [e for e in out if not e.get("cancelled")]


_DAYS = ["MO", "TU", "WE", "TH", "FR", "SA", "SU"]


def _occurrences(ev, lo, hi):
    """Occurrences of one event whose start falls in [lo, hi) (both aware datetimes, or dates for all-day)."""
    s = ev["start"]
    allday = ev.get("all_day")
    dur = (ev["end"] - s) if ev.get("end") is not None else (dt.timedelta(days=1) if allday else dt.timedelta(hours=1))

    def key(x):
        return x if allday else x
    rr = ev.get("rrule")
    starts = []
    if not rr:
        starts = [s]
    else:
        freq, step = rr.get("FREQ", ""), int(rr.get("INTERVAL", "1") or 1)
        until = None
        if rr.get("UNTIL"):
            u = _dt(rr["UNTIL"], "")
            until = u
        count = int(rr["COUNT"]) if rr.get("COUNT") else None
        byday = [d[-2:] for d in rr.get("BYDAY", "").split(",") if d]
        cur, n = s, 0
        guard = 0
        while guard < 4000:
            guard += 1
            cands = [cur]
            if freq == "WEEKLY" and byday:
                monday = cur - dt.timedelta(days=cur.weekday())
                cands = [monday + dt.timedelta(days=_DAYS.index(d)) for d in byday if d in _DAYS]
                cands = [c for c in sorted(cands) if c >= s]
            for c in cands:
                if until is not None and (c > until if isinstance(c, type(until)) else False):
                    guard = 99999
                    break
                n += 1
                if count and n > count:
                    guard = 99999
                    break
                starts.append(c)
            if guard >= 99999:
                break
            if freq == "DAILY":
                cur += dt.timedelta(days=step)
            elif freq == "WEEKLY":
                cur += dt.timedelta(weeks=step)
            elif freq == "MONTHLY":
                mth = cur.month - 1 + step
                try:
                    cur = cur.replace(year=cur.year + mth // 12, month=mth % 12 + 1)
                except ValueError:
                    cur += dt.timedelta(days=30 * step)
            elif freq == "YEARLY":
                try:
                    cur = cur.replace(year=cur.year + step)
                except ValueError:
                    cur += dt.timedelta(days=365 * step)
            else:
                break
            if (cur if allday else cur) > hi + dt.timedelta(days=1):
                break
    res = []
    for a in starts:
        if a in ev["exdates"]:
            continue
        if lo <= a < hi:
            res.append({"title": ev.get("title") or "(no title)", "start": a, "end": a + dur, "all_day": allday, "where": ev.get("where", "")})
    return res


def fetch(force=False):
    if not force and time.time() - _cache["t"] < 300 and _cache["events"]:
        return _cache["events"]
    evs = []
    for u in urls():
        req = urllib.request.Request(u, headers={"User-Agent": "AURA"})
        with urllib.request.urlopen(req, timeout=12) as r:
            evs += parse(r.read().decode("utf-8", "replace"))
    _cache.update(t=time.time(), events=evs)
    return evs


def between(events, lo, hi):
    got = []
    for ev in events:
        if ev.get("all_day"):
            got += _occurrences(ev, lo.date(), hi.date())
        else:
            got += _occurrences(ev, lo, hi)
    def k(e):
        s = e["start"]
        return (0, dt.datetime.combine(s, dt.time()).astimezone()) if not isinstance(s, dt.datetime) else (1, s)
    return sorted(got, key=lambda e: (k(e)[1], k(e)[0]))


def _t(e):
    return "all day" if e["all_day"] else e["start"].strftime("%I:%M %p").lstrip("0").lower().replace(" am", " am").replace(" pm", " pm")


def all_events(force=False):
    """Google Calendar (if linked) plus the weekly timetable."""
    import aura_timetable
    evs = []
    if configured():
        try:
            evs += fetch(force)
        except Exception as e:
            print("calendar fetch:", repr(e)[:80])
    return evs + aura_timetable.events()


def agenda(when="today", events=None, now=None):
    """Plain-text answer for 'what's on my calendar today/tomorrow/this week' and 'next meeting'."""
    now = now or dt.datetime.now().astimezone()
    if events is None:
        import aura_timetable
        if not configured() and not aura_timetable.load():
            return ("I don't have a calendar or timetable yet. Copy your Google Calendar's Secret address in iCal format and say connect my calendar, "
                    "or tell me your timetable, like: timetable: monday physics 9-10, maths 10-11.")
        events = all_events()
    day0 = now.replace(hour=0, minute=0, second=0, microsecond=0)
    if when == "next":
        got = [e for e in between(events, now, now + dt.timedelta(days=14)) if not e["all_day"]]
        if not got:
            return "Nothing coming up in the next two weeks."
        e = got[0]
        mins = int((e["start"] - now).total_seconds() // 60)
        dd = (e["start"].date() - now.date()).days
        away = "in %d minutes" % mins if mins < 90 else "at " + _t(e) + ("" if dd <= 0 else " tomorrow" if dd == 1 else " on " + e["start"].strftime("%A"))
        return "Your next one is **%s**, %s%s." % (e["title"], away, (", " + e["where"]) if e["where"] else "")
    spans = {"today": (day0, day0 + dt.timedelta(days=1)), "tomorrow": (day0 + dt.timedelta(days=1), day0 + dt.timedelta(days=2)),
             "week": (day0, day0 + dt.timedelta(days=7))}
    label = {"today": "today", "tomorrow": "tomorrow", "week": "this week"}.get(when, "on " + str(when).title())
    if when not in spans:                                           # a weekday name: the next one coming
        import aura_timetable
        di = aura_timetable.day_index(when)
        if di is None:
            di = now.weekday()
        d = day0 + dt.timedelta(days=(di - now.weekday()) % 7)
        spans[when] = (d, d + dt.timedelta(days=1))
    span = spans[when]
    got = between(events, *span)
    if not got:
        return "You have nothing on your calendar %s." % label
    lines = []
    for e in got[:10]:
        day = (e["start"].strftime("%a ") if when == "week" else "")
        lines.append("- **%s%s**: %s%s" % (day, _t(e), e["title"], (" (%s)" % e["where"]) if e["where"] else ""))
    return "You have %d thing%s %s.\n%s" % (len(got), "" if len(got) == 1 else "s", label, "\n".join(lines))


def apps():
    """Truthful connection status for the 'connected apps' card."""
    import aura_comms
    import aura_deepgram
    import aura_mail
    import aura_config as cfg
    try:
        n = len([k for k in aura_comms._load() if not k.startswith("_")])
    except Exception:
        n = 0
    rows = [
        ("Gmail", aura_mail.configured(), "send, read, reply"),
        ("Google Calendar", configured(), "what's on today, next meeting"),
        ("Timetable", bool(__import__("aura_timetable").load()), "%d classes remembered" % len(__import__("aura_timetable").load())),
        ("WhatsApp", True, "send by voice (WhatsApp Desktop or Web)"),
        ("Instagram", True, "send DMs by voice"),
        ("Contacts", n > 1, "%d people" % max(0, n - 1) if n > 1 else "say: sync contacts"),
        ("Deepgram", aura_deepgram.available(), "fast listening"),
        ("Cloud brain", bool(cfg.CLOUD_KEY), "fast answers"),
    ]
    return rows


def apps_text():
    rows = apps()
    on = [r for r in rows if r[1]]
    off = [r for r in rows if not r[1]]
    out = ["**Connected**"] + ["- **%s**: %s" % (n, d) for n, _, d in on]
    if off:
        out += ["", "**Not connected**"] + ["- %s: %s" % (n, "add its key in .env" if n != "Contacts" else d) for n, _, d in off]
    return "\n".join(out)


def _say_t(e):
    if e["all_day"]:
        return "all day"
    s = e["start"]
    h = s.hour % 12 or 12
    return ("%d" % h if s.minute == 0 else "%d:%02d" % (h, s.minute)) + (" in the morning" if s.hour < 12 else " in the afternoon" if s.hour < 17 else " in the evening")


def _clean(t):
    return re.sub(r"\s+", " ", re.sub(r"[*_`]", "", t or "")).strip()


def spoken(when="today", events=None, now=None):
    """How a person would say the agenda out loud: short, no lists, no symbols."""
    now = now or dt.datetime.now().astimezone()
    if events is None:
        import aura_timetable
        if not configured() and not aura_timetable.load():
            return "I don't have a calendar or timetable yet. Say connect my calendar, or tell me your timetable."
        events = all_events()
    if when == "next":
        return _clean(agenda("next", events, now))
    day0 = now.replace(hour=0, minute=0, second=0, microsecond=0)
    if when in ("today", "tomorrow", "week"):
        lo = day0 + dt.timedelta(days=1 if when == "tomorrow" else 0)
        hi = lo + dt.timedelta(days=7 if when == "week" else 1)
        label = {"today": "today", "tomorrow": "tomorrow", "week": "this week"}[when]
    else:
        import aura_timetable
        di = aura_timetable.day_index(when)
        di = now.weekday() if di is None else di
        lo = day0 + dt.timedelta(days=(di - now.weekday()) % 7)
        hi = lo + dt.timedelta(days=1)
        label = "on " + when.title()
    got = between(events, lo, hi)
    if when == "today":                                          # what's already over isn't news
        got = [e for e in got if e["all_day"] or e["end"] > now] or got
    if not got:
        return "You're free %s." % label if when != "week" else "Your week is clear."
    parts = ["%s at %s" % (e["title"], _say_t(e)) if not e["all_day"] else "%s, all day" % e["title"] for e in got[:3]]
    lead = "You've got " if len(got) <= 3 else "You've got %d things %s. " % (len(got), label)
    if len(got) <= 3:
        body = ", then ".join(parts) + (" %s" % label if when != "today" else "")
        return lead + body + "."
    return lead + "First is " + ", then ".join(parts[:2]) + ", and %d more. The full list is on your screen." % (len(got) - 2)
