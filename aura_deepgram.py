"""aura_deepgram.py - real-time speech recognition with Deepgram Nova-3 over a WebSocket.

Streams mic audio while you talk, gets words back as you speak (interim) and the final sentence ~250 ms after you stop (speech_final),
so AURA can react almost instantly. Reconnects by itself; if the internet or the key fails, `connected` is False and the caller
(VoiceListener) falls back to the offline Vosk recogniser with no interruption.
"""
import json
import os
import threading
import time
from urllib.parse import quote

import aura_config as cfg
from aura_ws import WSClient, WSError

KEY = os.getenv("DEEPGRAM_API_KEY", "")
MODEL = os.getenv("DEEPGRAM_MODEL", "nova-3")
LANG = os.getenv("DEEPGRAM_LANG", "en-IN")
ENDPOINT_MS = os.getenv("DEEPGRAM_ENDPOINT_MS", "300")
HOST = os.getenv("DEEPGRAM_HOST", "wss://api.deepgram.com")      # tests point this at a local fake server


def available():
    return bool(KEY)


class DeepgramStream:
    def __init__(self, on_interim, on_final, on_note=None, rate=16000, keyterms=("Aura", "Sairaj")):
        self.on_interim, self.on_final = on_interim, on_final
        self.on_note = on_note or (lambda s: None)
        self.rate, self.keyterms = rate, keyterms
        self.ws = None
        self.connected = False
        self._run = False
        self._parts = []
        self._last_send = 0.0
        self.fails = 0
        self.lang = LANG
        self.keyterms_on = True
        self.lang_changed = False

    def url(self):
        q = ["model=%s" % MODEL, "language=%s" % self.lang, "encoding=linear16", "sample_rate=%d" % self.rate, "channels=1",
             "interim_results=true", "endpointing=%s" % ENDPOINT_MS, "utterance_end_ms=1000", "smart_format=true", "punctuate=true", "vad_events=true"]
        if MODEL.startswith("nova-3") and self.keyterms_on and self.lang.startswith(("en", "multi")):
            q += ["keyterm=" + quote(k) for k in self.keyterms if k]
        return HOST + "/v1/listen?" + "&".join(q)

    def set_lang(self, code):
        """Switch recognition language on the fly (Hindi / English / multilingual): reconnect with the new language."""
        if code and code != self.lang:
            self.lang, self.keyterms_on, self.fails = code, True, 0
            self.on_note("(listening in: %s)" % code)
            try:
                if self.ws:
                    self.ws.close()
            except Exception:
                pass

    def start(self):
        self._run = True
        threading.Thread(target=self._loop, daemon=True).start()
        threading.Thread(target=self._keepalive, daemon=True).start()

    def stop(self):
        self._run = False
        self.connected = False
        if self.ws:
            try:
                self.ws.send_text(json.dumps({"type": "CloseStream"}))
            except Exception:
                pass
            self.ws.close()

    def feed(self, pcm):
        """Send a block of 16-bit mono audio. Returns False if not connected (caller should use the offline recogniser)."""
        ws = self.ws
        if not (self.connected and ws):
            return False
        try:
            ws.send_binary(pcm)
            self._last_send = time.time()
            return True
        except Exception:
            self.connected = False
            return False

    def flush(self):
        """Ask Deepgram to finish the current sentence now."""
        try:
            if self.connected and self.ws:
                self.ws.send_text(json.dumps({"type": "Finalize"}))
        except Exception:
            pass

    def _keepalive(self):
        while self._run:
            time.sleep(3.0)
            if self.connected and self.ws and time.time() - self._last_send > 3.0:
                try:
                    self.ws.send_text(json.dumps({"type": "KeepAlive"}))
                    self._last_send = time.time()
                except Exception:
                    self.connected = False

    def _loop(self):
        backoff = 1.0
        while self._run:
            try:
                self.ws = WSClient(self.url(), headers={"Authorization": "Token " + KEY}, timeout=6.0)
                self.connected, self.fails, backoff = True, 0, 1.0
                self.on_note("(Deepgram speech engine connected)")
                self._receive()
            except WSError as e:
                self.fails += 1
                msg = str(e)
                if "400" in msg:
                    if self.keyterms_on and self.lang.startswith(("en", "multi")):
                        self.keyterms_on = False                       # keyterms not offered for this language: retry without
                    elif self.lang not in ("en", "multi"):
                        self.lang = "multi" if self.lang != "multi" else "en"
                    elif self.lang != "en":
                        self.lang = "en"                               # this model/region combo not offered: plain English
                if "401" in msg or "403" in msg:
                    self.on_note("(Deepgram key rejected - using the offline recogniser; check DEEPGRAM_API_KEY)")
                    self.connected = False
                    return
            except Exception:
                self.fails += 1
            self.connected = False
            if self._run:
                time.sleep(min(backoff, 8.0))
                backoff *= 1.7

    def _receive(self):
        while self._run and self.ws and not self.ws.closed:
            got = self.ws.recv(timeout=1.0)
            if got is None:
                continue
            op, data = got
            if op != 1:
                continue
            try:
                m = json.loads(data.decode("utf-8"))
            except Exception:
                continue
            t = m.get("type")
            if t == "Results":
                alts = (m.get("channel") or {}).get("alternatives") or [{}]
                text = (alts[0].get("transcript") or "").strip()
                if m.get("is_final"):
                    if text:
                        self._parts.append(text)
                    if m.get("speech_final"):
                        self._emit()
                elif text:
                    self.on_interim(" ".join(self._parts + [text]))
            elif t == "UtteranceEnd":
                self._emit()

    def _emit(self):
        text = " ".join(self._parts).strip()
        self._parts = []
        if text:
            self.on_final(text)
