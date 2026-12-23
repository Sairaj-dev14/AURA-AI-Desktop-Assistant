"""aura_chats.py - saved conversations (the 'Recent' list in the side panel). One small JSON file per chat in aura_data/chats."""
import json
import re
import time
import uuid

import aura_config as cfg

DIR = cfg.DATA / "chats"


def _path(cid):
    return DIR / (re.sub(r"[^\w-]", "", cid) + ".json")


def _title(text):
    t = re.sub(r"\s+", " ", text).strip(" .,!?")
    return (t[:46] + "…") if len(t) > 46 else (t[:1].upper() + t[1:]) or "New chat"


def create(first_user_text):
    DIR.mkdir(exist_ok=True)
    cid = time.strftime("%Y%m%d%H%M%S-") + uuid.uuid4().hex[:6]
    save({"id": cid, "title": _title(first_user_text), "created": time.time(), "updated": time.time(), "messages": []})
    return cid


def load(cid):
    try:
        return json.loads(_path(cid).read_text(encoding="utf-8"))
    except Exception:
        return None


def save(chat):
    try:
        DIR.mkdir(exist_ok=True)
        _path(chat["id"]).write_text(json.dumps(chat, ensure_ascii=False), encoding="utf-8")
    except Exception as e:
        print("could not save chat:", repr(e)[:80])


def append(cid, role, text):
    c = load(cid)
    if not c or not text:
        return
    c["messages"].append({"role": role, "text": text, "t": time.time()})
    c["updated"] = time.time()
    save(c)


def listing(query=""):
    out = []
    q = (query or "").lower().strip()
    if DIR.exists():
        for f in DIR.glob("*.json"):
            try:
                c = json.loads(f.read_text(encoding="utf-8"))
            except Exception:
                continue
            if not c.get("messages"):
                continue
            if q and q not in c.get("title", "").lower() and not any(q in m["text"].lower() for m in c["messages"]):
                continue
            out.append({"id": c["id"], "title": c.get("title", "Chat"), "updated": c.get("updated", 0), "n": len(c["messages"])})
    return sorted(out, key=lambda x: -x["updated"])[:200]


def delete(cid):
    try:
        _path(cid).unlink()
    except Exception:
        pass


def rename(cid, title):
    c = load(cid)
    if c and title.strip():
        c["title"] = title.strip()[:80]
        save(c)
