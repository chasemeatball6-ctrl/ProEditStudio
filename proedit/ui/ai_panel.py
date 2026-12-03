"""AI assistant panel: silence removal, scenes, highlights, reframe, audio cleanup,
background removal, stabilization, tracking, smart organisation, suggestions."""
from __future__ import annotations

import copy

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QPushButton, QLabel, QDoubleSpinBox,
                               QGroupBox, QFormLayout, QCheckBox, QListWidget, QListWidgetItem, QMessageBox,
                               QScrollArea, QSpinBox, QComboBox, QInputDialog, QDialog, QDialogButtonBox)

from ..ai import analysis, model_manager
from ..audio.dsp import create_audio_effect
from ..core import edit_ops
from ..core.model import new_id
from ..render.effects import create_effect
from .state import snapshot


class AIPanel(QWidget):
    def __init__(self, state):
        super().__init__()
        self.state = state
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        sc = QScrollArea()
        sc.setWidgetResizable(True)
        outer.addWidget(sc)
        w = QWidget()
        lay = QVBoxLayout(w)
        sc.setWidget(w)

        # suggestions
        g = QGroupBox("AI Editing Assistant")
        gl = QVBoxLayout(g)
        self.sugg = QListWidget()
        self.sugg.setWordWrap(True)
        self.sugg.setMinimumHeight(110)
        self.sugg.itemDoubleClicked.connect(self._apply_suggestion)
        gl.addWidget(self.sugg)
        row = QHBoxLayout()
        b = QPushButton("Analyze my edit")
        b.setProperty("accent", True)
        b.clicked.connect(self.suggest)
        row.addWidget(b)
        b2 = QPushButton("Apply selected")
        b2.clicked.connect(lambda: self._apply_suggestion(self.sugg.currentItem()))
        row.addWidget(b2)
        gl.addLayout(row)
        lay.addWidget(g)

        # silence
        g = QGroupBox("Silence & Pause Removal")
        f = QFormLayout(g)
        self.sil_auto = QCheckBox("Automatic threshold")
        self.sil_auto.setChecked(True)
        f.addRow(self.sil_auto)
        self.sil_thr = QDoubleSpinBox(); self.sil_thr.setRange(-80, -5); self.sil_thr.setValue(-40); self.sil_thr.setSuffix(" dB")
        f.addRow("Threshold", self.sil_thr)
        self.sil_min = QDoubleSpinBox(); self.sil_min.setRange(0.1, 10); self.sil_min.setValue(0.7); self.sil_min.setSuffix(" s")
        f.addRow("Min. pause", self.sil_min)
        self.sil_pad = QDoubleSpinBox(); self.sil_pad.setRange(0, 1); self.sil_pad.setValue(0.12); self.sil_pad.setSingleStep(0.02); self.sil_pad.setSuffix(" s")
        f.addRow("Keep padding", self.sil_pad)
        row = QHBoxLayout()
        b = QPushButton("Detect (add markers)")
        b.clicked.connect(lambda: self.silence(remove=False))
        row.addWidget(b)
        b = QPushButton("Remove pauses")
        b.setProperty("accent", True)
        b.clicked.connect(lambda: self.silence(remove=True))
        row.addWidget(b)
        f.addRow(row)
        lay.addWidget(g)

        # scenes & highlights
        g = QGroupBox("Scenes & Highlights")
        f = QFormLayout(g)
        self.scene_thr = QDoubleSpinBox(); self.scene_thr.setRange(0.1, 0.9); self.scene_thr.setValue(0.45); self.scene_thr.setSingleStep(0.05)
        f.addRow("Scene sensitivity", self.scene_thr)
        b = QPushButton("Detect scenes & split selected clip")
        b.clicked.connect(self.scene_split)
        f.addRow(b)
        self.hl_n = QSpinBox(); self.hl_n.setRange(1, 20); self.hl_n.setValue(5)
        self.hl_len = QDoubleSpinBox(); self.hl_len.setRange(1, 60); self.hl_len.setValue(6); self.hl_len.setSuffix(" s")
        row = QHBoxLayout(); row.addWidget(self.hl_n); row.addWidget(QLabel("clips of")); row.addWidget(self.hl_len)
        f.addRow("Highlights", row)
        b = QPushButton("Find highlights → new sequence")
        b.clicked.connect(self.highlights)
        f.addRow(b)
        lay.addWidget(g)

        # reframe
        g = QGroupBox("Auto Reframe")
        f = QFormLayout(g)
        self.ref_aspect = QComboBox()
        self.ref_aspect.addItems(["9:16 Vertical (1080×1920)", "1:1 Square (1080×1080)", "4:5 Portrait (1080×1350)"])
        f.addRow("Target", self.ref_aspect)
        b = QPushButton("Reframe sequence (follow faces)")
        b.clicked.connect(self.reframe)
        f.addRow(b)
        lay.addWidget(g)

        # audio cleanup
        g = QGroupBox("Audio Cleanup (selected audio clips)")
        gl = QVBoxLayout(g)
        for txt, fn in (("Background noise reduction", lambda: self.add_audio_fx("noise_reduction")),
                        ("Voice enhancement", lambda: self.add_audio_fx("voice_enhance")),
                        ("Voice isolation", lambda: self.add_audio_fx("voice_isolation")),
                        ("Normalize loudness", self.normalize),
                        ("Sync selected clips by audio", self.sync_clips)):
            b = QPushButton(txt)
            b.clicked.connect(fn)
            gl.addWidget(b)
        lay.addWidget(g)

        # visual AI
        g = QGroupBox("Visual AI (selected video clip)")
        gl = QVBoxLayout(g)
        b = QPushButton("AI background removal")
        b.clicked.connect(self.bg_removal)
        gl.addWidget(b)
        b = QPushButton("Stabilize clip")
        b.clicked.connect(lambda: self.stabilize_clip(self.state.primary_clip()))
        gl.addWidget(b)
        b = QPushButton("Track object → attach title/overlay")
        b.setToolTip("Select the overlay clip (e.g. a title) and the video clip, then track")
        b.clicked.connect(self.track_attach)
        gl.addWidget(b)
        b = QPushButton("Smart organize media into bins")
        b.clicked.connect(self.smart_organize)
        gl.addWidget(b)
        lay.addWidget(g)
        lay.addStretch(1)

    # ------------------------------------------------------------ helpers
    def _sel_video(self):
        st = self.state
        for c in st.selected_clips():
            if any(c in t.clips for t in st.seq.video_tracks):
                m = st.project.media_by_id(c.media_id) if c.media_id else None
                if m and m.kind == "video" and not m.missing:
                    return c, m
        return None, None

    # ------------------------------------------------------------ suggestions
    def suggest(self):
        proj = snapshot(self.state.project)
        sid = self.state.seq.id

        def work(task):
            return analysis.editing_suggestions(proj, proj.sequence_by_id(sid))

        def done(items):
            self.sugg.clear()
            for s in items:
                it = QListWidgetItem(("▶ " if s.get("action") else "• ") + s["text"])
                it.setData(Qt.UserRole, s.get("action", ""))
                self.sugg.addItem(it)
            if not items:
                self.sugg.addItem("Looks great! No suggestions right now.")

        self.state.run_task("Analyzing edit", work, done)

    def _apply_suggestion(self, item):
        if item is None:
            return
        a = item.data(Qt.UserRole)
        win = self.window()
        st = self.state
        if a == "captions":
            win.show_panel("captions")
        elif a == "remove_silence":
            self.silence(remove=True)
        elif a == "limiter":
            with st.edit("Master limiter"):
                st.seq.master_effects.append(create_audio_effect("limiter", {"ceiling": -1.0}))
        elif a == "normalize":
            st.select([c.id for t in st.seq.audio_tracks for c in t.clips])
            self.normalize()
        elif a == "scenes":
            vc = [c for t in st.seq.video_tracks for c in t.clips if c.duration > 20 and c.media_id]
            if vc:
                st.select([vc[0].id])
                self.scene_split()
        elif a == "transitions":
            with st.edit("Add transitions"):
                for t in st.seq.video_tracks:
                    for c in t.clips:
                        if any(abs(o.end - c.start) < 0.05 for o in t.clips if o is not c):
                            c.transition_in = {"type": "cross_dissolve", "duration": min(0.5, c.duration / 3)}
        elif a == "ducking":
            with st.edit("Enable ducking"):
                st.seq.ducking["enabled"] = True
        elif a == "reframe":
            self.reframe()
        elif a == "highlights":
            self.highlights()

    # ------------------------------------------------------------ silence
    def silence(self, remove: bool):
        st = self.state
        proj = snapshot(st.project)
        sid = st.seq.id
        auto, thr, mn, pad = self.sil_auto.isChecked(), self.sil_thr.value(), self.sil_min.value(), self.sil_pad.value()

        def work(task):
            s = proj.sequence_by_id(sid)
            audio = analysis.sequence_audio(proj, s)
            task.set_progress(0.6)
            t = analysis.auto_threshold(audio) if auto else thr
            return analysis.detect_silence(audio, t, mn), t

        def done(res):
            sil, t = res
            if not sil:
                QMessageBox.information(self, "Silence", "No pauses found with these settings.")
                return
            total = sum(e - s for s, e in sil)
            if remove:
                if QMessageBox.question(self, "Remove pauses",
                                        f"Remove {len(sil)} pauses ({total:.1f}s) from all unlocked tracks?\n"
                                        f"(threshold {t:.1f} dB – you can undo)") != QMessageBox.Yes:
                    return
                with st.edit("Remove pauses"):
                    removed = analysis.remove_silences(st.seq, sil, pad)
                st.status.emit(f"Removed {removed:.1f}s of pauses")
            else:
                with st.edit("Silence markers"):
                    for s, e in sil:
                        st.seq.markers.append({"t": s, "name": f"Pause {e - s:.1f}s", "color": "#F43F5E"})
                st.status.emit(f"Marked {len(sil)} pauses (threshold {t:.1f} dB)")

        st.run_task("Detecting silence", work, done)

    # ------------------------------------------------------------ scenes
    def detect_scenes_media(self, m):
        thr = self.scene_thr.value()

        def work(task):
            return analysis.detect_scenes(m.path, thr, progress=task.set_progress, cancelled=task.is_cancelled)

        def done(cuts):
            with self.state.edit("Scene detection"):
                mm = self.state.project.media_by_id(m.id)
                if mm:
                    mm.scenes = cuts
            QMessageBox.information(self, "Scenes", f"Found {len(cuts)} scene changes in {m.name}.")

        self.state.run_task(f"Detecting scenes in {m.name}", work, done)

    def scene_split(self):
        c, m = self._sel_video()
        if c is None:
            QMessageBox.information(self, "Scenes", "Select a video clip on the timeline first.")
            return
        thr = self.scene_thr.value()
        cid = c.id

        def work(task):
            return analysis.detect_scenes(m.path, thr, progress=task.set_progress, cancelled=task.is_cancelled)

        def done(cuts):
            st = self.state
            tr, clip = st.seq.find_clip(cid)
            if clip is None:
                return
            times = []
            for sc in cuts:
                lt = analysis._source_to_local(clip, sc)
                if lt is not None and 0.05 < lt < clip.duration - 0.05:
                    times.append(clip.start + lt)
            ids = {x.id for x in st.seq.linked_clips(clip)}
            with st.edit("Split at scenes"):
                for t in sorted(times, reverse=True):
                    edit_ops.split_at(st.seq, t, None)
                    ids |= {x.id for tr_ in st.seq.all_tracks() for x in tr_.clips if abs(x.start - t) < 1e-6}
            st.status.emit(f"Split into {len(times) + 1} scenes")

        self.state.run_task("Detecting scenes", work, done)

    # ------------------------------------------------------------ highlights
    def highlights(self):
        st = self.state
        c, m = self._sel_video()
        if m is None:
            vids = [x for x in st.project.media if x.kind == "video" and not x.missing]
            if not vids:
                QMessageBox.information(self, "Highlights", "Import a video first.")
                return
            m = max(vids, key=lambda x: x.duration)
        n, ln = self.hl_n.value(), self.hl_len.value()

        def work(task):
            return analysis.detect_highlights(m, n, ln, task.is_cancelled)

        def done(picks):
            from ..core.model import Sequence
            seq0 = st.seq
            with st.edit("Highlight reel"):
                s = Sequence.create(name=f"Highlights – {m.name}", width=seq0.width, height=seq0.height, fps=seq0.fps)
                st.project.sequences.append(s)
                t = 0.0
                for p in picks:
                    cl = edit_ops.add_media_to_timeline(st.project, s, m, t)
                    for x in cl:
                        x.in_point = p["start"]
                        x.duration = p["end"] - p["start"]
                        x.transition_in = {"type": "cross_dissolve", "duration": 0.3} if t > 0 and x in s.video_tracks[0].clips else {}
                    t += p["end"] - p["start"]
                from ..core.model import MediaItem
                st.project.media.append(MediaItem(name=s.name, kind="sequence", sequence_id=s.id, duration=t,
                                                  width=s.width, height=s.height, fps=s.fps, has_video=True, has_audio=True,
                                                  bin="Sequences"))
                st.project.active_sequence = s.id
            st.project_replaced.emit()
            st.changed(media=True)
            st.status.emit(f"Created highlight reel with {len(picks)} clips")

        st.run_task("Finding highlights", work, done)

    # ------------------------------------------------------------ reframe
    def reframe(self):
        st = self.state
        w, h = [(1080, 1920), (1080, 1080), (1080, 1350)][self.ref_aspect.currentIndex()]
        proj = snapshot(st.project)
        sid = st.seq.id

        def work(task):
            s = proj.sequence_by_id(sid)
            new = analysis.auto_reframe(proj, s, w, h, task.set_progress, task.is_cancelled)
            return new.to_dict()

        def done(d):
            from ..core.model import Sequence, MediaItem
            with st.edit("Auto reframe"):
                s = Sequence.from_dict(d)
                st.project.sequences.append(s)
                st.project.media.append(MediaItem(name=s.name, kind="sequence", sequence_id=s.id, duration=s.duration,
                                                  width=s.width, height=s.height, fps=s.fps, has_video=True,
                                                  has_audio=True, bin="Sequences"))
                st.project.active_sequence = s.id
            st.project_replaced.emit()
            st.changed(media=True)
            st.status.emit("Created reframed sequence")

        st.run_task("Auto reframing", work, done)

    # ------------------------------------------------------------ audio
    def _audio_clips(self):
        st = self.state
        sel = st.selected_clips()
        a = [c for c in sel if any(c in t.clips for t in st.seq.audio_tracks)]
        if not a:
            a = [x for c in sel for x in st.seq.linked_clips(c) if any(x in t.clips for t in st.seq.audio_tracks)]
        return a

    def add_audio_fx(self, key):
        clips = self._audio_clips()
        if not clips:
            QMessageBox.information(self, "Audio", "Select a clip with audio on the timeline first.")
            return
        with self.state.edit("Audio cleanup"):
            for c in clips:
                if not any(e["type"] == key for e in c.audio_effects):
                    c.audio_effects.append(create_audio_effect(key))
        self.state.status.emit(f"Added {key.replace('_', ' ')} to {len(clips)} clip(s)")

    def normalize(self):
        clips = self._audio_clips()
        if not clips:
            QMessageBox.information(self, "Normalize", "Select audio clips first.")
            return
        proj = snapshot(self.state.project)
        ids = [c.id for c in clips]

        def work(task):
            out = {}
            s = proj.sequence
            for i, cid in enumerate(ids):
                _, c = s.find_clip(cid)
                out[cid] = analysis.normalize_gain_db(proj, c)
                task.set_progress((i + 1) / len(ids))
            return out

        def done(gains):
            with self.state.edit("Normalize"):
                for cid, g in gains.items():
                    _, c = self.state.seq.find_clip(cid)
                    if c:
                        c.audio["volume"]["k"] = []
                        c.audio["volume"]["v"] = round(g, 2)
            self.state.status.emit("Normalized " + ", ".join(f"{g:+.1f} dB" for g in gains.values()))

        self.state.run_task("Normalizing audio", work, done)

    def sync_clips(self):
        st = self.state
        clips = [c for c in st.selected_clips() if c.media_id]
        media = []
        for c in clips:
            m = st.project.media_by_id(c.media_id)
            if m and m.has_audio and m.id not in [x.id for _, x in media]:
                media.append((c, m))
        if len(media) < 2:
            QMessageBox.information(self, "Sync", "Select two or more clips (from different files) that recorded the same sound.")
            return

        def work(task):
            ref = media[0][1]
            return [analysis.audio_offset(ref.path, m.path) for _, m in media[1:]]

        def done(offs):
            ref_clip = media[0][0]
            with st.edit("Sync by audio"):
                for (c, m), off in zip(media[1:], offs):
                    # an event at ref source time T is at T + off in `other`
                    new_start = ref_clip.start - (ref_clip.in_point + off - c.in_point)
                    for x in st.seq.linked_clips(c):
                        x.start = max(0.0, new_start)
            st.status.emit("Synced: " + ", ".join(f"{o:+.3f}s" for o in offs))

        st.run_task("Syncing audio", work, done)

    # ------------------------------------------------------------ visual
    def bg_removal(self):
        c, m = self._sel_video()
        if c is None:
            QMessageBox.information(self, "Background removal", "Select a video clip first.")
            return
        if not (model_manager.is_installed("u2net_human_seg") or model_manager.is_installed("u2netp")):
            if QMessageBox.question(self, "Model needed", "Background removal needs a segmentation model "
                                    "(one-time download). Open the Model Manager?") == QMessageBox.Yes:
                self.window().open_model_manager(select="u2net_human_seg")
            return
        key = "u2net_human_seg" if model_manager.is_installed("u2net_human_seg") else "u2netp"
        with self.state.edit("AI background removal"):
            c.effects.append(create_effect("ai_bg_removal", {"model": key}))
        self.state.status.emit("Background removal added (tip: lower preview quality for smoother playback)")

    def stabilize_clip(self, c):
        st = self.state
        if c is None:
            QMessageBox.information(self, "Stabilize", "Select a video clip first.")
            return
        m = st.project.media_by_id(c.media_id)
        if m is None or m.kind != "video":
            QMessageBox.information(self, "Stabilize", "Stabilization works on video clips.")
            return
        cid = c.id

        def work(task):
            return analysis.analyze_stabilization(m.path, 1.0, task.set_progress, task.is_cancelled)

        def done(res):
            with st.edit("Stabilize"):
                for x in st.project.sequence.all_tracks():
                    for cl in x.clips:
                        if cl.media_id == m.id and (cl.id == cid or cl.id in st.selection):
                            cl.stabilize = copy.deepcopy(res)
            st.status.emit(f"Stabilized (crop zoom {res['zoom']:.2f}×)")

        st.run_task(f"Stabilizing {m.name}", work, done)

    def _ask_box(self, title):
        dlg = QDialog(self)
        dlg.setWindowTitle(title)
        f = QFormLayout(dlg)
        spins = []
        for lab, v in (("Center X %", 50), ("Center Y %", 50), ("Width %", 20), ("Height %", 20)):
            s = QDoubleSpinBox()
            s.setRange(0, 100)
            s.setValue(v)
            f.addRow(lab, s)
            spins.append(s)
        f.addRow(QLabel("Region (of the source frame) at the playhead to follow."))
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(dlg.accept)
        bb.rejected.connect(dlg.reject)
        f.addRow(bb)
        return [s.value() / 100 for s in spins] if dlg.exec() == QDialog.Accepted else None

    def track_mask(self, c, eff):
        st = self.state
        m = st.project.media_by_id(c.media_id)
        if m is None or m.kind != "video":
            return
        from ..core.model import param_value
        lt = max(0.0, min(st.time - c.start, c.duration))
        box = (param_value(eff["params"]["cx"], lt) / 100, param_value(eff["params"]["cy"], lt) / 100,
               param_value(eff["params"]["w"], lt) / 100, param_value(eff["params"]["h"], lt) / 100)
        t0 = c.source_time(c.start + lt)
        t1 = c.source_out if not c.reverse else c.in_point
        cid, eid = c.id, eff["id"]

        def work(task):
            return analysis.track_region(m.path, min(t0, t1), max(t0, t1), box, progress=task.set_progress,
                                         cancelled=task.is_cancelled)

        def done(track):
            _, clip = st.seq.find_clip(cid)
            e = next((x for x in clip.effects if x["id"] == eid), None) if clip else None
            if e is None:
                return
            with st.edit("Track mask"):
                analysis.apply_track_to_mask(clip, e, track)
            st.status.emit(f"Tracked {len(track)} frames")

        st.run_task("Tracking mask", work, done)

    def track_attach(self):
        st = self.state
        sel = st.selected_clips()
        vid = None
        overlay = None
        for c in sel:
            m = st.project.media_by_id(c.media_id) if c.media_id else None
            if m and m.kind == "video" and vid is None and any(c in t.clips for t in st.seq.video_tracks):
                vid = (c, m)
            elif any(c in t.clips for t in st.seq.video_tracks) and overlay is None:
                overlay = c
        if vid is None or overlay is None or overlay is vid[0]:
            QMessageBox.information(self, "Track", "Ctrl+click to select BOTH the video clip and the overlay "
                                    "(title / image) that should follow the object.")
            return
        box = self._ask_box("Region to track")
        if box is None:
            return
        c, m = vid
        lt = max(0.0, min(st.time - c.start, c.duration))
        t0 = c.source_time(c.start + lt)
        t1 = c.source_out
        cid, oid = c.id, overlay.id

        def work(task):
            return analysis.track_region(m.path, t0, t1, tuple(box), progress=task.set_progress, cancelled=task.is_cancelled)

        def done(track):
            _, vc = st.seq.find_clip(cid)
            _, oc = st.seq.find_clip(oid)
            if vc is None or oc is None:
                return
            with st.edit("Attach to tracked object"):
                analysis.apply_track_to_position(oc, vc, track, st.seq, m)
            st.status.emit(f"Overlay now follows the tracked object ({len(track)} frames)")

        st.run_task("Motion tracking", work, done)

    def smart_organize(self):
        st = self.state
        bins = analysis.smart_bins(st.project.media)
        with st.edit("Smart organize"):
            for m in st.project.media:
                if m.id in bins:
                    m.bin = bins[m.id]
        st.status.emit("Media organized into bins")
