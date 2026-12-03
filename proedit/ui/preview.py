"""Program monitor: video preview, transport controls, on-screen transform handles."""
from __future__ import annotations

import math

from PySide6.QtCore import Qt, QRectF, QPointF, Signal
from PySide6.QtGui import QPainter, QColor, QPen, QImage, QFont
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QToolButton, QLabel, QComboBox,
                               QSizePolicy, QCheckBox)

from ..core.model import param_value, set_keyframe, has_keyframes
from . import theme


def fmt_tc(t: float, fps: float) -> str:
    t = max(0.0, t)
    f = int(round(t * fps))
    fr = int(round(fps))
    ff = f % fr
    s = f // fr
    return f"{s // 3600:02d}:{(s // 60) % 60:02d}:{s % 60:02d}:{ff:02d}"


class VideoCanvas(QWidget):
    resized = Signal()

    def __init__(self, state):
        super().__init__()
        self.state = state
        self.image: QImage | None = None
        self.show_safe = False
        self.setMinimumSize(320, 180)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self._drag = None
        self.setMouseTracking(True)

    def frame_rect(self) -> QRectF:
        seq = self.state.seq
        W, H = self.width(), self.height()
        k = min(W / seq.width, H / seq.height)
        w, h = seq.width * k, seq.height * k
        return QRectF((W - w) / 2, (H - h) / 2, w, h)

    def set_image(self, img: QImage):
        self.image = img
        self.update()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.resized.emit()

    def _clip_box(self, clip):
        """Approximate on-screen rectangle of the selected clip (for the move handle)."""
        seq = self.state.seq
        fr = self.frame_rect()
        k = fr.width() / seq.width
        local = self.state.time - clip.start
        tf = clip.transform
        m = self.state.project.media_by_id(clip.media_id) if clip.media_id else None
        if m is None:
            sw, sh = seq.width, seq.height
        elif m.kind == "sequence":
            sw, sh = seq.width, seq.height
        else:
            sw, sh = max(1, m.width or seq.width), max(1, m.height or seq.height)
        fit = tf.get("fit", "fit")
        if fit == "fill":
            f = max(seq.width / sw, seq.height / sh)
        elif fit == "none":
            f = 1.0
        elif fit == "stretch":
            sw, sh, f = seq.width, seq.height, 1.0
        else:
            f = min(seq.width / sw, seq.height / sh)
        sc = param_value(tf["scale"], local) / 100
        w, h = sw * f * sc * k, sh * f * sc * k
        cx = fr.center().x() + param_value(tf["pos_x"], local) * k
        cy = fr.center().y() + param_value(tf["pos_y"], local) * k
        return QRectF(cx - w / 2, cy - h / 2, w, h), param_value(tf["rotation"], local)

    def paintEvent(self, e):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(theme.BG0))
        fr = self.frame_rect()
        if self.image is not None:
            p.setRenderHint(QPainter.SmoothPixmapTransform)
            p.drawImage(fr, self.image)
        else:
            p.fillRect(fr, QColor("#000"))
        if self.show_safe:
            pen = QPen(QColor(255, 255, 255, 90), 1, Qt.DashLine)
            p.setPen(pen)
            for m in (0.05, 0.1):
                p.drawRect(fr.adjusted(fr.width() * m, fr.height() * m, -fr.width() * m, -fr.height() * m))
            p.drawLine(QPointF(fr.center().x() - 10, fr.center().y()), QPointF(fr.center().x() + 10, fr.center().y()))
            p.drawLine(QPointF(fr.center().x(), fr.center().y() - 10), QPointF(fr.center().x(), fr.center().y() + 10))
        clip = self.state.primary_clip()
        if clip is not None and clip.start <= self.state.time < clip.end and \
                (clip.text or (self.state.project.media_by_id(clip.media_id) and
                               self.state.project.media_by_id(clip.media_id).kind != "audio")):
            r, rot = self._clip_box(clip)
            p.save()
            p.translate(r.center())
            p.rotate(rot)
            p.setPen(QPen(QColor(theme.BLUE), 1.5))
            p.setBrush(Qt.NoBrush)
            rr = QRectF(-r.width() / 2, -r.height() / 2, r.width(), r.height())
            p.drawRect(rr)
            p.setBrush(QColor(theme.BLUE))
            for pt in (rr.topLeft(), rr.topRight(), rr.bottomLeft(), rr.bottomRight()):
                p.drawRect(QRectF(pt.x() - 4, pt.y() - 4, 8, 8))
            p.restore()
        p.end()

    # --- direct manipulation: drag = move, corner drag / wheel = scale ------------
    def mousePressEvent(self, e):
        clip = self.state.primary_clip()
        if e.button() != Qt.LeftButton or clip is None or not (clip.start <= self.state.time < clip.end):
            return
        r, _ = self._clip_box(clip)
        pos = e.position()
        corner = any((QPointF(pt) - pos).manhattanLength() < 14 for pt in
                     (r.topLeft(), r.topRight(), r.bottomLeft(), r.bottomRight()))
        if not r.adjusted(-10, -10, 10, 10).contains(pos):
            return
        local = self.state.time - clip.start
        self._drag = {"clip": clip, "start": pos, "corner": corner, "snap": self.state.undo.snapshot(),
                      "px": param_value(clip.transform["pos_x"], local),
                      "py": param_value(clip.transform["pos_y"], local),
                      "sc": param_value(clip.transform["scale"], local), "center": r.center()}

    def mouseMoveEvent(self, e):
        d = self._drag
        if not d:
            clip = self.state.primary_clip()
            if clip and clip.start <= self.state.time < clip.end:
                r, _ = self._clip_box(clip)
                self.setCursor(Qt.SizeAllCursor if r.contains(e.position()) else Qt.ArrowCursor)
            return
        seq = self.state.seq
        k = self.frame_rect().width() / seq.width
        clip = d["clip"]
        local = self.state.time - clip.start
        if d["corner"]:
            c = d["center"]
            d0 = math.hypot(d["start"].x() - c.x(), d["start"].y() - c.y())
            d1 = math.hypot(e.position().x() - c.x(), e.position().y() - c.y())
            self._set(clip, "scale", max(1.0, d["sc"] * d1 / max(d0, 1)), local)
        else:
            dx = (e.position().x() - d["start"].x()) / k
            dy = (e.position().y() - d["start"].y()) / k
            nx, ny = d["px"] + dx, d["py"] + dy
            if e.modifiers() & Qt.ShiftModifier:
                if abs(dx) > abs(dy):
                    ny = d["py"]
                else:
                    nx = d["px"]
            self._set(clip, "pos_x", nx, local)
            self._set(clip, "pos_y", ny, local)
        self.state.changed()
        self.state.selection_changed.emit()

    def _set(self, clip, name, value, local):
        prm = clip.transform[name]
        if has_keyframes(prm):
            set_keyframe(prm, local, value)
        else:
            prm["v"] = value

    def mouseReleaseEvent(self, e):
        if self._drag:
            self.state.undo.push_snapshot("Transform clip", self._drag["snap"])
            self._drag = None

    def wheelEvent(self, e):
        clip = self.state.primary_clip()
        if clip is None or not (clip.start <= self.state.time < clip.end) or not (e.modifiers() & Qt.ControlModifier):
            return
        local = self.state.time - clip.start
        snap = self.state.undo.snapshot()
        sc = param_value(clip.transform["scale"], local)
        self._set(clip, "scale", max(1.0, sc * (1.05 if e.angleDelta().y() > 0 else 1 / 1.05)), local)
        self.state.undo.push_snapshot("Scale clip", snap)
        self.state.changed()
        self.state.selection_changed.emit()


class PreviewPanel(QWidget):
    def __init__(self, state, player):
        super().__init__()
        self.state = state
        self.player = player
        lay = QVBoxLayout(self)
        lay.setContentsMargins(4, 4, 4, 4)
        lay.setSpacing(4)
        self.canvas = VideoCanvas(state)
        lay.addWidget(self.canvas, 1)

        bar = QHBoxLayout()
        self.tc = QLabel("00:00:00:00")
        self.tc.setStyleSheet(f"font-family: Consolas, monospace; font-size: 13pt; color: {theme.BLUE};")
        bar.addWidget(self.tc)
        bar.addStretch(1)

        def btn(text, tip, slot, w=34):
            b = QToolButton()
            b.setText(text)
            b.setToolTip(tip)
            b.setMinimumWidth(w)
            b.clicked.connect(slot)
            bar.addWidget(b)
            return b

        btn("⇤", "Go to start (Home)", lambda: state.set_time(0))
        btn("◁|", "Previous frame (Left)", lambda: state.frame_step(-1))
        self.play_btn = btn("▶", "Play / Pause (Space)", player.toggle, 46)
        self.play_btn.setStyleSheet(f"QToolButton {{ background: {theme.PURPLE}; color: white; font-size: 13pt; }}")
        btn("|▷", "Next frame (Right)", lambda: state.frame_step(1))
        btn("⇥", "Go to end (End)", lambda: state.set_time(state.seq.duration))
        btn("[", "Mark In (I)", self.mark_in, 26)
        btn("]", "Mark Out (O)", self.mark_out, 26)
        self.loop_btn = btn("⟲", "Loop playback between In/Out", self.toggle_loop)
        self.loop_btn.setCheckable(True)
        bar.addStretch(1)
        self.safe = QCheckBox("Guides")
        self.safe.setToolTip("Show title/action safe guides")
        self.safe.toggled.connect(self._safe)
        bar.addWidget(self.safe)
        self.quality = QComboBox()
        self.quality.addItems(["Auto", "Full", "1/2", "1/4"])
        self.quality.setToolTip("Preview resolution (lower = smoother playback). Export always uses full quality.")
        self.quality.currentIndexChanged.connect(self._quality)
        bar.addWidget(self.quality)
        self.dur = QLabel("")
        self.dur.setProperty("dim", True)
        bar.addWidget(self.dur)
        lay.addLayout(bar)

        player.frame_ready.connect(self._frame)
        player.playing_changed.connect(lambda p: self.play_btn.setText("❚❚" if p else "▶"))
        state.time_changed.connect(self._time)
        state.project_changed.connect(self._update_dur)
        state.selection_changed.connect(self.canvas.update)
        self.canvas.resized.connect(self._resized)

    def _safe(self, on):
        self.canvas.show_safe = on
        self.canvas.update()

    def _quality(self, i):
        self.player.quality = ["auto", "full", "half", "quarter"][i]
        self.player.request_frame()

    def _resized(self):
        dpr = self.canvas.devicePixelRatioF()
        fr = self.canvas.frame_rect()
        self.player.target_size = (int(fr.width() * dpr), int(fr.height() * dpr))
        self.player.request_frame()

    def _frame(self, img, t):
        self.canvas.set_image(img)

    def _time(self, t):
        self.tc.setText(fmt_tc(t, self.state.seq.fps))

    def _update_dur(self):
        seq = self.state.seq
        self.dur.setText(f"{seq.width}×{seq.height} · {seq.fps:g} fps · {fmt_tc(seq.duration, seq.fps)}")
        self.canvas.update()

    def mark_in(self):
        self.state.in_point = self.state.time
        self.state.project_changed.emit()

    def mark_out(self):
        self.state.out_point = self.state.time
        self.state.project_changed.emit()

    def toggle_loop(self):
        self.player.loop = self.loop_btn.isChecked()
