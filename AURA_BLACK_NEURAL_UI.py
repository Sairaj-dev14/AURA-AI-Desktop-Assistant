import os
import re
import sys
import platform
import time
import threading
import tempfile
import wave
import webbrowser
import subprocess
import datetime
import json
import math
import base64
import io
import ctypes
from PIL import Image
import pyautogui
import pyperclip
from difflib import SequenceMatcher
from collections import deque
from pathlib import Path
from urllib.parse import quote_plus

import numpy as np

import tkinter as tk
from tkinter import scrolledtext

import sounddevice as sd
import speech_recognition as sr
import pyttsx3

from openai import OpenAI

from computer_tools import (
    battery_status, system_status, open_target, open_folder, search_web, draft_email, create_file,
    close_current_window, browser_control, scroll_screen, open_system_location
)


# =========================================================
# AURA CONFIG
# =========================================================

APP_NAME = "AURA"
VERSION = "AURA 3.0 - Black Neural UI"

# Fixed local locations for deterministic Windows navigation.
PROJECT_DIR = Path(r"C:\Users\sairaj\OneDrive\Documents\AURA-AI")


MICROPHONE = 1
SAMPLE_RATE = 16000
CHANNELS = 1

# Adaptive voice timing
# AURA does NOT use a fixed recording length. It waits for speech, follows
# the speaker while they talk, and stops after natural silence.
WAKE_MAX_SECONDS = 2.5
COMMAND_MAX_SECONDS = 8.0
WAIT_FOR_SPEECH_SECONDS = 1.25
WAKE_WAIT_FOR_SPEECH_SECONDS = 0.75
SILENCE_SECONDS = 0.50
PRE_ROLL_SECONDS = 0.35
MIN_SPEECH_SECONDS = 0.25
CHUNK_SECONDS = 0.05


WAKE_WORDS = [
    "aura",
    "hey aura",
    "okay aura",
    "ok aura"
]

# =========================================================
# MULTILINGUAL MODE
# =========================================================
# Google Speech Recognition accepts locale codes. We use the three
# languages most useful for this setup first; more can be added without
# changing the rest of AURA. English stays the fast/default path.
LANGUAGE_CODES = {
    "English": "en-IN",
    "Hindi": "hi-IN",
    "Marathi": "mr-IN",
}
LANGUAGE_LABELS = {v: k for k, v in LANGUAGE_CODES.items()}
CURRENT_LANGUAGE = "auto"

# Small language fingerprints used after transcription. This is intentionally
# conservative: Qwen is still told to answer in the detected language.
LANGUAGE_HINTS = {
    "Hindi": {"है", "हूँ", "हैं", "क्या", "कैसे", "मुझे", "आप", "और", "यह", "वह", "क्यों", "नहीं", "करना", "चाहिए"},
    "Marathi": {"आहे", "आहेत", "काय", "कसे", "मला", "तुम्ही", "आणि", "हे", "ते", "का", "नाही", "करायचे", "पाहिजे", "सांग"},
    "English": {"the", "is", "are", "what", "how", "why", "please", "can", "you", "tell", "open", "close"},
}


# =========================================================
# LOCAL AI BRAIN — OLLAMA
# =========================================================
# AURA uses the Qwen model already installed on this PC.
# No API key and no daily cloud request limit are required.

OLLAMA_BASE_URL = "http://127.0.0.1:11434/v1"
AI_MODEL = "qwen2.5:7b"
VISION_MODEL = "qwen2.5vl:3b"  # Used only when AURA is explicitly asked to look at the screen.

client = OpenAI(
    base_url=OLLAMA_BASE_URL,
    api_key="ollama"
)
vision = client


# Quick local-model check. This does not make a cloud request.
try:
    import urllib.request
    with urllib.request.urlopen("http://127.0.0.1:11434/api/tags", timeout=2) as _r:
        print("🧠 Ollama detected. AURA brain:", AI_MODEL)
        print("🖥️ AURA", VERSION)
except Exception:
    print("⚠️ Ollama is not reachable right now. Start it with: ollama serve")


# =========================================================
# GLOBAL STATE
# =========================================================

running = True
waiting_for_command = False
last_user_command = ""

# AURA 2.0 short-term context. This is deliberately small and local.
context = {
    "last_intent": None,
    "last_target": None,
    "last_url": None,
    "last_search_query": None,
    "last_action": None,
}

input_history = []
history_index = -1


recognizer = sr.Recognizer()
recognizer.energy_threshold = 300
recognizer.dynamic_energy_threshold = True
recognizer.pause_threshold = 0.65
recognizer.non_speaking_duration = 0.35
recognizer.phrase_threshold = 0.2


# =========================================================
# GUI — AURA BLACK OPS WORKSPACE
# =========================================================

root = tk.Tk()
root.title("AURA | Neural Workspace")
root.geometry("1280x820")
root.minsize(960, 660)
root.configure(bg="#000000")
root.protocol("WM_DELETE_WINDOW", lambda: shutdown())

# True-black sci-fi palette
BG = "#000000"
PANEL = "#080808"
SIDEBAR = "#050505"
ACCENT = "#9B5CFF"
ACCENT_HOVER = "#B27BFF"
WHITE = "#F5F2FF"
GREY = "#77717F"
GREEN = "#47F5B2"
RED = "#FF456A"
BORDER = "#202026"
SOFT_ACCENT = "#170D24"

root.grid_rowconfigure(0, weight=1)
root.grid_columnconfigure(1, weight=1)

# Sidebar
sidebar = tk.Frame(root, bg=SIDEBAR, width=226, highlightbackground="#17131C", highlightthickness=1)
sidebar.grid(row=0, column=0, sticky="nsew")
sidebar.grid_propagate(False)

brand_row = tk.Frame(sidebar, bg=SIDEBAR)
brand_row.pack(fill="x", padx=20, pady=(24, 4))
brand_icon = tk.Canvas(brand_row, width=34, height=34, bg=SIDEBAR, highlightthickness=0)
brand_icon.pack(side="left")
brand_icon.create_oval(4, 4, 30, 30, outline=ACCENT, width=2)
brand_icon.create_oval(10, 10, 24, 24, fill=ACCENT, outline="")
brand_icon.create_oval(14, 14, 20, 20, fill="#FFFFFF", outline="")
tk.Label(brand_row, text="AURA", font=("Segoe UI", 21, "bold"), fg=WHITE, bg=SIDEBAR).pack(side="left", padx=(9, 0))
tk.Label(sidebar, text="NEURAL DESKTOP INTELLIGENCE", font=("Segoe UI", 7, "bold"), fg=GREY, bg=SIDEBAR).pack(anchor="w", padx=22, pady=(7, 22))


def sidebar_button(label, command=None, active=False):
    return tk.Button(
        sidebar, text=label, command=command or (lambda: None), anchor="w",
        padx=15, pady=11, font=("Segoe UI", 10, "bold" if active else "normal"),
        bg=SOFT_ACCENT if active else SIDEBAR, fg=ACCENT if active else "#B6AFBF",
        activebackground=SOFT_ACCENT, activeforeground=WHITE,
        relief="flat", bd=0, cursor="hand2", highlightthickness=0
    )


def new_chat():
    chat.delete("1.0", tk.END)
    add_message("AURA", "Fresh session initialized. What are we building today?", "aura")
    input_box.focus_set()

new_chat_button = tk.Button(
    sidebar, text="＋   New session", command=new_chat, font=("Segoe UI", 10, "bold"),
    bg=ACCENT, fg="#FFFFFF", activebackground=ACCENT_HOVER, activeforeground="#FFFFFF",
    relief="flat", bd=0, cursor="hand2", pady=12
)
new_chat_button.pack(fill="x", padx=15, pady=(0, 20))
sidebar_button("◈   Workspace", active=True).pack(fill="x", padx=11, pady=2)
sidebar_button("⌕   Search", command=lambda: quick_prompt("Search the web for ")).pack(fill="x", padx=11, pady=2)
sidebar_button("✧   Discover", command=lambda: quick_prompt("Give me some useful things you can help with")).pack(fill="x", padx=11, pady=2)
sidebar_button("▤   Library", command=lambda: add_message("SYSTEM", "Library panel is a UI placeholder for a future feature.", "system")).pack(fill="x", padx=11, pady=2)

tk.Frame(sidebar, bg=BORDER, height=1).pack(fill="x", padx=18, pady=22)
tk.Label(sidebar, text="RECENT SESSIONS", font=("Segoe UI", 8, "bold"), fg=GREY, bg=SIDEBAR).pack(anchor="w", padx=21, pady=(0, 10))
recent_item = tk.Label(sidebar, text="●   AURA assistant", font=("Segoe UI", 9), fg="#C3BBCD", bg="#100C14", anchor="w", padx=10, pady=10)
recent_item.pack(fill="x", padx=12)

sidebar_footer = tk.Frame(sidebar, bg=SIDEBAR)
sidebar_footer.pack(side="bottom", fill="x", padx=18, pady=18)
tk.Frame(sidebar_footer, bg=BORDER, height=1).pack(fill="x", pady=(0, 12))
tk.Label(sidebar_footer, text="●  LOCAL CORE  /  OLLAMA", font=("Segoe UI", 8, "bold"), fg=GREEN, bg=SIDEBAR).pack(anchor="w")
tk.Label(sidebar_footer, text="Private. Local. Yours.", font=("Segoe UI", 8), fg=GREY, bg=SIDEBAR).pack(anchor="w", pady=(5, 0))

# Main workspace
main_area = tk.Frame(root, bg=BG)
main_area.grid(row=0, column=1, sticky="nsew")
main_area.grid_rowconfigure(2, weight=1)
main_area.grid_columnconfigure(0, weight=1)

header = tk.Frame(main_area, bg=BG, height=70)
header.grid(row=0, column=0, sticky="ew", padx=28, pady=(14, 0))
header.grid_propagate(False)
header_left = tk.Frame(header, bg=BG)
header_left.pack(side="left", fill="y")
tk.Label(header_left, text="NEURAL WORKSPACE", font=("Segoe UI", 9, "bold"), fg=WHITE, bg=BG).pack(anchor="w", pady=(13, 1))
tk.Label(header_left, text="Your desktop, connected to intelligence.", font=("Segoe UI", 9), fg=GREY, bg=BG).pack(anchor="w")

status_wrap = tk.Frame(header, bg="#07150F", padx=11, pady=7, highlightbackground="#163729", highlightthickness=1)
status_wrap.pack(side="right", padx=(10, 0), pady=12)
status_dot = tk.Label(status_wrap, text="●", font=("Segoe UI", 8), fg=GREEN, bg="#07150F")
status_dot.pack(side="left")
status_label = tk.Label(status_wrap, text="Ready", font=("Segoe UI", 9, "bold"), fg=GREEN, bg="#07150F")
status_label.pack(side="left", padx=(6, 0))

clear_button = tk.Button(header, text="Clear chat  ↺", command=lambda: clear_chat(), bg=BG, fg=GREY,
                         activebackground=BG, activeforeground=ACCENT, relief="flat", bd=0,
                         font=("Segoe UI", 9), cursor="hand2")
clear_button.pack(side="right", padx=(0, 14), pady=13)

# Hero panel with a live animated AURA core
welcome_panel = tk.Frame(main_area, bg=BG)
welcome_panel.grid(row=1, column=0, sticky="ew", padx=30, pady=(3, 16))
welcome_panel.grid_columnconfigure(1, weight=1)

orb_canvas = tk.Canvas(welcome_panel, width=126, height=126, bg=BG, highlightthickness=0)
orb_canvas.grid(row=0, column=0, rowspan=2, padx=(0, 20), pady=2)

hero_copy = tk.Frame(welcome_panel, bg=BG)
hero_copy.grid(row=0, column=1, sticky="sw", pady=(10, 0))
tk.Label(hero_copy, text="AURA", font=("Segoe UI", 28, "bold"), fg=WHITE, bg=BG).pack(anchor="w")
tk.Label(hero_copy, text="Your AI. Your machine. Your rules.", font=("Segoe UI", 11), fg=ACCENT, bg=BG).pack(anchor="w", pady=(1, 5))
tk.Label(hero_copy, text="Ask a question, launch an app, or let AURA help with your workflow.",
         font=("Segoe UI", 9), fg=GREY, bg=BG).pack(anchor="w")

quick_actions = tk.Frame(welcome_panel, bg=BG)
quick_actions.grid(row=1, column=1, sticky="ew", pady=(13, 0))


def quick_prompt(prompt):
    input_box.delete(0, tk.END)
    input_box.insert(0, prompt)
    send_text()


def quick_card(title_text, subtitle_text, prompt):
    card = tk.Frame(quick_actions, bg="#080808", highlightbackground=BORDER, highlightthickness=1)
    card.pack(side="left", fill="x", expand=True, padx=(0, 9))
    btn = tk.Button(card, text=title_text + "\n" + subtitle_text,
                    command=lambda p=prompt: quick_prompt(p), anchor="w", justify="left",
                    padx=12, pady=9, font=("Segoe UI", 9), bg="#080808", fg="#DCD5E7",
                    activebackground="#160D20", activeforeground=WHITE, relief="flat", bd=0, cursor="hand2")
    btn.pack(fill="both", expand=True)

quick_card("✧  Ask anything", "Reason, explain, create", "Explain something to me")
quick_card("⌘  Control PC", "Open apps and folders", "Open Downloads")
quick_card("◉  Screen vision", "Understand what's visible", "Look at my screen")

# Conversation panel
chat_container = tk.Frame(main_area, bg=PANEL, highlightbackground=BORDER, highlightthickness=1)
chat_container.grid(row=2, column=0, sticky="nsew", padx=30, pady=(0, 14))
chat_container.grid_rowconfigure(0, weight=1)
chat_container.grid_columnconfigure(0, weight=1)
chat = scrolledtext.ScrolledText(
    chat_container, wrap=tk.WORD, font=("Segoe UI", 10), bg=PANEL, fg=WHITE,
    insertbackground=WHITE, relief="flat", borderwidth=0, padx=20, pady=18,
    spacing1=4, spacing3=10, selectbackground="#352048", selectforeground=WHITE
)
chat.grid(row=0, column=0, sticky="nsew", padx=4, pady=4)
chat.tag_config("aura", foreground=ACCENT, font=("Segoe UI", 10, "bold"))
chat.tag_config("user", foreground=GREEN, font=("Segoe UI", 10, "bold"))
chat.tag_config("system", foreground=GREY, font=("Segoe UI", 9, "italic"))

# Bottom composer
composer = tk.Frame(main_area, bg=BG)
composer.grid(row=3, column=0, sticky="ew", padx=30, pady=(0, 20))
composer.grid_columnconfigure(0, weight=1)


def add_message(sender, message, tag):
    def update():
        try:
            chat.configure(state="normal")
            chat.insert(tk.END, sender + ": ", tag)
            chat.insert(tk.END, message + "\n\n")
            chat.see(tk.END)
        except tk.TclError:
            pass
    try:
        root.after(0, update)
    except tk.TclError:
        pass


def set_status(text):
    def update():
        try:
            status_label.config(text=text)
            if text.lower().startswith(("listening", "thinking", "speaking", "processing")):
                status_dot.config(fg=ACCENT)
                status_wrap.config(bg="#180C24", highlightbackground="#462365")
                status_label.config(bg="#180C24", fg=ACCENT)
            elif "error" in text.lower():
                status_dot.config(fg=RED)
                status_wrap.config(bg="#21070D", highlightbackground="#4A1520")
                status_label.config(bg="#21070D", fg=RED)
            else:
                status_dot.config(fg=GREEN)
                status_wrap.config(bg="#07150F", highlightbackground="#163729")
                status_label.config(bg="#07150F", fg=GREEN)
        except tk.TclError:
            pass
    try:
        root.after(0, update)
    except tk.TclError:
        pass

# Animation: pulsing rings, rotating orbit nodes, and subtle glow. Runs on Tk's UI loop.
_anim_state = {"phase": 0.0}

def animate_aura_core():
    try:
        orb_canvas.delete("all")
        phase = _anim_state["phase"]
        cx = cy = 63
        pulse = (math.sin(phase) + 1.0) / 2.0
        # Rings
        for index, base in enumerate((34, 43, 52)):
            wobble = 3 * math.sin(phase + index * 0.8)
            radius = base + wobble
            orb_canvas.create_oval(cx-radius, cy-radius, cx+radius, cy+radius,
                                   outline="#351C4B" if index else ACCENT, width=1 if index else 2)
        # Core and glow layers
        glow = 13 + 3 * pulse
        orb_canvas.create_oval(cx-glow-8, cy-glow-8, cx+glow+8, cy+glow+8, outline="#28113A", width=2)
        orb_canvas.create_oval(cx-glow, cy-glow, cx+glow, cy+glow, fill="#31134A", outline=ACCENT, width=1)
        orb_canvas.create_oval(cx-9, cy-9, cx+9, cy+9, fill="#D8B8FF", outline="")
        # Orbiting nodes
        for i in range(3):
            angle = phase + i * (2 * math.pi / 3)
            radius = 44 + 2 * math.sin(phase * 0.7 + i)
            x = cx + math.cos(angle) * radius
            y = cy + math.sin(angle) * radius
            r = 3 if i else 4
            orb_canvas.create_oval(x-r, y-r, x+r, y+r, fill=ACCENT if i else GREEN, outline="")
        _anim_state["phase"] += 0.09
        root.after(35, animate_aura_core)
    except tk.TclError:
        pass

animate_aura_core()


# =========================================================
# TEXT TO SPEECH
# =========================================================

# =========================================================
# TEXT TO SPEECH
# =========================================================

def _find_voice_for_language(engine, language_name):
    """Find an installed Windows/SAPI voice matching the requested language."""
    if language_name == "English":
        preferred = ["en-in", "en-us", "en-gb", "english"]
    elif language_name == "Hindi":
        preferred = ["hi-in", "hindi"]
    elif language_name == "Marathi":
        preferred = ["mr-in", "marathi"]
    else:
        preferred = [language_name.lower()]

    try:
        voices = engine.getProperty("voices") or []
        for voice in voices:
            hay = " ".join([
                str(getattr(voice, "id", "")),
                str(getattr(voice, "name", "")),
                str(getattr(voice, "languages", "")),
            ]).lower()
            if any(token in hay for token in preferred):
                return voice.id
    except Exception:
        pass
    return None


def speak(text, language=None):
    """Reliable pyttsx3 speech with automatic installed-voice selection."""
    if not text:
        return

    clean = re.sub(r"[*_`#]", "", str(text)).replace("\n", " ").strip()
    if len(clean) > 360:
        clean = clean[:360].rsplit(" ", 1)[0] + "..."

    try:
        set_status("Speaking...")
        engine = pyttsx3.init()
        engine.setProperty("rate", 190)
        engine.setProperty("volume", 1.0)

        if language and language != "auto":
            voice_id = _find_voice_for_language(engine, language)
            if voice_id:
                engine.setProperty("voice", voice_id)
                print(f"🔊 Voice: {language}")
            else:
                print(f"ℹ️ No installed {language} voice found; using default voice.")

        engine.say(clean)
        engine.runAndWait()
        engine.stop()
    except Exception as e:
        print("TTS ERROR:", repr(e))
    finally:
        set_status("Ready")


# =========================================================
# AI BRAIN
# =========================================================

def warm_up_ai():
    """Load the local Qwen model in the background so the first real question is fast."""
    try:
        client.chat.completions.create(
            model=AI_MODEL,
            messages=[{"role": "user", "content": "Reply with OK."}],
            max_tokens=4,
            temperature=0,
        )
    except Exception:
        pass


def ask_ai(question, response_language="English"):
    """Ask the local Ollama/Qwen brain."""
    try:
        response = client.chat.completions.create(
            model=AI_MODEL,
            messages=[
                {
                    "role": "system",
                    "content": (
                        "You are AURA, a helpful desktop AI assistant. "
                        "Answer naturally, clearly, and concisely because "
                        "your response will be spoken aloud. "
                        f"Reply in {response_language} unless the user explicitly asks for another language. "
                        "Keep programming keywords, commands, filenames, and technical terms in their standard form when useful."
                    )
                },
                {
                    "role": "user",
                    "content": (
                        f"Recent command context: {json.dumps({k: context.get(k) for k in ('last_intent','last_target','last_search_query')}, ensure_ascii=False)}\n"
                        f"Current request: {question}"
                    )
                }
            ],
            max_tokens=300,
            temperature=0.35
        )
        answer = response.choices[0].message.content
        if not answer:
            return "I didn't receive an answer."
        return answer.strip()
    except Exception as e:
        print("AI ERROR:", repr(e))
        return "I can't reach my local AI brain right now. Please make sure Ollama is running."


# =========================================================
# PLATFORM HELPERS
# =========================================================

def open_local_path(path):
    # Open a file or folder on Windows, macOS, or Linux.
    path = str(path)
    try:
        if hasattr(os, "startfile"):
            os.startfile(path)
        elif sys.platform == "darwin":
            subprocess.Popen(["open", path])
        else:
            subprocess.Popen(["xdg-open", path])
        return True
    except (FileNotFoundError, OSError) as exc:
        print("OPEN PATH ERROR:", repr(exc))
        return False


def open_application(name):
    # Launch common apps without assuming Windows exists.
    system = platform.system()
    commands = {
        "calculator": (["calc.exe"] if system == "Windows" else ["gnome-calculator", "kcalc", "xcalc"]),
        "notepad": (["notepad.exe"] if system == "Windows" else ["gedit", "mousepad", "xed"]),
    }
    for candidate in commands.get(name, [name]):
        try:
            subprocess.Popen([candidate])
            return True
        except (FileNotFoundError, OSError):
            continue
    return False


def capture_screen_native():
    """Fast Windows desktop capture using GDI; no clipboard involved."""
    if platform.system() != "Windows":
        raise RuntimeError("Native screen capture is currently implemented for Windows.")

    user32 = ctypes.windll.user32
    gdi32 = ctypes.windll.gdi32
    try:
        user32.SetProcessDPIAware()
    except Exception:
        pass

    left = user32.GetSystemMetrics(76)
    top = user32.GetSystemMetrics(77)
    width = user32.GetSystemMetrics(78)
    height = user32.GetSystemMetrics(79)
    hwnd = user32.GetDesktopWindow()
    hdc = user32.GetWindowDC(hwnd)
    if not hdc:
        raise RuntimeError("Could not access the Windows desktop.")
    memdc = gdi32.CreateCompatibleDC(hdc)
    bitmap = gdi32.CreateCompatibleBitmap(hdc, width, height)
    old = gdi32.SelectObject(memdc, bitmap)

    class HEADER(ctypes.Structure):
        _fields_ = [
            ("biSize", ctypes.c_uint32), ("biWidth", ctypes.c_int32),
            ("biHeight", ctypes.c_int32), ("biPlanes", ctypes.c_uint16),
            ("biBitCount", ctypes.c_uint16), ("biCompression", ctypes.c_uint32),
            ("biSizeImage", ctypes.c_uint32), ("biXPelsPerMeter", ctypes.c_int32),
            ("biYPelsPerMeter", ctypes.c_int32), ("biClrUsed", ctypes.c_uint32),
            ("biClrImportant", ctypes.c_uint32)
        ]

    class INFO(ctypes.Structure):
        _fields_ = [("bmiHeader", HEADER), ("bmiColors", ctypes.c_uint32 * 3)]

    try:
        if not gdi32.BitBlt(memdc, 0, 0, width, height, hdc, left, top, 0x00CC0020):
            raise RuntimeError("Windows screen capture failed.")
        info = INFO()
        info.bmiHeader.biSize = ctypes.sizeof(HEADER)
        info.bmiHeader.biWidth = width
        info.bmiHeader.biHeight = -height
        info.bmiHeader.biPlanes = 1
        info.bmiHeader.biBitCount = 32
        raw = ctypes.create_string_buffer(width * height * 4)
        if gdi32.GetDIBits(memdc, bitmap, 0, height, raw, ctypes.byref(info), 0) != height:
            raise RuntimeError("Windows could not read the screenshot.")
        return Image.frombuffer("RGB", (width, height), raw, "raw", "BGRX", 0, 1).copy()
    finally:
        gdi32.SelectObject(memdc, old)
        gdi32.DeleteObject(bitmap)
        gdi32.DeleteDC(memdc)
        user32.ReleaseDC(hwnd, hdc)


def _vision_image(image, max_width=960, quality=55):
    if image.width > max_width:
        scale = max_width / image.width
        image = image.resize((max_width, max(1, int(image.height * scale))), Image.Resampling.BILINEAR)
    buf = io.BytesIO()
    image.save(buf, "JPEG", quality=quality, optimize=True)
    return base64.b64encode(buf.getvalue()).decode()


def ask_vision(command="look at my screen"):
    """Capture the desktop and ask Qwen-VL to describe only the visible screen."""
    try:
        image = capture_screen_native()

        # Keep the image reasonably small for speed, but large enough for UI text.
        max_width = 1280
        if image.width > max_width:
            scale = max_width / image.width
            image = image.resize((max_width, max(1, int(image.height * scale))), Image.Resampling.BILINEAR)

        buf = io.BytesIO()
        image.save(buf, format="JPEG", quality=65, optimize=True)
        encoded = base64.b64encode(buf.getvalue()).decode("ascii")

        prompt = (
            "Look at the attached screenshot and answer the user's request using what you can "
            "actually see. Do NOT repeat this instruction or the user's request. "
            "Describe visible windows, apps, text, buttons, fields, and other UI elements only. "
            "Be concise and factual. Do not identify real people by name. Never invent anything "
            "that is not visible. User request: " + command
        )

        response = vision.chat.completions.create(
            model=VISION_MODEL,
            messages=[{
                "role": "user",
                "content": [
                    {"type": "text", "text": prompt},
                    {
                        "type": "image_url",
                        "image_url": {"url": f"data:image/jpeg;base64,{encoded}"},
                    },
                ],
            }],
            max_tokens=300,
            temperature=0.2,
        )

        answer = (response.choices[0].message.content or "").strip()
        if not answer or answer.lower().strip() == prompt.lower().strip():
            return "I captured the screen, but the vision model did not return a usable description."
        return answer

    except Exception as exc:
        print("VISION ERROR:", repr(exc))
        return "I couldn't inspect the screen right now. Check that Ollama and qwen2.5vl:3b are running."


def cursor_info():
    try:
        x, y = pyautogui.position()
        return f"Your mouse cursor is around X={x}, Y={y}."
    except Exception:
        return "I couldn't read the cursor position."


def find_screen_target(request):
    """Ask Qwen-VL for one explicit UI target and return original-screen coordinates."""
    image = capture_screen_native()
    encoded = _vision_image(image)
    prompt = (
        "Find the UI element requested by the user. Return JSON only: "
        '{"found":true,"x":123,"y":456,"label":"..."} or '
        '{"found":false,"x":0,"y":0,"label":""}. '
        "Coordinates must be on the original screenshot. Never guess. "
        f"Original size: {image.width}x{image.height}. Request: {request}"
    )
    response = vision.chat.completions.create(
        model=VISION_MODEL,
        messages=[{"role": "user", "content": [
            {"type": "text", "text": prompt},
            {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{encoded}"}}
        ]}],
        max_tokens=80,
    )
    text = response.choices[0].message.content.strip()
    try:
        data = json.loads(text[text.find("{"):text.rfind("}") + 1])
        x, y = int(data.get("x", -1)), int(data.get("y", -1))
        if not data.get("found") or not (0 <= x < image.width and 0 <= y < image.height):
            return {"found": False, "x": 0, "y": 0, "label": ""}
        return {"found": True, "x": x, "y": y, "label": str(data.get("label", ""))}
    except Exception:
        return {"found": False, "x": 0, "y": 0, "label": ""}


def click_screen_target(request):
    try:
        target = find_screen_target(request)
        if not target["found"]:
            return "I couldn't reliably locate that on the screen."
        pyautogui.click(target["x"], target["y"])
        time.sleep(0.15)
        _remember(intent="screen_click", target=target["label"], action=f"Clicked {target['label'] or 'the requested item' }.")
        return f"Clicked {target['label'] or 'the requested item'}."
    except Exception as exc:
        print("SCREEN CLICK ERROR:", repr(exc))
        return "I couldn't click that on the screen."


def type_screen_target(text, target_request=None):
    """Find a requested textbox first, then paste text into it."""
    try:
        if target_request:
            target = find_screen_target(target_request)
            if not target["found"]:
                return "I couldn't reliably locate that textbox on the screen."
            pyautogui.click(target["x"], target["y"])
            time.sleep(0.1)
        pyperclip.copy(text)
        pyautogui.hotkey("ctrl", "v")
        return "Typed it into the requested textbox."
    except Exception as exc:
        print("SCREEN TYPE ERROR:", repr(exc))
        return "I couldn't type that on the screen."


# =========================================================
# LIGHTNING COMPUTER INPUT
# =========================================================

def lightning_type_chatgpt(text):
    """Fast path for typing into a visible ChatGPT composer.

    This intentionally does NOT call the vision model.  When ChatGPT is the
    explicit target, click the composer area and paste in one operation.
    """
    if not text:
        return "I need some text to type."

    try:
        # ChatGPT's composer is normally centered near the lower part of the
        # page when the browser is maximized. This is deliberately a cheap
        # deterministic path; vision remains the fallback elsewhere.
        width, height = pyautogui.size()
        x = width // 2
        y = int(height * 0.89)

        pyperclip.copy(text)
        pyautogui.click(x, y)
        pyautogui.hotkey("ctrl", "v")
        return "Typed it into ChatGPT."
    except Exception as e:
        print(f"Lightning ChatGPT input failed: {e}")
        return None


def is_copy_previous_to_chatgpt(command):
    """Detect commands that mean: copy the previous user message into ChatGPT."""
    low = re.sub(r"\s+", " ", command.strip().lower())
    patterns = (
        r"^(?:please )?(?:copy|paste|put|send) (?:this|that) (?:message|text) (?:to|in|into|on) (?:the )?chat ?gpt(?: textbox| text box| box)?$",
        r"^(?:please )?(?:copy|paste|put|send) (?:this|that) to (?:the )?chat ?gpt(?: textbox| text box| box)?$",
    )
    return any(re.match(p, low, re.I) for p in patterns)


def parse_lightning_chatgpt(command):
    """Extract text from common natural ChatGPT typing commands."""
    low = re.sub(r"\s+", " ", command.strip().lower())
    if "chatgpt" not in low and "chat gpt" not in low:
        return None

    patterns = [
        r"^on my screen type (.+?) (?:to|in|into|on) (?:the )?chat ?gpt(?: textbox| text box| search box| box)?$",
        r"^type (.+?) (?:to|in|into|on) (?:the )?chat ?gpt(?: textbox| text box| search box| box)?$",
        r"^type (.+?) (?:in|into) (?:the )?chat ?gpt(?: textbox| text box| search box| box)?$",
    ]
    for pattern in patterns:
        m = re.match(pattern, low, flags=re.IGNORECASE)
        if m:
            value = m.group(1).strip()
            return value if value else None

    # Speech-recognition often drops "on my" / "the". Keep a permissive
    # fallback, but only when ChatGPT is explicitly named.
    m = re.match(r"^(?:on )?my screen type (.+?) (?:to|in|into|on) (?:the )?chat ?gpt(?: textbox| text box| search box| box)?$", low)
    if m:
        return m.group(1).strip() or None
    m = re.match(r"^screen type (.+?) (?:to|in|into|on) (?:the )?chat ?gpt(?: textbox| text box| search box| box)?$", low)
    if m:
        return m.group(1).strip() or None
    return None


# =========================================================
# FAST WINDOWS LOCATIONS
# =========================================================

def open_windows_location(name):
    """Open a known Windows folder/app without sending natural language to shell."""
    low = re.sub(r"\s+", " ", name.strip().lower())

    if low in {"downloads", "download", "download folder", "my downloads", "my downloads folder"}:
        path = Path.home() / "Downloads"
        return open_local_path(path), "Opening your Downloads folder."

    if low in {"gallery", "my gallery", "gallery folder"}:
        # Windows 11 Gallery is a special Explorer location, not a normal
        # filesystem folder. Open the real Gallery shell location first.
        try:
            subprocess.Popen(["explorer.exe", "shell:Gallery"])
            return True, "Opening your Gallery."
        except Exception:
            path = Path.home() / "Pictures"
            return open_local_path(path), "Opening your Gallery."

    if low in {"photos", "pictures", "picture folder", "pictures folder", "my pictures"}:
        path = Path.home() / "Pictures"
        return open_local_path(path), "Opening your Pictures folder."

    if low in {"videos", "video", "video folder", "my videos", "my videos folder"}:
        path = Path.home() / "Videos"
        if path.exists():
            return open_local_path(path), "Opening your Videos folder."
        return False, "I couldn't find your Videos folder."

    if low in {"documents", "document", "documents folder", "my documents"}:
        path = Path.home() / "Documents"
        return open_local_path(path), "Opening your Documents folder."

    if low in {"desktop", "desktop folder", "my desktop"}:
        path = Path.home() / "Desktop"
        return open_local_path(path), "Opening your Desktop."

    if low in {"aura folder", "aura ai folder", "aura project", "aura-ai folder", "aura folder in file explorer"}:
        if PROJECT_DIR.exists():
            return open_local_path(PROJECT_DIR), "Opening your AURA-AI folder."
        return False, "I couldn't find your AURA-AI folder."

    if low in {"file explorer", "explorer", "windows explorer"}:
        try:
            subprocess.Popen(["explorer.exe"])
            return True, "Opening File Explorer."
        except Exception:
            return False, "I couldn't open File Explorer."

    if low in {"home screen", "home", "desktop screen"}:
        try:
            pyautogui.hotkey("win", "d")
            return True, "Showing the home screen."
        except Exception:
            return False, "I couldn't show the home screen."

    return None, None


# =========================================================
# AURA 2.0 — PHASE 1 BRAIN / CONTEXT ROUTER
# =========================================================

KNOWN_WEBSITES = {
    "chatgpt": "https://chatgpt.com/",
    "chat gpt": "https://chatgpt.com/",
    "gmail": "https://mail.google.com/",
    "youtube": "https://youtube.com/",
    "github": "https://github.com/",
    "google": "https://google.com/",
    "google drive": "https://drive.google.com/",
    "instagram": "https://www.instagram.com/",
    "facebook": "https://www.facebook.com/",
    "linkedin": "https://www.linkedin.com/",
    "reddit": "https://www.reddit.com/",
    "spotify": "https://open.spotify.com/",
}

KNOWN_FOLDERS = {
    "downloads": "downloads", "download": "downloads", "download folder": "downloads",
    "videos": "videos", "video": "videos", "video folder": "videos",
    "gallery": "gallery", "my gallery": "gallery",
    "pictures": "pictures", "photos": "pictures", "picture": "pictures",
    "documents": "documents", "document": "documents",
    "desktop": "desktop", "home screen": "home screen",
    "file explorer": "file explorer", "explorer": "file explorer",
    "aura": "aura ai folder", "aura folder": "aura ai folder",
    "aura ai": "aura ai folder", "aura ai folder": "aura ai folder",
    "aura project": "aura ai folder",
}


def _clean_command(text):
    text = re.sub(r"\s+", " ", text.strip().lower())
    text = text.replace("chat gpt", "chatgpt")
    text = text.replace("vs code", "vscode")
    text = re.sub(r"^(?:please\s+)?", "", text)
    return text


def _remember(intent=None, target=None, url=None, query=None, action=None):
    if intent is not None:
        context["last_intent"] = intent
    if target is not None:
        context["last_target"] = target
    if url is not None:
        context["last_url"] = url
    if query is not None:
        context["last_search_query"] = query
    if action is not None:
        context["last_action"] = action


def _known_folder_from_command(text):
    """Extract a known folder without ever passing natural language to Windows."""
    t = _clean_command(text)
    t = re.sub(r"^(?:open|launch|start|go to|take me to|navigate to|show me)\s+", "", t)
    t = re.sub(r"\b(?:the|my)\b\s*", "", t)
    t = re.sub(r"\s+(?:folder|directory)\b", "", t)
    t = re.sub(r"\s+in (?:the )?(?:file )?explorer\b", "", t)
    t = re.sub(r"\s+for me$", "", t).strip()

    if t in KNOWN_FOLDERS:
        return KNOWN_FOLDERS[t]
    # Natural forms: "open the downloads folder in file explorer"
    for needle, value in (
        ("downloads", "downloads"), ("videos", "videos"), ("gallery", "gallery"),
        ("pictures", "pictures"), ("photos", "pictures"), ("documents", "documents"),
        ("desktop", "desktop"), ("file explorer", "file explorer"),
        ("aura-ai", "aura ai folder"), ("aura ai", "aura ai folder"),
    ):
        if needle in t:
            return value
    return None


def open_url_direct(url, chrome=False):
    """Open a URL directly. Never ask Windows to interpret natural language."""
    try:
        if chrome:
            # Launch Chrome explicitly when the user says "on Chrome".
            subprocess.Popen(["cmd", "/c", "start", "", "chrome.exe", url],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        else:
            webbrowser.open(url)
        return True
    except Exception:
        try:
            webbrowser.open(url)
            return True
        except Exception:
            return False


def aura2_fast_router(command):
    """Phase-1 deterministic router. Returns a response or None.

    Important: this function is the gatekeeper for computer commands. It never
    gives a natural-language sentence to Windows. Only exact, resolved targets
    reach the OS helpers.
    """
    raw = command.strip()
    t = _clean_command(raw)

    # ---------------------------------------------------------
    # SAFE COMPOUND COMMANDS
    # Execute only clearly actionable two-part commands.
    # This stays deterministic: no Qwen, no vision, no guessing.
    # ---------------------------------------------------------
    compound = re.match(
        r"^(.+?)\s+and\s+(open|launch|start|go to|visit|search|find|look for|close|type)\s+(.+)$",
        t,
    )
    if compound and not t.startswith(("what ", "how ", "why ", "tell me ")):
        first = compound.group(1).strip()
        verb = compound.group(2).strip()
        second_target = compound.group(3).strip()

        # Only split when the first part is itself an obvious computer action.
        first_is_action = first.startswith((
            "open ", "launch ", "start ", "go to ", "visit ",
            "search ", "find ", "look for ", "close ", "type ",
        ))
        if first_is_action:
            second = f"{verb} {second_target}"
            first_result = local_command(first)
            if first_result is not None:
                second_result = local_command(second)
                if second_result is not None:
                    return f"{first_result} {second_result}"

    # Natural follow-up: "open it" / "go there" after AURA has a URL.
    if t in {"open it", "open that", "go there", "go to it", "visit it"}:
        url = context.get("last_url")
        target = context.get("last_target")
        if url:
            webbrowser.open(url)
            _remember(intent="open_site", target=target, url=url, action=f"Opening {target or 'it'}." )
            return f"Opening {target or 'it'}."

    # Natural search follow-up: "search there for cats" is supported only
    # when the previous target is a known website, otherwise it falls through
    # instead of guessing.
    m = re.match(r"^(?:search|find) (?:there|on it|on that) (?:for )?(.+)$", t)
    if m:
        query = m.group(1).strip()
        target = (context.get("last_target") or "").lower()
        if query and target == "youtube":
            url = "https://www.youtube.com/results?search_query=" + quote_plus(query)
            webbrowser.open(url)
            _remember(intent="youtube_search", target=query, url=url, query=query, action=f"Searching YouTube for {query}.")
            return f"Searching YouTube for {query}."


    # Follow-up context: "go into that website" / "open that site".
    if re.match(r"^(?:go into|open|visit|take me to) (?:that|the) (?:website|site)$", t):
        target = context.get("last_target")
        url = context.get("last_url")
        if url:
            webbrowser.open(url)
            _remember(intent="open_site", target=target, url=url, action="opened_context_site")
            return f"Opening {target or 'that website'}."
        return "I don't have a website from the previous command to open."

    if t in {"for me", "do it", "do that", "again"} and context.get("last_action"):
        return context["last_action"]

    # Exact websites — ChatGPT stays a single entity, never "gpt".
    if t in KNOWN_WEBSITES:
        url = KNOWN_WEBSITES[t]
        webbrowser.open(url)
        label = "ChatGPT" if t == "chatgpt" else t.title()
        _remember(intent="open_site", target=label, url=url, action=f"Opening {label}.")
        return f"Opening {label}."

    # Natural website commands, including "open Instagram on Chrome".
    m = re.match(r"^(?:open|launch|start|go to|visit) (?:the )?(.+?)\s+on\s+(chrome|google chrome)$", t)
    if m:
        candidate = re.sub(r"\s+(?:website|site)$", "", m.group(1)).strip()
        if candidate in KNOWN_WEBSITES:
            url = KNOWN_WEBSITES[candidate]
            if open_url_direct(url, chrome=True):
                label = "ChatGPT" if candidate == "chatgpt" else candidate.title()
                _remember(intent="open_site", target=label, url=url, action=f"Opening {label} in Chrome.")
                return f"Opening {label} in Chrome."

    # Open-site natural forms.
    m = re.match(r"^(?:open|launch|start|go to|visit) (?:the )?(.+)$", t)
    if m:
        candidate = re.sub(r"\s+(?:website|site)$", "", m.group(1)).strip()
        if candidate in KNOWN_WEBSITES:
            url = KNOWN_WEBSITES[candidate]
            webbrowser.open(url)
            label = "ChatGPT" if candidate == "chatgpt" else candidate.title()
            _remember(intent="open_site", target=label, url=url, action=f"Opening {label}.")
            return f"Opening {label}."

    # Folders: resolve FIRST, then open exact path/shell location.
    if re.match(r"^(?:open|launch|start|go to|take me to|navigate to|show me)\b", t) or t in KNOWN_FOLDERS:
        folder = _known_folder_from_command(raw)
        if folder:
            ok, msg = open_windows_location(folder)
            if ok is not None:
                _remember(intent="open_folder", target=folder, action=msg)
                return msg
            # If it looked like a folder command but wasn't resolved, stop here.
            if any(word in t for word in ("download", "video", "gallery", "picture", "photo", "document", "desktop", "explorer", "aura")):
                return "I couldn't resolve that folder on this computer."

    # Search, with context retained for the next command.
    m = re.match(r"^(?:search|find|look for)(?: for)? (.+?)(?: on (?:the )?web)?$", t)
    if m:
        query = m.group(1).strip()
        if query:
            # Known website search target can be opened directly later.
            url = KNOWN_WEBSITES.get(query)
            search_url = url if url else "https://www.google.com/search?q=" + quote_plus(query)
            webbrowser.open(search_url)
            _remember(intent="search", target=query, url=url, query=query, action=f"Searching for {query}.")
            return f"Searching for {query}."

    # YouTube result selection: an ordinal like "play the second video"
    # is an ACTION, not a search query. Use vision only for this explicit
    # selection because the result position is visible UI state.
    # YouTube contextual video selection MUST run before generic `play <query>`.
    # Accept natural variants such as "play the first video on the screen".
    yt_pick = re.match(
        r"^(?:play|open|select) (?:the )?(first|second|third|fourth|fifth|1st|2nd|3rd|4th|5th) (?:video|result)(?: (?:on|in) (?:the )?screen)?$",
        t,
    )
    youtube_context = (
        context.get("last_intent") == "youtube_search"
        or context.get("last_intent") == "youtube_play"
        or "youtube.com" in (context.get("last_url") or "")
        or (context.get("last_target") or "").lower() == "youtube"
    )
    if yt_pick and youtube_context:
        ordinal = yt_pick.group(1)
        request = (
            f"the {ordinal} MAIN video result card currently visible in the YouTube page. "
            "Click the thumbnail or title belonging to that video result. "
            "Ignore ads, Shorts shelves, sidebar recommendations, navigation buttons, "
            "comments, the search box, and any other UI. Return the center of the main "
            "video thumbnail/title that will open the requested result."
        )
        try:
            target = find_screen_target(request)
            if target.get("found"):
                # Move first, then click the actual video card. The click is the
                # action; AURA must not merely report that it found the video.
                pyautogui.moveTo(target["x"], target["y"], duration=0.05)
                pyautogui.click(target["x"], target["y"])
                # Give the browser a moment to start navigating before speaking.
                time.sleep(0.45)
                label = target.get("label") or f"{ordinal} YouTube video"
                _remember(intent="youtube_play", target=label,
                           action=f"Opened the {ordinal} YouTube video.")
                return f"Opened the {ordinal} YouTube video."
            return f"I couldn't reliably locate the {ordinal} YouTube video."
        except Exception as exc:
            print("YOUTUBE PICK ERROR:", repr(exc))
            return f"I couldn't open the {ordinal} YouTube video."

    # YouTube search with context.
    m = re.match(r"^(?:search|find|play)(?: for)? (.+?)(?: on youtube| in youtube)?$", t)
    if m and ("youtube" in t or t.startswith(("search ", "find ", "play "))):
        query = m.group(1).strip()
        query = re.sub(r"\s+(?:on youtube|in youtube)$", "", query).strip()
        if query:
            url = "https://www.youtube.com/results?search_query=" + quote_plus(query)
            webbrowser.open(url)
            _remember(intent="youtube_search", target=query, url=url, query=query, action=f"Searching YouTube for {query}.")
            return f"Searching YouTube for {query}."

    # Close actions are local and do not need the AI.
    if t in {"close chrome", "close google chrome"}:
        try:
            subprocess.run(["taskkill", "/IM", "chrome.exe", "/F"], capture_output=True, text=True)
            _remember(intent="close", target="Chrome", action="Closed Chrome.")
            return "Closed Chrome."
        except Exception:
            return "I couldn't close Chrome."

    if t in {"close all tabs", "close all the tabs"}:
        try:
            pyautogui.hotkey("ctrl", "shift", "w")
            _remember(intent="close", target="browser tabs", action="Closed the browser window and its tabs.")
            return "Closed the browser window and its tabs."
        except Exception:
            return None

    return None


# =========================================================
# LOCAL COMMANDS
# =========================================================

def local_command(command):

    # AURA 2.0 Phase 1 router runs first. Simple commands never need Qwen.
    routed = aura2_fast_router(command)
    if routed is not None:
        return routed

    text = command.lower().strip()

    # LIGHTNING CHATGPT INPUT: no LLM, no screenshot, no vision.
    # "copy this message to ChatGPT" means paste the PREVIOUS user message.
    if is_copy_previous_to_chatgpt(command):
        if not last_user_command:
            return "There isn't a previous message to copy."
        result = lightning_type_chatgpt(last_user_command)
        if result:
            return result

    lightning_text = parse_lightning_chatgpt(command)
    if lightning_text:
        result = lightning_type_chatgpt(lightning_text)
        if result:
            return result


    # ULTRA-FAST common conversational commands: never send these to Qwen.
    instant = {
        "hello": "Hello!",
        "hi": "Hi!",
        "hey": "Hey!",
        "say hello": "Hello!",
        "introduce yourself": "I'm AURA, your desktop AI assistant.",
        "who are you": "I'm AURA, your desktop AI assistant.",
    }
    if text in instant:
        return instant[text]

    # TIME
    if (
        "what time" in text
        or "current time" in text
        or text == "time"
    ):

        return (
            "The current time is "
            + datetime.datetime.now().strftime(
                "%I:%M %p"
            )
            + "."
        )


    # DATE
    if (
        "what date" in text
        or "today's date" in text
        or text == "date"
    ):

        return (
            "Today is "
            + datetime.datetime.now().strftime(
                "%A, %d %B %Y"
            )
            + "."
        )


    # GOOGLE
    if "open google" in text:

        webbrowser.open(
            "https://google.com"
        )

        return "Opening Google."


    # Combined YouTube command MUST run before plain "open youtube".
    m = re.match(r"^open youtube(?: and)? search(?: for)?\s+(.+)$", text)
    if m:
        query = m.group(1).strip()
        webbrowser.open("https://www.youtube.com/results?search_query=" + quote_plus(query))
        return f"Opening YouTube and searching for {query}."

    # YOUTUBE
    if "open youtube" in text:

        webbrowser.open(
            "https://youtube.com"
        )

        return "Opening YouTube."


    # GITHUB
    if "open github" in text:

        webbrowser.open(
            "https://github.com"
        )

        return "Opening GitHub."


    # CALCULATOR
    if (
        text == "calculator"
        or "open calculator" in text
    ):

        if not open_application("calculator"):
            return "I couldn't find a calculator application on this computer."
        return "Opening Calculator."


    # NOTEPAD
    if (
        text == "notepad"
        or "open notepad" in text
    ):

        if not open_application("notepad"):
            return "I couldn't find a text editor on this computer."
        return "Opening Notepad."


    # CHROME
    if (
        "open chrome" in text
        or "open google chrome" in text
    ):

        try:

            subprocess.Popen(
                ["cmd", "/c", "start", "", "chrome"]
            )

            return "Opening Chrome."

        except Exception:

            webbrowser.open(
                "https://google.com"
            )

            return "Opening Google."


    # VS CODE
    if (
        "open vs code" in text
        or "open vscode" in text
    ):

        try:

            subprocess.Popen(
                ["cmd", "/c", "code"]
            )

            return "Opening Visual Studio Code."

        except Exception:

            return "I couldn't open Visual Studio Code."


    # YOUTUBE SEARCH — deterministic and before generic web search.
    youtube_match = re.match(r"^(?:search|find|look for|play)(?: me)?(?: on)? youtube(?: for)?\s+(.+)$", text)
    if youtube_match:
        query = youtube_match.group(1).strip()
        webbrowser.open("https://www.youtube.com/results?search_query=" + quote_plus(query))
        return f"Searching YouTube for {query}."

    # Natural phrasing: "Formula 1 video on YouTube".
    if "youtube" in text and any(word in text for word in ("video", "search", "find", "look for")):
        cleaned = re.sub(r"\b(?:search|find|look for|a|an|the|video|videos|on|youtube|for|me)\b", " ", text)
        query = re.sub(r"\s+", " ", cleaned).strip()
        if query:
            webbrowser.open("https://www.youtube.com/results?search_query=" + quote_plus(query))
            return f"Searching YouTube for {query}."

    # Combined command: "open YouTube and search Formula 1".
    m = re.match(r"^open youtube(?: and)? search(?: for)?\s+(.+)$", text)
    if m:
        query = m.group(1).strip()
        webbrowser.open("https://www.youtube.com/results?search_query=" + quote_plus(query))
        return f"Opening YouTube and searching for {query}."

    # GOOGLE SEARCH
    if text.startswith("search for "):
        query = text[len("search for "):].strip()
        webbrowser.open("https://www.google.com/search?q=" + quote_plus(query))
        return f"Searching Google for {query}."

    # NATURAL COMPUTER ACTIONS THAT SHOULD NEVER DEPEND ON THE AI ROUTER
    # Downloads / Documents / Desktop
    folder_phrases = {
        "downloads": "Downloads",
        "download folder": "Downloads",
        "my downloads": "Downloads",
        "my downloads folder": "Downloads",
        "documents": "Documents",
        "documents folder": "Documents",
        "my documents": "Documents",
        "desktop": "Desktop",
        "desktop folder": "Desktop",
        "videos": "Videos",
        "video folder": "Videos",
        "my videos": "Videos",
        "my videos folder": "Videos",
    }
    if text in folder_phrases:
        folder = folder_phrases[text]
        path = Path.home() / folder
        if path.exists():
            if open_local_path(path):
                return f"Opening your {folder} folder."
            return f"I couldn't open your {folder} folder."

    # Current page/tab/window
    if (
        text in {"close the current page", "close current page", "close this page",
                 "close the current tab", "close current tab", "close this tab",
                 "close chatgpt", "close chat gpt"}
        or text.startswith("close the current page")
    ):
        return close_current_window("page")

    if text in {"close the current window", "close current window", "close this window"}:
        return close_current_window("window")

    # NATURAL BROWSER / COMPUTER CONTROL (fast local routing)
    # These common actions are handled without an extra LLM call for speed.
    if text in {"open a new tab", "new tab", "open new tab", "create a new tab"}:
        return browser_control("new_tab")
    if text in {"next tab", "switch to next tab", "switch to the next tab", "go to next tab"}:
        return browser_control("next_tab")
    if text in {"previous tab", "switch to previous tab", "switch to the previous tab", "go to previous tab"}:
        return browser_control("previous_tab")
    if text in {"close tab", "close this tab", "close the current tab", "close current tab"}:
        return browser_control("close_tab")
    if text in {"focus address bar", "open address bar", "select address bar"}:
        return browser_control("address_bar")
    if text in {"close browser window", "close the browser window"}:
        return browser_control("close_window")

    if text in {"scroll down", "scroll down a bit", "scroll lower"}:
        return scroll_screen("down", 5)
    if text in {"scroll up", "scroll up a bit", "scroll higher"}:
        return scroll_screen("up", 5)

    # =========================================================
    # HARD LOCAL-LOCATION ROUTER
    # =========================================================
    # Known folders are resolved here and NEVER sent to the generic
    # Windows target opener.
    location_command = re.sub(r"\s+", " ", text).strip()
    location_command = re.sub(
        r"^(?:please )?(?:open|launch|start|take me to|go to|navigate to|show me)\s+",
        "",
        location_command,
    )
    location_command = re.sub(r"^the\s+", "", location_command)
    location_command = re.sub(r"\s+(?:folder|directory)\s*$", "", location_command)
    location_command = re.sub(r"\s+in (?:the )?(?:file )?explorer\s*$", "", location_command)
    location_command = re.sub(r"\s+please$", "", location_command)
    location_command = re.sub(r"\s+for me$", "", location_command)

    local_aliases = {
        "download": "downloads", "downloads": "downloads", "my downloads": "downloads",
        "video": "videos", "videos": "videos", "my videos": "videos",
        "gallery": "gallery", "my gallery": "gallery",
        "pictures": "pictures", "picture": "pictures", "photos": "pictures",
        "documents": "documents", "document": "documents",
        "desktop": "desktop", "home screen": "home screen",
        "file explorer": "file explorer", "explorer": "file explorer",
        "windows explorer": "file explorer",
        "aura": "aura folder", "aura folder": "aura folder",
        "aura ai": "aura ai folder", "aura ai folder": "aura ai folder",
        "aura project": "aura project",
    }
    if location_command in local_aliases:
        ok, message = open_windows_location(local_aliases[location_command])
        return message if ok is not None else None

    # Catch natural wording such as "open the videos folder in file explorer".
    if any(k in location_command for k in (
        "downloads", "download folder", "videos", "video folder", "gallery",
        "pictures", "photos", "documents", "desktop", "file explorer",
        "explorer", "aura-ai", "aura ai",
    )):
        cleaned = location_command
        if cleaned.startswith(("aura ai", "aura-ai")):
            cleaned = "aura ai folder"
        elif "downloads" in cleaned or "download folder" in cleaned:
            cleaned = "downloads"
        elif "videos" in cleaned or "video folder" in cleaned:
            cleaned = "videos"
        elif "gallery" in cleaned:
            cleaned = "gallery"
        elif "pictures" in cleaned or "photos" in cleaned:
            cleaned = "pictures"
        elif "documents" in cleaned:
            cleaned = "documents"
        elif "desktop" in cleaned:
            cleaned = "desktop"
        elif "explorer" in cleaned:
            cleaned = "file explorer"
        ok, message = open_windows_location(cleaned)
        if ok is not None:
            return message

    # Exact known websites must also be checked before the generic target
    # parser, otherwise "open Chat GPT" can get reduced to just "gpt".
    website_aliases = {
        "chat gpt": "https://chatgpt.com/",
        "chatgpt": "https://chatgpt.com/",
        "gmail": "https://mail.google.com/",
        "youtube": "https://youtube.com/",
        "google": "https://google.com/",
        "github": "https://github.com/",
        "google drive": "https://drive.google.com/",
    }
    if location_command in website_aliases:
        webbrowser.open(website_aliases[location_command])
        return f"Opening {location_command}."

    # Common natural open commands.
    open_prefixes = ("open ", "launch ", "start ", "take me to ", "go to ")
    if text.startswith(open_prefixes):
        # AURA does NOT ask Windows to guess what a natural-language command means.
        # Known local destinations were already handled above. Unknown targets are
        # left for AURA/Qwen instead of passing the whole sentence to Windows.
        return None

    # YouTube textbox/search commands — deterministic.
    m = re.match(r"^search (.+?) in (?:the )?(?:search )?text box of youtube$", text)
    if m:
        query = m.group(1).strip()
        webbrowser.open("https://www.youtube.com/results?search_query=" + quote_plus(query))
        return f"Searching YouTube for {query}."

    # Natural web searches.
    for prefix in ("search for ", "search the web for ", "google ", "look up "):
        if text.startswith(prefix):
            query = text[len(prefix):].strip()
            if query:
                return search_web(query)

    # Explicit YouTube search/play requests.
    if text.startswith("play "):
        query = text[5:].strip()
        if query:
            webbrowser.open("https://www.youtube.com/results?search_query=" + quote_plus(query))
            return f"Searching YouTube for {query}."

    # PHASE 2 SCREEN ACTIONS — only explicit user requests trigger vision.
    if text in {"can you see my cursor", "where is my cursor", "show me my cursor", "can you see the cursor"}:
        return cursor_info()

    m = re.match(r"^(?:find|locate|where is) (.+?) (?:on|in) (?:my )?screen$", text)
    if m:
        try:
            target = find_screen_target(m.group(1).strip())
            if target["found"]:
                return f"I found {target['label'] or m.group(1)} around X={target['x']}, Y={target['y']}."
            return f"I couldn't find {m.group(1)} on the screen."
        except Exception:
            return "I couldn't inspect the screen right now."

    m = re.match(r"^click (?:on |the )?(.+?)(?: on (?:my )?screen)?$", text)
    if m and not text.startswith("click in "):
        target = m.group(1).strip()
        if target not in {"on", "the", "in"}:
            return click_screen_target(target)

    m = re.match(r"^(?:on my screen )?type (.+?) (?:in|into|on|at) (?:the )?(.+?)(?: on (?:my )?screen)?$", text)
    if m:
        value, target = m.group(1).strip(), m.group(2).strip()
        if value and target:
            return type_screen_target(value, target)

    # SCREEN UNDERSTANDING — explicitly requested only.
    screen_phrases = (
        "look at my screen", "look at the screen", "what's on my screen",
        "what is on my screen", "read my screen", "see my screen",
        "analyze my screen", "check my screen",
        "what is this", "what is this man", "what is this person",
        "describe this man", "describe this person"
    )
    if any(phrase in text for phrase in screen_phrases):
        return ask_vision(command)

    # FAST TAB CONTROLS — no AI call required.
    if text in {"open a new tab", "new tab", "open new tab"}:
        return browser_control("new_tab")
    if text in {"next tab", "switch to next tab", "go to next tab", "next browser tab"}:
        return browser_control("next_tab")
    if text in {"previous tab", "switch to previous tab", "go to previous tab", "previous browser tab"}:
        return browser_control("previous_tab")
    if text in {"focus address bar", "open address bar", "select address bar"}:
        return browser_control("address_bar")

    # FAST SCROLL CONTROLS — no AI call required.
    if text in {"scroll down", "scroll down a little", "scroll down please"}:
        return scroll_screen("down", 5)
    if text in {"scroll up", "scroll up a little", "scroll up please"}:
        return scroll_screen("up", 5)
    m = re.match(r"scroll (up|down)(?: (\d+))?(?: times| steps)?$", text)
    if m:
        return scroll_screen(m.group(1), int(m.group(2) or 5))

    # Email drafting: handle simple requests locally so the model cannot return
    # an unrelated safety/status phrase. If details are missing, ask naturally.
    if text in {"can you write a mail for me", "can you write an email for me",
                "write a mail for me", "write an email for me"}:
        return "Sure. Tell me who the email is for and what you want it to say."

    return None



# =========================================================
# SAFE COMPUTER COMMAND ROUTER
# =========================================================

def handle_computer_command(command):
    """Handle common computer actions deterministically.

    Important: never pass a whole natural-language sentence to Windows `start`.
    Extract only the intended target first.
    """
    text = re.sub(r"\s+", " ", command.strip())
    low = text.lower()

    # Gmail / email compose. Never send automatically.
    if "gmail" in low and any(x in low for x in ("write a mail", "write this mail", "compose", "draft", "write mail")):
        webbrowser.open("https://mail.google.com/mail/u/0/#inbox?compose=new")
        return "Opening Gmail's compose window. I won't send the email without your confirmation."

    # Common websites, including natural phrasing such as "open the Gmail".
    website_targets = {
        "gmail": "https://mail.google.com/",
        "youtube": "https://youtube.com/",
        "google": "https://google.com/",
        "github": "https://github.com/",
        "chatgpt": "https://chatgpt.com/",
        "google drive": "https://drive.google.com/",
    }
    m = re.match(r"^(?:please\s+)?open\s+(?:the\s+)?(.+?)\s*$", low)
    if m:
        target = re.sub(r"\s+", " ", m.group(1)).strip()
        # Remove trailing conversational glue, but only when it is clearly glue.
        target = re.sub(r"\s+(?:please|for me)$", "", target).strip()
        if target in website_targets:
            webbrowser.open(website_targets[target])
            return f"Opening {target}."
        if target in {"calculator", "notepad", "paint", "file explorer", "explorer", "task manager", "settings", "command prompt", "cmd", "powershell"}:
            return open_target(target)
        # Explicit folder locations.
        folder_map = {"downloads": "Downloads", "download folder": "Downloads",
                      "documents": "Documents", "documents folder": "Documents",
                      "desktop": "Desktop", "desktop folder": "Desktop",
                      "videos": "Videos", "video folder": "Videos",
                      "my videos": "Videos", "my videos folder": "Videos"}
        if target in folder_map:
            return open_folder(folder_map[target])

    # Search commands.
    m = re.match(r"^(?:please\s+)?search(?:\s+for)?\s+(.+)$", low)
    if m:
        return search_web(m.group(1).strip())

    # Close commands.
    if low in {"close this tab", "close current tab", "close the current tab", "close this page", "close current page", "close the current page"}:
        return close_current_window("page")
    if low in {"close all tabs", "close all the tabs"}:
        return close_current_window("all_tabs")

    return None


# =========================================================
# PROCESS USER COMMAND
# =========================================================

def process_command(command):

    global waiting_for_command, last_user_command

    command = command.strip()

    if not command:
        return

    if not input_history or input_history[-1] != command:
        input_history.append(command)

    response_language = "English"


    add_message(
        "YOU",
        command,
        "user"
    )


    set_status(
        "Thinking..."
    )


    # Fast deterministic commands first (time/date and existing shortcuts).
    response = local_command(command)

    # Remember this command for a later "copy this message to ChatGPT" command.
    # Do this AFTER local_command so "this message" refers to the previous one.
    last_user_command = command

    # Keep the most recent natural-language request available to the local
    # context engine without storing a large conversation transcript.
    context["last_command"] = command

    # Existing specialized computer skills are still available, but only after
    # the Phase-1 router has had first chance to resolve the command.
    if response is None:
        response = handle_computer_command(command)

    # Never let an unresolved natural-language open/go-to command reach a
    # Windows shell helper. Let AURA's brain reason about it instead.
    if response is None:
        response = ask_ai(command, response_language)


    add_message(
        "AURA",
        response,
        "aura"
    )


    speak(
        response,
        response_language
    )


    # Stay activated after answering. The user can continue talking
    # without repeating "AURA" every time.
    waiting_for_command = True

    set_status(
        "Listening..."
    )


# =========================================================
# MULTILINGUAL RECOGNITION HELPERS
# =========================================================

def detect_language(text):
    """Detect a likely response language from the recognized text."""
    if not text:
        return "English"

    # Strong script signal for Hindi/Marathi.
    if re.search(r"[\u0900-\u097F]", text):
        words = set(re.findall(r"[\u0900-\u097F]+", text))
        scores = {name: len(words & hints) for name, hints in LANGUAGE_HINTS.items()}
        if scores["Marathi"] > scores["Hindi"]:
            return "Marathi"
        if scores["Hindi"] > 0:
            return "Hindi"
        return "Hindi"

    lower = re.sub(r"[^a-zA-Z']", " ", text.lower())
    words = set(lower.split())
    scores = {name: len(words & hints) for name, hints in LANGUAGE_HINTS.items()}
    return max(scores, key=scores.get) if max(scores.values()) > 0 else "English"


def _recognize_locale(recorded, locale):
    try:
        return recognizer.recognize_google(recorded, language=locale).strip()
    except (sr.UnknownValueError, sr.RequestError):
        return ""
    except Exception:
        return ""


def recognize_multilingual(recorded, wake_mode=False):
    """English-only recognition for speed and predictable routing."""
    text = _recognize_locale(recorded, "en-IN")
    return (text, "English") if text else ("", "English")


# =========================================================
# RECORD MICROPHONE
# =========================================================

def record_microphone(max_seconds=None, wake_mode=False):
    """Adaptive voice recorder.

    No fixed 3/6/8-second cutoff. AURA waits for the user to start speaking,
    keeps recording while speech is detected, and finishes after natural
    silence. This makes short commands fast and long sentences uninterrupted.
    """
    if max_seconds is None:
        max_seconds = COMMAND_MAX_SECONDS

    frames_per_chunk = max(1, int(SAMPLE_RATE * CHUNK_SECONDS))
    pre_roll_chunks = max(1, int(PRE_ROLL_SECONDS / CHUNK_SECONDS))
    filename = None

    try:
        set_status("Listening...")
        print("🎤 Listening... (speak whenever you're ready)")

        # Quick noise-floor calibration. We don't need the user to stay silent
        # for long; this is just enough to adapt to laptop-fan/background noise.
        with sd.InputStream(
            samplerate=SAMPLE_RATE,
            channels=CHANNELS,
            dtype="int16",
            device=MICROPHONE,
            blocksize=frames_per_chunk
        ) as stream:
            noise_samples = []
            calibration_until = time.monotonic() + 0.35
            while time.monotonic() < calibration_until:
                data, overflowed = stream.read(frames_per_chunk)
                samples = data[:, 0].astype(np.float32)
                noise_samples.append(float(np.sqrt(np.mean(samples * samples))))

            noise_floor = float(np.median(noise_samples)) if noise_samples else 100.0
            # Wake-word listening needs to be more sensitive than normal
            # command listening. The old 450 / 2.2x threshold could miss
            # a quiet "Hey AURA" even though normal commands worked.
            if wake_mode:
                threshold = max(260.0, noise_floor * 1.65)
            else:
                threshold = max(450.0, noise_floor * 2.2)

            pre_roll = deque(maxlen=pre_roll_chunks)
            captured = []
            speech_started = False
            speech_start_time = None
            last_voice_time = None
            deadline = time.monotonic() + max_seconds
            wait_seconds = WAKE_WAIT_FOR_SPEECH_SECONDS if wake_mode else WAIT_FOR_SPEECH_SECONDS
            wait_deadline = time.monotonic() + wait_seconds

            while time.monotonic() < deadline:
                data, overflowed = stream.read(frames_per_chunk)
                chunk = data[:, 0].astype(np.int16)
                samples = chunk.astype(np.float32)
                rms = float(np.sqrt(np.mean(samples * samples)))
                now = time.monotonic()
                is_speech = rms >= threshold

                if not speech_started:
                    pre_roll.append(chunk.copy())
                    if is_speech:
                        speech_started = True
                        speech_start_time = now
                        last_voice_time = now
                        captured.extend(list(pre_roll))
                        pre_roll.clear()
                        print("🗣️ Speech detected")
                    elif now >= wait_deadline:
                        print("⏱️ No speech detected")
                        return ""
                else:
                    captured.append(chunk.copy())
                    if is_speech:
                        last_voice_time = now
                    elif (
                        last_voice_time is not None
                        and now - last_voice_time >= SILENCE_SECONDS
                        and now - speech_start_time >= MIN_SPEECH_SECONDS
                    ):
                        print("🤫 End of speech detected")
                        break

        if not captured:
            return ""

        audio = np.concatenate(captured)

        temp = tempfile.NamedTemporaryFile(suffix=".wav", delete=False)
        filename = temp.name
        temp.close()

        with wave.open(filename, "wb") as file:
            file.setnchannels(CHANNELS)
            file.setsampwidth(2)
            file.setframerate(SAMPLE_RATE)
            file.writeframes(audio.tobytes())

        with sr.AudioFile(filename) as source:
            recorded = recognizer.record(source)

        print("🧠 Converting speech to text...")
        text, detected_language = recognize_multilingual(recorded, wake_mode=wake_mode)
        if not text:
            print("❌ I couldn't understand that.")
            return ""

        print(f"🗣️ Heard: {text}")
        print(f"🌍 Detected language: {detected_language}")
        return text

    except Exception as e:
        print(f"❌ MICROPHONE ERROR: {e}")
        try:
            sd.stop()
        except Exception:
            pass
        return ""
    finally:
        if filename:
            try:
                os.remove(filename)
            except Exception:
                pass


# =========================================================
# VOICE SYSTEM
# =========================================================

def voice_loop():

    global waiting_for_command

    while running:

        # =================================================
        # MODE 1: WAITING FOR "AURA"
        # =================================================

        if not waiting_for_command:

            set_status("Listening for AURA...")

            spoken = record_microphone(WAKE_MAX_SECONDS, wake_mode=True)

            if not spoken:
                continue

            lower = spoken.lower().strip()
            normalized = re.sub(r"[^a-z0-9\s]", " ", lower)
            normalized = re.sub(r"\s+", " ", normalized).strip()

            # Google STT can occasionally return small variations of
            # "AURA". Accept the exact word plus a few close STT spellings.
            wake_tokens = normalized.split()
            has_wake_word = bool(re.search(r"\baura\b", normalized))
            if not has_wake_word:
                for token in wake_tokens:
                    if 2 <= len(token) <= 8 and SequenceMatcher(None, token, "aura").ratio() >= 0.72:
                        has_wake_word = True
                        break

            if has_wake_word:

                command = re.sub(
                    r"\b(?:hey\s+|okay\s+|ok\s+)?aura\b",
                    "",
                    spoken,
                    flags=re.IGNORECASE
                ).strip()

                # "Hey AURA"
                if not command:

                    waiting_for_command = True

                    response = "Yes, I'm listening."

                    add_message("AURA", response, "aura")
                    speak(response)

                    # IMPORTANT:
                    # Do not start recording while AURA is speaking.
                    set_status("Listening...")
                    continue

                # "Hey AURA, what is Python?"
                waiting_for_command = True

                # Process in THIS voice thread.
                # This prevents AURA from listening to its own voice
                # while it is thinking/speaking.
                process_command(command)

                # process_command keeps waiting_for_command=True.

        # =================================================
        # MODE 2: AURA IS ACTIVATED
        # =================================================

        else:

            set_status("Listening...")

            # Listen for the next question WITHOUT requiring "AURA".
            command = record_microphone(COMMAND_MAX_SECONDS)

            if not command:
                continue

            lower = command.lower().strip()

            sleep_words = [
                "go to sleep",
                "go sleep",
                "sleep aura",
                "stop listening",
                "stop listening aura",
                "deactivate",
                "deactivate aura"
            ]

            if any(word in lower for word in sleep_words):

                waiting_for_command = False

                response = "Okay. I'll wait for you to say AURA."

                add_message("AURA", response, "aura")
                speak(response)

                set_status("Listening for AURA...")
                continue

            # Process the next command directly.
            # After answering, process_command sets
            # waiting_for_command=True again.
            process_command(command)


# =========================================================
# TEXT INPUT
# =========================================================

def send_text():
    global history_index
    text = input_box.get().strip()
    if not text or text == "Message AURA…":
        return
    if not input_history or input_history[-1] != text:
        input_history.append(text)
    history_index = -1
    input_box.delete(0, tk.END)
    input_box.config(fg=WHITE)
    threading.Thread(target=process_command, args=(text,), daemon=True).start()


def navigate_history(event):
    global history_index
    if not input_history:
        return "break"
    if event.keysym == "Up":
        history_index = min(history_index + 1, len(input_history) - 1)
    else:
        history_index -= 1
        if history_index < 0:
            history_index = -1
            input_box.delete(0, tk.END)
            return "break"
    input_box.delete(0, tk.END)
    input_box.insert(0, input_history[-1 - history_index])
    return "break"


def clear_chat():
    chat.delete("1.0", tk.END)
    add_message("AURA", "Chat cleared. Say 'Hey AURA' or type a question below.", "aura")


composer_card = tk.Frame(composer, bg=PANEL, highlightbackground=BORDER, highlightthickness=1)
composer_card.grid(row=0, column=0, sticky="ew")
composer_card.grid_columnconfigure(0, weight=1)

input_box = tk.Entry(
    composer_card, font=("Segoe UI", 11), bg="#080808", fg=WHITE,
    insertbackground=ACCENT, relief="flat", bd=0
)
input_box.grid(row=0, column=0, sticky="ew", padx=(16, 8), pady=14, ipady=4)
input_box.insert(0, "Message AURA…")
input_box.config(fg="#68616F")

def clear_placeholder(event=None):
    if input_box.get() == "Message AURA…":
        input_box.delete(0, tk.END)
        input_box.config(fg=WHITE)

def restore_placeholder(event=None):
    if not input_box.get().strip():
        input_box.insert(0, "Message AURA…")
        input_box.config(fg="#68616F")

input_box.bind("<FocusIn>", clear_placeholder)
input_box.bind("<FocusOut>", restore_placeholder)
input_box.bind("<Return>", lambda event: send_text())
input_box.bind("<Up>", navigate_history)
input_box.bind("<Down>", navigate_history)

send_button = tk.Button(
    composer_card, text="Send  ↑", command=send_text,
    font=("Segoe UI", 9, "bold"), bg=ACCENT, fg="#FFFFFF",
    activebackground=ACCENT_HOVER, activeforeground="#FFFFFF",
    relief="flat", bd=0, padx=17, pady=9, cursor="hand2"
)
send_button.grid(row=0, column=1, padx=(0, 10), pady=8)

composer_hint = tk.Label(
    composer, text="Enter to send  ·  Say “Hey AURA” for voice control",
    font=("Segoe UI", 8), fg=GREY, bg=BG
)
composer_hint.grid(row=1, column=0, sticky="w", pady=(7, 0))

clear_button = tk.Button(
    header, text="Clear chat", command=lambda: clear_chat(),
    bg=BG, fg=GREY, activebackground="#17101F",
    activeforeground=ACCENT, relief="flat", borderwidth=0,
    font=("Segoe UI", 9), cursor="hand2"
)
clear_button.pack(side="right", padx=(0, 8))


# =========================================================
# WELCOME
# =========================================================

welcome = (
    "AURA is online. "
    "Say 'Hey AURA' or type a question below."
)

add_message(
    "AURA",
    welcome,
    "aura"
)


# =========================================================
# START
# =========================================================

def start():

    # Preload Qwen in the background; voice commands stay responsive.
    threading.Thread(target=warm_up_ai, daemon=True).start()

    threading.Thread(
        target=voice_loop,
        daemon=True
    ).start()


# =========================================================
# SHUTDOWN
# =========================================================

def shutdown():

    global running

    running = False
    try:
        sd.stop()
    except Exception:
        pass
    try:
        root.destroy()
    except Exception:
        pass


# =========================================================
# RUN
# =========================================================

start()

root.mainloop()