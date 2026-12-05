from pathlib import Path
from datetime import datetime
import re
import sys

path = Path("AURA_BLACK_NEURAL_UI.py")
source = path.read_text(encoding="utf-8-sig")

# Backup before making any changes.
backup = path.with_name(
    path.stem + "_backup_" + datetime.now().strftime("%Y%m%d_%H%M%S") + path.suffix
)
backup.write_text(source, encoding="utf-8")

def require_replace(old, new, label):
    global source
    count = source.count(old)
    if count != 1:
        raise RuntimeError(
            f"{label}: expected exactly one match, found {count}. No patch applied."
        )
    source = source.replace(old, new, 1)

# 1. Add pause state.
require_replace(
    "running = True",
    "running = True\nlistening_paused = threading.Event()\ntray_icon = None",
    "Global state"
)

# 2. Closing the window hides it.
protocol_pattern = r'root\.protocol\("WM_DELETE_WINDOW",\s*lambda:\s*shutdown\(\)\)'
source, count = re.subn(
    protocol_pattern,
    'root.protocol("WM_DELETE_WINDOW", lambda: hide_main_window())',
    source,
    count=1
)
if count != 1:
    raise RuntimeError("Could not safely update the window-close handler.")

# 3. Add pause checks to microphone recording.
require_replace(
    "while time.monotonic() < calibration_until:\n"
    "                data, overflowed = stream.read(frames_per_chunk)",
    "while time.monotonic() < calibration_until:\n"
    "                if not running or listening_paused.is_set():\n"
    "                    return \"\"\n"
    "                data, overflowed = stream.read(frames_per_chunk)",
    "Microphone calibration pause"
)

require_replace(
    "while time.monotonic() < deadline:\n"
    "                data, overflowed = stream.read(frames_per_chunk)",
    "while time.monotonic() < deadline:\n"
    "                if not running or listening_paused.is_set():\n"
    "                    return \"\"\n"
    "                data, overflowed = stream.read(frames_per_chunk)",
    "Microphone recording pause"
)

# 4. Make the voice loop respect pause.
voice_pattern = r'(?ms)(^def voice_loop\(\):.*?)(?=^def |\Z)'
match = re.search(voice_pattern, source)
if not match:
    raise RuntimeError("Could not locate voice_loop.")

voice_function = match.group(1)
old_loop = "    while running:\n        try:"
new_loop = (
    "    while running:\n"
    "        if listening_paused.is_set():\n"
    "            time.sleep(0.2)\n"
    "            continue\n"
    "        try:"
)
if voice_function.count(old_loop) != 1:
    raise RuntimeError("Could not safely update voice_loop.")
voice_function = voice_function.replace(old_loop, new_loop, 1)
source = source[:match.start(1)] + voice_function + source[match.end(1):]

# 5. Add tray functionality.
tray_code = r'''
# =========================================================
# AURA SYSTEM TRAY
# =========================================================

def hide_main_window():
    try:
        root.withdraw()
    except Exception as e:
        print("WINDOW HIDE ERROR:", repr(e))


def open_main_window(icon=None, item=None):
    try:
        root.after(0, root.deiconify)
        root.after(50, root.lift)
    except Exception as e:
        print("WINDOW OPEN ERROR:", repr(e))


def pause_listening(icon=None, item=None):
    listening_paused.set()
    try:
        if tray_icon:
            tray_icon.title = "AURA - Listening paused"
    except Exception:
        pass
    try:
        root.after(0, lambda: set_status("Listening paused"))
    except Exception:
        pass
    print("AURA microphone listening paused.")


def resume_listening(icon=None, item=None):
    listening_paused.clear()
    try:
        if tray_icon:
            tray_icon.title = "AURA - Active"
    except Exception:
        pass
    try:
        root.after(0, lambda: set_status("Listening..."))
    except Exception:
        pass
    print("AURA microphone listening resumed.")


def create_tray_icon():
    global tray_icon

    try:
        import pystray
        from PIL import Image, ImageDraw

        image = Image.new("RGBA", (64, 64), (12, 12, 12, 255))
        draw = ImageDraw.Draw(image)
        draw.ellipse((5, 5, 59, 59), fill=(20, 170, 145, 255))
        draw.text((19, 17), "A", fill=(255, 255, 255, 255))

        menu = pystray.Menu(
            pystray.MenuItem("Open AURA", open_main_window),
            pystray.MenuItem("Pause Listening", pause_listening),
            pystray.MenuItem("Resume Listening", resume_listening),
            pystray.MenuItem("Exit AURA", lambda icon, item: shutdown())
        )

        tray_icon = pystray.Icon(
            "AURA",
            image,
            "AURA - Starting",
            menu
        )

        threading.Thread(
            target=tray_icon.run,
            name="AURA-System-Tray",
            daemon=True
        ).start()

        print("AURA system tray started.")

    except Exception as e:
        print("SYSTEM TRAY ERROR:", repr(e))


'''

marker = "# =========================================================\n# START\n# ========================================================="
require_replace(marker, tray_code + marker, "Tray insertion")

# 6. Replace start function.
start_pattern = (
    r'(?ms)^def start\(\):\n.*?'
    r'(?=^# =========================================================\n# SHUTDOWN)'
)
start_replacement = '''def start():
    # Start in background without displaying the main window.
    root.withdraw()

    # Start system tray controls.
    threading.Thread(
        target=create_tray_icon,
        name="AURA-Tray-Setup",
        daemon=True
    ).start()

    # Start Ollama, Qwen and voice initialization.
    threading.Thread(
        target=initialize_local_ai_and_voice,
        name="AURA-AI-Initialization",
        daemon=True
    ).start()


'''
source, count = re.subn(start_pattern, start_replacement, source, count=1)
if count != 1:
    raise RuntimeError("Could not safely replace start().")

# 7. Replace shutdown function.
shutdown_pattern = (
    r'(?ms)^def shutdown\(\):\n.*?'
    r'(?=^# =========================================================\n# RUN)'
)
shutdown_replacement = '''def shutdown():
    global running, tray_icon

    running = False
    listening_paused.set()

    try:
        if tray_icon:
            tray_icon.stop()
    except Exception:
        pass

    try:
        sd.stop()
    except Exception:
        pass

    try:
        if threading.current_thread() is threading.main_thread():
            root.destroy()
        else:
            root.after(0, root.destroy)
    except Exception:
        pass


'''
source, count = re.subn(
    shutdown_pattern,
    shutdown_replacement,
    source,
    count=1
)
if count != 1:
    raise RuntimeError("Could not safely replace shutdown().")

# Write only after every patch has passed validation.
path.write_text(source, encoding="utf-8")

# Syntax check.
import ast
ast.parse(source)

print("\nSUCCESS: AURA background-mode patch applied.")
print("Backup:", backup)
print("Main window: hidden at startup")
print("System tray: enabled")
print("Pause/resume: enabled")
print("Voice engine: existing implementation preserved")
