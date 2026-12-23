"""Example AURA plugin. Copy this file, rename it, and add your own phrases.
Each entry: (regex that must match the WHOLE sentence, handler(match, ctx) -> reply).
Handlers can return a string, a list of strings (random pick) or None to let AURA keep looking."""
PATTERNS = [
    (r"what(?:'s| is) your favou?rite colou?r", lambda m, ctx: ["Electric blue, obviously.", "Probably cyan. It matches my UI!"]),
    (r"(?:good luck|wish me luck)", lambda m, ctx: "You've got this! Go crush it."),
]
