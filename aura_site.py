"""aura_site.py - "make a website for X" -> a complete, beautiful single-page website in its own folder, opened in your browser.

LLM writes the content as JSON (brand, tagline, sections); a hand-designed template turns it into a modern site:
glass navbar, animated gradient mesh, a 3D rotating wireframe hero (pure canvas, no libraries), scroll-reveal sections,
cursor-tilt 3D cards, count-up stats, process timeline, FAQ accordion, CTA banner, responsive + dark/light themes.
The result is plain HTML/CSS/JS (index.html) - open it, edit it, host it anywhere (GitHub Pages, Netlify...).
"""
import html
import json
import re

import aura_creations

PROMPT = (
    "You write website content. Return ONLY valid JSON (no markdown fences) in this shape:\n"
    '{"brand":"short name","tagline":"punchy headline, max 9 words","description":"2 sentences","style":"dark|light|paper","hero_image":"2-4 word concrete photo search (things a camera sees)","about_image":"2-4 word concrete photo search",'
    '"accent":"#hex","accent2":"#hex","cta":"button text","email":"optional contact email from the info",'
    '"sections":[\n'
    ' {"type":"features","title":"..","subtitle":"..","items":[{"icon":"one emoji","title":"2-3 words","text":"max 16 words"}]},  (4 to 6 items)\n'
    ' {"type":"about","title":"..","text":"3 sentences","bullets":["..",".."]},\n'
    ' {"type":"stats","items":[{"value":"98%%","label":".."}]},  (ONLY real numbers from the info)\n'
    ' {"type":"steps","title":"How it works","items":[{"title":"..","text":".."}]},  (3 to 5)\n'
    ' {"type":"faq","title":"..","items":[{"q":"..","a":".."}]},  (3 to 4)\n'
    ' {"type":"cta","title":"..","text":"..","button":".."}\n'
    "]}\n"
    "style: paper = warm editorial look (education, culture, food, services, portfolios), dark = tech/gaming/startups, light = clean business. "
    "Pick accent colours that suit the topic (e.g. teal+blue for tech, orange+pink for food, green for nature). "
    "Use ONLY facts from the info: never invent numbers, awards, customers, testimonials or prices. "
    "Order: features, about, stats (only if real numbers), steps, faq, cta.\n"
    "Website topic and info:\n%s")

ICONS = ["⚡", "🎯", "🚀", "🔒", "🧠", "🌍", "💡", "🛠️"]


def _json_from(text):
    text = re.sub(r"^```(?:json)?|```$", "", text.strip(), flags=re.M).strip()
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        raise ValueError("no json")
    return json.loads(m.group(0))


def _fallback(info):
    sents = [s.strip() for s in re.split(r"(?<=[.!?])\s+|\n+", info) if len(s.strip()) > 10] or [info]
    brand = " ".join(sents[0].split()[:3]).strip(",.") or "My Project"
    items = [{"icon": ICONS[i % len(ICONS)], "title": " ".join(s.split()[:3]).strip(",."), "text": " ".join(s.split()[:16])} for i, s in enumerate(sents[:6])]
    return {"brand": brand.title(), "tagline": sents[0][:70], "description": " ".join(sents[:2])[:220], "style": "dark",
            "accent": "#22d3ee", "accent2": "#a78bfa", "cta": "Learn more",
            "sections": [{"type": "features", "title": "Highlights", "subtitle": "", "items": items}]}


def make_content(brain, info):
    try:
        msgs = [{"role": "system", "content": "You are a precise web copywriter. Output JSON only."},
                {"role": "user", "content": PROMPT % info[:6000]}]
        raw = "".join(e[1] for e in brain.stream(msgs, num_predict=3000) if e[0] == "text")
        d = _json_from(raw)
        if d.get("sections"):
            return d
    except Exception as e:
        print("Website content LLM failed, using plain content:", repr(e)[:120])
    return _fallback(info)


# ------------------------------------------------------------------ rendering
def _e(x):
    return html.escape(str(x or ""), quote=True)


def _color(c, default):
    return c if isinstance(c, str) and re.fullmatch(r"#[0-9a-fA-F]{6}", c.strip()) else default


def _section(sec, i, imgs=None):
    t = sec.get("type")
    title = _e(sec.get("title"))
    sub = '<p class="sub reveal">%s</p>' % _e(sec.get("subtitle")) if sec.get("subtitle") else ""
    if t == "features":
        cards = "".join(
            '<article class="card tilt reveal" style="--d:%dms"><div class="ico">%s</div><h3>%s</h3><p>%s</p></article>'
            % (k * 80, _e(it.get("icon") or ICONS[k % len(ICONS)]), _e(it.get("title")), _e(it.get("text")))
            for k, it in enumerate((sec.get("items") or [])[:8]))
        return '<section id="features"><h2 class="reveal">%s</h2>%s<div class="grid">%s</div></section>' % (title or "Features", sub, cards)
    if t == "about":
        bl = "".join("<li>%s</li>" % _e(b) for b in (sec.get("bullets") or [])[:5])
        im = (imgs or {}).get("about")
        pic = '<figure class="shot reveal"><img src="%s" alt="" loading="lazy"></figure>' % _e(im) if im else ""
        return ('<section id="about"><div class="about%s"><div class="reveal"><h2>%s</h2><p class="lead">%s</p><ul class="ticks">%s</ul></div>%s</div></section>'
                % (" has-img" if im else "", title or "About", _e(sec.get("text")), bl, pic or ""))
    if t == "stats":
        it = "".join('<div class="stat reveal"><b data-count="%s">%s</b><span>%s</span></div>' % (_e(s.get("value")), _e(s.get("value")), _e(s.get("label")))
                     for s in (sec.get("items") or [])[:4])
        return '<section id="stats"><div class="stats">%s</div></section>' % it
    if t == "steps":
        it = "".join('<li class="step reveal" style="--d:%dms"><span class="n">%d</span><div><h3>%s</h3><p>%s</p></div></li>'
                     % (k * 90, k + 1, _e(s.get("title")), _e(s.get("text"))) for k, s in enumerate((sec.get("items") or [])[:6]))
        return '<section id="steps"><h2 class="reveal">%s</h2><ol class="timeline">%s</ol></section>' % (title or "How it works", it)
    if t == "faq":
        it = "".join('<details class="faq reveal"><summary>%s</summary><p>%s</p></details>' % (_e(q.get("q")), _e(q.get("a")))
                     for q in (sec.get("items") or [])[:6])
        return '<section id="faq"><h2 class="reveal">%s</h2><div class="faqs">%s</div></section>' % (title or "FAQ", it)
    if t == "cta":
        return ('<section id="contact"><div class="cta reveal"><h2>%s</h2><p>%s</p><a class="btn primary" href="#top">%s</a></div></section>'
                % (title, _e(sec.get("text")), _e(sec.get("button") or "Get started")))
    return ""


def render(d, imgs=None):
    imgs = imgs or {}
    brand, tag = _e(d.get("brand") or "My Site"), _e(d.get("tagline") or "")
    desc = _e(d.get("description"))
    style = str(d.get("style", "dark")).lower()
    theme = style if style in ("dark", "light", "paper") else "dark"
    a1, a2 = _color(d.get("accent"), "#22d3ee"), _color(d.get("accent2"), "#a78bfa")
    secs = [s for s in d.get("sections", []) if isinstance(s, dict)]
    body = "".join(_section(s, i, imgs) for i, s in enumerate(secs))
    nav_ids = [(s.get("type"), {"features": "Features", "about": "About", "stats": "Numbers", "steps": "Process", "faq": "FAQ", "cta": "Contact"}.get(s.get("type"), ""))
               for s in secs if s.get("type") in ("features", "about", "steps", "faq", "cta")]
    idmap = {"features": "features", "about": "about", "steps": "steps", "faq": "faq", "cta": "contact"}
    nav = "".join('<a href="#%s">%s</a>' % (idmap[t], n) for t, n in nav_ids)
    cta = _e(d.get("cta") or "Get started")
    email = _e(d.get("email"))
    foot = ('<a href="mailto:%s">%s</a>' % (email, email)) if email else ""
    page = TEMPLATE
    for k, v in {"%%BRAND%%": brand, "%%TAGLINE%%": tag, "%%DESC%%": desc, "%%BODY%%": body, "%%NAV%%": nav, "%%CTA%%": cta,
                 "%%FOOT%%": foot + (('<div style="margin-top:6px;font-size:.8rem;opacity:.7">%s</div>' % _e(d.get("credits"))) if d.get("credits") else ""), "%%A1%%": a1, "%%A2%%": a2, "%%THEME%%": theme,
                 "%%HERO%%": ('<figure class="herophoto reveal"><img src="%s" alt=""></figure>' % _e(imgs["hero"])) if imgs.get("hero") else '<canvas id="orb" aria-hidden="true"></canvas>'}.items():
        page = page.replace(k, v)
    return page


def build_site(content, folder, imgs=None):
    (folder / "index.html").write_text(render(content, imgs), encoding="utf-8")
    return folder / "index.html"


def make_site(brain, info, log=print, style_hint=""):
    import aura_models
    brain = aura_models.wrap(brain)
    if brain.strong() and not re.search(r"\b(simple|basic|template|quick)\b", style_hint or "", re.I):
        try:                                                              # bespoke page written by the chosen model + AURA's motion kit
            import aura_studio
            got = aura_studio.make_studio_site(brain, info, style_hint, log)
            if got:
                path, meta = got
                log("Website: %s direction, written by %s." % (meta["direction"], meta["model"]))
                return path, {"title": meta["brand"], "brand": meta["brand"]}
        except Exception as e:
            print("studio site failed, using the template:", repr(e)[:120])
    content = make_content(brain, info)
    folder = aura_creations.project_dir("website", content.get("brand") or "site")
    imgs = {}
    try:                                                  # real photos (Pexels / Openverse); no internet or no match = canvas 3D hero instead
        import aura_images
        q = {k: content.get(k + "_image") for k in ("hero", "about") if content.get(k + "_image")}
        got = aura_images.fetch_many(q, folder / "images")
        imgs = {k: "images/" + str(v[0].name if hasattr(v[0], "name") else str(v[0]).replace("\\", "/").split("/")[-1]) for k, v in got.items() if v and v[0]}
        cred = [v[1] for v in got.values() if v and v[1]]
        if cred:
            content["credits"] = "Photos: " + "; ".join(cred[:3])
    except Exception as e:
        print("site photos skipped:", repr(e)[:100])
    return build_site(content, folder, imgs), content


TEMPLATE = r"""<!DOCTYPE html>
<html lang="en" data-theme="%%THEME%%">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>%%BRAND%% - %%TAGLINE%%</title>
<meta name="description" content="%%DESC%%">
<link rel="preconnect" href="https://fonts.googleapis.com"><link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link href="https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600&family=Space+Grotesk:wght@500;700&display=swap" rel="stylesheet">
<style>
:root{--a1:%%A1%%;--a2:%%A2%%;--r:20px;--head:'Space Grotesk','Inter',system-ui,sans-serif;--body:'Inter',system-ui,-apple-system,'Segoe UI',sans-serif}
[data-theme=dark]{--bg:#070b16;--bg2:#0d1426;--text:#eef2ff;--muted:#9aa7c7;--card:rgba(255,255,255,.055);--border:rgba(255,255,255,.12);--shadow:0 20px 60px rgba(0,0,0,.45)}
[data-theme=light]{--bg:#f6f8fd;--bg2:#e9eefb;--text:#0f172a;--muted:#546079;--card:rgba(255,255,255,.75);--border:rgba(15,23,42,.1);--shadow:0 20px 50px rgba(30,41,90,.14)}
*{box-sizing:border-box;margin:0;padding:0}html{scroll-behavior:smooth}
body{font-family:var(--body);background:var(--bg);color:var(--text);line-height:1.6;overflow-x:hidden}
.blob{position:fixed;border-radius:50%;filter:blur(90px);opacity:.38;z-index:-1;animation:float 18s ease-in-out infinite}
.b1{width:520px;height:520px;background:var(--a1);top:-120px;left:-120px}.b2{width:480px;height:480px;background:var(--a2);bottom:-140px;right:-100px;animation-delay:-6s}
.b3{width:340px;height:340px;background:var(--a1);top:45%;left:55%;opacity:.18;animation-delay:-11s}
@keyframes float{50%{transform:translate(60px,-40px) scale(1.12)}}
nav{position:fixed;top:14px;left:50%;transform:translateX(-50%);width:min(1100px,92%);display:flex;align-items:center;justify-content:space-between;
 padding:12px 22px;border-radius:999px;background:var(--card);border:1px solid var(--border);backdrop-filter:blur(18px);-webkit-backdrop-filter:blur(18px);z-index:20;box-shadow:var(--shadow)}
.logo{font-family:var(--head);font-weight:700;font-size:1.2rem;background:linear-gradient(90deg,var(--a1),var(--a2));-webkit-background-clip:text;background-clip:text;color:transparent;text-decoration:none}
nav .links{display:flex;gap:26px}nav .links a{color:var(--muted);text-decoration:none;font-size:.95rem;font-weight:500;transition:.25s}nav .links a:hover{color:var(--text)}
.btn{display:inline-block;padding:13px 26px;border-radius:999px;font-weight:600;text-decoration:none;transition:.3s;border:1px solid var(--border);color:var(--text);cursor:pointer}
.btn.primary{background:linear-gradient(120deg,var(--a1),var(--a2));color:#fff;border:0;box-shadow:0 10px 30px -8px var(--a1)}
.btn:hover{transform:translateY(-3px) scale(1.03)}
.hero{min-height:100vh;display:grid;grid-template-columns:1.1fr .9fr;align-items:center;gap:30px;width:min(1100px,92%);margin:0 auto;padding:130px 0 60px}
.pill{display:inline-block;padding:6px 16px;border-radius:999px;border:1px solid var(--border);background:var(--card);color:var(--muted);font-size:.85rem;margin-bottom:22px}
h1{font-family:var(--head);font-size:clamp(2.4rem,5.4vw,4.4rem);line-height:1.05;letter-spacing:-.02em;margin-bottom:22px}
h1 span{background:linear-gradient(90deg,var(--a1),var(--a2));-webkit-background-clip:text;background-clip:text;color:transparent}
.hero p.d{color:var(--muted);font-size:1.15rem;max-width:520px;margin-bottom:34px}.hero .btns{display:flex;gap:14px;flex-wrap:wrap}
#orb{width:100%;aspect-ratio:1;max-height:520px}
section{width:min(1100px,92%);margin:0 auto;padding:90px 0}
h2{font-family:var(--head);font-size:clamp(1.9rem,3.6vw,2.8rem);letter-spacing:-.01em;margin-bottom:14px;text-align:center}
.sub{color:var(--muted);text-align:center;max-width:620px;margin:0 auto 10px}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(250px,1fr));gap:22px;margin-top:44px;perspective:1000px}
.card{position:relative;padding:30px;border-radius:var(--r);background:var(--card);border:1px solid var(--border);backdrop-filter:blur(12px);-webkit-backdrop-filter:blur(12px);
 box-shadow:var(--shadow);transition:transform .15s ease-out,border-color .3s;transform-style:preserve-3d;overflow:hidden}
.card::before{content:"";position:absolute;inset:0;background:radial-gradient(260px circle at var(--mx,50%) var(--my,0%),color-mix(in srgb,var(--a1) 22%,transparent),transparent 70%);opacity:0;transition:.3s}
.card:hover{border-color:var(--a1)}.card:hover::before{opacity:1}
.ico{width:54px;height:54px;border-radius:16px;display:grid;place-items:center;font-size:1.6rem;margin-bottom:18px;background:linear-gradient(135deg,color-mix(in srgb,var(--a1) 35%,transparent),color-mix(in srgb,var(--a2) 35%,transparent));transform:translateZ(30px)}
.card h3{font-family:var(--head);font-size:1.2rem;margin-bottom:8px;transform:translateZ(20px)}.card p{color:var(--muted);font-size:.97rem}
.about{display:grid;grid-template-columns:1.1fr .9fr;gap:50px;align-items:center}.about h2{text-align:left}.lead{color:var(--muted);font-size:1.12rem}
.ticks{list-style:none;display:grid;gap:14px}.ticks li{padding:16px 20px 16px 52px;border-radius:16px;background:var(--card);border:1px solid var(--border);position:relative}
.ticks li::before{content:"✓";position:absolute;left:18px;top:50%;transform:translateY(-50%);width:24px;height:24px;border-radius:50%;display:grid;place-items:center;font-size:.8rem;color:#fff;background:linear-gradient(135deg,var(--a1),var(--a2))}
.stats{display:grid;grid-template-columns:repeat(auto-fit,minmax(180px,1fr));gap:20px;text-align:center;padding:40px;border-radius:28px;background:var(--card);border:1px solid var(--border);box-shadow:var(--shadow)}
.stat b{display:block;font-family:var(--head);font-size:clamp(2.2rem,4.6vw,3.4rem);background:linear-gradient(90deg,var(--a1),var(--a2));-webkit-background-clip:text;background-clip:text;color:transparent}
.stat span{color:var(--muted)}
.timeline{list-style:none;max-width:760px;margin:44px auto 0;position:relative;display:grid;gap:26px}
.timeline::before{content:"";position:absolute;left:25px;top:10px;bottom:10px;width:2px;background:linear-gradient(var(--a1),var(--a2));opacity:.5}
.step{display:flex;gap:22px;align-items:flex-start}.n{flex:none;width:52px;height:52px;border-radius:50%;display:grid;place-items:center;font-weight:700;font-family:var(--head);color:#fff;background:linear-gradient(135deg,var(--a1),var(--a2));box-shadow:0 8px 24px -6px var(--a1);position:relative}
.step h3{font-family:var(--head);margin-bottom:4px}.step p{color:var(--muted)}
.faqs{max-width:760px;margin:40px auto 0;display:grid;gap:14px}
.faq{padding:20px 24px;border-radius:16px;background:var(--card);border:1px solid var(--border);transition:.3s}.faq[open]{border-color:var(--a1)}
.faq summary{cursor:pointer;font-weight:600;list-style:none;display:flex;justify-content:space-between;gap:14px}.faq summary::after{content:"+";color:var(--a1);font-size:1.4rem;line-height:1;transition:.3s}
.faq[open] summary::after{transform:rotate(45deg)}.faq p{margin-top:12px;color:var(--muted)}
.cta{text-align:center;padding:70px 30px;border-radius:32px;background:linear-gradient(135deg,color-mix(in srgb,var(--a1) 30%,var(--bg2)),color-mix(in srgb,var(--a2) 30%,var(--bg2)));border:1px solid var(--border);box-shadow:var(--shadow)}
.cta p{color:var(--muted);max-width:520px;margin:0 auto 28px}
footer{text-align:center;padding:40px 0 60px;color:var(--muted);font-size:.92rem}footer a{color:var(--a1);text-decoration:none}
.reveal{opacity:0;transform:translateY(34px);transition:opacity .8s ease var(--d,0ms),transform .8s cubic-bezier(.2,.7,.2,1) var(--d,0ms)}.reveal.in{opacity:1;transform:none}
.burger{display:none;background:none;border:0;color:var(--text);font-size:1.5rem;cursor:pointer}
@media(max-width:820px){.hero,.about{grid-template-columns:1fr}.hero{padding-top:110px;text-align:center}.hero p.d{margin-inline:auto}.hero .btns{justify-content:center}#orb{max-height:340px}
 nav .links{position:absolute;top:64px;left:0;right:0;flex-direction:column;gap:0;background:var(--bg2);border:1px solid var(--border);border-radius:20px;padding:10px;display:none}
 nav .links.open{display:flex}nav .links a{padding:12px 16px}.burger{display:block}nav>.btn{display:none}.about h2{text-align:center}}

#prog{position:fixed;top:0;left:0;height:3px;width:0;background:linear-gradient(90deg,var(--a1),var(--a2));z-index:50}
.tog{background:none;border:1px solid var(--border);color:var(--text);width:38px;height:38px;border-radius:50%;cursor:pointer;font-size:1rem;margin-right:10px}
nav .links a.on{color:var(--text)}nav .links a.on::after{content:"";display:block;height:2px;margin-top:2px;background:var(--a1);border-radius:2px}
.herophoto,.shot{margin:0;border-radius:28px;overflow:hidden;box-shadow:var(--shadow);border:1px solid var(--border);aspect-ratio:4/5;max-height:560px}
.shot{aspect-ratio:4/3}.herophoto img,.shot img{width:100%;height:100%;object-fit:cover;display:block;transition:transform 1.2s}.herophoto:hover img,.shot:hover img{transform:scale(1.04)}
.about.has-img{align-items:center}.about.has-img .ticks{margin-top:22px}
.to-top{position:fixed;right:22px;bottom:22px;width:44px;height:44px;border-radius:50%;border:1px solid var(--border);background:var(--card);color:var(--text);cursor:pointer;opacity:0;pointer-events:none;transition:.3s;backdrop-filter:blur(10px)}.to-top.show{opacity:1;pointer-events:auto}
/* paper = flat editorial look: no glass, no glow, serif headlines */
[data-theme=paper]{--bg:#f5f0e6;--bg2:#ebe4d4;--text:#1c1a17;--muted:#645d50;--card:#fbf8f1;--border:#d9d0bd;--shadow:none;--r:6px;--head:Georgia,'Times New Roman',serif}
[data-theme=paper] .blob{display:none}[data-theme=paper] nav{border-radius:0;top:0;width:100%;left:0;transform:none;backdrop-filter:none;background:var(--bg);border:0;border-bottom:1px solid var(--border);padding:16px 5%}
[data-theme=paper] .logo,[data-theme=paper] h1 span,[data-theme=paper] .stat b{background:none;-webkit-text-fill-color:initial;color:var(--a1)}
[data-theme=paper] .btn{border-radius:2px}[data-theme=paper] .btn.primary{background:var(--a1);box-shadow:none}[data-theme=paper] .card,[data-theme=paper] .ticks li,[data-theme=paper] .faq,[data-theme=paper] .stats{backdrop-filter:none;border-radius:4px}
[data-theme=paper] .ico{border-radius:4px;background:var(--bg2);transform:none}[data-theme=paper] .n,[data-theme=paper] .ticks li::before{background:var(--a1);box-shadow:none}
[data-theme=paper] .cta{background:var(--a1);color:#fff;border:0;border-radius:6px}[data-theme=paper] .cta p{color:rgba(255,255,255,.85)}[data-theme=paper] .cta .btn.primary{background:#fff;color:var(--a1)}
[data-theme=paper] .pill{border-radius:2px;text-transform:uppercase;letter-spacing:.14em;font-size:.72rem}[data-theme=paper] h2{text-align:left}[data-theme=paper] .cta h2{text-align:center}[data-theme=paper] .sub{text-align:left;margin-left:0}
[data-theme=paper] .herophoto,[data-theme=paper] .shot{border-radius:4px}[data-theme=paper] .timeline::before{background:var(--border);opacity:1}
@media(prefers-reduced-motion:reduce){*{animation:none!important;transition:none!important}.reveal{opacity:1;transform:none}}
</style>
</head>
<body id="top"><div id="prog"></div><button class="to-top" id="up" aria-label="Back to top">↑</button>
<div class="blob b1"></div><div class="blob b2"></div><div class="blob b3"></div>
<nav><a class="logo" href="#top">%%BRAND%%</a><div class="links" id="links">%%NAV%%</div><button class="tog" id="tog" aria-label="Toggle theme">◐</button><a class="btn primary" href="#contact">%%CTA%%</a><button class="burger" id="burger" aria-label="Menu">☰</button></nav>
<header class="hero">
 <div><span class="pill reveal">✦ %%BRAND%%</span><h1 class="reveal">%%TAGLINE%%</h1><p class="d reveal">%%DESC%%</p>
  <div class="btns reveal"><a class="btn primary" href="#contact">%%CTA%%</a><a class="btn" href="#features">Explore ↓</a></div></div>
 %%HERO%%
</header>
<main>%%BODY%%</main>
<footer>© %%BRAND%% &nbsp;·&nbsp; %%FOOT%% <div style="margin-top:8px;opacity:.7">Made with AURA</div></footer>
<script>
(function(){
 var $=function(s,c){return(c||document).querySelector(s)},$$=function(s,c){return[].slice.call((c||document).querySelectorAll(s))};
 $('#burger').onclick=function(){$('#links').classList.toggle('open')};$$('#links a').forEach(function(a){a.onclick=function(){$('#links').classList.remove('open')}});
 var io=new IntersectionObserver(function(es){es.forEach(function(e){if(e.isIntersecting){e.target.classList.add('in');io.unobserve(e.target)}})},{threshold:.12});
 $$('.reveal').forEach(function(el){io.observe(el)});
 $$('.tilt').forEach(function(c){c.addEventListener('mousemove',function(e){var r=c.getBoundingClientRect(),x=(e.clientX-r.left)/r.width,y=(e.clientY-r.top)/r.height;
  c.style.transform='perspective(800px) rotateY('+((x-.5)*14)+'deg) rotateX('+((.5-y)*14)+'deg) translateY(-4px)';c.style.setProperty('--mx',x*100+'%');c.style.setProperty('--my',y*100+'%')});
  c.addEventListener('mouseleave',function(){c.style.transform=''})});
 var co=new IntersectionObserver(function(es){es.forEach(function(e){if(!e.isIntersecting)return;co.unobserve(e.target);var el=e.target,raw=el.dataset.count,m=raw.match(/^([^\d-]*)([\d.,]+)(.*)$/);if(!m)return;
  var end=parseFloat(m[2].replace(/,/g,'')),dec=(m[2].split('.')[1]||'').length,t0=null;(function f(t){t0=t0||t;var p=Math.min(1,(t-t0)/1400),v=end*(1-Math.pow(1-p,3));
  el.textContent=m[1]+v.toFixed(dec).replace(/\B(?=(\d{3})+(?!\d))/g,m[2].indexOf(',')>-1?',':'')+m[3];if(p<1)requestAnimationFrame(f)})(performance.now())})},{threshold:.6});
 $$('[data-count]').forEach(function(el){co.observe(el)});
 var root=document.documentElement,pr0=$('#prog'),up=$('#up'),secs=$$('main section[id]');
 try{var sv=localStorage.getItem('theme');if(sv)root.dataset.theme=sv}catch(e){}
 $('#tog').onclick=function(){var cur=root.dataset.theme,nx=cur==='dark'?'light':(cur==='light'?'dark':('%%THEME%%'==='paper'?'dark':'paper'));root.dataset.theme=nx;try{localStorage.setItem('theme',nx)}catch(e){}};
 up.onclick=function(){scrollTo({top:0,behavior:'smooth'})};
 addEventListener('scroll',function(){var h=document.documentElement,m=h.scrollHeight-innerHeight;pr0.style.width=(m>0?scrollY/m*100:0)+'%';up.classList.toggle('show',scrollY>700);
  var cur='';secs.forEach(function(s){if(s.getBoundingClientRect().top<innerHeight*.4)cur=s.id});$$('#links a').forEach(function(a){a.classList.toggle('on',a.getAttribute('href')==='#'+cur)})},{passive:true});
 /* 3D hero: rotating icosahedron + particle shell, pure canvas */
 var cv=$('#orb');if(!cv)return;var cx=cv.getContext('2d'),W,H,dpr=Math.min(2,window.devicePixelRatio||1),mx=0,my=0,t=0;
 function size(){var r=cv.getBoundingClientRect();W=r.width;H=r.height;cv.width=W*dpr;cv.height=H*dpr;cx.setTransform(dpr,0,0,dpr,0,0)}size();addEventListener('resize',size);
 addEventListener('mousemove',function(e){mx=(e.clientX/innerWidth-.5)*2;my=(e.clientY/innerHeight-.5)*2});
 var p=(1+Math.sqrt(5))/2,V=[[-1,p,0],[1,p,0],[-1,-p,0],[1,-p,0],[0,-1,p],[0,1,p],[0,-1,-p],[0,1,-p],[p,0,-1],[p,0,1],[-p,0,-1],[-p,0,1]].map(function(v){var l=Math.hypot(v[0],v[1],v[2]);return[v[0]/l,v[1]/l,v[2]/l]});
 var E=[];for(var i=0;i<12;i++)for(var j=i+1;j<12;j++){if(Math.hypot(V[i][0]-V[j][0],V[i][1]-V[j][1],V[i][2]-V[j][2])<1.1)E.push([i,j])}
 var P=[];for(i=0;i<140;i++){var u=Math.random()*2-1,a=Math.random()*6.283,s=Math.sqrt(1-u*u),R=1.35+Math.random()*.5;P.push([R*s*Math.cos(a),R*u,R*s*Math.sin(a),Math.random()])}
 function rot(v,ax,ay){var x=v[0],y=v[1],z=v[2],c=Math.cos(ay),s=Math.sin(ay),x1=x*c+z*s,z1=-x*s+z*c;c=Math.cos(ax);s=Math.sin(ax);return[x1,y*c-z1*s,y*s+z1*c]}
 function pr(v,sc){var f=3/(3.6-v[2]);return[W/2+v[0]*sc*f,H/2+v[1]*sc*f,f]}
 var a1=getComputedStyle(document.documentElement).getPropertyValue('--a1').trim(),a2=getComputedStyle(document.documentElement).getPropertyValue('--a2').trim();
 function frame(){t+=.006;cx.clearRect(0,0,W,H);var sc=Math.min(W,H)*.3,ax=t*.7+my*.5,ay=t+mx*.6;
  var pts=P.map(function(q){var r=rot(q,ax*.6,ay*.8),o=pr(r,sc);return[o[0],o[1],o[2],q[3]]});
  pts.forEach(function(o){cx.globalAlpha=.25+.5*(o[2]-.7);cx.fillStyle=o[3]>.5?a1:a2;cx.beginPath();cx.arc(o[0],o[1],1.2+o[2]*1.2,0,6.283);cx.fill()});
  var T=V.map(function(v){return rot(v,ax,ay)}),Q=T.map(function(v){return pr(v,sc*1.2)});
  var g=cx.createRadialGradient(W/2,H/2,0,W/2,H/2,sc*1.6);g.addColorStop(0,a1+'33');g.addColorStop(1,'transparent');cx.globalAlpha=1;cx.fillStyle=g;cx.fillRect(0,0,W,H);
  E.forEach(function(e){var A=Q[e[0]],B=Q[e[1]],d=(T[e[0]][2]+T[e[1]][2])/2,gr=cx.createLinearGradient(A[0],A[1],B[0],B[1]);gr.addColorStop(0,a1);gr.addColorStop(1,a2);
   cx.globalAlpha=.35+.45*(d+1)/2;cx.strokeStyle=gr;cx.lineWidth=1.6;cx.beginPath();cx.moveTo(A[0],A[1]);cx.lineTo(B[0],B[1]);cx.stroke()});
  Q.forEach(function(o,k){cx.globalAlpha=.55+.45*(T[k][2]+1)/2;cx.shadowColor=a1;cx.shadowBlur=14;cx.fillStyle='#fff';cx.beginPath();cx.arc(o[0],o[1],3.2*o[2],0,6.283);cx.fill();cx.shadowBlur=0});
  requestAnimationFrame(frame)}
 if(!matchMedia('(prefers-reduced-motion: reduce)').matches)frame();else{t=1;frame=null}
})();
</script>
</body></html>
"""
