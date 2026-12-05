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
from difflib import SequenceMatcher


def _norm(s):
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9 ]", " ", s.lower())).strip()


def best_match(query, names):
    """names: list of already-normalised strings. -> (index, score) of best match or (None, 0)."""
    q = _norm(query)
    if not q:
        return None, 0
    qt = q.split()
    best_i, best = None, 0.0
    for i, n in enumerate(names):
        if n == q:
            score = 100
        elif n.startswith(q):
            score = 92 - min(10, len(n) - len(q)) * 0.3
        elif all(tok in n.split() for tok in qt):
            score = 84 - min(10, len(n.split()) - len(qt))
        elif q in n:
            score = 72
        else:
            r = SequenceMatcher(None, q, n).ratio()
            score = r * 70 if r >= 0.72 else 0
        if score > best:
            best_i, best = i, score
    return (best_i, best) if best >= 60 else (None, 0)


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
        for e in self._from_start_apps() + self._from_lnk():
            entries.setdefault(_norm(e["name"]), e)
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

    def _from_lnk(self):
        out = []
        roots = [os.path.join(os.environ.get("ProgramData", ""), r"Microsoft\Windows\Start Menu\Programs"),
                 os.path.join(os.environ.get("APPDATA", ""), r"Microsoft\Windows\Start Menu\Programs")]
        for root in roots:
            for dirpath, _dirs, files in os.walk(root):
                for f in files:
                    if f.lower().endswith(".lnk") and "uninstall" not in f.lower():
                        out.append({"name": f[:-4], "id": os.path.join(dirpath, f), "kind": "lnk"})
        return out

    # ------------------------------------------------------------ use
    def find(self, query):
        i, _score = best_match(query, self._names)
        return self.entries[i] if i is not None else None

    def launch(self, entry):
        try:
            if entry["kind"] == "aumid":
                subprocess.Popen(["explorer.exe", "shell:AppsFolder\\" + entry["id"]])
            else:
                os.startfile(entry["id"])
            return True
        except Exception:
            return False
