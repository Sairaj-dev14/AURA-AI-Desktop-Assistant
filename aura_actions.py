"""aura_actions.py - everything AURA can *do* on the computer.

Every do_<intent>() returns a short, speakable sentence (the old tools returned
text like "APPLICATION PROCESS VERIFIED! PID: 1234 ..." which sounded awful when
read aloud and wasted seconds of speech).
"""
import datetime
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import webbrowser
from pathlib import Path
from urllib.parse import quote_plus

import aura_config as cfg
import aura_winapi as winapi
from aura_apps import AppIndex
from aura_tables import (APP_ALIASES, BROWSER_EXES, BUILTIN, FOLDERS, SEARCH, SETTINGS, SITE_ALIASES, SITES)

_ORDINALS = {1: "first", 2: "second", 3: "third", 4: "fourth", 5: "fifth"}
_EXE_HINT = {"chrome": "chrome", "google chrome": "chrome", "edge": "msedge", "vscode": "code", "code": "code",
             "visual studio code": "code", "word": "winword", "excel": "excel", "powerpoint": "powerpnt",
             "teams": "ms-teams", "file explorer": "explorer", "explorer": "explorer", "notepad": "notepad",
             "calculator": "calculatorapp", "spotify": "spotify", "whatsapp": "whatsapp", "discord": "discord"}
_FALLBACK_WEB = {"spotify": "https://open.spotify.com/", "whatsapp": "https://web.whatsapp.com/",
                 "telegram": "https://web.telegram.org/", "discord": "https://discord.com/app",
                 "teams": "https://teams.microsoft.com/", "word": "https://www.office.com/launch/word",
                 "excel": "https://www.office.com/launch/excel", "powerpoint": "https://www.office.com/launch/powerpoint"}
_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
       "Chrome/124.0 Safari/537.36")

# Kinds whose confirmation we show but don't read aloud (fast, quiet feel)
QUIET_KINDS = {"mouse", "mousemove", "mousenudge", "hotkey", "keys", "scroll", "winstate", "volume", "media", "click", "pick", "type_into"}


def _fmt_dur(secs):
    h, rem = divmod(int(secs), 3600)
    m, s = divmod(rem, 60)
    parts = []
    if h:
        parts.append("%d hour%s" % (h, "" if h == 1 else "s"))
    if m:
        parts.append("%d minute%s" % (m, "" if m == 1 else "s"))
    if s and not h:
        parts.append("%d second%s" % (s, "" if s == 1 else "s"))
    return " ".join(parts) or "0 seconds"


_WEB_ONLY = {"youtube", "google", "gmail", "chatgpt", "claude", "gemini", "perplexity", "github", "drive", "google drive", "google docs",
             "google sheets", "google slides", "calendar", "google calendar", "google maps", "wikipedia", "reddit", "amazon", "flipkart", "youtube music", "maps", "twitter", "x", "linkedin"}
_PROTOCOL_APPS = {"whatsapp": "whatsapp:", "whatsapp desktop": "whatsapp:", "telegram": "tg:", "discord": "discord:",
                  "teams": "msteams:", "microsoft teams": "msteams:", "skype": "skype:", "slack": "slack:", "zoom": "zoommtg:"}


def _protocol_registered(name):
    if os.name != "nt":
        return False
    try:
        import winreg
        winreg.CloseKey(winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, name))
        return True
    except OSError:
        return False


def _browser_path(name):
    exe = BROWSER_EXES.get(name)
    if not exe or os.name != "nt":
        return None
    try:
        import winreg
        for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
            try:
                with winreg.OpenKey(hive, r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths" + "\\" + exe) as k:
                    return winreg.QueryValueEx(k, "")[0]
            except OSError:
                continue
    except Exception:
        pass
    return None


class Actions:
    def __init__(self, say_cb=None, vision=None):
        self.say_cb = say_cb or (lambda s: None)
        self.vision = vision
        self.apps = AppIndex(cfg.DATA / "apps.json")
        self.apps.refresh_async()
        self.timers = []
        self._pgmod = None

    # ------------------------------------------------------------ plumbing
    def run(self, it, ctx):
        fn = getattr(self, "do_" + it.kind, None)
        if not fn:
            return "I don't know how to do %s yet." % it.kind
        try:
            return fn(it, ctx)
        except Exception as e:
            print("ACTION ERROR %s: %r" % (it.kind, e))
            return "I couldn't do that."

    @property
    def pg(self):
        if self._pgmod is None:
            import pyautogui
            pyautogui.FAILSAFE = False
            pyautogui.PAUSE = 0
            self._pgmod = pyautogui
        return self._pgmod

    def preload(self):
        """Import pyautogui off the critical path (it takes ~1 s the first time)."""
        threading.Thread(target=lambda: self.pg, daemon=True).start()

    @staticmethod
    def _start(target):
        if hasattr(os, "startfile"):
            os.startfile(target)
        elif sys.platform == "darwin":
            subprocess.Popen(["open", target])
        else:
            subprocess.Popen(["xdg-open", target])

    def _open_url(self, url, browser=None):
        path = _browser_path(browser) if browser else None
        if path:
            subprocess.Popen([path, url])
        else:
            webbrowser.open(url)

    def _is_own(self, title):
        return title.startswith(cfg.OWN_TITLE)

    def _target_window(self):
        """Foreground window that is NOT AURA's own."""
        fg = winapi.foreground()
        if fg and not self._is_own(fg[1]):
            return fg[0]
        for w in winapi.list_windows():
            if not self._is_own(w["title"]):
                return w["hwnd"]
        return None

    def _focus_target(self):
        fg = winapi.foreground()
        if fg and self._is_own(fg[1]):
            hwnd = self._target_window()
            if hwnd:
                winapi.focus(hwnd)
                time.sleep(0.12)

    def snapshot_foreground(self):
        fg = winapi.foreground()
        return fg[0] if fg else None

    def wait_new_window(self, previous, timeout=3.5):
        return winapi.wait_foreground_change(previous, timeout)

    def _find_windows(self, target):
        t = target.lower().strip()
        t = APP_ALIASES.get(t, t)
        hint = _EXE_HINT.get(target.lower().strip(), _EXE_HINT.get(t, t.replace(" ", "")))
        out = []
        for w in winapi.list_windows():
            if self._is_own(w["title"]):
                continue
            exe = w["exe"].rsplit(".", 1)[0]
            if t in w["title"].lower() or hint == exe or (len(hint) > 3 and hint in exe):
                out.append(w)
        return out

    # ------------------------------------------------------------ simple info
    def do_say(self, it, ctx):
        return it.get("text", "")

    def do_time(self, it, ctx):
        return "It's " + datetime.datetime.now().strftime("%I:%M %p").lstrip("0") + "."

    def do_date(self, it, ctx):
        return "Today is " + datetime.datetime.now().strftime("%A, %d %B %Y") + "."

    def do_battery(self, it, ctx):
        import psutil
        b = psutil.sensors_battery()
        if b is None:
            return "No battery detected."
        return "Battery is at %d percent%s." % (b.percent, " and charging" if b.power_plugged else "")

    def do_system(self, it, ctx):
        import psutil
        cpu = psutil.cpu_percent(interval=0.3)
        mem = psutil.virtual_memory()
        root = os.path.abspath(os.sep)
        disk = psutil.disk_usage(root)
        return "CPU is at %d percent, memory is %d percent used with %.1f gigabytes free, and the main disk is %d percent full." % (
            cpu, mem.percent, mem.available / 1024 ** 3, disk.percent)

    def do_windows(self, it, ctx):
        names, seen = [], set()
        for w in winapi.list_windows():
            if self._is_own(w["title"]) or w["exe"] in seen:
                continue
            seen.add(w["exe"])
            names.append(w["exe"].rsplit(".", 1)[0].replace("applicationframehost", "a Windows app") or w["title"][:30])
        if not names:
            return "I don't see any open windows."
        shown = names[:6]
        return "You have %d apps open: %s." % (len(names), ", ".join(shown))

    def do_active(self, it, ctx):
        fg = winapi.foreground()
        if not fg:
            return "I couldn't tell which window is active."
        return "You're in %s: %s." % (fg[2].rsplit(".", 1)[0] or "an app", fg[1][:80])

    def do_weather(self, it, ctx):
        import requests
        place = (it.get("place") or "").strip()
        try:
            r = requests.get("https://wttr.in/%s" % quote_plus(place), params={"format": "%l: %C, %t, feels %f, humidity %h"},
                             headers={"User-Agent": "curl/8"}, timeout=3.5)
            r.raise_for_status()
            return r.text.strip().replace("+", "")
        except Exception:
            return self.do_search(type(it)("search", {"query": "weather " + place, "site": "google"}), ctx)

    # ------------------------------------------------------------ opening things
    def do_open(self, it, ctx):
        raw = (it.get("target") or "").strip()
        browser = it.get("browser")
        key = raw.lower()
        if key.endswith(" settings") and key[:-9] in SETTINGS:
            key = key[:-9]

        if key in ("aura folder", "aura project", "aura ai folder", "aura ai", "aura files", "aura"):
            self._start(str(cfg.ROOT))
            return "Opening the AURA folder."
        if key in FOLDERS:
            self._start(FOLDERS[key])
            ctx.last_kind, ctx.last_target = "open", key
            return "Opening %s." % key
        if key in SETTINGS:
            self._start(SETTINGS[key])
            return "Opening %s settings." % key if key != "settings" else "Opening Settings."
        scheme = _PROTOCOL_APPS.get(key)
        if scheme and _protocol_registered(scheme.rstrip(":")):            # installed desktop app (WhatsApp, Telegram, Discord...)
            self._start(scheme)
            ctx.last_kind, ctx.last_target = "open", key
            return "Opening %s." % ("WhatsApp" if key.startswith("whats") else key.title())
        if not browser and key not in _WEB_ONLY:                              # an installed app beats its website (Spotify, Netflix, Notion...)
            ent, sc = self.apps.find_scored(APP_ALIASES.get(key, key))
            if ent and sc >= 84 and self.apps.launch(ent):
                ctx.last_kind, ctx.last_target = "open", key
                return "Opening %s." % ent["name"]
        if key in SITES:
            url = SITES[key]
            self._open_url(url, browser)
            ctx.last_kind, ctx.last_url, ctx.last_target = "open", url, key
            ctx.last_site = SITE_ALIASES.get(key, key) if SITE_ALIASES.get(key, key) in SEARCH else ""
            return "Opening %s." % ("ChatGPT" if key == "chatgpt" else key.title() if len(key) > 3 else key.upper())
        if key in BUILTIN:
            try:
                self._start(BUILTIN[key])
                return "Opening %s." % key
            except OSError:
                pass
        # installed apps (fuzzy)
        entry = self.apps.find(APP_ALIASES.get(key, key))
        if entry and self.apps.launch(entry):
            ctx.last_kind, ctx.last_target = "open", key
            return "Opening %s." % entry["name"]
        if self.apps.stale(1) or not self.apps.entries:                     # maybe it was installed after the last scan: rescan once, then retry
            self.apps.refresh_sync(25)
            entry = self.apps.find(APP_ALIASES.get(key, key))
            if entry and self.apps.launch(entry):
                ctx.last_kind, ctx.last_target = "open", key
                return "Opening %s." % entry["name"]
        # browsers / PATH executables (before the index finishes building on first run)
        bp = _browser_path(key)
        if bp:
            subprocess.Popen([bp])
            return "Opening %s." % key
        exe = shutil.which(key)
        if exe:
            subprocess.Popen([exe])
            return "Opening %s." % key
        if re.fullmatch(r"[a-z0-9][a-z0-9-]*(?:\.[a-z0-9-]+)+(?:/\S*)?", key):
            self._open_url("https://" + key, browser)
            ctx.last_kind, ctx.last_url, ctx.last_target = "open", "https://" + key, key
            return "Opening %s." % key
        p = Path(raw).expanduser()
        if len(raw) > 2 and p.exists():
            self._start(str(p))
            return "Opening %s." % p.name
        if key in _FALLBACK_WEB:
            self._open_url(_FALLBACK_WEB[key], browser)
            return "%s isn't installed, so I opened the web version." % ("WhatsApp" if key.startswith("whats") else key.title())
        if os.getenv("AURA_START_FALLBACK") == "1" and 0 < len(raw.split()) <= 3 and re.fullmatch(r"[\w .&'+-]+", raw):
            return self._start_menu_open(raw)                      # opt-in only: it pops the Start/Search box
        close = self.apps.suggest(raw)
        if close:
            return "I couldn't find %s. Did you mean %s?" % (raw, " or ".join(close[:2]))
        return "I couldn't find an app called %s." % raw

    def _start_menu_open(self, name):
        pg = self.pg
        pg.press("win")
        time.sleep(0.35)
        pg.write(name, interval=0.01)
        time.sleep(0.7)
        pg.press("enter")
        return "Opening %s." % name

    # ------------------------------------------------------------ mouse (instant, no vision)
    def do_mouse(self, it, ctx):
        act = it.get("action", "left")
        pg = self.pg
        if act == "double":
            pg.doubleClick()
        elif act == "triple":
            pg.tripleClick()
        elif act == "right":
            pg.rightClick()
        elif act == "middle":
            pg.middleClick()
        else:
            pg.click()
        return "%s click." % act.title()

    def do_mousemove(self, it, ctx):
        w, h = self.pg.size()
        where = it.get("where", "center")
        fx = 0.12 if "left" in where else 0.88 if "right" in where else 0.5
        fy = 0.12 if "top" in where else 0.88 if "bottom" in where else 0.5
        self.pg.moveTo(int(w * fx), int(h * fy), duration=0.05)
        return "Moved."

    def do_mousenudge(self, it, ctx):
        d, px = it.get("direction"), it.get("px", 150)
        dx, dy = {"left": (-px, 0), "right": (px, 0), "up": (0, -px), "down": (0, px)}[d]
        self.pg.moveRel(dx, dy, duration=0.03)
        return "Moved."

    def do_open_last(self, it, ctx):
        if ctx.last_url:
            self._open_url(ctx.last_url)
            return "Opening %s." % (ctx.last_target or "it")
        return "I don't have anything to open yet."

    def do_search(self, it, ctx):
        q = (it.get("query") or "").strip()
        site = SITE_ALIASES.get(it.get("site", "google"), it.get("site", "google"))
        tpl = SEARCH.get(site, SEARCH["google"])
        url = tpl.format(q=quote_plus(q))
        if site == "youtube":
            url += "&sp=EgIQAQ%253D%253D"                       # videos only
        self._open_url(url)
        ctx.last_kind, ctx.last_site, ctx.last_url, ctx.last_target = "search", site, url, site
        ctx.last_query = q
        names = {"youtube": "YouTube", "github": "GitHub", "flipkart": "Flipkart", "stackoverflow": "Stack Overflow"}
        return "Searching for %s." % q if site == "google" else "Searching %s for %s." % (names.get(site, site.title()), q)

    @staticmethod
    def _youtube_ids(q):
        import requests
        r = requests.get("https://www.youtube.com/results",
                         params={"search_query": q, "sp": "EgIQAQ%3D%3D"},
                         headers={"User-Agent": _UA, "Accept-Language": "en-US,en;q=0.9"},
                         cookies={"CONSENT": "YES+1"}, timeout=3.5)
        seen = []
        for v in re.findall(r'"videoId":"([\w-]{11})"', r.text):
            if v not in seen:
                seen.append(v)
        return seen

    @staticmethod
    def _youtube_first_video(q):
        import requests
        r = requests.get("https://www.youtube.com/results",
                         params={"search_query": q, "sp": "EgIQAQ%3D%3D"},
                         headers={"User-Agent": _UA, "Accept-Language": "en-US,en;q=0.9"},
                         cookies={"CONSENT": "YES+1"}, timeout=3.5)
        ids = re.findall(r'"videoId":"([\w-]{11})"', r.text)
        return ids[0] if ids else None

    def do_play(self, it, ctx):
        q, svc = it.get("query", ""), it.get("service", "youtube")
        if svc == "spotify":
            if _protocol_registered("spotify"):
                self._start("spotify:search:" + quote_plus(q))
            else:
                self._open_url(SEARCH["spotify"].format(q=quote_plus(q)))
            ctx.last_kind, ctx.last_site = "play", "spotify"
            return "Searching Spotify for %s." % q
        vid = None
        try:
            vid = self._youtube_first_video(q)
        except Exception:
            pass
        if vid:
            url = "https://www.youtube.com/watch?v=" + vid
            self._open_url(url)
            ctx.last_url = url
            ctx.last_kind, ctx.last_site, ctx.last_target = "play", "youtube", "youtube"
            return "Playing %s on YouTube." % q
        return self.do_search(type(it)("search", {"query": q, "site": "youtube"}), ctx)

    def do_pick(self, it, ctx):
        n = it.get("n", 1)
        if ctx.last_site == "youtube" and getattr(ctx, "last_query", ""):          # instant: no screenshot, no model
            try:
                ids = self._youtube_ids(ctx.last_query)
                if len(ids) >= n:
                    url = "https://www.youtube.com/watch?v=" + ids[n - 1]
                    self._open_url(url)
                    ctx.last_url = url
                    return "Opening the %s result." % _ORDINALS.get(n, str(n))
            except Exception:
                pass
        if not self.vision:
            return "I can't look at the screen right now."
        ok = self.vision.click_target(
            "the %s main video or search result thumbnail on this page (ignore ads, Shorts shelves, sidebars and menus)" % _ORDINALS.get(n, str(n)))
        return "Opening the %s result." % _ORDINALS.get(n, str(n)) if ok else "I couldn't find the %s result." % _ORDINALS.get(n, str(n))

    # ------------------------------------------------------------ media / volume
    def do_media(self, it, ctx):
        act = it.get("action")
        vk = {"playpause": winapi.VK_PLAYPAUSE, "next": winapi.VK_NEXT, "prev": winapi.VK_PREV}.get(act)
        winapi.tap_vk(vk)
        return {"playpause": "Play pause.", "next": "Next track.", "prev": "Previous track."}.get(act, "Done.")

    def do_volume(self, it, ctx):
        act = it.get("action")
        if act == "mute":
            winapi.tap_vk(winapi.VK_MUTE)
            return "Toggled mute."
        if act in ("up", "down"):
            presses = max(1, round(it.get("step", 10) / 2))             # one key press = 2 %
            winapi.tap_vk(winapi.VK_VOL_UP if act == "up" else winapi.VK_VOL_DOWN, presses)
            return "Volume %s." % act
        level = max(0, min(100, int(it.get("level", 50))))
        winapi.tap_vk(winapi.VK_VOL_DOWN, 50)
        winapi.tap_vk(winapi.VK_VOL_UP, round(level / 2))
        return "Volume %d percent." % level

    # ------------------------------------------------------------ keyboard / window control
    def do_hotkey(self, it, ctx):
        self._focus_target()
        keys = it.get("keys")
        if len(keys) == 1:
            self.pg.press(keys[0])
        else:
            self.pg.hotkey(*keys)
        return it.get("say", "Done.")

    def do_keys(self, it, ctx):
        self._focus_target()
        keys = it.get("keys")
        self.pg.hotkey(*keys) if len(keys) > 1 else self.pg.press(keys[0])
        return "Pressed %s." % "+".join(keys)

    def do_scroll(self, it, ctx):
        self._focus_target()
        d = it.get("direction")
        if d == "top":
            self.pg.press("home")
        elif d == "bottom":
            self.pg.press("end")
        else:
            notches = max(1, min(int(it.get("amount", 5)), 40))
            self.pg.scroll((notches if d == "up" else -notches) * 120)   # 120 units = one wheel notch
        return "Scrolled %s." % d

    def do_winstate(self, it, ctx):
        hwnd = self._target_window()
        if not hwnd:
            return "I couldn't find a window."
        winapi.show(hwnd, it.get("state"))
        return {"min": "Minimized.", "max": "Maximized.", "restore": "Restored."}[it.get("state")]

    def do_close_app(self, it, ctx):
        wins = self._find_windows(it.get("target", ""))
        if not wins:
            return "I couldn't find %s open." % it.get("target")
        for w in wins:
            winapi.close(w["hwnd"])
        return "Closing %s." % it.get("target")

    def do_focus(self, it, ctx):
        wins = self._find_windows(it.get("target", ""))
        if wins:
            winapi.focus(wins[0]["hwnd"])
            return "Switched to %s." % it.get("target")
        return self.do_open(type(it)("open", {"target": it.get("target"), "browser": None}), ctx)

    # ------------------------------------------------------------ power
    def do_power(self, it, ctx):
        """Close every app window gracefully, then shut down; /f force-ends whatever is left in 15 s.
        'cancel' (or 'cancel shutdown') aborts during that window."""
        act = it.get("action", "shutdown")
        me = cfg.OWN_TITLE
        for w in winapi.list_windows():
            if not w["title"].startswith(me):
                winapi.close(w["hwnd"])
        flag = "/r" if act == "restart" else "/s"
        subprocess.Popen(["shutdown", flag, "/f", "/t", "15"], creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        self.power_pending = True
        return "%s in 15 seconds. Say cancel to stop it." % ("Restarting" if act == "restart" else "Shutting down")

    def cancel_power(self):
        if not getattr(self, "power_pending", False):
            return False
        subprocess.Popen(["shutdown", "/a"], creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        self.power_pending = False
        return True

    def do_power_cancel(self, it, ctx):
        return "Cancelled." if self.cancel_power() else "Nothing to cancel."

    def do_lock(self, it, ctx):
        winapi.lock_workstation()
        return "Locking the computer."

    def do_screenshot(self, it, ctx):
        import mss
        folder = winapi.known_folder("pictures") / "AURA Screenshots"
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / ("aura_%s.png" % datetime.datetime.now().strftime("%Y%m%d_%H%M%S"))
        with mss.mss() as sct:
            sct.shot(mon=1, output=str(path))
        return "Screenshot saved to your Pictures folder."

    # ------------------------------------------------------------ timers / notes / files
    def do_timer(self, it, ctx):
        secs, label = int(it.get("seconds") or 0), (it.get("label") or "").strip()
        if secs <= 0:
            return "How long should the timer be?"
        msg = ("Reminder: %s." % label) if label else "Your %s timer is up." % _fmt_dur(secs)

        def fire():
            self.say_cb(msg)
            try:
                import winsound
                for _ in range(3):
                    winsound.Beep(1000, 180)
            except Exception:
                pass
        t = threading.Timer(secs, fire)
        t.daemon = True
        t.start()
        self.timers.append(t)
        return "Okay, %s in %s." % ("I'll remind you" if label else "timer set", _fmt_dur(secs)) if label else "Timer set for %s." % _fmt_dur(secs)

    def do_timer_cancel(self, it, ctx):
        n = 0
        for t in self.timers:
            if t.is_alive():
                t.cancel()
                n += 1
        self.timers.clear()
        return "Cancelled %d timer%s." % (n, "" if n == 1 else "s") if n else "You have no active timers."

    def _notes_dir(self):
        d = winapi.known_folder("documents") / cfg.SAFE_FOLDER_NAME
        d.mkdir(parents=True, exist_ok=True)
        return d

    def do_note(self, it, ctx):
        f = self._notes_dir() / "AURA_notes.txt"
        with open(f, "a", encoding="utf-8") as fh:
            fh.write("[%s] %s\n" % (datetime.datetime.now().strftime("%Y-%m-%d %H:%M"), it.get("text", "")))
        return "Noted."

    def do_create_file(self, it, ctx):
        name = Path(re.sub(r"\s+dot\s+", ".", it.get("name", "").strip())).name
        name = re.sub(r"[^\w.\- ]", "", name).strip().replace(" ", "_")
        if not name:
            return "What should I call the file?"
        if not Path(name).suffix:
            name += ".txt"
        path = self._notes_dir() / name
        if path.exists():
            return "A file called %s already exists. I didn't overwrite it." % name
        path.write_text("", encoding="utf-8")
        return "Created %s in your %s folder." % (name, cfg.SAFE_FOLDER_NAME) if path.exists() else "I couldn't create the file."

    # ------------------------------------------------------------ on-screen targets (UI Automation first, vision second)
    def do_click(self, it, ctx):
        if not self.vision:
            return "I can't look at the screen right now."
        self._focus_target()
        t = it.get("target", "")
        if self._locate_and_click(t):
            return "Clicked %s." % t
        return "I couldn't find %s on the screen." % t

    def _locate_and_click(self, t):
        """UI Automation (exact) and OCR (fast) first; the slow vision model is the last resort."""
        hwnd = self._target_window()
        v = self.vision
        steps = [lambda: v.ocr_click(t, hwnd), lambda: v.uia_click(t, hwnd)] if v.is_browser_active() else \
                [lambda: v.uia_click(t, hwnd), lambda: v.ocr_click(t, hwnd)]
        steps.append(lambda: v.click_target("the UI element labelled or described as: " + t))
        return any(step() for step in steps)

    _GENERIC_BOX = {"text box", "textbox", "box", "field", "input", "text field", "text area", "here", "input box",
                    "message box", "chat box", "text input", "typing box", "type box"}

    def do_type_into(self, it, ctx):
        import aura_writer
        text, t = it.get("text", ""), (it.get("target", "") or "").lower().strip()
        self._focus_target()
        bare = re.sub(r"^(?:the |a |an |this |that )", "", t)
        if bare in self._GENERIC_BOX or not self.vision:                 # "type hi in the text box": whatever has focus
            aura_writer.paste_text(text)
            return "Typed it."
        name = re.sub(r"\s*(?:box|field|bar|textbox|input|area|prompt)$", "", bare).strip() or bare
        hwnd, v = self._target_window(), self.vision
        steps = [lambda: v.ocr_click(name, hwnd), lambda: v.uia_focus(name, hwnd)] if v.is_browser_active() else \
                [lambda: v.uia_focus(name, hwnd), lambda: v.ocr_click(name, hwnd)]
        found = any(step() for step in steps)
        if not found and "search" in bare and v.is_browser_active():
            self.pg.press("/")                                         # YouTube, Google, GitHub... focus their search box on "/"
            time.sleep(0.15)
            found = True
        if not found:
            found = v.click_target("the text input called: " + t)
        if not found:
            return "I couldn't find the %s." % t
        time.sleep(0.05)
        aura_writer.paste_text(text)
        return "Typed it."
