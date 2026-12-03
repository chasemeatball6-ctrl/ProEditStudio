"""Timeline panel: multi-track editing with select / razor / ripple / roll tools."""
from __future__ import annotations

import json
import math

from PySide6.QtCore import Qt, QRectF, QPointF, QTimer, Signal, QMimeData
from PySide6.QtGui import (QPainter, QColor, QPen, QFont, QFontMetrics, QAction, QBrush, QPolygonF,
                           QLinearGradient, QCursor)
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QToolButton, QSlider, QScrollBar,
                               QMenu, QInputDialog, QLabel, QButtonGroup, QMessageBox)

from ..core import edit_ops
from ..core.model import Clip, new_id, has_keyframes
from ..render.transitions import TRANSITIONS
from . import theme

HEADER_W = 156
RULER_H = 28
CAPTION_H = 30
EDGE = 7
MIME_MEDIA = "application/x-proedit-media"
MIME_EFFECT = "application/x-proedit-effect"


class TimelineCanvas(QWidget):
    request_context = Signal()

    def __init__(self, state, panel):
        super().__init__()
        self.state = state
        self.panel = panel
        self.pps = 60.0          # pixels per second
        self.scroll_x = 0.0      # pixels
        self.scroll_y = 0
        self.tool = "select"
        self.snapping = True
        self.setMouseTracking(True)
        self.setAcceptDrops(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setMinimumHeight(160)
        self._drag = None
        self._hover = None
        self._drop = None
        self.peaks: dict = {}           # media_id -> np.array or "pending"
        self.thumbs: dict = {}
        self.font_small = QFont()
        self.font_small.setPointSizeF(8)

    # ---------------- geometry ----------------
    def rows(self):
        """List of (kind, track, y, h) from top: captions, video tracks (top = highest), audio."""
        seq = self.state.seq
        out = []
        y = RULER_H - self.scroll_y
        easy = self.state.mode == "easy"
        out.append(("captions", None, y, CAPTION_H))
        y += CAPTION_H + 4
        for tr in reversed(seq.video_tracks):
            h = max(40, tr.height + (10 if easy else 0))
            out.append(("video", tr, y, h))
            y += h
        y += 6
        for tr in seq.audio_tracks:
            h = max(36, tr.height - 6 + (8 if easy else 0))
            out.append(("audio", tr, y, h))
            y += h
        return out

    def content_height(self):
        r = max(self.rows(), key=lambda r: r[2])
        return r[2] + r[3] + self.scroll_y + 20

    def t2x(self, t):
        return HEADER_W + t * self.pps - self.scroll_x

    def x2t(self, x):
        return max(0.0, (x - HEADER_W + self.scroll_x) / self.pps)

    def row_at(self, y):
        for r in self.rows():
            if r[2] <= y < r[2] + r[3]:
                return r
        return None

    def clip_rect(self, row, clip):
        _, _, y, h = row
        return QRectF(self.t2x(clip.start), y + 2, max(2.0, clip.duration * self.pps), h - 4)

    def hit(self, pos):
        """(row, clip, edge) under pos; edge in {None,'start','end'}."""
        row = self.row_at(pos.y())
        if row is None or row[1] is None:
            return row, None, None
        for c in row[1].clips:
            r = self.clip_rect(row, c)
            if r.left() - EDGE <= pos.x() <= r.right() + EDGE and r.top() <= pos.y() <= r.bottom():
                edge = None
                if abs(pos.x() - r.left()) <= EDGE and r.width() > EDGE * 2.5:
                    edge = "start"
                elif abs(pos.x() - r.right()) <= EDGE and r.width() > EDGE * 2.5:
                    edge = "end"
                elif not (r.left() <= pos.x() <= r.right()):
                    continue
                return row, c, edge
        return row, None, None

    def snap_points(self, exclude=()):
        pts = [0.0, self.state.time]
        seq = self.state.seq
        for tr in seq.all_tracks():
            for c in tr.clips:
                if c.id in exclude:
                    continue
                pts += [c.start, c.end]
        pts += [m["t"] for m in seq.markers]
        if self.state.in_point is not None:
            pts.append(self.state.in_point)
        if self.state.out_point is not None:
            pts.append(self.state.out_point)
        return pts

    def snap(self, t, exclude=(), extra_edges=()):
        """Snap t (and optionally offsets) to nearby points within 8 px."""
        if not self.snapping:
            return t, None
        best, bd = None, 8.0 / self.pps
        for p in self.snap_points(exclude):
            for off in (0.0, *extra_edges):
                d = abs((t + off) - p)
                if d < bd:
                    best, bd = p - off, d
        return (best, best) if best is not None else (t, None)

    # ---------------- painting ----------------
    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, False)
        W, H = self.width(), self.height()
        p.fillRect(self.rect(), QColor(theme.BG0))
        seq = self.state.seq
        rows = self.rows()
        sel = set(self.state.selection)
        # track lanes
        for kind, tr, y, h in rows:
            if y + h < RULER_H or y > H:
                continue
            lane = QColor(theme.BG1) if kind != "captions" else QColor("#191920")
            p.fillRect(QRectF(HEADER_W, y, W - HEADER_W, h - 1), lane)
        # in/out range
        if self.state.in_point is not None or self.state.out_point is not None:
            a = self.state.in_point or 0.0
            b = self.state.out_point if self.state.out_point is not None else seq.duration
            p.fillRect(QRectF(self.t2x(a), RULER_H, (b - a) * self.pps, H), QColor(139, 92, 246, 28))
        # grid lines
        self._grid(p, W, H)
        # clips
        p.setClipRect(QRectF(HEADER_W, RULER_H, W - HEADER_W, H - RULER_H))
        for row in rows:
            kind, tr, y, h = row
            if y + h < RULER_H or y > H:
                continue
            if kind == "captions":
                self._draw_captions(p, y, h, W)
                continue
            for c in tr.clips:
                r = self.clip_rect(row, c)
                if r.right() < HEADER_W or r.left() > W:
                    continue
                self._draw_clip(p, kind, tr, c, r, c.id in sel)
        # drag ghost
        if self._drag and self._drag["type"] == "move" and self._drag.get("moved"):
            self._draw_ghost(p, rows)
        if self._drop:
            t, row = self._drop
            if row:
                p.fillRect(QRectF(self.t2x(t), row[2] + 2, 60, row[3] - 4), QColor(34, 211, 238, 90))
        p.setClipping(False)
        # headers
        for row in rows:
            kind, tr, y, h = row
            if y + h < RULER_H or y > H:
                continue
            self._draw_header(p, row)
        # ruler
        self._draw_ruler(p, W)
        # playhead
        x = self.t2x(self.state.time)
        if x >= HEADER_W:
            p.setPen(QPen(QColor(theme.RED), 1.5))
            p.drawLine(QPointF(x, RULER_H - 6), QPointF(x, H))
            p.setBrush(QColor(theme.RED))
            p.setPen(Qt.NoPen)
            p.drawPolygon(QPolygonF([QPointF(x - 6, 2), QPointF(x + 6, 2), QPointF(x + 6, 12),
                                     QPointF(x, RULER_H - 6), QPointF(x - 6, 12)]))
        # snap indicator
        if self._drag and self._drag.get("snapped") is not None:
            sx = self.t2x(self._drag["snapped"])
            p.setPen(QPen(QColor(theme.YELLOW), 1, Qt.DashLine))
            p.drawLine(QPointF(sx, RULER_H), QPointF(sx, H))
        p.end()

    def _grid(self, p, W, H):
        step = self._ruler_step()
        t0 = self.x2t(HEADER_W)
        t = math.floor(t0 / step) * step
        p.setPen(QPen(QColor(255, 255, 255, 10)))
        while self.t2x(t) < W:
            x = self.t2x(t)
            if x >= HEADER_W:
                p.drawLine(QPointF(x, RULER_H), QPointF(x, H))
            t += step

    def _ruler_step(self):
        for s in (1 / 30, 0.1, 0.25, 0.5, 1, 2, 5, 10, 15, 30, 60, 120, 300, 600):
            if s * self.pps >= 70:
                return s
        return 1200

    def _draw_ruler(self, p, W):
        p.fillRect(QRectF(0, 0, W, RULER_H), QColor(theme.BG2))
        p.fillRect(QRectF(0, 0, HEADER_W, RULER_H), QColor(theme.BG0))
        seq = self.state.seq
        step = self._ruler_step()
        t0 = self.x2t(HEADER_W)
        t = math.floor(t0 / step) * step
        p.setFont(self.font_small)
        while self.t2x(t) < W:
            x = self.t2x(t)
            if x >= HEADER_W:
                p.setPen(QColor(theme.TEXT_DIM))
                p.drawLine(QPointF(x, RULER_H - 9), QPointF(x, RULER_H))
                s = int(t)
                lab = f"{s // 60}:{s % 60:02d}" if step >= 1 else f"{s // 60}:{s % 60:02d}.{int(round((t - s) * 100)):02d}"
                p.drawText(QPointF(x + 3, 12), lab)
                for k in range(1, 5):
                    xx = self.t2x(t + step * k / 5)
                    p.drawLine(QPointF(xx, RULER_H - 4), QPointF(xx, RULER_H))
            t += step
        # markers
        for m in seq.markers:
            x = self.t2x(m["t"])
            if x < HEADER_W:
                continue
            p.setBrush(QColor(m.get("color", theme.YELLOW)))
            p.setPen(Qt.NoPen)
            p.drawPolygon(QPolygonF([QPointF(x - 5, RULER_H - 12), QPointF(x + 5, RULER_H - 12), QPointF(x, RULER_H - 4)]))
        # timecode in corner
        from .preview import fmt_tc
        p.setPen(QColor(theme.BLUE))
        f = QFont("Consolas")
        f.setPointSizeF(10)
        p.setFont(f)
        p.drawText(QRectF(6, 0, HEADER_W - 8, RULER_H), Qt.AlignVCenter, fmt_tc(self.state.time, seq.fps))

    def _clip_color(self, kind, c):
        if c.color:
            return QColor(c.color)
        if c.text:
            return QColor(theme.CLIP_TITLE)
        m = self.state.project.media_by_id(c.media_id)
        if kind == "audio":
            return QColor(theme.CLIP_AUDIO)
        if m is None:
            return QColor("#555")
        return QColor({"image": theme.CLIP_IMAGE, "sequence": theme.CLIP_SEQ,
                       "multicam": theme.CLIP_MULTICAM}.get(m.kind, theme.CLIP_VIDEO))

    def _draw_clip(self, p, kind, tr, c, r, selected):
        col = self._clip_color(kind, c)
        if not c.enabled:
            col = QColor(70, 70, 80)
        if tr.locked:
            col = col.darker(140)
        g = QLinearGradient(r.topLeft(), r.bottomLeft())
        g.setColorAt(0, col.lighter(118))
        g.setColorAt(1, col)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setBrush(QBrush(g))
        p.setPen(QPen(QColor(theme.YELLOW) if selected else col.darker(160), 2 if selected else 1))
        p.drawRoundedRect(r.adjusted(0.5, 0.5, -0.5, -0.5), 4, 4)
        p.setRenderHint(QPainter.Antialiasing, False)
        m = self.state.project.media_by_id(c.media_id) if c.media_id else None
        # waveform
        if kind == "audio" and m is not None and r.width() > 4:
            self._draw_wave(p, c, m, r)
        # thumbnail
        if kind == "video" and m is not None and m.kind in ("video", "image") and r.width() > 50 and r.height() > 30:
            th = self.thumbs.get(m.id)
            if th is not None and not isinstance(th, str):
                tw = min(r.width() - 4, r.height() * 16 / 9 - 4)
                p.setOpacity(0.85)
                p.drawImage(QRectF(r.left() + 2, r.top() + 14, tw, r.height() - 16), th)
                p.setOpacity(1)
            elif th is None:
                self.panel.request_thumb(m)
        # transition marker
        if c.transition_in and c.transition_in.get("type"):
            tw = c.transition_in.get("duration", 0.5) * self.pps
            p.setRenderHint(QPainter.Antialiasing, True)
            p.setBrush(QColor(255, 255, 255, 70))
            p.setPen(Qt.NoPen)
            p.drawPolygon(QPolygonF([r.topLeft(), QPointF(r.left() + tw, r.top()), QPointF(r.left(), r.bottom())]))
            p.setRenderHint(QPainter.Antialiasing, False)
        # fades
        fi = c.audio.get("fade_in", 0) if kind == "audio" else 0
        fo = c.audio.get("fade_out", 0) if kind == "audio" else 0
        p.setPen(QPen(QColor(255, 255, 255, 150), 1))
        if fi:
            p.drawLine(QPointF(r.left(), r.bottom()), QPointF(r.left() + fi * self.pps, r.top() + 2))
        if fo:
            p.drawLine(QPointF(r.right() - fo * self.pps, r.top() + 2), QPointF(r.right(), r.bottom()))
        # label
        if r.width() > 24:
            p.setFont(self.font_small)
            p.setPen(QColor("white"))
            label = c.name or (c.text.get("text", "Title") if c.text else "")
            extra = []
            if abs(c.speed - 1) > 1e-6:
                extra.append(f"{c.speed * 100:g}%")
            if c.reverse:
                extra.append("REV")
            if c.effects:
                extra.append("fx")
            if m is not None and m.kind == "multicam":
                extra.append(f"Cam {c.angle + 1}")
            if m is not None and m.missing:
                extra.append("OFFLINE")
            if extra:
                label += "  [" + " · ".join(extra) + "]"
            fm = QFontMetrics(self.font_small)
            p.drawText(QRectF(r.left() + 5, r.top() + 1, r.width() - 8, 14), Qt.AlignLeft | Qt.AlignVCenter,
                       fm.elidedText(label, Qt.ElideRight, int(r.width() - 8)))
        # keyframe diamonds for the selected clip
        if selected:
            times = set()
            for v in list(c.transform.values()) + [x for e in c.effects for x in e["params"].values()] + \
                    list(c.audio.values()):
                if has_keyframes(v):
                    for k in v["k"]:
                        times.add(round(k[0], 3))
            p.setRenderHint(QPainter.Antialiasing, True)
            p.setBrush(QColor(theme.BLUE))
            p.setPen(Qt.NoPen)
            for kt in times:
                x = r.left() + kt * self.pps
                y = r.bottom() - 6
                p.drawPolygon(QPolygonF([QPointF(x, y - 4), QPointF(x + 4, y), QPointF(x, y + 4), QPointF(x - 4, y)]))
            p.setRenderHint(QPainter.Antialiasing, False)

    def _draw_wave(self, p, c, m, r):
        pk = self.peaks.get(m.id)
        if pk is None:
            self.panel.request_peaks(m)
            return
        if isinstance(pk, str) or len(pk) == 0:
            return
        per = 100.0
        x0 = max(r.left(), HEADER_W)
        x1 = min(r.right(), self.width())
        mid = r.center().y() + 4
        hh = (r.height() - 16) / 2
        p.setPen(QPen(QColor(165, 243, 252, 200), 1))
        x = x0
        step = 1.0
        while x < x1:
            t = c.start + (x - r.left()) / self.pps
            st = c.source_time(t)
            st2 = c.source_time(min(c.end - 1e-4, t + step / self.pps))
            i0, i1 = int(min(st, st2) * per), int(max(st, st2) * per) + 1
            if 0 <= i0 < len(pk):
                v = float(pk[i0:max(i0 + 1, min(i1, len(pk)))].max())
                v = min(1.0, v * 1.2)
                p.drawLine(QPointF(x, mid - v * hh), QPointF(x, mid + v * hh))
            x += step

    def _draw_captions(self, p, y, h, W):
        segs = self.state.seq.captions.get("segments", [])
        p.setFont(self.font_small)
        fm = QFontMetrics(self.font_small)
        for i, s in enumerate(segs):
            x0, x1 = self.t2x(s["start"]), self.t2x(s["end"])
            if x1 < HEADER_W or x0 > W:
                continue
            r = QRectF(x0, y + 3, max(2, x1 - x0), h - 6)
            sel = i == self.state.selected_caption
            p.fillRect(r, QColor(theme.PURPLE if sel else "#3B2F6B"))
            p.setPen(QColor("white"))
            p.drawText(r.adjusted(3, 0, -2, 0), Qt.AlignVCenter, fm.elidedText(s["text"], Qt.ElideRight, int(r.width() - 5)))

    def _draw_header(self, p, row):
        kind, tr, y, h = row
        r = QRectF(0, y, HEADER_W - 2, h - 1)
        p.fillRect(r, QColor(theme.BG2))
        p.setPen(QColor(theme.TEXT))
        f = QFont()
        f.setBold(True)
        p.setFont(f)
        if kind == "captions":
            p.drawText(r.adjusted(8, 0, 0, 0), Qt.AlignVCenter, "CC  Captions")
            return
        p.drawText(QRectF(8, y, 40, h), Qt.AlignVCenter, tr.name)
        p.setFont(self.font_small)
        # toggle buttons: eye/mute, solo (audio), lock
        for name, on, x in self._header_buttons(row):
            br = QRectF(x, y + h / 2 - 9, 22, 18)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(theme.PURPLE if on else theme.BG3))
            if name == "S" and on:
                p.setBrush(QColor(theme.YELLOW).darker(130))
            if name == "M" and on:
                p.setBrush(QColor(theme.RED))
            p.drawRoundedRect(br, 3, 3)
            p.setPen(QColor("white"))
            p.drawText(br, Qt.AlignCenter, name)
        if kind == "audio" and tr.role:
            p.setPen(QColor(theme.TEXT_DIM))
            p.drawText(QRectF(8, y + h - 14, 60, 12), Qt.AlignLeft, tr.role)

    def _header_buttons(self, row):
        kind, tr, y, h = row
        if kind == "video":
            return [("👁" if not tr.hidden else "–", not tr.hidden, 54), ("🔒" if tr.locked else "L", tr.locked, 80)]
        return [("M", tr.muted, 54), ("S", tr.solo, 80), ("🔒" if tr.locked else "L", tr.locked, 106)]

    def _draw_ghost(self, p, rows):
        d = self._drag
        p.setPen(QPen(QColor(theme.BLUE), 1, Qt.DashLine))
        p.setBrush(QColor(34, 211, 238, 50))
        for c in d["clips"]:
            row = d["rowmap"].get(c.id)
            if row is None:
                continue
            target = self._shift_row(row, d.get("dtrack", 0))
            r = QRectF(self.t2x(c.start + d["dt"]), target[2] + 2, c.duration * self.pps, target[3] - 4)
            p.drawRoundedRect(r, 4, 4)

    def _shift_row(self, row, dtrack):
        if not dtrack:
            return row
        rows = [r for r in self.rows() if r[0] == row[0]]
        idx = next(i for i, r in enumerate(rows) if r[1] is row[1])
        # video rows are listed top (highest) first -> moving "up" means lower index
        if row[0] == "video":
            ni = min(max(0, idx - dtrack), len(rows) - 1)
        else:
            ni = min(max(0, idx + dtrack), len(rows) - 1)
        return rows[ni]

    # ---------------- interaction ----------------
    def mousePressEvent(self, e):
        self.setFocus()
        pos = e.position()
        st = self.state
        if pos.y() < RULER_H and pos.x() > HEADER_W:
            self._drag = {"type": "scrub"}
            st.set_time(self.x2t(pos.x()))
            return
        if pos.x() < HEADER_W:
            self._header_click(pos, e)
            return
        row, clip, edge = self.hit(pos)
        if row and row[0] == "captions":
            self._caption_click(pos)
            if e.button() == Qt.LeftButton:
                hit = self._caption_hit(pos)
                if hit:
                    i, cedge = hit
                    seg = st.seq.captions["segments"][i]
                    self._drag = {"type": "caption", "i": i, "edge": cedge, "t0": self.x2t(pos.x()),
                                  "orig": (seg["start"], seg["end"]),
                                  "words": [dict(w) for w in seg.get("words") or []],
                                  "snap": st.undo.snapshot(), "moved": False}
            return
        if e.button() == Qt.RightButton:
            if clip is not None and clip.id not in st.selection:
                st.select([c.id for c in st.seq.linked_clips(clip)])
            self._context_menu(e.globalPosition().toPoint(), row, clip, self.x2t(pos.x()))
            return
        if e.button() == Qt.MiddleButton:
            self._drag = {"type": "pan", "x": pos.x(), "sx": self.scroll_x}
            return
        if clip is None:
            if not (e.modifiers() & (Qt.ControlModifier | Qt.ShiftModifier)):
                st.select([])
            st.set_time(self.x2t(pos.x()))
            self._drag = {"type": "scrub"}
            return
        if row[1].locked:
            st.status.emit("Track is locked")
            return
        alt = bool(e.modifiers() & Qt.AltModifier)
        if self.tool == "razor":
            t = self.x2t(pos.x())
            t = edit_ops.snap_time(st.seq, self.snap(t)[0])
            ids = {clip.id} if alt else {c.id for c in st.seq.linked_clips(clip)}
            with st.edit("Razor cut"):
                edit_ops.split_at(st.seq, t, ids)
            return
        # selection
        group = [clip] if alt else st.seq.linked_clips(clip)
        if e.modifiers() & (Qt.ControlModifier | Qt.ShiftModifier):
            ids = list(st.selection)
            if clip.id in ids:
                ids = [i for i in ids if i not in {c.id for c in group}]
            else:
                ids += [c.id for c in group]
            st.select(ids)
        elif clip.id not in st.selection:
            st.select([c.id for c in group])
        snap = st.undo.snapshot()
        if edge and self.tool in ("select", "ripple", "roll"):
            neighbor = None
            if self.tool == "roll":
                for c in row[1].clips:
                    if edge == "end" and abs(c.start - clip.end) < 0.05 and c is not clip:
                        neighbor = c
                    if edge == "start" and abs(c.end - clip.start) < 0.05 and c is not clip:
                        neighbor = c
            self._drag = {"type": "trim", "clip": clip, "edge": edge, "row": row, "snap": snap,
                          "orig": clip.to_dict(), "neighbor": neighbor,
                          "norig": neighbor.to_dict() if neighbor else None,
                          "group": [] if alt else [c for c in group if c is not clip],
                          "gorig": {c.id: c.to_dict() for c in group}}
            return
        sel = st.selected_clips()
        rowmap = {}
        for r_ in self.rows():
            if r_[1] is None:
                continue
            for c in r_[1].clips:
                if c.id in st.selection:
                    rowmap[c.id] = r_
        self._drag = {"type": "move", "clips": sel, "x0": pos.x(), "y0": pos.y(), "dt": 0.0, "dtrack": 0,
                      "rowmap": rowmap, "snap": snap, "moved": False, "row": row}

    def mouseMoveEvent(self, e):
        pos = e.position()
        d = self._drag
        if d is None:
            row, clip, edge = self.hit(pos)
            if row and row[0] == "captions" and pos.x() > HEADER_W:
                hit = self._caption_hit(pos)
                self.setCursor(Qt.ArrowCursor if not hit else
                               (Qt.OpenHandCursor if hit[1] == "body" else Qt.SizeHorCursor))
                return
            if pos.x() > HEADER_W and clip is not None:
                if self.tool == "razor":
                    self.setCursor(Qt.IBeamCursor)
                elif edge:
                    self.setCursor(Qt.SizeHorCursor)
                else:
                    self.setCursor(Qt.OpenHandCursor)
            else:
                self.setCursor(Qt.ArrowCursor)
            return
        st = self.state
        if d["type"] == "caption":
            self._caption_drag(d, self.x2t(pos.x()) - d["t0"])
            return
        if d["type"] == "scrub":
            t = self.x2t(pos.x())
            if self.snapping and not (e.modifiers() & Qt.ShiftModifier):
                t = self.snap(t)[0]
            st.set_time(t)
            self._autoscroll(pos.x())
            return
        if d["type"] == "pan":
            self.scroll_x = max(0.0, d["sx"] - (pos.x() - d["x"]))
            self.panel.sync_scroll()
            self.update()
            return
        if d["type"] == "move":
            dt = (pos.x() - d["x0"]) / self.pps
            if abs(pos.x() - d["x0"]) < 3 and abs(pos.y() - d["y0"]) < 3 and not d["moved"]:
                return
            d["moved"] = True
            clips = d["clips"]
            first = min(c.start for c in clips)
            dt = max(-first, dt)
            span = max(c.end for c in clips) - first
            snapped_start, sp = self.snap(first + dt, exclude={c.id for c in clips}, extra_edges=(span,))
            if sp is not None:
                dt = snapped_start - first
            d["snapped"] = sp
            d["dt"] = dt
            # vertical move (rows) — measured in track heights
            dy = pos.y() - d["y0"]
            rh = d["row"][3]
            d["dtrack"] = int(round(-dy / rh)) if d["row"][0] == "video" else int(round(dy / rh))
            self.update()
            self._autoscroll(pos.x())
            return
        if d["type"] == "trim":
            self._trim_move(d, pos, e)

    def _trim_move(self, d, pos, e):
        st = self.state
        seq = st.seq
        clip = d["clip"]
        Clip_ = Clip
        # restore originals, then apply the new trim
        orig = Clip_.from_dict(d["orig"])
        clip.start, clip.duration, clip.in_point = orig.start, orig.duration, orig.in_point
        clip.transform, clip.effects, clip.audio = orig.transform, orig.effects, orig.audio
        if d["neighbor"] is not None:
            no = Clip_.from_dict(d["norig"])
            n = d["neighbor"]
            n.start, n.duration, n.in_point = no.start, no.duration, no.in_point
            n.transform, n.effects, n.audio = no.transform, no.effects, no.audio
        t = self.x2t(pos.x())
        t, sp = self.snap(t, exclude={clip.id})
        d["snapped"] = sp
        t = edit_ops.snap_time(seq, t)
        m = st.project.media_by_id(clip.media_id) if clip.media_id else None
        unlimited = m is None or m.kind in ("image",) or clip.text
        mdur = m.duration if (m is not None and not unlimited) else 1e9
        if m is not None and m.kind == "sequence":
            ns = st.project.sequence_by_id(m.sequence_id)
            mdur = ns.duration if ns else 1e9
        track = d["row"][1]
        minlen = 1.0 / seq.fps
        if d["edge"] == "start":
            lo = clip.start - (clip.in_point / clip.speed if not clip.reverse else (mdur - clip.source_out) / clip.speed)
            if self.tool == "select":
                prev_end = max([c.end for c in track.clips if c is not clip and c.end <= orig.start + 1e-6] or [0.0])
                lo = max(lo, prev_end)
            t = min(max(t, lo, 0.0), clip.end - minlen)
        else:
            hi = clip.start + ((mdur - clip.in_point) / clip.speed if not clip.reverse else clip.source_out / clip.speed)
            if self.tool == "select":
                next_start = min([c.start for c in track.clips if c is not clip and c.start >= orig.end - 1e-6] or [1e9])
                hi = min(hi, next_start)
            t = max(min(t, hi), clip.start + minlen)
        if self.tool == "roll" and d["neighbor"] is not None:
            n = d["neighbor"]
            left, right = (clip, n) if d["edge"] == "end" else (n, clip)
            edit_ops.roll_edit(seq, left, right, t)
        elif self.tool == "ripple":
            # restore everything first (ripple moved other clips)
            st.undo._set(st.project.__class__.from_dict(json.loads(d["snap"])))
            tr2, c2 = st.seq.find_clip(clip.id)
            d["clip"] = c2
            d["row"] = (d["row"][0], tr2, d["row"][2], d["row"][3])
            edit_ops.ripple_trim(st.seq, tr2, c2, d["edge"], t)
        else:
            if d["edge"] == "start":
                edit_ops.trim_start(clip, t)
            else:
                edit_ops.trim_end(clip, t)
            # linked clips follow the same trim
            for g in d["group"]:
                go = Clip_.from_dict(d["gorig"][g.id])
                g.start, g.duration, g.in_point = go.start, go.duration, go.in_point
                if d["edge"] == "start" and abs(go.start - orig.start) < 1e-6:
                    edit_ops.trim_start(g, clip.start)
                elif d["edge"] == "end" and abs(go.end - orig.end) < 1e-6:
                    edit_ops.trim_end(g, clip.end)
        st.changed()
        self.update()

    def mouseReleaseEvent(self, e):
        d = self._drag
        self._drag = None
        st = self.state
        if d is None:
            return
        if d["type"] == "move" and d["moved"] and (abs(d["dt"]) > 1e-9 or d["dtrack"]):
            dt = d["dt"]
            with st.edit("Move clips"):
                # group by kind so audio/video move with their own track offsets
                edit_ops.move_clips(st.seq, d["clips"], dt, d["dtrack"])
        elif d["type"] == "trim":
            st.undo.push_snapshot("Trim clip", d["snap"])
            st.changed()
        elif d["type"] == "caption" and d["moved"]:
            st.undo.push_snapshot("Retime caption", d["snap"])
            st.changed()
            self.panel.caption_selected.emit(d["i"])
        self.update()

    def mouseDoubleClickEvent(self, e):
        row, clip, edge = self.hit(e.position())
        if row and row[0] == "captions":
            self.panel.open_captions.emit()
            return
        if clip is not None:
            self.panel.inspect.emit()

    def wheelEvent(self, e):
        dy = e.angleDelta().y()
        if e.modifiers() & Qt.ControlModifier:
            t = self.x2t(e.position().x())
            self.set_zoom(self.pps * (1.15 if dy > 0 else 1 / 1.15), anchor_t=t, anchor_x=e.position().x())
        elif e.modifiers() & Qt.ShiftModifier or abs(e.angleDelta().x()) > abs(dy):
            delta = dy if abs(dy) > abs(e.angleDelta().x()) else e.angleDelta().x()
            self.scroll_x = max(0.0, self.scroll_x - delta)
            self.panel.sync_scroll()
        else:
            maxy = max(0, self.content_height() - self.height())
            self.scroll_y = int(min(max(0, self.scroll_y - dy / 2), maxy))
            self.panel.sync_scroll()
        self.update()

    def set_zoom(self, pps, anchor_t=None, anchor_x=None):
        pps = min(max(pps, 0.5), 2000)
        if anchor_t is None:
            anchor_t = self.state.time
            anchor_x = self.t2x(anchor_t)
        self.pps = pps
        self.scroll_x = max(0.0, anchor_t * pps - (anchor_x - HEADER_W))
        self.panel.sync_scroll()
        self.update()

    def zoom_to_fit(self):
        d = max(5.0, self.state.seq.duration)
        self.pps = max(0.5, (self.width() - HEADER_W - 30) / d)
        self.scroll_x = 0
        self.panel.sync_scroll()
        self.update()

    def _autoscroll(self, x):
        if x > self.width() - 20:
            self.scroll_x += 15
        elif x < HEADER_W + 10 and self.scroll_x > 0:
            self.scroll_x = max(0, self.scroll_x - 15)
        else:
            return
        self.panel.sync_scroll()

    def ensure_visible(self, t):
        x = self.t2x(t)
        if x > self.width() - 40:
            self.scroll_x += x - (self.width() - 40) + (self.width() - HEADER_W) * 0.3
            self.panel.sync_scroll()
        elif x < HEADER_W:
            self.scroll_x = max(0.0, t * self.pps - 40)
            self.panel.sync_scroll()

    # ---------------- headers ----------------
    def _header_click(self, pos, e):
        row = self.row_at(pos.y())
        if row is None or row[1] is None:
            return
        kind, tr, y, h = row
        for name, on, x in self._header_buttons(row):
            if x <= pos.x() <= x + 22 and y + h / 2 - 9 <= pos.y() <= y + h / 2 + 9:
                with self.state.edit("Track setting"):
                    if kind == "video" and x == 54:
                        tr.hidden = not tr.hidden
                    elif kind == "audio" and x == 54:
                        tr.muted = not tr.muted
                    elif kind == "audio" and x == 80:
                        tr.solo = not tr.solo
                    else:
                        tr.locked = not tr.locked
                return
        if e.button() == Qt.RightButton:
            self._track_menu(e.globalPosition().toPoint(), tr)

    def _track_menu(self, gpos, tr):
        st = self.state
        m = QMenu(self)
        m.addAction(f"Add {tr.kind} track", lambda: self._add_track(tr.kind))
        m.addAction("Rename track…", lambda: self._rename_track(tr))
        d = m.addAction("Delete track", lambda: self._del_track(tr))
        d.setEnabled(len(st.seq.video_tracks if tr.kind == "video" else st.seq.audio_tracks) > 1)
        if tr.kind == "audio":
            rm = m.addMenu("Track role (for ducking)")
            for role in ("dialogue", "music", ""):
                a = rm.addAction(role or "none", lambda r=role: self._set_role(tr, r))
                a.setCheckable(True)
                a.setChecked(tr.role == role)
        hm = m.addMenu("Track height")
        for lab, hh in (("Small", 40), ("Medium", 56), ("Large", 90)):
            hm.addAction(lab, lambda v=hh: self._set_height(tr, v))
        m.exec(gpos)

    def _set_height(self, tr, h):
        tr.height = h
        self.state.changed()
        self.update()

    def _set_role(self, tr, r):
        with self.state.edit("Track role"):
            tr.role = r

    def _add_track(self, kind):
        with self.state.edit("Add track"):
            edit_ops.add_track(self.state.seq, kind)

    def _del_track(self, tr):
        if tr.clips and QMessageBox.question(self, "Delete track", f"Delete {tr.name} and its clips?") != QMessageBox.Yes:
            return
        with self.state.edit("Delete track"):
            edit_ops.remove_track(self.state.seq, tr)

    def _rename_track(self, tr):
        name, ok = QInputDialog.getText(self, "Rename track", "Name:", text=tr.name)
        if ok and name:
            with self.state.edit("Rename track"):
                tr.name = name

    def _caption_hit(self, pos):
        """(index, 'start'|'end'|'body') of the caption block under pos, or None."""
        segs = self.state.seq.captions.get("segments", [])
        x = pos.x()
        for i, sg in enumerate(segs):
            x0, x1 = self.t2x(sg["start"]), self.t2x(sg["end"])
            if x0 - 4 <= x <= x1 + 4:
                g = min(6.0, (x1 - x0) / 4)
                if abs(x - x0) <= g:
                    return i, "start"
                if abs(x - x1) <= g:
                    return i, "end"
                if x0 <= x <= x1:
                    return i, "body"
        return None

    def _caption_drag(self, d, dt):
        """Retime (edge) or move (body) a caption; word timings follow, neighbours are never overlapped."""
        segs = self.state.seq.captions["segments"]
        i = d["i"]
        if i >= len(segs):
            return
        seg = segs[i]
        s0, e0 = d["orig"]
        lo = segs[i - 1]["end"] if i > 0 else 0.0
        hi = segs[i + 1]["start"] if i + 1 < len(segs) else float("inf")
        if d["edge"] == "start":
            ns, ne = min(max(lo, s0 + dt), e0 - 0.1), e0
        elif d["edge"] == "end":
            ns, ne = s0, max(min(hi, e0 + dt), s0 + 0.1)
        else:
            dt = min(max(dt, lo - s0), hi - e0)
            ns, ne = s0 + dt, e0 + dt
        seg["start"], seg["end"] = ns, ne
        if d["words"]:
            k = (ne - ns) / max(1e-6, e0 - s0)
            seg["words"] = [dict(w, start=ns + (w["start"] - s0) * k, end=ns + (w["end"] - s0) * k)
                            for w in d["words"]]
        d["moved"] = True
        self.state.changed()
        self.update()

    def _caption_click(self, pos):
        t = self.x2t(pos.x())
        segs = self.state.seq.captions.get("segments", [])
        idx = next((i for i, s in enumerate(segs) if s["start"] <= t <= s["end"]), -1)
        self.state.selected_caption = idx
        self.state.set_time(t)
        self.panel.caption_selected.emit(idx)
        self.update()

    # ---------------- context menu ----------------
    def _context_menu(self, gpos, row, clip, t):
        st = self.state
        win = self.panel.window()
        m = QMenu(self)
        acts = getattr(win, "actions_map", {})

        def add(name):
            if name in acts:
                m.addAction(acts[name])

        if clip is None:
            m.addAction("Close gap here", lambda: self._close_gap(t))
            m.addAction("Add title here", lambda: self._add_title(t))
            add("paste")
            add("add_marker")
            m.exec(gpos)
            return
        for n in ("cut", "copy", "paste", None, "delete", "ripple_delete", "split", None, "speed",
                  "reverse", "freeze", "detach_audio", "nest", "enable", None):
            if n is None:
                m.addSeparator()
            else:
                add(n)
        tm = m.addMenu("Transition in")
        for k, v in TRANSITIONS.items():
            tm.addAction(v, lambda kk=k: self.panel.set_transition(kk))
        tm.addAction("None", lambda: self.panel.set_transition(""))
        for n in ("normalize", "stabilize", "scene_split", "track_motion", "reset_transform"):
            add(n)
        cm = m.addMenu("Label color")
        for name, col in (("Default", ""), ("Purple", "#7C3AED"), ("Blue", "#2563EB"), ("Cyan", "#0891B2"),
                          ("Green", "#16A34A"), ("Orange", "#EA580C"), ("Red", "#DC2626"), ("Pink", "#DB2777")):
            cm.addAction(name, lambda c=col: self._color(c))
        m.addAction("Rename…", lambda: self._rename_clip(clip))
        mm = self.state.project.media_by_id(clip.media_id) if clip.media_id else None
        if mm is not None and mm.kind == "multicam":
            am = m.addMenu("Switch camera angle")
            for i, a in enumerate(mm.angles):
                am.addAction(f"Cam {i + 1}: {a.get('name', '')}", lambda i=i: self.panel.multicam_switch(i))
        m.exec(gpos)

    def _color(self, col):
        with self.state.edit("Label color"):
            for c in self.state.selected_clips():
                c.color = col

    def _rename_clip(self, clip):
        name, ok = QInputDialog.getText(self, "Rename clip", "Name:", text=clip.name)
        if ok:
            with self.state.edit("Rename clip"):
                clip.name = name

    def _close_gap(self, t):
        with self.state.edit("Close gap"):
            if not edit_ops.close_gap_at(self.state.seq, t):
                self.state.status.emit("No empty gap across all tracks at this point")

    def _add_title(self, t):
        with self.state.edit("Add title"):
            c = edit_ops.add_title(self.state.seq, t)
        self.state.select([c.id])

    # ---------------- drag & drop from library / effects ----------------
    def dragEnterEvent(self, e):
        md = e.mimeData()
        if md.hasFormat(MIME_MEDIA) or md.hasFormat(MIME_EFFECT) or md.hasUrls():
            e.acceptProposedAction()

    def dragMoveEvent(self, e):
        pos = e.position()
        t = self.x2t(pos.x())
        t, _ = self.snap(t)
        self._drop = (t, self.row_at(pos.y()))
        self.update()
        e.acceptProposedAction()

    def dragLeaveEvent(self, e):
        self._drop = None
        self.update()

    def dropEvent(self, e):
        self._drop = None
        md = e.mimeData()
        pos = e.position()
        t = self.snap(self.x2t(pos.x()))[0]
        row = self.row_at(pos.y())
        st = self.state
        if md.hasFormat(MIME_EFFECT):
            data = json.loads(bytes(md.data(MIME_EFFECT)).decode())
            r, clip, _ = self.hit(pos)
            if clip is not None:
                st.select([clip.id])
                self.panel.apply_effect_payload.emit(data)
            else:
                st.status.emit("Drop effects onto a clip")
            e.acceptProposedAction()
            return
        if md.hasUrls() and not md.hasFormat(MIME_MEDIA):
            paths = [u.toLocalFile() for u in md.urls() if u.isLocalFile()]
            self.panel.import_and_place.emit(paths, t)
            e.acceptProposedAction()
            return
        ids = json.loads(bytes(md.data(MIME_MEDIA)).decode())
        vt = at = 0
        if row and row[1] is not None:
            if row[0] == "video":
                vt = st.seq.video_tracks.index(row[1])
            else:
                at = st.seq.audio_tracks.index(row[1])
        placed = []
        with st.edit("Add to timeline"):
            for mid in ids:
                m = st.project.media_by_id(mid)
                if m is None:
                    continue
                cl = edit_ops.add_media_to_timeline(st.project, st.seq, m, t, vt, at)
                placed += cl
                if cl:
                    t = max(c.end for c in cl)
        st.select([c.id for c in placed])
        e.acceptProposedAction()


class TimelinePanel(QWidget):
    inspect = Signal()
    open_captions = Signal()
    caption_selected = Signal(int)
    apply_effect_payload = Signal(dict)
    import_and_place = Signal(list, float)
    thumb_needed = Signal(object)

    def __init__(self, state):
        super().__init__()
        self.state = state
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        bar = QHBoxLayout()
        bar.setContentsMargins(6, 4, 6, 4)
        self.tool_group = QButtonGroup(self)
        self.tool_buttons = {}
        for key, label, tip in (("select", "⮝ Select", "Selection tool (V) – move & trim clips"),
                                ("razor", "✂ Razor", "Razor tool (C) – click to cut clips"),
                                ("ripple", "⇿ Ripple", "Ripple trim (B) – trimming shifts later clips"),
                                ("roll", "⇹ Roll", "Rolling edit (N) – move a cut between two clips")):
            b = QToolButton()
            b.setText(label)
            b.setToolTip(tip)
            b.setCheckable(True)
            b.clicked.connect(lambda _=False, k=key: self.set_tool(k))
            self.tool_group.addButton(b)
            self.tool_buttons[key] = b
            bar.addWidget(b)
        self.tool_buttons["select"].setChecked(True)
        self.snap_btn = QToolButton()
        self.snap_btn.setText("🧲 Snap")
        self.snap_btn.setCheckable(True)
        self.snap_btn.setChecked(True)
        self.snap_btn.setToolTip("Snapping (S)")
        self.snap_btn.toggled.connect(self._snap)
        bar.addWidget(self.snap_btn)
        split = QToolButton()
        split.setText("✂ Split at playhead")
        split.setToolTip("Split selected (or all) clips at the playhead (Ctrl+K)")
        split.clicked.connect(lambda: self.window().actions_map["split"].trigger())
        bar.addWidget(split)
        self.split_btn = split
        bar.addStretch(1)
        self.info = QLabel("")
        self.info.setProperty("dim", True)
        bar.addWidget(self.info)
        for txt, tip, fn in (("＋V", "Add video track", lambda: self.canvas._add_track("video")),
                             ("＋A", "Add audio track", lambda: self.canvas._add_track("audio")),
                             ("⤢", "Zoom to fit (\\)", lambda: self.canvas.zoom_to_fit())):
            b = QToolButton()
            b.setText(txt)
            b.setToolTip(tip)
            b.clicked.connect(fn)
            bar.addWidget(b)
            if txt.startswith("＋"):
                setattr(self, "addv_btn" if "V" in txt else "adda_btn", b)
        self.zoom = QSlider(Qt.Horizontal)
        self.zoom.setRange(0, 1000)
        self.zoom.setFixedWidth(140)
        self.zoom.setToolTip("Timeline zoom (Ctrl+wheel, +/-)")
        self.zoom.valueChanged.connect(self._zoom_slider)
        bar.addWidget(self.zoom)
        lay.addLayout(bar)
        body = QHBoxLayout()
        body.setSpacing(0)
        self.canvas = TimelineCanvas(state, self)
        body.addWidget(self.canvas, 1)
        self.vbar = QScrollBar(Qt.Vertical)
        self.vbar.valueChanged.connect(self._vscroll)
        body.addWidget(self.vbar)
        lay.addLayout(body, 1)
        self.hbar = QScrollBar(Qt.Horizontal)
        self.hbar.valueChanged.connect(self._hscroll)
        lay.addWidget(self.hbar)
        self._sync_zoom_slider()
        state.project_changed.connect(self._refresh)
        state.selection_changed.connect(self.canvas.update)
        state.time_changed.connect(self._time)
        state.mode_changed.connect(self._mode)
        self._mode(state.mode)
        self._refresh()

    # tools
    def set_tool(self, key):
        self.canvas.tool = key
        self.tool_buttons[key].setChecked(True)
        self.state.status.emit(f"Tool: {key}")

    def _snap(self, on):
        self.canvas.snapping = on

    def _mode(self, mode):
        easy = mode == "easy"
        for k in ("ripple", "roll"):
            self.tool_buttons[k].setVisible(not easy)
        self.canvas.update()

    # scrolling
    def sync_scroll(self):
        c = self.canvas
        total = max(c.state.seq.duration + 30, (c.width() - HEADER_W) / c.pps) * c.pps
        self.hbar.blockSignals(True)
        self.hbar.setRange(0, int(max(0, total - (c.width() - HEADER_W))))
        self.hbar.setPageStep(max(1, c.width() - HEADER_W))
        self.hbar.setValue(int(c.scroll_x))
        self.hbar.blockSignals(False)
        self.vbar.blockSignals(True)
        self.vbar.setRange(0, int(max(0, c.content_height() - c.height())))
        self.vbar.setPageStep(max(1, c.height()))
        self.vbar.setValue(int(c.scroll_y))
        self.vbar.blockSignals(False)
        self._sync_zoom_slider()

    def _hscroll(self, v):
        self.canvas.scroll_x = float(v)
        self.canvas.update()

    def _vscroll(self, v):
        self.canvas.scroll_y = v
        self.canvas.update()

    def _zoom_slider(self, v):
        pps = 0.5 * (4000 ** (v / 1000))
        if abs(pps - self.canvas.pps) / self.canvas.pps > 0.01:
            self.canvas.set_zoom(pps)

    def _sync_zoom_slider(self):
        v = int(1000 * math.log(self.canvas.pps / 0.5) / math.log(4000))
        self.zoom.blockSignals(True)
        self.zoom.setValue(v)
        self.zoom.blockSignals(False)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.sync_scroll()

    def _refresh(self):
        seq = self.state.seq
        n = sum(len(t.clips) for t in seq.all_tracks())
        self.info.setText(f"{seq.name} · {len(seq.video_tracks)}V {len(seq.audio_tracks)}A · {n} clips")
        self.sync_scroll()
        self.canvas.update()

    def _time(self, t):
        if self.state.player and self.state.player.playing:
            self.canvas.ensure_visible(t)
        self.canvas.update()

    # helpers used by main window ------------------------------------------
    def request_peaks(self, m):
        if m.id in self.canvas.peaks:
            return
        self.canvas.peaks[m.id] = "pending"
        from ..media.decoder import get_audio_source

        def work(task):
            return get_audio_source(m.path).peaks(100)

        def done(pk):
            self.canvas.peaks[m.id] = pk
            self.canvas.update()

        # called from paintEvent: start the task from the event loop, never mid-paint
        QTimer.singleShot(0, lambda: self.state.run_task(
            f"Waveform {m.name}", work, done, lambda err: self.canvas.peaks.__setitem__(m.id, "err")))

    def request_thumb(self, m):
        if m.id in self.canvas.thumbs:
            return
        self.canvas.thumbs[m.id] = "pending"
        from .media_panel import make_thumbnail

        def work(task):
            return make_thumbnail(m, 160, 90)

        def done(img):
            self.canvas.thumbs[m.id] = img
            self.canvas.update()

        QTimer.singleShot(0, lambda: self.state.run_task(
            f"Thumbnail {m.name}", work, done, lambda err: self.canvas.thumbs.__setitem__(m.id, "err")))

    def set_transition(self, kind):
        clips = self.state.selected_clips()
        if not clips:
            return
        with self.state.edit("Set transition"):
            for c in clips:
                c.transition_in = {"type": kind, "duration": min(1.0, c.duration / 2)} if kind else {}

    def multicam_switch(self, angle):
        st = self.state
        clip = st.primary_clip()
        if clip is None:
            return
        with st.edit("Switch angle"):
            edit_ops.multicam_switch(st.seq, clip, st.time, angle)
