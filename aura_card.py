"""aura_card.py - the floating answer card: a small dark translucent card that appears over whatever you are working on,
streams the answer (bold + bullets), then fades away. Rendering is PIL (testable anywhere); the window is a borderless
always-on-top Tk Toplevel that never takes focus."""
import base64
import io
import os
import re
import sys
import threading
import time

from PIL import Image, ImageDraw, ImageFont

W = 560                       # card width (px)
PAD = 22
MAXH = 440
BG = (24, 27, 34)
EDGE = (58, 64, 76)
INK = (233, 230, 223)
DIM = (142, 150, 163)
KEY = (1, 2, 3)               # transparent colour for the rounded corners
DOT = {"listening": (95, 191, 166), "thinking": (231, 176, 79), "speaking": (120, 170, 255),
       "done": (142, 150, 163), "error": (208, 96, 79)}

_FONTS = {}
_CAND = {
    False: ["segoeui.ttf", "Inter-Regular.otf", "/usr/share/fonts/opentype/inter/Inter-Regular.otf", "DejaVuSans.ttf"],
    True: ["segoeuib.ttf", "Inter-SemiBold.otf", "/usr/share/fonts/opentype/inter/Inter-SemiBold.otf", "DejaVuSans-Bold.ttf"],
}


_CAND_HI = {False: ["Nirmala.ttf", "NirmalaUI.ttf", "mangal.ttf", "NotoSansDevanagari-Regular.ttf", "/usr/share/fonts/truetype/noto/NotoSansDevanagari-Regular.ttf", "Lohit-Devanagari.ttf"],
            True: ["NirmalaB.ttf", "Nirmala.ttf", "mangalb.ttf", "NotoSansDevanagari-Bold.ttf", "/usr/share/fonts/truetype/noto/NotoSansDevanagari-Bold.ttf", "Lohit-Devanagari.ttf"]}
_deva = [False]


def _font(size, bold=False):
    k = (size, bold, _deva[0])
    if k not in _FONTS:
        f = None
        for name in (_CAND_HI[bold] if _deva[0] else []) + _CAND[bold]:
            try:
                f = ImageFont.truetype(name, size)
                break
            except Exception:
                continue
        _FONTS[k] = f or ImageFont.load_default()
    return _FONTS[k]


def _runs(line):
    """'a **b** c' -> [(a,False),(b,True),(c,False)]"""
    out = []
    for i, part in enumerate(re.split(r"\*\*", line)):
        if part:
            out.append((part, i % 2 == 1))
    return out


def _layout(text, width, size=17):
    """Markdown-lite -> list of (indent_px, bullet, [(word, bold)...]) lines, wrapped to width."""
    lines = []
    f = _font(size)
    for raw in text.replace("\r", "").split("\n"):
        raw = raw.rstrip()
        if not raw.strip():
            lines.append(None)
            continue
        raw = re.sub(r"^#{1,4}\s*", "**", raw) + ("**" if re.match(r"^#{1,4}\s", raw) else "")
        m = re.match(r"^\s*(?:[-*•]|\d+[.)])\s+(.*)", raw)
        bullet = bool(m)
        body = m.group(1) if m else raw
        indent = 18 if bullet else 0
        words = []
        prev_end = True
        for seg, b in _runs(body):
            parts = seg.split(" ")
            for j, w in enumerate(parts):
                if w:
                    glue = (j == 0 and not seg.startswith(" ") and not prev_end and bool(words))
                    words.append((w, b, glue))
            prev_end = seg.endswith(" ")
        cur, curw, first = [], 0, True
        space = f.getlength(" ")
        avail = width - indent
        for w, b, g in words:
            wl = _font(size, b).getlength(w)
            sp = 0 if (g or not cur) else space
            if cur and curw + sp + wl > avail:
                lines.append((indent, bullet and first, cur))
                cur, curw, first, g, sp = [], 0, False, False, 0
            curw += sp + wl
            cur.append((w, b, g))
        if cur:
            lines.append((indent, bullet and first, cur))
    return lines


def _mix(c1, c2, p):
    return tuple(int(c1[i] + (c2[i] - c1[i]) * p) for i in range(3))


def _ease(p):
    p = max(0.0, min(1.0, p))
    return 1 - (1 - p) ** 3


def can_deva():
    try:
        from PIL import features
        return bool(features.check("raqm"))
    except Exception:
        return False


def natural_height(text, hint="", state="done"):
    _deva[0] = bool(re.search(r"[\u0900-\u097F]", (text or "") + (hint or "")))
    lines = _layout(text, W - 2 * PAD, 17) if text else []
    body = sum((26 if l else 10) for l in lines)
    full = 30 + body + (24 if hint else 0) + PAD * 2 - 8
    return min(MAXH, max(86, full))


def render(text="", state="done", hint="", scale=2, t=0.0, births=None, now=None, h=None):
    _deva[0] = bool(re.search(r"[\u0900-\u097F]", (text or "") + (hint or "")))
    """PIL RGB image of the card. `t` drives the little animations (pulse, waves); `births`/`now` fade each word in as it arrives.
    Returns the image (height = h or the natural height)."""
    size, lh = 17, 26
    inner = W - 2 * PAD
    lines = _layout(text, inner, size) if text else []
    head_h = 30
    foot = 24 if hint else 0
    full = head_h + sum((lh if l else 10) for l in lines) + foot + PAD * 2 - 8
    nat = min(MAXH, max(86, full))
    h = int(h) if h else nat
    skip = 0
    if full > h:                                                # long answers: keep the newest lines in view
        room = h - head_h - foot - PAD * 2 + 8
        acc, keep = 0, []
        for l in reversed(lines):
            step = lh if l else 10
            if acc + step > room:
                break
            acc += step
            keep.append(l)
        skip = sum(1 for l in lines if l) - sum(1 for l in keep if l)
        lines = list(reversed(keep))
    S = scale
    mask = Image.new("L", (W * S, h * S), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, W * S - 1, h * S - 1], radius=22 * S, fill=255)
    card = Image.new("RGB", (W * S, h * S), BG)
    big = Image.new("RGB", (W * S, h * S), KEY)
    ImageDraw.Draw(card).rounded_rectangle([0, 0, W * S - 1, h * S - 1], radius=22 * S, outline=EDGE, width=S)
    big.paste(card, (0, 0), mask.point(lambda v: 255 if v > 127 else 0))
    d = ImageDraw.Draw(big)
    col = DOT.get(state, DOT["done"])
    cy = (PAD + 6) * S
    import math
    live = state in ("listening", "thinking", "speaking")
    if live:                                                    # breathing halo around the status dot
        k = 0.5 + 0.5 * math.sin(t * (5.0 if state == "listening" else 3.2))
        hr = (6 + 5 * k) * S
        halo = _mix(BG, col, 0.28 * (1 - k) + 0.08)
        d.ellipse([PAD * S + 5 * S - hr, cy - hr, PAD * S + 5 * S + hr, cy + hr], fill=halo)
    d.ellipse([PAD * S, cy - 5 * S, PAD * S + 10 * S, cy + 5 * S], fill=col)
    if state in ("listening", "speaking"):                      # little voice bars next to the dot
        for i in range(5):
            amp = 0.35 + 0.65 * abs(math.sin(t * 6.5 + i * 1.3))
            bh = (3 + 9 * amp) * S
            bx = (PAD + 22 + i * 6) * S
            d.rounded_rectangle([bx, cy - bh / 2, bx + 3 * S, cy + bh / 2], radius=S, fill=_mix(BG, col, 0.75))
    if live:
        sx = (W - PAD - 10) * S
        d.rounded_rectangle([sx, cy - 5 * S, sx + 10 * S, cy + 5 * S], radius=2 * S, outline=DIM, width=S + 1)
    y = (PAD + head_h - 8) * S
    if not lines and state == "listening":
        d.text((PAD * S, y), "Listening\u2026", font=_font(size * S), fill=DIM)
    all_lines = _layout(text, inner, size) if text else []
    hidden_words = 0
    if skip:
        seen = 0
        for l in all_lines:
            if l:
                if seen < skip:
                    hidden_words += len(l[2])
                    seen += 1
    idx = hidden_words
    for l in lines:
        if not l:
            y += 10 * S
            continue
        indent, bullet, words = l
        x = (PAD + indent) * S
        if bullet:
            d.ellipse([(PAD + 4) * S, y + 10 * S, (PAD + 9) * S, y + 15 * S], fill=DIM)
        for i, (w, b, g) in enumerate(words):
            f = _font(size * S, b)
            if i and not g:
                x += _font(size * S).getlength(" ")
            p, dy = 1.0, 0
            if births is not None and now is not None:
                bt = births[idx] if idx < len(births) else now
                p = _ease((now - bt) / 0.22)
                dy = (1 - p) * 7 * S
            ink = (255, 253, 248) if b else INK
            d.text((x, y + dy), w, font=f, fill=_mix(BG, ink, p) if p < 1 else ink)
            x += f.getlength(w)
            idx += 1
        y += lh * S
    if hint:
        d.text((PAD * S, (h - PAD + 2) * S - 12 * S), hint, font=_font(13 * S), fill=DIM)
    return big.resize((W, h), Image.LANCZOS)


def ppm(img):
    return b"P6 %d %d 255\n" % img.size + img.tobytes()


def png_b64(img):
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return base64.b64encode(buf.getvalue()).decode()


class Card:
    """Thread-safe handle: card.listening(), card.live(txt), card.thinking(), card.stream(tok), card.done(), card.hide().
    The window animates itself: slides up and fades in, grows smoothly with the text, fades each new word in, pulses while
    listening/thinking, and slides away when done."""

    def __init__(self):
        self._text = ""
        self._state = "done"
        self._hint = ""
        self._hide_at = 0
        self._want = False                      # should the card be on screen?
        self._ok = False
        if sys.platform == "win32" and os.getenv("AURA_CARD", "1") == "1":
            threading.Thread(target=self._loop, daemon=True).start()

    # ---- API
    def _set(self, **kw):
        for k, v in kw.items():
            setattr(self, "_" + k, v)
        self._want = True

    def listening(self):
        self._set(text="", state="listening", hint="", hide_at=0)

    def live(self, text):
        self._set(text=text, state="listening", hint="", hide_at=0)

    def thinking(self, hint="Let me see."):
        self._set(state="thinking", hint=hint, hide_at=0)

    def stream(self, tok):
        self._set(text=self._text + tok, state="thinking", hint="", hide_at=0)

    def speaking(self):
        self._set(state="speaking", hide_at=0)

    def say(self, text, state="done", secs=None):
        self._set(text=text, state=state, hint="", hide_at=time.time() + (secs or self._life(text)))

    def done(self):
        self._set(state="done", hint="", hide_at=time.time() + self._life(self._text))

    def hide(self):
        self._hide_at = 0
        self._want = False

    def clear(self):
        self._text = ""

    @staticmethod
    def _life(text):
        return min(25, 5 + len(text or "") / 22.0)            # reading time

    # ---- Tk window (own thread, ~60 fps while moving, idle otherwise)
    def _loop(self):
        try:
            import tkinter as tk
        except Exception as e:
            print("card: tkinter missing:", repr(e)[:60])
            return
        try:
            root = tk.Tk()
            root.withdraw()
            top = tk.Toplevel(root)
            top.overrideredirect(True)
            top.attributes("-topmost", True)
            top.attributes("-transparentcolor", "#%02x%02x%02x" % KEY)
            lab = tk.Label(top, bd=0, highlightthickness=0, bg="#%02x%02x%02x" % KEY)
            lab.pack()
            top.withdraw()
            self._ok = True
            st = {"vis": 0.0, "h": 0.0, "shown": False, "births": [], "ntext": "", "t0": time.time(), "last": time.time(), "fmt": "ppm", "ph": None}

            def no_focus():                                 # never steal the keyboard from the app you are working in
                try:
                    import ctypes
                    hwnd = ctypes.windll.user32.GetParent(top.winfo_id()) or top.winfo_id()
                    s_ = ctypes.windll.user32.GetWindowLongW(hwnd, -20)
                    ctypes.windll.user32.SetWindowLongW(hwnd, -20, s_ | 0x08000000 | 0x80)
                except Exception:
                    pass

            def blit(img):
                if st["fmt"] == "ppm":
                    try:
                        st["ph"] = tk.PhotoImage(data=ppm(img))
                    except Exception:
                        st["fmt"] = "png"
                if st["fmt"] == "png":
                    st["ph"] = tk.PhotoImage(data=png_b64(img))
                lab.configure(image=st["ph"])

            def tick():
                delay = 90
                try:
                    now = time.time()
                    dt = min(0.05, now - st["last"])
                    st["last"] = now
                    if self._hide_at and now >= self._hide_at and self._state not in ("listening", "thinking", "speaking"):
                        self._hide_at = 0
                        self._want = False
                    target = 1.0 if self._want else 0.0
                    k = 1 - pow(0.0009, dt)                                     # frame-rate independent ease (~170 ms)
                    st["vis"] += (target - st["vis"]) * k
                    if abs(target - st["vis"]) < 0.004:
                        st["vis"] = target
                    if st["vis"] <= 0.0:
                        if st["shown"]:
                            top.withdraw()
                            st["shown"] = False
                            st["ph"] = None
                        root.after(60, tick)
                        return
                    text = self._text
                    if text != st["ntext"]:                                     # reset or grow the per-word birth times
                        if not text.startswith(st["ntext"][:20]) or len(text) < len(st["ntext"]):
                            st["births"] = []
                        st["ntext"] = text
                    nat = natural_height(text, self._hint, self._state)
                    if st["h"] <= 0:
                        st["h"] = nat
                    st["h"] += (nat - st["h"]) * (1 - pow(0.002, dt))
                    if abs(nat - st["h"]) < 0.6:
                        st["h"] = nat
                    img = render(text, self._state, self._hint, t=now - st["t0"], births=st["births"], now=now, h=round(st["h"]))
                    nwords = len(text.split())
                    while len(st["births"]) < nwords:
                        st["births"].append(now)
                    blit(img)
                    sw, sh = top.winfo_screenwidth(), top.winfo_screenheight()
                    e = _ease(st["vis"])
                    x = (sw - img.width) // 2
                    y = sh - img.height - 120 + int((1 - e) * 28)
                    top.geometry("%dx%d+%d+%d" % (img.width, img.height, x, y))
                    top.attributes("-alpha", max(0.02, 0.97 * e))
                    if not st["shown"]:
                        top.deiconify()
                        top.attributes("-topmost", True)
                        no_focus()
                        st["shown"] = True
                    animating = (self._state in ("listening", "thinking", "speaking") or st["vis"] not in (0.0, 1.0)
                                 or abs(nat - st["h"]) > 0.6 or any(now - b < 0.3 for b in st["births"][-12:]))
                    delay = 16 if animating else 120
                except Exception as e:
                    print("card:", repr(e)[:80])
                root.after(delay, tick)
            tick()
            root.mainloop()
        except Exception as e:
            print("card window failed:", repr(e)[:80])
