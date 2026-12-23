"""aura_files.py - file manager with a safety net.

Rules that make mistakes hard:
  * Nothing is ever deleted directly. "Delete" means MOVE to ~/AURA_Trash/<date>/..., with a manifest, so "undo" puts every file back.
  * Every action is two steps: AURA scans and shows a plan (what, why, how big), and only a clear "yes" carries it out.
  * Only your own folders are touched (Downloads, Desktop, Pictures, Videos, Documents, Music). Never Windows, Program Files, AppData,
    code projects (.git / venv / node_modules / package.json ...), hidden or system files, OneDrive cloud-only placeholders, or AURA itself.
  * Files changed in the last 7 days are left alone. Files that changed since the scan are skipped.
  * Only "empty the AURA trash" frees the space for good, and it asks first.
"""
import datetime as dt
import hashlib
import json
import os
import re
import shutil
import time
from pathlib import Path

import aura_config as cfg

HOME = Path(os.environ.get("AURA_FILES_HOME") or Path.home())
TRASH = HOME / "AURA_Trash"
LOG = cfg.DATA / "file_ops.json"

IMG = {".jpg", ".jpeg", ".png", ".gif", ".bmp", ".webp", ".heic", ".tif", ".tiff"}
VID = {".mp4", ".mkv", ".mov", ".avi", ".wmv", ".flv", ".webm", ".m4v", ".3gp"}
AUD = {".mp3", ".wav", ".m4a", ".flac", ".aac", ".ogg", ".opus"}
DOC = {".pdf", ".doc", ".docx", ".ppt", ".pptx", ".xls", ".xlsx", ".txt", ".csv", ".odt", ".rtf", ".md"}
ARC = {".zip", ".rar", ".7z", ".tar", ".gz", ".iso"}
INST = {".exe", ".msi", ".msix", ".apk", ".dmg"}
JUNK = {".tmp", ".crdownload", ".part", ".partial", ".download", ".bak", ".old", ".dmp"}
PROTECT_DIRS = {"windows", "program files", "program files (x86)", "programdata", "appdata", "$recycle.bin", "system volume information",
                ".git", ".venv", "venv", ".venv312", "node_modules", "site-packages", "__pycache__", "aura_trash", ".idea", ".vscode", "dist-packages"}
PROJECT_MARKERS = {".git", "package.json", "requirements.txt", "pyproject.toml", "pom.xml", "build.gradle", "cargo.toml", "main.py",
                   "manage.py", ".sln", "platformio.ini", "makefile", "cmakelists.txt"}
RECENT_DAYS = 7
SCREENSHOT = re.compile(r"^(screenshot|screen shot|screen_shot|snip|capture|screen recording|screenrecording|recording|vlcsnap)", re.I)
COPYNAME = re.compile(r"(\(\d+\)|[ _-]copy( \(\d+\))?|[ _-]\d{1,2})$", re.I)
SCOPE_DIRS = {"downloads": ["Downloads"], "desktop": ["Desktop"], "pictures": ["Pictures"], "videos": ["Videos"],
              "documents": ["Documents"], "music": ["Music"]}
DEFAULT_SCOPES = ["downloads", "desktop", "pictures", "videos", "documents"]


# ------------------------------------------------------------------ helpers
def human(n):
    n = float(n)
    for u in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or u == "TB":
            return ("%d %s" % (n, u)) if u == "B" else ("%.1f %s" % (n, u) if n < 100 else "%d %s" % (n, u))
        n /= 1024


def n_files(n):
    return "%d file%s" % (n, "" if n == 1 else "s")


def scope_paths(scope):
    """Names like 'downloads' -> existing folders (plus their OneDrive twins)."""
    names = DEFAULT_SCOPES if scope in ("everything", "all", "laptop", "computer", "pc", "files", "storage", "disk", "drive", "", None) else [scope]
    out = []
    for n in names:
        for sub in SCOPE_DIRS.get(n, []):
            for base in (HOME, HOME / "OneDrive"):
                p = base / sub
                if p.is_dir() and p not in out:
                    out.append(p)
    extra = os.environ.get("AURA_FILE_ROOTS", "")
    if extra and scope in (None, "", "everything", "all", "laptop", "computer", "pc", "files"):
        for e in extra.split(os.pathsep):
            if e and Path(e).is_dir():
                out.append(Path(e))
    return out


def _attrs(st):
    return getattr(st, "st_file_attributes", 0)


def _cloud_only(st):
    return bool(_attrs(st) & (0x400000 | 0x40000 | 0x1000))        # RECALL_ON_DATA_ACCESS | RECALL_ON_OPEN | OFFLINE


def _hidden_or_system(st):
    return bool(_attrs(st) & (0x2 | 0x4))


def _is_project(folder):
    try:
        names = {c.lower() for c in os.listdir(folder)}
    except OSError:
        return True
    return bool(names & PROJECT_MARKERS) or any(n.endswith(".sln") for n in names)


def in_roots(path, roots):
    try:
        p = Path(path).resolve()
    except OSError:
        return False
    for r in roots:
        try:
            p.relative_to(r.resolve())
            return True
        except ValueError:
            continue
    return False


def _protected(path):
    parts = {x.lower() for x in Path(path).parts}
    if parts & PROTECT_DIRS:
        return True
    try:
        Path(path).resolve().relative_to(Path(cfg.ROOT).resolve())
        return True                                                     # never touch AURA's own folder
    except Exception:
        return False


def walk(roots, max_depth=5, limit=60000, deadline=None):
    """Yield (path, stat) for safe candidate files under the roots."""
    n = 0
    stack = [(Path(r), 0) for r in roots]
    seen_dirs = set()
    while stack:
        d, depth = stack.pop()
        if deadline and time.time() > deadline:
            return
        try:
            key = str(d.resolve())
        except OSError:
            continue
        if key in seen_dirs or _protected(d):
            continue
        seen_dirs.add(key)
        if depth > 0 and _is_project(d):
            continue
        try:
            with os.scandir(d) as it:
                entries = list(it)
        except OSError:
            continue
        for e in entries:
            try:
                if e.is_symlink():
                    continue
                st = e.stat(follow_symlinks=False)
                if _hidden_or_system(st) or _cloud_only(st):
                    continue
                if e.is_dir(follow_symlinks=False):
                    if depth < max_depth and e.name.lower() not in PROTECT_DIRS:
                        stack.append((Path(e.path), depth + 1))
                elif e.is_file(follow_symlinks=False):
                    n += 1
                    if n > limit:
                        return
                    yield Path(e.path), st
            except OSError:
                continue


def _hash(path, full=True, chunk=1 << 20):
    h = hashlib.sha256()
    try:
        with open(path, "rb") as f:
            if not full:
                h.update(f.read(65536))
            else:
                while True:
                    b = f.read(chunk)
                    if not b:
                        break
                    h.update(b)
    except OSError:
        return None
    return h.hexdigest()


def _kind(ext):
    return ("image" if ext in IMG else "video" if ext in VID else "audio" if ext in AUD else "document" if ext in DOC
            else "archive" if ext in ARC else "installer" if ext in INST else "other")


# ------------------------------------------------------------------ plans
WHAT_CATS = {
    "junk": {"junk"}, "duplicates": {"duplicate"}, "screenshots": {"screenshot"}, "installers": {"installer"},
    "photos": {"duplicate", "screenshot", "blurry"}, "videos": {"duplicate", "recording", "bigvideo"},
    "blurry": {"blurry"}, "mediaboth": {"duplicate", "screenshot", "blurry", "recording"}, "default": {"junk", "duplicate", "screenshot", "installer"}, "big": {"bigvideo"},
}
LABEL = {"junk": "junk or leftover files", "duplicate": "duplicates", "screenshot": "old screenshots", "installer": "old installers",
         "blurry": "blurry or empty photos", "recording": "old screen recordings", "bigvideo": "large old videos", "named": "files you named"}


def _blurry(path):
    try:
        import numpy as np
        from PIL import Image
        im = Image.open(path).convert("L")
        im.thumbnail((256, 256))
        a = np.asarray(im, dtype="float32")
        if a.size < 400:
            return None
        if a.mean() < 8 or a.mean() > 250 or a.std() < 3:
            return "almost completely black or blank"
        lap = a[1:-1, 1:-1] * 4 - a[:-2, 1:-1] - a[2:, 1:-1] - a[1:-1, :-2] - a[1:-1, 2:]
        return "very blurry" if lap.var() < 12 else None
    except Exception:
        return None


def build_plan(scope="everything", what="default", include_recent=False, budget=45):
    """Scan and decide. Returns a plan dict (nothing is changed)."""
    roots = scope_paths(scope)
    cats = WHAT_CATS.get(what, WHAT_CATS["default"])
    now = time.time()
    deadline = now + budget
    old_cut = now - RECENT_DAYS * 86400
    items, by_size, truncated = {}, {}, False
    files = []
    for p, st in walk(roots, deadline=deadline):
        files.append((p, st))
    if time.time() > deadline:
        truncated = True

    def add(p, st, cat, reason, keep=""):
        if str(p) not in items:
            items[str(p)] = {"path": str(p), "size": st.st_size, "mtime": st.st_mtime, "cat": cat, "reason": reason, "keep": keep}

    for p, st in files:
        ext = p.suffix.lower()
        recent = st.st_mtime > old_cut and not include_recent
        if "junk" in cats and not recent:
            if ext in JUNK or p.name.startswith("~$") or p.name.lower() == "thumbs.db" or (st.st_size == 0 and ext not in (".py", ".txt", ".md", ".gitkeep")):
                add(p, st, "junk", "temporary or empty file")
        if "screenshot" in cats and not recent and ext in IMG and (SCREENSHOT.match(p.name) or p.parent.name.lower() == "screenshots") \
                and st.st_mtime < now - 30 * 86400:
            add(p, st, "screenshot", "screenshot older than 30 days")
        if "recording" in cats and not recent and ext in VID and SCREENSHOT.match(p.name) and st.st_mtime < now - 30 * 86400:
            add(p, st, "recording", "screen recording older than 30 days")
        if "installer" in cats and not recent and ext in INST and p.parent.name.lower() == "downloads" and st.st_mtime < now - 30 * 86400:
            add(p, st, "installer", "installer older than 30 days (you can re-download it)")
        if "bigvideo" in cats and not recent and ext in VID and st.st_size > 500 * 1024 * 1024 and st.st_mtime < now - 60 * 86400:
            add(p, st, "bigvideo", "large video not touched in 60+ days (%s)" % human(st.st_size))
        if ext in IMG | VID | DOC | ARC | AUD and st.st_size >= 1024:
            by_size.setdefault(st.st_size, []).append((p, st))
    if "blurry" in cats and not time.time() > deadline:
        for p, st in files:
            if p.suffix.lower() in IMG and st.st_mtime <= old_cut and 5 * 1024 < st.st_size < 40 * 1024 * 1024 and time.time() < deadline:
                why = _blurry(p)
                if why:
                    add(p, st, "blurry", why)
    if "duplicate" in cats:
        for size, group in by_size.items():
            if len(group) < 2 or time.time() > deadline:
                continue
            quick = {}
            for p, st in group:
                h = _hash(p, full=False)
                if h:
                    quick.setdefault(h, []).append((p, st))
            for g in quick.values():
                if len(g) < 2:
                    continue
                full = {}
                for p, st in g:
                    h = _hash(p, full=True)
                    if h:
                        full.setdefault(h, []).append((p, st))
                for same in full.values():
                    if len(same) < 2:
                        continue
                    # keep the best one: not named "(1)/copy", not loose in Downloads/Desktop, then oldest
                    def rank(t):
                        p, st = t
                        loose = p.parent.name.lower() in ("downloads", "desktop")
                        return (bool(COPYNAME.search(p.stem)), loose, st.st_mtime, len(str(p)))
                    same.sort(key=rank)
                    keeper = same[0][0]
                    for p, st in same[1:]:
                        if st.st_mtime > old_cut and not include_recent:
                            continue
                        add(p, st, "duplicate", "exact copy of %s" % keeper.name, keep=str(keeper))
    lst = sorted(items.values(), key=lambda x: -x["size"])
    return {"id": time.strftime("%Y%m%d%H%M%S"), "created": now, "scope": scope, "what": what, "items": lst,
            "bytes": sum(i["size"] for i in lst), "truncated": truncated, "roots": [str(r) for r in roots], "kind": "clean"}


def build_organize(scope="downloads"):
    """Plan: move loose files in a folder into Images / Videos / Documents / Audio / Archives / Installers."""
    roots = scope_paths(scope)
    if scope in ("everything", "all", "laptop", "computer", "pc", "files", "storage", "disk", "drive", None, ""):
        roots = scope_paths("downloads") + scope_paths("desktop")
    folder_of = {"image": "Images", "video": "Videos", "audio": "Audio", "document": "Documents", "archive": "Archives", "installer": "Installers"}
    now = time.time()
    items = []
    for r in roots:
        try:
            entries = list(os.scandir(r))
        except OSError:
            continue
        for e in entries:
            try:
                if not e.is_file(follow_symlinks=False):
                    continue
                st = e.stat(follow_symlinks=False)
                p = Path(e.path)
                k = _kind(p.suffix.lower())
                if k == "other" or p.suffix.lower() in JUNK or _hidden_or_system(st) or _cloud_only(st) or p.suffix.lower() == ".lnk":
                    continue
                if now - st.st_mtime < 3600:
                    continue                                              # still being downloaded / just made
                dest = r / folder_of[k] / p.name
                items.append({"path": str(p), "dest": str(dest), "size": st.st_size, "mtime": st.st_mtime, "cat": "move",
                              "reason": "to %s" % folder_of[k], "keep": ""})
            except OSError:
                continue
    return {"id": time.strftime("%Y%m%d%H%M%S"), "created": now, "scope": scope, "what": "organize", "items": items,
            "bytes": sum(i["size"] for i in items), "truncated": False, "roots": [str(r) for r in roots], "kind": "organize"}


def build_named(name, scope="everything"):
    roots = scope_paths(scope)
    hits = []
    for p, st in walk(roots, max_depth=6, deadline=time.time() + 30):
        if p.name.lower() == name.lower():
            hits.append({"path": str(p), "size": st.st_size, "mtime": st.st_mtime, "cat": "named", "reason": "you asked me to delete it", "keep": ""})
    return {"id": time.strftime("%Y%m%d%H%M%S"), "created": time.time(), "scope": scope, "what": "named", "items": hits,
            "bytes": sum(i["size"] for i in hits), "truncated": False, "roots": [str(r) for r in roots], "kind": "clean"}


def summarize(plan, lines=40):
    """-> (screen_text, spoken_text)"""
    items = plan["items"]
    if not items:
        return "Nothing to clean up there. Everything looks tidy.", "Nothing to clean up there. It all looks tidy."
    counts = {}
    for i in items:
        counts[i["cat"]] = counts.get(i["cat"], 0) + 1
    if plan["kind"] == "organize":
        by = {}
        for i in items:
            by[i["reason"]] = by.get(i["reason"], 0) + 1
        head = "I'll sort **%d files** into folders (nothing is deleted):" % len(items)
        rows = ["- %s: %d" % (k, v) for k, v in sorted(by.items())]
        spoken = "I can sort %d files into folders like %s. It's on your screen. Say yes to do it, or no to cancel." % (len(items), ", ".join(sorted(by)[:3]).replace("to ", ""))
        return head + "\n" + "\n".join(rows), spoken
    parts = [("%d %s" % (n, LABEL.get(c, c))).replace("1 old installers", "1 old installer").replace("1 duplicates", "1 duplicate").replace("1 screenshots", "1 screenshot") for c, n in sorted(counts.items(), key=lambda x: -x[1])]
    head = "I found **%s, %s** that you can clear:\n%s" % (n_files(len(items)), human(plan["bytes"]), "\n".join("- " + p for p in parts))
    rows = []
    for c in counts:
        rows.append("\n**%s**" % LABEL.get(c, c).capitalize())
        shown = [i for i in items if i["cat"] == c][: max(5, lines // max(1, len(counts)))]
        for i in shown:
            rows.append("- %s (%s) - %s" % (i["path"], human(i["size"]), i["reason"]))
        extra = counts[c] - len(shown)
        if extra > 0:
            rows.append("- and %d more" % extra)
    foot = "\nSay **yes** to move them to the AURA trash (you can undo), **no** to cancel, or **skip duplicates** to leave a group out."
    if plan.get("truncated"):
        foot = "\n(I stopped scanning after 45 seconds, so there may be more.)" + foot
    onedrive = any("onedrive" in i["path"].lower() for i in items)
    if onedrive:
        foot += "\nSome of these are in OneDrive, so OneDrive will remove them from the cloud too."
    spoken = "I found %s, about %s: %s. The list is on your screen. Say yes to move them to the AURA trash, or no to cancel." % (
        n_files(len(items)), human(plan["bytes"]), ", ".join(parts[:3]))
    return head + "\n" + "\n".join(rows) + foot, spoken


# ------------------------------------------------------------------ doing it
def _log():
    try:
        return json.loads(LOG.read_text(encoding="utf-8"))
    except Exception:
        return []


def _save_log(ops):
    LOG.write_text(json.dumps(ops[-60:], indent=1), encoding="utf-8")


def _unique(dest):
    if not dest.exists():
        return dest
    stem, suf, i = dest.stem, dest.suffix, 2
    while True:
        c = dest.with_name("%s (%d)%s" % (stem, i, suf))
        if not c.exists():
            return c
        i += 1


def apply(plan, skip=frozenset()):
    """Carry out a plan. Moves only; re-checks every file first. Returns dict(done, skipped, bytes, op_id)."""
    roots = [Path(r) for r in plan["roots"]]
    stamp = time.strftime("%Y-%m-%d_%H%M%S")
    done, skipped, moved_bytes = [], [], 0
    for it in plan["items"]:
        if it["cat"] in skip:
            continue
        p = Path(it["path"])
        try:
            st = p.stat()
            if not in_roots(p, roots) or _protected(p) or p.is_symlink():
                skipped.append((p.name, "outside the safe folders"))
                continue
            if abs(st.st_mtime - it["mtime"]) > 2 or st.st_size != it["size"]:
                skipped.append((p.name, "it changed since I scanned"))
                continue
            if plan["kind"] == "organize":
                dest = _unique(Path(it["dest"]))
                dest.parent.mkdir(parents=True, exist_ok=True)
            else:
                try:
                    rel = p.resolve().relative_to(HOME.resolve())
                except ValueError:
                    rel = Path("Other") / p.name
                dest = _unique(TRASH / stamp / rel)
                dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(p), str(dest))
            if not dest.exists() or p.exists():
                skipped.append((p.name, "the move didn't finish"))
                continue
            done.append({"orig": str(p), "dest": str(dest), "size": it["size"]})
            moved_bytes += it["size"]
        except PermissionError:
            skipped.append((p.name, "it's open in another program"))
        except OSError as e:
            skipped.append((p.name, repr(e)[:40]))
    ops = _log()
    op = {"id": plan["id"], "kind": plan["kind"], "time": time.time(), "entries": done, "undone": False}
    if done:
        ops.append(op)
        _save_log(ops)
    return {"done": len(done), "skipped": skipped, "bytes": moved_bytes, "op": op["id"]}


def undo_last():
    """Put the most recent operation's files back where they were."""
    ops = _log()
    for op in reversed(ops):
        if op["undone"]:
            continue
        restored, missing = 0, 0
        for e in reversed(op["entries"]):
            src, orig = Path(e["dest"]), Path(e["orig"])
            if not src.exists():
                missing += 1
                continue
            target = orig if not orig.exists() else _unique(orig.with_name(orig.stem + " (restored)" + orig.suffix))
            try:
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(src), str(target))
                restored += 1
            except OSError:
                missing += 1
        op["undone"] = True
        _save_log(ops)
        _prune_empty(TRASH)
        for e in op["entries"]:
            _prune_empty(Path(e["dest"]).parent, stop=TRASH)
        return {"restored": restored, "missing": missing, "kind": op["kind"], "count": len(op["entries"])}
    return None


def _prune_empty(folder, stop=None):
    try:
        for dp, dirs, files in os.walk(folder, topdown=False):
            if not dirs and not files and Path(dp) != Path(folder if stop is None else stop):
                os.rmdir(dp)
    except OSError:
        pass


def trash_size():
    total, n = 0, 0
    if TRASH.is_dir():
        for dp, _d, files in os.walk(TRASH):
            for f in files:
                try:
                    total += os.path.getsize(os.path.join(dp, f))
                    n += 1
                except OSError:
                    pass
    return n, total


def empty_trash():
    """The one permanent step: delete everything inside ~/AURA_Trash. Refuses to run on anything that isn't that folder."""
    t = TRASH.resolve()
    if t.name != "AURA_Trash" or t == HOME.resolve() or not t.is_dir():
        return {"deleted": 0, "bytes": 0}
    n, total = trash_size()
    for child in t.iterdir():
        if child.is_dir() and not child.is_symlink():
            shutil.rmtree(child, ignore_errors=True)
        else:
            try:
                child.unlink()
            except OSError:
                pass
    ops = _log()
    for op in ops:
        if not op["undone"] and op["kind"] == "clean":
            op["undone"] = True                                         # nothing left to restore
    _save_log(ops)
    return {"deleted": n, "bytes": total}


# ------------------------------------------------------------------ finding and reporting
def find(query, scope="everything", limit=8):
    q = [w for w in re.findall(r"[a-z0-9]+", query.lower()) if w not in ("the", "my", "a", "file", "files", "named", "called")]
    if not q:
        return []
    hits = []
    for p, st in walk(scope_paths(scope), max_depth=6, deadline=time.time() + 25):
        name = p.stem.lower()
        sc = sum(1 for w in q if w in name)
        if sc == len(q):
            hits.append((st.st_mtime, str(p), st.st_size))
    hits.sort(reverse=True)
    return hits[:limit]


def biggest(scope="everything", kinds=None, n=10):
    rows = []
    for p, st in walk(scope_paths(scope), max_depth=6, deadline=time.time() + 40):
        if kinds and _kind(p.suffix.lower()) not in kinds:
            continue
        rows.append((st.st_size, str(p)))
    rows.sort(reverse=True)
    return rows[:n]


def space_report():
    out = []
    for name in DEFAULT_SCOPES + ["music"]:
        for root in scope_paths(name):
            total, cnt, per = 0, 0, {}
            for p, st in walk([root], max_depth=6, deadline=time.time() + 15):
                total += st.st_size
                cnt += 1
                k = _kind(p.suffix.lower())
                per[k] = per.get(k, 0) + st.st_size
            top = sorted(per.items(), key=lambda x: -x[1])[:2]
            out.append((name.title(), total, cnt, top))
    n, t = trash_size()
    return out, (n, t)
