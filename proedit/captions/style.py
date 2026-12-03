"""Caption presets, grouping and rendering (QPainter, used for preview and export)."""
from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (QColor, QFont, QFontMetricsF, QImage, QPainter, QPainterPath, QPen,
                           QBrush)

from ..core.model import default_caption_style

PRESETS = {
    "Clean": {},
    "Bold Pop": {"font": "Arial Black", "size": 84, "uppercase": True, "highlight_color": "#FFE14D",
                 "outline_width": 8, "animation": "pop", "max_words": 3, "position_y": 70.0},
    "Karaoke": {"font": "Arial", "size": 70, "highlight_color": "#22D3EE", "animation": "karaoke",
                "max_words": 7, "outline_width": 5},
    "Boxed Subtitles": {"font": "Segoe UI", "size": 52, "bold": False, "outline_width": 0,
                        "bg_enabled": True, "bg_opacity": 70, "word_highlight": False, "max_words": 10,
                        "position_y": 88.0},
    "Single Word Punch": {"font": "Impact", "size": 120, "uppercase": True, "word_by_word": True,
                          "animation": "pop", "outline_width": 10, "highlight_color": "#FFFFFF",
                          "position_y": 55.0},
    "Neon Glow": {"font": "Verdana", "size": 72, "color": "#F5E9FF", "highlight_color": "#C026FF",
                  "outline_color": "#7C3AED", "outline_width": 6, "animation": "fade", "max_words": 4},
    "Typewriter": {"font": "Consolas", "size": 56, "bold": False, "animation": "typewriter",
                   "word_highlight": False, "bg_enabled": True, "bg_opacity": 55, "max_words": 8},
    "Bounce Creator": {"font": "Arial Black", "size": 78, "uppercase": True, "highlight_color": "#4ADE80",
                       "outline_width": 8, "animation": "bounce", "max_words": 3, "position_y": 72.0},
    "Minimal Lower Third": {"font": "Segoe UI", "size": 46, "bold": False, "outline_width": 2,
                            "word_highlight": False, "max_words": 12, "position_y": 90.0, "shadow": True},
}


def _user_presets_file():
    from ..paths import templates_dir
    return templates_dir() / "caption_styles.json"


def user_presets() -> dict:
    import json
    try:
        return json.loads(_user_presets_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def all_presets() -> dict:
    """Built-in caption templates followed by the user's saved ones."""
    out = dict(PRESETS)
    out.update(user_presets())
    return out


def save_user_preset(name: str, style: dict) -> None:
    import json
    d = user_presets()
    st = {k: v for k, v in style.items() if k != "preset"}
    d[name] = st
    _user_presets_file().write_text(json.dumps(d, indent=1), encoding="utf-8")


def delete_user_preset(name: str) -> None:
    import json
    d = user_presets()
    if d.pop(name, None) is not None:
        _user_presets_file().write_text(json.dumps(d, indent=1), encoding="utf-8")


def preset_style(name: str) -> dict:
    s = default_caption_style()
    s.update(all_presets().get(name, {}))
    s["preset"] = name
    return s


def segment_words(seg: dict) -> list[dict]:
    """Words with timing. Falls back to even distribution for hand-edited text."""
    words = seg.get("words") or []
    text_words = seg.get("text", "").split()
    if words and len(words) == len(text_words):
        # keep edited spelling while keeping timing
        return [{"start": w["start"], "end": w["end"], "word": tw} for w, tw in zip(words, text_words)]
    n = len(text_words)
    if n == 0:
        return []
    s, e = seg["start"], seg["end"]
    d = (e - s) / n
    return [{"start": s + i * d, "end": s + (i + 1) * d, "word": w} for i, w in enumerate(text_words)]


def build_pages(segments: list, max_words: int) -> list[dict]:
    pages = []
    for seg in segments:
        words = segment_words(seg)
        if not words:
            continue
        if max_words <= 0 or len(words) <= max_words:
            groups = [words]
        else:
            groups = [words[i:i + max_words] for i in range(0, len(words), max_words)]
        for g in groups:
            pages.append({"start": g[0]["start"], "end": g[-1]["end"], "words": g,
                          "speaker": seg.get("speaker", "")})
    # hold each page until the next one starts (small gaps only)
    for a, b in zip(pages, pages[1:]):
        if 0 < b["start"] - a["end"] < 0.6:
            a["end"] = b["start"]
    return pages


def active_page(pages: list, t: float):
    for p in pages:
        if p["start"] <= t < p["end"] + 1e-3:
            return p
    return None


def _font(style: dict, scale: float) -> QFont:
    f = QFont(style.get("font", "Arial"))
    f.setPixelSize(max(4, int(style.get("size", 64) * scale)))
    f.setBold(bool(style.get("bold", True)))
    f.setItalic(bool(style.get("italic", False)))
    return f


def _qcolor(h: str, alpha: int = 255) -> QColor:
    c = QColor(h or "#FFFFFF")
    c.setAlpha(alpha)
    return c


def draw_captions(img: QImage, segments: list, style: dict, t: float, seq_w: int, pages=None) -> None:
    """Draw the caption active at time t onto a QImage (in place)."""
    if pages is None:
        pages = build_pages(segments, int(style.get("max_words", 6)))
    page = active_page(pages, t)
    if page is None:
        return
    W, H = img.width(), img.height()
    scale = W / float(seq_w)
    anim = style.get("animation", "none")
    words = page["words"]
    cur_idx = -1
    for i, w in enumerate(words):
        if w["start"] <= t:
            cur_idx = i
    if style.get("word_by_word"):
        if cur_idx < 0:
            return
        words = [words[cur_idx]]
        cur_idx = 0
    if anim == "typewriter":
        words = [w for w in words if w["start"] <= t] or words[:1]
    texts = [w["word"].upper() if style.get("uppercase") else w["word"] for w in words]

    font = _font(style, scale)
    fm = QFontMetricsF(font)
    space = max(fm.horizontalAdvance(" "), fm.height() * 0.3) + style.get("outline_width", 4) * scale * 2
    max_w = W * 0.88
    # wrap into lines
    lines, line, lw = [], [], 0.0
    for i, tx in enumerate(texts):
        ww = fm.horizontalAdvance(tx)
        if line and lw + space + ww > max_w:
            lines.append(line)
            line, lw = [], 0.0
        line.append((i, tx, ww))
        lw += (space if len(line) > 1 else 0) + ww
    if line:
        lines.append(line)
    max_lines = int(style.get("max_lines", 2)) or len(lines)
    if len(lines) > max_lines:   # keep the lines around the current word
        li = next((k for k, l in enumerate(lines) if any(i == cur_idx for i, _, _ in l)), 0)
        s0 = max(0, min(li, len(lines) - max_lines))
        lines = lines[s0:s0 + max_lines]

    line_h = fm.height() * 1.08
    total_h = line_h * len(lines)
    cx = style.get("position_x", 50.0) / 100 * W
    cy = style.get("position_y", 82.0) / 100 * H - total_h / 2

    # page-level animation
    page_age = t - page["start"]
    opacity = 1.0
    dy = 0.0
    if anim == "fade":
        opacity = min(1.0, page_age / 0.18)
    elif anim == "bounce":
        k = min(1.0, page_age / 0.35)
        dy = -math.sin(k * math.pi) * 0.25 * line_h * (1 - k)
        dy += (1 - min(1.0, page_age / 0.12)) * 0.4 * line_h

    p = QPainter(img)
    p.setRenderHint(QPainter.Antialiasing)
    p.setRenderHint(QPainter.TextAntialiasing)
    p.setOpacity(opacity)

    if style.get("bg_enabled"):
        pad = style.get("bg_padding", 18) * scale
        widest = max(sum(w for _, _, w in l) + space * (len(l) - 1) for l in lines)
        rect = QRectF(cx - widest / 2 - pad, cy + dy - pad * 0.6, widest + pad * 2, total_h + pad * 1.2)
        p.setPen(Qt.NoPen)
        p.setBrush(_qcolor(style.get("bg_color", "#000000"), int(2.55 * style.get("bg_opacity", 60))))
        r = style.get("bg_radius", 12) * scale
        p.drawRoundedRect(rect, r, r)

    outline_w = style.get("outline_width", 4) * scale
    base_col = _qcolor(style.get("color", "#FFFFFF"))
    hi_col = _qcolor(style.get("highlight_color", "#FFD400"))
    out_col = _qcolor(style.get("outline_color", "#000000"))
    highlight = style.get("word_highlight", True)

    y = cy + dy
    for l in lines:
        lw = sum(w for _, _, w in l) + space * (len(l) - 1)
        x = cx - lw / 2
        for (i, tx, ww) in l:
            word = words[i] if i < len(words) else None
            is_cur = (i == cur_idx)
            if anim == "karaoke":
                col = hi_col if (word and word["start"] <= t) else base_col
            else:
                col = hi_col if (highlight and is_cur) else base_col
            ws = 1.0
            if anim == "pop" and is_cur and word:
                age = t - word["start"]
                ws = 1.0 + 0.18 * max(0.0, 1 - age / 0.15)
                ws = max(ws, 1.08)
            path = QPainterPath()
            path.addText(0, 0, font, tx)
            p.save()
            baseline = y + fm.ascent()
            p.translate(x + ww / 2, baseline - fm.ascent() / 2 + fm.descent() / 2)
            p.scale(ws, ws)
            p.translate(-ww / 2, fm.ascent() / 2 - fm.descent() / 2)
            if style.get("shadow", True):
                p.save()
                p.translate(2.5 * scale + 1, 3 * scale + 1)
                p.fillPath(path, QColor(0, 0, 0, 150))
                p.restore()
            if outline_w > 0.3:
                pen = QPen(out_col, outline_w * 2, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
                p.strokePath(path, pen)
            p.fillPath(path, QBrush(col))
            p.restore()
            x += ww + space
        y += line_h
    p.end()


# ---------------------------------------------------------------------------
# Title clips (text layers)
# ---------------------------------------------------------------------------
def default_title() -> dict:
    return {"text": "Your Title", "font": "Arial Black", "size": 110, "color": "#FFFFFF",
            "outline_color": "#7C3AED", "outline_width": 6, "bg_enabled": False,
            "bg_color": "#000000", "bg_opacity": 60, "align": "center", "shadow": True,
            "animation": "fade"}


def draw_title(img: QImage, title: dict, scale: float, age: float, remaining: float) -> None:
    font = QFont(title.get("font", "Arial"))
    font.setPixelSize(max(4, int(title.get("size", 100) * scale)))
    font.setBold(True)
    fm = QFontMetricsF(font)
    lines = title.get("text", "").split("\n")
    W, H = img.width(), img.height()
    lh = fm.height() * 1.05
    total = lh * len(lines)
    y0 = H / 2 - total / 2
    opacity = 1.0
    anim = title.get("animation", "fade")
    dy = 0
    if anim == "fade":
        opacity = max(0.0, min(1.0, age / 0.4, remaining / 0.4))
    elif anim == "slide_up":
        k = min(1.0, age / 0.45)
        dy = (1 - k) ** 3 * H * 0.15
        opacity = min(1.0, age / 0.3, max(0.0, remaining / 0.3))
    elif anim == "pop":
        opacity = min(1.0, max(0.0, remaining / 0.2))
    p = QPainter(img)
    p.setRenderHint(QPainter.Antialiasing)
    p.setOpacity(opacity)
    ow = title.get("outline_width", 0) * scale
    for i, ln in enumerate(lines):
        w = fm.horizontalAdvance(ln)
        al = title.get("align", "center")
        x = (W - w) / 2 if al == "center" else (W * 0.06 if al == "left" else W * 0.94 - w)
        y = y0 + i * lh + fm.ascent() + dy
        path = QPainterPath()
        path.addText(QPointF(0, 0), font, ln)
        p.save()
        p.translate(x, y)
        if anim == "pop":
            s = 1 + 0.3 * max(0.0, 1 - age / 0.25)
            p.translate(w / 2, -fm.ascent() / 2)
            p.scale(s, s)
            p.translate(-w / 2, fm.ascent() / 2)
        if title.get("bg_enabled"):
            pad = 20 * scale
            p.setPen(Qt.NoPen)
            p.setBrush(_qcolor(title.get("bg_color", "#000"), int(2.55 * title.get("bg_opacity", 60))))
            p.drawRoundedRect(QRectF(-pad, -fm.ascent() - pad / 2, w + 2 * pad, fm.height() + pad), 10 * scale, 10 * scale)
        if title.get("shadow", True):
            p.save()
            p.translate(4 * scale, 5 * scale)
            p.fillPath(path, QColor(0, 0, 0, 140))
            p.restore()
        if ow > 0.3:
            p.strokePath(path, QPen(_qcolor(title.get("outline_color")), ow * 2, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.fillPath(path, _qcolor(title.get("color", "#FFFFFF")))
        p.restore()
    p.end()
