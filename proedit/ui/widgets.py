"""Reusable editor widgets (keyframable param rows, colour buttons, collapsible sections)."""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal, QTimer
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QWidget, QHBoxLayout, QVBoxLayout, QLabel, QSlider, QDoubleSpinBox,
                               QToolButton, QPushButton, QColorDialog, QFrame, QSizePolicy)

from ..core.model import param_value, set_keyframe, remove_keyframe, has_keyframes
from . import theme


class EditSession:
    """Groups a burst of live edits (slider drags) into one undo step."""

    def __init__(self, state, label="Edit"):
        self.state = state
        self.label = label
        self.snap = None
        self.timer = QTimer()
        self.timer.setSingleShot(True)
        self.timer.setInterval(600)
        self.timer.timeout.connect(self.commit)

    def touch(self, label=None):
        if self.snap is None:
            self.snap = self.state.undo.snapshot()
        if label:
            self.label = label
        self.timer.start()

    def commit(self):
        if self.snap is not None:
            self.state.undo.push_snapshot(self.label, self.snap)
            self.snap = None


class ColorButton(QPushButton):
    changed = Signal(str)

    def __init__(self, color="#FFFFFF"):
        super().__init__()
        self.setFixedWidth(60)
        self.set_color(color)
        self.clicked.connect(self._pick)

    def set_color(self, c):
        self._c = c or "#000000"
        self.setStyleSheet(f"background: {self._c}; border: 1px solid {theme.BORDER}; border-radius: 4px; min-height: 18px;")

    def color(self):
        return self._c

    def _pick(self):
        c = QColorDialog.getColor(QColor(self._c), self, "Pick color")
        if c.isValid():
            self.set_color(c.name())
            self.changed.emit(c.name())


class Section(QFrame):
    def __init__(self, title, expanded=True):
        super().__init__()
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 2, 0, 2)
        lay.setSpacing(2)
        self.btn = QToolButton()
        self.btn.setText(("▾ " if expanded else "▸ ") + title)
        self.btn.setCheckable(True)
        self.btn.setChecked(expanded)
        self.btn.setStyleSheet(f"QToolButton {{ text-align: left; font-weight: 600; color: {theme.BLUE}; padding: 4px; }}")
        self.btn.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.btn.toggled.connect(self._toggle)
        self.title = title.replace("&", "&&")
        self.btn.setText(("▾ " if expanded else "▸ ") + self.title)
        self.header = QHBoxLayout()
        self.header.addWidget(self.btn, 1)
        lay.addLayout(self.header)
        self.body = QWidget()
        self.body_lay = QVBoxLayout(self.body)
        self.body_lay.setContentsMargins(8, 0, 4, 4)
        self.body_lay.setSpacing(3)
        lay.addWidget(self.body)
        self.body.setVisible(expanded)

    def _toggle(self, on):
        self.btn.setText(("▾ " if on else "▸ ") + self.title)
        self.body.setVisible(on)

    def add(self, w):
        self.body_lay.addWidget(w)
        return w

    def add_layout(self, l):
        self.body_lay.addLayout(l)


class ParamRow(QWidget):
    """Slider + spin box with keyframe controls for a {'v','k'} param or plain value.

    getter() returns the param container dict and key; local_time() returns clip-local time
    or None if the playhead is outside the clip."""
    edited = Signal()

    def __init__(self, label, container, key, lo, hi, step=0.01, local_time=None, keyframable=True,
                 session: EditSession | None = None, on_change=None, suffix=""):
        super().__init__()
        self.container, self.key = container, key
        self.lo, self.hi, self.step = lo, hi, step
        self.local_time = local_time or (lambda: 0.0)
        self.session = session
        self.on_change = on_change
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(4)
        self.lab = QLabel(label)
        self.lab.setMinimumWidth(92)
        self.lab.setProperty("dim", True)
        lay.addWidget(self.lab)
        self.slider = QSlider(Qt.Horizontal)
        self.slider.setRange(0, 1000)
        lay.addWidget(self.slider, 1)
        self.spin = QDoubleSpinBox()
        self.spin.setRange(lo, hi)
        decimals = 0 if step >= 1 else (1 if step >= 0.1 else (2 if step >= 0.01 else 3))
        self.spin.setDecimals(decimals)
        self.spin.setSingleStep(step)
        self.spin.setFixedWidth(78)
        if suffix:
            self.spin.setSuffix(suffix)
        lay.addWidget(self.spin)
        self.kf = None
        if keyframable and isinstance(container.get(key), dict):
            self.prev = QToolButton(); self.prev.setText("‹"); self.prev.setToolTip("Previous keyframe")
            self.kf = QToolButton(); self.kf.setText("◇"); self.kf.setCheckable(True)
            self.kf.setToolTip("Add/remove keyframe at playhead (enables animation)")
            self.next = QToolButton(); self.next.setText("›"); self.next.setToolTip("Next keyframe")
            for b in (self.prev, self.kf, self.next):
                b.setFixedWidth(20)
                lay.addWidget(b)
            self.kf.clicked.connect(self._toggle_kf)
            self.kf.setContextMenuPolicy(Qt.CustomContextMenu)
            self.kf.customContextMenuRequested.connect(self._ease_menu)
            self.kf.setToolTip("Add/remove keyframe at playhead (enables animation).\n"
                               "Right-click: easing of this keyframe")
            self.prev.clicked.connect(lambda: self._jump(-1))
            self.next.clicked.connect(lambda: self._jump(1))
        self.slider.valueChanged.connect(self._from_slider)
        self.spin.valueChanged.connect(self._from_spin)
        self.refresh()

    def _p(self):
        return self.container.get(self.key)

    def value(self):
        lt = self.local_time()
        return float(param_value(self._p(), lt if lt is not None else 0.0))

    def refresh(self):
        v = self.value()
        for w in (self.slider, self.spin):
            w.blockSignals(True)
        self.spin.setValue(v)
        self.slider.setValue(int((v - self.lo) / max(1e-9, self.hi - self.lo) * 1000))
        for w in (self.slider, self.spin):
            w.blockSignals(False)
        if self.kf is not None:
            p = self._p()
            lt = self.local_time()
            on = has_keyframes(p) and lt is not None and any(abs(k[0] - lt) < 1e-3 for k in p["k"])
            self.kf.blockSignals(True)
            self.kf.setChecked(on)
            self.kf.setText("◆" if on else ("◈" if has_keyframes(p) else "◇"))
            self.kf.blockSignals(False)
            self.kf.setStyleSheet(f"color: {theme.BLUE};" if has_keyframes(p) else "")

    def _from_slider(self, s):
        v = self.lo + (self.hi - self.lo) * s / 1000
        if self.step >= 1:
            v = round(v)
        self._apply(v)
        self.spin.blockSignals(True)
        self.spin.setValue(v)
        self.spin.blockSignals(False)

    def _from_spin(self, v):
        self._apply(v)
        self.slider.blockSignals(True)
        self.slider.setValue(int((v - self.lo) / max(1e-9, self.hi - self.lo) * 1000))
        self.slider.blockSignals(False)

    def _apply(self, v):
        if self.session:
            self.session.touch(f"Change {self.lab.text()}")
        p = self._p()
        if isinstance(p, dict) and "v" in p:
            if has_keyframes(p):
                lt = self.local_time()
                if lt is None:
                    return
                set_keyframe(p, lt, v)
            else:
                p["v"] = v
        else:
            self.container[self.key] = v
        if self.on_change:
            self.on_change(v)
        self.edited.emit()

    def _toggle_kf(self):
        p = self._p()
        lt = self.local_time()
        if lt is None:
            self.refresh()
            return
        if self.session:
            self.session.touch("Keyframe")
        if any(abs(k[0] - lt) < 1e-3 for k in p.get("k", [])):
            remove_keyframe(p, lt)
            if not p["k"]:
                p["v"] = self.value()
        else:
            set_keyframe(p, lt, self.value())
        self.refresh()
        self.edited.emit()

    EASE_NAMES = {"linear": "Linear", "ease_in": "Ease In", "ease_out": "Ease Out",
                  "ease_in_out": "Ease In && Out", "hold": "Hold (jump)"}

    def _ease_menu(self, pos):
        """Easing applies from this keyframe to the next one."""
        from PySide6.QtWidgets import QMenu
        p = self._p()
        lt = self.local_time()
        if not has_keyframes(p) or lt is None:
            return
        key = next((k for k in p["k"] if abs(k[0] - lt) < 1e-3), None)
        if key is None:
            # not on a keyframe: use the keyframe that starts the current segment
            before = [k for k in p["k"] if k[0] <= lt]
            key = before[-1] if before else p["k"][0]
        cur = key[2] if len(key) > 2 else "linear"
        m = QMenu(self)
        m.addSection("Easing to next keyframe")
        for e, name in self.EASE_NAMES.items():
            a = m.addAction(name)
            a.setCheckable(True)
            a.setChecked(e == cur)
            a.triggered.connect(lambda _=False, e=e: self._set_ease(key, e))
        m.exec(self.kf.mapToGlobal(pos))

    def _set_ease(self, key, ease):
        if self.session:
            self.session.touch("Keyframe easing")
        if len(key) > 2:
            key[2] = ease
        else:
            key.append(ease)
        self.refresh()
        self.edited.emit()

    def _jump(self, d):
        p = self._p()
        lt = self.local_time()
        if not has_keyframes(p) or lt is None:
            return
        ts = [k[0] for k in p["k"]]
        cand = [t for t in ts if (t > lt + 1e-3 if d > 0 else t < lt - 1e-3)]
        if cand:
            t = min(cand) if d > 0 else max(cand)
            self.window().jump_to_local(t) if hasattr(self.window(), "jump_to_local") else None
