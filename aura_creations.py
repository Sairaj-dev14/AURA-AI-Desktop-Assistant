"""aura_creations.py - where AURA saves things she makes (presentations, websites): a separate folder, never inside the AURA code folder."""
import os
import re
import sys
import time
from pathlib import Path

import aura_config as cfg


def _desktop():
    """The real Desktop folder (follows OneDrive redirection on Windows)."""
    if sys.platform == "win32":
        try:
            import ctypes
            buf = ctypes.create_unicode_buffer(260)
            ctypes.windll.shell32.SHGetFolderPathW(None, 0x0000, None, 0, buf)     # CSIDL_DESKTOP
            if buf.value and Path(buf.value).exists():
                return Path(buf.value)
        except Exception:
            pass
    d = Path.home() / "Desktop"
    return d if d.exists() else Path.home() / "Documents"


def base_dir():
    custom = os.getenv("AURA_OUTPUT_DIR", "")
    return Path(custom) if custom else _desktop() / "AURA Creations"


def project_dir(kind, title):
    """-> a fresh folder like  Desktop/AURA Creations/Smart Weather Station - presentation  (never inside the AURA code folder)."""
    name = re.sub(r"[^\w\- ]+", "", title).strip()[:48] or kind
    d = base_dir() / ("%s - %s" % (name, kind))
    if d.exists():
        d = base_dir() / ("%s - %s (%s)" % (name, kind, time.strftime("%H%M%S")))
    d.mkdir(parents=True, exist_ok=True)
    return d
