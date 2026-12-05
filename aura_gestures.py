"""aura_gestures.py v2 - hand-gesture control of Windows through the webcam ("Vision mode").

Use ONE hand, palm toward the camera (the picture is mirrored: move your hand right, the cursor goes right).

  index finger up ............... move the cursor
  thumb + index pinch (quick) ... left click (two quick pinches = double click)
  thumb + index pinch (hold) .... drag & drop (hold ~0.35 s, move, release)
  thumb + middle pinch .......... right click
  index + middle up, move ....... scroll (hand up / down)
  open palm, quick flick ........ left / right = previous / next virtual desktop, up = Task View, down = Show desktop
  three fingers held 0.5 s ...... Alt+Tab
  thumbs-up held 0.6 s .......... maximize window        thumbs-down held 0.6 s ... minimize window
  rock sign (index + pinky) ..... play / pause media     shaka (thumb + pinky) ..... mute
  "L" shape (thumb + index out),
        move hand up / down ..... volume up / down
  fist held 1.2 s ............... pause / resume gestures

Improvements over v1: a camera reader thread (always the newest frame = lower lag), One-Euro cursor smoothing
(steady when slow, instant when fast), automatic camera / backend fallback, hand-size awareness (ignored when the
hand is too far), extra gestures, and an on-screen HUD in the preview window.
"""
import ctypes
import math
import os
import threading
import time
from collections import deque

IS_WIN = os.name == "nt"
SCROLL_GAIN = float(os.getenv("AURA_GESTURE_SCROLL", "7000"))       # bigger = faster scrolling
PINCH_ON, PINCH_OFF = 0.27, 0.40
DRAG_HOLD = 0.35
SWIPE_DIST = 0.30
MIN_HAND = 0.05                                                      # palm size (fraction of frame) below which the hand is "too far"


def _dist(a, b):
    return math.hypot(a.x - b.x, a.y - b.y)


class OneEuro:
    """One-Euro filter: low jitter at low speed, low lag at high speed."""

    def __init__(self, mincutoff=1.6, beta=0.022, dcutoff=1.0):
        self.mincutoff, self.beta, self.dcutoff = mincutoff, beta, dcutoff
        self.x = self.dx = self.t = None

    @staticmethod
    def _alpha(cutoff, dt):
        tau = 1.0 / (2 * math.pi * cutoff)
        return 1.0 / (1.0 + tau / dt)

    def reset(self):
        self.x = self.dx = self.t = None

    def __call__(self, x, t):
        if self.x is None:
            self.x, self.dx, self.t = x, 0.0, t
            return x
        dt = max(t - self.t, 1e-3)
        dx = (x - self.x) / dt
        a_d = self._alpha(self.dcutoff, dt)
        self.dx = a_d * dx + (1 - a_d) * self.dx
        cutoff = self.mincutoff + self.beta * abs(self.dx)
        a = self._alpha(cutoff, dt)
        self.x = a * x + (1 - a) * self.x
        self.t = t
        return self.x


class GestureController:
    def __init__(self, camera_index=0, preview=False, margin=None, on_event=None, width=640, height=480):
        self.camera_index = camera_index
        self.preview = preview
        self.margin = float(os.getenv("AURA_GESTURE_MARGIN", "0.16")) if margin is None else margin
        self.on_event = on_event or (lambda s: None)
        self.width, self.height = width, height
        self.paused = False
        self._running = False
        self._thread = None
        self._frame, self._frame_id = None, 0
        self._flock = threading.Lock()
        self._reset_state()

    # ---------------------------------------------------------------- control
    def start(self):
        if self._running:
            return
        self._running = True
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def stop(self):
        self._running = False
        if self._thread:
            self._thread.join(timeout=3)
            self._thread = None

    @property
    def running(self):
        return self._running

    def _emit(self, msg):
        try:
            self.on_event(msg)
        except Exception:
            pass

    def _reset_state(self):
        self._fx, self._fy = OneEuro(), OneEuro()
        self._pos = None
        self._pos_hist = deque(maxlen=14)
        self._pinching = self._dragging = False
        self._pinch_t = 0.0
        self._rc_cool = 0.0
        self._scroll_y = None
        self._vol_y = None
        self._sw = deque()
        self._sw_cool = 0.0
        self._hold_t, self._hold_fired, self._cool = {}, set(), {}
        self._label, self._fps = "", 0.0

    # ---------------------------------------------------------------- helpers
    def _held(self, key, active, now, secs):
        """True exactly once after `active` has stayed true for `secs`."""
        if not active:
            self._hold_t.pop(key, None)
            self._hold_fired.discard(key)
            return False
        t0 = self._hold_t.setdefault(key, now)
        if now - t0 >= secs and key not in self._hold_fired:
            self._hold_fired.add(key)
            return True
        return False

    def _ready(self, key, now, cooldown):
        if now < self._cool.get(key, 0):
            return False
        self._cool[key] = now + cooldown
        return True

    @staticmethod
    def _fingers(lm):
        """[index, middle, ring, pinky] extended? (rotation independent)"""
        return [_dist(lm[tip], lm[0]) > _dist(lm[pip], lm[0]) * 1.05 for tip, pip in ((8, 6), (12, 10), (16, 14), (20, 18))]

    def _to_screen(self, x, y):
        m = self.margin
        nx = min(max((x - m) / (1 - 2 * m), 0.0), 1.0)
        ny = min(max((y - m) / (1 - 2 * m), 0.0), 1.0)
        return nx * (self.sw - 1), ny * (self.sh - 1)

    def _set_cursor(self, x, y):
        if IS_WIN:
            ctypes.windll.user32.SetCursorPos(int(x), int(y))
        else:
            self._pg.moveTo(int(x), int(y), _pause=False)

    def _move(self, x, y, now):
        tx, ty = self._to_screen(x, y)
        nx, ny = self._fx(tx, now), self._fy(ty, now)
        self._pos = (nx, ny)
        self._pos_hist.append((now, nx, ny))
        self._set_cursor(nx, ny)

    def _release(self):
        if self._dragging:
            try:
                self._pg.mouseUp()
            except Exception:
                pass
        self._pinching = self._dragging = False
        self._scroll_y = self._vol_y = None
        self._sw.clear()
        self._fx.reset()
        self._fy.reset()

    # ---------------------------------------------------------------- per-frame logic
    def _handle(self, lm, now):
        pg = self._pg
        idx, mid, ring, pinky = self._fingers(lm)
        n = idx + mid + ring + pinky
        size = _dist(lm[0], lm[9]) or 1e-6
        if size < MIN_HAND:
            self._label = "move closer"
            self._release()
            return
        pi = _dist(lm[4], lm[8]) / size
        pm = _dist(lm[4], lm[12]) / size
        thumb_out = _dist(lm[4], lm[17]) > _dist(lm[3], lm[17]) * 1.12 and _dist(lm[4], lm[5]) / size > 0.55
        thumbs_up = n == 0 and lm[4].y < lm[3].y < lm[2].y and lm[4].y < lm[5].y - 0.4 * size
        thumbs_down = n == 0 and lm[4].y > lm[3].y > lm[2].y and lm[4].y > lm[5].y + 0.4 * size
        fist = n == 0 and not thumbs_up and not thumbs_down and pi > 0.4 and not thumb_out
        rock = idx and pinky and not mid and not ring
        shaka = pinky and thumb_out and not idx and not mid and not ring
        l_shape = idx and thumb_out and not mid and not ring and not pinky and _dist(lm[4], lm[5]) / size > 0.95

        if self._held("fist", fist, now, 1.2):
            self.paused = not self.paused
            self._release()
            self._label = "PAUSED" if self.paused else "ACTIVE"
            self._emit("Gestures paused" if self.paused else "Gestures resumed")
            return
        if self.paused:
            self._label = "PAUSED (hold a fist to resume)"
            return

        # ---- left pinch: click / drag
        pinching = pi < (PINCH_OFF if self._pinching else PINCH_ON) and not l_shape
        if pinching:
            if not self._pinching:
                self._pinching, self._pinch_t, self._dragging = True, now, False
                for t, hx, hy in self._pos_hist:                 # undo the drift caused by the finger closing onto the thumb
                    if now - t <= 0.25:
                        self._set_cursor(hx, hy)
                        self._pos = (hx, hy)
                        break
            elif not self._dragging and now - self._pinch_t > DRAG_HOLD:
                self._dragging = True
                pg.mouseDown()
                self._label = "DRAG"
            if self._dragging:
                self._move((lm[4].x + lm[8].x) / 2, (lm[4].y + lm[8].y) / 2, now)
            return
        if self._pinching:
            self._pinching = False
            if self._dragging:
                self._dragging = False
                pg.mouseUp()
                self._label = "DROP"
            else:
                pg.click()
                self._label = "CLICK"
            return

        # ---- right click
        if pm < PINCH_ON and pi > PINCH_OFF and now > self._rc_cool:
            self._rc_cool = now + 0.7
            pg.rightClick()
            self._label = "RIGHT CLICK"
            return

        # ---- volume (L shape, move up / down)
        if self._held("l", l_shape, now, 0.35) or (l_shape and "l" in self._hold_fired):
            y = lm[8].y
            if self._vol_y is not None and abs(self._vol_y - y) > 0.035:
                pg.press("volumeup" if y < self._vol_y else "volumedown")
                self._vol_y = y
            elif self._vol_y is None:
                self._vol_y = y
            self._label = "VOLUME"
            return
        self._vol_y = None

        # ---- move / scroll
        if n == 1 and idx and not thumb_out:
            self._scroll_y = None
            self._move(lm[8].x, lm[8].y, now)
            self._label = "MOVE"
        elif n == 2 and idx and mid:
            y = (lm[8].y + lm[12].y) / 2
            if self._scroll_y is not None:
                dy = self._scroll_y - y
                if abs(dy) > 0.005:
                    pg.scroll(int(dy * SCROLL_GAIN))
            self._scroll_y = y
            self._label = "SCROLL"
        else:
            self._scroll_y = None
            if not (n == 1 and idx):
                self._fx.reset()
                self._fy.reset()

        # ---- palm swipes
        if n == 4:
            self._label = "PALM"
            self._sw.append((now, lm[9].x, lm[9].y))
            while self._sw and now - self._sw[0][0] > 0.3:
                self._sw.popleft()
            if len(self._sw) >= 4 and now > self._sw_cool:
                dx = self._sw[-1][1] - self._sw[0][1]
                dy = self._sw[-1][2] - self._sw[0][2]
                act = None
                if abs(dx) > SWIPE_DIST and abs(dx) > 1.8 * abs(dy):
                    act = ("right", ("ctrl", "win", "right")) if dx > 0 else ("left", ("ctrl", "win", "left"))
                elif abs(dy) > SWIPE_DIST and abs(dy) > 1.8 * abs(dx):
                    act = ("down", ("win", "d")) if dy > 0 else ("up", ("win", "tab"))
                if act:
                    pg.hotkey(*act[1])
                    self._sw.clear()
                    self._sw_cool = now + 1.0
                    self._label = "SWIPE " + act[0].upper()
                    self._emit("Swipe " + act[0])
        else:
            self._sw.clear()

        # ---- held poses
        if self._held("three", n == 3 and idx and mid and ring, now, 0.5):
            pg.hotkey("alt", "tab")
            self._label = "ALT+TAB"
        if self._held("thumb", thumbs_up, now, 0.6):
            pg.hotkey("win", "up")
            self._label = "MAXIMIZE"
        if self._held("thumbd", thumbs_down, now, 0.6):
            pg.hotkey("win", "down")
            self._label = "MINIMIZE"
        if self._held("rock", rock, now, 0.5):
            pg.press("playpause")
            self._label = "PLAY / PAUSE"
            self._emit("Play / pause")
        if self._held("shaka", shaka, now, 0.5):
            pg.press("volumemute")
            self._label = "MUTE"
            self._emit("Mute toggled")

    # ---------------------------------------------------------------- camera
    def _open_camera(self, cv2):
        backends = [cv2.CAP_DSHOW, cv2.CAP_MSMF, cv2.CAP_ANY] if IS_WIN else [cv2.CAP_ANY]
        for idx in dict.fromkeys([self.camera_index, 0, 1, 2]):
            for be in backends:
                cap = cv2.VideoCapture(idx, be)
                if not cap.isOpened():
                    cap.release()
                    continue
                cap.set(cv2.CAP_PROP_FRAME_WIDTH, self.width)
                cap.set(cv2.CAP_PROP_FRAME_HEIGHT, self.height)
                cap.set(cv2.CAP_PROP_FPS, 30)
                cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
                if be == getattr(cv2, "CAP_DSHOW", -1):
                    cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"MJPG"))
                for _ in range(8):                                  # some cameras need a few frames to wake up
                    ok, frame = cap.read()
                    if ok and frame is not None:
                        return cap
                    time.sleep(0.05)
                cap.release()
        return None

    def _grab_loop(self, cap):
        """Keeps only the newest frame so processing never works on stale video."""
        while self._running:
            ok, frame = cap.read()
            if not ok:
                time.sleep(0.01)
                continue
            with self._flock:
                self._frame, self._frame_id = frame, self._frame_id + 1

    # ---------------------------------------------------------------- main loop
    def _loop(self):
        try:
            import cv2
            import mediapipe as mp
            import pyautogui
        except ImportError as e:
            self._emit("Gesture dependencies missing: %s" % e)
            self._running = False
            return

        pyautogui.FAILSAFE = False
        pyautogui.PAUSE = 0
        self._pg = pyautogui
        self.sw, self.sh = pyautogui.size()
        self._reset_state()

        cap = self._open_camera(cv2)
        if cap is None:
            self._emit("Could not open camera %s (is another app using it, or is camera access off in Windows privacy settings?)" % self.camera_index)
            self._running = False
            return

        hands = mp.solutions.hands.Hands(max_num_hands=1, model_complexity=0,
                                         min_detection_confidence=0.6, min_tracking_confidence=0.6)
        drawer = mp.solutions.drawing_utils
        threading.Thread(target=self._grab_loop, args=(cap,), daemon=True).start()
        self._emit("Gestures on")
        last_id, t_prev = 0, time.time()
        try:
            while self._running:
                with self._flock:
                    frame, fid = self._frame, self._frame_id
                if frame is None or fid == last_id:
                    time.sleep(0.004)
                    continue
                last_id = fid
                frame = cv2.flip(frame, 1)
                rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
                rgb.flags.writeable = False
                res = hands.process(rgb)
                now = time.time()
                self._fps = 0.9 * self._fps + 0.1 * (1.0 / max(now - t_prev, 1e-3))
                t_prev = now
                if res.multi_hand_landmarks:
                    hl = res.multi_hand_landmarks[0]
                    try:
                        self._handle(hl.landmark, now)
                    except Exception as e:                      # never let one bad frame kill the thread
                        self._emit("gesture error: %s" % e)
                    if self.preview:
                        drawer.draw_landmarks(frame, hl, mp.solutions.hands.HAND_CONNECTIONS)
                else:
                    self._release()
                    self._label = "no hand"
                if self.preview:
                    self._draw_hud(cv2, frame)
                    cv2.imshow("AURA vision mode  (q = close)", frame)
                    if cv2.waitKey(1) & 0xFF == ord("q"):
                        self._running = False
        finally:
            self._running = False
            self._release()
            hands.close()
            cap.release()
            if self.preview:
                cv2.destroyAllWindows()
            self._emit("Gestures off")

    def _draw_hud(self, cv2, frame):
        h, w = frame.shape[:2]
        m = self.margin
        cv2.rectangle(frame, (int(m * w), int(m * h)), (int((1 - m) * w), int((1 - m) * h)), (0, 255, 200), 1)
        cv2.rectangle(frame, (0, 0), (w, 44), (0, 0, 0), -1)
        cv2.putText(frame, self._label or "-", (10, 30), cv2.FONT_HERSHEY_SIMPLEX, 0.9, (0, 255, 200), 2)
        cv2.putText(frame, "%d fps" % self._fps, (w - 90, 28), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (180, 180, 180), 1)
        for i, line in enumerate(("index: move   pinch: click   2 fingers: scroll", "fist 1s: pause   L-shape: volume   rock: play/pause")):
            cv2.putText(frame, line, (10, h - 30 + i * 18), cv2.FONT_HERSHEY_SIMPLEX, 0.45, (200, 200, 200), 1)


if __name__ == "__main__":
    g = GestureController(preview=True, on_event=print)
    g.start()
    try:
        while g.running:
            time.sleep(0.2)
    except KeyboardInterrupt:
        g.stop()
