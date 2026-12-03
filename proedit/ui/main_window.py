"""Main application window: docks, menus, shortcuts, autosave, recovery, modes, workspaces."""
from __future__ import annotations

import copy
import json
import os
import time

import psutil
from PySide6.QtCore import Qt, QTimer, QByteArray, QUrl
from PySide6.QtGui import QAction, QKeySequence, QDesktopServices, QActionGroup, QImage
from PySide6.QtWidgets import (QMainWindow, QDockWidget, QWidget, QToolBar, QLabel, QFileDialog, QMessageBox,
                               QInputDialog, QProgressBar, QPushButton, QHBoxLayout, QApplication, QVBoxLayout,
                               QToolButton, QMenu)

from .. import __version__, APP_NAME
from ..core import edit_ops, project_io
from ..core.model import Clip, MediaItem, Sequence, new_id
from ..media.decoder import FRAME_CACHE
from ..paths import cache_dir, resource_path
from ..settings import Settings
from . import theme
from .ai_panel import AIPanel
from .captions_panel import CaptionsPanel
from .dialogs import (ModelManagerDialog, NewProjectDialog, PreferencesDialog, HardwareDialog, ShortcutsDialog,
                      SequenceSettingsDialog, MulticamDialog)
from .effects_panel import EffectsPanel
from .export_panel import ExportPanel
from .inspector import InspectorPanel
from .media_panel import MediaPanel
from .mixer_panel import MixerPanel
from .player import Player
from .preview import PreviewPanel, VideoCanvas
from .state import AppState
from .timeline import TimelinePanel

PANELS = ["media", "effects", "inspector", "captions", "ai", "export", "mixer", "timeline"]


class FullscreenPreview(QWidget):
    def __init__(self, state, player):
        super().__init__()
        self.setWindowTitle("Preview")
        self.canvas = VideoCanvas(state)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self.canvas)
        player.frame_ready.connect(lambda img, t: self.canvas.set_image(img))
        self.player = player

    def keyPressEvent(self, e):
        if e.key() in (Qt.Key_Escape, Qt.Key_F11):
            self.close()
        elif e.key() == Qt.Key_Space:
            self.player.toggle()


class MainWindow(QMainWindow):
    def __init__(self, hardware):
        super().__init__()
        self.state = AppState(hardware)
        st = self.state
        self.setWindowTitle(APP_NAME)
        self.resize(1600, 950)
        self.setDockNestingEnabled(True)
        self.setDockOptions(QMainWindow.AllowTabbedDocks | QMainWindow.AllowNestedDocks | QMainWindow.AnimatedDocks)
        self.player = Player(st)
        self.preview = PreviewPanel(st, self.player)
        self.setCentralWidget(self.preview)

        self.media_panel = MediaPanel(st)
        self.effects_panel = EffectsPanel(st)
        self.inspector = InspectorPanel(st)
        self.captions_panel = CaptionsPanel(st)
        self.ai_panel = AIPanel(st)
        self.export_panel = ExportPanel(st)
        self.mixer = MixerPanel(st)
        self.timeline = TimelinePanel(st)
        self.docks = {}
        self._dock("media", "Media Library", self.media_panel, Qt.LeftDockWidgetArea)
        self._dock("effects", "Effects", self.effects_panel, Qt.LeftDockWidgetArea)
        self._dock("inspector", "Properties", self.inspector, Qt.RightDockWidgetArea)
        self._dock("captions", "Captions", self.captions_panel, Qt.RightDockWidgetArea)
        self._dock("ai", "AI Assistant", self.ai_panel, Qt.RightDockWidgetArea)
        self._dock("export", "Export", self.export_panel, Qt.RightDockWidgetArea)
        self._dock("timeline", "Timeline", self.timeline, Qt.BottomDockWidgetArea)
        self._dock("mixer", "Audio Mixer", self.mixer, Qt.BottomDockWidgetArea)
        self._initial_layout()

        self.actions_map: dict[str, QAction] = {}
        self._build_actions()
        self._build_menus()
        self._build_toolbar()
        self._build_status()

        self.timeline.inspect.connect(lambda: self.show_panel("inspector"))
        self.timeline.open_captions.connect(lambda: self.show_panel("captions"))
        self.timeline.caption_selected.connect(self.captions_panel.select_row)
        self.timeline.apply_effect_payload.connect(self.effects_panel.apply)
        self.timeline.import_and_place.connect(lambda paths, t: self.media_panel.import_paths(paths, "", t))
        # Queued: these slots repaint/relayout (QStatusBar::showMessage repaints synchronously) and the
        # signals can fire from inside another widget's paintEvent (e.g. the timeline requesting a
        # waveform). A nested repaint there destroys the active QPainter -> crash.
        st.status.connect(self._show_status, Qt.QueuedConnection)
        st.project_changed.connect(self._update_title)
        st.project_replaced.connect(self._on_replaced)
        st.mode_changed.connect(self._apply_mode)
        st.tasks_changed.connect(self._tasks, Qt.QueuedConnection)

        self.autosave_timer = QTimer(self)
        self.autosave_timer.timeout.connect(self.autosave)
        self.autosave_timer.start(int(Settings.get().value("autosave_min", 2)) * 60_000)
        self.monitor = QTimer(self)
        self.monitor.timeout.connect(self._monitor)
        self.monitor.start(3000)
        self.fullscreen = None
        self._apply_mode(st.mode)
        self._restore_geometry()
        self._update_title()
        QTimer.singleShot(200, self.player.request_frame)

    # ------------------------------------------------------------------ docks
    def _dock(self, key, title, widget, area):
        d = QDockWidget(title, self)
        d.setObjectName(f"dock_{key}")
        d.setWidget(widget)
        d.setFeatures(QDockWidget.DockWidgetMovable | QDockWidget.DockWidgetFloatable | QDockWidget.DockWidgetClosable)
        self.addDockWidget(area, d)
        self.docks[key] = d
        return d

    def default_layout(self):
        d = self.docks
        for k in PANELS:
            d[k].setFloating(False)
            self.removeDockWidget(d[k])
        for k in PANELS:
            d[k].show()
        self.addDockWidget(Qt.LeftDockWidgetArea, d["media"])
        self.tabifyDockWidget(d["media"], d["effects"])
        self.addDockWidget(Qt.RightDockWidgetArea, d["inspector"])
        for k in ("captions", "ai", "export"):
            self.tabifyDockWidget(d["inspector"], d[k])
        self.addDockWidget(Qt.BottomDockWidgetArea, d["timeline"])
        self.splitDockWidget(d["timeline"], d["mixer"], Qt.Horizontal)
        d["media"].raise_()
        d["inspector"].raise_()
        self.resizeDocks([d["media"], d["inspector"]], [340, 380], Qt.Horizontal)
        self.resizeDocks([d["timeline"]], [380], Qt.Vertical)
        self.resizeDocks([d["timeline"], d["mixer"]], [1200, 380], Qt.Horizontal)

    def _initial_layout(self):
        d = self.docks
        self.tabifyDockWidget(d["media"], d["effects"])
        for k in ("captions", "ai", "export"):
            self.tabifyDockWidget(d["inspector"], d[k])
        self.splitDockWidget(d["timeline"], d["mixer"], Qt.Horizontal)
        d["media"].raise_()
        d["inspector"].raise_()
        self.resizeDocks([d["media"], d["inspector"]], [340, 380], Qt.Horizontal)
        self.resizeDocks([d["timeline"]], [380], Qt.Vertical)
        self.resizeDocks([d["timeline"], d["mixer"]], [1200, 380], Qt.Horizontal)

    def show_panel(self, key):
        d = self.docks[key]
        d.show()
        d.raise_()

    # ------------------------------------------------------------------ actions
    def _act(self, key, text, slot, shortcut=None, tip=None, checkable=False):
        a = QAction(text, self)
        if shortcut:
            a.setShortcut(QKeySequence(shortcut))
            a.setShortcutContext(Qt.WindowShortcut)
        if tip:
            a.setStatusTip(tip)
            a.setToolTip(tip)
        a.setCheckable(checkable)
        a.triggered.connect(slot)
        self.addAction(a)
        self.actions_map[key] = a
        return a

    def _build_actions(self):
        st = self.state
        A = self._act
        A("new", "New Project…", self.new_project, "Ctrl+N")
        A("open", "Open Project…", self.open_project, "Ctrl+O")
        A("save", "Save", self.save, "Ctrl+S")
        A("save_as", "Save As…", self.save_as, "Ctrl+Shift+S")
        A("save_template", "Save as Template…", self.save_template)
        A("import", "Import Media…", self.media_panel.import_dialog, "Ctrl+I")
        A("import_folder", "Import Folder…", self.media_panel.import_folder_dialog)
        A("export", "Export…", lambda: self.show_panel("export"), "Ctrl+E")
        A("export_frame", "Export Frame as PNG…", self.export_frame, "Ctrl+Shift+E")
        A("recover", "Restore from Autosave/Backup…", self.restore_backup)
        A("relink", "Relink Offline Media…", self.media_panel.relink_folder)
        A("quit", "Exit", self.close, "Ctrl+Q")
        A("undo", "Undo", st.undo.undo, "Ctrl+Z")
        A("redo", "Redo", st.undo.redo, "Ctrl+Y")
        self.actions_map["redo"].setShortcuts([QKeySequence("Ctrl+Y"), QKeySequence("Ctrl+Shift+Z")])
        A("cut", "Cut", self.cut, "Ctrl+X")
        A("copy", "Copy", self.copy, "Ctrl+C")
        A("paste", "Paste at Playhead", self.paste, "Ctrl+V")
        A("duplicate", "Duplicate", self.duplicate, "Ctrl+D")
        A("delete", "Delete", lambda: self.delete(False), "Delete")
        self.actions_map["delete"].setShortcuts([QKeySequence("Delete"), QKeySequence("Backspace")])
        A("ripple_delete", "Ripple Delete", lambda: self.delete(True), "Shift+Delete")
        A("select_all", "Select All Clips", self.select_all, "Ctrl+A")
        A("prefs", "Preferences…", self.preferences, "Ctrl+,")
        A("split", "Split at Playhead", self.split, "Ctrl+K")
        A("speed", "Speed / Duration…", self.speed_dialog, "Ctrl+R")
        A("reverse", "Reverse Clip", self.reverse)
        A("freeze", "Freeze Frame", self.freeze_frame, "Ctrl+Shift+F")
        A("detach_audio", "Unlink Audio/Video", self.detach)
        A("nest", "Nest Selected Clips", self.nest)
        A("enable", "Enable / Disable Clip", self.toggle_enable, "Shift+E")
        A("normalize", "Normalize Audio", self.ai_panel.normalize)
        A("stabilize", "Stabilize", lambda: self.ai_panel.stabilize_clip(st.primary_clip()))
        A("scene_split", "Detect Scenes && Split", self.ai_panel.scene_split)
        A("track_motion", "Add Mask && Track Motion", self.track_motion)
        A("reset_transform", "Reset Transform", self.reset_transform)
        A("multicam", "Create Multicam from Selected Media…", lambda: self.create_multicam(
            [m for m in self.media_panel.selected_media() if m.kind == "video"]))
        A("new_seq", "New Sequence…", self.new_sequence)
        A("seq_settings", "Sequence Settings…", self.sequence_settings)
        A("add_title", "Add Title", self.add_title, "T")
        A("add_marker", "Add Marker", self.add_marker, "M")
        A("add_vtrack", "Add Video Track", lambda: self.timeline.canvas._add_track("video"))
        A("add_atrack", "Add Audio Track", lambda: self.timeline.canvas._add_track("audio"))
        A("close_gap", "Close Gap at Playhead", lambda: self.timeline.canvas._close_gap(st.time))
        A("fit", "Zoom to Fit", self.timeline.canvas.zoom_to_fit, "\\")
        A("zoom_in", "Zoom In", lambda: self.timeline.canvas.set_zoom(self.timeline.canvas.pps * 1.4), "=")
        self.actions_map["zoom_in"].setShortcuts([QKeySequence("="), QKeySequence("+")])
        A("zoom_out", "Zoom Out", lambda: self.timeline.canvas.set_zoom(self.timeline.canvas.pps / 1.4), "-")
        A("play", "Play / Pause", self.player.toggle, "Space")
        A("jkl_l", "Forward / Faster", lambda: self._shuttle(1), "L")
        A("jkl_k", "Stop", self.player.stop, "K")
        A("jkl_j", "Reverse / Faster", lambda: self._shuttle(-1), "J")
        A("prev_frame", "Previous Frame", lambda: st.frame_step(-1), "Left")
        A("next_frame", "Next Frame", lambda: st.frame_step(1), "Right")
        A("back_1s", "Back 1 Second", lambda: st.set_time(st.time - 1), "Shift+Left")
        A("fwd_1s", "Forward 1 Second", lambda: st.set_time(st.time + 1), "Shift+Right")
        A("prev_edit", "Previous Edit", lambda: self.jump_edit(-1), "Up")
        A("next_edit", "Next Edit", lambda: self.jump_edit(1), "Down")
        A("home", "Go to Start", lambda: st.set_time(0), "Home")
        A("end", "Go to End", lambda: st.set_time(st.seq.duration), "End")
        A("mark_in", "Mark In", self.preview.mark_in, "I")
        A("mark_out", "Mark Out", self.preview.mark_out, "O")
        A("clear_inout", "Clear In/Out", self.clear_inout, "Ctrl+Shift+X")
        A("tool_select", "Selection Tool", lambda: self.timeline.set_tool("select"), "V")
        A("tool_razor", "Razor Tool", lambda: self.timeline.set_tool("razor"), "C")
        A("tool_ripple", "Ripple Trim Tool", lambda: self.timeline.set_tool("ripple"), "B")
        A("tool_roll", "Rolling Edit Tool", lambda: self.timeline.set_tool("roll"), "N")
        A("snap", "Toggle Snapping", lambda: self.timeline.snap_btn.toggle(), "S")
        A("fullscreen", "Full-screen Preview", self.toggle_fullscreen, "F11")
        A("toggle_mode", "Toggle Easy/Pro Mode", self.toggle_mode, "Ctrl+Tab")
        A("models", "Model Manager…", lambda: self.open_model_manager())
        A("shortcuts", "Keyboard Shortcuts", lambda: ShortcutsDialog(self).exec(), "F1")
        A("guide", "User Guide", self.open_guide)
        A("hardware", "Hardware && Performance…", self.hardware_info)
        A("about", f"About {APP_NAME}", self.about)
        for i in range(9):
            A(f"angle_{i}", f"Multicam Angle {i + 1}", lambda _=False, i=i: self.multicam_key(i), str(i + 1))

    def _build_menus(self):
        mb = self.menuBar()
        A = self.actions_map

        def menu(title, keys):
            m = mb.addMenu(title)
            for k in keys:
                if k is None:
                    m.addSeparator()
                elif isinstance(k, tuple):
                    sub = m.addMenu(k[0])
                    for kk in k[1]:
                        sub.addAction(A[kk])
                else:
                    m.addAction(A[k])
            return m

        fm = menu("&File", ["new", "open"])
        self.recent_menu = fm.addMenu("Open Recent")
        self.recent_menu.aboutToShow.connect(self._fill_recent)
        for k in ["save", "save_as", "save_template", None, "import", "import_folder", None, "export", "export_frame",
                  None, "relink", "recover", None, "quit"]:
            fm.addSeparator() if k is None else fm.addAction(A[k])
        menu("&Edit", ["undo", "redo", None, "cut", "copy", "paste", "duplicate", None, "delete", "ripple_delete",
                       "select_all", None, "prefs"])
        menu("&Clip", ["split", "speed", "reverse", "freeze", None, "detach_audio", "nest", "enable", None,
                       "normalize", "stabilize", "scene_split", "track_motion", "reset_transform", None, "multicam"])
        sm = menu("&Sequence", ["new_seq", "seq_settings", None, "add_title", "add_marker", "add_vtrack", "add_atrack",
                                "close_gap", None, "mark_in", "mark_out", "clear_inout", None, "fit", "zoom_in", "zoom_out"])
        self.seq_menu = sm.addMenu("Switch Sequence")
        self.seq_menu.aboutToShow.connect(self._fill_seqs)
        cm = mb.addMenu("Ca&ptions")
        cm.addAction("Generate Captions…", lambda: (self.show_panel("captions"), self.captions_panel.tabs.setCurrentIndex(0)))
        cm.addAction("Edit Captions", lambda: (self.show_panel("captions"), self.captions_panel.tabs.setCurrentIndex(1)))
        cm.addAction("Caption Style && Templates", lambda: (self.show_panel("captions"), self.captions_panel.tabs.setCurrentIndex(2)))
        cm.addSeparator()
        cm.addAction("Import SRT/VTT…", self.captions_panel.import_subs)
        cm.addAction("Export SRT…", lambda: self.captions_panel.export("srt"))
        cm.addAction("Export VTT…", lambda: self.captions_panel.export("vtt"))
        am = mb.addMenu("&AI")
        am.addAction(A["models"])
        am.addSeparator()
        ap = self.ai_panel
        for txt, fn in (("Editing Suggestions", lambda: (self.show_panel("ai"), ap.suggest())),
                        ("Remove Silences / Long Pauses", lambda: ap.silence(True)),
                        ("Detect Scenes && Split Clip", ap.scene_split),
                        ("Find Highlights", ap.highlights),
                        ("Auto Reframe for Vertical", ap.reframe),
                        (None, None),
                        ("Noise Reduction", lambda: ap.add_audio_fx("noise_reduction")),
                        ("Voice Enhancement", lambda: ap.add_audio_fx("voice_enhance")),
                        ("Voice Isolation", lambda: ap.add_audio_fx("voice_isolation")),
                        ("Sync Clips by Audio", ap.sync_clips),
                        (None, None),
                        ("AI Background Removal", ap.bg_removal),
                        ("Stabilize Clip", lambda: ap.stabilize_clip(self.state.primary_clip())),
                        ("Track Object → Attach Overlay", ap.track_attach),
                        ("Smart Organize Media", ap.smart_organize)):
            am.addSeparator() if txt is None else am.addAction(txt, fn)
        vm = mb.addMenu("&View")
        self.mode_group = QActionGroup(self)
        self.easy_act = QAction("Easy Mode", self, checkable=True)
        self.pro_act = QAction("Pro Mode", self, checkable=True)
        for a, mode in ((self.easy_act, "easy"), (self.pro_act, "pro")):
            self.mode_group.addAction(a)
            a.triggered.connect(lambda _=False, m=mode: self.state.set_mode(m))
            vm.addAction(a)
        vm.addAction(A["toggle_mode"])
        vm.addSeparator()
        pm = vm.addMenu("Panels")
        for k in PANELS:
            pm.addAction(self.docks[k].toggleViewAction())
        wm = vm.addMenu("Workspaces")
        for name in ("Editing", "Color", "Audio", "Captions"):
            wm.addAction(name, lambda n=name: self.workspace(n))
        wm.addSeparator()
        wm.addAction("Save Current Workspace…", self.save_workspace)
        self.user_ws_menu = wm.addMenu("My Workspaces")
        self.user_ws_menu.aboutToShow.connect(self._fill_ws)
        wm.addAction("Reset to Default", self.default_layout)
        vm.addSeparator()
        vm.addAction(A["fullscreen"])
        hm = mb.addMenu("&Help")
        for k in ("guide", "shortcuts", None, "models", "hardware", None, "about"):
            hm.addSeparator() if k is None else hm.addAction(A[k])

    def _build_toolbar(self):
        tb = QToolBar("Main")
        tb.setObjectName("toolbar_main")
        tb.setMovable(False)
        self.addToolBar(Qt.TopToolBarArea, tb)
        A = self.actions_map
        for k, label in (("new", "🗋 New"), ("open", "📂 Open"), ("save", "💾 Save"), (None, None),
                         ("undo", "↶ Undo"), ("redo", "↷ Redo"), (None, None), ("import", "⤓ Import"),
                         ("split", "✂ Split"), ("add_title", "T Title")):
            if k is None:
                tb.addSeparator()
                continue
            b = QToolButton()
            b.setDefaultAction(A[k])
            b.setText(label)
            b.setToolButtonStyle(Qt.ToolButtonTextOnly)
            tb.addWidget(b)
        cap = QToolButton()
        cap.setText("CC Auto Captions")
        cap.clicked.connect(lambda: (self.show_panel("captions"), self.captions_panel.tabs.setCurrentIndex(0)))
        tb.addWidget(cap)
        ai = QToolButton()
        ai.setText("✨ AI Assistant")
        ai.clicked.connect(lambda: self.show_panel("ai"))
        tb.addWidget(ai)
        spacer = QWidget()
        spacer.setSizePolicy(spacer.sizePolicy().horizontalPolicy().Expanding, spacer.sizePolicy().verticalPolicy())
        tb.addWidget(spacer)
        self.mode_btn_easy = QPushButton("Easy")
        self.mode_btn_pro = QPushButton("Pro")
        for b, m in ((self.mode_btn_easy, "easy"), (self.mode_btn_pro, "pro")):
            b.setCheckable(True)
            b.setFixedWidth(64)
            b.clicked.connect(lambda _=False, mm=m: self.state.set_mode(mm))
            tb.addWidget(b)
        tb.addSeparator()
        ex = QPushButton("🚀 Export")
        ex.setProperty("accent", True)
        ex.clicked.connect(lambda: self.show_panel("export"))
        tb.addWidget(ex)

    def _build_status(self):
        sb = self.statusBar()
        self.task_label = QLabel("")
        self.task_bar = QProgressBar()
        self.task_bar.setRange(0, 1000)
        self.task_bar.setFixedWidth(160)
        self.task_bar.hide()
        self.task_cancel = QToolButton()
        self.task_cancel.setText("✕")
        self.task_cancel.setToolTip("Cancel background task")
        self.task_cancel.clicked.connect(self._cancel_tasks)
        self.task_cancel.hide()
        self.res_label = QLabel("")
        self.res_label.setProperty("dim", True)
        sb.addPermanentWidget(self.task_label)
        sb.addPermanentWidget(self.task_bar)
        sb.addPermanentWidget(self.task_cancel)
        sb.addPermanentWidget(self.res_label)

    # ------------------------------------------------------------------ status/monitor
    def _show_status(self, msg):
        self.statusBar().showMessage(msg, 6000)

    def _tasks(self):
        tasks = self.state.tasks
        visible = [t for t in tasks if not t.name.startswith(("Thumbnail", "Waveform"))]
        if not visible:
            self.task_bar.hide()
            self.task_cancel.hide()
            self.task_label.setText("")
            return
        t = visible[0]
        self.task_label.setText(f"{t.name}" + (f" (+{len(visible) - 1})" if len(visible) > 1 else ""))
        self.task_bar.setValue(int(t.progress * 1000))
        self.task_bar.show()
        self.task_cancel.show()

    def _cancel_tasks(self):
        for t in self.state.tasks:
            t.cancel()

    def _monitor(self):
        vm = psutil.virtual_memory()
        reserve = Settings.get().value("mem_reserve_mb", 3072)
        if vm.available / 1e6 < reserve:
            FRAME_CACHE.clear()          # never let the app exhaust system memory
        proc = psutil.Process().memory_info().rss / 1e9
        txt = f"RAM {vm.percent:.0f}% · app {proc:.1f} GB · cache {FRAME_CACHE.used / 1e6:.0f} MB"
        hw = self.state.hardware
        if hw and hw.has_nvidia:
            gm = getattr(self, "_gpu_mem", None)
            if gm:
                txt += f" · VRAM {gm[0] / 1024:.1f}/{gm[1] / 1024:.0f} GB"
            if not getattr(self, "_gpu_query", False):
                self._gpu_query = True

                def work(task):
                    from ..hardware import gpu_memory_usage
                    return gpu_memory_usage()

                def done(r):
                    self._gpu_mem = r
                    self._gpu_query = False

                self.state.run_task("GPU monitor", work, done, lambda e: setattr(self, "_gpu_query", False))
        self.res_label.setText(txt)

    def _update_title(self):
        st = self.state
        name = os.path.basename(st.project_path) if st.project_path else "Untitled"
        dirty = "•" if st.undo.dirty else ""
        self.setWindowTitle(f"{dirty}{name} — {st.seq.name} — {APP_NAME} {__version__}")
        A = self.actions_map
        if A:
            A["undo"].setEnabled(st.undo.can_undo())
            A["redo"].setEnabled(st.undo.can_redo())
            A["undo"].setText(f"Undo {st.undo.undo_label()}".strip())
            A["redo"].setText(f"Redo {st.undo.redo_label()}".strip())

    def _on_replaced(self):
        self.timeline.canvas.peaks.clear()
        self.timeline.canvas.thumbs.clear()
        self.captions_panel._load_style()
        self.export_panel._match_seq()
        self._apply_mode(self.state.mode)
        self.player.request_frame()

    # ------------------------------------------------------------------ modes & workspaces
    def toggle_mode(self):
        self.state.set_mode("pro" if self.state.mode == "easy" else "easy")

    def _apply_mode(self, mode):
        easy = mode == "easy"
        self.easy_act.setChecked(easy)
        self.pro_act.setChecked(not easy)
        self.mode_btn_easy.setChecked(easy)
        self.mode_btn_pro.setChecked(not easy)
        self.docks["mixer"].setVisible(not easy)
        for k in ("speed", "nest", "detach_audio", "track_motion", "stabilize", "multicam"):
            self.actions_map[k].setVisible(not easy)
        self.statusBar().showMessage("Easy Mode: simple tools, one-click looks & presets" if easy
                                     else "Pro Mode: keyframes, color grading, audio mixing, advanced export", 5000)

    def workspace(self, name):
        self.default_layout()
        d = self.docks
        if name == "Color":
            self.show_panel("inspector")
            d["mixer"].hide()
            self.state.set_mode("pro")
            self.resizeDocks([d["inspector"]], [520], Qt.Horizontal)
        elif name == "Audio":
            self.state.set_mode("pro")
            d["mixer"].show()
            self.resizeDocks([d["timeline"], d["mixer"]], [700, 900], Qt.Horizontal)
        elif name == "Captions":
            self.show_panel("captions")
            self.resizeDocks([d["captions"]], [560], Qt.Horizontal)

    def save_workspace(self):
        name, ok = QInputDialog.getText(self, "Save workspace", "Workspace name:")
        if ok and name:
            Settings.get().set_value(f"ws:{name}", bytes(self.saveState().toBase64()).decode())
            names = Settings.get().value("workspaces", [])
            if name not in names:
                names.append(name)
            Settings.get().set_value("workspaces", names)

    def _fill_ws(self):
        self.user_ws_menu.clear()
        for n in Settings.get().value("workspaces", []):
            self.user_ws_menu.addAction(n, lambda n=n: self.restoreState(QByteArray.fromBase64(
                Settings.get().value(f"ws:{n}", "").encode())))

    def _restore_geometry(self):
        s = Settings.get()
        g = s.value("geometry")
        if g:
            self.restoreGeometry(QByteArray.fromBase64(g.encode()))
        w = s.value("window_state")
        if w:
            self.restoreState(QByteArray.fromBase64(w.encode()))

    # ------------------------------------------------------------------ project
    def _confirm_discard(self):
        if not self.state.undo.dirty:
            return True
        r = QMessageBox.question(self, "Unsaved changes", "Save changes to the current project?",
                                 QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel)
        if r == QMessageBox.Save:
            return self.save()
        return r == QMessageBox.Discard

    def new_project(self):
        if not self._confirm_discard():
            return
        dlg = NewProjectDialog(self)
        if dlg.exec():
            self.player.stop()
            self.state.set_project(dlg.result_project(), None)

    def open_project(self, path=None):
        if not self._confirm_discard():
            return
        if not path:
            path, _ = QFileDialog.getOpenFileName(self, "Open project", Settings.get().value("project_dir", ""),
                                                  "ProEdit project (*.pep)")
        if not path:
            return
        try:
            p = project_io.load_project(path)
        except Exception as e:
            QMessageBox.critical(self, "Open project", f"Could not open project:\n{e}")
            return
        self.player.stop()
        self.state.set_project(p, path)
        Settings.get().add_recent(path)
        Settings.get().set_value("project_dir", os.path.dirname(path))
        missing = [m for m in p.media if m.missing]
        if missing:
            r = QMessageBox.question(self, "Offline media", f"{len(missing)} media file(s) could not be found. "
                                     "Search a folder to relink them now?")
            if r == QMessageBox.Yes:
                self.media_panel.relink_folder()

    def _fill_recent(self):
        self.recent_menu.clear()
        for p in Settings.get().recent():
            a = self.recent_menu.addAction(p, lambda p=p: self.open_project(p))
            a.setEnabled(os.path.exists(p))

    def save(self):
        if not self.state.project_path:
            return self.save_as()
        try:
            project_io.save_project(self.state.project, self.state.project_path)
        except Exception as e:
            QMessageBox.critical(self, "Save", f"Could not save:\n{e}")
            return False
        self.state.undo.dirty = False
        Settings.get().add_recent(self.state.project_path)
        self._update_title()
        self.state.status.emit(f"Saved {self.state.project_path}")
        return True

    def save_as(self):
        start = os.path.join(Settings.get().value("project_dir", os.path.expanduser("~")), f"{self.state.project.name}.pep")
        path, _ = QFileDialog.getSaveFileName(self, "Save project", start, "ProEdit project (*.pep)")
        if not path:
            return False
        if not path.lower().endswith(".pep"):
            path += ".pep"
        self.state.project_path = path
        self.state.project.name = os.path.splitext(os.path.basename(path))[0]
        Settings.get().set_value("project_dir", os.path.dirname(path))
        return self.save()

    def save_template(self):
        name, ok = QInputDialog.getText(self, "Save as template", "Template name:")
        if ok and name:
            project_io.save_as_template(self.state.project, name)
            self.state.status.emit(f"Template '{name}' saved")

    def autosave(self):
        st = self.state
        if not st.undo.dirty:
            return
        try:
            project_io.write_autosave(st.project, st.project_path, Settings.get().value("autosave_keep", 5))
            st.status.emit(f"Autosaved {time.strftime('%H:%M:%S')}")
        except Exception as e:
            st.status.emit(f"Autosave failed: {e}")

    def check_recovery(self):
        info = project_io.pending_recovery()
        if not info:
            return
        r = QMessageBox.question(self, "Recover project",
                                 "ProEdit Studio did not close normally last time.\n"
                                 f"Recover the autosaved project?\n\n{info.get('project_path') or 'Untitled project'}")
        if r == QMessageBox.Yes:
            try:
                p = project_io.load_project(info["autosave"])
                self.state.set_project(p, info.get("project_path") or None)
                self.state.undo.dirty = True
                self._update_title()
            except Exception as e:
                QMessageBox.warning(self, "Recovery", f"Recovery failed: {e}")
        project_io.clear_recovery()

    def restore_backup(self):
        backups = project_io.list_backups()
        if not backups:
            QMessageBox.information(self, "Backups", "No autosave backups yet.")
            return
        items = [f"{time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(p.stat().st_mtime))}  —  {p.name}" for p in backups]
        it, ok = QInputDialog.getItem(self, "Restore backup", "Choose a backup:", items, 0, False)
        if ok and self._confirm_discard():
            p = backups[items.index(it)]
            self.state.set_project(project_io.load_project(p), None)
            self.state.undo.dirty = True

    def closeEvent(self, e):
        if not self._confirm_discard():
            e.ignore()
            return
        if any(not j.done for j in self.export_panel.jobs):
            if QMessageBox.question(self, "Export running", "An export is running. Cancel it and quit?") != QMessageBox.Yes:
                e.ignore()
                return
            self.export_panel.cancel()
        s = Settings.get()
        s.set_value("geometry", bytes(self.saveGeometry().toBase64()).decode())
        s.set_value("window_state", bytes(self.saveState().toBase64()).decode())
        self.player.shutdown()
        project_io.clear_recovery()     # clean exit -> no recovery prompt next time
        e.accept()

    # ------------------------------------------------------------------ editing commands
    def _require_clips(self):
        clips = self.state.selected_clips()
        if not clips:
            self.state.status.emit("Select a clip first")
        return clips

    def split(self):
        st = self.state
        t = edit_ops.snap_time(st.seq, st.time)
        sel = st.selected_clips()
        ids = None
        if sel:
            ids = {c.id for c in sel if c.start < t < c.end}
            ids |= {x.id for c in sel for x in st.seq.linked_clips(c)}
            if not any(c.start < t < c.end for c in sel):
                ids = None
        with st.edit("Split"):
            n = edit_ops.split_at(st.seq, t, ids)
        st.status.emit(f"Split {n} clip(s)" if n else "Nothing under the playhead to split")

    def delete(self, ripple):
        st = self.state
        if not st.selection:
            if ripple:
                with st.edit("Close gap"):
                    edit_ops.close_gap_at(st.seq, st.time)
            return
        with st.edit("Ripple delete" if ripple else "Delete"):
            edit_ops.delete_clips(st.seq, set(st.selection), ripple)
        st.select([])

    def select_all(self):
        self.state.select([c.id for t in self.state.seq.all_tracks() for c in t.clips])

    def copy(self):
        st = self.state
        out = []
        for kind, lst in (("video", st.seq.video_tracks), ("audio", st.seq.audio_tracks)):
            for i, t in enumerate(lst):
                for c in t.clips:
                    if c.id in st.selection:
                        out.append((kind, i, c.to_dict()))
        st.clipboard = out
        st.status.emit(f"Copied {len(out)} clip(s)")

    def cut(self):
        self.copy()
        self.delete(False)

    def paste(self, at=None):
        st = self.state
        if not st.clipboard:
            return
        t0 = min(d["start"] for _, _, d in st.clipboard)
        at = st.time if at is None else at
        links = {}
        new_ids = []
        with st.edit("Paste"):
            for kind, i, d in st.clipboard:
                c = Clip.from_dict(copy.deepcopy(d))
                c.id = new_id()
                if c.link_id:
                    c.link_id = links.setdefault(c.link_id, new_id())
                c.start = at + (c.start - t0)
                lst = st.seq.video_tracks if kind == "video" else st.seq.audio_tracks
                while i >= len(lst):
                    edit_ops.add_track(st.seq, kind)
                edit_ops.clear_range(lst[i], c.start, c.end)
                lst[i].clips.append(c)
                lst[i].sort()
                new_ids.append(c.id)
        st.select(new_ids)

    def duplicate(self):
        st = self.state
        clips = self._require_clips()
        if not clips:
            return
        self.copy()
        self.paste(max(c.end for c in clips))

    def speed_dialog(self):
        c = self.state.primary_clip()
        if c is None:
            return
        v, ok = QInputDialog.getDouble(self, "Speed / Duration", "Speed (%):", c.speed * 100, 5, 1600, 1)
        if ok:
            with self.state.edit("Change speed"):
                edit_ops.set_speed(self.state.seq, c, v / 100)

    def reverse(self):
        c = self.state.primary_clip()
        if c:
            with self.state.edit("Reverse"):
                edit_ops.set_reverse(self.state.seq, c, not c.reverse)

    def detach(self):
        c = self.state.primary_clip()
        if c:
            with self.state.edit("Unlink"):
                edit_ops.detach_audio(self.state.seq, c)
            self.state.select([c.id])

    def nest(self):
        st = self.state
        if not st.selection:
            return
        with st.edit("Nest"):
            m = edit_ops.nest_clips(st.project, st.seq, set(st.selection))
        if m:
            st.select([])
            st.changed(media=True)

    def toggle_enable(self):
        clips = self._require_clips()
        if clips:
            with self.state.edit("Enable/disable"):
                for c in clips:
                    c.enabled = not c.enabled

    def reset_transform(self):
        clips = self._require_clips()
        with self.state.edit("Reset transform"):
            for c in clips:
                edit_ops.reset_transform(c)

    def track_motion(self):
        st = self.state
        c = st.primary_clip()
        if c is None:
            return
        from ..render.effects import create_effect
        with st.edit("Add mask"):
            eff = create_effect("mask", {"w": 30.0, "h": 40.0, "feather": 15.0})
            c.effects.append(eff)
        self.show_panel("inspector")
        QMessageBox.information(self, "Motion tracking", "A Shape Mask was added. Position it over the object "
                                "(Center X/Y, Width/Height in Properties), put the playhead on the first frame and "
                                "click 'Track mask (motion tracking)'.")

    def freeze_frame(self):
        st = self.state
        c = st.primary_clip()
        if c is None:
            return
        m = st.project.media_by_id(c.media_id) if c.media_id else None
        if m is None or m.kind != "video" or not (c.start <= st.time < c.end):
            st.status.emit("Put the playhead over a selected video clip")
            return
        from ..media.decoder import VideoDecoder
        from .player import array_to_qimage
        d = VideoDecoder(m.path)
        arr = d.get(c.source_time(st.time, m.duration), m.width, m.height)
        d.close()
        path = str(cache_dir() / f"freeze_{new_id()}.png")
        array_to_qimage(arr).save(path)
        tr, _ = st.seq.find_clip(c.id)
        with st.edit("Freeze frame"):
            fc = edit_ops.freeze_frame_clip(st.project, st.seq, tr, c, edit_ops.snap_time(st.seq, st.time), path, 2.0)
        st.select([fc.id])

    def add_title(self):
        st = self.state
        with st.edit("Add title"):
            c = edit_ops.add_title(st.seq, st.time)
        st.select([c.id])
        self.show_panel("inspector")

    def add_marker(self):
        st = self.state
        with st.edit("Add marker"):
            st.seq.markers.append({"t": st.time, "name": f"Marker {len(st.seq.markers) + 1}", "color": theme.YELLOW})

    def clear_inout(self):
        self.state.in_point = self.state.out_point = None
        self.state.project_changed.emit()

    def jump_edit(self, d):
        st = self.state
        pts = sorted({0.0, st.seq.duration} | {x for t in st.seq.all_tracks() for c in t.clips for x in (c.start, c.end)})
        if d > 0:
            nxt = [p for p in pts if p > st.time + 1e-4]
            if nxt:
                st.set_time(nxt[0])
        else:
            prv = [p for p in pts if p < st.time - 1e-4]
            if prv:
                st.set_time(prv[-1])

    def jump_to_local(self, lt):
        c = self.state.primary_clip()
        if c:
            self.state.set_time(c.start + lt)

    def _shuttle(self, direction):
        p = self.player
        if p.playing and (p.rate > 0) == (direction > 0):
            rate = min(8.0, abs(p.rate) * 2) * direction
        else:
            rate = 1.0 * direction
        p.play(rate)

    def multicam_key(self, i):
        st = self.state
        c = st.primary_clip()
        if c is None:
            for t in st.seq.video_tracks:
                x = t.clip_at(st.time)
                m = st.project.media_by_id(x.media_id) if x and x.media_id else None
                if m and m.kind == "multicam":
                    c = x
        m = st.project.media_by_id(c.media_id) if c and c.media_id else None
        if m is None or m.kind != "multicam" or i >= len(m.angles):
            return
        with st.edit(f"Angle {i + 1}"):
            nc = edit_ops.multicam_switch(st.seq, c, st.time, i)
        st.select([nc.id])

    def create_multicam(self, vids):
        if len(vids) < 2:
            QMessageBox.information(self, "Multicam", "Select at least two video clips in the Media Library.")
            return
        dlg = MulticamDialog(vids, self)
        if not dlg.exec():
            return
        by_audio = dlg.sync.currentIndex() == 0
        st = self.state

        def work(task):
            from ..ai.analysis import audio_offset
            offs = [0.0]
            for i, m in enumerate(vids[1:]):
                offs.append(audio_offset(vids[0].path, m.path) if by_audio and m.has_audio and vids[0].has_audio else 0.0)
                task.set_progress((i + 1) / (len(vids) - 1))
            return offs

        def done(offs):
            with st.edit("Create multicam"):
                mc = edit_ops.create_multicam(st.project, [st.project.media_by_id(m.id) for m in vids], offs)
                cl = edit_ops.append_media(st.project, st.seq, mc)
            st.select([c.id for c in cl])
            QMessageBox.information(self, "Multicam", "Multicam clip added to the timeline.\n"
                                    "During playback press 1-9 (or right-click ▸ Switch camera angle) to cut between cameras.")

        st.run_task("Syncing multicam angles", work, done)

    def new_sequence(self):
        st = self.state
        dlg = SequenceSettingsDialog(Sequence(name=f"Sequence {len(st.project.sequences) + 1}",
                                              width=st.seq.width, height=st.seq.height, fps=st.seq.fps), self)
        if dlg.exec():
            with st.edit("New sequence"):
                s = Sequence.create(dlg.name.text(), dlg.w.value(), dlg.h.value(), dlg.fps.value())
                st.project.sequences.append(s)
                st.project.media.append(MediaItem(name=s.name, kind="sequence", sequence_id=s.id, width=s.width,
                                                  height=s.height, fps=s.fps, has_video=True, has_audio=True,
                                                  duration=1.0, bin="Sequences"))
                st.project.active_sequence = s.id
            st.select([])
            st.project_replaced.emit()

    def sequence_settings(self):
        st = self.state
        dlg = SequenceSettingsDialog(st.seq, self)
        if dlg.exec():
            with st.edit("Sequence settings"):
                s = st.seq
                s.name = dlg.name.text()
                s.width, s.height = dlg.w.value() // 2 * 2, dlg.h.value() // 2 * 2
                s.fps = dlg.fps.value()
                s.bg_color = dlg.bg.text() or "#000000"
            st.project_replaced.emit()

    def _fill_seqs(self):
        self.seq_menu.clear()
        st = self.state
        for s in st.project.sequences:
            a = self.seq_menu.addAction(f"{s.name} ({s.width}×{s.height})", lambda s=s: self._switch_seq(s.id))
            a.setCheckable(True)
            a.setChecked(s.id == st.seq.id)

    def _switch_seq(self, sid):
        self.player.stop()
        self.state.project.active_sequence = sid
        self.state.select([])
        self.state.changed()
        self.state.project_replaced.emit()

    def export_frame(self):
        st = self.state
        path, _ = QFileDialog.getSaveFileName(self, "Export frame", "frame.png", "PNG (*.png);;JPEG (*.jpg)")
        if not path:
            return
        from ..render.compositor import Compositor
        from .player import array_to_qimage
        comp = Compositor(st.project, use_proxies=False)
        arr = comp.render(st.seq, st.time, st.seq.width, st.seq.height)
        comp.close()
        array_to_qimage(arr).save(path)
        st.status.emit(f"Saved {path}")

    def toggle_fullscreen(self):
        if self.fullscreen and self.fullscreen.isVisible():
            self.fullscreen.close()
            return
        self.fullscreen = FullscreenPreview(self.state, self.player)
        self.fullscreen.showFullScreen()

    # ------------------------------------------------------------------ dialogs
    def open_model_manager(self, select=None):
        ModelManagerDialog(self.state, self, select).exec()
        self.captions_panel.refresh_models()
        self.inspector.rebuild(force=True)

    def preferences(self):
        dlg = PreferencesDialog(self.state, self)
        if dlg.exec():
            dlg.save()
            from ..media import decoder
            s = Settings.get()
            FRAME_CACHE.set_budget(s.value("frame_cache_mb", 512))
            decoder.HW_DECODE["enabled"] = s.value("hw_decode", False)
            self.autosave_timer.start(s.value("autosave_min", 2) * 60_000)

    def hardware_info(self):
        HardwareDialog(self.state.hardware, self).exec()

    def open_guide(self):
        p = resource_path("USER_GUIDE.md")
        if not p.exists():
            p = resource_path("docs/USER_GUIDE.md")
        if not p.exists():
            ShortcutsDialog(self).exec()
            return
        from PySide6.QtWidgets import QDialog, QTextBrowser, QVBoxLayout
        d = QDialog(self)
        d.setWindowTitle(f"{APP_NAME} – User Guide")
        d.resize(900, 760)
        tb = QTextBrowser(d)
        tb.setOpenExternalLinks(True)
        tb.setMarkdown(p.read_text(encoding="utf-8"))
        tb.document().setDefaultStyleSheet("")
        QVBoxLayout(d).addWidget(tb)
        d.show()
        self._guide_dialog = d

    def about(self):
        QMessageBox.about(self, APP_NAME, f"<h2>{APP_NAME} {__version__}</h2>"
                          "<p>Professional video editing with local AI captions.</p>"
                          "<p>Built with PySide6 (Qt), FFmpeg, PyAV, OpenCV, NumPy/SciPy, "
                          "faster-whisper (CTranslate2) and ONNX Runtime.</p>"
                          "<p>FFmpeg is licensed under the GPL/LGPL. See LICENSES.txt.</p>")
