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
    return {"name": hit, "phone": norm_phone(v.get("phone", "")), "email": v.get("email", ""), "instagram": v.get("instagram", "")}


def add(name, phone="", email="", instagram=""):
    book = _load()
    book.pop("example person", None)
    cur = book.get(name.lower(), {})
    if phone:
        cur["phone"] = norm_phone(phone)
    if email:
        cur["email"] = _spoken_email(email)
    if instagram:
        cur["instagram"] = instagram.strip().lstrip("@").replace(" ", "")
    book[name.lower()] = cur
    PATH.write_text(json.dumps(book, indent=2), encoding="utf-8")


def ig_handle(who):
    """Contact name or a raw @handle -> instagram username ('' if unknown)."""
    c = find(who)
    if c and c.get("instagram"):
        return c["instagram"]
    w = (who or "").strip().lstrip("@").replace(" ", "").lower()
    return w if re.fullmatch(r"[a-z0-9._]{2,30}", w) and (who or "").strip().startswith("@") else ""


def ig_url(handle):
    return "https://ig.me/m/" + quote(handle)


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


# ---------------------------------------------------------------- import from your phone / Google contacts
import csv
from pathlib import Path


def _parse_vcf(text):
    out = []
    for card in re.split(r"(?i)BEGIN:VCARD", text)[1:]:
        card = re.sub(r"\r?\n[ \t]", "", card)                               # unfold long lines
        name, phone, email = "", "", ""
        for ln in card.splitlines():
            k, _, v = ln.partition(":")
            key = k.split(";")[0].upper()
            if key == "FN" and not name:
                name = v.strip()
            elif key == "N" and not name:
                a = v.split(";")
                name = ((a[1] if len(a) > 1 else "") + " " + a[0]).strip()
            elif key == "TEL" and not phone:
                phone = v.strip()
            elif key == "EMAIL" and not email:
                email = v.strip()
        out.append((name, phone, email))
    return out


def _parse_csv(path):
    out = []
    with open(path, newline="", encoding="utf-8-sig", errors="ignore") as f:
        for r in csv.DictReader(f):
            low = {(k or "").strip().lower(): (v or "").strip() for k, v in r.items()}
            name = low.get("name") or (low.get("first name", "") + " " + low.get("last name", "")).strip() or low.get("given name", "") + " " + low.get("family name", "")
            phone = next((low[k] for k in low if ("phone" in k and "value" in k or k in ("phone", "mobile", "phone 1 - value", "mobile phone")) and low[k]), "")
            email = next((low[k] for k in low if ("e-mail" in k or "email" in k) and "value" in k or k == "email"), "")
            out.append((name.strip(), phone.split(":::")[0].strip(), email.split(":::")[0].strip()))
    return out


def import_file(path):
    """Read a .vcf or Google/Outlook .csv export into contacts.json. Returns how many were saved."""
    path = Path(path)
    rows = _parse_vcf(path.read_text(encoding="utf-8", errors="ignore")) if path.suffix.lower() == ".vcf" else _parse_csv(path)
    book = _load()
    book.pop("example person", None)
    n = 0
    for name, phone, email in rows:
        name = re.sub(r"\s+", " ", name).strip().lower()
        if not name or not (phone or email):
            continue
        cur = book.get(name, {})
        if phone and not cur.get("phone"):
            cur["phone"] = norm_phone(phone)
        if email and not cur.get("email"):
            cur["email"] = email.lower()
        book[name] = cur
        n += 1
    PATH.write_text(json.dumps(book, indent=2), encoding="utf-8")
    return n


def find_exports():
    home = Path.home()
    dirs = [home / "Downloads", home / "Desktop", home / "Documents", home / "OneDrive" / "Desktop", home / "OneDrive" / "Documents", cfg.DATA / "import"]
    hits = []
    for d in dirs:
        try:
            for f in list(d.glob("*.vcf")) + list(d.glob("*contacts*.csv")) + list(d.glob("*Contacts*.csv")):
                hits.append(f)
        except Exception:
            pass
    return sorted(set(hits), key=lambda f: f.stat().st_mtime, reverse=True)


def sync():
    """Import every new/changed export found; returns (files, contacts)."""
    seen = {}
    try:
        seen = json.loads((cfg.DATA / "contacts_seen.json").read_text())
    except Exception:
        pass
    files = total = 0
    for f in find_exports()[:6]:
        m = str(f.stat().st_mtime)
        if seen.get(str(f)) == m:
            continue
        try:
            total += import_file(f)
            files += 1
            seen[str(f)] = m
        except Exception as e:
            print("contacts import failed:", f.name, repr(e)[:60])
    (cfg.DATA / "contacts_seen.json").write_text(json.dumps(seen))
    return files, total
