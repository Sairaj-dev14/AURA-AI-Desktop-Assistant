"""aura_writer.py - reliable "write on my screen" for AURA.

Why the old approach fails: typing key-by-key (pyautogui.write) is slow, drops
characters, can't do unicode, and often types into AURA's own window because
AURA still has focus. This module:
  1. hands focus back to the previous window if AURA is in front,
  2. pastes text through the clipboard (instant, unicode-safe), then restores
     your old clipboard,
  3. can stream LLM output into the page sentence by sentence.
"""
import os
import re
import threading
import time

_lock = threading.Lock()

# ------------------------------------------------------------------ dictation text
_SPOKEN = [
    ("full stop", "."), ("period", "."), ("comma", ","),
    ("question mark", "?"), ("exclamation mark", "!"), ("exclamation point", "!"),
    ("semicolon", ";"), ("colon", ":"),
    ("new paragraph", "\n\n"), ("new line", "\n"),      # last, so punctuation can't eat them
]
_PUNCT = set(".,?!;:")


def spoken_to_text(s):
    """'hello comma how are you question mark' -> 'Hello, how are you?'"""
    t = s.strip()
    for word, sym in _SPOKEN:
        rep = sym + " " if sym in _PUNCT else sym
        t = re.sub(r"\s*\b%s\b\s*" % re.escape(word), lambda m, r=rep: r, t, flags=re.I)
    t = re.sub(r"\s+([,.?!;:])", r"\1", t)
    t = re.sub(r"[ \t]+\n", "\n", t)
    t = re.sub(r"\n[ \t]+", "\n", t)
    t = re.sub(r"(^|[.?!]\s|\n)([a-z])", lambda m: m.group(1) + m.group(2).upper(), t)
    return t.strip(" ")


_GEN_START = re.compile(
    r"^(a|an|me|some|about|up|out)\b|^(the\s+)?(email|letter|essay|paragraph|poem|story|"
    r"summary|code|message|application|reply|speech|caption)\b", re.I)
_LITERAL_START = re.compile(r"^(down|this|that|the following)\b[:,]?\s*", re.I)


def parse_write_command(text):
    """'write hello world' -> ('literal','Hello world')
       'write an email about leave' -> ('generate','an email about leave')
       anything else -> None"""
    m = re.match(r"^(?:please\s+)?(?:write|type|dictate|enter)\s+(.+)$", text.strip(), re.I)
    if not m:
        return None
    rest = m.group(1).strip()
    lit = _LITERAL_START.match(rest)
    if lit:
        return ("literal", spoken_to_text(rest[lit.end():]))
    if _GEN_START.match(rest):
        return ("generate", rest)
    return ("literal", spoken_to_text(rest))


# ------------------------------------------------------------------ focus handling
def _foreground_title():
    if os.name != "nt":
        return ""
    try:
        import ctypes
        u = ctypes.windll.user32
        hwnd = u.GetForegroundWindow()
        buf = ctypes.create_unicode_buffer(256)
        u.GetWindowTextW(hwnd, buf, 256)
        return buf.value
    except Exception:
        return ""


def focus_target(own_title_hint="AURA", tries=2):
    """If AURA's own window is in front, alt-tab back to whatever you were using."""
    import pyautogui
    for _ in range(tries):
        if own_title_hint.lower() in _foreground_title().lower():
            pyautogui.hotkey("alt", "tab")
            time.sleep(0.25)
        else:
            break


# ------------------------------------------------------------------ writing
def paste_text(text, restore_clipboard=True):
    import pyautogui
    import pyperclip
    with _lock:
        old = None
        if restore_clipboard:
            try:
                old = pyperclip.paste()
            except Exception:
                pass
        try:
            pyperclip.copy(text)
            time.sleep(0.04)
            pyautogui.hotkey("ctrl", "v")
            time.sleep(0.12)              # let the target app read the clipboard
        except Exception:
            pyautogui.write(text, interval=0)   # last-resort fallback (ASCII only)
        finally:
            if old is not None:
                try:
                    pyperclip.copy(old)
                except Exception:
                    pass


def write_text(text, own_title_hint="AURA"):
    focus_target(own_title_hint)
    paste_text(text)


def write_stream(chunks, own_title_hint="AURA", flush_chars=70):
    """Type LLM output as it is generated (flushes at sentence ends / long runs)."""
    focus_target(own_title_hint)
    buf, full = "", []
    for c in chunks:
        buf += c
        cut = None
        for m in re.finditer(r"[.!?:]\s|\n", buf):
            cut = m.end()
        if cut is None and len(buf) >= flush_chars:
            cut = buf.rfind(" ") + 1 or None
        if cut:
            paste_text(buf[:cut])
            full.append(buf[:cut])
            buf = buf[cut:]
    if buf:
        paste_text(buf)
        full.append(buf)
    return "".join(full)


# ------------------------------------------------------------------ editing keys
KEY_COMMANDS = {
    "press enter": ("enter",), "enter": ("enter",), "new line key": ("enter",),
    "press tab": ("tab",), "select all": ("ctrl", "a"), "copy that": ("ctrl", "c"),
    "copy": ("ctrl", "c"), "paste": ("ctrl", "v"), "cut": ("ctrl", "x"),
    "undo": ("ctrl", "z"), "undo that": ("ctrl", "z"), "redo": ("ctrl", "y"),
    "save": ("ctrl", "s"), "save file": ("ctrl", "s"), "backspace": ("backspace",),
    "delete": ("delete",), "delete that": ("ctrl", "backspace"),
    "press escape": ("esc",), "find": ("ctrl", "f"),
}


def press_command(text):
    import pyautogui
    keys = KEY_COMMANDS.get(text.strip().lower())
    if not keys:
        return False
    focus_target()
    pyautogui.hotkey(*keys)
    return True
