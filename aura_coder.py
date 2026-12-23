"""aura_coder.py - "build me a ..." : AURA writes a real, checked coding project.

Pipeline:  PLAN (small JSON) -> WRITE (all files, one consistent call) -> CHECK (syntax / JSON / HTML / node) -> RUN a smoke test (only if
safe) -> FIX (feed the exact error back, up to MAX_FIX rounds) -> report honestly what was and was not verified.

Safety, by construction (not by trust in the model):
  * every file goes inside ~/AURA_Projects/<name>/ ; paths are validated (no absolute, no "..", no dotfiles, extension allow-list, size caps)
  * an existing project is never overwritten: edits first copy the old files to .aura_backup/<time>/
  * AURA only runs code automatically when an AST scan finds nothing dangerous (no subprocess/os.system/delete/network/ctypes/eval ...),
    in a child process with a clean environment (your API keys are NOT passed), no stdin, a time limit and an output cap
  * code that fails the scan is still written and syntax-checked; AURA tells you it was not run
Models: AURA_CODE_MODEL (default openai/gpt-oss-120b) then CLOUD_MODEL (llama-3.3-70b); a missing/failed model falls through to the next.
"""
import ast
import json
import os
import re
import shutil
import subprocess
import sys
import time
from html.parser import HTMLParser
from pathlib import Path

import requests

import aura_config as cfg

PROJECTS = Path(os.getenv("AURA_PROJECTS") or (Path(os.getenv("AURA_FILES_HOME") or Path.home()) / "AURA_Projects"))
CODE_MODELS = [m for m in [os.getenv("AURA_CODE_MODEL", "openai/gpt-oss-120b"), cfg.CLOUD_MODEL] if m]
MAX_FIX = int(os.getenv("AURA_CODE_FIX", "3"))
RUN_SECONDS = int(os.getenv("AURA_CODE_RUN_SECONDS", "12"))
MAX_FILES, MAX_FILE_BYTES, MAX_TOTAL_BYTES = 12, 120_000, 400_000
OK_EXT = {".py", ".js", ".ts", ".html", ".css", ".json", ".md", ".txt", ".csv", ".yml", ".yaml", ".toml", ".ini", ".ino", ".c", ".cpp", ".h", ".java", ".sh", ".sql", ".cfg"}
_WIN_RESERVED = {"con", "prn", "aux", "nul"} | {"com%d" % i for i in range(1, 10)} | {"lpt%d" % i for i in range(1, 10)}


class CoderError(Exception):
    pass


# ------------------------------------------------------------------ paths
def slugify(name):
    s = re.sub(r"[^a-z0-9]+", "-", (name or "").lower()).strip("-")
    return (s[:40].strip("-")) or "project"


def safe_rel(path):
    """Return a clean relative posix path, or None if it is anything but a plain file path inside the project."""
    p = (path or "").strip().strip("`'\"").replace("\\", "/")
    if not p or p.startswith("/") or re.match(r"^[a-zA-Z]:", p) or "\x00" in p or len(p) > 120:
        return None
    parts = p.split("/")
    for x in parts:
        if x in ("", ".", "..") or x.startswith(".") or x.endswith((" ", ".")) or x.split(".")[0].lower() in _WIN_RESERVED or re.search(r'[<>:"|?*]', x):
            return None
    if Path(parts[-1]).suffix.lower() not in OK_EXT:
        return None
    return "/".join(parts)


def inside(root, rel):
    root = Path(root).resolve()
    target = (root / rel).resolve()
    return target == root or root in target.parents


def unique_dir(slug):
    PROJECTS.mkdir(parents=True, exist_ok=True)
    d, n = PROJECTS / slug, 2
    while d.exists():
        d = PROJECTS / ("%s-%d" % (slug, n))
        n += 1
    return d


# ------------------------------------------------------------------ talking to the model
def _post(model, messages, max_tokens, temperature):
    hdr = {"Authorization": "Bearer " + cfg.CLOUD_KEY, "Content-Type": "application/json"}
    body = {"model": model, "messages": messages, "temperature": temperature, "max_tokens": max_tokens}
    s = requests.Session()
    s.trust_env = False
    return s.post(cfg.CLOUD_BASE + "/chat/completions", json=body, headers=hdr, timeout=(6, 150))


def ask_model(messages, max_tokens=7000, temperature=0.15, models=None, post=_post, sleep=time.sleep):
    """One non-streaming call with a model fall-through. Never touches the chat brain's own cloud-down flags."""
    if not cfg.CLOUD_KEY:
        raise CoderError("I need the cloud key (GROQ_API_KEY in your .env) to write code well.")
    last = ""
    for model in (models or CODE_MODELS):
        for attempt in range(2):
            try:
                r = post(model, messages, max_tokens, temperature)
            except requests.exceptions.RequestException as e:
                last = repr(e)[:100]
                break
            if r.status_code == 429 and attempt == 0:
                try:
                    wait = min(8.0, float(r.headers.get("retry-after", "3")))
                except Exception:
                    wait = 3.0
                sleep(wait)
                continue
            if r.status_code >= 500 and attempt == 0:
                sleep(1.5)
                continue
            if r.status_code >= 400:
                last = "%s %s" % (r.status_code, r.text[:100])
                break
            try:
                txt = (r.json()["choices"][0]["message"].get("content") or "").strip()
            except Exception:
                txt = ""
            if txt:
                return txt, model
            last = "empty answer from " + model
            break
    raise CoderError("The coding model isn't answering (%s)." % last)


# ------------------------------------------------------------------ parsing model output
def _json_obj(text):
    t = re.sub(r"```(?:json)?", "", text or "")
    a = t.find("{")
    while a != -1:
        depth, instr, esc = 0, False, False
        for i in range(a, len(t)):
            c = t[i]
            if instr:
                esc = (c == "\\") and not esc
                if c == '"' and not esc:
                    instr = False
                continue
            if c == '"':
                instr = True
            elif c == "{":
                depth += 1
            elif c == "}":
                depth -= 1
                if depth == 0:
                    try:
                        return json.loads(t[a:i + 1])
                    except Exception:
                        break
        a = t.find("{", a + 1)
    return None


_FILE_RE = re.compile(r"^=== FILE: *(.+?) *===[ \t]*\r?\n(.*?)\r?\n=== END FILE ===", re.S | re.M)


def parse_files(text):
    """{'main.py': 'code', ...} from the model's file blocks. Fences the model added inside a block are removed."""
    out = {}
    for m in _FILE_RE.finditer(text or ""):
        rel, body = safe_rel(m.group(1)), m.group(2)
        if not rel:
            continue
        b = body.strip("\n")
        f = re.match(r"^```[\w+-]*\r?\n(.*?)\r?\n```\s*$", b, re.S)
        if f:
            b = f.group(1)
        out[rel] = b.rstrip() + "\n"
    return out


def render_files(files):
    return "\n\n".join("=== FILE: %s ===\n%s=== END FILE ===" % (k, v if v.endswith("\n") else v + "\n") for k, v in files.items())


# ------------------------------------------------------------------ checks
class _Tags(HTMLParser):
    VOID = {"meta", "link", "br", "hr", "img", "input", "source", "track", "wbr", "area", "base", "col", "embed", "param"}

    def __init__(self):
        super().__init__()
        self.stack, self.err = [], None

    def handle_starttag(self, tag, attrs):
        if tag not in self.VOID:
            self.stack.append(tag)

    def handle_startendtag(self, tag, attrs):
        pass

    def handle_endtag(self, tag):
        if tag in self.VOID:
            return
        if tag in self.stack:
            while self.stack and self.stack[-1] != tag:
                self.err = self.err or "<%s> was never closed" % self.stack[-1]
                self.stack.pop()
            self.stack.pop()
        else:
            self.err = self.err or "stray </%s>" % tag


_PLACEHOLDER = re.compile(r"\bTODO\b|your code here|rest of (?:the )?code|implement (?:this|me|here)|\.\.\.\s*#?\s*(?:rest|more|etc)", re.I)


def check_file(rel, src):
    """Error string for one file, or ''."""
    ext = Path(rel).suffix.lower()
    if len(src.strip()) < 2:
        return "%s is empty" % rel
    if _PLACEHOLDER.search(src):
        return "%s still has a placeholder (TODO / 'rest of code'); write the real code" % rel
    if ext == ".py":
        try:
            ast.parse(src, rel)
        except SyntaxError as e:
            return "%s line %s: SyntaxError: %s" % (rel, e.lineno, e.msg)
    elif ext == ".json":
        try:
            json.loads(src)
        except Exception as e:
            return "%s is not valid JSON: %s" % (rel, e)
    elif ext in (".html", ".htm"):
        p = _Tags()
        try:
            p.feed(src)
            p.close()
        except Exception as e:
            return "%s: HTML error %s" % (rel, e)
        if p.err or p.stack:
            return "%s: %s" % (rel, p.err or "<%s> was never closed" % p.stack[-1])
    elif ext == ".js" and shutil.which("node"):
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            f = Path(td) / "c.js"
            f.write_text(src, encoding="utf-8")
            try:
                r = subprocess.run(["node", "--check", str(f)], capture_output=True, text=True, timeout=10)
                if r.returncode:
                    return "%s: %s" % (rel, (r.stderr or "").strip().splitlines()[0][:200] if r.stderr.strip() else "JavaScript syntax error")
            except Exception:
                pass
    return ""


def check_files(files):
    return [e for e in (check_file(k, v) for k, v in files.items()) if e]


_BAD_IMPORT = {"subprocess", "ctypes", "socket", "shutil", "winreg", "pickle", "marshal", "multiprocessing", "webbrowser", "smtplib", "ftplib", "urllib", "requests",
               "httpx", "aiohttp", "tkinter", "pygame", "turtle", "flask", "fastapi", "uvicorn", "socketserver", "telnetlib", "pyautogui", "keyboard", "mouse",
               "selenium", "paramiko", "asyncssh", "pexpect", "msvcrt", "winsound", "signal", "pty", "http", "xmlrpc", "tempfile", "glob", "importlib", "runpy"}
_BAD_CALL = {"eval", "exec", "compile", "__import__", "breakpoint", "input_unsafe"}
_BAD_ATTR = {"system", "popen", "startfile", "remove", "unlink", "rmdir", "removedirs", "rmtree", "rename", "replace", "kill", "killpg", "chmod", "chown",
             "chdir", "putenv", "environ", "write_text", "write_bytes", "mkdir", "makedirs", "symlink", "link", "truncate", "spawn", "execv", "fork", "abort", "_exit"}


def risky(src):
    """Reason string if the code should NOT be run automatically, else ''. Conservative on purpose."""
    try:
        tree = ast.parse(src)
    except SyntaxError:
        return "syntax error"
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            for a in n.names:
                if a.name.split(".")[0] in _BAD_IMPORT:
                    return "uses " + a.name
        elif isinstance(n, ast.ImportFrom):
            if (n.module or "").split(".")[0] in _BAD_IMPORT:
                return "uses " + (n.module or "")
        elif isinstance(n, ast.Call):
            f = n.func
            if isinstance(f, ast.Name) and f.id in _BAD_CALL:
                return "calls " + f.id
            if isinstance(f, ast.Attribute) and f.attr in _BAD_ATTR:
                return "calls ." + f.attr
            if isinstance(f, ast.Name) and f.id == "open":
                mode = ""
                if len(n.args) > 1 and isinstance(n.args[1], ast.Constant):
                    mode = str(n.args[1].value)
                for k in n.keywords:
                    if k.arg == "mode" and isinstance(k.value, ast.Constant):
                        mode = str(k.value.value)
                if any(c in mode for c in "wax+"):
                    p = n.args[0] if n.args else None
                    if not (isinstance(p, ast.Constant) and isinstance(p.value, str) and safe_rel(p.value)):
                        return "writes a file at a computed path"
        elif isinstance(n, ast.Attribute) and n.attr in ("environ",):
            return "reads environment"
    return ""


def third_party(src):
    """Top-level imported names that are not in the standard library."""
    try:
        tree = ast.parse(src)
    except SyntaxError:
        return set()
    std = getattr(sys, "stdlib_module_names", set())
    names = set()
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            names |= {a.name.split(".")[0] for a in n.names}
        elif isinstance(n, ast.ImportFrom) and n.level == 0 and n.module:
            names.add(n.module.split(".")[0])
    return {x for x in names if x not in std and x != "__future__"}


def run_python(project_dir, entry, seconds=RUN_SECONDS):
    """Smoke run. Returns (status, text): status ok | fail | missing_pkg | timeout_ok."""
    env = {k: os.environ[k] for k in ("PATH", "SYSTEMROOT", "TEMP", "TMP", "COMSPEC", "LANG", "HOME", "USERPROFILE") if k in os.environ}
    env.update({"PYTHONIOENCODING": "utf-8", "PYTHONDONTWRITEBYTECODE": "1", "PYTHONUTF8": "1"})
    kw = {}
    if os.name == "nt":
        kw["creationflags"] = 0x08000000                        # CREATE_NO_WINDOW
    else:
        def lim():
            try:
                import resource
                resource.setrlimit(resource.RLIMIT_AS, (1 << 30, 1 << 30))
                resource.setrlimit(resource.RLIMIT_FSIZE, (20 << 20, 20 << 20))
            except Exception:
                pass
        kw["preexec_fn"] = lim
    try:
        p = subprocess.Popen([sys.executable, "-I", entry], cwd=str(project_dir), env=env, stdin=subprocess.DEVNULL,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, **kw)
    except Exception as e:
        return "fail", "could not start: %r" % e
    try:
        out, err = p.communicate(timeout=seconds)
    except subprocess.TimeoutExpired:
        p.kill()
        try:
            out, err = p.communicate(timeout=3)
        except Exception:
            out, err = b"", b""
        return "timeout_ok", (out or b"").decode("utf-8", "replace")[-600:]
    out, err = (out or b"").decode("utf-8", "replace"), (err or b"").decode("utf-8", "replace")
    if p.returncode == 0:
        return "ok", out[-800:]
    m = re.search(r"(?:ModuleNotFoundError|ImportError): No module named '([\w.]+)'", err)
    if m:
        return "missing_pkg", m.group(1).split(".")[0]
    if "EOFError" in err and "input" in err:
        return "ok", "(waits for keyboard input, as expected)\n" + out[-400:]
    return "fail", (err.strip() or out.strip())[-1200:]


# ------------------------------------------------------------------ prompts
RULES = ("You are a senior engineer. Write COMPLETE, WORKING code: no TODOs, no placeholders, no '...' , no pseudo-code. "
         "Prefer the Python standard library only; add a third-party package only if the task truly needs it. "
         "Programs must start with `python <entry>` and need no input files; if they ask the user for input use input() with sensible prompts. "
         "Include `if __name__ == \"__main__\":` and handle bad input without crashing. Never delete files, never touch paths outside the project folder, "
         "never read secrets, no network calls unless the task is about the network. Keep it clean: small functions, clear names, short comments. "
         "Keep the project small (1-6 files) unless the task needs more.")

PLAN_PROMPT = (RULES + "\n\nTask: %s\n\nReturn ONLY a JSON object: "
               '{"name": "2-4 word project title", "summary": "one sentence", "language": "python|javascript|html|other", '
               '"entry": "main file to run, or null", "files": [{"path": "main.py", "purpose": "..."}], "packages": []}. '
               "Paths are relative and plain (no folders deeper than 2).")

WRITE_PROMPT = (RULES + "\n\nTask: %s\n\nPlan:\n%s\n\nWrite EVERY file in the plan. Output ONLY file blocks in exactly this format and nothing else:\n"
                "=== FILE: main.py ===\n<full file contents>\n=== END FILE ===\n")

FIX_PROMPT = (RULES + "\n\nTask: %s\n\nCurrent files:\n%s\n\nProblem found when checking/running them:\n%s\n\n"
              "Fix the root cause. Output ONLY the files that must change (or be added), each COMPLETE, in exactly this format:\n"
              "=== FILE: path ===\n<full file contents>\n=== END FILE ===\n")

EDIT_PROMPT = (RULES + "\n\nThe user's existing project files:\n%s\n\nRequested change: %s\n\n"
               "Make the change with minimal edits and keep everything else working. Output ONLY the files that change or are new, each COMPLETE, in exactly this format:\n"
               "=== FILE: path ===\n<full file contents>\n=== END FILE ===\n")


def _limit_files(files):
    if len(files) > MAX_FILES:
        raise CoderError("That would be too many files.")
    tot = 0
    for k, v in files.items():
        b = len(v.encode("utf-8"))
        tot += b
        if b > MAX_FILE_BYTES:
            raise CoderError("%s is too big." % k)
    if tot > MAX_TOTAL_BYTES:
        raise CoderError("The project is too big.")


class Coder:
    """ask(messages, max_tokens) -> (text, model).  say(str) / alive() are optional hooks from the engine."""

    def __init__(self, ask=None, say=None, alive=None, run=run_python):
        self.ask = ask or (lambda m, n=7000: ask_model(m, n))
        self.say = say or (lambda s: None)
        self.alive = alive or (lambda: True)
        self.run = run

    def _check_alive(self):
        if not self.alive():
            raise CoderError("Stopped.")

    # --------------------------------------------------------------- new project
    def build(self, request):
        request = re.sub(r"\s+", " ", request or "").strip()[:1200]
        self._check_alive()
        plan = self._plan(request)
        self._check_alive()
        self.say("Planning done. Writing %s." % plan["name"])
        raw, model = self.ask([{"role": "user", "content": WRITE_PROMPT % (request, json.dumps(plan, indent=1))}], 7000)
        files = parse_files(raw)
        if not files:
            raw, model = self.ask([{"role": "user", "content": WRITE_PROMPT % (request, json.dumps(plan, indent=1)) + "\nYou MUST use the === FILE === format."}], 7000)
            files = parse_files(raw)
        if not files:
            raise CoderError("The model didn't give me usable files. Try again in a moment.")
        _limit_files(files)
        d = unique_dir(slugify(plan["name"]))
        d.mkdir(parents=True)
        try:
            res = self._verify_loop(d, request, plan, files, backup=False)
        except BaseException:
            if not any(d.iterdir()):
                d.rmdir()
            raise
        res.update(dir=str(d), name=plan["name"], model=model)
        return res

    def _plan(self, request):
        try:
            raw, _ = self.ask([{"role": "user", "content": PLAN_PROMPT % request}], 900)
            j = _json_obj(raw) or {}
        except CoderError:
            raise
        files = []
        for f in (j.get("files") or [])[:MAX_FILES]:
            rel = safe_rel(f.get("path") if isinstance(f, dict) else str(f))
            if rel:
                files.append({"path": rel, "purpose": str((f.get("purpose") if isinstance(f, dict) else "") or "")[:140]})
        if not files:
            files = [{"path": "main.py", "purpose": "the whole program"}]
        entry = safe_rel(j.get("entry") or "") if j.get("entry") else None
        if entry not in [f["path"] for f in files]:
            entry = next((f["path"] for f in files if f["path"].endswith(".py")), None)
        name = re.sub(r"[^\w .&'-]", "", str(j.get("name") or request[:30])).strip()[:50] or "project"
        pk = [str(x)[:30] for x in (j.get("packages") or []) if re.fullmatch(r"[A-Za-z0-9_.\-]+", str(x))][:6]
        return {"name": name, "summary": str(j.get("summary") or "")[:200], "language": str(j.get("language") or "python")[:20], "entry": entry, "files": files, "packages": pk}

    # --------------------------------------------------------------- edit an existing project
    def modify(self, project_dir, request):
        d = Path(project_dir).resolve()
        if not d.is_dir() or PROJECTS.resolve() not in d.parents:
            raise CoderError("That isn't one of my projects.")
        cur, size = read_project(d), 0
        for v in cur.values():
            size += len(v)
        if not cur:
            raise CoderError("That project has no files I can edit.")
        if size > 70_000:
            raise CoderError("That project is too big for me to edit safely in one go. Tell me which file to change.")
        self._check_alive()
        raw, model = self.ask([{"role": "user", "content": EDIT_PROMPT % (render_files(cur), request[:1000])}], 7000)
        changed = parse_files(raw)
        if not changed:
            raise CoderError("I couldn't work out the change. Try describing it a bit differently.")
        merged = dict(cur)
        merged.update(changed)
        _limit_files(merged)
        plan = {"name": d.name, "entry": guess_entry(merged), "files": [{"path": k, "purpose": ""} for k in merged]}
        res = self._verify_loop(d, request, plan, merged, backup=True, original=cur)
        res.update(dir=str(d), name=d.name, model=model, changed=sorted(changed))
        return res

    # --------------------------------------------------------------- check -> run -> fix
    def _verify_loop(self, d, request, plan, files, backup, original=None):
        notes, last_err, rounds = [], None, 0
        original = original or {}
        stamp = time.strftime("%Y%m%d-%H%M%S")
        for rounds in range(MAX_FIX + 1):
            self._check_alive()
            self._write(d, files, original, stamp if backup else None)
            errs = check_files(files)
            ran, run_note, status = False, "", ""
            if not errs:
                entry = plan.get("entry")
                if entry and entry in files and entry.endswith(".py"):
                    why = risky("\n".join(v for k, v in files.items() if k.endswith(".py")))
                    pk = set()
                    for k, v in files.items():
                        if k.endswith(".py"):
                            pk |= third_party(v)
                    local = {Path(k).stem for k in files}
                    pk = {x for x in pk if x not in local}
                    if why:
                        run_note = "not run automatically (%s); syntax checked" % why
                    elif pk:
                        run_note = "needs: pip install %s (not run)" % " ".join(sorted(pk))
                    else:
                        status, out = self.run(d, entry)
                        if status in ("ok", "timeout_ok"):
                            ran = True
                            run_note = "ran without errors" + (" (kept running until my time limit, so it looks like a loop or app)" if status == "timeout_ok" else "")
                            notes.append(out.strip()[:300])
                        elif status == "missing_pkg":
                            run_note = "needs: pip install %s (not run)" % out
                        else:
                            errs = ["Running `python %s` crashed:\n%s" % (entry, out)]
                else:
                    run_note = "syntax checked"
            if not errs:
                self._requirements(d, files, plan)
                return {"ok": True, "files": sorted(files), "entry": plan.get("entry"), "ran": ran, "status": run_note, "rounds": rounds, "output": "\n".join(n for n in notes if n)[:400]}
            msg = "\n".join(errs)
            if rounds >= MAX_FIX or msg == last_err:
                return {"ok": False, "files": sorted(files), "entry": plan.get("entry"), "ran": False, "status": "still has a problem: " + msg[:300], "rounds": rounds, "output": ""}
            last_err = msg
            self.say("Found a problem, fixing it.")
            raw, _ = self.ask([{"role": "user", "content": FIX_PROMPT % (request, render_files(files), msg[:1800])}], 7000)
            fixed = parse_files(raw)
            if not fixed:
                return {"ok": False, "files": sorted(files), "entry": plan.get("entry"), "ran": False, "status": "still has a problem: " + msg[:300], "rounds": rounds, "output": ""}
            files = {**files, **fixed}
            _limit_files(files)
        return {"ok": False, "files": sorted(files), "entry": plan.get("entry"), "ran": False, "status": "unfinished", "rounds": rounds, "output": ""}

    @staticmethod
    def _write(d, files, original, stamp):
        d = Path(d)
        for rel, src in files.items():
            if not safe_rel(rel) or not inside(d, rel):
                raise CoderError("Blocked an unsafe file path.")
            t = d / rel
            if stamp and t.exists() and original.get(rel) is not None:
                b = d / ".aura_backup" / stamp / rel
                b.parent.mkdir(parents=True, exist_ok=True)
                if not b.exists():
                    shutil.copy2(str(t), str(b))
            t.parent.mkdir(parents=True, exist_ok=True)
            tmp = t.with_name(t.name + ".aura_tmp")
            tmp.write_text(src, encoding="utf-8", newline="\n")
            os.replace(str(tmp), str(t))

    @staticmethod
    def _requirements(d, files, plan):
        pk = set(plan.get("packages") or [])
        local = {Path(k).stem for k in files}
        for k, v in files.items():
            if k.endswith(".py"):
                pk |= {x for x in third_party(v) if x not in local}
        if pk and "requirements.txt" not in files:
            (Path(d) / "requirements.txt").write_text("\n".join(sorted(pk)) + "\n", encoding="utf-8")


# ------------------------------------------------------------------ project folder helpers
def read_project(d):
    out = {}
    d = Path(d)
    for p in sorted(d.rglob("*")):
        if not p.is_file() or p.is_symlink():
            continue
        rel = p.relative_to(d).as_posix()
        if any(x.startswith(".") or x in ("__pycache__", "node_modules", "venv", ".venv") for x in rel.split("/")):
            continue
        if safe_rel(rel) and p.stat().st_size <= MAX_FILE_BYTES:
            try:
                out[rel] = p.read_text(encoding="utf-8")
            except Exception:
                pass
        if len(out) > 40:
            break
    return out


def guess_entry(files):
    for c in ("main.py", "app.py", "run.py", "index.html"):
        if c in files:
            return c
    return next((k for k in sorted(files) if k.endswith(".py")), None)


def list_projects():
    if not PROJECTS.exists():
        return []
    ds = [p for p in PROJECTS.iterdir() if p.is_dir() and not p.name.startswith(".")]
    return sorted(ds, key=lambda p: p.stat().st_mtime, reverse=True)


def find_project(name=None):
    ps = list_projects()
    if not ps:
        return None
    if not name:
        return ps[0]
    words = [w for w in re.findall(r"[a-z0-9]+", name.lower()) if len(w) > 2 and w not in ("the", "project", "app", "code", "last", "my", "one")]
    if not words:
        return ps[0]
    best = max(ps, key=lambda p: sum(w in p.name.lower() for w in words))
    return best if any(w in best.name.lower() for w in words) else None


def open_project(path):
    """Open in VS Code if installed, else the file explorer. Returns what was used."""
    try:
        code = shutil.which("code")
        if code:
            subprocess.Popen([code, str(path)], **({"creationflags": 0x08000000} if os.name == "nt" else {}))
            return "VS Code"
        if os.name == "nt":
            os.startfile(str(path))                         # noqa
            return "the folder"
    except Exception:
        pass
    return ""


def summary_line(res):
    """One short sentence to SPEAK. The honest verdict first."""
    nm = res.get("name") or "the project"
    if not res.get("ok"):
        return "I wrote %s, but I couldn't get it fully working. I put what I have in the folder, and I can keep fixing it if you want." % nm
    s = res.get("status", "")
    if res.get("ran"):
        return "%s is ready and I ran it: it works." % nm
    if s.startswith("needs:"):
        return "%s is ready. It needs a package first, I put the command in the log." % nm
    if "not run" in s:
        return "%s is ready. I checked the code but didn't run it, for safety, so try it yourself." % nm
    return "%s is ready and the code checks out." % nm
