"""aura_mail.py - real email for AURA: send and read through Gmail with an App Password (no browser clicking).

.env:  GMAIL_ADDRESS=you@gmail.com     GMAIL_APP_PASSWORD=abcd efgh ijkl mnop
Get the app password: Google Account > Security > 2-Step Verification (turn on) > App passwords > create one named AURA.
"""
import email
import email.header
import email.utils
import imaplib
import os
import re
import smtplib
from email.message import EmailMessage

import aura_config  # noqa: F401  (loads .env)


def _creds():
    return os.getenv("GMAIL_ADDRESS", "").strip(), re.sub(r"\s+", "", os.getenv("GMAIL_APP_PASSWORD", ""))


def configured():
    a, p = _creds()
    return bool(a and p)


def send(to, subject, body, sender_name="", reply_to_msg=None, attachments=None):
    addr, pw = _creds()
    m = EmailMessage()
    m["From"] = email.utils.formataddr((sender_name, addr)) if sender_name else addr
    m["To"] = to
    m["Subject"] = subject
    m["Date"] = email.utils.formatdate(localtime=True)
    if reply_to_msg:
        if reply_to_msg.get("Message-ID"):
            m["In-Reply-To"] = reply_to_msg["Message-ID"]
            m["References"] = reply_to_msg["Message-ID"]
    m.set_content(body)
    for path in attachments or []:
        import mimetypes
        ctype = mimetypes.guess_type(path)[0] or "application/octet-stream"
        with open(path, "rb") as f:
            m.add_attachment(f.read(), maintype=ctype.split("/")[0], subtype=ctype.split("/")[1], filename=os.path.basename(path))
    with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=20) as s:
        s.login(addr, pw)
        s.send_message(m)


def _dec(v):
    try:
        return str(email.header.make_header(email.header.decode_header(v or "")))
    except Exception:
        return v or ""


def _body(msg, limit=2500):
    text = ""
    if msg.is_multipart():
        for part in msg.walk():
            if part.get_content_type() == "text/plain" and "attachment" not in str(part.get("Content-Disposition", "")):
                text = part.get_payload(decode=True).decode(part.get_content_charset() or "utf-8", "replace")
                break
    else:
        text = (msg.get_payload(decode=True) or b"").decode(msg.get_content_charset() or "utf-8", "replace")
    text = re.sub(r"\n>.*", "", text)                      # drop quoted replies
    return re.sub(r"\s+", " ", text).strip()[:limit]


def _connect():
    addr, pw = _creds()
    M = imaplib.IMAP4_SSL("imap.gmail.com", timeout=20)
    M.login(addr, pw)
    M.select("INBOX", readonly=True)                       # read-only: checking mail never marks it as read
    return M


def unread(n=6):
    """-> (total_unread, [ {from, subject, date} ... newest first ])"""
    M = _connect()
    try:
        typ, data = M.search(None, "UNSEEN")
        ids = data[0].split()
        out = []
        for i in reversed(ids[-n:]):
            typ, d = M.fetch(i, "(BODY.PEEK[HEADER.FIELDS (FROM SUBJECT DATE)])")
            h = email.message_from_bytes(d[0][1])
            name, adr = email.utils.parseaddr(_dec(h.get("From")))
            out.append({"from": name or adr, "email": adr, "subject": _dec(h.get("Subject")), "date": h.get("Date", "")})
        return len(ids), out
    finally:
        try:
            M.logout()
        except Exception:
            pass


def latest_from(who, want_body=True):
    """Newest mail whose sender matches `who` (name or address) -> dict or None."""
    M = _connect()
    try:
        for crit in ('FROM "%s"' % who.replace('"', ""),):
            typ, data = M.search(None, crit)
            ids = data[0].split()
            if ids:
                typ, d = M.fetch(ids[-1], "(BODY.PEEK[])")
                msg = email.message_from_bytes(d[0][1])
                name, adr = email.utils.parseaddr(_dec(msg.get("From")))
                return {"from": name or adr, "email": adr, "subject": _dec(msg.get("Subject")), "date": msg.get("Date", ""),
                        "body": _body(msg) if want_body else "", "msg": msg}
        return None
    finally:
        try:
            M.logout()
        except Exception:
            pass
