"""aura_comms.py - contacts + mail / WhatsApp / call helpers (pure, testable).

Contacts live in aura_data/contacts.json:
    {"mom": {"phone": "+919876543210", "email": "mom@gmail.com"}, "rahul": {...}}
"""
import difflib
import json
import os
import re
from urllib.parse import quote

import aura_config as cfg

PATH = cfg.DATA / "contacts.json"
COUNTRY = os.getenv("AURA_COUNTRY_CODE", "91")          # used when a number has no +country code
USER_NAME = os.getenv("AURA_USER_NAME", "Sairaj")      # sign-off on drafted emails

_EXAMPLE = {"example person": {"phone": "+911234567890", "email": "person@example.com"}}


def _load():
    try:
        return json.loads(PATH.read_text(encoding="utf-8"))
    except Exception:
        return {}


def ensure_file():
    if not PATH.exists():
        PATH.write_text(json.dumps(_EXAMPLE, indent=2), encoding="utf-8")


def norm_phone(s):
    digits = re.sub(r"\D", "", s or "")
    if not digits:
        return ""
    if (s or "").strip().startswith("+"):
        return "+" + digits
    digits = digits.lstrip("0") if len(digits) > 10 else digits
    return ("+" + COUNTRY + digits) if len(digits) == 10 else "+" + digits


def _spoken_email(s):
    s = s.strip().lower()
    s = re.sub(r"\s+at(?: the rate(?: of)?)?\s+", "@", s)
    s = re.sub(r"\s+dot\s+", ".", s)
    return s.replace(" ", "")


def find(name, strict=False):
    """-> {'name','phone','email'} | None.  Accepts a contact name, a raw email or a raw phone number."""
    n = re.sub(r"^(?:my|the)\s+", "", (name or "").strip().lower())
    if not n:
        return None
    if "@" in _spoken_email(n) and re.fullmatch(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+", _spoken_email(n)):
        return {"name": n, "phone": "", "email": _spoken_email(n)}
    if re.fullmatch(r"[+\d][\d\s-]{7,}", n):
        return {"name": n, "phone": norm_phone(n), "email": ""}
    book = {k.lower(): v for k, v in _load().items() if not k.startswith("_")}
    hit = n if n in book else None
    if not hit and not strict:
        starts = [k for k in book if k.split()[0] == n.split()[0] or k.startswith(n)]
        hit = starts[0] if len(starts) == 1 else None
    if not hit and not strict:
        close = difflib.get_close_matches(n, list(book), n=1, cutoff=0.7)
        hit = close[0] if close else None
    if not hit:
        return None
    v = book[hit]
    return {"name": hit, "phone": norm_phone(v.get("phone", "")), "email": v.get("email", "")}


def add(name, phone="", email=""):
    book = _load()
    book.pop("example person", None)
    cur = book.get(name.lower(), {})
    if phone:
        cur["phone"] = norm_phone(phone)
    if email:
        cur["email"] = _spoken_email(email)
    book[name.lower()] = cur
    PATH.write_text(json.dumps(book, indent=2), encoding="utf-8")


def split_name_text(rest):
    """'mom i am coming home' -> ('mom', 'i am coming home') using the contact book (longest name first)."""
    words = rest.split()
    for n in (3, 2, 1):
        if len(words) > n and find(" ".join(words[:n]), strict=True):
            return " ".join(words[:n]), " ".join(words[n:])
    return (words[0], " ".join(words[1:])) if words else ("", "")


def gmail_url(to, subject="", body=""):
    return "https://mail.google.com/mail/?view=cm&fs=1&to=%s&su=%s&body=%s" % (quote(to), quote(subject), quote(body))


def whatsapp_url(phone, text=""):
    return "whatsapp://send?phone=%s&text=%s" % (phone.lstrip("+"), quote(text))


def parse_draft(text):
    """LLM output 'SUBJECT: ...\\n<body>' -> (subject, body)."""
    text = text.strip()
    m = re.match(r"\s*subject\s*:\s*(.+?)\s*\n+(.*)", text, re.I | re.S)
    if m:
        return m.group(1).strip().strip('"'), m.group(2).strip()
    first, _, rest = text.partition("\n")
    return first[:70].strip(), (rest.strip() or text)
