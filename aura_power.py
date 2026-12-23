"""aura_power.py - keep AURA reachable when the screen is locked.

* keep_awake(): tells Windows not to put the PC to sleep while AURA runs (the screen may still turn off and lock, and the
  microphone keeps working, so you can talk to her from the lock screen). A sleeping laptop is fully off for software, nothing can fix that.
* locked(): True while the Windows lock screen is showing. Windows never lets a program type into it (it is a separate secure desktop),
  so screen jobs wait until you unlock; mail, news, lookups, files and answers still work.
* watch(): calls back the moment you unlock.
Lid close still sleeps the laptop unless you set Control Panel > Power Options > "When I close the lid" to "Do nothing".
"""
import ctypes
import sys
import threading
import time

ES_CONTINUOUS, ES_SYSTEM_REQUIRED = 0x80000000, 0x00000001
_on = False
_state = {"locked": False}


def _win():
    return sys.platform == "win32"


def keep_awake(on=True):
    """Hold (or release) the no-sleep request. The request belongs to a thread, so a dedicated one keeps it alive."""
    global _on
    _on = bool(on)
    if not _win():
        return False
    if on and not getattr(keep_awake, "_t", None):
        def hold():
            k = ctypes.windll.kernel32
            while True:
                k.SetThreadExecutionState(ES_CONTINUOUS | ES_SYSTEM_REQUIRED if _on else ES_CONTINUOUS)
                time.sleep(20)
        keep_awake._t = threading.Thread(target=hold, daemon=True)
        keep_awake._t.start()
    elif not on:
        ctypes.windll.kernel32.SetThreadExecutionState(ES_CONTINUOUS)
    return True


def is_on():
    return _on


def locked():
    """True when the lock screen (secure desktop) is the active desktop."""
    if not _win():
        return False
    try:
        u = ctypes.windll.user32
        h = u.OpenInputDesktop(0, False, 0x0100)          # DESKTOP_SWITCHDESKTOP: fails while the lock screen owns input
        if not h:
            return True
        ok = u.SwitchDesktop(h)
        u.CloseDesktop(h)
        return not ok
    except Exception:
        return False


def watch(on_unlock, on_lock=None, every=1.5):
    def loop():
        while True:
            now = locked()
            if now != _state["locked"]:
                _state["locked"] = now
                try:
                    (on_lock if now else on_unlock) and (on_lock if now else on_unlock)()
                except Exception as e:
                    print("power watch:", repr(e)[:80])
            time.sleep(every)
    threading.Thread(target=loop, daemon=True).start()
