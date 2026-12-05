"""aura_screen.py - fast screen capture for AURA's vision model.

mss grabs a full screen in ~10-20 ms (vs 100+ ms for PIL.ImageGrab/pyautogui).
Images are downscaled before being sent to the vision model: fewer pixels =
far fewer vision tokens = much faster answers, with text still readable.
"""
import base64
import io
import os
import threading

_local = threading.local()


def _sct():
    import mss
    s = getattr(_local, "sct", None)      # mss handles are per-thread
    if s is None:
        s = _local.sct = mss.mss()
    return s


def active_window_region():
    """(left, top, width, height) of the foreground window, or None."""
    if os.name != "nt":
        return None
    try:
        import ctypes
        from ctypes import wintypes
        u = ctypes.windll.user32
        r = wintypes.RECT()
        u.GetWindowRect(u.GetForegroundWindow(), ctypes.byref(r))
        w, h = r.right - r.left, r.bottom - r.top
        if w > 50 and h > 50:
            return (max(r.left, 0), max(r.top, 0), w, h)
    except Exception:
        pass
    return None


def grab(monitor=1, region=None, max_side=1280):
    """Return a PIL RGB image. region=(left, top, width, height) optional."""
    from PIL import Image
    sct = _sct()
    if region:
        box = {"left": region[0], "top": region[1], "width": region[2], "height": region[3]}
    else:
        box = sct.monitors[monitor]
    shot = sct.grab(box)
    img = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")
    if max(img.size) > max_side:
        img.thumbnail((max_side, max_side), Image.BILINEAR)
    return img


def to_b64(img, quality=80):
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=quality)
    return base64.b64encode(buf.getvalue()).decode("ascii")


def grab_b64(monitor=1, region=None, max_side=1024, quality=80):
    return to_b64(grab(monitor, region, max_side), quality)


def grab_active_window_b64(max_side=1024, quality=80):
    return grab_b64(region=active_window_region(), max_side=max_side, quality=quality)


if __name__ == "__main__":
    import time
    grab()
    t = time.time()
    for _ in range(10):
        b = grab_b64()
    print("avg %.0f ms, %d KB" % ((time.time() - t) * 100, len(b) // 1024))
