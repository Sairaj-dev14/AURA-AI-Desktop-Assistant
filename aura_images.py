"""aura_images.py - topical photos for slides and websites.

Pexels (free key: PEXELS_API_KEY in .env) gives the best stock photos. Without a key, Openverse (Creative Commons, no key) is used.
Everything is best-effort: if photos can't be fetched the designs fall back to clean typographic layouts.
"""
import io
import os
import threading
from pathlib import Path

import requests

import aura_config  # noqa: F401  (loads .env so PEXELS_API_KEY / PIXABAY_API_KEY are found even when run on its own)

UA = {"User-Agent": "AURA-assistant/4 (student project)"}


def _download(url, dest, min_w=900, min_h=500, max_side=1800):
    from PIL import Image
    r = requests.get(url, headers=UA, timeout=12)
    r.raise_for_status()
    im = Image.open(io.BytesIO(r.content))
    im.load()
    if im.width < min_w or im.height < min_h:
        raise ValueError("too small")
    im = im.convert("RGB")
    k = min(1.0, max_side / max(im.size))
    if k < 1:
        im = im.resize((int(im.width * k), int(im.height * k)))
    im.save(dest, "JPEG", quality=88)
    return dest


def _pexels(query, orientation):
    key = os.getenv("PEXELS_API_KEY", "")
    if not key:
        return []
    r = requests.get("https://api.pexels.com/v1/search", headers={"Authorization": key, **UA}, timeout=10,
                     params={"query": query, "per_page": 6, "orientation": orientation})
    r.raise_for_status()
    return [(p["src"].get("large2x") or p["src"]["large"], "%s (Pexels)" % (p.get("photographer") or "photo")) for p in r.json().get("photos", [])]


def _pixabay(query, orientation):
    key = os.getenv("PIXABAY_API_KEY", "")
    if not key:
        return []
    r = requests.get("https://pixabay.com/api/", headers=UA, timeout=10,
                     params={"key": key, "q": query, "image_type": "photo", "orientation": "vertical" if orientation == "portrait" else "horizontal",
                             "per_page": 10, "safesearch": "true", "min_width": 1200, "order": "popular"})
    r.raise_for_status()
    return [(h.get("largeImageURL") or h["webformatURL"], "%s (Pixabay)" % (h.get("user") or "photo")) for h in r.json().get("hits", [])]


def _wikimedia(query, orientation):
    """Wikimedia Commons: free, no key, no signup."""
    import re
    r = requests.get("https://commons.wikimedia.org/w/api.php", headers=UA, timeout=10,
                     params={"action": "query", "format": "json", "generator": "search", "gsrnamespace": 6, "gsrlimit": 12,
                             "gsrsearch": "filetype:bitmap %s" % query, "prop": "imageinfo", "iiprop": "url|size|mime|extmetadata", "iiurlwidth": 1600})
    r.raise_for_status()
    out = []
    for pg in (r.json().get("query", {}).get("pages", {}) or {}).values():
        ii = (pg.get("imageinfo") or [{}])[0]
        if ii.get("mime") != "image/jpeg" or (ii.get("width") or 0) < 1200 or not ii.get("thumburl"):
            continue
        md = ii.get("extmetadata") or {}
        who = re.sub(r"<[^>]+>", "", (md.get("Artist") or {}).get("value", "") or "unknown")[:40]
        out.append((ii["thumburl"], "%s (%s, Wikimedia Commons)" % (who, (md.get("LicenseShortName") or {}).get("value", "CC"))))
    return out


def _openverse(query, orientation):
    r = requests.get("https://api.openverse.org/v1/images/", headers=UA, timeout=10,
                     params={"q": query, "page_size": 12, "license_type": "commercial", "extension": "jpg", "category": "photograph",
                             "aspect_ratio": {"landscape": "wide", "portrait": "tall"}.get(orientation, "wide")})
    r.raise_for_status()
    out = []
    for it in r.json().get("results", []):
        if (it.get("width") or 0) >= 1200 and it.get("url"):
            out.append((it["url"], "%s / %s (CC %s)" % (str(it.get("title") or "photo")[:40], it.get("creator") or "unknown", str(it.get("license", "")).upper())))
    return out


def fetch(query, dest, orientation="landscape"):
    """-> (path, credit) or (None, None)"""
    if not (os.getenv("PEXELS_API_KEY") or os.getenv("PIXABAY_API_KEY")):
        print("No photo key found in .env (PEXELS_API_KEY or PIXABAY_API_KEY) - using the free no-key sources (Wikimedia, Openverse).")
    for source in (_pexels, _pixabay, _wikimedia, _openverse):
        try:
            for url, credit in source(query, orientation)[:5]:
                try:
                    return _download(url, dest), credit
                except Exception:
                    continue
        except Exception as e:
            print("image source %s failed: %r" % (source.__name__, e))
    return None, None


def fetch_many(queries, folder, orientation="landscape"):
    """queries: {key: search phrase} -> {key: (path, credit)} fetched in parallel (max ~12 s)."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    out = {}

    def one(key, q):
        p, c = fetch(q, folder / ("%s.jpg" % key), orientation)
        if p:
            out[key] = (p, c)

    ts = [threading.Thread(target=one, args=(k, q), daemon=True) for k, q in queries.items() if q]
    for t in ts:
        t.start()
    for t in ts:
        t.join(timeout=25)
    return out
