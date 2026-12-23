"""aura_ptt.py - global hold-to-talk. Hold the key (default Ctrl+Alt+Space, change with AURA_PTT=ctrl+space / f9 ...), speak, let go.
Works from any app. Polls the key state (no hook, no admin rights, nothing to install)."""
import os
import sys
import threading
import time

from aura_hotkey import parse

VK_MOD = {0x1: 0x12, 0x2: 0x11, 0x4: 0x10, 0x8: 0x5B}      # MOD_ALT->VK_MENU, CTRL->VK_CONTROL, SHIFT, WIN


def keys_for(spec):
    mods, vk = parse(spec)
    return [v for m, v in VK_MOD.items() if mods & m], vk


def start(on_down, on_up, spec=None):
    """Returns the spec in use, or '' when unavailable."""
    spec = spec or os.getenv("AURA_PTT", "ctrl+alt+space")
    if sys.platform != "win32" or os.getenv("AURA_PTT_OFF") == "1":
        return ""
    mods, vk = keys_for(spec)
    if not vk:
        print("AURA_PTT %r not understood" % spec)
        return ""
    import ctypes
    gk = ctypes.windll.user32.GetAsyncKeyState

    def held():
        return all(gk(k) & 0x8000 for k in mods) and bool(gk(vk) & 0x8000)

    def loop():
        down = False
        t_down = 0.0
        while True:
            time.sleep(0.015)
            h = held()
            if h and not down:
                down, t_down = True, time.time()
                try:
                    on_down()
                except Exception as e:
                    print("ptt down:", repr(e)[:80])
            elif not h and down:
                down = False
                try:
                    on_up(time.time() - t_down)
                except Exception as e:
                    print("ptt up:", repr(e)[:80])

    threading.Thread(target=loop, daemon=True).start()
    return spec
