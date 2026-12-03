"""Audio mixer: per-track faders, pan, mute/solo, meters, track & master effects, ducking."""
from __future__ import annotations

import math

from PySide6.QtCore import Qt, QTimer, QRectF
from PySide6.QtGui import QPainter, QColor, QLinearGradient
from PySide6.QtWidgets import (QWidget, QHBoxLayout, QVBoxLayout, QLabel, QSlider, QToolButton, QMenu,
                               QScrollArea, QFrame, QCheckBox, QDoubleSpinBox, QGroupBox, QFormLayout,
                               QDialog, QPushButton)

from ..audio.dsp import AUDIO_EFFECTS, create_audio_effect
from . import theme
from .widgets import ParamRow, EditSession


class Meter(QWidget):
    def __init__(self):
        super().__init__()
        self.setFixedWidth(10)
        self.level = 0.0
        self.peak = 0.0

    def set_level(self, v):
        db = 20 * math.log10(max(v, 1e-6))
        x = min(1.0, max(0.0, (db + 60) / 60))
        self.level = max(x, self.level * 0.85)
        self.peak = max(x, self.peak - 0.01)
        self.update()

    def decay(self):
        self.level *= 0.85
        self.peak = max(0, self.peak - 0.01)
        self.update()

    def paintEvent(self, e):
        p = QPainter(self)
        r = self.rect()
        p.fillRect(r, QColor(theme.BG0))
        g = QLinearGradient(0, r.height(), 0, 0)
        g.setColorAt(0, QColor(theme.GREEN))
        g.setColorAt(0.75, QColor(theme.YELLOW))
        g.setColorAt(1, QColor(theme.RED))
        h = r.height() * self.level
        p.fillRect(QRectF(1, r.height() - h, r.width() - 2, h), g)
        y = r.height() * (1 - self.peak)
        p.fillRect(QRectF(1, y, r.width() - 2, 2), QColor("white"))
        p.end()


class Strip(QFrame):
    def __init__(self, panel, track=None, master=False):
        super().__init__()
        self.panel = panel
        self.track = track
        self.master = master
        st = panel.state
        self.setFrameShape(QFrame.StyledPanel)
        self.setFixedWidth(92)
        self.setStyleSheet(f"QFrame {{ background: {theme.BG2}; border-radius: 6px; }}")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(4, 4, 4, 4)
        name = QLabel("MASTER" if master else track.name)
        name.setAlignment(Qt.AlignCenter)
        name.setStyleSheet(f"font-weight: 600; color: {theme.BLUE if master else theme.TEXT};")
        lay.addWidget(name)
        fx = QToolButton()
        fx.setText(f"FX ({len(self._effects())})")
        fx.setToolTip("Track effects (EQ, compressor, limiter, noise reduction…)")
        fx.clicked.connect(self._fx_menu)
        lay.addWidget(fx, 0, Qt.AlignCenter)
        if not master:
            self.pan = QSlider(Qt.Horizontal)
            self.pan.setRange(-100, 100)
            self.pan.setValue(int(track.pan * 100))
            self.pan.setToolTip("Pan")
            self.pan.valueChanged.connect(self._pan)
            lay.addWidget(self.pan)
        mid = QHBoxLayout()
        self.fader = QSlider(Qt.Vertical)
        self.fader.setRange(-600, 120)
        vol = st.seq.master_volume if master else track.volume
        self.fader.setValue(int(vol * 10))
        self.fader.setMinimumHeight(120)
        self.fader.valueChanged.connect(self._vol)
        self.fader.sliderReleased.connect(panel.session.commit)
        mid.addWidget(self.fader)
        self.meter = Meter()
        mid.addWidget(self.meter)
        lay.addLayout(mid, 1)
        self.db = QLabel(f"{vol:+.1f} dB")
        self.db.setAlignment(Qt.AlignCenter)
        lay.addWidget(self.db)
        if not master:
            row = QHBoxLayout()
            m = QToolButton()
            m.setText("M")
            m.setCheckable(True)
            m.setChecked(track.muted)
            m.toggled.connect(lambda v: self._flag("muted", v))
            s = QToolButton()
            s.setText("S")
            s.setCheckable(True)
            s.setChecked(track.solo)
            s.toggled.connect(lambda v: self._flag("solo", v))
            row.addWidget(m)
            row.addWidget(s)
            lay.addLayout(row)
            role = QLabel(track.role or "")
            role.setAlignment(Qt.AlignCenter)
            role.setProperty("dim", True)
            lay.addWidget(role)

    def _effects(self):
        return self.panel.state.seq.master_effects if self.master else self.track.effects

    def _vol(self, v):
        self.panel.session.touch("Fader")
        db = v / 10
        if self.master:
            self.panel.state.seq.master_volume = db
        else:
            self.track.volume = db
        self.db.setText(f"{db:+.1f} dB")
        self.panel.state.changed()

    def _pan(self, v):
        self.panel.session.touch("Pan")
        self.track.pan = v / 100
        self.panel.state.changed()

    def _flag(self, key, v):
        with self.panel.state.edit("Track " + key):
            setattr(self.track, key, v)

    def _fx_menu(self):
        m = QMenu(self)
        lst = self._effects()
        for e in lst:
            name = AUDIO_EFFECTS[e["type"]][0]
            sub = m.addMenu(("✓ " if e.get("enabled", True) else "✗ ") + name)
            sub.addAction("Edit…", lambda e=e: self.panel.edit_effect(lst, e))
            sub.addAction("Toggle bypass", lambda e=e: self._toggle(e))
            sub.addAction("Remove", lambda e=e: self._remove(lst, e))
        if lst:
            m.addSeparator()
        add = m.addMenu("Add effect")
        for k, (name, _) in AUDIO_EFFECTS.items():
            add.addAction(name, lambda k=k: self._add(lst, k))
        m.exec(self.mapToGlobal(self.rect().center()))

    def _toggle(self, e):
        with self.panel.state.edit("Bypass effect"):
            e["enabled"] = not e.get("enabled", True)

    def _remove(self, lst, e):
        with self.panel.state.edit("Remove track effect"):
            lst.remove(e)

    def _add(self, lst, k):
        with self.panel.state.edit("Add track effect"):
            e = create_audio_effect(k)
            lst.append(e)
        self.panel.edit_effect(lst, e)


class MixerPanel(QWidget):
    def __init__(self, state):
        super().__init__()
        self.state = state
        self.session = EditSession(state, "Mixer")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(4, 4, 4, 4)
        top = QHBoxLayout()
        self.duck = QCheckBox("Auto-ducking (music under dialogue)")
        self.duck.setToolTip("Lowers 'music' role tracks while 'dialogue' role tracks have speech")
        self.duck.toggled.connect(self._duck)
        top.addWidget(self.duck)
        self.duck_amt = QDoubleSpinBox()
        self.duck_amt.setRange(-40, 0)
        self.duck_amt.setSuffix(" dB")
        self.duck_amt.valueChanged.connect(self._duck_amt)
        top.addWidget(self.duck_amt)
        self.duck_thr = QDoubleSpinBox()
        self.duck_thr.setRange(-70, -5)
        self.duck_thr.setPrefix("thr ")
        self.duck_thr.setSuffix(" dB")
        self.duck_thr.valueChanged.connect(self._duck_thr)
        top.addWidget(self.duck_thr)
        top.addStretch(1)
        lay.addLayout(top)
        self.area = QScrollArea()
        self.area.setWidgetResizable(True)
        lay.addWidget(self.area, 1)
        self.strips = {}
        self.master = None
        self._sig = None
        state.project_changed.connect(self.rebuild)
        state.levels.connect(self._levels)
        self.decay = QTimer(self)
        self.decay.timeout.connect(self._decay)
        self.decay.start(60)
        self.rebuild()

    def _signature(self):
        seq = self.state.seq
        return (seq.id, tuple((t.id, t.name, t.muted, t.solo, t.role, len(t.effects), round(t.volume, 2), round(t.pan, 2))
                              for t in seq.audio_tracks), len(seq.master_effects), round(seq.master_volume, 2),
                json_like(seq.ducking))

    def rebuild(self):
        sig = self._signature()
        if sig == self._sig:
            return
        if self.session.snap is not None:   # live fader drag: don't rebuild under the mouse
            return
        self._sig = sig
        seq = self.state.seq
        for w in (self.duck, self.duck_amt, self.duck_thr):
            w.blockSignals(True)
        self.duck.setChecked(seq.ducking.get("enabled", False))
        self.duck_amt.setValue(seq.ducking.get("amount_db", -12))
        self.duck_thr.setValue(seq.ducking.get("threshold_db", -35))
        for w in (self.duck, self.duck_amt, self.duck_thr):
            w.blockSignals(False)
        w = QWidget()
        row = QHBoxLayout(w)
        row.setContentsMargins(2, 2, 2, 2)
        self.strips = {}
        for t in seq.audio_tracks:
            s = Strip(self, t)
            self.strips[t.id] = s
            row.addWidget(s)
        row.addStretch(1)
        self.master = Strip(self, master=True)
        row.addWidget(self.master)
        self.area.setWidget(w)

    def _levels(self, lv):
        for tid, s in self.strips.items():
            s.meter.set_level(lv.get(tid, 0.0))
        if self.master:
            self.master.meter.set_level(lv.get("master", 0.0))

    def _decay(self):
        if self.state.player and self.state.player.playing:
            return
        for s in list(self.strips.values()) + ([self.master] if self.master else []):
            s.meter.decay()

    def _duck(self, v):
        with self.state.edit("Ducking"):
            self.state.seq.ducking["enabled"] = v

    def _duck_amt(self, v):
        self.session.touch("Ducking amount")
        self.state.seq.ducking["amount_db"] = v
        self.state.changed()

    def _duck_thr(self, v):
        self.session.touch("Ducking threshold")
        self.state.seq.ducking["threshold_db"] = v
        self.state.changed()

    def edit_effect(self, lst, e):
        dlg = QDialog(self)
        name, params = AUDIO_EFFECTS[e["type"]]
        dlg.setWindowTitle(name)
        lay = QVBoxLayout(dlg)
        sess = EditSession(self.state, name)
        for p in params:
            r = ParamRow(p.label, e["params"], p.name, p.min, p.max, p.step, keyframable=False, session=sess)
            r.edited.connect(self.state.changed)
            lay.addWidget(r)
        b = QPushButton("Close")
        b.clicked.connect(dlg.accept)
        lay.addWidget(b)
        dlg.resize(460, 60 + 34 * len(params))
        dlg.exec()
        sess.commit()


def json_like(d):
    return tuple(sorted((k, str(v)) for k, v in (d or {}).items()))
