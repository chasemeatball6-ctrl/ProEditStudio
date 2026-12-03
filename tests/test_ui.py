"""UI smoke test: drives the real main window through the major features.

Run:  QT_QPA_PLATFORM=offscreen python -m pytest tests/test_ui.py -q -s
"""
import os
import sys
import time
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
MEDIA = ROOT / "tests" / "media"
SHOTS = Path(os.environ.get("PROEDIT_SHOTS", ROOT / "build" / "screenshots"))

from PySide6.QtCore import QThreadPool, QTimer  # noqa: E402
from PySide6.QtWidgets import QApplication, QMessageBox  # noqa: E402

app = QApplication.instance() or QApplication([])


def pump(sec=0.3):
    end = time.time() + sec
    while time.time() < end:
        app.processEvents()
        time.sleep(0.01)


def wait_tasks(state, timeout=60):
    end = time.time() + timeout
    while time.time() < end:
        app.processEvents()
        if not [t for t in state.tasks if not t.name.startswith(("Thumbnail", "Waveform", "GPU"))]:
            break
        time.sleep(0.02)
    pump(0.3)


@pytest.fixture(scope="module")
def win():
    # never block on modal message boxes during the test
    QMessageBox.question = staticmethod(lambda *a, **k: QMessageBox.Yes)
    QMessageBox.information = staticmethod(lambda *a, **k: QMessageBox.Ok)
    QMessageBox.warning = staticmethod(lambda *a, **k: QMessageBox.Ok)
    QMessageBox.critical = staticmethod(lambda *a, **k: (_ for _ in ()).throw(AssertionError(a[2] if len(a) > 2 else a)))
    from proedit import hardware
    from proedit.ui import theme
    from proedit.ui.main_window import MainWindow
    app.setStyle("Fusion")
    app.setStyleSheet(theme.QSS)
    hw = hardware.detect()
    w = MainWindow(hw)
    w.resize(1600, 950)
    w.show()
    pump(0.5)
    yield w
    w.state.undo.dirty = False
    w.close()


def shot(w, name):
    SHOTS.mkdir(parents=True, exist_ok=True)
    pump(0.4)
    w.grab().save(str(SHOTS / f"{name}.png"))


def test_import_and_edit(win):
    st = win.state
    shot(win, "00_empty")
    win.media_panel.import_paths([str(MEDIA / f) for f in ("clip1080.mp4", "green.mp4", "music.wav", "still.png")])
    wait_tasks(st)
    assert len(st.project.media) == 4
    # double-click equivalent: append to timeline
    v = st.project.media[0]
    win.media_panel._append([v])
    assert len(st.seq.video_tracks[0].clips) == 1 and len(st.seq.audio_tracks[0].clips) == 1
    st.set_time(3.0)
    win.actions_map["split"].trigger()
    assert len(st.seq.video_tracks[0].clips) == 2
    win.actions_map["undo"].trigger()
    assert len(st.seq.video_tracks[0].clips) == 1
    win.actions_map["redo"].trigger()
    assert len(st.seq.video_tracks[0].clips) == 2
    # select second clip, add effects and transition
    c2 = st.seq.video_tracks[0].clips[1]
    st.select([c.id for c in st.seq.linked_clips(c2)])
    win.effects_panel.apply({"kind": "look", "id": "Cinematic"})
    win.effects_panel.apply({"kind": "transition", "id": "cross_dissolve"})
    win.effects_panel.apply({"kind": "audio", "id": "voice_enhance"})
    assert c2.effects and c2.transition_in
    pump(0.5)
    shot(win, "01_edit")
    # music on A2
    from proedit.core import edit_ops
    with st.edit("music"):
        edit_ops.add_media_to_timeline(st.project, st.seq, st.project.media[2], 0.0, atrack=1)
    # title
    win.actions_map["add_title"].trigger()
    assert st.primary_clip().text
    win.state.set_mode("pro")
    pump(0.3)
    shot(win, "02_pro_title")
    # speed, reverse, freeze
    st.select([st.seq.video_tracks[0].clips[0].id])
    st.set_time(1.0)
    win.actions_map["freeze"].trigger()
    assert any(m.name.startswith("Freeze") for m in st.project.media)
    win.actions_map["reverse"].trigger()
    win.actions_map["copy"].trigger()
    st.set_time(st.seq.duration)
    win.actions_map["paste"].trigger()
    win.actions_map["ripple_delete"].trigger()
    win.actions_map["add_marker"].trigger()
    win.actions_map["nest"].trigger() if False else None
    pump(0.3)


def test_timeline_tools(win):
    st = win.state
    tl = win.timeline.canvas
    tl.zoom_to_fit()
    for tool in ("razor", "ripple", "roll", "select"):
        win.timeline.set_tool(tool)
    # razor click in the middle of the first clip
    from PySide6.QtCore import QPointF, Qt
    from PySide6.QtGui import QMouseEvent
    from PySide6.QtCore import QEvent
    win.timeline.set_tool("razor")
    rows = tl.rows()
    vrow = [r for r in rows if r[0] == "video" and r[1] is st.seq.video_tracks[0]][0]
    c = vrow[1].clips[0]
    x = tl.t2x(c.start + c.duration / 2)
    y = vrow[2] + vrow[3] / 2
    n0 = len(vrow[1].clips)
    ev = QMouseEvent(QEvent.MouseButtonPress, QPointF(x, y), tl.mapToGlobal(QPointF(x, y)), Qt.LeftButton, Qt.LeftButton, Qt.NoModifier)
    tl.mousePressEvent(ev)
    assert len(vrow[1].clips) == n0 + 1
    win.timeline.set_tool("select")
    # drag-trim the end of a clip
    c = vrow[1].clips[-1]
    x = tl.t2x(c.end) - 2
    for typ, xx in ((QEvent.MouseButtonPress, x), (QEvent.MouseMove, x - 30), (QEvent.MouseButtonRelease, x - 30)):
        ev = QMouseEvent(typ, QPointF(xx, y), tl.mapToGlobal(QPointF(xx, y)), Qt.LeftButton,
                         Qt.LeftButton if typ != QEvent.MouseButtonRelease else Qt.NoButton, Qt.NoModifier)
        {QEvent.MouseButtonPress: tl.mousePressEvent, QEvent.MouseMove: tl.mouseMoveEvent,
         QEvent.MouseButtonRelease: tl.mouseReleaseEvent}[typ](ev)
    pump(0.3)
    shot(win, "03_timeline_tools")


def test_playback(win):
    st = win.state
    st.set_time(0)
    win.player.play()
    pump(1.5)
    t = st.time
    win.player.stop()
    assert t > 0.5, t
    pump(0.3)


def test_panels(win):
    st = win.state
    for k in ("captions", "ai", "export", "effects", "media", "inspector"):
        win.show_panel(k)
        pump(0.2)
        shot(win, f"10_panel_{k}")
    # captions: add & style
    win.captions_panel.add_caption()
    win.captions_panel._apply_preset("Bold Pop")
    assert st.seq.captions["segments"]
    # AI: silence markers, smart organize, suggestions
    win.ai_panel.silence(remove=False)
    wait_tasks(st)
    win.ai_panel.smart_organize()
    win.ai_panel.suggest()
    wait_tasks(st)
    assert win.ai_panel.sugg.count() > 0
    # stabilize
    vc = [c for c in st.seq.video_tracks[0].clips if c.media_id and st.project.media_by_id(c.media_id).kind == "video"][0]
    win.ai_panel.stabilize_clip(vc)
    wait_tasks(st, 120)
    win.state.set_mode("easy")
    pump(0.3)
    shot(win, "11_easy_mode")
    win.state.set_mode("pro")


def test_export_and_save(win, tmp_path):
    st = win.state
    ep = win.export_panel
    ep.preset.setCurrentText("720p (small file)")
    ep.path.setText(str(tmp_path / "out.mp4"))
    ep.hw.setChecked(False)
    ep.speed.setCurrentText("Fastest")
    ep.start()
    j = ep.jobs[-1]
    end = time.time() + 300
    while not j.done and time.time() < end:
        pump(0.2)
    pump(0.5)
    assert j.status == "Finished", j.error
    assert os.path.getsize(tmp_path / "out.mp4") > 10000
    shot(win, "20_export_done")
    st.project_path = str(tmp_path / "proj.pep")
    assert win.save()
    from proedit.core import project_io
    p = project_io.load_project(tmp_path / "proj.pep")
    assert len(p.media) == len(st.project.media)
    win.autosave()


def test_captions_pipeline_with_stub_model(win, monkeypatch):
    """Exercises the full caption flow (audio mix -> 16 kHz -> Whisper API -> speakers -> timeline).
    The Whisper network weights cannot be downloaded in CI, so a stub model with the
    faster-whisper interface stands in for WhisperModel."""
    from types import SimpleNamespace
    from proedit.ai import model_manager, transcribe
    st = win.state
    d = model_manager.model_path("whisper-tiny")
    d.mkdir(parents=True, exist_ok=True)
    for f in ("model.bin", "config.json", ".complete"):
        (d / f).write_text("stub")
    seen = {}

    class StubModel:
        def transcribe(self, audio, **kw):
            seen["n"] = len(audio)
            seen["kw"] = kw
            W = SimpleNamespace
            segs = [W(start=0.2, end=1.6, text=" hello and welcome",
                      words=[W(start=0.2, end=0.6, word=" hello"), W(start=0.6, end=0.9, word=" and"),
                             W(start=0.9, end=1.6, word=" welcome")]),
                    W(start=6.0, end=7.5, text=" we continue",
                      words=[W(start=6.0, end=6.6, word=" we"), W(start=6.6, end=7.5, word=" continue")])]
            return iter(segs), SimpleNamespace(language="en", language_probability=0.97)

    monkeypatch.setattr(transcribe, "_load", lambda key, device: StubModel())
    # new sequence with the speech file
    win.media_panel.import_paths([str(MEDIA / "speech.wav")])
    wait_tasks(st)
    sp = next(m for m in st.project.media if m.name == "speech.wav")
    from proedit.core.model import Sequence
    with st.edit("seq"):
        s = Sequence.create("Speech")
        st.project.sequences.append(s)
        st.project.active_sequence = s.id
        from proedit.core import edit_ops
        edit_ops.add_media_to_timeline(st.project, s, sp, 1.0)
    st.project_replaced.emit()
    cp = win.captions_panel
    cp.refresh_models()
    cp.model.setCurrentIndex(cp.model.findData("whisper-tiny"))
    cp.speakers.setCurrentText("Auto")
    cp.preset_quick.setCurrentText("Karaoke")
    cp.generate()
    wait_tasks(st)
    segs = st.seq.captions["segments"]
    assert len(segs) == 2
    assert abs(seen["n"] - st.seq.duration * 16000) < 16000       # 16 kHz mono of the whole timeline
    assert seen["kw"]["word_timestamps"] is True
    assert segs[0]["text"] == "Hello and welcome." and segs[0]["speaker"].startswith("Speaker")
    assert st.seq.captions["style"]["preset"] == "Karaoke"
    st.set_time(0.5)
    pump(0.5)
    shot(win, "30_captions")
    # silence removal on real speech audio (espeak) with automatic threshold
    before = st.seq.duration
    win.ai_panel.silence(remove=True)
    wait_tasks(st)
    assert st.seq.duration < before - 1.5, (before, st.seq.duration)


def test_caption_drag_templates_and_easing(win):
    from PySide6.QtCore import QPointF, QEvent, Qt
    from PySide6.QtGui import QMouseEvent
    st = win.state
    tl = win.timeline.canvas
    st.seq.captions["segments"] = [
        {"start": 1.0, "end": 2.0, "text": "one two", "speaker": "",
         "words": [{"start": 1.0, "end": 1.5, "word": "one"}, {"start": 1.5, "end": 2.0, "word": "two"}]},
        {"start": 4.0, "end": 5.0, "text": "three", "speaker": "", "words": []}]
    st.changed()
    tl.zoom_to_fit()
    pump(0.2)
    row = [r for r in tl.rows() if r[0] == "captions"][0]
    y = row[2] + row[3] / 2

    def drag(x0, x1):
        for typ, xx in ((QEvent.MouseButtonPress, x0), (QEvent.MouseMove, x1), (QEvent.MouseButtonRelease, x1)):
            ev = QMouseEvent(typ, QPointF(xx, y), tl.mapToGlobal(QPointF(xx, y)), Qt.LeftButton,
                             Qt.LeftButton if typ != QEvent.MouseButtonRelease else Qt.NoButton, Qt.NoModifier)
            {QEvent.MouseButtonPress: tl.mousePressEvent, QEvent.MouseMove: tl.mouseMoveEvent,
             QEvent.MouseButtonRelease: tl.mouseReleaseEvent}[typ](ev)

    segs = st.seq.captions["segments"]
    # drag the end edge of caption 0 far right: clamped at the next caption's start
    drag(tl.t2x(2.0), tl.t2x(6.0))
    assert abs(segs[0]["end"] - 4.0) < 1e-6 and abs(segs[0]["start"] - 1.0) < 1e-6
    assert abs(segs[0]["words"][-1]["end"] - 4.0) < 1e-6          # words rescaled with the block
    # move caption 1 by its body
    mid = tl.t2x(4.5)
    drag(mid, mid + (tl.t2x(1.0) - tl.t2x(0.0)))
    assert abs(segs[1]["start"] - 5.0) < 0.05
    win.actions_map["undo"].trigger()
    assert abs(st.seq.captions["segments"][1]["start"] - 4.0) < 1e-6
    # user caption template round trip
    from PySide6.QtWidgets import QInputDialog
    import proedit.ui.captions_panel  # noqa
    cp = win.captions_panel
    st.seq.captions["style"]["color"] = "#ff00ff"
    orig = QInputDialog.getText
    QInputDialog.getText = staticmethod(lambda *a, **k: ("My Pink", True))
    try:
        cp.save_style_template()
    finally:
        QInputDialog.getText = orig
    assert cp.preset.findText("My Pink") >= 0 and cp.preset_quick.findText("My Pink") >= 0
    cp._apply_preset("Clean")
    cp._apply_preset("My Pink")
    assert st.seq.captions["style"]["color"] == "#ff00ff"
    cp.delete_style_template()
    assert cp.preset.findText("My Pink") < 0
    # keyframe easing is kept when a keyframe's value is edited
    from proedit.core.model import make_param, set_keyframe, param_value
    p = make_param(0.0)
    set_keyframe(p, 0.0, 0.0)
    set_keyframe(p, 1.0, 100.0)
    from proedit.ui.widgets import ParamRow
    pr = ParamRow("Test", {"x": p}, "x", 0, 100, local_time=lambda: 0.0)
    pr._set_ease(p["k"][0], "ease_in")
    pr._apply(10.0)                       # edit the value at the same keyframe
    assert p["k"][0][1] == 10.0 and p["k"][0][2] == "ease_in"
    assert param_value(p, 0.5) < 10 + 90 * 0.5     # ease-in is slower than linear at the midpoint
    # hardware re-detect from the dialog
    from proedit.ui.dialogs import HardwareDialog
    d = HardwareDialog(st.hardware, win)
    d._redetect()
    assert "Saved" in d.txt.toPlainText()
    d.close()


def test_paint_never_starts_tasks_synchronously(win, monkeypatch):
    """Regression: starting a task inside the timeline's paintEvent emitted status/tasks signals whose
    slots repainted the status bar mid-paint, destroying the active QPainter (intermittent segfault)."""
    st = win.state
    tl = win.timeline.canvas
    calls = []
    orig = st.run_task
    monkeypatch.setattr(st, "run_task", lambda *a, **k: (calls.append(tl._in_paint), orig(*a, **k))[1])
    tl.peaks.clear()
    tl.thumbs.clear()
    tl._in_paint = False
    orig_paint = type(tl).paintEvent

    def paint(self, e):
        self._in_paint = True
        try:
            orig_paint(self, e)
        finally:
            self._in_paint = False
    monkeypatch.setattr(type(tl), "paintEvent", paint)
    tl.repaint()
    pump(0.3)
    assert calls, "waveform/thumbnail requests were not issued"
    assert not any(calls), "run_task was called from inside paintEvent"
    wait_tasks(st)
