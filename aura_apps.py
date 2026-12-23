"""aura_apps.py - 'open anything installed'.

Builds an index of every Start-menu app (classic + Microsoft Store) in the
background, caches it to disk, and fuzzy-matches spoken names against it - so
"open spotify", "open whatsapp", "open davinci resolve" all work with no LLM
call and no hard-coded app list.
"""
import json
import os
import re
import subprocess
import threading
import time
from difflib import SequenceMatcher


def _norm(s):
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9 ]", " ", s.lower())).strip()


_NOISE = re.compile(r"\b(uninstall\w*|readme|read me|help|documentation|docs|license|release notes|what'?s new|repair|installer|setup|update\w*|manual|website|web site|support|about|changelog|debug|crash\w*|redistributable)\b")


def _compact(s):
    return s.replace(" ", "")


_SAY = {"vs code": "visual studio code", "vscode": "visual studio code", "v s code": "visual studio code", "vs": "visual studio",
        "notepad plus plus": "notepad", "ms word": "word", "ms excel": "excel", "ms powerpoint": "powerpoint", "power point": "powerpoint",
        "whats app": "whatsapp", "you tube": "youtube", "pycharm community": "pycharm", "cmd": "command prompt", "terminal": "terminal",
        "task manager": "task manager", "control panel": "control panel", "file explorer": "file explorer", "explorer": "file explorer",
        "paint": "paint", "snipping tool": "snipping tool", "calc": "calculator", "calculator": "calculator", "sticky notes": "sticky notes"}


def score(q, n):
    """0-100 similarity of normalised query q to normalised app name n."""
    q = _SAY.get(q, q)
    if n == q:
        return 100
    qt = q.split()
    nt = n.split()
    if n.startswith(q + " ") or n.startswith(q):
        return 92 - min(10, len(n) - len(q)) * 0.3
    if qt and all(tok in nt for tok in qt):
        return 86 - min(10, len(nt) - len(qt))
    cq, cn = _compact(q), _compact(n)
    if len(cq) >= 3 and (cn == cq or cn.startswith(cq)):                    # "whats app" -> "whatsapp", "vs code" -> "vscode"
        return 88
    if q in n:
        return 74
    if len(cq) >= 3 and cq in cn:
        return 70
    r = max(SequenceMatcher(None, q, n).ratio(), SequenceMatcher(None, cq, cn).ratio())
    if len(cq) >= 4:                                                         # a typo of one word inside a longer name: "photoshp" -> "adobe photoshop 2024"
        for tok in nt:
            if len(tok) >= 4:
                rt = SequenceMatcher(None, cq, tok).ratio()
                if rt >= 0.8:
                    r = max(r, rt * 0.93)
    return r * 70 if r >= 0.74 else 0


def best_match(query, names):
    """names: list of already-normalised strings. -> (index, score) of best match or (None, 0)."""
    q = _norm(query)
    if not q:
        return None, 0
    best_i, best = None, 0.0
    for i, n in enumerate(names):
        sc = score(q, n)
        if sc > best:
            best_i, best = i, sc
    return (best_i, best) if best >= 60 else (None, 0)


_BAD_EXE = re.compile(r"(unins|uninst|setup|install|update|updater|crash|helper|report|service|elevat|launcher_helper|vc_redist|dxsetup|repair|notification|cef|webview|squirrel)", re.I)


def _pick_exe(folder, name):
    """The program's main exe: one named like the folder/app, else the biggest exe within two levels."""
    want = _norm(name).replace(" ", "")
    best, best_sz = "", -1
    try:
        for depth, (dp, dirs, files) in enumerate(os.walk(folder)):
            if depth > 1:
                dirs[:] = []
                continue
            for f in files:
                if not f.lower().endswith(".exe") or _BAD_EXE.search(f):
                    continue
                full = os.path.join(dp, f)
                stem = _norm(f[:-4]).replace(" ", "")
                if stem and (stem == want or want.startswith(stem) or stem.startswith(want)) and len(stem) >= 3:
                    return full
                try:
                    sz = os.path.getsize(full)
                except OSError:
                    continue
                if sz > best_sz:
                    best, best_sz = full, sz
    except OSError:
        return ""
    return best


class AppIndex:
    def __init__(self, cache_file):
        self.cache_file = cache_file
        self.entries = []          # {"name", "id", "kind": "aumid"|"lnk"}
        self._names = []
        self._load_cache()

    # ------------------------------------------------------------ build
    def _load_cache(self):
        try:
            self._set(json.loads(self.cache_file.read_text(encoding="utf-8")))
        except Exception:
            pass

    def _set(self, entries):
        self.entries = entries
        self._names = [_norm(e["name"]) for e in entries]

    def refresh_async(self):
        threading.Thread(target=self.refresh, daemon=True).start()

    def refresh(self):
        if os.name != "nt":
            return
        entries = {}
        for src in (self._from_start_apps, self._from_lnk, self._from_app_paths, self._from_uninstall, self._from_program_files):
            try:
                for e in src():
                    k = _norm(e["name"])
                    if k and not _NOISE.search(k):
                        entries.setdefault(k, e)            # earlier sources win: Start-menu entries beat raw exes
            except Exception as ex:
                print("app scan:", src.__name__, repr(ex)[:60])
        self.stamp = time.time()
        if entries:
            self._set(list(entries.values()))
            try:
                self.cache_file.write_text(json.dumps(self.entries), encoding="utf-8")
            except Exception:
                pass

    def _from_start_apps(self):
        try:
            r = subprocess.run(
                ["powershell", "-NoProfile", "-Command", "Get-StartApps | ConvertTo-Json -Compress"],
                capture_output=True, text=True, timeout=20, creationflags=0x08000000)
            data = json.loads(r.stdout or "[]")
            if isinstance(data, dict):
                data = [data]
            return [{"name": d["Name"], "id": d["AppID"], "kind": "aumid"} for d in data if d.get("Name") and d.get("AppID")]
        except Exception:
            return []

    def _from_app_paths(self):
        out = []
        try:
            import winreg
        except ImportError:
            return out
        for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
            try:
                root = winreg.OpenKey(hive, r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths")
            except OSError:
                continue
            i = 0
            while True:
                try:
                    name = winreg.EnumKey(root, i)
                except OSError:
                    break
                i += 1
                try:
                    k = winreg.OpenKey(root, name)
                    path = winreg.QueryValueEx(k, "")[0].strip('"')
                    if path.lower().endswith(".exe") and os.path.exists(path):
                        out.append({"name": name[:-4] if name.lower().endswith(".exe") else name, "id": path, "kind": "exe"})
                except OSError:
                    pass
        return out

    def _from_uninstall(self):
        """Installed programs list (Settings > Apps): catches apps with no Start-menu shortcut."""
        out = []
        try:
            import winreg
        except ImportError:
            return out
        for hive, sub in ((winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
                          (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"),
                          (winreg.HKEY_CURRENT_USER, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall")):
            try:
                root = winreg.OpenKey(hive, sub)
            except OSError:
                continue
            i = 0
            while True:
                try:
                    key = winreg.EnumKey(root, i)
                except OSError:
                    break
                i += 1
                try:
                    k = winreg.OpenKey(root, key)
                    name = winreg.QueryValueEx(k, "DisplayName")[0]
                    exe = ""
                    try:
                        icon = winreg.QueryValueEx(k, "DisplayIcon")[0].split(",")[0].strip('"')
                        if icon.lower().endswith(".exe") and os.path.exists(icon) and "unins" not in icon.lower():
                            exe = icon
                    except OSError:
                        pass
                    if not exe:
                        try:
                            loc = winreg.QueryValueEx(k, "InstallLocation")[0].strip('"')
                            exe = _pick_exe(loc, name) if loc and os.path.isdir(loc) else ""
                        except OSError:
                            pass
                    if name and exe:
                        out.append({"name": name, "id": exe, "kind": "exe"})
                except OSError:
                    pass
        return out

    def _from_program_files(self):
        out = []
        roots = [os.environ.get("ProgramFiles", ""), os.environ.get("ProgramFiles(x86)", ""),
                 os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs")]
        for root in roots:
            if not root or not os.path.isdir(root):
                continue
            try:
                for d in os.scandir(root):
                    if d.is_dir() and not d.name.lower().startswith(("windows", "microsoft.", "common files", "internet explorer", "modifiablewindowsapps")):
                        exe = _pick_exe(d.path, d.name)
                        if exe:
                            out.append({"name": d.name, "id": exe, "kind": "exe"})
            except OSError:
                continue
        return out

    def _from_lnk(self):
        out = []
        roots = [os.path.join(os.environ.get("ProgramData", ""), r"Microsoft\Windows\Start Menu\Programs"),
                 os.path.join(os.environ.get("APPDATA", ""), r"Microsoft\Windows\Start Menu\Programs"),
                 os.path.join(os.environ.get("USERPROFILE", ""), "Desktop"), os.path.join(os.environ.get("PUBLIC", ""), "Desktop"),
                 os.path.join(os.environ.get("USERPROFILE", ""), r"OneDrive\Desktop")]
        for root in roots:
            for dirpath, _dirs, files in os.walk(root):
                for f in files:
                    if f.lower().endswith(".lnk") and "uninstall" not in f.lower():
                        out.append({"name": f[:-4], "id": os.path.join(dirpath, f), "kind": "lnk"})
        return out

    # ------------------------------------------------------------ use
    def find(self, query, min_score=60):
        i, sc = best_match(query, self._names)
        return self.entries[i] if i is not None and sc >= min_score else None

    def find_scored(self, query):
        i, sc = best_match(query, self._names)
        return (self.entries[i], sc) if i is not None else (None, 0)

    def suggest(self, query, n=3):
        q = _norm(query)
        scored = sorted(((score(q, nm), self.entries[i]["name"]) for i, nm in enumerate(self._names)), reverse=True)
        return [name for sc, name in scored[:n] if sc >= 45]

    def stale(self, hours=6):
        return time.time() - getattr(self, "stamp", 0) > hours * 3600

    def refresh_sync(self, timeout=25):
        t = threading.Thread(target=self.refresh, daemon=True)
        t.start()
        t.join(timeout)

    def launch(self, entry):
        try:
            if entry["kind"] == "aumid":
                subprocess.Popen(["explorer.exe", "shell:AppsFolder\\" + entry["id"]])
            elif entry["kind"] == "exe":
                subprocess.Popen([entry["id"]], cwd=os.path.dirname(entry["id"]), creationflags=0x00000008)      # detached
            else:
                os.startfile(entry["id"])
            return True
        except Exception:
            return False
