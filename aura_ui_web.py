"""aura_ui_web.py - the new AURA interface: a 3D "Obsidian & Gold" workspace that opens in its own app window.

No extra installs: AURA runs a tiny local server (127.0.0.1 only, protected by a random key) and opens aura_web/index.html in a
Microsoft Edge / Chrome "app window" (no tabs, no address bar). Same engine, same events as the old Tk window.
If anything about this fails, main.py falls back to the classic Tk window (aura_ui.py).
"""
import json
import os
import queue
import secrets
import shutil
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import aura_chats
import aura_config as cfg

ROOT = Path(__file__).resolve().parent
WEB = ROOT / "aura_web"


def find_browser():
    cands = []
    for var in ("ProgramFiles(x86)", "ProgramFiles", "LocalAppData"):
        base = os.environ.get(var)
        if base:
            cands += [Path(base) / "Microsoft/Edge/Application/msedge.exe", Path(base) / "Google/Chrome/Application/chrome.exe"]
    for c in cands:
        if c.exists():
            return str(c)
    for name in ("msedge", "chrome", "google-chrome", "chromium"):
        p = shutil.which(name)
        if p:
            return p
    return None


class Hub:
    """Event log + fan-out to every open window (so closing and reopening the window shows the same conversation)."""
    def __init__(self):
        self.events, self.n, self.clients = [], 0, 0
        self.cv = threading.Condition()

    def push(self, ev):
        with self.cv:
            if ev.get("t") in ("live", "level") and self.events and self.events[-1][2] == ev["t"]:
                self.events.pop()                              # these are throwaway: keep only the newest, never grow the log
            self.n += 1
            self.events.append((self.n, json.dumps(ev, ensure_ascii=False), ev.get("t")))
            if len(self.events) > 6000:
                self.events = self.events[-4000:]
            self.cv.notify_all()

    def reset(self, keep=()):
        with self.cv:
            self.events = [e for e in self.events if json.loads(e[1]).get("t") in keep]
            self.cv.notify_all()


class AuraWebUI:
    def __init__(self, engine_factory, background=False):
        self.q = queue.Queue()
        self.hub = Hub()
        self.key = secrets.token_urlsafe(16)
        self.tray = None
        self.voice_on, self.gest_on = True, False
        self._last_open = 0.0
        self.cur_chat, self._sbuf = None, ""
        self._html = (WEB / "index.html").read_bytes()
        self._start_server()                                   # raises if it cannot -> main.py falls back to the Tk window
        self.engine = engine_factory(self.q.put)
        self.hub.push({"t": "mode", "m": self.engine.mode})
        import startup
        startup.show_cb = lambda: self.q.put(("ui", "show"))
        self._start_tray()
        self.engine.start()
        if not background:
            self.open_window()

    # ------------------------------------------------------------ server
    def _start_server(self):
        ui = self

        class H(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *a):
                pass

            def _ok(self):
                host = (self.headers.get("Host") or "").split(":")[0]
                org = self.headers.get("Origin")
                return host in ("127.0.0.1", "localhost") and (not org or urlparse(org).hostname in ("127.0.0.1", "localhost"))

            def _send(self, code, body, ctype="application/json"):
                if isinstance(body, (dict, list)):
                    body = json.dumps(body).encode()
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                u = urlparse(self.path)
                q = parse_qs(u.query)
                if not self._ok() or (q.get("k") or [""])[0] != ui.key:
                    return self._send(403, b"forbidden", "text/plain")
                if u.path == "/":
                    return self._send(200, ui._html, "text/html; charset=utf-8")
                if u.path == "/state":
                    return self._send(200, ui.state())
                if u.path == "/voices":
                    return self._send(200, ui.voice_list())
                if u.path == "/apps":
                    try:
                        import aura_calendar
                        rows = [{"name": n, "on": bool(o), "note": d} for n, o, d in aura_calendar.apps()]
                    except Exception:
                        rows = []
                    return self._send(200, json.dumps(rows).encode("utf-8"))
                if u.path == "/chats":
                    return self._send(200, aura_chats.listing((q.get("q") or [""])[0]))
                if u.path == "/events":
                    return self._sse(int((q.get("since") or ["0"])[0] or 0))
                self._send(404, b"not found", "text/plain")

            def _sse(self, last):
                try:
                    last = max(last, int(self.headers.get("Last-Event-ID") or 0))
                except ValueError:
                    pass
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Connection", "keep-alive")
                self.end_headers()
                hub = ui.hub
                with hub.cv:
                    hub.clients += 1
                try:
                    while True:
                        with hub.cv:
                            batch = [e for e in hub.events if e[0] > last]
                            if not batch:
                                hub.cv.wait(timeout=12)
                                batch = [e for e in hub.events if e[0] > last]
                        out = b""
                        for i, data, _t in batch:
                            out += ("id: %d\ndata: %s\n\n" % (i, data)).encode()
                            last = i
                        self.wfile.write(out or b": keep-alive\n\n")
                        self.wfile.flush()
                except Exception:
                    pass
                finally:
                    with hub.cv:
                        hub.clients -= 1

            def do_POST(self):
                if not self._ok() or self.headers.get("X-Aura-Key") != ui.key:
                    return self._send(403, b"forbidden", "text/plain")
                try:
                    n = int(self.headers.get("Content-Length") or 0)
                    data = json.loads(self.rfile.read(n) or b"{}")
                except Exception:
                    data = {}
                cmd = urlparse(self.path).path.rsplit("/", 1)[-1]
                try:
                    ui.command(cmd, data)
                except Exception as e:
                    print("UI command error:", cmd, repr(e))
                self._send(200, {"ok": True})

        ThreadingHTTPServer.daemon_threads = True
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def state(self):
        e = self.engine
        return {"owner": getattr(cfg, "OWNER", ""), "mode": e.mode, "gestures": self.gest_on, "voice": self.voice_on,
                "provider": getattr(e.brain, "provider", "local")}

    def command(self, cmd, d):
        e = self.engine
        if cmd == "send":
            t = str(d.get("text", "")).strip()
            if t:
                e.submit_text(t)
        elif cmd == "stop":
            e.stop_all()
        elif cmd == "mode":
            e.set_mode(str(d.get("mode", "casual")))
        elif cmd == "gestures":
            e.set_gestures(bool(d.get("on")))
        elif cmd == "voice":
            self.voice_on = bool(d.get("on"))
            e.set_voice(self.voice_on)
            self.hub.push({"t": "voice", "on": self.voice_on})
        elif cmd == "voice_try":
            self.voice_try(d, save=False)
        elif cmd == "voice_use":
            self.voice_try(d, save=True)
        elif cmd == "voice_revert":
            try:
                import aura_tts
                self.engine.speaker.stop()
                self.engine.speaker.change_voice(cfg.TTS_VOICE)
                aura_tts.apply_voice(cfg.TTS_VOICE)
            except Exception:
                pass
        elif cmd == "new":
            self.new_chat()
        elif cmd == "open":
            self.open_chat(str(d.get("id", "")))
        elif cmd == "delete":
            cid = str(d.get("id", ""))
            aura_chats.delete(cid)
            if cid == self.cur_chat:
                self.new_chat()
            self.hub.push({"t": "chats"})
        elif cmd == "rename":
            aura_chats.rename(str(d.get("id", "")), str(d.get("title", "")))
            self.hub.push({"t": "chats"})

    # ------------------------------------------------------------ voice picker
    _VOICES = None
    _PREFER = ["AvaMultilingual", "EmmaMultilingual", "Jenny", "Aria", "Michelle", "Ana", "Sara", "Nancy", "Jane", "Ashley", "Cora", "Amber", "Elizabeth", "Monica",
               "Sonia", "Libby", "Maisie", "Natasha", "Annette", "Clara", "VivienneMultilingual", "SeraphinaMultilingual", "AndrewMultilingual", "BrianMultilingual", "Guy", "Davis"]

    def voice_list(self):
        import aura_tts
        if AuraWebUI._VOICES is None:
            rows = []
            try:
                import asyncio
                import edge_tts
                vs = asyncio.run(asyncio.wait_for(edge_tts.list_voices(), 10))
                for v in vs:
                    loc, sid = v.get("Locale", ""), v.get("ShortName", "")
                    if loc.startswith("en-") or "Multilingual" in sid:
                        rows.append({"id": sid, "gender": v.get("Gender", ""), "locale": loc})
            except Exception as e:
                print("voice list from the web failed, using the built-in list:", repr(e)[:70])
                for sid in ("en-US-AvaMultilingualNeural", "en-US-EmmaMultilingualNeural", "en-US-JennyNeural", "en-US-AriaNeural", "en-US-MichelleNeural", "en-US-AnaNeural",
                            "en-US-SaraNeural", "en-US-NancyNeural", "en-US-JaneNeural", "en-US-AshleyNeural", "en-US-CoraNeural", "en-US-AmberNeural", "en-US-MonicaNeural",
                            "en-GB-SoniaNeural", "en-GB-LibbyNeural", "en-GB-MaisieNeural", "en-AU-NatashaNeural", "en-AU-AnnetteNeural", "en-CA-ClaraNeural",
                            "fr-FR-VivienneMultilingualNeural", "de-DE-SeraphinaMultilingualNeural", "en-US-AndrewMultilingualNeural", "en-US-BrianMultilingualNeural",
                            "en-US-GuyNeural", "en-US-DavisNeural", "en-GB-RyanNeural"):
                    rows.append({"id": sid, "gender": "Male" if any(m in sid for m in ("Andrew", "Brian", "Guy", "Davis", "Ryan")) else "Female", "locale": sid[:5]})
            def rank(r):
                for i, k in enumerate(AuraWebUI._PREFER):
                    if k in r["id"]:
                        return (0, i)
                return (1, 0 if r["locale"] == "en-US" else 1, r["id"])
            rows = [r for r in rows if "-IN-" not in r["id"]]                       # no Indian voices (asked not to)
            rows.sort(key=rank)
            for r in rows:
                nm = r["id"].split("-", 2)[2].replace("Neural", "").replace("Multilingual", "")
                r["name"] = nm
                r["tag"] = {"en-US": "US", "en-GB": "UK", "en-AU": "Australia", "en-CA": "Canada", "en-IE": "Ireland", "fr-FR": "French accent", "de-DE": "German accent"}.get(r["locale"], r["locale"])
                r["multi"] = "Multilingual" in r["id"]
            AuraWebUI._VOICES = rows
        out = []
        for r in AuraWebUI._VOICES:
            t = aura_tts.tweak_for(r["id"])
            out.append(dict(r, tune=list(t), current=(r["id"] == cfg.TTS_VOICE)))
        return out

    def voice_try(self, d, save=False):
        import aura_tts
        vid = str(d.get("id", ""))
        r, p, v = int(d.get("rate", 0)), int(d.get("pitch", 0)), int(d.get("vol", 0))
        sp = self.engine.speaker
        if not sp.change_voice(vid):
            self.hub.push({"t": "log", "role": "system", "text": "The voice picker needs the neural voice (internet) to be running."})
            return
        aura_tts.set_tweak(r, p, v)
        if save:
            cfg.TTS_VOICE = vid
            cfg.save_setting("voice2", vid)
            aura_tts.save_tune(vid, r, p, v)
            self.hub.push({"t": "voice_saved", "id": vid})
        sp.stop()
        sp._last_key = ""
        name = vid.split("-", 2)[2].replace("Neural", "").replace("Multilingual", "")
        sp.say(("Okay, I'll sound like this from now on. Do you like it, %s?" if save else "Hey %s, it's me. How do I sound to you?") % cfg.OWNER)

    # ------------------------------------------------------------ chat history
    def new_chat(self):
        self.engine.new_session()
        self.cur_chat, self._sbuf = None, ""
        self.hub.reset(keep=("mode", "gestures", "voice"))
        self.hub.push({"t": "clear"})
        self.hub.push({"t": "chat", "id": ""})

    def open_chat(self, cid):
        c = aura_chats.load(cid)
        if not c:
            return
        self.engine.new_session()
        self.cur_chat, self._sbuf = cid, ""
        self.hub.reset(keep=("mode", "gestures", "voice"))
        self.hub.push({"t": "clear"})
        for m in c["messages"]:
            self.hub.push({"t": "log", "role": m["role"], "text": m["text"], "quiet": True})
        self.hub.push({"t": "chat", "id": cid})
        try:                                              # so she remembers what was said when you continue an old chat
            self.engine.brain.history = [{"role": "user" if m["role"] == "you" else "assistant", "content": m["text"][:600]}
                                         for m in c["messages"] if m["role"] in ("you", "aura")][-12:]
        except Exception:
            pass

    def _store(self, role, text):
        """Save what was said. A chat is created when you send the first message (never for the start-up greeting)."""
        if role not in ("you", "aura") or not text:
            return
        if self.cur_chat is None:
            if role != "you":
                return
            self.cur_chat = aura_chats.create(text)
            self.hub.push({"t": "chat", "id": self.cur_chat})
        aura_chats.append(self.cur_chat, role, text)
        self.hub.push({"t": "chats"})

    # ------------------------------------------------------------ window
    def url(self):
        return "http://127.0.0.1:%d/?k=%s" % (self.port, self.key)

    def open_window(self):
        if time.time() - self._last_open < 2.5:
            return
        self._last_open = time.time()
        exe = find_browser()
        if not exe:
            import webbrowser
            webbrowser.open(self.url())
            return
        prof = cfg.DATA / "webprofile"
        prof.mkdir(exist_ok=True)
        args = [exe, "--app=" + self.url(), "--window-size=1340,880", "--user-data-dir=" + str(prof), "--no-first-run",
                "--no-default-browser-check", "--disable-features=Translate,msEdgeSidebarV2", "--disable-session-crashed-bubble"]
        try:
            subprocess.Popen(args, close_fds=True)
        except Exception as e:
            print("Could not open the AURA window:", repr(e))
            import webbrowser
            webbrowser.open(self.url())

    def show(self):
        import aura_hotkey
        if self.hub.clients > 0 and aura_hotkey.bring_to_front():
            self.hub.push({"t": "focus"})
        elif self.hub.clients > 0:
            self.hub.push({"t": "focus"})
            self._last_open = 0
            self.open_window()
        else:
            self.open_window()

    # ------------------------------------------------------------ tray
    def _start_tray(self):
        try:
            import pystray
            from PIL import Image, ImageDraw
            img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
            d = ImageDraw.Draw(img)
            d.ellipse((3, 3, 61, 61), fill=(14, 12, 10, 255), outline=(205, 168, 94, 255), width=3)
            d.ellipse((20, 20, 44, 44), fill=(232, 203, 140, 255))
            menu = pystray.Menu(pystray.MenuItem("Open AURA", lambda: self.q.put(("ui", "show")), default=True),
                                pystray.MenuItem("Quit AURA", lambda: self.q.put(("quit",))))
            self.tray = pystray.Icon("AURA", img, "AURA - listening", menu)
            self.tray.run_detached()
        except Exception as e:
            print("Tray unavailable (pip install pystray):", repr(e))
            self.tray = None

    # ------------------------------------------------------------ event pump (main thread)
    def _dispatch(self, ev):
        k = ev[0]
        if k == "log":
            self.hub.push({"t": "log", "role": ev[1], "text": ev[2]})
            self._store(ev[1], ev[2])
        elif k == "level":
            self.hub.push({"t": "level", "v": ev[1]})
        elif k == "live":
            self.hub.push({"t": "live", "text": ev[1]})
        elif k == "status":
            self.hub.push({"t": "status", "s": ev[1]})
        elif k == "stream_start":
            self._sbuf = ""
            self.hub.push({"t": k})
        elif k == "stream_end":
            self.hub.push({"t": k})
            if self._sbuf.strip():
                self._store("aura", self._sbuf.strip())
            self._sbuf = ""
        elif k == "stream":
            self._sbuf += ev[1]
            self.hub.push({"t": "stream", "text": ev[1]})
        elif k == "latency":
            self.hub.push({"t": "latency", "ms": ev[1], "route": ev[2], "provider": getattr(self.engine.brain, "provider", "")})
        elif k == "mode":
            self.hub.push({"t": "mode", "m": ev[1]})
        elif k == "gestures":
            self.gest_on = bool(ev[1])
            self.hub.push({"t": "gestures", "on": self.gest_on})
        elif k == "ui":
            self.show() if ev[1] == "show" else None
        elif k == "quit":
            self.quit()

    def run(self):
        self._running = True
        try:
            import aura_hotkey
            hk = aura_hotkey.register(lambda: self.q.put(("ui", "show")))
            if hk:
                print("Shortcut %s opens AURA from anywhere." % hk.upper())
        except Exception as e:
            print("hotkey unavailable:", repr(e)[:80])
        try:
            while self._running:
                try:
                    ev = self.q.get(timeout=0.4)
                except queue.Empty:
                    continue
                self._dispatch(ev)
        except KeyboardInterrupt:
            self.quit()

    def quit(self):
        self._running = False
        try:
            if self.tray:
                self.tray.stop()
        except Exception:
            pass
        try:
            self.engine.shutdown()
        finally:
            try:
                self.server.shutdown()
            except Exception:
                pass
            threading.Timer(2.0, lambda: os._exit(0)).start()
