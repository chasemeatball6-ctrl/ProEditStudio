"""Automatic captions: local Whisper transcription, editing, styling, SRT/VTT."""
from __future__ import annotations

import copy

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QPushButton, QComboBox, QCheckBox,
                               QTableWidget, QTableWidgetItem, QLabel, QTabWidget, QFontComboBox, QSpinBox,
                               QFileDialog, QMessageBox, QHeaderView, QAbstractItemView, QFormLayout,
                               QDoubleSpinBox, QScrollArea)

from ..ai import model_manager
from ..ai.transcribe import LANGUAGES
from ..captions.style import PRESETS, preset_style, all_presets, save_user_preset, delete_user_preset
from ..captions.subtitles import to_srt, to_vtt, parse_srt, auto_punctuate, resegment
from .widgets import ColorButton, ParamRow, EditSession


def _ts(t):
    m, s = divmod(max(0.0, t), 60)
    return f"{int(m):02d}:{s:06.3f}"


def _parse_ts(s):
    s = s.strip()
    parts = s.split(":")
    v = 0.0
    for p in parts:
        v = v * 60 + float(p)
    return v


class CaptionsPanel(QWidget):
    def __init__(self, state):
        super().__init__()
        self.state = state
        self.session = EditSession(state, "Caption style")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(4, 4, 4, 4)
        tabs = QTabWidget()
        lay.addWidget(tabs)
        tabs.addTab(self._gen_tab(), "Generate")
        tabs.addTab(self._edit_tab(), "Edit")
        sc = QScrollArea()
        sc.setWidgetResizable(True)
        sc.setWidget(self._style_tab())
        tabs.addTab(sc, "Style")
        self.tabs = tabs
        state.project_changed.connect(self._refresh)
        state.project_replaced.connect(self._load_style)
        state.time_changed.connect(self._follow)
        self._refresh()
        self._load_style()

    # ------------------------------------------------------------ generate
    def _gen_tab(self):
        w = QWidget()
        f = QFormLayout(w)
        self.model = QComboBox()
        f.addRow("Speech model", self.model)
        self.lang = QComboBox()
        for code, name in LANGUAGES.items():
            self.lang.addItem(name, code)
        f.addRow("Language", self.lang)
        self.translate = QCheckBox("Translate to English")
        f.addRow("", self.translate)
        self.speakers = QComboBox()
        self.speakers.addItems(["Off", "Auto", "2", "3", "4", "5", "6"])
        self.speakers.setToolTip("Approximate speaker labels by clustering voice characteristics")
        f.addRow("Speaker labels", self.speakers)
        self.scope = QComboBox()
        self.scope.addItems(["Whole timeline", "In/Out range"])
        f.addRow("Range", self.scope)
        self.preset_quick = QComboBox()
        self.preset_quick.addItems(list(all_presets()))
        f.addRow("Caption style", self.preset_quick)
        self.gen_btn = QPushButton("✨ Generate captions")
        self.gen_btn.setProperty("accent", True)
        self.gen_btn.clicked.connect(self.generate)
        f.addRow(self.gen_btn)
        mm = QPushButton("Model Manager…")
        mm.clicked.connect(lambda: self.window().open_model_manager())
        f.addRow(mm)
        self.gen_status = QLabel("")
        self.gen_status.setWordWrap(True)
        self.gen_status.setProperty("dim", True)
        f.addRow(self.gen_status)
        self.refresh_models()
        return w

    def refresh_models(self):
        cur = self.model.currentData()
        self.model.clear()
        inst = model_manager.installed_whisper_models()
        for m in model_manager.CATALOG:
            if m.kind != "whisper":
                continue
            ok = m.key in inst
            self.model.addItem(("✓ " if ok else "⤓ ") + m.name, m.key)
        hw = self.state.hardware
        prefer = ["whisper-large-v3-turbo", "whisper-small", "whisper-base", "whisper-tiny"] if hw and hw.cuda_ai else \
            ["whisper-small", "whisper-base", "whisper-tiny", "whisper-large-v3-turbo"]
        pick = cur if cur in inst else next((k for k in prefer if k in inst), None)
        if pick:
            self.model.setCurrentIndex(self.model.findData(pick))
        if not inst:
            self.gen_status.setText("No speech model installed yet. Click 'Model Manager…' to download one "
                                    "(one-time download, then captions work offline).")

    def generate(self):
        st = self.state
        key = self.model.currentData()
        if not model_manager.is_installed(key):
            if QMessageBox.question(self, "Model needed", f"'{self.model.currentText()[2:]}' is not installed. Open the Model Manager?") == QMessageBox.Yes:
                self.window().open_model_manager(select=key)
            return
        seq = st.seq
        if not any(t.clips for t in seq.audio_tracks):
            QMessageBox.information(self, "Captions", "There is no audio on the timeline to transcribe.")
            return
        start, end = 0.0, seq.duration
        if self.scope.currentIndex() == 1 and st.in_point is not None:
            start = st.in_point
            end = st.out_point if st.out_point is not None else seq.duration
        lang = self.lang.currentData()
        translate = self.translate.isChecked()
        spk = self.speakers.currentText()
        use_gpu = bool(st.hardware and st.hardware.cuda_ai)
        from .state import snapshot
        proj = snapshot(st.project)
        seq_id = seq.id
        preset = self.preset_quick.currentText()

        def work(task):
            from ..ai.analysis import sequence_audio
            from ..ai.transcribe import transcribe, to_16k_mono, label_speakers
            s = proj.sequence_by_id(seq_id)
            task.set_progress(0.02)
            audio = sequence_audio(proj, s, start, end)
            a16 = to_16k_mono(audio)
            res = transcribe(a16, key, lang, translate, use_gpu, lambda p: task.set_progress(0.05 + 0.9 * p),
                             task.is_cancelled, offset=start)
            if spk != "Off":
                label_speakers(a16, res["segments"], 0 if spk == "Auto" else int(spk), offset=start)
            for sgm in res["segments"]:
                if sgm["text"] and sgm["text"][-1] not in ".!?…,":
                    sgm["text"] = auto_punctuate(sgm["text"])
            res["segments"] = resegment(res["segments"])
            return res

        def done(res):
            with st.edit("Generate captions"):
                segs = [x for x in st.seq.captions.get("segments", []) if x["end"] <= start or x["start"] >= end]
                segs += res["segments"]
                segs.sort(key=lambda x: x["start"])
                st.seq.captions["segments"] = segs
                st.seq.captions["language"] = res["language"]
                st.seq.captions["enabled"] = True
                st.seq.captions["style"] = preset_style(preset)
            self._load_style()
            self.gen_status.setText(f"Generated {len(res['segments'])} captions · language: "
                                    f"{LANGUAGES.get(res['language'], res['language'])} "
                                    f"({res['language_probability'] * 100:.0f}% confident)")
            self.tabs.setCurrentIndex(1)

        self.gen_status.setText("Transcribing… (first run loads the model)")
        st.run_task("Transcribing speech", work, done)

    # ------------------------------------------------------------ edit
    def _edit_tab(self):
        w = QWidget()
        lay = QVBoxLayout(w)
        row = QHBoxLayout()
        self.enabled = QCheckBox("Show captions")
        self.enabled.toggled.connect(self._toggle_enabled)
        row.addWidget(self.enabled)
        row.addStretch(1)
        for txt, fn, tip in (("＋", self.add_caption, "Add caption at playhead"),
                             ("－", self.delete_caption, "Delete selected captions"),
                             ("Merge", self.merge, "Merge selected captions"),
                             ("Split", self.split, "Split selected caption at playhead"),
                             ("Punctuate", self.punctuate, "Auto punctuation & capitalisation")):
            b = QPushButton(txt)
            b.setToolTip(tip)
            b.clicked.connect(fn)
            row.addWidget(b)
        lay.addLayout(row)
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["Start", "End", "Speaker", "Text"])
        self.table.horizontalHeader().setSectionResizeMode(3, QHeaderView.Stretch)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.verticalHeader().setVisible(False)
        self.table.itemChanged.connect(self._edited)
        self.table.cellClicked.connect(self._clicked)
        lay.addWidget(self.table, 1)
        row2 = QHBoxLayout()
        for txt, fn in (("Import SRT/VTT…", self.import_subs), ("Export SRT…", lambda: self.export("srt")),
                        ("Export VTT…", lambda: self.export("vtt"))):
            b = QPushButton(txt)
            b.clicked.connect(fn)
            row2.addWidget(b)
        self.with_spk = QCheckBox("Include speakers")
        row2.addWidget(self.with_spk)
        lay.addLayout(row2)
        return w

    def _refresh(self):
        segs = self.state.seq.captions.get("segments", [])
        self.enabled.blockSignals(True)
        self.enabled.setChecked(self.state.seq.captions.get("enabled", True))
        self.enabled.blockSignals(False)
        if self.table.rowCount() == len(segs) and all(
                self.table.item(i, 3) and self.table.item(i, 3).text() == s["text"] and
                self.table.item(i, 0).text() == _ts(s["start"]) for i, s in enumerate(segs)):
            return
        self.table.blockSignals(True)
        self.table.setRowCount(len(segs))
        for i, s in enumerate(segs):
            for j, v in enumerate((_ts(s["start"]), _ts(s["end"]), s.get("speaker", ""), s["text"])):
                self.table.setItem(i, j, QTableWidgetItem(v))
        self.table.resizeColumnToContents(0)
        self.table.resizeColumnToContents(1)
        self.table.blockSignals(False)

    def _toggle_enabled(self, v):
        with self.state.edit("Toggle captions"):
            self.state.seq.captions["enabled"] = v

    def _edited(self, item):
        segs = self.state.seq.captions["segments"]
        i, j = item.row(), item.column()
        if i >= len(segs):
            return
        s = segs[i]
        with self.state.edit("Edit caption"):
            try:
                if j == 0:
                    s["start"] = _parse_ts(item.text())
                elif j == 1:
                    s["end"] = _parse_ts(item.text())
                elif j == 2:
                    s["speaker"] = item.text()
                else:
                    s["text"] = item.text()
            except ValueError:
                pass
            if j in (0, 1):
                s["words"] = []
                segs.sort(key=lambda x: x["start"])

    def _clicked(self, row, col):
        segs = self.state.seq.captions["segments"]
        if row < len(segs):
            self.state.selected_caption = row
            self.state.set_time(segs[row]["start"] + 0.01)

    def select_row(self, idx):
        if 0 <= idx < self.table.rowCount():
            self.table.selectRow(idx)

    def _follow(self, t):
        if not self.isVisible() or not (self.state.player and self.state.player.playing):
            return
        segs = self.state.seq.captions.get("segments", [])
        for i, s in enumerate(segs):
            if s["start"] <= t < s["end"]:
                if self.table.currentRow() != i:
                    self.table.blockSignals(True)
                    self.table.selectRow(i)
                    self.table.blockSignals(False)
                break

    def _sel_rows(self):
        return sorted({i.row() for i in self.table.selectedIndexes()})

    def add_caption(self):
        t = self.state.time
        with self.state.edit("Add caption"):
            segs = self.state.seq.captions.setdefault("segments", [])
            segs.append({"start": t, "end": t + 2.0, "text": "New caption", "words": [], "speaker": ""})
            segs.sort(key=lambda x: x["start"])

    def delete_caption(self):
        rows = self._sel_rows()
        if not rows:
            return
        with self.state.edit("Delete captions"):
            segs = self.state.seq.captions["segments"]
            self.state.seq.captions["segments"] = [s for i, s in enumerate(segs) if i not in rows]

    def merge(self):
        rows = self._sel_rows()
        if len(rows) < 2:
            return
        with self.state.edit("Merge captions"):
            segs = self.state.seq.captions["segments"]
            sel = [segs[i] for i in rows]
            m = {"start": sel[0]["start"], "end": sel[-1]["end"], "text": " ".join(s["text"] for s in sel),
                 "words": sum((s.get("words", []) for s in sel), []), "speaker": sel[0].get("speaker", "")}
            self.state.seq.captions["segments"] = [s for i, s in enumerate(segs) if i not in rows] + [m]
            self.state.seq.captions["segments"].sort(key=lambda x: x["start"])

    def split(self):
        rows = self._sel_rows()
        t = self.state.time
        if not rows:
            return
        segs = self.state.seq.captions["segments"]
        s = segs[rows[0]]
        if not (s["start"] < t < s["end"]):
            self.state.status.emit("Move the playhead inside the caption to split it")
            return
        with self.state.edit("Split caption"):
            words = s.get("words") or []
            if words:
                a = [w for w in words if w["start"] < t]
                b = [w for w in words if w["start"] >= t]
            else:
                tw = s["text"].split()
                k = max(1, int(len(tw) * (t - s["start"]) / (s["end"] - s["start"])))
                a, b = tw[:k], tw[k:]
            first = dict(s, end=t, words=a if words else [], text=" ".join(w["word"] for w in a) if words else " ".join(a))
            second = dict(s, start=t, words=b if words else [], text=" ".join(w["word"] for w in b) if words else " ".join(b))
            segs[rows[0]] = first
            segs.insert(rows[0] + 1, second)

    def punctuate(self):
        with self.state.edit("Auto punctuation"):
            for s in self.state.seq.captions.get("segments", []):
                s["text"] = auto_punctuate(s["text"])

    def import_subs(self):
        path, _ = QFileDialog.getOpenFileName(self, "Import subtitles", "", "Subtitles (*.srt *.vtt)")
        if not path:
            return
        with open(path, encoding="utf-8", errors="ignore") as f:
            segs = parse_srt(f.read())
        with self.state.edit("Import subtitles"):
            self.state.seq.captions["segments"] = segs
            self.state.seq.captions["enabled"] = True

    def export(self, kind):
        segs = self.state.seq.captions.get("segments", [])
        if not segs:
            QMessageBox.information(self, "Export", "No captions to export.")
            return
        path, _ = QFileDialog.getSaveFileName(self, f"Export {kind.upper()}", f"captions.{kind}", f"*.{kind}")
        if not path:
            return
        text = to_srt(segs, self.with_spk.isChecked()) if kind == "srt" else to_vtt(segs, self.with_spk.isChecked())
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        self.state.status.emit(f"Saved {path}")

    # ------------------------------------------------------------ style
    def _style_tab(self):
        w = QWidget()
        self.style_form = QFormLayout(w)
        f = self.style_form
        self.preset = QComboBox()
        self.preset.addItems(list(all_presets()))
        self.preset.currentTextChanged.connect(self._apply_preset)
        f.addRow("Template", self.preset)
        self.font = QFontComboBox()
        self.font.currentFontChanged.connect(lambda fo: self._set("font", fo.family()))
        f.addRow("Font", self.font)
        self.size = QSpinBox()
        self.size.setRange(10, 300)
        self.size.valueChanged.connect(lambda v: self._set("size", v, live=True))
        f.addRow("Size", self.size)
        flags = QHBoxLayout()
        self.bold = QCheckBox("Bold"); self.bold.toggled.connect(lambda v: self._set("bold", v))
        self.italic = QCheckBox("Italic"); self.italic.toggled.connect(lambda v: self._set("italic", v))
        self.upper = QCheckBox("UPPERCASE"); self.upper.toggled.connect(lambda v: self._set("uppercase", v))
        for x in (self.bold, self.italic, self.upper):
            flags.addWidget(x)
        f.addRow("", flags)
        cols = QHBoxLayout()
        self.c_text = ColorButton(); self.c_text.changed.connect(lambda v: self._set("color", v))
        self.c_hi = ColorButton(); self.c_hi.changed.connect(lambda v: self._set("highlight_color", v))
        self.c_out = ColorButton(); self.c_out.changed.connect(lambda v: self._set("outline_color", v))
        for lab, b in (("Text", self.c_text), ("Highlight", self.c_hi), ("Outline", self.c_out)):
            cols.addWidget(QLabel(lab))
            cols.addWidget(b)
        f.addRow("Colors", cols)
        self.outline = QDoubleSpinBox(); self.outline.setRange(0, 30)
        self.outline.valueChanged.connect(lambda v: self._set("outline_width", v, live=True))
        f.addRow("Outline width", self.outline)
        bg = QHBoxLayout()
        self.bg = QCheckBox("Background box"); self.bg.toggled.connect(lambda v: self._set("bg_enabled", v))
        self.c_bg = ColorButton(); self.c_bg.changed.connect(lambda v: self._set("bg_color", v))
        self.bg_op = QSpinBox(); self.bg_op.setRange(0, 100); self.bg_op.setSuffix("%")
        self.bg_op.valueChanged.connect(lambda v: self._set("bg_opacity", v, live=True))
        for x in (self.bg, self.c_bg, self.bg_op):
            bg.addWidget(x)
        f.addRow("Background", bg)
        self.shadow = QCheckBox("Drop shadow"); self.shadow.toggled.connect(lambda v: self._set("shadow", v))
        f.addRow("", self.shadow)
        self.pos_y = QDoubleSpinBox(); self.pos_y.setRange(0, 100); self.pos_y.setSuffix(" % from top")
        self.pos_y.valueChanged.connect(lambda v: self._set("position_y", v, live=True))
        f.addRow("Vertical position", self.pos_y)
        self.pos_x = QDoubleSpinBox(); self.pos_x.setRange(0, 100); self.pos_x.setSuffix(" % from left")
        self.pos_x.valueChanged.connect(lambda v: self._set("position_x", v, live=True))
        f.addRow("Horizontal position", self.pos_x)
        self.words = QSpinBox(); self.words.setRange(0, 30); self.words.setSpecialValueText("whole sentence")
        self.words.valueChanged.connect(lambda v: self._set("max_words", v, live=True))
        f.addRow("Words per caption", self.words)
        self.lines = QSpinBox(); self.lines.setRange(1, 4)
        self.lines.valueChanged.connect(lambda v: self._set("max_lines", v, live=True))
        f.addRow("Max lines", self.lines)
        self.anim = QComboBox(); self.anim.addItems(["none", "pop", "fade", "bounce", "karaoke", "typewriter"])
        self.anim.currentTextChanged.connect(lambda v: self._set("animation", v))
        f.addRow("Animation", self.anim)
        self.hl = QCheckBox("Highlight the spoken word"); self.hl.toggled.connect(lambda v: self._set("word_highlight", v))
        f.addRow("", self.hl)
        self.wbw = QCheckBox("Word-by-word (one word at a time)"); self.wbw.toggled.connect(lambda v: self._set("word_by_word", v))
        f.addRow("", self.wbw)
        trow = QHBoxLayout()
        sv = QPushButton("Save style as template…")
        sv.setToolTip("Keep this caption look as your own creator template")
        sv.clicked.connect(self.save_style_template)
        dl = QPushButton("Delete my template")
        dl.clicked.connect(self.delete_style_template)
        trow.addWidget(sv)
        trow.addWidget(dl)
        f.addRow("", trow)
        return w

    def _refill_presets(self, select=None):
        names = list(all_presets())
        for cb in (self.preset, self.preset_quick):
            cur = select or cb.currentText()
            cb.blockSignals(True)
            cb.clear()
            cb.addItems(names)
            cb.setCurrentText(cur if cur in names else names[0])
            cb.blockSignals(False)

    def save_style_template(self):
        from PySide6.QtWidgets import QInputDialog
        name, ok = QInputDialog.getText(self, "Save caption template", "Template name:")
        name = name.strip()
        if not ok or not name:
            return
        if name in PRESETS:
            QMessageBox.warning(self, "Save caption template", "That name is used by a built-in template.")
            return
        save_user_preset(name, self._style())
        with self.state.edit("Caption template"):
            self.state.seq.captions.setdefault("style", {})["preset"] = name
        self._refill_presets(name)
        self.state.status.emit(f"Saved caption template '{name}'")

    def delete_style_template(self):
        name = self.preset.currentText()
        if name in PRESETS:
            QMessageBox.information(self, "Delete template", "Built-in templates can't be deleted.")
            return
        delete_user_preset(name)
        self._refill_presets("Clean")
        self.state.status.emit(f"Deleted caption template '{name}'")

    def _style(self):
        return self.state.seq.captions.setdefault("style", preset_style("Clean"))

    def _load_style(self):
        s = self._style()
        widgets = [self.preset, self.font, self.size, self.bold, self.italic, self.upper, self.outline, self.bg,
                   self.bg_op, self.shadow, self.pos_y, self.pos_x, self.words, self.lines, self.anim, self.hl, self.wbw]
        for w in widgets:
            w.blockSignals(True)
        self.preset.setCurrentText(s.get("preset", "Clean"))
        self.font.setCurrentFont(QFont(s.get("font", "Arial")))
        self.size.setValue(int(s.get("size", 64)))
        self.bold.setChecked(bool(s.get("bold")))
        self.italic.setChecked(bool(s.get("italic")))
        self.upper.setChecked(bool(s.get("uppercase")))
        self.c_text.set_color(s.get("color"))
        self.c_hi.set_color(s.get("highlight_color"))
        self.c_out.set_color(s.get("outline_color"))
        self.outline.setValue(float(s.get("outline_width", 4)))
        self.bg.setChecked(bool(s.get("bg_enabled")))
        self.c_bg.set_color(s.get("bg_color"))
        self.bg_op.setValue(int(s.get("bg_opacity", 60)))
        self.shadow.setChecked(bool(s.get("shadow", True)))
        self.pos_y.setValue(float(s.get("position_y", 82)))
        self.pos_x.setValue(float(s.get("position_x", 50)))
        self.words.setValue(int(s.get("max_words", 6)))
        self.lines.setValue(int(s.get("max_lines", 2)))
        self.anim.setCurrentText(s.get("animation", "none"))
        self.hl.setChecked(bool(s.get("word_highlight", True)))
        self.wbw.setChecked(bool(s.get("word_by_word")))
        for w in widgets:
            w.blockSignals(False)

    def _set(self, key, value, live=False):
        if live:
            self.session.touch("Caption style")
            self._style()[key] = value
            self.state.changed()
        else:
            with self.state.edit("Caption style"):
                self._style()[key] = value

    def _apply_preset(self, name):
        with self.state.edit(f"Caption template: {name}"):
            self.state.seq.captions["style"] = preset_style(name)
        self._load_style()
