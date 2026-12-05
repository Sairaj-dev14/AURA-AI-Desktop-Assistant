"""aura_winapi.py - thin ctypes layer over the Windows API (no pywin32 needed).
Everything degrades to a harmless no-op on non-Windows so the rest of AURA stays importable."""
import ctypes
import os
import time
from pathlib import Path

IS_WIN = os.name == "nt"

VK_MUTE, VK_VOL_DOWN, VK_VOL_UP = 0xAD, 0xAE, 0xAF
VK_NEXT, VK_PREV, VK_STOP, VK_PLAYPAUSE = 0xB0, 0xB1, 0xB2, 0xB3

if IS_WIN:
    from ctypes import wintypes
    user32 = ctypes.windll.user32
    user32.GetForegroundWindow.restype = wintypes.HWND
    user32.IsWindowVisible.argtypes = [wintypes.HWND]
    user32.IsIconic.argtypes = [wintypes.HWND]
    user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
    user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.SetForegroundWindow.argtypes = [wintypes.HWND]
    user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    _ENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    user32.EnumWindows.argtypes = [_ENUMPROC, wintypes.LPARAM]


def dpi_aware():
    """Call before Tk is created: makes screen coordinates (mouse, screenshots) physical pixels."""
    if not IS_WIN:
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


# ---------------------------------------------------------------- windows
def _proc_name(pid):
    try:
        import psutil
        return psutil.Process(pid).name().lower()
    except Exception:
        return ""


def _title(hwnd):
    n = user32.GetWindowTextLengthW(hwnd)
    if n <= 0:
        return ""
    buf = ctypes.create_unicode_buffer(n + 1)
    user32.GetWindowTextW(hwnd, buf, n + 1)
    return buf.value


def _is_cloaked(hwnd):
    try:
        c = ctypes.c_int(0)
        ctypes.windll.dwmapi.DwmGetWindowAttribute(hwnd, 14, ctypes.byref(c), 4)
        return c.value != 0
    except Exception:
        return False


def list_windows():
    """Visible, titled, non-tool windows in z-order (topmost first):
    [{'hwnd', 'title', 'exe'}]."""
    if not IS_WIN:
        return []
    out = []

    def cb(hwnd, _lparam):
        try:
            if not user32.IsWindowVisible(hwnd) or _is_cloaked(hwnd):
                return True
            if user32.GetWindowLongW(hwnd, -20) & 0x80:          # WS_EX_TOOLWINDOW
                return True
            title = _title(hwnd)
            if not title or title == "Program Manager":
                return True
            pid = wintypes.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            out.append({"hwnd": hwnd, "title": title, "exe": _proc_name(pid.value)})
        except Exception:
            pass
        return True

    user32.EnumWindows(_ENUMPROC(cb), 0)
    return out


def foreground():
    """(hwnd, title, exe) of the active window, or None."""
    if not IS_WIN:
        return None
    hwnd = user32.GetForegroundWindow()
    if not hwnd:
        return None
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return hwnd, _title(hwnd), _proc_name(pid.value)


def focus(hwnd):
    if not IS_WIN:
        return False
    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, 9)                               # SW_RESTORE
    user32.keybd_event(0x12, 0, 0, 0)                            # tap ALT: lets SetForegroundWindow through
    user32.keybd_event(0x12, 0, 2, 0)
    return bool(user32.SetForegroundWindow(hwnd))


def window_rect(hwnd):
    """(left, top, width, height) of a window, or None."""
    if not IS_WIN or not hwnd:
        return None
    try:
        r = wintypes.RECT()
        user32.GetWindowRect(hwnd, ctypes.byref(r))
        w, h = r.right - r.left, r.bottom - r.top
        return (max(r.left, 0), max(r.top, 0), w, h) if w > 80 and h > 80 else None
    except Exception:
        return None


def close(hwnd):
    if IS_WIN:
        user32.PostMessageW(hwnd, 0x0010, 0, 0)                  # WM_CLOSE (graceful: apps may ask to save)


def show(hwnd, state):
    if IS_WIN:
        user32.ShowWindow(hwnd, {"min": 6, "max": 3, "restore": 9}[state])


def wait_foreground_change(old_hwnd, timeout=3.0):
    """Block until a different window becomes active (e.g. the app we just launched)."""
    t0 = time.time()
    while time.time() - t0 < timeout:
        fg = foreground()
        if fg and fg[0] != old_hwnd:
            time.sleep(0.15)
            return True
        time.sleep(0.08)
    return False


# ---------------------------------------------------------------- keys / system
def tap_vk(vk, times=1):
    if not IS_WIN:
        return
    for _ in range(times):
        user32.keybd_event(vk, 0, 1, 0)                          # KEYEVENTF_EXTENDEDKEY
        user32.keybd_event(vk, 0, 3, 0)                          # | KEYEVENTF_KEYUP


def lock_workstation():
    if IS_WIN:
        user32.LockWorkStation()


# ---------------------------------------------------------------- known folders (OneDrive-safe)
_FOLDER_IDS = {
    "documents": "FDD39AD0-238F-46AF-ADB4-6C85480369C7",
    "desktop": "B4BFCC3A-DB2C-424C-B029-7FE99A87C641",
    "downloads": "374DE290-123F-4565-9164-39C4925E467B",
    "pictures": "33E28130-4E1E-4676-835A-98395C3BC3BB",
    "videos": "18989B1D-99B5-455B-841C-AB7C74E4DDFC",
    "music": "4BD8D571-6D19-48D3-BE97-422220080E43",
}


def known_folder(key):
    """Real path of Documents/Desktop/... even when Windows redirects it to OneDrive."""
    fallback = Path.home() / key.capitalize()
    if not IS_WIN or key not in _FOLDER_IDS:
        return fallback
    try:
        import uuid

        class GUID(ctypes.Structure):
            _fields_ = [("a", ctypes.c_ulong), ("b", ctypes.c_ushort), ("c", ctypes.c_ushort),
                        ("d", ctypes.c_ubyte * 8)]

        u = uuid.UUID(_FOLDER_IDS[key])
        g = GUID(u.time_low, u.time_mid, u.time_hi_version, (ctypes.c_ubyte * 8)(*u.bytes[8:]))
        fn = ctypes.windll.shell32.SHGetKnownFolderPath
        fn.argtypes = [ctypes.POINTER(GUID), wintypes.DWORD, wintypes.HANDLE, ctypes.POINTER(ctypes.c_wchar_p)]
        out = ctypes.c_wchar_p()
        if fn(ctypes.byref(g), 0, None, ctypes.byref(out)) == 0:
            p = out.value
            ctypes.windll.ole32.CoTaskMemFree(out)
            return Path(p)
    except Exception:
        pass
    return fallback


_AUD = [0.0, False]


def audio_playing():
    """True if another app (Spotify, YouTube in a browser, a video player...) is currently playing sound.
    AURA's own voice (python) is ignored. Cached for 1.5 s."""
    if not IS_WIN:
        return False
    now = time.time()
    if now - _AUD[0] < 1.5:
        return _AUD[1]
    _AUD[0] = now
    try:
        import comtypes
        try:
            comtypes.CoInitialize()
        except Exception:
            pass
        from pycaw.pycaw import AudioUtilities
        own, active = ("python.exe", "pythonw.exe"), False
        for sess in AudioUtilities.GetAllSessions():
            proc = sess.Process
            if proc and proc.name().lower() in own:
                continue
            if sess.State == 1:                      # AudioSessionStateActive
                active = True
                break
        _AUD[1] = active
    except Exception:
        _AUD[1] = False
    return _AUD[1]
