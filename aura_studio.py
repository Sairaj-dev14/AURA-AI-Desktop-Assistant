"""aura_studio.py - "make a website" -> a bespoke, animated, award-style single page.

The chosen AI model (any - see aura_models.py) acts as art director + front-end developer and writes the whole page in a
specific DESIGN DIRECTION. AURA then injects her MOTION KIT so every page moves beautifully whatever model wrote it:
scroll reveals, 3D card tilt, cursor spotlight, magnetic buttons, parallax, count-up numbers, split-text headlines,
marquee, scroll progress. Photos are fetched for every <img data-photo="...">. If the model's page fails validation,
AURA falls back to the template in aura_site.py, so you always get a site.
"""
import json
import random
import re

import aura_creations
import aura_models

DIRECTIONS = {
    "noir":      dict(name="Noir Luxe", when=r"luxury|premium|jewel|fashion|hotel|brand|watch|cinematic|dark|elegant|classy|portfolio|photograph",
                      brief="Black-charcoal canvas (#0B0A0E, #15131B), dusty-purple (#A68CBF) and warm gold (#C9A55C) accents used sparingly. Serif display headlines "
                            "(Cormorant Garamond / Playfair Display) at huge size with tight leading, tiny uppercase letter-spaced labels, hairline gold rules, lots of negative space, "
                            "full-bleed photography with dark gradient overlays, a slow cinematic feel.",
                      fonts="Cormorant+Garamond:wght@500;600;700&family=Inter:wght@400;500;600"),
    "editorial": dict(name="Editorial Paper", when=r"education|school|college|student|culture|food|restaurant|cafe|book|magazine|blog|story|ngo|community|event|travel",
                      brief="Warm paper background (#F4EFE6), near-black ink, ONE confident accent (terracotta #C2410C or deep green). Serif headlines (Fraunces / DM Serif Display), "
                            "grotesk body, oversized numerals, asymmetric magazine grid, thin rules, captions, image crops with offset shadows. Feels printed, human, not templated.",
                      fonts="Fraunces:opsz,wght@9..144,500;9..144,700&family=Inter:wght@400;500;600"),
    "aurora":    dict(name="Aurora Glass", when=r"tech|ai|software|app|startup|saas|cloud|data|robot|code|developer|cyber|electronics|iot|engineering",
                      brief="Deep midnight base (#060814) with soft animated aurora gradient blobs (teal #2DD4BF, violet #8B5CF6, rose #F472B6 at low opacity, blurred), "
                            "frosted-glass cards (backdrop-filter, 1px translucent borders), bento-grid feature layout, big gradient-clipped headline words, mono-font micro labels, glowing hover states.",
                      fonts="Space+Grotesk:wght@500;700&family=Inter:wght@400;500;600&family=JetBrains+Mono:wght@400;500"),
    "swiss":     dict(name="Swiss Bold", when=r"business|agency|consult|finance|bank|law|corporate|studio|design|marketing|product",
                      brief="White/off-white (#FAFAF8) with pure black type and ONE signal colour (red #E10600 or electric blue). Giant grotesk headlines (Archivo / Inter Tight, weight 800, "
                            "tracking -0.04em), strict 12-column grid, huge section numbers, full-width ruled lists, marquee ticker band, brutal-but-refined spacing.",
                      fonts="Archivo:wght@500;700;800&family=Inter:wght@400;500;600"),
    "sunset":    dict(name="Sunset Warm", when=r"fitness|gym|music|festival|party|travel|beach|yoga|kids|fun|game|sport|youth|club",
                      brief="Warm gradient world: deep plum (#2A0F2E) to coral (#FF6B5A) to amber (#FFB24A). Chunky rounded display font (Syne / Outfit 800), pill buttons, sticker-like badges, "
                            "overlapping rounded photo cards with slight rotation, playful but polished, energetic motion.",
                      fonts="Syne:wght@600;700;800&family=Outfit:wght@400;500;600"),
    "forest":    dict(name="Organic Calm", when=r"nature|eco|green|farm|agri|plant|garden|wellness|health|spa|herb|sustain|environment|animal|ngo|jeev",
                      brief="Soft sage and cream (#EEF1E6, #1F3A2B deep green, accent #C9A55C or clay #B7653A), organic blob shapes and curved section dividers, rounded serif headlines "
                            "(DM Serif Display / Young Serif), generous padding, gentle floating motion, nature photography with rounded-arch crops.",
                      fonts="DM+Serif+Display&family=DM+Sans:wght@400;500;600"),
}


def pick_direction(request, hint=""):
    t = ((hint or "") + " " + (request or "")).lower()
    for k, d in DIRECTIONS.items():
        if k in t or d["name"].lower() in t:
            return k
    scored = sorted(DIRECTIONS, key=lambda k: -len(re.findall(DIRECTIONS[k]["when"], t)))
    if scored and re.search(DIRECTIONS[scored[0]]["when"], t):
        return scored[0]
    return random.choice(["noir", "editorial", "aurora", "swiss"])


SYSTEM = ("You are an award-winning creative director and senior front-end developer (Awwwards / FWA level). You write ONE complete, "
          "self-contained index.html: semantic HTML5, a single <style>, small vanilla JS only if needed. No frameworks, no external JS libraries, "
          "no lorem ipsum, no placeholder text, no emoji icons (use inline SVG shapes or CSS). Output ONLY the HTML document, no markdown fences.")

PROMPT = """Design and build a website for this brief.

BRIEF / FACTS (use ONLY these facts; never invent numbers, awards, customers, testimonials, prices or team members):
%(info)s

DESIGN DIRECTION: %(name)s
%(brief)s
Load Google Fonts with: <link href="https://fonts.googleapis.com/css2?family=%(fonts)s&display=swap" rel="stylesheet">

MUST HAVE
- A hero with a huge, memorable headline (max 9 words) and a clear call to action; a sticky minimal nav.
- 6 to 8 sections that suit the topic (e.g. story/about, what we do, numbers ONLY if real, process, gallery/showcase, FAQ, final CTA, footer). Real, specific copy written for this topic.
- Distinctive layout: asymmetry, overlap, big type, intentional negative space. It must NOT look like a generic template or a bootstrap landing page.
- Photography: use <img data-photo="2-4 word concrete photo search" alt="..."> (no src; AURA fills it). Use 3 to 5 photos, each with a different concrete search (things a camera sees).
- Fully responsive (mobile first, clamp() for type), accessible contrast, prefers-reduced-motion respected.

MOTION KIT (already installed by AURA - just add these attributes, do NOT write JS for them):
  data-reveal           fade/slide-up when scrolled into view   (data-reveal="left|right|zoom|up", data-delay="120")
  data-tilt             3D tilt toward the cursor on cards/images
  data-magnetic         button gently follows the cursor
  data-count="98"       number counts up (put the final number; optional data-suffix="%%")
  data-split            headline animates in word by word
  data-parallax="0.15"  element drifts at a different scroll speed
  <div class="marquee"><div class="marquee-track"><span>WORD</span><span>WORD</span>...(repeat the set twice)</div></div>  scrolling ticker band
  Cursor spotlight, scroll progress bar and smooth anchors are automatic.
Use them generously but tastefully (every section should use at least one).

Return the complete HTML now."""


def _clean_html(raw):
    raw = re.sub(r"^```(?:html)?\s*|\s*```\s*$", "", raw.strip(), flags=re.M)
    m = re.search(r"<!DOCTYPE html.*?</html>", raw, re.S | re.I)
    return m.group(0) if m else (raw if "<html" in raw.lower() and "</html>" in raw.lower() else "")


def valid(html):
    h = html.lower()
    return (len(html) > 4000 and "<body" in h and "</html>" in h and h.count("<section") + h.count("<article") + h.count("<header") >= 3
            and "lorem ipsum" not in h and "<script src=" not in h.replace('<script src="https://fonts', ""))


def inject_kit(html):
    kit = KIT_CSS + KIT_JS
    if "</body>" in html:
        return html.replace("</body>", kit + "</body>", 1)
    return html + kit


def fill_photos(html, folder, log=print):
    """Replace every <img data-photo="..."> with a downloaded real photo; on failure turn it into a tasteful gradient block."""
    try:
        import aura_images
    except Exception:
        aura_images = None
    qs = list(dict.fromkeys(re.findall(r'data-photo="([^"]+)"', html)))[:6]
    got = {}
    if aura_images and qs:
        try:
            got = aura_images.fetch_many({"p%d" % i: q for i, q in enumerate(qs)}, folder / "images")
        except Exception as e:
            log("photos skipped: " + repr(e)[:80])
    credits, idx = [], {q: "p%d" % i for i, q in enumerate(qs)}

    def rep(m):
        tag = m.group(0)
        q = re.search(r'data-photo="([^"]+)"', tag).group(1)
        v = got.get(idx.get(q))
        if v and v[0]:
            nm = v[0].name if hasattr(v[0], "name") else str(v[0]).replace("\\", "/").split("/")[-1]
            if v[1]:
                credits.append(v[1])
            tag = re.sub(r'\s+src="[^"]*"', "", tag)
            return tag.replace("<img", '<img src="images/%s" loading="lazy"' % nm, 1)
        return tag.replace("<img", '<img style="display:none" data-nophoto', 1)
    html = re.sub(r"<img\b[^>]*data-photo=[^>]*>", rep, html)
    html = html.replace("</head>", "<style>img[data-nophoto]{display:none!important}[data-photo-wrap]:has(img[data-nophoto]){background:linear-gradient(135deg,var(--a1,#A68CBF),var(--a2,#C9A55C));min-height:220px}</style></head>", 1)
    if credits:
        html = html.replace("</body>", '<div style="text-align:center;font:12px/1.4 system-ui;opacity:.55;padding:14px">Photos: %s</div></body>' % "; ".join(sorted(set(credits))[:4]), 1)
    return html


def make_studio_site(brain, info, style_hint="", log=print):
    """-> (index_path, meta) or None if the model's page didn't pass checks (caller falls back to the template)."""
    cr = aura_models.wrap(brain)
    d_key = pick_direction(info, style_hint)
    d = DIRECTIONS[d_key]
    msgs = [{"role": "system", "content": SYSTEM},
            {"role": "user", "content": PROMPT % dict(info=info[:6000], name=d["name"], brief=d["brief"], fonts=d["fonts"])}]
    raw = "".join(e[1] for e in cr.stream(msgs, num_predict=9000) if e[0] == "text")
    html = _clean_html(raw)
    if not valid(html):
        log("The model's page didn't pass the quality check (%d chars)." % len(html))
        return None
    title = (re.search(r"<title>(.*?)</title>", html, re.S | re.I) or [0, "site"])[1]
    brand = re.split(r"\s[-|–—]\s", title.strip())[0][:40] or "site"
    folder = aura_creations.project_dir("website", brand)
    html = inject_kit(fill_photos(html, folder, log))
    out = folder / "index.html"
    out.write_text(html, encoding="utf-8")
    return out, {"brand": brand, "direction": d["name"], "model": cr.used or "built-in brain"}


KIT_CSS = r"""<style id="aura-kit">
html{scroll-behavior:smooth}
[data-reveal]{opacity:0;transform:translateY(34px);transition:opacity .9s cubic-bezier(.2,.7,.2,1),transform .9s cubic-bezier(.2,.7,.2,1);transition-delay:var(--d,0ms);will-change:transform,opacity}
[data-reveal=left]{transform:translateX(-48px)}[data-reveal=right]{transform:translateX(48px)}[data-reveal=zoom]{transform:scale(.92)}
[data-reveal].in{opacity:1;transform:none}
[data-split] .w{display:inline-block;overflow:hidden;vertical-align:top}[data-split] .w>i{display:inline-block;font-style:inherit;transform:translateY(105%);transition:transform .9s cubic-bezier(.2,.7,.2,1);transition-delay:calc(var(--i)*70ms)}
[data-split].in .w>i{transform:none}
[data-tilt]{transform-style:preserve-3d;transition:transform .25s ease-out;will-change:transform}
[data-magnetic]{transition:transform .25s ease-out;display:inline-block}
.marquee{overflow:hidden;white-space:nowrap}.marquee-track{display:inline-flex;gap:3rem;animation:aura-mq 28s linear infinite;padding-right:3rem}
.marquee:hover .marquee-track{animation-play-state:paused}@keyframes aura-mq{to{transform:translateX(-50%)}}
#aura-bar{position:fixed;top:0;left:0;height:3px;width:0;background:linear-gradient(90deg,var(--a1,#A68CBF),var(--a2,#C9A55C));z-index:9999}
#aura-spot{position:fixed;inset:0;pointer-events:none;z-index:9998;opacity:.0;transition:opacity .4s;background:radial-gradient(520px circle at var(--mx,50%) var(--my,50%),rgba(201,165,92,.10),transparent 60%);mix-blend-mode:plus-lighter}
@media (prefers-reduced-motion:reduce){[data-reveal],[data-split] .w>i{opacity:1!important;transform:none!important;transition:none!important}.marquee-track{animation:none}}
</style>"""

KIT_JS = r"""<script id="aura-kit-js">(function(){
var rm=matchMedia('(prefers-reduced-motion:reduce)').matches,$=function(s,r){return[].slice.call((r||document).querySelectorAll(s))};
$('[data-split]').forEach(function(el){var t=el.textContent.trim().split(/\s+/);el.setAttribute('aria-label',el.textContent.trim());el.innerHTML=t.map(function(w,i){return'<span class="w" aria-hidden="true"><i style="--i:'+i+'">'+w+'</i></span>'}).join(' ')});
$('[data-delay]').forEach(function(el){el.style.setProperty('--d',el.dataset.delay+'ms')});
var io=new IntersectionObserver(function(es){es.forEach(function(e){if(e.isIntersecting){e.target.classList.add('in');io.unobserve(e.target);if(e.target.hasAttribute('data-count'))count(e.target)}})},{threshold:.15,rootMargin:'0px 0px -6% 0px'});
$('[data-reveal],[data-split],[data-count]').forEach(function(el){io.observe(el)});
function count(el){var end=parseFloat(el.dataset.count),suf=el.dataset.suffix||'',dec=(el.dataset.count.split('.')[1]||'').length,t0=null,dur=1600;if(rm||isNaN(end)){el.textContent=el.dataset.count+suf;return}
 (function f(t){if(!t0)t0=t;var p=Math.min((t-t0)/dur,1),e=1-Math.pow(1-p,4);el.textContent=(end*e).toFixed(dec).replace(/\B(?=(\d{3})+(?!\d))/g,',')+suf;if(p<1)requestAnimationFrame(f)})(performance.now())}
if(!rm){
 $('[data-tilt]').forEach(function(el){el.addEventListener('mousemove',function(e){var r=el.getBoundingClientRect(),x=(e.clientX-r.left)/r.width-.5,y=(e.clientY-r.top)/r.height-.5;el.style.transform='perspective(900px) rotateY('+x*10+'deg) rotateX('+(-y*10)+'deg) translateZ(6px)'});el.addEventListener('mouseleave',function(){el.style.transform=''})});
 $('[data-magnetic]').forEach(function(el){el.addEventListener('mousemove',function(e){var r=el.getBoundingClientRect();el.style.transform='translate('+(e.clientX-r.left-r.width/2)*.25+'px,'+(e.clientY-r.top-r.height/2)*.35+'px)'});el.addEventListener('mouseleave',function(){el.style.transform=''})});
 var sp=document.createElement('div');sp.id='aura-spot';document.body.appendChild(sp);addEventListener('mousemove',function(e){sp.style.setProperty('--mx',e.clientX+'px');sp.style.setProperty('--my',e.clientY+'px');sp.style.opacity=1},{passive:true});
}
var bar=document.createElement('div');bar.id='aura-bar';document.body.appendChild(bar);var par=$('[data-parallax]'),tick=false;
function onS(){tick=false;var h=document.documentElement,y=scrollY;bar.style.width=(y/Math.max(1,h.scrollHeight-innerHeight)*100)+'%';if(!rm)par.forEach(function(el){var r=el.getBoundingClientRect();el.style.transform='translate3d(0,'+((r.top+r.height/2-innerHeight/2)*-parseFloat(el.dataset.parallax||.15))+'px,0)'})}
addEventListener('scroll',function(){if(!tick){tick=true;requestAnimationFrame(onS)}},{passive:true});onS();
setTimeout(function(){$('[data-reveal]:not(.in)').forEach(function(el){var r=el.getBoundingClientRect();if(r.top<innerHeight)el.classList.add('in')})},2500);
})();</script>"""
