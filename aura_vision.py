"""aura_vision.py - screen understanding and on-screen targeting.

Order of preference for 'click X' / 'type in X':
  1. Windows UI Automation (exact, no model call)
  2. the vision model, with correct coordinate scaling
"""
import contextlib
import difflib
import json
import re
import threading
import time

import aura_config as cfg

_OCR, _OCR_FAIL, _OCR_LOCK = None, False, threading.Lock()
_VISUAL = re.compile(r"\b(colou?rs?|pictures?|images?|photos?|look(?:s|ing)? like|charts?|graphs?|diagrams?|logos?|icons?|"
                     r"videos?|thumbnails?|memes?|drawings?|designs?|wallpaper|who is (?:this|that)|ui|layout)\b", re.I)
_GENERIC = re.compile(r"^(?:what(?:'s| is| am i)?\s*(?:is\s*)?(?:on|in)?\s*(?:my |the )?(?:screen|display|monitor)\??|"
                      r"what am i (?:looking at|seeing|doing|working on)|(?:look at|check|scan|read|describe)\s*(?:my |the )?(?:screen|display)|"
                      r"what(?:'s| is) this|read this|what do you see)\W*$", re.I)
_BROWSERS = ("chrome", "msedge", "firefox", "brave", "opera", "vivaldi")


def _ocr_engine():
    global _OCR, _OCR_FAIL
    with _OCR_LOCK:
        if _OCR is None and not _OCR_FAIL:
            try:
                from rapidocr_onnxruntime import RapidOCR
                try:
                    _OCR = RapidOCR(det_limit_side_len=960, det_limit_type="max", intra_op_num_threads=4, inter_op_num_threads=1)
                except TypeError:
                    _OCR = RapidOCR()
            except Exception as e:
                print("OCR unavailable (pip install rapidocr-onnxruntime):", repr(e))
                _OCR_FAIL = True
        return _OCR


def _norm(t):
    return re.sub(r"[^a-z0-9 ]", "", t.lower()).strip()


def _fit28(img, max_side):
    """Qwen2.5-VL works on 28-px patches. Sending a size that is a multiple of 28 means the model's
    coordinates are exactly in the pixels we sent, so we can scale them back reliably."""
    w, h = img.size
    s = min(1.0, max_side / max(w, h))
    nw, nh = max(28, round(w * s / 28) * 28), max(28, round(h * s / 28) * 28)
    from PIL import Image
    return img.resize((nw, nh), Image.BILINEAR)


def parse_point(text):
    """Accepts {"x":..,"y":..}, {"point_2d":[x,y]}, {"bbox_2d":[x1,y1,x2,y2]} or bare arrays."""
    mx, my = re.search(r'"x"\s*:\s*(\d+)', text), re.search(r'"y"\s*:\s*(\d+)', text)
    if mx and my:
        return int(mx.group(1)), int(my.group(1))
    m = re.search(r"\[\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*\]", text)
    if m:
        a, b, c, d = map(int, m.groups())
        return (a + c) // 2, (b + d) // 2
    m = re.search(r"\[\s*(\d+)\s*,\s*(\d+)\s*\]", text)
    if m:
        return int(m.group(1)), int(m.group(2))
    return None


class Vision:
    def __init__(self, brain, pg_getter):
        self.brain = brain
        self.pg_getter = pg_getter

    # ------------------------------------------------------------ describe
    def capture_b64(self, max_side=1008, quality=70):
        import aura_screen
        img = aura_screen.grab(max_side=max_side)
        return aura_screen.to_b64(img, quality)

    # ------------------------------------------------------------ fast path: on-device OCR
    def warm_ocr(self):
        if cfg.USE_OCR:
            threading.Thread(target=_ocr_engine, daemon=True).start()

    def ocr_ok(self):
        return cfg.USE_OCR and _ocr_engine() is not None

    @contextlib.contextmanager
    def _clear_own(self):
        """If AURA's own window is in front (typed command), minimise it so we read the app behind it, not AURA."""
        hidden = None
        try:
            import aura_winapi as winapi
            fg = winapi.foreground()
            if fg and fg[1].startswith(cfg.OWN_TITLE):
                winapi.show(fg[0], "min")
                time.sleep(0.4)
                hidden = fg[0]
        except Exception:
            pass
        try:
            yield
        finally:
            if hidden:
                try:
                    import aura_winapi as winapi
                    winapi.show(hidden, "restore")
                except Exception:
                    pass

    def snap(self):
        """Instant grab of the window you're looking at (called on key-down, before AURA's own card appears). Returns a handle for prefetch()."""
        import mss
        import numpy as np
        title, app = self._active()
        region = self._window_region()
        with mss.mss() as sct:
            mon = sct.monitors[1]
            box = ({"left": region[0], "top": region[1], "width": region[2], "height": region[3]} if region else mon)
            img = np.ascontiguousarray(np.array(sct.grab(box))[:, :, :3])
        return {"img": img, "box": box, "region": region, "title": title, "app": app, "t": time.time()}

    def prefetch(self, snap):
        """OCR the snapshot while you are still talking, so the answer starts the instant you let go."""
        def go():
            try:
                lines = self.ocr_lines(region=snap["region"], shot=(snap["img"], snap["box"]))
                snap["text"] = self.screen_text(6000, lines)
            except Exception as e:
                print("prefetch:", repr(e)[:80])
                snap["text"] = ""
            snap["done"] = True
        self._pf = snap
        threading.Thread(target=go, daemon=True).start()

    def prefetched(self, wait=4.0):
        s = getattr(self, "_pf", None)
        if not s or time.time() - s["t"] > 40:
            return None
        t0 = time.time()
        while not s.get("done") and time.time() - t0 < wait:
            time.sleep(0.03)
        return s if s.get("done") and len(s.get("text", "")) >= 25 else None

    def ocr_lines(self, max_side=1200, region=None, shot=None):
        """Text with positions (screen pixels) in reading order. region=(left, top, w, h) limits it to one window.
        ~0.3-1 s, no LLM. The taskbar band is ignored when reading the whole screen."""
        import mss
        import numpy as np
        eng = _ocr_engine()
        if eng is None:
            return []
        if shot is not None:
            img, box = shot
        else:
            with mss.mss() as sct:
                mon = sct.monitors[1]
                box = ({"left": region[0], "top": region[1], "width": region[2], "height": region[3]} if region else mon)
                grabbed = sct.grab(box)
            img = np.ascontiguousarray(np.array(grabbed)[:, :, :3])
        H, W = img.shape[:2]
        k = min(1.0, max_side / max(W, H))
        if k < 1.0:
            import cv2
            img = cv2.resize(img, (int(W * k), int(H * k)), interpolation=cv2.INTER_AREA)
        with _OCR_LOCK:
            res, _ = eng(img)
        out = []
        for box_pts, text, score in (res or []):
            if float(score) < 0.5 or not text.strip():
                continue
            xs, ys = [p[0] for p in box_pts], [p[1] for p in box_pts]
            x1, x2, y1, y2 = min(xs) / k, max(xs) / k, min(ys) / k, max(ys) / k
            if not region and (y1 + y2) / 2 > H - 64:             # Windows taskbar (its "Search" box must never be clicked)
                continue
            out.append({"text": text.strip(), "x": box["left"] + (x1 + x2) / 2, "y": box["top"] + (y1 + y2) / 2,
                        "top": y1, "left": x1})
        out.sort(key=lambda l: (round(l["top"] / 18), l["left"]))
        return out

    def _window_region(self):
        try:
            import aura_winapi as winapi
            fg = winapi.foreground()
            if fg and not fg[1].startswith(cfg.OWN_TITLE):
                return winapi.window_rect(fg[0])
        except Exception:
            pass
        return None

    def read_screen(self, question=""):
        """-> (text, title, app). Reads the whole screen, or just the front window for 'this page / window / article'."""
        with self._clear_own():
            region = self._window_region() if re.search(r"\b(page|window|article|document|tab|this|app|email|message)\b", question, re.I) \
                and not re.search(r"\b(screen|display|monitor)\b", question, re.I) else None
            lines = self.ocr_lines(region=region)
            title, app = self._active()
        return self.screen_text(1400, lines), title, app

    def screen_text(self, max_chars=1400, lines=None):
        lines = lines if lines is not None else self.ocr_lines()
        seen, keep = set(), []
        for l in lines:
            t = l["text"]
            if len(t) < 2 or t.lower() in seen:
                continue
            seen.add(t.lower())
            keep.append(t)
        return "\n".join(keep)[:max_chars]

    def ocr_find(self, target, lines=None):
        tgt = _norm(target)
        if not tgt:
            return None
        best, best_sc = None, 0.0
        for l in (lines if lines is not None else self.ocr_lines()):
            t = _norm(l["text"])
            if not t:
                continue
            if t == tgt:
                sc = 1.0
            elif tgt in t:
                sc = 0.6 + 0.35 * len(tgt) / len(t)
            elif t in tgt and len(t) >= 3:
                sc = 0.5 + 0.3 * len(t) / len(tgt)
            else:
                sc = 0.85 * difflib.SequenceMatcher(None, tgt, t).ratio()
            if sc > best_sc + 1e-6:
                best, best_sc = l, sc
        return best if best_sc >= 0.62 else None

    def ocr_click(self, target, hwnd=None, double=False):
        """Click on-screen text. Pass the target window so only that window is searched (never the taskbar)."""
        try:
            if not self.ocr_ok():
                return False
            region = None
            if hwnd:
                import aura_winapi as winapi
                region = winapi.window_rect(hwnd)
            hit = self.ocr_find(target, self.ocr_lines(region=region))
            if not hit:
                return False
            pg = self.pg_getter()
            pg.moveTo(int(hit["x"]), int(hit["y"]), duration=0.04)
            pg.doubleClick() if double else pg.click()
            return True
        except Exception as e:
            print("OCR CLICK ERROR:", repr(e))
            return False

    def read_aloud_text(self, question=""):
        """The readable body text of the screen/window, for 'read my screen'. '' if OCR is unavailable."""
        if not self.ocr_ok():
            return ""
        text, _, _ = self.read_screen(question)
        good = [l for l in text.split("\n") if len(l) >= 18 or l.endswith(".")]
        return " ".join(good or text.split("\n"))[:700]

    @staticmethod
    def _active():
        try:
            import aura_winapi as winapi
            fg = winapi.foreground()
            if fg:
                return fg[1], (fg[2] or "").lower().replace(".exe", "")
        except Exception:
            pass
        return "", ""

    @staticmethod
    def is_browser_active():
        return Vision._active()[1] in _BROWSERS

    def _gist(self, title, app, text):
        good = [l for l in text.split("\n") if len(l) >= 14][:4] or text.split("\n")[:3]
        gist = "You're in %s%s. " % (app.title() or "a window", (", on " + title[:60]) if title else "")
        return gist + ("I can read: " + "; ".join(good) + "." if good else "")

    def describe_stream(self, question, rich=False):
        """Text questions about the screen are answered from OCR (fast); only questions about pictures,
        colours or layout (or an unreadable screen) go to the slow vision model."""
        if not _VISUAL.search(question) and self.ocr_ok():
            try:
                pf = self.prefetched() if rich else None
                if pf:
                    text, title, app = pf["text"], pf["title"], pf["app"]
                elif rich:
                    with self._clear_own():
                        lines = self.ocr_lines(region=self._window_region())
                        title, app = self._active()
                    text = self.screen_text(6000, lines)
                else:
                    text, title, app = self.read_screen(question)
            except Exception as e:
                print("OCR ERROR:", repr(e))
                text, title, app = "", "", ""
            if len(text) >= 25:
                if _GENERIC.match(question.strip()):
                    return iter([("text", self._gist(title, app, text))])
                if rich:
                    system = ("You are AURA, a sharp assistant looking at the user's screen. You get the OCR text of the screen (noisy, reading order) "
                              "and the window title. Answer the user's question directly. Start with the answer or your pick in one plain sentence, "
                              "then at most 3 short bullets (- ) with **bold** key names or numbers. Homework or quiz: give the answer, then one line of why. "
                              "Choosing between options on the page: pick one and say why. No preamble, no 'based on the screen'.")
                    user = "Window: %s (%s)\nScreen text:\n%s\n\nQuestion: %s" % (title, app, text, question)
                    return self.brain.stream([{"role": "system", "content": system}, {"role": "user", "content": user}], num_predict=500,
                                             model=(cfg.CLOUD_MODEL if self.brain.cloud_on() else None))
                system = ("You are AURA's screen reader. You get the OCR text of the user's screen in reading order (it may be noisy) "
                          "and the active window. Answer the question briefly in one to three spoken sentences, plain text, "
                          "using only what is on screen.")
                user = "Active window: %s (%s)\nScreen text:\n%s\n\nQuestion: %s" % (title, app, text, question)
                return self.brain.stream([{"role": "system", "content": system}, {"role": "user", "content": user}], num_predict=200)
        pf = self.prefetched(0.1) if rich else None
        b64 = self.capture_b64()
        system = ("You are AURA's vision module. Answer using only what is visible in the screenshot. "
                  + ("Start with the answer or pick in one plain sentence, then at most 3 short bullets with **bold** key names." if rich
                     else "Be brief: one to three spoken sentences, no markdown, no lists."))
        msgs = [{"role": "system", "content": system},
                {"role": "user", "content": question, "images": [b64]}]
        return self.brain.stream(msgs, model=cfg.VISION_MODEL, num_predict=160, keep_alive="3m")

    # ------------------------------------------------------------ locate / click
    def locate(self, request):
        import aura_screen
        full = aura_screen.grab(max_side=4096)
        W, H = full.size
        small = _fit28(full, 1120)
        sw, sh = small.size
        prompt = ('Locate this on the screen: %s. Reply with JSON only: {"x": <int>, "y": <int>} giving the centre in this '
                  'image\'s pixels, or {"found": false}.' % request)
        msgs = [{"role": "user", "content": prompt, "images": [aura_screen.to_b64(small, 80)]}]
        text = "".join(c for k, c in (e[:2] for e in self.brain.stream(msgs, model=cfg.VISION_MODEL, num_predict=60,
                                                                       keep_alive="3m") if e[0] == "text"))
        if "false" in text.lower() and "x" not in text.lower():
            return None
        p = parse_point(text)
        if not p or not (0 <= p[0] < sw and 0 <= p[1] < sh):
            return None
        return round(p[0] * W / sw), round(p[1] * H / sh)

    def click_target(self, request):
        try:
            p = self.locate(request)
            if not p:
                return False
            pg = self.pg_getter()
            pg.moveTo(p[0], p[1], duration=0.05)
            pg.click()
            return True
        except Exception as e:
            print("VISION CLICK ERROR:", repr(e))
            return False

    # ------------------------------------------------------------ UI Automation
    def _uia_control(self, name, hwnd, control_types):
        if not hwnd:
            return None
        from pywinauto import Desktop
        win = Desktop(backend="uia").window(handle=hwnd)
        for ct in control_types:
            spec = win.child_window(title_re=r"(?i).*%s.*" % re.escape(name), control_type=ct, found_index=0)
            if spec.exists(timeout=0.6):
                return spec.wrapper_object()
        return None

    def uia_click(self, name, hwnd):
        try:
            c = self._uia_control(name, hwnd, ("Button", "Hyperlink", "MenuItem", "TabItem", "CheckBox", "ListItem"))
            if not c:
                return False
            try:
                c.invoke()
            except Exception:
                c.click_input()
            return True
        except Exception:
            return False

    def uia_focus(self, name, hwnd):
        try:
            c = self._uia_control(name, hwnd, ("Edit", "ComboBox", "Document"))
            if not c:
                return False
            c.click_input()
            return True
        except Exception:
            return False
