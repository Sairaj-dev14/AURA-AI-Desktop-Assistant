"""aura_tables.py - lookup tables shared by the router and the action layer."""

SITES = {
    "chatgpt": "https://chatgpt.com/", "claude": "https://claude.ai/", "gemini": "https://gemini.google.com/",
    "perplexity": "https://www.perplexity.ai/", "gmail": "https://mail.google.com/",
    "youtube": "https://www.youtube.com/", "youtube music": "https://music.youtube.com/",
    "github": "https://github.com/", "google": "https://www.google.com/",
    "google drive": "https://drive.google.com/", "drive": "https://drive.google.com/",
    "google docs": "https://docs.google.com/", "google sheets": "https://sheets.google.com/",
    "google slides": "https://slides.google.com/", "google calendar": "https://calendar.google.com/",
    "calendar": "https://calendar.google.com/", "google maps": "https://maps.google.com/",
    "maps": "https://maps.google.com/", "google translate": "https://translate.google.com/",
    "translate": "https://translate.google.com/", "instagram": "https://www.instagram.com/",
    "facebook": "https://www.facebook.com/", "linkedin": "https://www.linkedin.com/",
    "reddit": "https://www.reddit.com/", "twitter": "https://x.com/", "x": "https://x.com/",
    "whatsapp web": "https://web.whatsapp.com/", "telegram web": "https://web.telegram.org/",
    "spotify web": "https://open.spotify.com/", "netflix": "https://www.netflix.com/",
    "amazon": "https://www.amazon.in/", "flipkart": "https://www.flipkart.com/",
    "wikipedia": "https://en.wikipedia.org/", "stackoverflow": "https://stackoverflow.com/",
    "stack overflow": "https://stackoverflow.com/", "notion": "https://www.notion.so/",
    "canva": "https://www.canva.com/", "figma": "https://www.figma.com/",
    "leetcode": "https://leetcode.com/", "kaggle": "https://www.kaggle.com/",
    "coursera": "https://www.coursera.org/", "udemy": "https://www.udemy.com/",
    "outlook": "https://outlook.live.com/", "onedrive": "https://onedrive.live.com/",
    "ollama": "https://ollama.com/", "huggingface": "https://huggingface.co/",
    "hugging face": "https://huggingface.co/", "pinterest": "https://www.pinterest.com/",
}

# search templates ({q} is url-quoted). Keys are the spoken site names.
SEARCH = {
    "google": "https://www.google.com/search?q={q}",
    "youtube": "https://www.youtube.com/results?search_query={q}",
    "wikipedia": "https://en.wikipedia.org/w/index.php?search={q}",
    "amazon": "https://www.amazon.in/s?k={q}",
    "flipkart": "https://www.flipkart.com/search?q={q}",
    "github": "https://github.com/search?q={q}",
    "reddit": "https://www.reddit.com/search/?q={q}",
    "maps": "https://www.google.com/maps/search/{q}",
    "stackoverflow": "https://stackoverflow.com/search?q={q}",
    "spotify": "https://open.spotify.com/search/{q}",
    "linkedin": "https://www.linkedin.com/search/results/all/?keywords={q}",
    "twitter": "https://x.com/search?q={q}",
    "imdb": "https://www.imdb.com/find/?q={q}",
    "pinterest": "https://www.pinterest.com/search/pins/?q={q}",
    "bing": "https://www.bing.com/search?q={q}",
    "duckduckgo": "https://duckduckgo.com/?q={q}",
    "chatgpt": "https://chatgpt.com/?q={q}",
    "perplexity": "https://www.perplexity.ai/search?q={q}",
}
SITE_ALIASES = {"google maps": "maps", "stack overflow": "stackoverflow", "youtube music": "youtube",
                "x": "twitter", "duck duck go": "duckduckgo"}
SEARCH_SITE_WORDS = ("youtube|google maps|google|wikipedia|amazon|flipkart|github|reddit|maps|stack ?overflow|"
                     "spotify|linkedin|twitter|imdb|pinterest|bing|duck ?duck ?go|chatgpt|perplexity")

# Known Windows folders: shell: names work even when Documents/Desktop live in OneDrive.
FOLDERS = {
    "downloads": "shell:Downloads", "download": "shell:Downloads",
    "documents": "shell:Personal", "document": "shell:Personal",
    "desktop": "shell:Desktop", "pictures": "shell:My Pictures", "photos": "shell:My Pictures",
    "picture": "shell:My Pictures", "videos": "shell:My Video", "video": "shell:My Video",
    "music": "shell:My Music", "gallery": "shell:Gallery", "recycle bin": "shell:RecycleBinFolder",
    "trash": "shell:RecycleBinFolder", "this pc": "shell:MyComputerFolder", "my computer": "shell:MyComputerFolder",
    "screenshots": "shell:My Pictures\\Screenshots", "onedrive": "shell:OneDrive",
}

SETTINGS = {
    "settings": "ms-settings:", "wifi": "ms-settings:network-wifi", "wi-fi": "ms-settings:network-wifi",
    "network": "ms-settings:network", "bluetooth": "ms-settings:bluetooth", "display": "ms-settings:display",
    "sound": "ms-settings:sound", "volume": "ms-settings:sound", "apps": "ms-settings:appsfeatures",
    "windows update": "ms-settings:windowsupdate", "update": "ms-settings:windowsupdate",
    "personalization": "ms-settings:personalization", "storage": "ms-settings:storagesense",
    "battery": "ms-settings:batterysaver", "privacy": "ms-settings:privacy",
    "notifications": "ms-settings:notifications", "accounts": "ms-settings:yourinfo",
    "date and time": "ms-settings:dateandtime", "time": "ms-settings:dateandtime",
    "language": "ms-settings:regionlanguage", "default apps": "ms-settings:defaultapps",
    "night light": "ms-settings:nightlight", "keyboard": "ms-settings:keyboard", "mouse": "ms-settings:mousetouchpad",
    "wallpaper": "ms-settings:personalization-background", "power": "ms-settings:powersleep",
}

# Executables the OS can launch directly.
BUILTIN = {
    "calculator": "calc.exe", "calc": "calc.exe", "notepad": "notepad.exe", "paint": "mspaint.exe",
    "task manager": "taskmgr.exe", "command prompt": "cmd.exe", "cmd": "cmd.exe",
    "powershell": "powershell.exe", "snipping tool": "snippingtool.exe", "control panel": "control.exe",
    "file explorer": "explorer.exe", "explorer": "explorer.exe", "windows explorer": "explorer.exe",
    "device manager": "devmgmt.msc", "disk management": "diskmgmt.msc", "services": "services.msc",
    "windows terminal": "wt.exe", "terminal": "wt.exe", "character map": "charmap.exe",
    "registry editor": "regedit.exe", "system information": "msinfo32.exe", "resource monitor": "resmon.exe",
}

# spoken name -> name to look for in the Start-menu index
APP_ALIASES = {
    "vscode": "visual studio code", "code": "visual studio code", "vs": "visual studio",
    "chrome": "google chrome", "edge": "microsoft edge", "word": "word", "excel": "excel",
    "powerpoint": "powerpoint", "teams": "microsoft teams", "onenote": "onenote",
    "whatsapp": "whatsapp", "telegram": "telegram", "discord": "discord", "spotify": "spotify",
    "vlc": "vlc media player", "obs": "obs studio", "steam": "steam", "brave": "brave",
    "firefox": "firefox", "photoshop": "photoshop", "premiere": "premiere", "zoom": "zoom",
    "postman": "postman", "docker": "docker desktop", "git bash": "git bash", "pycharm": "pycharm",
    "android studio": "android studio", "arduino": "arduino ide", "matlab": "matlab",
    "ollama": "ollama", "photos": "photos", "camera": "camera", "clock": "clock", "store": "microsoft store",
    "mail": "mail", "weather": "weather", "maps": "maps", "movies": "movies & tv", "xbox": "xbox",
}

BROWSER_EXES = {"chrome": "chrome.exe", "google chrome": "chrome.exe", "edge": "msedge.exe",
                "microsoft edge": "msedge.exe", "firefox": "firefox.exe", "brave": "brave.exe"}
