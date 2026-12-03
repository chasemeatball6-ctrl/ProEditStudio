"""Dialogs: model manager, new project, preferences, hardware, multicam, shortcuts."""
from __future__ import annotations

import os

from PySide6.QtCore import Qt, QTimer, Signal, QObject
from PySide6.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QTableWidget,
                               QTableWidgetItem, QProgressBar, QHeaderView, QAbstractItemView, QMessageBox,
                               QFileDialog, QListWidget, QListWidgetItem, QFormLayout, QSpinBox, QComboBox,
                               QDoubleSpinBox, QCheckBox, QDialogButtonBox, QLineEdit, QPlainTextEdit,
                               QGroupBox)

from ..ai import model_manager
from ..core import project_io
from ..settings import Settings
from . import theme


class _DLSignals(QObject):
    progress = Signal(str, float, str)
    done = Signal(str, str)


class ModelManagerDialog(QDialog):
    def __init__(self, state, parent=None, select=None):
        super().__init__(parent)
        self.state = state
        self.setWindowTitle("AI Model Manager")
        self.resize(820, 460)
        lay = QVBoxLayout(self)
        intro = QLabel("AI models run 100% locally on your PC – no subscriptions or cloud APIs. "
                       "They are too large to bundle inside the .exe, so download the ones you need once; "
                       f"they are stored in <b>{model_manager.models_dir()}</b> and work offline afterwards.")
        intro.setWordWrap(True)
        lay.addWidget(intro)
        hw = state.hardware
        if hw is not None:
            rec = QLabel(("✓ NVIDIA GPU detected – recommended: <b>Whisper Large v3 Turbo</b>."
                          if hw.cuda_ai else "Recommended: <b>Whisper Small</b> (CPU). With an NVIDIA GPU + CUDA libraries, larger models run much faster."))
            rec.setStyleSheet(f"color: {theme.BLUE};")
            lay.addWidget(rec)
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["Model", "Size", "Status", "Description"])
        self.table.horizontalHeader().setSectionResizeMode(3, QHeaderView.Stretch)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        lay.addWidget(self.table, 1)
        self.bar = QProgressBar()
        self.bar.setRange(0, 1000)
        lay.addWidget(self.bar)
        self.msg = QLabel("")
        lay.addWidget(self.msg)
        row = QHBoxLayout()
        self.dl = QPushButton("⤓ Download")
        self.dl.setProperty("accent", True)
        self.dl.clicked.connect(self.download)
        row.addWidget(self.dl)
        self.cancel = QPushButton("Cancel download")
        self.cancel.clicked.connect(self._cancel)
        self.cancel.setEnabled(False)
        row.addWidget(self.cancel)
        rm = QPushButton("Delete")
        rm.clicked.connect(self.delete)
        row.addWidget(rm)
        off = QPushButton("Install from folder/file (offline)…")
        off.clicked.connect(self.install_offline)
        row.addWidget(off)
        row.addStretch(1)
        close = QPushButton("Close")
        close.clicked.connect(self.accept)
        row.addWidget(close)
        lay.addLayout(row)
        self.sig = _DLSignals()
        self.sig.progress.connect(self._progress)
        self.sig.done.connect(self._done)
        self._cancelled = False
        self._busy = None
        self.refresh()
        if select:
            for i, m in enumerate(model_manager.CATALOG):
                if m.key == select:
                    self.table.selectRow(i)

    def refresh(self):
        self.table.setRowCount(len(model_manager.CATALOG))
        for i, m in enumerate(model_manager.CATALOG):
            ok = model_manager.is_installed(m.key)
            vals = [m.name, f"{m.size_mb} MB", "✓ Installed" if ok else ("Downloading…" if self._busy == m.key else "Not installed"),
                    m.description]
            for j, v in enumerate(vals):
                it = QTableWidgetItem(v)
                if j == 2 and ok:
                    it.setForeground(Qt.green)
                self.table.setItem(i, j, it)
        self.table.resizeColumnsToContents()
        self.table.horizontalHeader().setSectionResizeMode(3, QHeaderView.Stretch)

    def _sel(self):
        r = self.table.currentRow()
        return model_manager.CATALOG[r] if 0 <= r < len(model_manager.CATALOG) else None

    def download(self):
        m = self._sel()
        if m is None or self._busy:
            return
        if model_manager.is_installed(m.key):
            self.msg.setText("Already installed.")
            return
        self._busy = m.key
        self._cancelled = False
        self.dl.setEnabled(False)
        self.cancel.setEnabled(True)
        self.refresh()
        import threading

        def run():
            try:
                model_manager.download_model(
                    m.key, lambda d, t: self.sig.progress.emit(m.key, d / max(1, t), f"{d / 1e6:.0f} / {t / 1e6:.0f} MB"),
                    lambda: self._cancelled)
                self.sig.done.emit(m.key, "")
            except Exception as e:
                self.sig.done.emit(m.key, str(e))

        threading.Thread(target=run, daemon=True).start()

    def _cancel(self):
        self._cancelled = True

    def _progress(self, key, p, txt):
        self.bar.setValue(int(p * 1000))
        self.msg.setText(f"Downloading {key}: {txt}")

    def _done(self, key, err):
        self._busy = None
        self.dl.setEnabled(True)
        self.cancel.setEnabled(False)
        if err:
            self.msg.setText(f"Download failed: {err}")
            QMessageBox.warning(self, "Download failed",
                                f"{err}\n\nCheck your internet connection or firewall. You can also download the model "
                                "manually and use 'Install from folder/file'.")
        else:
            self.bar.setValue(1000)
            self.msg.setText(f"{key} installed ✓")
            if key == "cuda-libs":
                Settings.get().set_value("redetect_hw", True)
                QMessageBox.information(self, "CUDA pack", "Installed. Restart ProEdit Studio to enable GPU-accelerated AI.")
            from ..ai import segmentation
            segmentation.reset()
        self.refresh()

    def delete(self):
        m = self._sel()
        if m and model_manager.is_installed(m.key):
            if QMessageBox.question(self, "Delete model", f"Delete {m.name}?") == QMessageBox.Yes:
                model_manager.delete_model(m.key)
                self.refresh()

    def install_offline(self):
        m = self._sel()
        if m is None:
            QMessageBox.information(self, "Install", "Select which model you are installing first.")
            return
        if m.kind == "cuda":
            QMessageBox.information(self, "Install", "The CUDA pack can also be provided by installing the NVIDIA "
                                    "CUDA 12 Toolkit and cuDNN 9 system-wide (they are found on PATH automatically).")
            return
        if m.kind == "segmentation":
            path, _ = QFileDialog.getOpenFileName(self, f"Select {m.key}.onnx", "", "ONNX model (*.onnx)")
        else:
            path = QFileDialog.getExistingDirectory(self, "Select the CTranslate2 Whisper model folder (contains model.bin)")
        if not path:
            return
        try:
            model_manager.install_from_folder(m.key, path)
            self.msg.setText("Installed ✓")
        except Exception as e:
            QMessageBox.warning(self, "Install", str(e))
        self.refresh()


class NewProjectDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("New Project")
        self.resize(520, 420)
        lay = QVBoxLayout(self)
        f = QFormLayout()
        self.name = QLineEdit("My Video")
        f.addRow("Project name", self.name)
        lay.addLayout(f)
        lay.addWidget(QLabel("Template"))
        self.list = QListWidget()
        for name, (w, h, fps) in project_io.BUILTIN_TEMPLATES.items():
            it = QListWidgetItem(f"{name}   —   {w}×{h}")
            it.setData(Qt.UserRole, ("builtin", (w, h, fps)))
            self.list.addItem(it)
        for name, path in project_io.user_templates().items():
            it = QListWidgetItem(f"⭐ {name} (my template)")
            it.setData(Qt.UserRole, ("user", str(path)))
            self.list.addItem(it)
        self.list.setCurrentRow(0)
        lay.addWidget(self.list, 1)
        cg = QGroupBox("Custom size (optional)")
        cf = QHBoxLayout(cg)
        self.custom = QCheckBox("Use custom")
        self.cw = QSpinBox(); self.cw.setRange(16, 8192); self.cw.setValue(1920)
        self.ch = QSpinBox(); self.ch.setRange(16, 8192); self.ch.setValue(1080)
        self.cfps = QDoubleSpinBox(); self.cfps.setRange(1, 240); self.cfps.setValue(30)
        for w_ in (self.custom, self.cw, QLabel("×"), self.ch, QLabel("fps"), self.cfps):
            cf.addWidget(w_)
        lay.addWidget(cg)
        mode = QHBoxLayout()
        mode.addWidget(QLabel("Editing mode"))
        self.mode = QComboBox()
        self.mode.addItems(["Easy Mode (beginner friendly)", "Pro Mode (all tools)"])
        mode.addWidget(self.mode, 1)
        lay.addLayout(mode)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def result_project(self):
        from ..core.model import Project
        kind, val = self.list.currentItem().data(Qt.UserRole)
        if self.custom.isChecked():
            p = Project.create(self.cw.value() // 2 * 2, self.ch.value() // 2 * 2, self.cfps.value())
        elif kind == "builtin":
            p = Project.create(*val)
        else:
            p = project_io.load_project(val)
        p.name = self.name.text() or "Untitled"
        p.mode = "easy" if self.mode.currentIndex() == 0 else "pro"
        return p


class SequenceSettingsDialog(QDialog):
    def __init__(self, seq, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Sequence Settings")
        f = QFormLayout(self)
        self.name = QLineEdit(seq.name)
        f.addRow("Name", self.name)
        self.w = QSpinBox(); self.w.setRange(16, 8192); self.w.setValue(seq.width); self.w.setSingleStep(2)
        self.h = QSpinBox(); self.h.setRange(16, 8192); self.h.setValue(seq.height); self.h.setSingleStep(2)
        f.addRow("Width", self.w)
        f.addRow("Height", self.h)
        self.ar = QComboBox()
        self.ar.addItems(["Custom", "16:9", "9:16", "1:1", "4:5", "4:3", "21:9", "2.39:1"])
        self.ar.currentTextChanged.connect(self._ar)
        f.addRow("Aspect ratio", self.ar)
        self.fps = QDoubleSpinBox(); self.fps.setRange(1, 240); self.fps.setValue(seq.fps); self.fps.setDecimals(3)
        f.addRow("Frame rate", self.fps)
        self.bg = QLineEdit(seq.bg_color)
        f.addRow("Background colour", self.bg)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        f.addRow(bb)

    def _ar(self, t):
        ratios = {"16:9": 16 / 9, "9:16": 9 / 16, "1:1": 1, "4:5": 4 / 5, "4:3": 4 / 3, "21:9": 21 / 9, "2.39:1": 2.39}
        if t in ratios:
            r = ratios[t]
            if r >= 1:
                self.w.setValue(max(self.w.value(), self.h.value()) // 2 * 2)
                self.h.setValue(int(round(self.w.value() / r / 2)) * 2)
            else:
                self.h.setValue(max(self.w.value(), self.h.value()) // 2 * 2)
                self.w.setValue(int(round(self.h.value() * r / 2)) * 2)


class PreferencesDialog(QDialog):
    def __init__(self, state, parent=None):
        super().__init__(parent)
        self.state = state
        self.setWindowTitle("Preferences")
        s = Settings.get()
        hw = state.hardware
        f = QFormLayout(self)
        self.cache = QSpinBox(); self.cache.setRange(128, 16384); self.cache.setSuffix(" MB")
        self.cache.setValue(s.value("frame_cache_mb", hw.frame_cache_mb if hw else 512))
        f.addRow("Frame cache (RAM)", self.cache)
        self.hwdec = QCheckBox("Use NVIDIA hardware decoding (NVDEC)")
        self.hwdec.setChecked(s.value("hw_decode", bool(hw and hw.cuda_decode)))
        self.hwdec.setEnabled(bool(hw and hw.cuda_decode))
        f.addRow(self.hwdec)
        self.autosave = QSpinBox(); self.autosave.setRange(1, 60); self.autosave.setSuffix(" min")
        self.autosave.setValue(s.value("autosave_min", 2))
        f.addRow("Autosave every", self.autosave)
        self.backups = QSpinBox(); self.backups.setRange(1, 50)
        self.backups.setValue(s.value("autosave_keep", 5))
        f.addRow("Autosave backups kept", self.backups)
        self.proxy = QCheckBox("Offer proxies automatically for heavy (4K+/HEVC) media")
        self.proxy.setChecked(s.value("auto_proxy", True))
        f.addRow(self.proxy)
        self.mem = QSpinBox(); self.mem.setRange(512, 16384); self.mem.setSuffix(" MB")
        self.mem.setValue(s.value("mem_reserve_mb", 3072))
        self.mem.setToolTip("If free system RAM drops below this, caches are cleared automatically")
        f.addRow("Keep free RAM", self.mem)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        f.addRow(bb)

    def save(self):
        s = Settings.get()
        s.set_value("frame_cache_mb", self.cache.value())
        s.set_value("hw_decode", self.hwdec.isChecked())
        s.set_value("autosave_min", self.autosave.value())
        s.set_value("autosave_keep", self.backups.value())
        s.set_value("auto_proxy", self.proxy.isChecked())
        s.set_value("mem_reserve_mb", self.mem.value())


class HardwareDialog(QDialog):
    def __init__(self, hw, parent=None, first_launch=False):
        super().__init__(parent)
        self.setWindowTitle("Welcome to ProEdit Studio" if first_launch else "Hardware & Performance")
        self.resize(560, 380)
        lay = QVBoxLayout(self)
        if first_launch:
            t = QLabel("Welcome! ProEdit Studio checked your hardware and configured itself automatically:")
            t.setWordWrap(True)
            t.setProperty("heading", True)
            lay.addWidget(t)
        txt = QPlainTextEdit(hw.summary())
        txt.setReadOnly(True)
        lay.addWidget(txt, 1)
        self.txt = txt
        tips = []
        if hw.has_nvidia and hw.nvenc_h264:
            tips.append("✓ Exports use NVIDIA NVENC hardware encoding (much faster).")
        if hw.has_nvidia and not hw.cuda_ai:
            tips.append("ℹ For GPU-accelerated captions, install the 'NVIDIA CUDA acceleration pack' in "
                        "AI ▸ Model Manager, then restart. Captions still work on the CPU.")
        if not hw.has_nvidia:
            tips.append("ℹ No NVIDIA GPU found: CPU encoders are used. Proxies keep 4K editing smooth.")
        tips.append("Next: Download a speech model in AI ▸ Model Manager to enable automatic captions.")
        lab = QLabel("\n".join(tips))
        lab.setWordWrap(True)
        lay.addWidget(lab)
        row = QHBoxLayout()
        if not first_launch:
            rd = QPushButton("Re-detect hardware")
            rd.setToolTip("Run the GPU / NVENC / CUDA checks again (e.g. after a driver update)")
            rd.clicked.connect(self._redetect)
            row.addWidget(rd)
        row.addStretch(1)
        b = QPushButton("Start editing" if first_launch else "Close")
        b.setProperty("accent", True)
        b.clicked.connect(self.accept)
        row.addWidget(b)
        lay.addLayout(row)

    def _redetect(self):
        from PySide6.QtGui import QGuiApplication
        from .. import hardware
        from ..settings import Settings
        QGuiApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            hw = hardware.detect()
        finally:
            QGuiApplication.restoreOverrideCursor()
        Settings.get().set_value("hw_profile", hw.to_dict())
        self.txt.setPlainText(hw.summary() + "\n\nSaved. Cache sizes and GPU decoding are applied on the next start.")
        st = getattr(self.parent(), "state", None)
        if st is not None:
            st.hardware = hw


class MulticamDialog(QDialog):
    def __init__(self, media, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Create Multicam Clip")
        self.media = media
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel("Angles (first = audio/reference):"))
        self.list = QListWidget()
        for m in media:
            self.list.addItem(m.name)
        lay.addWidget(self.list)
        self.sync = QComboBox()
        self.sync.addItems(["Sync by audio waveform", "Sync by start of clips"])
        lay.addWidget(self.sync)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)


SHORTCUTS = [
    ("Space", "Play / pause"), ("J / K / L", "Reverse / stop / fast-forward (press L repeatedly for 2×, 4×)"),
    ("← / →", "Previous / next frame"), ("Shift+← / →", "Jump 1 second"), ("↑ / ↓", "Previous / next edit point"),
    ("Home / End", "Go to start / end"), ("I / O", "Mark in / out"), ("Ctrl+K", "Split at playhead"),
    ("Delete", "Delete selected clips"), ("Shift+Delete", "Ripple delete (close the gap)"),
    ("Ctrl+Z / Ctrl+Y", "Undo / redo"), ("Ctrl+C / X / V", "Copy / cut / paste clips"), ("Ctrl+D", "Duplicate clip"),
    ("V / C / B / N", "Select / Razor / Ripple / Roll tool"), ("S", "Toggle snapping"),
    ("+ / -", "Zoom timeline"), ("\\", "Zoom to fit"), ("M", "Add marker"), ("T", "Add title"),
    ("Ctrl+I", "Import media"), ("Ctrl+E", "Export"), ("Ctrl+S", "Save project"), ("Ctrl+Shift+S", "Save as"),
    ("Ctrl+R", "Speed / duration"), ("Ctrl+Shift+F", "Freeze frame"), ("F11", "Full-screen preview"),
    ("1-9 (multicam)", "Switch camera angle at playhead"), ("Ctrl+Tab", "Toggle Easy / Pro mode"),
]


class ShortcutsDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Keyboard Shortcuts")
        self.resize(560, 620)
        lay = QVBoxLayout(self)
        t = QTableWidget(len(SHORTCUTS), 2)
        t.setHorizontalHeaderLabels(["Keys", "Action"])
        t.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        t.verticalHeader().setVisible(False)
        t.setEditTriggers(QAbstractItemView.NoEditTriggers)
        for i, (k, a) in enumerate(SHORTCUTS):
            t.setItem(i, 0, QTableWidgetItem(k))
            t.setItem(i, 1, QTableWidgetItem(a))
        t.resizeColumnToContents(0)
        lay.addWidget(t)
        b = QPushButton("Close")
        b.clicked.connect(self.accept)
        lay.addWidget(b)
