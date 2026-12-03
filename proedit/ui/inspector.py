"""Properties inspector for the selected clip."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QLabel, QScrollArea, QComboBox,
                               QCheckBox, QPushButton, QToolButton, QPlainTextEdit, QFontComboBox,
                               QSpinBox, QFileDialog, QInputDialog, QGridLayout, QDoubleSpinBox)
from PySide6.QtGui import QFont

from ..core import edit_ops
from ..core.model import param_value, make_param
from ..render.effects import EFFECTS, LOOKS, look_effects, save_preset, create_effect
from ..render.transitions import TRANSITIONS
from ..audio.dsp import AUDIO_EFFECTS, create_audio_effect
from .widgets import ParamRow, Section, ColorButton, EditSession
from . import theme


class InspectorPanel(QWidget):
    def __init__(self, state):
        super().__init__()
        self.state = state
        self.session = EditSession(state)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        outer.addWidget(self.scroll)
        self.rows: list[ParamRow] = []
        self._clip_id = None
        self._built_version = None
        state.selection_changed.connect(self.rebuild)
        state.time_changed.connect(self._time)
        state.project_changed.connect(self._project_changed)
        state.mode_changed.connect(lambda m: self.rebuild(force=True))
        self.rebuild()

    # ---------------------------------------------------------------
    def _local(self):
        c = self.state.primary_clip()
        if c is None:
            return None
        lt = self.state.time - c.start
        return lt if -1e-6 <= lt <= c.duration + 1e-6 else None

    def _time(self, t):
        for r in self.rows:
            r.refresh()

    def _project_changed(self):
        # structural changes (undo, effects added) -> rebuild; live edits -> refresh values
        c = self.state.primary_clip()
        if c is None or c.id != self._clip_id:
            self.rebuild()
            return
        sig = self._signature(c)
        if sig != self._built_version:
            self.rebuild(force=True)
        else:
            for r in self.rows:
                r.refresh()

    def _signature(self, c):
        return (c.id, tuple(e["id"] for e in c.effects), tuple(e["id"] for e in c.audio_effects),
                bool(c.text), bool(c.stabilize.get("data")), self.state.mode, id(c))

    def changed(self):
        self.state.changed()

    def rebuild(self, force=False):
        c = self.state.primary_clip()
        if not force and c is not None and c.id == self._clip_id and self._signature(c) == self._built_version:
            for r in self.rows:
                r.refresh()
            return
        self.session.commit()
        self.rows = []
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(6, 6, 6, 6)
        lay.setSpacing(4)
        self._clip_id = c.id if c else None
        if c is None:
            lab = QLabel("Select a clip on the timeline to edit its properties.\n\n"
                         "Tips:\n• Space = play/pause\n• Ctrl+K = split at playhead\n• Delete / Shift+Delete = (ripple) delete\n"
                         "• Drag effects from the Effects panel onto clips\n• ◇ buttons add keyframes for animation")
            lab.setWordWrap(True)
            lab.setProperty("dim", True)
            lay.addWidget(lab)
            lay.addStretch(1)
            self.scroll.setWidget(w)
            self._built_version = None
            return
        self._built_version = self._signature(c)
        easy = self.state.mode == "easy"
        m = self.state.project.media_by_id(c.media_id) if c.media_id else None
        title = QLabel(c.name or "Clip")
        title.setProperty("heading", True)
        lay.addWidget(title)
        info = f"{c.duration:.2f}s on timeline"
        if m:
            info += f" · {m.kind}"
            if m.width:
                info += f" {m.width}×{m.height}"
        sub = QLabel(info)
        sub.setProperty("dim", True)
        lay.addWidget(sub)
        is_audio_track = any(c in t.clips for t in self.state.seq.audio_tracks)
        visual = not is_audio_track

        if c.text:
            lay.addWidget(self._title_section(c))
        if visual:
            if easy:
                lay.addWidget(self._looks_section(c))
            lay.addWidget(self._transform_section(c, easy))
        lay.addWidget(self._speed_section(c, m))
        if visual:
            lay.addWidget(self._transition_section(c))
        if is_audio_track or (m and m.kind == "audio"):
            lay.addWidget(self._audio_section(c, easy))
        if visual and m and m.kind == "video" and not easy:
            lay.addWidget(self._stab_section(c, m))
        if visual and c.effects:
            for eff in c.effects:
                lay.addWidget(self._effect_section(c, eff, easy))
        if visual and not easy:
            row = QHBoxLayout()
            b = QPushButton("Save effect stack as preset…")
            b.setEnabled(bool(c.effects))
            b.clicked.connect(lambda: self._save_preset(c))
            row.addWidget(b)
            lay.addLayout(row)
        lay.addStretch(1)
        self.scroll.setWidget(w)

    # ---------------------------------------------------------------
    def _row(self, label, container, key, lo, hi, step=0.01, kf=True, suffix=""):
        r = ParamRow(label, container, key, lo, hi, step, self._local, kf and self.state.mode == "pro",
                     self.session, suffix=suffix)
        r.edited.connect(self.changed)
        self.rows.append(r)
        return r

    def _transform_section(self, c, easy):
        s = Section("Motion & Transform")
        tf = c.transform
        row = QHBoxLayout()
        row.addWidget(QLabel("Fit"))
        fit = QComboBox()
        fit.addItems(["fit", "fill", "stretch", "none"])
        fit.setCurrentText(tf.get("fit", "fit"))
        fit.currentTextChanged.connect(lambda v: self._set(tf, "fit", v, "Fit mode"))
        row.addWidget(fit, 1)
        if not easy:
            row.addWidget(QLabel("Blend"))
            bl = QComboBox()
            from ..render.compositor import BLEND_MODES
            bl.addItems(list(BLEND_MODES))
            bl.setCurrentText(tf.get("blend", "normal"))
            bl.currentTextChanged.connect(lambda v: self._set(tf, "blend", v, "Blend mode"))
            row.addWidget(bl, 1)
        s.add_layout(row)
        seq = self.state.seq
        s.add(self._row("Position X", tf, "pos_x", -seq.width, seq.width, 1))
        s.add(self._row("Position Y", tf, "pos_y", -seq.height, seq.height, 1))
        s.add(self._row("Scale %", tf, "scale", 1, 500, 0.5))
        s.add(self._row("Rotation", tf, "rotation", -360, 360, 0.5))
        s.add(self._row("Opacity %", tf, "opacity", 0, 100, 1))
        if not easy:
            for k, lab in (("crop_l", "Crop left %"), ("crop_r", "Crop right %"), ("crop_t", "Crop top %"), ("crop_b", "Crop bottom %")):
                s.add(self._row(lab, tf, k, 0, 100, 0.5))
        row2 = QHBoxLayout()
        for key, lab in (("flip_h", "Flip H"), ("flip_v", "Flip V")):
            cb = QCheckBox(lab)
            cb.setChecked(bool(tf.get(key)))
            cb.toggled.connect(lambda v, k=key: self._set(tf, k, v, "Flip"))
            row2.addWidget(cb)
        rb = QPushButton("Reset")
        rb.clicked.connect(lambda: self._reset_transform(c))
        row2.addStretch(1)
        row2.addWidget(rb)
        s.add_layout(row2)
        return s

    def _set(self, container, key, value, label):
        with self.state.edit(label):
            container[key] = value

    def _reset_transform(self, c):
        with self.state.edit("Reset transform"):
            edit_ops.reset_transform(c)
        self.rebuild(force=True)

    def _looks_section(self, c):
        s = Section("One-click looks")
        grid = QGridLayout()
        for i, name in enumerate(LOOKS):
            b = QPushButton(name.replace("&", "&&"))
            b.clicked.connect(lambda _=False, n=name: self._apply_look(c, n))
            grid.addWidget(b, i // 3, i % 3)
        clear = QPushButton("Remove all effects")
        clear.clicked.connect(lambda: self._clear_fx(c))
        grid.addWidget(clear, (len(LOOKS) + 2) // 3, 0, 1, 3)
        s.add_layout(grid)
        return s

    def _apply_look(self, c, name):
        with self.state.edit(f"Look: {name}"):
            c.effects = look_effects(name)

    def _clear_fx(self, c):
        with self.state.edit("Remove effects"):
            c.effects = []

    def _speed_section(self, c, m):
        s = Section("Speed & Time", expanded=self.state.mode == "pro")
        row = QHBoxLayout()
        row.addWidget(QLabel("Speed %"))
        sp = QDoubleSpinBox()
        sp.setRange(5, 1600)
        sp.setDecimals(1)
        sp.setValue(c.speed * 100)
        sp.setToolTip("Changes clip duration (ripples following clips)")
        row.addWidget(sp)
        ab = QPushButton("Apply")
        ab.clicked.connect(lambda: self._speed(c, sp.value() / 100))
        row.addWidget(ab)
        for v in (50, 100, 200):
            b = QToolButton()
            b.setText(f"{v}%")
            b.clicked.connect(lambda _=False, v=v: self._speed(c, v / 100))
            row.addWidget(b)
        s.add_layout(row)
        row2 = QHBoxLayout()
        rv = QCheckBox("Reverse")
        rv.setChecked(c.reverse)
        rv.toggled.connect(lambda v: self._reverse(c, v))
        row2.addWidget(rv)
        en = QCheckBox("Enabled")
        en.setChecked(c.enabled)
        en.toggled.connect(lambda v: self._set_attr(c, "enabled", v, "Enable clip"))
        row2.addWidget(en)
        if m and m.kind == "video":
            fb = QPushButton("Freeze frame at playhead")
            fb.clicked.connect(lambda: self.window().actions_map["freeze"].trigger())
            row2.addWidget(fb)
        s.add_layout(row2)
        return s

    def _set_attr(self, obj, key, v, label):
        with self.state.edit(label):
            setattr(obj, key, v)

    def _speed(self, c, v):
        with self.state.edit("Change speed"):
            edit_ops.set_speed(self.state.seq, c, v)

    def _reverse(self, c, v):
        with self.state.edit("Reverse"):
            edit_ops.set_reverse(self.state.seq, c, v)

    def _transition_section(self, c):
        s = Section("Transition In", expanded=bool(c.transition_in))
        row = QHBoxLayout()
        combo = QComboBox()
        combo.addItem("None", "")
        for k, v in TRANSITIONS.items():
            combo.addItem(v, k)
        cur = (c.transition_in or {}).get("type", "")
        combo.setCurrentIndex(max(0, combo.findData(cur)))
        dur = QDoubleSpinBox()
        dur.setRange(0.05, 10)
        dur.setSingleStep(0.1)
        dur.setSuffix(" s")
        dur.setValue((c.transition_in or {}).get("duration", 0.75))

        def apply():
            with self.state.edit("Transition"):
                k = combo.currentData()
                c.transition_in = {"type": k, "duration": min(dur.value(), c.duration)} if k else {}

        combo.currentIndexChanged.connect(lambda _: apply())
        dur.editingFinished.connect(apply)
        row.addWidget(combo, 1)
        row.addWidget(dur)
        s.add_layout(row)
        hint = QLabel("Blends from the clip that ends where this one starts (same track).")
        hint.setProperty("dim", True)
        hint.setWordWrap(True)
        s.add(hint)
        return s

    def _audio_section(self, c, easy):
        s = Section("Audio")
        a = c.audio
        s.add(self._row("Volume dB", a, "volume", -60, 24, 0.5))
        s.add(self._row("Pan", a, "pan", -1, 1, 0.01))
        s.add(self._row("Fade in s", a, "fade_in", 0, 10, 0.05, kf=False))
        s.add(self._row("Fade out s", a, "fade_out", 0, 10, 0.05, kf=False))
        row = QHBoxLayout()
        nb = QPushButton("Normalize")
        nb.setToolTip("Set clip volume so speech sits at a consistent loudness")
        nb.clicked.connect(lambda: self.window().actions_map["normalize"].trigger())
        row.addWidget(nb)
        add = QComboBox()
        add.addItem("＋ Add audio effect…", "")
        for k, (name, _) in AUDIO_EFFECTS.items():
            add.addItem(name, k)
        add.currentIndexChanged.connect(lambda i: self._add_audio_fx(c, add.itemData(i)))
        row.addWidget(add, 1)
        s.add_layout(row)
        for e in c.audio_effects:
            s.add(self._audio_fx_widget(c, e, easy))
        return s

    def _add_audio_fx(self, c, key):
        if not key:
            return
        with self.state.edit("Add audio effect"):
            c.audio_effects.append(create_audio_effect(key))

    def _audio_fx_widget(self, c, e, easy):
        name, params = AUDIO_EFFECTS[e["type"]]
        sec = Section(name, expanded=not easy)
        self._fx_header(sec, c.audio_effects, e)
        for p in params:
            sec.add(self._row(p.label, e["params"], p.name, p.min, p.max, p.step, kf=False))
        return sec

    def _fx_header(self, sec, lst, e):
        en = QCheckBox()
        en.setChecked(e.get("enabled", True))
        en.setToolTip("Enable / bypass")
        en.toggled.connect(lambda v: self._set(e, "enabled", v, "Toggle effect"))
        sec.header.insertWidget(0, en)
        for txt, tip, fn in (("▲", "Move up", lambda: self._move_fx(lst, e, -1)),
                             ("▼", "Move down", lambda: self._move_fx(lst, e, 1)),
                             ("✕", "Remove", lambda: self._remove_fx(lst, e))):
            b = QToolButton()
            b.setText(txt)
            b.setToolTip(tip)
            b.clicked.connect(fn)
            sec.header.addWidget(b)

    def _move_fx(self, lst, e, d):
        i = lst.index(e)
        j = i + d
        if 0 <= j < len(lst):
            with self.state.edit("Reorder effects"):
                lst[i], lst[j] = lst[j], lst[i]

    def _remove_fx(self, lst, e):
        with self.state.edit("Remove effect"):
            lst.remove(e)

    def _effect_section(self, c, eff, easy):
        spec = EFFECTS.get(eff["type"])
        sec = Section(spec.name if spec else eff["type"], expanded=True)
        self._fx_header(sec, c.effects, eff)
        if spec is None:
            return sec
        for p in spec.params:
            if p.type in ("float", "int"):
                sec.add(self._row(p.label, eff["params"], p.name, p.min, p.max, p.step if p.type == "float" else 1))
            elif p.type == "bool":
                cb = QCheckBox(p.label)
                cb.setChecked(bool(eff["params"].get(p.name, p.default)))
                cb.toggled.connect(lambda v, n=p.name: self._set(eff["params"], n, v, "Effect setting"))
                sec.add(cb)
            elif p.type == "color":
                row = QHBoxLayout()
                lab = QLabel(p.label)
                lab.setProperty("dim", True)
                row.addWidget(lab)
                row.addStretch(1)
                cbn = ColorButton(eff["params"].get(p.name, p.default))
                cbn.changed.connect(lambda v, n=p.name: self._set(eff["params"], n, v, "Effect color"))
                row.addWidget(cbn)
                if eff["type"] == "chroma_key" and p.name == "key_color":
                    pick = QToolButton()
                    pick.setText("Auto")
                    pick.setToolTip("Sample the key colour from the frame edges")
                    pick.clicked.connect(lambda: self._auto_key(c, eff))
                    row.addWidget(pick)
                sec.add_layout(row)
            elif p.type == "choice":
                row = QHBoxLayout()
                lab = QLabel(p.label)
                lab.setProperty("dim", True)
                row.addWidget(lab)
                cb = QComboBox()
                cb.addItems(list(p.choices))
                cb.setCurrentText(str(eff["params"].get(p.name, p.default)))
                cb.currentTextChanged.connect(lambda v, n=p.name: self._set(eff["params"], n, v, "Effect setting"))
                row.addWidget(cb, 1)
                sec.add_layout(row)
            elif p.type == "file":
                row = QHBoxLayout()
                cur = eff["params"].get(p.name, "")
                lab = QLabel(cur.replace("\\", "/").split("/")[-1] if cur else "(no file)")
                row.addWidget(lab, 1)
                b = QPushButton("Load .cube…")
                b.clicked.connect(lambda _=False, n=p.name: self._pick_lut(eff, n))
                row.addWidget(b)
                sec.add_layout(row)
        if eff["type"] == "mask" and not easy:
            tb = QPushButton("Track mask (motion tracking)…")
            tb.clicked.connect(lambda: self.window().ai_panel.track_mask(c, eff))
            sec.add(tb)
        if eff["type"] == "ai_bg_removal":
            from ..ai import model_manager
            if not (model_manager.is_installed("u2net_human_seg") or model_manager.is_installed("u2netp")):
                warn = QPushButton("⚠ Model not installed – open Model Manager")
                warn.clicked.connect(lambda: self.window().open_model_manager())
                sec.add(warn)
        return sec

    def _auto_key(self, c, eff):
        from ..render.compositor import Compositor
        import numpy as np
        m = self.state.project.media_by_id(c.media_id)
        if m is None or m.kind != "video":
            return
        from ..media.decoder import VideoDecoder
        d = VideoDecoder(m.path)
        arr = d.get(c.source_time(max(c.start, min(self.state.time, c.end - 0.01))), 320, 180)
        d.close()
        edge = np.concatenate([arr[:8].reshape(-1, 3), arr[-8:].reshape(-1, 3), arr[:, :8].reshape(-1, 3), arr[:, -8:].reshape(-1, 3)])
        col = np.median(edge, axis=0).astype(int)
        hexc = "#%02X%02X%02X" % tuple(col)
        with self.state.edit("Auto key color"):
            eff["params"]["key_color"] = hexc
        self.rebuild(force=True)

    def _pick_lut(self, eff, name):
        from ..paths import luts_dir
        path, _ = QFileDialog.getOpenFileName(self, "Load LUT", str(luts_dir()), "Cube LUT (*.cube)")
        if path:
            try:
                from ..render.lut import load_cube
                load_cube(path)
            except Exception as e:
                from PySide6.QtWidgets import QMessageBox
                QMessageBox.warning(self, "LUT", str(e))
                return
            with self.state.edit("Load LUT"):
                eff["params"][name] = path
            self.rebuild(force=True)

    def _save_preset(self, c):
        name, ok = QInputDialog.getText(self, "Save preset", "Preset name:")
        if ok and name:
            save_preset(name, c.effects)
            self.state.status.emit(f"Saved preset '{name}'")
            win = self.window()
            if hasattr(win, "effects_panel"):
                win.effects_panel.refresh()

    def _stab_section(self, c, m):
        s = Section("Stabilization", expanded=bool(c.stabilize.get("data")))
        st = c.stabilize
        row = QHBoxLayout()
        b = QPushButton("Analyze & stabilize" if not st.get("data") else "Re-analyze")
        b.clicked.connect(lambda: self.window().ai_panel.stabilize_clip(c))
        row.addWidget(b)
        if st.get("data"):
            en = QCheckBox("Enabled")
            en.setChecked(st.get("enabled", True))
            en.toggled.connect(lambda v: self._set(st, "enabled", v, "Stabilization"))
            row.addWidget(en)
        s.add_layout(row)
        if st.get("data"):
            s.add(self._row("Crop zoom", st, "zoom", 1.0, 1.5, 0.005, kf=False))
        return s

    def _title_section(self, c):
        s = Section("Title Text")
        t = c.text
        ed = QPlainTextEdit(t.get("text", ""))
        ed.setMaximumHeight(70)
        ed.textChanged.connect(lambda: (self.session.touch("Edit title"), t.__setitem__("text", ed.toPlainText()), self.changed()))
        s.add(ed)
        row = QHBoxLayout()
        fc = QFontComboBox()
        fc.setCurrentFont(QFont(t.get("font", "Arial")))
        fc.currentFontChanged.connect(lambda f: self._set(t, "font", f.family(), "Title font"))
        row.addWidget(fc, 1)
        sz = QSpinBox()
        sz.setRange(8, 600)
        sz.setValue(int(t.get("size", 100)))
        sz.valueChanged.connect(lambda v: (self.session.touch("Title size"), t.__setitem__("size", v), self.changed()))
        row.addWidget(sz)
        s.add_layout(row)
        row2 = QHBoxLayout()
        for key, lab in (("color", "Fill"), ("outline_color", "Outline")):
            l = QLabel(lab)
            l.setProperty("dim", True)
            row2.addWidget(l)
            cb = ColorButton(t.get(key, "#FFFFFF"))
            cb.changed.connect(lambda v, k=key: self._set(t, k, v, "Title color"))
            row2.addWidget(cb)
        s.add_layout(row2)
        s.add(self._row("Outline px", t, "outline_width", 0, 40, 0.5, kf=False))
        row3 = QHBoxLayout()
        an = QComboBox()
        an.addItems(["none", "fade", "slide_up", "pop"])
        an.setCurrentText(t.get("animation", "fade"))
        an.currentTextChanged.connect(lambda v: self._set(t, "animation", v, "Title animation"))
        row3.addWidget(QLabel("Animation"))
        row3.addWidget(an, 1)
        al = QComboBox()
        al.addItems(["center", "left", "right"])
        al.setCurrentText(t.get("align", "center"))
        al.currentTextChanged.connect(lambda v: self._set(t, "align", v, "Title align"))
        row3.addWidget(al)
        s.add_layout(row3)
        row4 = QHBoxLayout()
        bg = QCheckBox("Background box")
        bg.setChecked(bool(t.get("bg_enabled")))
        bg.toggled.connect(lambda v: self._set(t, "bg_enabled", v, "Title background"))
        row4.addWidget(bg)
        bgc = ColorButton(t.get("bg_color", "#000000"))
        bgc.changed.connect(lambda v: self._set(t, "bg_color", v, "Title background"))
        row4.addWidget(bgc)
        sh = QCheckBox("Shadow")
        sh.setChecked(bool(t.get("shadow", True)))
        sh.toggled.connect(lambda v: self._set(t, "shadow", v, "Title shadow"))
        row4.addWidget(sh)
        s.add_layout(row4)
        return s
