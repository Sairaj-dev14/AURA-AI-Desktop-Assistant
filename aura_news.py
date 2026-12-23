"""aura_news.py - AURA always knows what is happening: top headlines refreshed in the background every 15 minutes."""
import threading
import time
import xml.etree.ElementTree as ET
import html

import requests

UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/124 Safari/537.36"}
FEEDS = [("Top", "https://news.google.com/rss?hl=en-IN&gl=IN&ceid=IN:en"),
         ("World", "https://news.google.com/rss/headlines/section/topic/WORLD?hl=en-IN&gl=IN&ceid=IN:en"),
         ("Tech", "https://news.google.com/rss/headlines/section/topic/TECHNOLOGY?hl=en-IN&gl=IN&ceid=IN:en"),
         ("Sports", "https://news.google.com/rss/headlines/section/topic/SPORTS?hl=en-IN&gl=IN&ceid=IN:en")]
items, updated, _started = [], 0.0, False


def _fetch():
    global items, updated
    out = []
    for label, url in FEEDS:
        try:
            r = requests.get(url, headers=UA, timeout=6)
            r.raise_for_status()
            n = 0
            for it in ET.fromstring(r.content).iter("item"):
                title = html.unescape((it.findtext("title") or "").strip())
                src = html.unescape((it.findtext("source") or "").strip())
                if src and title.endswith(" - " + src):
                    title = title[: -len(src) - 3]
                out.append({"topic": label, "title": title, "source": src})
                n += 1
                if n >= (5 if label == "Top" else 3):
                    break
        except Exception as e:
            print("news feed %s: %r" % (label, str(e)[:70]))
    if out:
        items, updated = out, time.time()
    return bool(out)


def start(every=900):
    global _started
    if _started:
        return
    _started = True

    def loop():
        while True:
            _fetch()
            time.sleep(every if items else 120)
    threading.Thread(target=loop, daemon=True).start()


def prompt_line(n=9):
    if not items or time.time() - updated > 3 * 3600:
        return ""
    t = time.strftime("%I:%M %p", time.localtime(updated)).lstrip("0")
    return " Latest headlines (updated %s): %s." % (t, "; ".join("%s: %s" % (i["topic"], i["title"][:95]) for i in items[:n]))


def brief(n=5):
    if not items:
        _fetch()
    top = [i for i in items if i["topic"] == "Top"][:n] or items[:n]
    return top
