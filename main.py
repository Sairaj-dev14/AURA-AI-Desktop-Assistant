"""AURA 4 - launch with:  python main.py          (add --background to start hidden in the tray)"""
import os
import sys

os.chdir(os.path.dirname(os.path.abspath(__file__)))
BACKGROUND = "--background" in sys.argv

import startup                    # noqa: E402

if not startup.single_instance():  # already running: it was asked to show its window
    sys.exit(0)

if BACKGROUND:                    # started by Windows at login (pythonw: no console) -> keep a log, wait for Wi-Fi
    try:
        import aura_config as _cfg
        sys.stdout = sys.stderr = open(_cfg.DATA / "aura.log", "a", buffering=1, encoding="utf-8")
    except Exception:
        pass
    startup.wait_for_network(45)

import aura_winapi                # noqa: E402

aura_winapi.dpi_aware()           # must run before Tk exists

from aura_engine import Engine    # noqa: E402

if __name__ == "__main__":
    ui = None
    if os.getenv("AURA_UI", "").lower() != "classic":          # new 3D gold interface; AURA_UI=classic in .env brings back the old window
        try:
            from aura_ui_web import AuraWebUI
            ui = AuraWebUI(Engine, background=BACKGROUND)
        except Exception as e:
            print("New interface unavailable, using the classic window:", repr(e))
    if ui is None:
        from aura_ui import AuraUI
        ui = AuraUI(Engine, background=BACKGROUND)
    ui.run()
