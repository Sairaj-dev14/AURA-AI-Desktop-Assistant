"""aura_hotkey.py - global keyboard shortcut that opens/focuses the AURA window from anywhere (default Ctrl+Alt+A; change with AURA_HOTKEY=ctrl+shift+space)."""
import ctypes
import os
import sys
import threading

_MODS = {"alt": 0x1, "ctrl": 0x2, "control": 0x2, "shift": 0x4, "win": 0x8, "windows": 0x8}
_KEYS = {"space": 0x20, "enter": 0x0D, "tab": 0x09, "esc": 0x1B, "`": 0xC0, "/": 0xBF, ".": 0xBE, ",": 0xBC, ";": 0xBA}
WM_HOTKEY, MOD_NOREPEAT = 0x0312, 0x4000


def parse(spec):
    mods, vk = 0, 0
    for p in [x.strip().lower() for x in spec.split("+") if x.strip()]:
        if p in _MODS:
            mods |= _MODS[p]
        elif p in _KEYS:
            vk = _KEYS[p]
        elif len(p) == 1 and p.isalnum():
            vk = ord(p.upper())
        elif p.startswith("f") and p[1:].isdigit():
            vk = 0x6F + int(p[1:])                              # F1 = 0x70
    return mods, vk


def register(callback, spec=None):
    """Start listening for the shortcut in a background thread. Returns the spec used, or '' if it could not be registered."""
    spec = spec or os.getenv("AURA_HOTKEY", "ctrl+alt+a")
    if sys.platform != "win32":
        return ""
    mods, vk = parse(spec)
    if not (mods and vk):
        print("AURA_HOTKEY %r not understood" % spec)
        return ""
    ok = threading.Event()
    result = {"ok": False}

    def loop():
        u = ctypes.windll.user32
        result["ok"] = bool(u.RegisterHotKey(None, 0xA11A, mods | MOD_NOREPEAT, vk))
        ok.set()
        if not result["ok"]:
            return
        msg = ctypes.wintypes.MSG()
        while u.GetMessageW(ctypes.byref(msg), None, 0, 0) != 0:
            if msg.message == WM_HOTKEY:
                try:
                    callback()
                except Exception as e:
                    print("hotkey:", repr(e)[:80])
    import ctypes.wintypes                                       # noqa: E402  (Windows only)
    threading.Thread(target=loop, daemon=True).start()
    ok.wait(2)
    if not result["ok"]:
        print("Shortcut %s is taken by another app - set AURA_HOTKEY in .env to something else." % spec)
        return ""
    return spec


def bring_to_front(title_part="AURA | Neural Workspace"):
    """Restore and focus the AURA app window if it exists. Returns True if found."""
    if sys.platform != "win32":
        return False
    u = ctypes.windll.user32
    found = []
    PROC = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

    def cb(h, _):
        n = u.GetWindowTextLengthW(h)
        if n:
            buf = ctypes.create_unicode_buffer(n + 1)
            u.GetWindowTextW(h, buf, n + 1)
            if title_part in buf.value and u.IsWindowVisible(h) or (title_part in buf.value):
                found.append(h)
        return True
    u.EnumWindows(PROC(cb), 0)
    if not found:
        return False
    h = found[0]
    if u.IsIconic(h):
        u.ShowWindow(h, 9)                                       # SW_RESTORE
    u.keybd_event(0x12, 0, 0, 0)                                 # tap Alt so Windows lets us take the foreground
    u.keybd_event(0x12, 0, 2, 0)
    u.SetForegroundWindow(h)
    return True
