"""aura_boot.py - start Ollama with speed-tuned settings; fetch the Vosk model if missing."""
import json
import os
import shutil
import subprocess
import threading
import time
import urllib.request
import zipfile

import aura_config as cfg

_opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))      # ignore system proxies for localhost


def _tags(host):
    with _opener.open(host + "/api/tags", timeout=1.5) as r:
        return json.loads(r.read().decode("utf-8"))


def is_running(host=cfg.OLLAMA_HOST):
    try:
        _tags(host)
        return True
    except Exception:
        return False


def installed_models(host=cfg.OLLAMA_HOST):
    try:
        return [m.get("name", "") for m in _tags(host).get("models", [])]
    except Exception:
        return []


def _find_exe():
    exe = shutil.which("ollama")
    if exe:
        return exe
    for base in (os.environ.get("LOCALAPPDATA", ""), os.environ.get("ProgramFiles", "")):
        for sub in (r"Programs\Ollama\ollama.exe", r"Ollama\ollama.exe"):
            p = os.path.join(base, sub) if base else ""
            if p and os.path.exists(p):
                return p
    return None


def ensure_ollama(timeout=40, log=print):
    """Start `ollama serve` if needed. When AURA launches it, it is started with flash attention,
    a quantised KV cache and keep-alive forever (all faster / lower RAM)."""
    if not is_running():
        exe = _find_exe()
        if not exe:
            log("Ollama is not installed. Get it from https://ollama.com")
            return False
        log("Starting Ollama...")
        env = dict(os.environ)
        env.setdefault("OLLAMA_FLASH_ATTENTION", "1")
        env.setdefault("OLLAMA_KV_CACHE_TYPE", "q8_0")
        env.setdefault("OLLAMA_KEEP_ALIVE", "-1")
        flags = (subprocess.CREATE_NO_WINDOW | subprocess.DETACHED_PROCESS) if os.name == "nt" else 0
        subprocess.Popen([exe, "serve"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         stdin=subprocess.DEVNULL, creationflags=flags, env=env)
        t0 = time.time()
        while time.time() - t0 < timeout and not is_running():
            time.sleep(0.3)
        if not is_running():
            log("Ollama did not start within %ds." % timeout)
            return False
    names = installed_models()
    for needed in (cfg.LLM_MODEL,):
        if not any(n == needed or n.split(":")[0] == needed for n in names):
            log("Model '%s' is missing. Run: ollama pull %s" % (needed, needed))
    return True


def ensure_vosk_model(log=print):
    """Download the small Vosk model (~40 MB) the first time AURA runs."""
    path = cfg.VOSK_MODEL_PATH
    if path.exists():
        return True
    url = "https://alphacephei.com/vosk/models/%s.zip" % cfg.VOSK_MODEL_NAME
    try:
        cfg.MODELS_DIR.mkdir(exist_ok=True)
        zpath = cfg.MODELS_DIR / (cfg.VOSK_MODEL_NAME + ".zip")
        log("Downloading speech model (one time, ~40 MB)...")
        urllib.request.urlretrieve(url, zpath)
        with zipfile.ZipFile(zpath) as z:
            z.extractall(cfg.MODELS_DIR)
        zpath.unlink(missing_ok=True)
        log("Speech model ready.")
        return path.exists()
    except Exception as e:
        log("Could not download the speech model (%r). Download %s manually into the models folder." % (e, url))
        return False


def ensure_spk_model(log=print):
    """Speaker-recognition model (~13 MB), only needed for 'learn my voice'."""
    path = cfg.SPK_MODEL_PATH
    if path.exists():
        return True
    url = "https://alphacephei.com/vosk/models/%s.zip" % cfg.SPK_MODEL_NAME
    try:
        cfg.MODELS_DIR.mkdir(exist_ok=True)
        zpath = cfg.MODELS_DIR / (cfg.SPK_MODEL_NAME + ".zip")
        log("Downloading the voice-recognition model (one time, ~13 MB)...")
        urllib.request.urlretrieve(url, zpath)
        with zipfile.ZipFile(zpath) as z:
            z.extractall(cfg.MODELS_DIR)
        zpath.unlink(missing_ok=True)
        return path.exists()
    except Exception as e:
        log("Could not download the voice model (%r)." % (e,))
        return False


def run_async(fn, *a):
    threading.Thread(target=fn, args=a, daemon=True).start()
