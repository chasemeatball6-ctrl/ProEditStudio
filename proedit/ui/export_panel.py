"""Export panel: presets (YouTube, TikTok, Reels, Shorts, Twitch…) and full custom control."""
from __future__ import annotations

import os
import time

from PySide6.QtCore import QTimer, Qt
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QFormLayout, QComboBox, QSpinBox,
                               QDoubleSpinBox, QCheckBox, QPushButton, QLineEdit, QFileDialog, QProgressBar,
                               QLabel, QGroupBox, QListWidget, QMessageBox, QScrollArea)

from ..export.exporter import (ExportJob, ExportSettings, PRESETS, CONTAINERS, SPEEDS, apply_preset,
                               VERTICAL_PRESETS)
from ..settings import Settings
from .. import ffmpeg_util


def _fmt_eta(s):
    s = int(s)
    return f"{s // 60}m {s % 60:02d}s" if s >= 60 else f"{s}s"


class ExportPanel(QWidget):
    def __init__(self, state):
        super().__init__()
        self.state = state
        self.jobs: list[ExportJob] = []
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        sc = QScrollArea()
        sc.setWidgetResizable(True)
        outer.addWidget(sc)
        w = QWidget()
        sc.setWidget(w)
        lay = QVBoxLayout(w)
        f = QFormLayout()
        self.preset = QComboBox()
        self.preset.addItem("Match sequence (custom)")
        self.preset.addItems(list(PRESETS))
        self.preset.currentTextChanged.connect(self._preset)
        f.addRow("Preset", self.preset)
        row = QHBoxLayout()
        self.path = QLineEdit()
        row.addWidget(self.path, 1)
        b = QPushButton("…")
        b.clicked.connect(self._browse)
        row.addWidget(b)
        f.addRow("Output file", row)
        lay.addLayout(f)

        self.adv = QGroupBox("Video")
        fa = QFormLayout(self.adv)
        self.container = QComboBox()
        self.container.addItems(list(CONTAINERS))
        self.container.currentTextChanged.connect(self._container)
        fa.addRow("Format", self.container)
        self.vcodec = QComboBox()
        fa.addRow("Codec", self.vcodec)
        self.hw = QCheckBox("Use NVIDIA NVENC hardware encoder when available")
        self.hw.setChecked(True)
        fa.addRow(self.hw)
        res = QHBoxLayout()
        self.w = QSpinBox(); self.w.setRange(16, 8192); self.w.setSingleStep(2)
        self.h = QSpinBox(); self.h.setRange(16, 8192); self.h.setSingleStep(2)
        res.addWidget(self.w); res.addWidget(QLabel("×")); res.addWidget(self.h)
        self.res_combo = QComboBox()
        self.res_combo.addItems(["Custom", "720p", "1080p", "1440p", "4K", "8K", "Vertical 1080×1920", "Square 1080"])
        self.res_combo.currentTextChanged.connect(self._res_preset)
        res.addWidget(self.res_combo)
        fa.addRow("Resolution", res)
        self.fps = QComboBox()
        self.fps.setEditable(True)
        self.fps.addItems(["23.976", "24", "25", "29.97", "30", "48", "50", "59.94", "60", "120"])
        fa.addRow("Frame rate", self.fps)
        self.rate_mode = QComboBox()
        self.rate_mode.addItems(["Constant quality (CRF/CQ)", "Target bitrate"])
        self.rate_mode.currentIndexChanged.connect(self._rate_mode)
        fa.addRow("Rate control", self.rate_mode)
        self.quality = QSpinBox(); self.quality.setRange(0, 51); self.quality.setValue(20)
        self.quality.setToolTip("Lower = higher quality, bigger file (18-23 typical)")
        fa.addRow("Quality", self.quality)
        self.bitrate = QSpinBox(); self.bitrate.setRange(100, 400000); self.bitrate.setSuffix(" kbps"); self.bitrate.setSingleStep(1000)
        fa.addRow("Bitrate", self.bitrate)
        self.speed = QComboBox(); self.speed.addItems(SPEEDS); self.speed.setCurrentText("Balanced")
        fa.addRow("Encoding speed", self.speed)
        lay.addWidget(self.adv)

        self.aud = QGroupBox("Audio")
        fb = QFormLayout(self.aud)
        self.acodec = QComboBox()
        fb.addRow("Codec", self.acodec)
        self.abitrate = QComboBox(); self.abitrate.addItems(["96", "128", "160", "192", "256", "320", "384"])
        self.abitrate.setCurrentText("320")
        fb.addRow("Bitrate (kbps)", self.abitrate)
        self.srate = QComboBox(); self.srate.addItems(["44100", "48000", "96000"]); self.srate.setCurrentText("48000")
        fb.addRow("Sample rate", self.srate)
        lay.addWidget(self.aud)

        g = QGroupBox("Options")
        fo = QFormLayout(g)
        self.range = QComboBox(); self.range.addItems(["Entire sequence", "In/Out range"])
        fo.addRow("Range", self.range)
        self.burn = QCheckBox("Burn in captions"); self.burn.setChecked(True)
        fo.addRow(self.burn)
        self.srt = QCheckBox("Also save captions as .srt"); fo.addRow(self.srt)
        self.audio_only = QCheckBox("Audio only"); fo.addRow(self.audio_only)
        self.open_folder = QCheckBox("Open folder when done"); fo.addRow(self.open_folder)
        lay.addWidget(g)

        self.est = QLabel("")
        self.est.setProperty("dim", True)
        self.est.setWordWrap(True)
        lay.addWidget(self.est)
        self.go = QPushButton("🚀 Export")
        self.go.setProperty("accent", True)
        self.go.setMinimumHeight(36)
        self.go.clicked.connect(self.start)
        lay.addWidget(self.go)
        self.progress = QProgressBar()
        self.progress.setRange(0, 1000)
        lay.addWidget(self.progress)
        self.status = QLabel("Ready")
        self.status.setWordWrap(True)
        lay.addWidget(self.status)
        self.cancel_btn = QPushButton("Cancel export")
        self.cancel_btn.clicked.connect(self.cancel)
        self.cancel_btn.setEnabled(False)
        lay.addWidget(self.cancel_btn)
        lay.addWidget(QLabel("History"))
        self.history = QListWidget()
        self.history.setMaximumHeight(110)
        lay.addWidget(self.history)
        lay.addStretch(1)

        self.timer = QTimer(self)
        self.timer.timeout.connect(self._poll)
        state.mode_changed.connect(self._mode)
        state.project_replaced.connect(self._match_seq)
        for wdg in (self.w, self.h, self.bitrate, self.quality):
            wdg.valueChanged.connect(self._estimate)
        self.rate_mode.currentIndexChanged.connect(self._estimate)
        self._container("mp4")
        self._match_seq()
        self._mode(state.mode)
        self._rate_mode(0)

    # ------------------------------------------------------------
    def _mode(self, mode):
        easy = mode == "easy"
        self.adv.setVisible(not easy)
        self.aud.setVisible(not easy)
        if easy and self.preset.currentIndex() == 0:
            self.preset.setCurrentText("YouTube 1080p")

    def _match_seq(self):
        seq = self.state.seq
        self.w.setValue(seq.width)
        self.h.setValue(seq.height)
        self.fps.setCurrentText(f"{seq.fps:g}")
        if not self.path.text():
            d = Settings.get().value("export_dir", os.path.join(os.path.expanduser("~"), "Videos"))
            self.path.setText(os.path.join(d, f"{self.state.project.name or 'export'}.mp4"))
        self._estimate()

    def _container(self, c):
        cur_v, cur_a = self.vcodec.currentText(), self.acodec.currentText()
        self.vcodec.clear()
        self.vcodec.addItems(CONTAINERS[c]["video"])
        self.acodec.clear()
        self.acodec.addItems(CONTAINERS[c]["audio"])
        if cur_v in CONTAINERS[c]["video"]:
            self.vcodec.setCurrentText(cur_v)
        if cur_a in CONTAINERS[c]["audio"]:
            self.acodec.setCurrentText(cur_a)
        p = self.path.text()
        if p:
            self.path.setText(os.path.splitext(p)[0] + "." + c)

    def _rate_mode(self, i):
        self.quality.setEnabled(i == 0)
        self.bitrate.setEnabled(i == 1)

    def _res_preset(self, name):
        m = {"720p": (1280, 720), "1080p": (1920, 1080), "1440p": (2560, 1440), "4K": (3840, 2160),
             "8K": (7680, 4320), "Vertical 1080×1920": (1080, 1920), "Square 1080": (1080, 1080)}
        if name in m:
            self.w.setValue(m[name][0])
            self.h.setValue(m[name][1])
            if name == "8K" and self.vcodec.currentText() == "h264":
                self.vcodec.setCurrentText("hevc")

    def _preset(self, name):
        if name not in PRESETS:
            self._match_seq()
            return
        s = apply_preset(ExportSettings(), name, self.state.seq)
        self.container.setCurrentText(s.container)
        self._container(s.container)
        self.vcodec.setCurrentText(s.vcodec)
        self.acodec.setCurrentText(s.acodec)
        self.w.setValue(s.width)
        self.h.setValue(s.height)
        self.fps.setCurrentText(f"{s.fps:g}")
        self.rate_mode.setCurrentIndex(0 if s.rate_mode == "quality" else 1)
        self.quality.setValue(s.quality)
        self.bitrate.setValue(s.bitrate_kbps)
        self.speed.setCurrentText(s.speed)
        self.abitrate.setCurrentText(str(s.abitrate_kbps))
        seq = self.state.seq
        if name in VERTICAL_PRESETS and seq.width > seq.height:
            self.est.setText("⚠ This preset is vertical but your sequence is horizontal. "
                             "Use AI ▸ Auto Reframe first, or the video will be letterboxed.")
            return
        self._estimate()

    def _estimate(self):
        seq = self.state.seq
        dur = seq.duration
        if self.rate_mode.currentIndex() == 1:
            mb = (self.bitrate.value() + int(self.abitrate.currentText() or 320)) * dur / 8 / 1024
            size = f"≈ {mb:.0f} MB"
        else:
            size = "size depends on content"
        enc = "NVENC (GPU)" if self.hw.isChecked() and ffmpeg_util.encoder_works("h264_nvenc") else "CPU encoder"
        self.est.setText(f"{self.w.value()}×{self.h.value()} · {dur:.1f}s · {size} · {enc}")

    def _browse(self):
        c = self.container.currentText()
        path, _ = QFileDialog.getSaveFileName(self, "Export to", self.path.text(), f"{c.upper()} (*.{c})")
        if path:
            if not path.lower().endswith("." + c):
                path += "." + c
            self.path.setText(path)
            Settings.get().set_value("export_dir", os.path.dirname(path))

    def settings(self) -> ExportSettings:
        st = self.state
        s = ExportSettings()
        s.path = self.path.text()
        s.container = self.container.currentText()
        s.vcodec = self.vcodec.currentText()
        s.acodec = self.acodec.currentText()
        s.hardware = self.hw.isChecked()
        s.width, s.height = self.w.value(), self.h.value()
        try:
            s.fps = float(self.fps.currentText())
        except ValueError:
            s.fps = st.seq.fps
        s.rate_mode = "quality" if self.rate_mode.currentIndex() == 0 else "bitrate"
        s.quality = self.quality.value()
        s.bitrate_kbps = self.bitrate.value()
        s.speed = self.speed.currentText()
        s.abitrate_kbps = int(self.abitrate.currentText())
        s.sample_rate = int(self.srate.currentText())
        s.burn_captions = self.burn.isChecked()
        s.sidecar_srt = self.srt.isChecked()
        if self.audio_only.isChecked():
            s.include_video = False
        if self.range.currentIndex() == 1:
            s.range_start = st.in_point or 0.0
            s.range_end = st.out_point if st.out_point is not None else -1
        return s

    def start(self):
        st = self.state
        if st.seq.duration <= 0:
            QMessageBox.information(self, "Export", "The timeline is empty.")
            return
        s = self.settings()
        if not s.path:
            self._browse()
            s.path = self.path.text()
            if not s.path:
                return
        if not s.include_video:
            ext = {"aac": ".m4a", "mp3": ".mp3", "opus": ".opus", "flac": ".flac", "pcm": ".wav"}[s.acodec]
            s.path = os.path.splitext(s.path)[0] + ext
        if os.path.exists(s.path) and QMessageBox.question(self, "Export", f"Overwrite {os.path.basename(s.path)}?") != QMessageBox.Yes:
            return
        if any(not j.done for j in self.jobs):
            QMessageBox.information(self, "Export", "An export is already running.")
            return
        job = ExportJob(st.project, st.seq.id, s)
        job.t_start = time.time()
        self.jobs.append(job)
        job.start()
        self.go.setEnabled(False)
        self.cancel_btn.setEnabled(True)
        self.timer.start(200)

    def cancel(self):
        for j in self.jobs:
            if not j.done:
                j.cancel()

    def _poll(self):
        running = [j for j in self.jobs if not j.done]
        j = running[0] if running else (self.jobs[-1] if self.jobs else None)
        if j is None:
            return
        self.progress.setValue(int(j.progress * 1000))
        txt = j.status
        if j.fps_rate:
            txt += f" · {j.fps_rate:.1f} fps · ETA {_fmt_eta(j.eta)}"
        self.status.setText(txt)
        if j.done:
            self.timer.stop()
            self.go.setEnabled(True)
            self.cancel_btn.setEnabled(False)
            el = time.time() - getattr(j, "t_start", time.time())
            if j.status == "Finished":
                size = os.path.getsize(j.s.path) / 1024 / 1024 if os.path.exists(j.s.path) else 0
                self.history.insertItem(0, f"✓ {os.path.basename(j.s.path)} · {size:.1f} MB · {_fmt_eta(el)} · {j.encoder_name}")
                self.status.setText(f"Done in {_fmt_eta(el)} → {j.s.path}")
                self.state.status.emit(f"Export finished: {j.s.path}")
                if self.open_folder.isChecked():
                    from PySide6.QtGui import QDesktopServices
                    from PySide6.QtCore import QUrl
                    QDesktopServices.openUrl(QUrl.fromLocalFile(os.path.dirname(j.s.path)))
            elif j.status == "Failed":
                self.history.insertItem(0, f"✗ {os.path.basename(j.s.path)} failed")
                QMessageBox.critical(self, "Export failed", j.error[-2000:])
            else:
                self.history.insertItem(0, f"– {os.path.basename(j.s.path)} cancelled")
