"""aura_live.py - live information for AURA: news, scores, results, prices, anything that changed after her training.

When a question needs fresh facts she looks them up first, then answers from what she found (with the time it was fetched).
Sources (no API keys): Google News RSS, DuckDuckGo results + the top pages' text, and the official Formula 1 results feed (Jolpica/Ergast).
Everything is best-effort with short time-outs; if the web can't be reached she says so instead of guessing.
"""
import datetime
import html
import json
import re
import threading
import time
import urllib.parse
import xml.etree.ElementTree as ET

import os
import email.utils

import requests

import aura_config  # noqa: F401  (loads .env: SERPER_API_KEY / TAVILY_API_KEY / BRAVE_API_KEY)

UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124 Safari/537.36",
      "Accept-Language": "en-IN,en;q=0.9"}
_CACHE = {}

_LIVE = re.compile(
    r"\b(today|tonight|yesterday|tomorrow|latest|currently|current|right now|recent|recently|news|headlines?|score|scores|scored|result|results|standings?|"
    r"qualif\w*|race|grand prix|gp|match|fixtures?|schedule|won|win|winner|champion\w*|price|prices|stock|stocks|share price|market|sensex|nifty|bitcoin|crypto|"
    r"dollar|rupee|trending|release date|released|launch\w*|update|happening|happened|live|this (?:week|month|year|season|weekend)|last night|"
    r"f1|formula ?(?:1|one)|ipl|cricket|nba|nfl|premier league|la liga|champions league|world cup|olympics|election|"
    r"who is the (?:president|prime minister|pm|ceo|chief minister|captain|coach)|how much (?:is|does)|exchange rate|202[5-9])\b", re.I)
_LOCAL = re.compile(r"^(?:open|close|play|pause|stop|set|turn|volume|mute|type|write|send|call|remind|take a|screenshot|minimi[sz]e|maximi[sz]e|"
                    r"create|make|remember|forget|what do you (?:know|remember)|tell me a joke|what time|what(?:'s| is) the time|what(?:'s| is) the date)\b", re.I)
_F1 = re.compile(r"\b(f1|formula ?(?:1|one)|grand prix|qualif\w*|pole|verstappen|hamilton|norris|leclerc|piastri|russell|ferrari|mclaren|red bull racing)\b", re.I)
_FILLER = re.compile(r"\b(aura|hey|hi|please|can you|could you|tell me|i want to know|i wanna know|do you know|what is|what's|whats|what are|who is|who's|"
                     r"how is|give me|show me|find|search for|look up|check|the)\b", re.I)


def needs_live(text):
    t = text.strip()
    return bool(_LIVE.search(t)) and not _LOCAL.match(t) and len(t.split()) >= 3


def _clean_query(text):
    q = _FILLER.sub(" ", text)
    q = re.sub(r"[^\w\s'+-]", " ", q)
    return re.sub(r"\s+", " ", q).strip() or text


# ------------------------------------------------------------------ sources
def _ts(d):
    try:
        return email.utils.parsedate_to_datetime(d).timestamp()
    except Exception:
        return 0


def _ln(tag):
    return tag.rsplit("}", 1)[-1]


def news(query, n=7):
    """Google News RSS, newest first."""
    r = requests.get("https://news.google.com/rss/search", params={"q": query, "hl": "en-IN", "gl": "IN", "ceid": "IN:en"}, headers=UA, timeout=6)
    r.raise_for_status()
    out = []
    for it in ET.fromstring(r.content).iter("item"):
        title = html.unescape((it.findtext("title") or "").strip())
        src = html.unescape((it.findtext("source") or "").strip())
        if src and title.endswith(" - " + src):
            title = title[: -len(src) - 3]
        d = (it.findtext("pubDate") or "")
        out.append({"title": title, "source": src, "date": d[:22], "ts": _ts(d)})
    out.sort(key=lambda x: -x["ts"])
    return out[:n]


def bing(query, n=7, kind="search"):
    """Bing RSS (no key). kind='news' for Bing News."""
    url = "https://www.bing.com/news/search" if kind == "news" else "https://www.bing.com/search"
    r = requests.get(url, params={"q": query, "format": "rss", "cc": "IN", "setlang": "en"}, headers=UA, timeout=6)
    r.raise_for_status()
    out = []
    for it in ET.fromstring(r.content).iter("item"):
        row = {"title": html.unescape((it.findtext("title") or "").strip()), "url": (it.findtext("link") or "").strip(),
               "snippet": html.unescape(re.sub(r"<[^>]+>", "", it.findtext("description") or "")).strip(), "date": (it.findtext("pubDate") or "")[:22], "source": ""}
        for ch in it:
            if _ln(ch.tag) == "Source":
                row["source"] = (ch.text or "").strip()
        out.append(row)
    return out[:n]


def ddg(query, n=6):
    r = requests.post("https://html.duckduckgo.com/html/", data={"q": query}, headers=UA, timeout=6)
    r.raise_for_status()
    out = []
    for m in re.finditer(r'<a[^>]*class="result__a"[^>]*href="([^"]+)"[^>]*>(.*?)</a>(.*?)(?=<a[^>]*class="result__a"|$)', r.text, re.S):
        href, title, rest = m.group(1), m.group(2), m.group(3)
        if "uddg=" in href:
            href = urllib.parse.unquote(href.split("uddg=")[1].split("&")[0])
        sn = re.search(r'class="result__snippet"[^>]*>(.*?)</a>', rest, re.S)
        strip = lambda x: html.unescape(re.sub(r"<[^>]+>", "", x)).strip()
        out.append({"title": strip(title), "url": href, "snippet": strip(sn.group(1)) if sn else ""})
        if len(out) >= n:
            break
    return out


def serper(query):
    """Real Google results (serper.dev, free 2,500 searches): answer box, sports scores, knowledge panel, top stories, organic links."""
    key = os.getenv("SERPER_API_KEY", "")
    if not key:
        return None
    h = {"X-API-KEY": key, "Content-Type": "application/json"}
    r = requests.post("https://google.serper.dev/search", headers=h, json={"q": query, "gl": "in", "hl": "en", "num": 8}, timeout=7)
    r.raise_for_status()
    d = r.json()
    direct = []
    ab = d.get("answerBox") or {}
    if ab:
        direct.append(" - ".join(x for x in (ab.get("title"), ab.get("answer") or ab.get("snippet")) if x))
    sp = d.get("sportsResults") or {}
    if sp:
        g = sp.get("games") or ([sp.get("gameSpotlight")] if sp.get("gameSpotlight") else [])
        txt = sp.get("title", "")
        for x in g[:4]:
            txt += " | " + " ".join(str(v) for v in (x.get("status"), (x.get("teams") or [{}])[0].get("name"), (x.get("teams") or [{}])[0].get("score"), "vs",
                                                  (x.get("teams") or [{}, {}])[-1].get("name"), (x.get("teams") or [{}, {}])[-1].get("score")) if v not in (None, ""))
        direct.append("Google sports: " + txt)
    kg = d.get("knowledgeGraph") or {}
    if kg:
        direct.append("%s: %s %s" % (kg.get("title", ""), kg.get("description", ""), "; ".join("%s %s" % (k, v) for k, v in list((kg.get("attributes") or {}).items())[:6])))
    org = [{"title": o.get("title", ""), "url": o.get("link", ""), "snippet": o.get("snippet", ""), "date": o.get("date", "")} for o in (d.get("organic") or [])[:7]]
    top = [{"title": t.get("title", ""), "source": t.get("source", ""), "date": t.get("date", "")} for t in (d.get("topStories") or [])[:5]]
    return {"direct": direct, "organic": org, "stories": top}


def tavily(query, newsy):
    key = os.getenv("TAVILY_API_KEY", "")
    if not key:
        return None
    body = {"api_key": key, "query": query, "search_depth": "advanced", "include_answer": True, "max_results": 6}
    if newsy:
        body.update({"topic": "news", "days": 3})
    r = requests.post("https://api.tavily.com/search", json=body, timeout=12)
    r.raise_for_status()
    d = r.json()
    return {"direct": [d["answer"]] if d.get("answer") else [],
            "organic": [{"title": x.get("title", ""), "url": x.get("url", ""), "snippet": (x.get("content") or "")[:300], "date": x.get("published_date", "")} for x in d.get("results", [])],
            "stories": []}


def brave(query):
    key = os.getenv("BRAVE_API_KEY", "")
    if not key:
        return None
    r = requests.get("https://api.search.brave.com/res/v1/web/search", params={"q": query, "count": 8, "country": "in"},
                     headers={"X-Subscription-Token": key, "Accept": "application/json"}, timeout=7)
    r.raise_for_status()
    return {"direct": [], "organic": [{"title": x.get("title", ""), "url": x.get("url", ""), "snippet": re.sub(r"<[^>]+>", "", x.get("description", "")), "date": x.get("age", "")}
                                       for x in (r.json().get("web", {}).get("results") or [])[:7]], "stories": []}


def page_text(url, limit=1200):
    if not url.startswith("http") or url.lower().split("?")[0].endswith((".pdf", ".zip", ".mp4")):
        return ""
    r = requests.get(url, headers=UA, timeout=5)
    r.raise_for_status()
    t = re.sub(r"(?is)<(script|style|nav|footer|header|aside|noscript)[^>]*>.*?</\1>", " ", r.text)
    paras = [html.unescape(re.sub(r"<[^>]+>", "", p)).strip() for p in re.findall(r"(?is)<p[^>]*>(.*?)</p>", t)]
    txt = " ".join(p for p in paras if len(p) > 50)
    return re.sub(r"\s+", " ", txt)[:limit]


def f1():
    """Official results for the latest Grand Prix weekend: qualifying and race (whichever has happened)."""
    out = []
    for kind, label in (("qualifying", "Qualifying"), ("results", "Race result")):
        try:
            r = requests.get("https://api.jolpi.ca/ergast/f1/current/last/%s.json" % kind, headers=UA, timeout=6)
            r.raise_for_status()
            races = r.json()["MRData"]["RaceTable"]["Races"]
            if not races:
                continue
            race = races[0]
            rows = race.get("QualifyingResults") or race.get("Results") or []
            lines = []
            for x in rows[:10]:
                d = x["Driver"]
                best = x.get("Q3") or x.get("Q2") or x.get("Q1") or (x.get("Time") or {}).get("time") or x.get("status", "")
                lines.append("%s. %s %s (%s) %s" % (x.get("position"), d["givenName"], d["familyName"], x["Constructor"]["name"], best))
            out.append("%s - %s, %s (round %s, %s): %s" % (label, race["raceName"], race["Circuit"]["circuitName"], race["round"], race["date"], "; ".join(lines)))
        except Exception as e:
            print("f1 feed:", repr(e)[:80])
    return out


# ------------------------------------------------------------------ public
def providers():
    return [n for n, k in (("Google (Serper)", "SERPER_API_KEY"), ("Tavily", "TAVILY_API_KEY"), ("Brave", "BRAVE_API_KEY")) if os.getenv(k)]


def lookup(text, budget=8.0, rewrite=None, debug=False):
    """-> a block of fresh facts for the model, or '' if nothing could be fetched."""
    key = re.sub(r"\W+", " ", text.lower()).strip()
    hit = _CACHE.get(key)
    if hit and time.time() - hit[0] < 90 and not debug:
        return hit[1]
    q = _clean_query(text)
    if rewrite:
        try:
            q2 = (rewrite(text) or "").strip().strip('"')
            if 3 <= len(q2) <= 120:
                q = q2
        except Exception as e:
            print("query rewrite failed:", repr(e)[:80])
    newsy = bool(re.search(r"\b(news|today|yesterday|latest|recent|result|score|won|live|tonight|qualif\w*|race|match)\b", text, re.I))
    res, tim = {}, {}

    def run(name, fn, *a):
        t0 = time.time()
        try:
            res[name] = fn(*a)
        except Exception as e:
            res[name] = None
            print("live %s failed: %r" % (name, str(e)[:110]))
        tim[name] = round(time.time() - t0, 1)

    jobs = [("serper", serper, q), ("tavily", tavily, q, newsy), ("brave", brave, q),
            ("gnews", news, q), ("bing", bing, q), ("bingnews", bing, q, 7, "news")]
    if not (os.getenv("SERPER_API_KEY") or os.getenv("TAVILY_API_KEY") or os.getenv("BRAVE_API_KEY")):
        jobs.append(("ddg", ddg, q))
    if _F1.search(text):
        jobs.append(("f1", f1))
    ths = [threading.Thread(target=run, args=(j[0],) + j[1:], daemon=True) for j in jobs]
    for t in ths:
        t.start()
    end = time.time() + budget
    for t in ths:
        t.join(max(0.1, end - time.time()))

    # best "organic" list: a keyed provider if we have one, else Bing, else DuckDuckGo
    keyed = next((res[n] for n in ("serper", "tavily", "brave") if res.get(n)), None)
    organic = (keyed or {}).get("organic") or res.get("bing") or res.get("ddg") or []
    pages = []
    ths = []
    for d in [o for o in organic if o.get("url")][:3]:
        def grab(d=d):
            try:
                t = page_text(d["url"])
                if t:
                    pages.append("%s: %s" % (d["title"][:70], t))
            except Exception:
                pass
        th = threading.Thread(target=grab, daemon=True)
        th.start()
        ths.append(th)
    pend = time.time() + 3.5
    for th in ths:
        th.join(max(0.1, pend - time.time()))

    parts = []
    if keyed and keyed.get("direct"):
        parts.append("DIRECT ANSWER FROM SEARCH ENGINE: " + " | ".join(x for x in keyed["direct"] if x))
    if res.get("f1"):
        parts.append("OFFICIAL F1 RESULTS (most recent weekend): " + " | ".join(res["f1"]))
    stories = []
    if keyed:
        stories += keyed.get("stories") or []
    stories += res.get("gnews") or []
    stories += [{"title": b["title"], "source": b.get("source", ""), "date": b.get("date", "")} for b in (res.get("bingnews") or [])]
    seen, uniq = set(), []
    for st in stories:
        k = re.sub(r"\W+", "", st["title"].lower())[:50]
        if k and k not in seen:
            seen.add(k)
            uniq.append(st)
    if uniq:
        parts.append("NEWS (newest first): " + " | ".join("%s (%s %s)" % (n["title"], n.get("source") or "news", (n.get("date") or "")[:16]) for n in uniq[:9]))
    if organic:
        parts.append("WEB RESULTS: " + " | ".join("%s - %s%s" % (d["title"][:80], d.get("snippet", "")[:170], (" [%s]" % d["date"]) if d.get("date") else "") for d in organic[:6]))
    if pages:
        parts.append("PAGE EXTRACTS: " + " || ".join(pages))
    now = datetime.datetime.now().strftime("%A %d %B %Y, %I:%M %p")
    if debug:
        return {"query": q, "timings": tim, "providers": providers(), "parts": parts}
    if parts:
        block = ("LIVE WEB LOOKUP done just now (%s), search query used: \"%s\". Answer ONLY from this. Prefer the newest items and official results; "
                 "if sources disagree say so; say it is from the web and name the source or time briefly; keep it short and spoken-style. "
                 "If the exact fact is not here, say you couldn't find it yet; never guess or invent. %s") % (now, q, "  ".join(parts))
    else:
        block = ("LIVE WEB LOOKUP at %s failed (no internet or the sites did not answer). Tell the user plainly you couldn't reach the web just now "
                 "and offer to open a browser search; never guess recent facts.") % now
    _CACHE[key] = (time.time(), block)
    return block[:7500]


if __name__ == "__main__":      # python aura_live.py "your question"  -> shows what each source returned (for debugging)
    import sys
    qq = " ".join(sys.argv[1:]) or "latest F1 qualifying result"
    out = lookup(qq, debug=True)
    print("providers with keys:", out["providers"] or "none (using free sources)")
    print("query:", out["query"])
    print("timings (s):", out["timings"])
    for p in out["parts"]:
        print("\n-", p[:700])
    if not out["parts"]:
        print("\nNOTHING came back - check your internet / firewall.")
