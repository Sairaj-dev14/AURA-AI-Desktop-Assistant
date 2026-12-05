"""doctor.py - checks your setup and benchmarks the brain.   python doctor.py"""
import importlib
import json
import os
import sys
import time

import requests

import aura_config as cfg

OK, BAD = "[ ok ]", "[FAIL]"


def check_imports():
    print("\nPackages")
    for mod, pip in (("requests", "requests"), ("numpy", "numpy"), ("sounddevice", "sounddevice"), ("vosk", "vosk"),
                     ("psutil", "psutil"), ("pyautogui", "pyautogui"), ("pyperclip", "pyperclip"), ("mss", "mss"),
                     ("PIL", "Pillow"), ("edge_tts", "edge-tts (natural voice)"), ("speech_recognition", "SpeechRecognition (Google speech)"), ("pystray", "pystray (tray icon)"), ("pygame", "pygame (voice playback)"), ("rapidocr_onnxruntime", "rapidocr-onnxruntime (fast screen reading)"), ("win32com.client", "pywin32"), ("faster_whisper", "faster-whisper (optional)"),
                     ("pywinauto", "pywinauto (optional)"), ("cv2", "opencv-python (gestures)"), ("mediapipe", "mediapipe==0.10.14 (gestures)")):
        try:
            importlib.import_module(mod)
            print(OK, pip)
        except Exception:
            print(BAD, pip, "->  pip install", pip.split(" ")[0])


def check_ollama():
    print("\nOllama")
    try:
        names = [m["name"] for m in requests.get(cfg.OLLAMA_HOST + "/api/tags", timeout=2).json().get("models", [])]
    except Exception:
        print(BAD, "not reachable at", cfg.OLLAMA_HOST, "- start Ollama (AURA also starts it for you)")
        return False
    print(OK, "running; models:", ", ".join(names) or "none")
    for m in (cfg.LLM_MODEL, cfg.VISION_MODEL):
        print(OK if any(n == m or n.split(":")[0] == m for n in names) else BAD, m, "" if m in names else "->  ollama pull " + m)
    for var, want in (("OLLAMA_FLASH_ATTENTION", "1"), ("OLLAMA_KV_CACHE_TYPE", "q8_0"), ("OLLAMA_KEEP_ALIVE", "-1")):
        v = os.environ.get(var)
        print(OK if v == want else "[tip ]", "%s=%s" % (var, v or "(unset)"), "" if v == want else "  <- set as a user environment variable, then restart Ollama")
    return True


def check_cloud():
    import aura_config as cfg
    import requests
    if not cfg.CLOUD_KEY:
        print("[--] Cloud brain: no GROQ_API_KEY in .env (optional, but makes answers much faster)")
        return
    try:
        r = requests.get(cfg.CLOUD_BASE + "/models", headers={"Authorization": "Bearer " + cfg.CLOUD_KEY}, timeout=5)
        print("[OK] Cloud brain reachable (%s)" % cfg.CLOUD_MODEL if r.status_code == 200 else "[!!] Cloud key rejected (HTTP %d) - make a new key" % r.status_code)
    except Exception as e:
        print("[!!] Cloud brain unreachable:", repr(e)[:120])


def benchmark():
    print("\nBenchmark (%s)" % cfg.LLM_MODEL)
    payload = {"model": cfg.LLM_MODEL, "stream": True, "keep_alive": -1,
               "messages": [{"role": "user", "content": "In two sentences, what is a transistor?"}],
               "options": {"num_ctx": cfg.NUM_CTX, "num_predict": 60, "temperature": 0.2}}
    for label in ("cold", "warm"):
        t0, first, stats = time.perf_counter(), None, {}
        try:
            with requests.post(cfg.OLLAMA_HOST + "/api/chat", json=payload, stream=True, timeout=(3, 180)) as r:
                for line in r.iter_lines():
                    if not line:
                        continue
                    d = json.loads(line)
                    if first is None and d.get("message", {}).get("content"):
                        first = time.perf_counter() - t0
                    if d.get("done"):
                        stats = d
        except Exception as e:
            print(BAD, "benchmark failed:", repr(e))
            return
        tps = stats.get("eval_count", 0) / max(stats.get("eval_duration", 1) / 1e9, 1e-6)
        print("  %s: first token %.2fs, %.1f tokens/s" % (label, first or 0, tps))
    if tps < 8 or (first or 0) > 1.5:
        print("  -> Slow for voice. Try:  set AURA_MODEL=qwen2.5:3b   (or 1.5b), and enable the Ollama env vars above.")
    else:
        print("  -> Fast enough for natural conversation.")


def check_audio():
    print("\nMicrophone / speech")
    try:
        import sounddevice as sd
        d = sd.query_devices(kind="input")
        print(OK, "default input:", d["name"])
    except Exception as e:
        print(BAD, "no input device:", repr(e))
    print(OK if cfg.VOSK_MODEL_PATH.exists() else "[tip ]", "Vosk model:", cfg.VOSK_MODEL_PATH,
          "" if cfg.VOSK_MODEL_PATH.exists() else "(downloads automatically on first run)")


def check_screen():
    print("\nScreen reading (OCR)")
    try:
        import aura_vision
        v = aura_vision.Vision(None, None)
        if not v.ocr_ok():
            print(BAD, "OCR engine missing ->  pip install rapidocr-onnxruntime")
            return
        for label in ("first run (loads models)", "second run"):
            t0 = time.perf_counter()
            lines = v.ocr_lines()
            print("  %s: %.2fs, %d text lines found" % (label, time.perf_counter() - t0, len(lines)))
        print(OK, "I can read your screen. Sample:", v.screen_text(160, lines).replace("\n", " | "))
    except Exception as e:
        print(BAD, "screen reading failed:", repr(e))


def check_voice():
    print("\nVoice / speech engines")
    if cfg.CLOUD_KEY:
        try:
            import aura_stt
            import math
            import struct
            g = aura_stt.GroqRefiner(cfg.STT_GROQ_MODEL)
            tone = b"".join(struct.pack("<h", int(8000 * math.sin(i / 9))) for i in range(24000))
            t0 = time.perf_counter()
            g.transcribe(tone)
            ok = g._fails == 0 and g.ready
            print(OK if ok else BAD, "Whisper large-v3 (Groq): %s, %.2fs" % ("reachable" if ok else "FAILED - check key/internet", time.perf_counter() - t0))
        except Exception as e:
            print(BAD, "Groq speech check failed:", repr(e)[:100])
    else:
        print("[--] Whisper large-v3 (best accuracy): add GROQ_API_KEY to .env")
    try:
        import aura_stt
        g = aura_stt.GoogleRefiner(cfg.STT_LANG)
        print(OK if g.ready else BAD, "Google speech recogniser", "" if g.ready else "->  pip install SpeechRecognition")
    except Exception as e:
        print(BAD, "speech check failed:", repr(e))
    try:
        import asyncio
        import edge_tts

        async def go():
            n = 0
            async for ch in edge_tts.Communicate("Hello, this is a test.", cfg.TTS_VOICE).stream():
                n += ch["type"] == "audio"
            return n
        print(OK if asyncio.run(go()) else BAD, "neural voice", cfg.TTS_VOICE, "(needs internet)")
    except Exception as e:
        print(BAD, "neural voice unavailable (offline or edge-tts missing):", repr(e))


if __name__ == "__main__":
    print("Python", sys.version.split()[0], "| AURA folder:", cfg.ROOT)
    check_imports()
    check_cloud()
    if check_ollama():
        benchmark()
    check_audio()
    check_voice()
    check_screen()
