"""startup.py - run AURA at Windows login, keep one copy alive, hide it in the tray.

    python startup.py install     start AURA automatically when you sign in (no console window)
    python startup.py remove      stop starting automatically
    python startup.py status
"""
import os
import socket
import sys
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parent
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
VALUE = "AURA"
PORT = 47653                        # local-only socket: guarantees a single running copy
show_cb = None                      # set by the UI: called when a second launch asks the first to show itself


def _pythonw():
    exe = Path(sys.executable)
    w = exe.with_name("pythonw.exe")             # no console window
    return str(w if w.exists() else exe)


def command():
    return '"%s" "%s" --background' % (_pythonw(), ROOT / "main.py")


def install():
    import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
        winreg.SetValueEx(k, VALUE, 0, winreg.REG_SZ, command())
    return True


def remove():
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
            winreg.DeleteValue(k, VALUE)
    except FileNotFoundError:
        pass
    return True


def installed():
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            winreg.QueryValueEx(k, VALUE)
        return True
    except Exception:
        return False


_server = None


def single_instance():
    """True if we are the only AURA. Otherwise ask the running one to show its window and return False."""
    global _server
    s = socket.socket()
    try:
        s.bind(("127.0.0.1", PORT))
    except OSError:
        try:
            with socket.create_connection(("127.0.0.1", PORT), timeout=2) as c:
                c.sendall(b"show")
        except Exception:
            pass
        return False
    s.listen(2)
    _server = s

    def serve():
        while True:
            try:
                conn, _ = s.accept()
                data = conn.recv(16)
                conn.close()
                if data == b"show" and show_cb:
                    show_cb()
            except Exception:
                return
    threading.Thread(target=serve, daemon=True).start()
    return True


def wait_for_network(timeout=45):
    """At login Wi-Fi is often not up yet; the neural voice needs it, so wait a little."""
    import time
    t0 = time.time()
    while time.time() - t0 < timeout:
        try:
            socket.create_connection(("speech.platform.bing.com", 443), timeout=2).close()
            return True
        except OSError:
            time.sleep(2)
    return False


if __name__ == "__main__":
    cmd = (sys.argv[1] if len(sys.argv) > 1 else "status").lower()
    if cmd == "install":
        install()
        print("AURA will now start automatically when you sign in.\n" + command())
    elif cmd == "remove":
        remove()
        print("Automatic start removed.")
    else:
        print("Auto-start is", "ON" if installed() else "OFF")
