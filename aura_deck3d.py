"""aura_deck3d.py (opt-in glossy 3D style) - "make a presentation about X" -> a finished, designed .pptx (beautiful.ai-style smart layouts + 3D shapes).

Pipeline (all automatic):
  info -> outline JSON (cloud/local LLM, each slide gets the best layout) -> designed deck in its own folder -> opens in PowerPoint
Layouts chosen per slide: cards, stats, chart (native editable PowerPoint chart), process (steps), compare (two columns),
statement (one big idea), plus title, agenda and closing slides. Themes: neon (default), light, ocean, sunset.
Optional: GAMMA_API_KEY in .env (Gamma Pro+) lets Gamma design it instead; any failure falls back to the built-in designer.
"""
import json
import os
import re
import time
from pathlib import Path

import requests

import aura_config as cfg
import aura_creations

GAMMA_KEY = os.getenv("GAMMA_API_KEY", "")
FONT = "Segoe UI"

THEMES = {
    "neon": dict(bg=("070B18", "13203F"), text="FFFFFF", sub="9FB3E8", muted="7F8FB5", card=("1B2C57", "0F1A38"),
                 acc=["00E5FF", "7C4DFF", "FF4DA6", "2EE6A6", "FFB020"]),
    "light": dict(bg=("F8FAFD", "E6ECF8"), text="0F172A", sub="475569", muted="94A3B8", card=("FFFFFF", "EEF2FA"),
                  acc=["4F46E5", "0891B2", "E11D48", "059669", "D97706"]),
    "ocean": dict(bg=("04121F", "0B3954"), text="FFFFFF", sub="A5D8F3", muted="6FA3C4", card=("0E2F4F", "0A2038"),
                  acc=["22D3EE", "38BDF8", "34D399", "A78BFA", "FBBF24"]),
    "sunset": dict(bg=("1A0B2E", "44124A"), text="FFFFFF", sub="F5C6E8", muted="C59AC0", card=("3A1650", "24103A"),
                   acc=["FF6B6B", "FFA94D", "FFD43B", "F06595", "B197FC"]),
}
T = THEMES["neon"]


def pick_theme(text):
    t = text.lower()
    if re.search(r"\b(light|white|clean|minimal|corporate|professional|business|formal)\b", t):
        return "light"
    if re.search(r"\b(sunset|warm|purple|pink|creative)\b", t):
        return "sunset"
    if re.search(r"\b(ocean|blue|sea|water|calm)\b", t):
        return "ocean"
    return "neon"


# ------------------------------------------------------------------ outline
OUTLINE_PROMPT = (
    "You design presentations. Return ONLY valid JSON (no markdown fences) in this shape:\n"
    '{"title": "...", "subtitle": "...", "slides": [ {"layout": "cards|stats|chart|process|compare|statement", "title": "...", '
    '"points": ["..",".."], "notes": "what to say, 2 sentences"} ]}\n'
    "Per layout add fields:\n"
    ' - cards: "points" (3 or 4 sentences, max 14 words each)\n'
    ' - stats: "stats": [{"value":"98%%","label":"short label"}] (2 or 3 items, real numbers from the info), plus "points" (up to 3 short takeaways)\n'
    ' - chart: "chart": {"type":"bar|pie|line","title":"...","labels":["A","B"],"values":[1,2]} (ONLY if the info has a real numeric series), plus "points" (2-3 takeaways)\n'
    ' - process: "steps": [{"title":"2-3 words","text":"max 12 words"}] (3 to 5 ordered steps: how it works / workflow / timeline)\n'
    ' - compare: "left": {"title":"..","points":[".."]}, "right": {"title":"..","points":[".."]} (2-3 points each: before/after, option A/B, pros/cons)\n'
    ' - statement: "points": ["one bold sentence, max 18 words"] (key message / conclusion)\n'
    "Rules: exactly %d content slides (not counting the title, agenda and thank-you slides). Mix the layouts so no two neighbouring slides look "
    "alike; use every layout that fits the info. Slide titles are 2-6 words. Flow: problem/background, approach, how it works, results, "
    "conclusion. Use ONLY facts from the info; never invent numbers, names or results. If the info is just a short topic, write accurate "
    "general content without made-up statistics.\n"
    "Topic and info:\n%s")


def _json_from(text):
    text = re.sub(r"^```(?:json)?|```$", "", text.strip(), flags=re.M).strip()
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        raise ValueError("no json")
    return json.loads(m.group(0))


def _fallback_outline(info, n):
    sents = [s.strip() for s in re.split(r"(?<=[.!?])\s+|\n+", info) if len(s.strip()) > 12] or [info]
    title = sents[0][:60].rstrip(".")
    per = max(2, min(4, -(-len(sents) // n)))
    slides = []
    for i in range(0, len(sents), per):
        chunk = [" ".join(s.split()[:14]) for s in sents[i:i + per]]
        slides.append({"layout": "cards", "title": " ".join(chunk[0].split()[:4]).strip(",.") or "Overview", "points": chunk, "notes": " ".join(chunk)})
    return {"title": title.title(), "subtitle": "Project presentation", "slides": slides[:n]}


def _clean_slide(s):
    s["points"] = [str(p) for p in (s.get("points") or [])][:4]
    lay = s.get("layout", "cards")
    if lay == "chart":
        c = s.get("chart") or {}
        try:
            labels, vals = [str(x) for x in c.get("labels", [])], [float(x) for x in c.get("values", [])]
            if len(labels) == len(vals) >= 2:
                s["chart"] = {"type": c.get("type", "bar"), "title": str(c.get("title", "")), "labels": labels[:8], "values": vals[:8]}
            else:
                lay = "cards"
        except Exception:
            lay = "cards"
    if lay == "stats" and not [x for x in (s.get("stats") or []) if isinstance(x, dict) and x.get("value")]:
        lay = "cards"
    if lay == "process":
        st = [x for x in (s.get("steps") or []) if isinstance(x, dict) and x.get("title")][:5]
        if len(st) < 3:
            st = [{"title": " ".join(p.split()[:3]), "text": p} for p in s["points"]][:5]
        s["steps"] = st
        if len(st) < 3:
            lay = "cards"
    if lay == "compare":
        l, r = s.get("left") or {}, s.get("right") or {}
        if not (l.get("points") and r.get("points")):
            lay = "cards"
    if lay in ("cards",) and not s["points"]:
        s["points"] = [s.get("title", "")]
    s["layout"] = lay
    return s


def make_outline(brain, info, n):
    try:
        msgs = [{"role": "system", "content": "You are a precise presentation designer. Output JSON only."},
                {"role": "user", "content": OUTLINE_PROMPT % (n, info[:6000])}]
        raw = "".join(e[1] for e in brain.stream(msgs, num_predict=3000) if e[0] == "text")
        d = _json_from(raw)
        if d.get("slides"):
            d["slides"] = [_clean_slide(s) for s in d["slides"] if isinstance(s, dict)]
            return d
    except Exception as e:
        print("Outline LLM failed, using plain outline:", repr(e)[:120])
    return _fallback_outline(info, n)


# ------------------------------------------------------------------ drawing helpers
from pptx import Presentation  # noqa: E402
from pptx.chart.data import CategoryChartData  # noqa: E402
from pptx.dml.color import RGBColor  # noqa: E402
from pptx.enum.chart import XL_CHART_TYPE, XL_LEGEND_POSITION  # noqa: E402
from pptx.enum.shapes import MSO_SHAPE  # noqa: E402
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN  # noqa: E402
from pptx.util import Inches, Pt  # noqa: E402

NS = 'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"'
A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"


def _rgb(h):
    return RGBColor.from_string(h)


def _el(xml):
    from lxml import etree
    return etree.fromstring(xml)


def _shade(hexcol, f):
    r, g, b = (int(hexcol[i:i + 2], 16) for i in (0, 2, 4))
    return "%02X%02X%02X" % tuple(max(0, min(255, int(v * f))) for v in (r, g, b))


def _style3d(shape, color, depth=60000, bevel=50000, lat=0, lon=0, rev=0, cam="orthographicFront", shadow=True, material="softEdge"):
    """Real PowerPoint 3D formatting: perspective camera + extrusion + bevel + soft shadow."""
    spPr = shape._element.spPr
    for tag in ("effectLst", "scene3d", "sp3d"):
        for old in spPr.findall(A + tag):
            spPr.remove(old)
    if shadow:
        spPr.append(_el('<a:effectLst %s><a:outerShdw blurRad="190500" dist="76200" dir="5400000" algn="t" rotWithShape="0">'
                        '<a:srgbClr val="000000"><a:alpha val="%d"/></a:srgbClr></a:outerShdw></a:effectLst>' % (NS, 55000 if T["bg"][0] < "808080" else 28000)))
    spPr.append(_el('<a:scene3d %s><a:camera prst="%s"><a:rot lat="%d" lon="%d" rev="%d"/></a:camera>'
                    '<a:lightRig rig="threePt" dir="t"/></a:scene3d>' % (NS, cam, lat, lon, rev)))
    spPr.append(_el('<a:sp3d %s extrusionH="%d" prstMaterial="%s"><a:bevelT w="%d" h="%d" prst="circle"/>'
                    '<a:extrusionClr><a:srgbClr val="%s"/></a:extrusionClr></a:sp3d>' % (NS, depth, material, bevel, bevel, color)))


def _grad(shape, c1, c2, angle=90):
    f = shape.fill
    f.gradient()
    f.gradient_angle = angle
    st = f.gradient_stops
    st[0].color.rgb, st[0].position = _rgb(c1), 0
    st[1].color.rgb, st[1].position = _rgb(c2), 1


def _solid3d(slide, kind, x, y, w, h, color, lat=0, lon=0, rev=0, cam="perspectiveContrastingRightFacing", depth=120000):
    s = slide.shapes.add_shape(kind, Inches(x), Inches(y), Inches(w), Inches(h))
    _grad(s, _shade(color, 1.25), _shade(color, 0.55), 315)
    s.line.fill.background()
    _style3d(s, _shade(color, 0.45), depth=depth, bevel=70000, lat=lat, lon=lon, rev=rev, cam=cam, material="plastic")
    return s


def _card(slide, x, y, w, h, accent, shape=MSO_SHAPE.ROUNDED_RECTANGLE):
    c = slide.shapes.add_shape(shape, Inches(x), Inches(y), Inches(w), Inches(h))
    _grad(c, T["card"][0], T["card"][1], 0)
    c.line.color.rgb = _rgb(accent)
    c.line.width = Inches(0.02)
    _style3d(c, _shade(accent, 0.4), depth=70000, bevel=45000, material="softEdge")
    return c


def _text(slide, x, y, w, h, text, size, color=None, bold=False, align=None, anchor=None):
    tb = slide.shapes.add_textbox(Inches(x), Inches(y), Inches(w), Inches(h))
    tf = tb.text_frame
    tf.word_wrap = True
    tf.vertical_anchor = anchor or MSO_ANCHOR.TOP
    p = tf.paragraphs[0]
    p.alignment = align or PP_ALIGN.LEFT
    r = p.add_run()
    r.text = text
    r.font.size, r.font.bold, r.font.name = Pt(size), bold, FONT
    r.font.color.rgb = _rgb(color or T["text"])
    return tb


def _num_badge(slide, x, y, d, label, color):
    _solid3d(slide, MSO_SHAPE.OVAL, x, y, d, d, color, cam="perspectiveFront", depth=90000)
    _text(slide, x, y, d, d, str(label), 20 if d >= 0.6 else 16, "FFFFFF", True, PP_ALIGN.CENTER, MSO_ANCHOR.MIDDLE)


def _fit(text, big, mid, small):
    return big if len(text) < 60 else (mid if len(text) < 95 else small)


def _background(slide):
    bg = slide.background.fill
    bg.gradient()
    bg.gradient_angle = 60
    st = bg.gradient_stops
    st[0].color.rgb, st[0].position = _rgb(T["bg"][0]), 0
    st[1].color.rgb, st[1].position = _rgb(T["bg"][1]), 1


def _new(prs):
    s = prs.slides.add_slide(prs.slide_layouts[6])
    _background(s)
    return s


def _header(s, title, acc, i):
    _solid3d(s, MSO_SHAPE.CUBE, 0.55, 0.45, 0.75, 0.75, acc, lat=1500000, lon=1200000, depth=90000)
    _text(s, 1.55, 0.42, 11, 0.9, title, 34, T["text"], True)


def _chrome(s, idx, total, acc):
    bar = s.shapes.add_shape(MSO_SHAPE.RECTANGLE, Inches(0), Inches(7.38), Inches(13.333 * idx / total), Inches(0.12))
    bar.fill.solid()
    bar.fill.fore_color.rgb = _rgb(acc)
    bar.line.fill.background()
    _text(s, 12.2, 7.0, 1.0, 0.3, "%d / %d" % (idx, total), 11, T["muted"])


def _acc(i, k=0):
    return T["acc"][(i + k) % len(T["acc"])]


# ------------------------------------------------------------------ layouts
def slide_title(prs, d):
    s = _new(prs)
    a = T["acc"]
    _solid3d(s, MSO_SHAPE.CUBE, 8.6, 1.2, 2.3, 2.3, a[0], lat=1500000, lon=1200000)
    _solid3d(s, MSO_SHAPE.CAN, 10.9, 3.4, 1.7, 2.3, a[1], lat=900000, lon=1900000)
    _solid3d(s, MSO_SHAPE.OVAL, 8.3, 4.1, 1.9, 1.9, a[2], cam="perspectiveFront", depth=200000)
    _solid3d(s, MSO_SHAPE.CUBE, 11.2, 1.0, 1.0, 1.0, a[3], lat=1700000, lon=2400000)
    _text(s, 0.8, 1.9, 7.4, 2.7, d.get("title", "Presentation"), 46, T["text"], True)
    line = s.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, Inches(0.85), Inches(4.65), Inches(1.6), Inches(0.09))
    line.fill.solid()
    line.fill.fore_color.rgb = _rgb(a[0])
    line.line.fill.background()
    _text(s, 0.8, 4.85, 7.2, 1.2, d.get("subtitle", ""), 20, T["sub"])
    return s


def slide_agenda(prs, titles, idx, total):
    s = _new(prs)
    _header(s, "Agenda", _acc(0), idx)
    cols = 2 if len(titles) > 4 else 1
    per = -(-len(titles) // cols)
    for k, t in enumerate(titles):
        c, r = divmod(k, per)
        x, y = 1.0 + c * 6.0, 1.7 + r * 1.05
        _num_badge(s, x, y, 0.66, k + 1, _acc(k))
        _text(s, x + 0.95, y, 4.8, 0.7, t, 22, T["text"], False, anchor=MSO_ANCHOR.MIDDLE)
    _chrome(s, idx, total, _acc(0))
    return s


def slide_cards(prs, sd, i, idx, total):
    s = _new(prs)
    acc = _acc(i)
    _header(s, sd.get("title", ""), acc, i)
    pts = (sd.get("points") or [""])[:4]
    top, gap = 1.65, 0.2
    hgt = (5.2 - gap * (len(pts) - 1)) / len(pts)
    for k, p in enumerate(pts):
        y = top + k * (hgt + gap)
        _card(s, 1.0, y, 11.3, hgt, _acc(i, k))
        _num_badge(s, 1.25, y + hgt / 2 - 0.33, 0.66, k + 1, _acc(i, k))
        _text(s, 2.25, y + 0.05, 9.8, hgt - 0.1, p, _fit(p, 22, 19, 16), T["text"], anchor=MSO_ANCHOR.MIDDLE)
    _chrome(s, idx, total, acc)
    return s


def slide_stats(prs, sd, i, idx, total):
    s = _new(prs)
    acc = _acc(i)
    _header(s, sd.get("title", ""), acc, i)
    stats = [x for x in sd["stats"] if isinstance(x, dict) and x.get("value")][:3]
    w = 3.7
    x0 = (13.333 - (len(stats) * w + (len(stats) - 1) * 0.35)) / 2
    for k, st in enumerate(stats):
        x = x0 + k * (w + 0.35)
        _solid3d(s, MSO_SHAPE.CAN, x, 1.7, w, 3.1, _acc(i, k), lat=600000, lon=0, cam="perspectiveFront", depth=100000)
        _text(s, x, 2.3, w, 1.1, str(st["value"]), 46 if len(str(st["value"])) < 7 else 34, "FFFFFF", True, PP_ALIGN.CENTER, MSO_ANCHOR.MIDDLE)
        _text(s, x + 0.25, 3.45, w - 0.5, 1.1, str(st.get("label", "")), 16, "F2F6FF", False, PP_ALIGN.CENTER)
    pts = sd.get("points") or []
    if pts:
        _text(s, 0.9, 5.25, 11.6, 1.5, "   •   ".join(pts[:3]), 15, T["sub"], False, PP_ALIGN.CENTER)
    _chrome(s, idx, total, acc)
    return s


def slide_chart(prs, sd, i, idx, total):
    s = _new(prs)
    acc = _acc(i)
    _header(s, sd.get("title", ""), acc, i)
    c = sd["chart"]
    _card(s, 0.8, 1.6, 7.4, 5.3, acc)
    cd = CategoryChartData()
    cd.categories = c["labels"]
    cd.add_series(c.get("title") or "Value", c["values"])
    kind = {"pie": XL_CHART_TYPE.PIE, "line": XL_CHART_TYPE.LINE_MARKERS}.get(c["type"], XL_CHART_TYPE.COLUMN_CLUSTERED)
    gf = s.shapes.add_chart(kind, Inches(1.0), Inches(1.8), Inches(7.0), Inches(4.9), cd)
    ch = gf.chart
    ch.font.size, ch.font.name = Pt(13), FONT
    ch.font.color.rgb = _rgb(T["text"])
    ch.has_title = bool(c.get("title"))
    if ch.has_title:
        ch.chart_title.text_frame.text = c["title"]
        ch.chart_title.text_frame.paragraphs[0].runs[0].font.size = Pt(15)
        ch.chart_title.text_frame.paragraphs[0].runs[0].font.color.rgb = _rgb(T["sub"])
    plot = ch.plots[0]
    if c["type"] == "pie":
        ch.has_legend = True
        ch.legend.position = XL_LEGEND_POSITION.BOTTOM
        ch.legend.include_in_layout = False
        for k, pt in enumerate(c["values"]):
            p = plot.series[0].points[k]
            p.format.fill.solid()
            p.format.fill.fore_color.rgb = _rgb(_acc(i, k))
        plot.has_data_labels = True
        plot.data_labels.font.size = Pt(13)
        plot.data_labels.font.color.rgb = _rgb("FFFFFF")
    else:
        ch.has_legend = False
        ser = plot.series[0]
        if c["type"] == "line":
            ser.format.line.color.rgb = _rgb(acc)
            ser.format.line.width = Pt(3.5)
            ser.marker.format.fill.solid()
            ser.marker.format.fill.fore_color.rgb = _rgb(acc)
        else:
            ser.format.fill.solid()
            ser.format.fill.fore_color.rgb = _rgb(acc)
            plot.gap_width = 60
        plot.has_data_labels = True
        plot.data_labels.font.size = Pt(12)
        plot.data_labels.font.color.rgb = _rgb(T["text"])
        if c["type"] == "bar" and min(c["values"]) >= 0:
            ch.value_axis.minimum_scale = 0                       # honest bars: always start at zero
        ch.value_axis.major_gridlines.format.line.color.rgb = _rgb(T["muted"])
        ch.value_axis.format.line.fill.background()
        ch.value_axis.tick_labels.font.color.rgb = _rgb(T["sub"])
        ch.category_axis.tick_labels.font.color.rgb = _rgb(T["sub"])
    pts = (sd.get("points") or [])[:3]
    h = 5.3 / max(1, len(pts)) - 0.2
    for k, p in enumerate(pts):
        y = 1.6 + k * (h + 0.2)
        _card(s, 8.5, y, 4.1, h, _acc(i, k + 1))
        _text(s, 8.7, y + 0.05, 3.7, h - 0.1, p, _fit(p, 17, 15, 13), T["text"], anchor=MSO_ANCHOR.MIDDLE)
    _chrome(s, idx, total, acc)
    return s


def slide_process(prs, sd, i, idx, total):
    s = _new(prs)
    acc = _acc(i)
    _header(s, sd.get("title", ""), acc, i)
    st = sd["steps"][:5]
    n = len(st)
    gap = 0.25
    w = (11.9 - gap * (n - 1)) / n
    line = s.shapes.add_shape(MSO_SHAPE.RECTANGLE, Inches(0.8), Inches(2.43), Inches(11.7), Inches(0.06))
    line.fill.solid()
    line.fill.fore_color.rgb = _rgb(T["muted"])
    line.line.fill.background()
    for k, step in enumerate(st):
        x = 0.7 + k * (w + gap)
        _num_badge(s, x + w / 2 - 0.4, 2.0, 0.8, k + 1, _acc(i, k))
        _card(s, x, 3.2, w, 3.4, _acc(i, k))
        _text(s, x + 0.12, 3.35, w - 0.24, 0.8, str(step.get("title", "")), 19 if w > 2.3 else 16, T["text"], True, PP_ALIGN.CENTER, MSO_ANCHOR.MIDDLE)
        _text(s, x + 0.15, 4.2, w - 0.3, 2.3, str(step.get("text", "")), 15 if w > 2.3 else 13, T["sub"], False, PP_ALIGN.CENTER)
    _chrome(s, idx, total, acc)
    return s


def slide_compare(prs, sd, i, idx, total):
    s = _new(prs)
    acc = _acc(i)
    _header(s, sd.get("title", ""), acc, i)
    for k, side in enumerate((sd["left"], sd["right"])):
        x, col = 0.9 + k * 6.05, _acc(i, k)
        _card(s, x, 1.65, 5.75, 5.2, col)
        _solid3d(s, MSO_SHAPE.ROUNDED_RECTANGLE, x + 0.25, 1.85, 5.25, 0.8, col, cam="orthographicFront", depth=60000)
        _text(s, x + 0.25, 1.85, 5.25, 0.8, str(side.get("title", "")), 22, "FFFFFF", True, PP_ALIGN.CENTER, MSO_ANCHOR.MIDDLE)
        pts = [str(p) for p in side.get("points", [])][:3]
        h = 3.9 / max(1, len(pts))
        for j, p in enumerate(pts):
            y = 2.9 + j * h
            dot = s.shapes.add_shape(MSO_SHAPE.OVAL, Inches(x + 0.35), Inches(y + 0.16), Inches(0.2), Inches(0.2))
            dot.fill.solid()
            dot.fill.fore_color.rgb = _rgb(col)
            dot.line.fill.background()
            _text(s, x + 0.7, y, 4.8, h - 0.1, p, _fit(p, 18, 16, 14), T["text"])
    _chrome(s, idx, total, acc)
    return s


def slide_statement(prs, sd, i, idx, total):
    s = _new(prs)
    acc = _acc(i)
    _solid3d(s, MSO_SHAPE.CUBE, 0.9, 0.8, 1.1, 1.1, acc, lat=1500000, lon=1200000)
    _solid3d(s, MSO_SHAPE.OVAL, 11.3, 5.4, 1.2, 1.2, _acc(i, 2), cam="perspectiveFront", depth=150000)
    _text(s, 2.3, 1.05, 9, 0.7, (sd.get("title") or "").upper(), 16, acc, True)
    msg = (sd.get("points") or [sd.get("title", "")])[0]
    _text(s, 1.2, 2.2, 10.9, 3.6, msg, 40 if len(msg) < 90 else 32, T["text"], True, anchor=MSO_ANCHOR.MIDDLE)
    bar = s.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, Inches(2.35), Inches(1.55), Inches(1.4), Inches(0.08))
    bar.fill.solid()
    bar.fill.fore_color.rgb = _rgb(acc)
    bar.line.fill.background()
    _chrome(s, idx, total, acc)
    return s


def slide_end(prs, d):
    s = _new(prs)
    a = T["acc"]
    _solid3d(s, MSO_SHAPE.CUBE, 1.0, 1.4, 1.7, 1.7, a[1], lat=1500000, lon=1200000)
    _solid3d(s, MSO_SHAPE.OVAL, 10.4, 3.9, 1.8, 1.8, a[0], cam="perspectiveFront", depth=200000)
    _solid3d(s, MSO_SHAPE.CAN, 11.0, 1.2, 1.3, 1.9, a[2], lat=900000, lon=1900000)
    _text(s, 0, 2.6, 13.333, 1.4, "Thank You", 60, T["text"], True, PP_ALIGN.CENTER)
    _text(s, 0, 4.1, 13.333, 0.8, "Questions?", 26, T["sub"], False, PP_ALIGN.CENTER)
    return s


LAYOUTS = {"cards": slide_cards, "stats": slide_stats, "chart": slide_chart, "process": slide_process,
           "compare": slide_compare, "statement": slide_statement}


def build_pptx(outline, path, theme="neon"):
    global T
    T = THEMES.get(theme, THEMES["neon"])
    prs = Presentation()
    prs.slide_width, prs.slide_height = Inches(13.333), Inches(7.5)
    slides = outline.get("slides", [])
    agenda = len(slides) >= 5
    total = len(slides) + 2 + (1 if agenda else 0)
    slide_title(prs, outline)
    idx = 2
    if agenda:
        slide_agenda(prs, [s.get("title", "") for s in slides][:8], idx, total)
        idx += 1
    for i, sd in enumerate(slides):
        fn = LAYOUTS.get(sd.get("layout", "cards"), slide_cards)
        s = fn(prs, sd, i + 1, idx, total)
        if sd.get("notes"):
            s.notes_slide.notes_text_frame.text = str(sd["notes"])
        idx += 1
    slide_end(prs, outline)
    prs.save(str(path))
    return path


# ------------------------------------------------------------------ Gamma (optional)
def gamma_deck(outline, info, n, path, log=print):
    hdr = {"X-API-KEY": GAMMA_KEY, "Content-Type": "application/json"}
    base = "https://public-api.gamma.app/v1.0"
    text = "# %s\n%s\n\n" % (outline.get("title", ""), outline.get("subtitle", "")) + "\n\n".join(
        "# %s\n%s" % (s.get("title", ""), "\n".join("- " + p for p in s.get("points", []))) for s in outline.get("slides", []))
    body = {"inputText": text, "textMode": "preserve", "format": "presentation", "numCards": n + 2, "exportAs": "pptx",
            "imageOptions": {"source": "aiGenerated"}}
    try:
        r = requests.post(base + "/generations", json=body, headers=hdr, timeout=30)
        r.raise_for_status()
        gid = r.json().get("generationId") or r.json().get("id")
        for _ in range(60):
            time.sleep(5)
            g = requests.get("%s/generations/%s" % (base, gid), headers=hdr, timeout=30).json()
            st = str(g.get("status", "")).lower()
            if st == "completed":
                url = g.get("exportUrl")
                if not url:
                    return None
                path.write_bytes(requests.get(url, timeout=120).content)
                log("Gamma link: %s" % g.get("gammaUrl", ""))
                return path
            if st == "failed":
                break
    except Exception as e:
        log("Gamma failed (%s) - using the built-in designer." % repr(e)[:100])
    return None


# ------------------------------------------------------------------ public
def parse_request(text):
    """'make a 10 slide light presentation about my weather station ...' -> (topic/info, n)"""
    n = 8
    m = re.search(r"\b(\d{1,2})\s*(?:slides?|pages?|cards?)\b", text, re.I)
    if m:
        n = max(4, min(15, int(m.group(1))))
    t = re.sub(r"\b\d{1,2}\s*(?:slides?|pages?|cards?)\b", "", text, flags=re.I)
    t = re.sub(r"\b(?:all )?by yourself\b|\bon your own\b|\bautomatically\b|\byourself\b", "", t, flags=re.I)
    t = re.sub(r"^.*?\b(?:ppts?|p\.? ?p\.? ?t|pee pee tee|pptx|power ?point|presentations?|presenta\w+|slide ?show|slides?|slide deck|deck)\b\s*"
               r"(?:on|about|for|of|from|regarding|related to)?\s*", "", t.strip(), flags=re.I)
    return t.strip(" .,"), n


def make_deck(brain, info, n=8, log=print, say=None, style_hint=""):
    outline = make_outline(brain, info, n)
    theme = pick_theme(style_hint or info)
    folder = aura_creations.project_dir("presentation", outline.get("title", "deck"))
    path = folder / (re.sub(r"[^\w\- ]+", "", outline.get("title", "presentation")).strip()[:48] + ".pptx")
    made = None
    if GAMMA_KEY:
        if say:
            say("Using Gamma for the design. This takes a minute.")
        made = gamma_deck(outline, info, n, path, log)
    if not made:
        made = build_pptx(outline, path, theme)
    return made, outline
