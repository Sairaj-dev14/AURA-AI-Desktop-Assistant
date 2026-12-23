"""aura_proactive.py - AURA speaks up on her own, but only when it is useful and never rudely.

Rules (all deterministic, no LLM, so she can't say something wrong):
  deadline   exam / submission coming up: 3 days, 1 day, and the morning of (each said once, remembered across restarts)
  break      you have been at the PC ~2 h without a real break
  battery    low and not charging
  project    a coding project you haven't touched for 3+ days (max once a day)
Courtesy gate (every message passes it): feature on, not in focus mode, not quiet hours (23:30-07:00), she is not speaking, you are not
talking to her (25 s), at most 3 an hour / 12 a day, 10 min apart. Urgent ones (deadline today, battery < 10%) skip the spacing only.
Voice: "focus mode for 2 hours" / "don't disturb me", "end focus mode", "turn proactive off/on".
"""
import datetime as dt
import os
import random
import threading
import time

import aura_config as cfg
import aura_dates

QUIET = os.getenv("AURA_QUIET_HOURS", "23:30-07:00")
MIN_GAP = int(os.getenv("AURA_PROACTIVE_GAP", "600"))
PER_HOUR = int(os.getenv("AURA_PROACTIVE_HOUR", "3"))
PER_DAY = int(os.getenv("AURA_PROACTIVE_DAY", "12"))
BREAK_AFTER = int(os.getenv("AURA_BREAK_MIN", "120")) * 60
ENABLED_DEFAULT = os.getenv("AURA_PROACTIVE", "1") != "0"


def _hm(s):
    h, m = s.split(":")
    return int(h) * 60 + int(m)


def in_quiet(now, spec=QUIET):
    try:
        a, b = (_hm(x) for x in spec.split("-"))
    except Exception:
        a, b = _hm("23:30"), _hm("07:00")
    cur = now.hour * 60 + now.minute
    return (a <= cur < b) if a < b else (cur >= a or cur < b)


def idle_seconds():
    """Seconds since the last keyboard/mouse input (Windows). None elsewhere."""
    try:
        import ctypes
        from ctypes import wintypes

        class LII(ctypes.Structure):
            _fields_ = [("cbSize", wintypes.UINT), ("dwTime", wintypes.DWORD)]
        li = LII()
        li.cbSize = ctypes.sizeof(li)
        if not ctypes.windll.user32.GetLastInputInfo(ctypes.byref(li)):
            return None
        return max(0.0, (ctypes.windll.kernel32.GetTickCount() - li.dwTime) / 1000.0)
    except Exception:
        return None


def battery():
    """(percent, plugged_in) or None."""
    try:
        import ctypes
        from ctypes import wintypes

        class SPS(ctypes.Structure):
            _fields_ = [("ACLineStatus", ctypes.c_ubyte), ("BatteryFlag", ctypes.c_ubyte), ("BatteryLifePercent", ctypes.c_ubyte),
                        ("SystemStatusFlag", ctypes.c_ubyte), ("BatteryLifeTime", wintypes.DWORD), ("BatteryFullLifeTime", wintypes.DWORD)]
        s = SPS()
        if not ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(s)) or s.BatteryLifePercent > 100:
            return None
        return int(s.BatteryLifePercent), s.ACLineStatus == 1
    except Exception:
        return None


class Nudge:
    def __init__(self, key, text, urgent=False, offer=None):
        self.key, self.text, self.urgent, self.offer = key, text, urgent, offer      # offer: command to run if the user says "yes"


class Proactive:
    def __init__(self, engine, clock=time.time, idle=idle_seconds, batt=battery, mem=None):
        self.e, self.clock, self.idle, self.batt = engine, clock, idle, batt
        self.mem = mem
        self.focus_until = 0.0
        self.sent = []                       # timestamps of spoken nudges
        self.last_input = 0.0
        self.streak_start = None             # start of the current un-broken working streak
        self.last_active = None
        self.said = {}                       # key -> time (in-memory repeat guard)
        self._stop = False

    # ------------------------------------------------------------ settings / voice control
    def enabled(self):
        try:
            return bool(cfg.load_settings().get("proactive", ENABLED_DEFAULT))
        except Exception:
            return ENABLED_DEFAULT

    def set_enabled(self, on):
        cfg.save_setting("proactive", bool(on))

    def focus(self, minutes):
        self.focus_until = self.clock() + max(1, int(minutes)) * 60

    def focus_off(self):
        self.focus_until = 0.0

    def touch(self):
        """Call whenever the user talks/types to AURA."""
        self.last_input = self.clock()

    # ------------------------------------------------------------ gate
    def allowed(self, nudge=None, now=None):
        t = self.clock()
        now = now or dt.datetime.fromtimestamp(t)
        if not self.enabled() or t < self.focus_until or in_quiet(now):
            return False
        try:
            if self.e.speaker.busy:
                return False
        except Exception:
            pass
        if t - self.last_input < 25:
            return False
        recent = [x for x in self.sent if t - x < 86400]
        if len(recent) >= PER_DAY:
            return False
        if nudge and nudge.urgent:
            return True
        if len([x for x in recent if t - x < 3600]) >= PER_HOUR:
            return False
        return not recent or t - recent[-1] >= MIN_GAP

    # ------------------------------------------------------------ rules
    def _track_activity(self):
        idle = self.idle()
        t = self.clock()
        if idle is None:
            return
        if idle >= 600:                                   # 10 idle minutes = a real break: streak resets
            self.streak_start = None
        elif idle < 120:
            if self.streak_start is None:
                self.streak_start = t
            self.last_active = t

    def rule_deadline(self, now):
        mem = self.mem
        if not mem:
            return None
        today = now.date()
        for n, x in mem.upcoming(3, today):
            stage = {0: "0", 1: "1", 2: "3", 3: "3"}[n]
            if stage == "0" and now.hour < 7:
                continue
            if stage in x.get("told", []):
                continue
            who = x["title"]
            if n == 0:
                text = random.choice(["Hey, %s is today. You've got this." % who, "Quick reminder: %s is today. All the best!" % who])
            elif n == 1:
                text = random.choice(["Just so you remember, %s is tomorrow. Want to plan some revision time?" % who, "%s is tomorrow. Maybe an early night?" % who])
            else:
                text = "Heads up: %s is in %d days." % (who, n)
            return Nudge("dl:%s:%s" % (x["id"], stage), text, urgent=(n == 0), offer=None), (x, stage)
        return None

    def rule_break(self, now):
        t = self.clock()
        if self.streak_start is None or t - self.streak_start < BREAK_AFTER:
            return None
        key = "break:%d" % int((t - self.streak_start) // BREAK_AFTER)
        return Nudge(key, random.choice(["You've been at it for a couple of hours. Stretch, sip some water, rest your eyes for a minute?",
                                         "Hey, long stretch at the screen. Take five, you'll come back sharper."]))

    def rule_battery(self, now):
        b = self.batt()
        if not b:
            return None
        pct, plugged = b
        if plugged or pct > 20:
            return None
        if pct <= 10:
            return Nudge("bat:crit:%d" % (self.clock() // 900), "Battery is at %d percent. Please plug in the charger." % pct, urgent=True)
        return Nudge("bat:low:%d" % (self.clock() // 3600), "Battery is at %d percent, maybe plug in soon." % pct)

    def rule_project(self, now):
        mem = self.mem
        if not mem or not (9 <= now.hour < 21) or (self.idle() or 0) > 300:
            return None
        w = mem.last_work("code")
        if not w:
            return None
        days = (self.clock() - w["t"]) / 86400
        if days < 3 or days > 21:
            return None
        return Nudge("proj:%s:%s" % (w["title"], now.date().isoformat()[:7]), "It's been %d days since we worked on %s. Want to pick it up?" % (int(days), w["title"]),
                     offer="continue my last project")

    # ------------------------------------------------------------ one pass (testable) and the loop
    def tick(self, now=None):
        self._track_activity()
        now = now or dt.datetime.fromtimestamp(self.clock())
        for rule in (self.rule_battery, self.rule_deadline, self.rule_break, self.rule_project):
            try:
                r = rule(now)
            except Exception as ex:
                print("proactive rule:", repr(ex)[:80])
                continue
            extra = None
            if isinstance(r, tuple):
                r, extra = r
            if not r or r.key in self.said:
                continue
            if not self.allowed(r, now):
                continue
            self.said[r.key] = self.clock()
            self.sent.append(self.clock())
            if extra:
                x, stage = extra
                x.setdefault("told", []).append(stage)
                try:
                    self.mem._save()
                except Exception:
                    pass
            self._deliver(r)
            return r
        return None

    def _deliver(self, n):
        try:
            self.e.proactive_say(n.text, n.offer)
        except Exception as ex:
            print("proactive deliver:", repr(ex)[:80])

    def start(self):
        def loop():
            time.sleep(45)
            while not self._stop:
                try:
                    self.tick()
                except Exception as ex:
                    print("proactive:", repr(ex)[:80])
                time.sleep(30)
        threading.Thread(target=loop, daemon=True).start()
