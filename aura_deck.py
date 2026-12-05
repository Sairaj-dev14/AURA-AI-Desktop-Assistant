"""aura_deck.py - "make a presentation about X" -> a finished, editorial-quality .pptx in its own folder.

Design language (deliberately NOT the usual purple/blue gradient "AI deck"): flat editorial layouts, one accent colour,
serif headlines, generous white space, real topical photos, thin rules, giant numerals, native editable charts.
Palettes (chosen from the topic): paper, ink, forest, swiss, slate.   Say "3D" in the request for the glossy 3D style (aura_deck3d).
Pipeline: info -> outline JSON (LLM picks layout / palette / photo query per slide) -> photos -> deck -> opens in PowerPoint.
Optional: GAMMA_API_KEY (Gamma Pro) lets Gamma design it; any failure falls back to this designer.
"""
import json
import os
import re
import time
from pathlib import Path

import requests

import aura_config as cfg
import aura_creations
import aura_images

GAMMA_KEY = os.getenv("GAMMA_API_KEY", "")
HEAD, BODY = "Georgia", "Calibri"

PALETTES = {
    "paper":  dict(bg="F4EFE6", ink="1B1B1B", muted="6B6458", accent="C2410C", panel="EAE3D5", rule="D3CAB8", on_accent="FFFFFF", dark=False),
    "ink":    dict(bg="111111", ink="F2EDE4", muted="A39E93", accent="F2B705", panel="1D1D1D", rule="383838", on_accent="111111", dark=True),
    "forest": dict(bg="12281E", ink="F1EBDD", muted="A8B5A5", accent="E9B44C", panel="1B3A2B", rule="2F5440", on_accent="12281E", dark=True),
    "swiss":  dict(bg="FFFFFF", ink="0A0A0A", muted="6E6E6E", accent="E10600", panel="F1F1F1", rule="D6D6D6", on_accent="FFFFFF", dark=False),
    "slate":  dict(bg="EDF1F0", ink="15262B", muted="5A6E73", accent="0F766E", panel="DCE5E3", rule="C3D0CD", on_accent="FFFFFF", dark=False),
}
P = PALETTES["paper"]


def pick_palette(request, suggested=None):
    t = (request or "").lower()
    for name, pat in (("ink", r"\b(dark|black|night|cinematic)\b"), ("forest", r"\b(green|forest|nature|eco)\b"),
                      ("swiss", r"\b(white|bold|red|swiss|minimal)\b"), ("slate", r"\b(teal|tech|clean|corporate|professional|business)\b"),
                      ("paper", r"\b(warm|cream|paper|classic|editorial)\b")):
        if re.search(pat, t):
            return name
    return suggested if suggested in PALETTES else "paper"


# ------------------------------------------------------------------ outline
OUTLINE_PROMPT = (
    "You are an art director and writer making a presentation that looks like it was designed by a human studio. Return ONLY valid JSON "
    "(no markdown fences) in this shape:\n"
    '{"title":"...","subtitle":"...","palette":"paper|ink|forest|swiss|slate","cover_image":"2-4 word photo search","closing_image":"2-4 word photo search",'
    '"slides":[{"layout":"cards|stats|chart|process|compare|statement","title":"...","image":"2-4 word photo search or empty","points":[".."],"notes":"what to say, 2 sentences"}]}\n'
    "Palette: paper = warm cream (general/education/culture), ink = dark + amber (tech, cinematic), forest = green (nature, energy, agriculture), "
    "swiss = white + red (business, bold), slate = teal (science, engineering, health).\n"
    "Photo search phrases must be CONCRETE things a camera can see (e.g. \"solar panels rooftop\", \"circuit board close up\", \"students laboratory\"), "
    "never abstract words. Give \"image\" only to cards/statement slides where a photo helps; leave it empty for stats, chart, process and compare slides.\n"
    "Per layout:\n"
    ' - cards: "points" 3 or 4 sentences, max 14 words each\n'
    ' - stats: "stats":[{"value":"98%%","label":"short label"}] 2 or 3 real numbers from the info, plus "points" (up to 3 takeaways)\n'
    ' - chart: "chart":{"type":"bar|pie|line","title":"..","labels":[..],"values":[..]} ONLY with a real numeric series from the info, plus "points" (2-3 takeaways)\n'
    ' - process: "steps":[{"title":"2-3 words","text":"max 12 words"}] 3 to 5 ordered steps\n'
    ' - compare: "left":{"title":"..","points":[".."]}, "right":{"title":"..","points":[".."]} 2-3 points each\n'
    ' - statement: "points":["one bold sentence, max 18 words"]\n'
    "Rules: exactly %d content slides (not counting title, contents and closing). Mix layouts; never two identical layouts in a row. "
    "Titles are 2-6 words and say something (\"Why students need open data\" beats \"Overview\"). Use ONLY facts from the info; never invent numbers, "
    "names or results. If the info is just a short topic, write accurate general content without made-up statistics.\n"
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
    return {"title": title.title(), "subtitle": "A presentation", "slides": slides[:n]}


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
    if lay == "cards" and not s["points"]:
        s["points"] = [s.get("title", "")]
    if lay == "statement" and not s["points"]:
        s["points"] = [s.get("title", "")]
    s["layout"] = lay
    return s


def make_outline(brain, info, n):
    try:
        msgs = [{"role": "system", "content": "You are a precise presentation designer. Output JSON only."},
                {"role": "user", "content": OUTLINE_PROMPT % (n, info[:6000])}]
        raw = "".join(e[1] for e in brain.stream(msgs, num_predict=3200) if e[0] == "text")
        d = _json_from(raw)
        if d.get("slides"):
            d["slides"] = [_clean_slide(s) for s in d["slides"] if isinstance(s, dict)]
            return d
    except Exception as e:
        print("Outline LLM failed, using plain outline:", repr(e)[:120])
    return _fallback_outline(info, n)


# ------------------------------------------------------------------ drawing
from pptx import Presentation  # noqa: E402
from pptx.chart.data import CategoryChartData  # noqa: E402
from pptx.dml.color import RGBColor  # noqa: E402
from pptx.enum.chart import XL_CHART_TYPE, XL_LEGEND_POSITION  # noqa: E402
from pptx.enum.shapes import MSO_SHAPE  # noqa: E402
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN  # noqa: E402
from pptx.util import Emu, Inches, Pt  # noqa: E402

W_IN, H_IN = 13.333, 7.5


def _rgb(h):
    return RGBColor.from_string(h)


def _rect(slide, x, y, w, h, color, alpha=None, shape=MSO_SHAPE.RECTANGLE, line=None, line_w=1.0):
    s = slide.shapes.add_shape(shape, Inches(x), Inches(y), Inches(w), Inches(h))
    if color is None:
        s.fill.background()
    else:
        s.fill.solid()
        s.fill.fore_color.rgb = _rgb(color)
        if alpha is not None:
            from lxml import etree
            clr = s._element.spPr.find("{http://schemas.openxmlformats.org/drawingml/2006/main}solidFill")[0]
            a = etree.SubElement(clr, "{http://schemas.openxmlformats.org/drawingml/2006/main}alpha")
            a.set("val", str(int(alpha * 1000)))
    if line:
        s.line.color.rgb = _rgb(line)
        s.line.width = Pt(line_w)
    else:
        s.line.fill.background()
    s.shadow.inherit = False
    return s


def _text(slide, x, y, w, h, text, size, color=None, bold=False, font=None, align=None, anchor=None, spacing=None, line_spacing=None, italic=False):
    tb = slide.shapes.add_textbox(Inches(x), Inches(y), Inches(w), Inches(h))
    tf = tb.text_frame
    tf.word_wrap = True
    tf.margin_left = tf.margin_right = tf.margin_top = tf.margin_bottom = 0
    tf.vertical_anchor = anchor or MSO_ANCHOR.TOP
    p = tf.paragraphs[0]
    p.alignment = align or PP_ALIGN.LEFT
    if line_spacing:
        p.line_spacing = line_spacing
    r = p.add_run()
    r.text = text
    f = r.font
    f.size, f.bold, f.italic, f.name = Pt(size), bold, italic, font or BODY
    f.color.rgb = _rgb(color or P["ink"])
    if spacing:
        r._r.get_or_add_rPr().set("spc", str(spacing))                  # letter-spacing for small-caps kickers
    return tb


def _bg(slide, color=None):
    f = slide.background.fill
    f.solid()
    f.fore_color.rgb = _rgb(color or P["bg"])


def _pic_fill(slide, path, x, y, w, h):
    """Place a photo so it fills the box exactly (centre crop, no distortion)."""
    from PIL import Image
    with Image.open(path) as im:
        iw, ih = im.size
    pic = slide.shapes.add_picture(str(path), Inches(x), Inches(y), Inches(w), Inches(h))
    box, img = w / h, iw / ih
    if img > box:                        # image is wider: crop left/right
        c = (1 - box / img) / 2
        pic.crop_left = pic.crop_right = c
    else:
        c = (1 - img / box) / 2
        pic.crop_top = pic.crop_bottom = c
    return pic


def _kicker(slide, x, y, text, color=None, w=6):
    _text(slide, x, y, w, 0.3, text.upper(), 11, color or P["accent"], True, BODY, spacing=300)


def _footer(slide, idx, total, title, dark_bg=False):
    c = P["muted"]
    _rect(slide, 0.7, 6.95, W_IN - 1.4, 0.01, P["rule"])
    _text(slide, 0.7, 7.05, 8, 0.25, title.upper(), 9, c, False, BODY, spacing=200)
    _text(slide, W_IN - 1.7, 7.05, 1.0, 0.25, "%02d / %02d" % (idx, total), 9, c, False, BODY, PP_ALIGN.RIGHT)


def _rings(slide, x, y, size, color):
    """Quiet geometric art used when there is no photo: concentric outline circles."""
    for k, f in enumerate((1.0, 0.72, 0.46, 0.22)):
        d = size * f
        _rect(slide, x + (size - d) / 2, y + (size - d) / 2, d, d, None, shape=MSO_SHAPE.OVAL, line=color, line_w=1.25)


def _bullets(slide, x, y, w, points, size, gap=0.2, color=None):
    cy = y
    for p in points:
        lines = max(1, -(-len(p) * size // int(w * 105)))
        h = lines * size * 1.45 / 72
        _rect(slide, x, cy + size * 0.6 / 72, 0.1, 0.1, P["accent"])
        _text(slide, x + 0.32, cy, w - 0.32, h, p, size, color or P["ink"], line_spacing=1.1)
        cy += h + gap
    return cy


# ------------------------------------------------------------------ layouts
def slide_title(prs, d, photo):
    s = prs.slides.add_slide(prs.slide_layouts[6])
    _bg(s)
    if photo:
        _pic_fill(s, photo[0], 7.4, 0, W_IN - 7.4, H_IN)
    else:
        _rect(s, 7.4, 0, W_IN - 7.4, H_IN, P["accent"])
        _rings(s, 8.1, 1.2, 4.9, P["on_accent"])
    _kicker(s, 0.9, 1.35, "Presentation  ·  %s" % time.strftime("%Y"))
    _text(s, 0.9, 1.9, 6.1, 3.0, d.get("title", "Presentation"), 50 if len(d.get("title", "")) < 28 else 40, P["ink"], True, HEAD, line_spacing=0.95)
    _rect(s, 0.9, 5.05, 1.2, 0.05, P["accent"])
    _text(s, 0.9, 5.3, 6.0, 1.2, d.get("subtitle", ""), 18, P["muted"], False, BODY, line_spacing=1.1)
    return s


def slide_agenda(prs, titles, idx, total, deck_title):
    s = prs.slides.add_slide(prs.slide_layouts[6])
    _bg(s)
    _kicker(s, 0.9, 0.9, "Contents")
    _text(s, 0.9, 1.35, 4.2, 2.5, "What we'll cover", 40, P["ink"], True, HEAD, line_spacing=0.95)
    rows = titles[:8]
    h = min(0.72, 5.3 / max(1, len(rows)))
    for k, t in enumerate(rows):
        y = 0.95 + k * h
        _rect(s, 5.6, y + h - 0.02, 7.0, 0.01, P["rule"])
        _text(s, 5.6, y + 0.1, 1.0, h, "%02d" % (k + 1), 22, P["accent"], True, HEAD)
        _text(s, 6.6, y + 0.14, 6.0, h, t, 19, P["ink"], False, BODY)
    _footer(s, idx, total, deck_title)
    return s


def slide_cards(prs, sd, i, idx, total, deck_title, photo):
    s = prs.slides.add_slide(prs.slide_layouts[6])
    _bg(s)
    left = (i % 2 == 0)
    pts = (sd.get("points") or [""])[:4]
    if photo:
        px = 0 if left else W_IN - 5.3
        _pic_fill(s, photo[0], px, 0, 5.3, H_IN)
        tx = 6.0 if left else 0.9
    else:
        _text(s, 0.55 if left else 8.2, 0.9, 4.6, 3.2, "%02d" % i, 150, P["panel"], True, HEAD)
        tx = 0.9 if not left else 5.4
        tx = 0.9
    tw = 6.4 if photo else 9.6
    _kicker(s, tx, 0.95, "%02d — %s" % (i, "Section"))
    _text(s, tx, 1.4, tw, 1.6, sd.get("title", ""), 34, P["ink"], True, HEAD, line_spacing=0.95)
    _rect(s, tx, 3.0, 0.9, 0.04, P["accent"])
    size = 20 if sum(len(p) for p in pts) < 260 else 17
    _bullets(s, tx, 3.3, tw, pts, size)
    _footer(s, idx, total, deck_title)
    return s


def slide_stats(prs, sd, i, idx, total, deck_title, photo=None):
    s = prs.slides.add_slide(prs.slide_layouts[6])
    _bg(s)
    _kicker(s, 0.9, 0.95, "%02d — In numbers" % i)
    _text(s, 0.9, 1.4, 11, 1.0, sd.get("title", ""), 34, P["ink"], True, HEAD)
    stats = [x for x in sd["stats"] if isinstance(x, dict) and x.get("value")][:3]
    colw = (W_IN - 1.8) / len(stats)
    for k, st in enumerate(stats):
        x = 0.9 + k * colw
        if k:
            _rect(s, x - 0.25, 2.9, 0.012, 2.6, P["rule"])
        v = str(st["value"])
        _text(s, x, 2.85, colw - 0.4, 1.5, v, 88 if len(v) <= 4 else (64 if len(v) <= 7 else 44), P["accent"], True, HEAD, anchor=MSO_ANCHOR.MIDDLE)
        _text(s, x, 4.5, colw - 0.5, 1.0, str(st.get("label", "")), 17, P["ink"], False, BODY, line_spacing=1.1)
    pts = sd.get("points") or []
    if pts:
        _text(s, 0.9, 5.85, 11.5, 0.7, "   /   ".join(pts[:3]), 13, P["muted"])
    _footer(s, idx, total, deck_title)
    return s


def slide_chart(prs, sd, i, idx, total, deck_title, photo=None):
    s = prs.slides.add_slide(prs.slide_layouts[6])
    _bg(s)
    c = sd["chart"]
    _kicker(s, 0.9, 0.95, "%02d — Data" % i)
    _text(s, 0.9, 1.4, 4.0, 2.4, sd.get("title", ""), 30, P["ink"], True, HEAD, line_spacing=0.95)
    _bullets(s, 0.9, 3.9, 3.7, (sd.get("points") or [])[:3], 15, gap=0.15)
    _rect(s, 5.2, 0.9, 7.4, 5.8, P["panel"])
    cd = CategoryChartData()
    cd.categories = c["labels"]
    cd.add_series(c.get("title") or "Value", c["values"])
    kind = {"pie": XL_CHART_TYPE.DOUGHNUT, "line": XL_CHART_TYPE.LINE_MARKERS}.get(c["type"], XL_CHART_TYPE.COLUMN_CLUSTERED)
    ch = s.shapes.add_chart(kind, Inches(5.4), Inches(1.15), Inches(7.0), Inches(5.3), cd).chart
    ch.font.size, ch.font.name = Pt(13), BODY
    ch.font.color.rgb = _rgb(P["ink"])
    ch.has_title = bool(c.get("title"))
    if ch.has_title:
        ch.chart_title.text_frame.text = c["title"]
        r = ch.chart_title.text_frame.paragraphs[0].runs[0]
        r.font.size, r.font.bold, r.font.name = Pt(14), True, BODY
        r.font.color.rgb = _rgb(P["muted"])
    plot = ch.plots[0]
    shades = [P["accent"], P["ink"], P["muted"], P["rule"], P["panel"]]
    if c["type"] == "pie":
        ch.has_legend = True
        ch.legend.position = XL_LEGEND_POSITION.BOTTOM
        ch.legend.include_in_layout = False
        for k in range(len(c["values"])):
            pt = plot.series[0].points[k]
            pt.format.fill.solid()
            pt.format.fill.fore_color.rgb = _rgb(shades[k % len(shades)] if k else P["accent"])
        plot.has_data_labels = True
        plot.data_labels.font.size = Pt(12)
        plot.data_labels.font.color.rgb = _rgb(P["bg"])
    else:
        ch.has_legend = False
        ser = plot.series[0]
        if c["type"] == "line":
            ser.format.line.color.rgb = _rgb(P["accent"])
            ser.format.line.width = Pt(3)
            ser.smooth = False
        else:
            plot.gap_width = 55
            ser.format.fill.solid()
            ser.format.fill.fore_color.rgb = _rgb(P["muted"])
            top = max(range(len(c["values"])), key=lambda k: c["values"][k])
            pt = ser.points[top]
            pt.format.fill.solid()
            pt.format.fill.fore_color.rgb = _rgb(P["accent"])           # highlight the key bar only
            if min(c["values"]) >= 0:
                ch.value_axis.minimum_scale = 0
        plot.has_data_labels = True
        plot.data_labels.font.size = Pt(12)
        plot.data_labels.font.bold = True
        plot.data_labels.font.color.rgb = _rgb(P["ink"])
        ch.value_axis.major_gridlines.format.line.color.rgb = _rgb(P["rule"])
        ch.value_axis.format.line.fill.background()
        ch.value_axis.tick_labels.font.color.rgb = _rgb(P["muted"])
        ch.category_axis.tick_labels.font.color.rgb = _rgb(P["ink"])
        ch.category_axis.format.line.color.rgb = _rgb(P["muted"])
    _footer(s, idx, total, deck_title)
    return s


def slide_process(prs, sd, i, idx, total, deck_title, photo=None):
    s = prs.slides.add_slide(prs.slide_layouts[6])
    _bg(s)
    _kicker(s, 0.9, 0.95, "%02d — Process" % i)
    _text(s, 0.9, 1.4, 11, 1.0, sd.get("title", ""), 34, P["ink"], True, HEAD)
    st = sd["steps"][:5]
    n = len(st)
    colw = (W_IN - 1.8) / n
    _rect(s, 0.9, 3.35, W_IN - 1.8, 0.015, P["ink"])
    for k, step in enumerate(st):
        x = 0.9 + k * colw
        _rect(s, x, 3.27, 0.17, 0.17, P["accent"], shape=MSO_SHAPE.OVAL)
        _text(s, x, 2.25, colw - 0.3, 0.9, "%d" % (k + 1), 54, P["accent"], True, HEAD)
        _text(s, x, 3.7, colw - 0.35, 0.8, str(step.get("title", "")), 20, P["ink"], True, HEAD, line_spacing=0.95)
        _text(s, x, 4.5, colw - 0.4, 2.0, str(step.get("text", "")), 15, P["muted"], False, BODY, line_spacing=1.15)
    _footer(s, idx, total, deck_title)
    return s


def slide_compare(prs, sd, i, idx, total, deck_title, photo=None):
    s = prs.slides.add_slide(prs.slide_layouts[6])
    _bg(s)
    _kicker(s, 0.9, 0.95, "%02d — Compared" % i)
    _text(s, 0.9, 1.4, 11, 1.0, sd.get("title", ""), 34, P["ink"], True, HEAD)
    for k, side in enumerate((sd["left"], sd["right"])):
        x = 0.9 + k * 6.0
        _rect(s, x, 2.7, 5.5, 0.06, P["accent"] if k == 0 else P["ink"])
        _text(s, x, 2.95, 5.5, 0.7, str(side.get("title", "")), 26, P["ink"], True, HEAD)
        _bullets(s, x, 3.85, 5.4, [str(p) for p in side.get("points", [])][:3], 17, gap=0.22)
    _footer(s, idx, total, deck_title)
    return s


def slide_statement(prs, sd, i, idx, total, deck_title, photo=None):
    s = prs.slides.add_slide(prs.slide_layouts[6])
    if photo:
        _pic_fill(s, photo[0], 0, 0, W_IN, H_IN)
        _rect(s, 0, 0, W_IN, H_IN, "000000", alpha=58)
        fg, kick = "FFFFFF", "FFFFFF"
    else:
        _bg(s, P["accent"])
        fg, kick = P["on_accent"], P["on_accent"]
        _rings(s, 8.9, 1.2, 5.2, P["on_accent"])
    _kicker(s, 0.9, 0.95, sd.get("title") or "Key idea", kick)
    msg = (sd.get("points") or [sd.get("title", "")])[0]
    _text(s, 0.9, 1.9, 7.2 if not photo else 11.0, 4.2, msg, (44 if len(msg) < 80 else 34) if photo else (38 if len(msg) < 80 else 30), fg, True, HEAD, anchor=MSO_ANCHOR.MIDDLE, line_spacing=1.0)
    _text(s, 0.9, 7.05, 6, 0.25, deck_title.upper(), 9, fg, False, BODY, spacing=200)
    _text(s, W_IN - 1.7, 7.05, 1.0, 0.25, "%02d / %02d" % (idx, total), 9, fg, False, BODY, PP_ALIGN.RIGHT)
    return s


def slide_end(prs, d, photo, credits):
    s = prs.slides.add_slide(prs.slide_layouts[6])
    if photo:
        _pic_fill(s, photo[0], 0, 0, W_IN, H_IN)
        _rect(s, 0, 0, W_IN, H_IN, "000000", alpha=55)
        fg = "FFFFFF"
    else:
        _bg(s, P["ink"] if not P["dark"] else P["panel"])
        fg = P["bg"] if not P["dark"] else P["ink"]
    _rect(s, 0.9, 2.55, 1.2, 0.05, P["accent"])
    _text(s, 0.9, 2.8, 11, 1.6, "Thank you.", 72, fg, True, HEAD)
    _text(s, 0.9, 4.5, 8, 0.8, "Questions and discussion", 20, fg, False, BODY)
    if credits:
        _text(s, 0.9, 6.9, 11.5, 0.4, "Photos: " + "  ·  ".join(credits[:4]), 8, fg, False, BODY)
    return s


LAYOUTS = {"cards": slide_cards, "stats": slide_stats, "chart": slide_chart, "process": slide_process,
           "compare": slide_compare, "statement": slide_statement}


def build_pptx(outline, path, palette="paper", photos=None):
    global P
    P = PALETTES.get(palette, PALETTES["paper"])
    photos = photos or {}
    prs = Presentation()
    prs.slide_width, prs.slide_height = Inches(W_IN), Inches(H_IN)
    slides = outline.get("slides", [])
    agenda = len(slides) >= 5
    total = len(slides) + 2 + (1 if agenda else 0)
    deck_title = outline.get("title", "Presentation")
    credits = [photos[k][1] for k in sorted(photos) if photos[k][1]]
    slide_title(prs, outline, photos.get("cover"))
    idx = 2
    if agenda:
        slide_agenda(prs, [s.get("title", "") for s in slides][:8], idx, total, deck_title)
        idx += 1
    for i, sd in enumerate(slides):
        fn = LAYOUTS.get(sd.get("layout", "cards"), slide_cards)
        ph = photos.get("s%d" % i)
        if fn in (slide_cards, slide_statement):
            s = fn(prs, sd, i + 1, idx, total, deck_title, ph) if fn is slide_cards else fn(prs, sd, i + 1, idx, total, deck_title, ph)
        else:
            s = fn(prs, sd, i + 1, idx, total, deck_title)
        if sd.get("notes"):
            s.notes_slide.notes_text_frame.text = str(sd["notes"])
        idx += 1
    slide_end(prs, outline, photos.get("closing"), credits)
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


def make_deck(brain, info, n=8, log=print, say=None, style_hint="", photos=True):
    outline = make_outline(brain, info, n)
    folder = aura_creations.project_dir("presentation", outline.get("title", "deck"))
    path = folder / (re.sub(r"[^\w\- ]+", "", outline.get("title", "presentation")).strip()[:48] + ".pptx")
    made = None
    if GAMMA_KEY:
        if say:
            say("Using Gamma for the design. This takes a minute.")
        made = gamma_deck(outline, info, n, path, log)
    if not made and re.search(r"\b3 ?d\b|three ?d|glossy", style_hint or "", re.I):
        import aura_deck3d
        made = aura_deck3d.build_pptx(outline, path, aura_deck3d.pick_theme(style_hint))
    if not made:
        found = {}
        if photos:
            q = {"cover": outline.get("cover_image"), "closing": outline.get("closing_image")}
            for i, sd in enumerate(outline.get("slides", [])):
                if sd.get("layout") in ("cards", "statement") and sd.get("image"):
                    q["s%d" % i] = sd["image"]
            try:
                found = aura_images.fetch_many(q, folder / "photos")
            except Exception as e:
                print("photos failed:", repr(e)[:100])
        made = build_pptx(outline, path, pick_palette(style_hint, outline.get("palette")), found)
    return made, outline
