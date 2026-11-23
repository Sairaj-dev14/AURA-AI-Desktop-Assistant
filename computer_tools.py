"""
AURA COMPUTER TOOLS
Standalone Windows computer-control module.

This module must NOT import AURA_BLACK_NEURAL_UI.py
or import itself.
"""

import os
import re
import sys
import shutil
import platform
import subprocess
import webbrowser
from pathlib import Path
from urllib.parse import quote_plus
from datetime import datetime


# =========================================================
# CONFIGURATION
# =========================================================

PROJECT_DIR = Path(
    r"C:\Users\sairaj\OneDrive\Documents\AURA-AI"
)

DOCUMENTS_DIR = Path.home() / "Documents"

CREATED_FILES_DIR = DOCUMENTS_DIR / "AURA_Created"


# =========================================================
# OPTIONAL DEPENDENCIES
# =========================================================

try:
    import pyautogui
    PYAUTOGUI_AVAILABLE = True
except ImportError:
    pyautogui = None
    PYAUTOGUI_AVAILABLE = False


try:
    import psutil
    PSUTIL_AVAILABLE = True
except ImportError:
    psutil = None
    PSUTIL_AVAILABLE = False


# =========================================================
# SYSTEM INFORMATION
# =========================================================

def battery_status():

    if not PSUTIL_AVAILABLE:
        return "Battery information unavailable. Install psutil."

    try:
        battery = psutil.sensors_battery()

        if battery is None:
            return "No battery detected."

        percentage = battery.percent

        charging = (
            "Charging"
            if battery.power_plugged
            else "Not charging"
        )

        return (
            f"Battery: {percentage}%\n"
            f"Status: {charging}"
        )

    except Exception as error:
        return f"Battery error: {error}"


def system_status():

    try:
        information = [
            f"Operating System: {platform.system()}",
            f"OS Version: {platform.version()}",
            f"Computer: {platform.node()}",
            f"Processor: {platform.processor()}",
            f"Python: {platform.python_version()}",
        ]

        if PSUTIL_AVAILABLE:

            information.extend([
                f"CPU Usage: {psutil.cpu_percent(interval=0.5)}%",
                f"RAM Usage: {psutil.virtual_memory().percent}%",
                f"Available RAM: "
                f"{round(psutil.virtual_memory().available / (1024 ** 3), 2)} GB",
            ])

        return "\n".join(information)

    except Exception as error:
        return f"System information error: {error}"


# =========================================================
# APPLICATION CONTROL
# =========================================================

APP_COMMANDS = {

    "calculator": ["calc.exe"],

    "notepad": ["notepad.exe"],

    "paint": ["mspaint.exe"],

    "file explorer": ["explorer.exe"],

    "explorer": ["explorer.exe"],

    "task manager": ["taskmgr.exe"],

    "settings": ["cmd", "/c", "start", "ms-settings:"],

    "command prompt": ["cmd.exe"],

    "cmd": ["cmd.exe"],

    "powershell": ["powershell.exe"],

}


def open_target(target):

    target = str(target).lower().strip()

    if target not in APP_COMMANDS:
        return f"I don't recognize the application: {target}"

    try:

        subprocess.Popen(
            APP_COMMANDS[target],
            shell=False
        )

        return f"Opening {target}."

    except Exception as error:
        return f"Could not open {target}: {error}"


# =========================================================
# FOLDER CONTROL
# =========================================================

FOLDER_PATHS = {

    "desktop": Path.home() / "Desktop",

    "documents": Path.home() / "Documents",

    "downloads": Path.home() / "Downloads",

    "pictures": Path.home() / "Pictures",

    "videos": Path.home() / "Videos",

    "music": Path.home() / "Music",

}


def open_folder(folder):

    folder = str(folder).lower().strip()

    path = FOLDER_PATHS.get(folder)

    if path is None:
        return f"Unknown folder: {folder}"

    if not path.exists():
        return f"Folder does not exist: {path}"

    try:

        os.startfile(str(path))

        return f"Opening {folder} folder."

    except Exception as error:
        return f"Could not open folder: {error}"


# =========================================================
# WEB SEARCH
# =========================================================

def search_web(query):

    query = str(query).strip()

    if not query:
        return "Please provide something to search."

    try:

        url = (
            "https://www.google.com/search?q="
            + quote_plus(query)
        )

        webbrowser.open(url)

        return f"Searching the web for: {query}"

    except Exception as error:
        return f"Search error: {error}"


# =========================================================
# EMAIL DRAFTING
# =========================================================

def draft_email(
    recipient="",
    subject="",
    body="",
    *args,
    **kwargs
):

    """
    Creates an email draft as text.
    Does NOT send emails.
    """

    recipient = str(recipient or "").strip()
    subject = str(subject or "").strip()
    body = str(body or "").strip()

    draft = (
        "EMAIL DRAFT\n"
        "------------------------------\n"
        f"To: {recipient}\n"
        f"Subject: {subject}\n\n"
        f"{body}\n"
        "------------------------------"
    )

    return draft


# =========================================================
# FILE CREATION
# =========================================================

def create_file(
    filename="",
    content="",
    folder=None,
    *args,
    **kwargs
):

    """
    Creates a text file without overwriting existing files.
    """

    filename = str(filename).strip()

    if not filename:
        return "Please provide a filename."

    # Prevent path traversal and invalid filenames.
    filename = Path(filename).name

    if not filename:
        return "Invalid filename."

    if not Path(filename).suffix:
        filename += ".txt"

    try:

        destination = (
            Path(folder)
            if folder
            else CREATED_FILES_DIR
        )

        destination.mkdir(
            parents=True,
            exist_ok=True
        )

        file_path = destination / filename

        if file_path.exists():
            return (
                "A file with that name already exists. "
                "I did not overwrite it."
            )

        file_path.write_text(
            str(content),
            encoding="utf-8"
        )

        return f"File created successfully: {file_path}"

    except Exception as error:
        return f"File creation error: {error}"


# =========================================================
# WINDOW CONTROL
# =========================================================

def close_current_window(action="window"):

    if not PYAUTOGUI_AVAILABLE:
        return "Computer control requires pyautogui."

    action = str(action).lower().strip()

    try:

        if action in {"page", "tab"}:

            pyautogui.hotkey("ctrl", "w")

            return "Closed the current tab."

        elif action == "window":

            pyautogui.hotkey("alt", "f4")

            return "Sent the close-window command."

        elif action == "all_tabs":

            return (
                "Closing all tabs is disabled to prevent "
                "accidental loss of open work. "
                "Close tabs individually."
            )

        return f"Unknown close action: {action}"

    except Exception as error:
        return f"Window control error: {error}"


# =========================================================
# BROWSER CONTROL
# =========================================================

def browser_control(action):

    if not PYAUTOGUI_AVAILABLE:
        return "Browser control requires pyautogui."

    action = str(action).lower().strip()

    shortcuts = {

        "new_tab": ("ctrl", "t"),

        "next_tab": ("ctrl", "tab"),

        "previous_tab": ("ctrl", "shift", "tab"),

        "close_tab": ("ctrl", "w"),

        "address_bar": ("ctrl", "l"),

        "close_window": ("alt", "f4"),

    }

    if action not in shortcuts:
        return f"Unknown browser action: {action}"

    try:

        pyautogui.hotkey(*shortcuts[action])

        return f"Browser action completed: {action}"

    except Exception as error:
        return f"Browser control error: {error}"


# =========================================================
# SCROLL CONTROL
# =========================================================

def scroll_screen(direction="down", steps=5):

    if not PYAUTOGUI_AVAILABLE:
        return "Scrolling requires pyautogui."

    direction = str(direction).lower().strip()

    try:

        steps = max(1, min(int(steps), 20))

        if direction == "up":

            pyautogui.scroll(steps)

        elif direction == "down":

            pyautogui.scroll(-steps)

        else:

            return "Direction must be up or down."

        return f"Scrolled {direction}."

    except Exception as error:
        return f"Scrolling error: {error}"


# =========================================================
# WINDOWS SYSTEM LOCATIONS
# =========================================================

SYSTEM_LOCATIONS = {

    "settings": "ms-settings:",

    "display": "ms-settings:display",

    "sound": "ms-settings:sound",

    "bluetooth": "ms-settings:bluetooth",

    "wifi": "ms-settings:network-wifi",

    "network": "ms-settings:network",

    "apps": "ms-settings:appsfeatures",

    "windows update": "ms-settings:windowsupdate",

    "personalization": "ms-settings:personalization",

    "storage": "ms-settings:storagesense",

}


def open_system_location(location):

    location = str(location).lower().strip()

    target = SYSTEM_LOCATIONS.get(location)

    if target is None:
        return f"Unknown Windows location: {location}"

    try:

        subprocess.Popen(
            ["cmd", "/c", "start", "", target],
            shell=False
        )

        return f"Opening Windows {location} settings."

    except Exception as error:
        return f"Could not open settings: {error}"


# =========================================================
# MODULE HEALTH CHECK
# =========================================================

def module_status():

    return {
        "module": "AURA Computer Tools",
        "version": "1.0",
        "platform": platform.system(),
        "pyautogui": PYAUTOGUI_AVAILABLE,
        "psutil": PSUTIL_AVAILABLE,
        "functions": [
            "battery_status",
            "system_status",
            "open_target",
            "open_folder",
            "search_web",
            "draft_email",
            "create_file",
            "close_current_window",
            "browser_control",
            "scroll_screen",
            "open_system_location",
        ]
    }


if __name__ == "__main__":

    import json

    print(
        json.dumps(
            module_status(),
            indent=4
        )
    )

    print("\nAURA Computer Tools loaded successfully.")