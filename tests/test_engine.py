"""Engine tests: model, editing, render, effects, transitions, audio, captions, IO.

Run:  python -m pytest tests -q      (QT_QPA_PLATFORM=offscreen on headless machines)
"""
import os
import sys
import time
from pathlib import Path

import numpy as np
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
MEDIA = ROOT / "tests" / "media"

from PySide6.QtWidgets import QApplication  # noqa: E402

app = QApplication.instance() or QApplication([])

from proedit.core.model import Project, param_value, make_param, set_keyframe  # noqa: E402
from proedit.core import edit_ops, project_io  # noqa: E402
from proedit.core.undo import UndoManager  # noqa: E402
from proedit.media.probe import probe  # noqa: E402
from proedit.render.compositor import Compositor  # noqa: E402
from proedit.render.effects import EFFECTS, create_effect, LOOKS, look_effects  # noqa: E402
from proedit.render.transitions import TRANSITIONS  # noqa: E402
from proedit.audio.mixer import Mixer  # noqa: E402
from proedit.audio.dsp import AUDIO_EFFECTS, create_audio_effect, apply_audio_effects  # noqa: E402


@pytest.fixture(scope="module")
def proj():
    p = Project.create()
    for f in ("clip1080.mp4", "green.mp4", "music.wav", "still.png"):
        p.media.append(probe(str(MEDIA / f)))
    return p


def test_probe(proj):
    v, g, a, s = proj.media
    assert v.kind == "video" and v.width == 1920 and abs(v.duration - 10) < 0.2 and v.has_audio
    assert a.kind == "audio" and a.has_audio and not a.has_video
    assert s.kind == "image" and s.width == 800


def test_add_split_ripple(proj):
    seq = proj.sequence
    clips = edit_ops.add_media_to_timeline(proj, seq, proj.media[0], 0.0)
    assert len(clips) == 2 and clips[0].link_id == clips[1].link_id
    n = edit_ops.split_at(seq, 4.0)
    assert n == 2
    assert len(seq.video_tracks[0].clips) == 2
    right = seq.video_tracks[0].clips[1]
    assert abs(right.in_point - 4.0) < 1e-6 and abs(right.start - 4.0) < 1e-6
    # ripple delete the first part
    edit_ops.delete_clips(seq, {seq.video_tracks[0].clips[0].id, seq.audio_tracks[0].clips[0].id}, ripple=True)
    assert abs(seq.video_tracks[0].clips[0].start) < 1e-6
    assert abs(seq.duration - 6.0) < 1e-6


def test_speed_reverse_roll(proj):
    seq = proj.sequence
    c = seq.video_tracks[0].clips[0]
    edit_ops.set_speed(seq, c, 2.0)
    assert abs(c.duration - 3.0) < 1e-6
    assert abs(c.source_time(c.start + 1.0) - (c.in_point + 2.0)) < 1e-6
    edit_ops.set_reverse(seq, c, True)
    assert abs(c.source_time(c.start) - c.source_out) < 1e-6
    edit_ops.set_reverse(seq, c, False)
    edit_ops.set_speed(seq, c, 1.0)
    edit_ops.split_at(seq, 3.0, {c.id})
    l, r = seq.video_tracks[0].clips
    assert edit_ops.roll_edit(seq, l, r, 3.5)
    assert abs(l.end - 3.5) < 1e-6 and abs(r.start - 3.5) < 1e-6 and abs(r.in_point - 7.5) < 1e-6


def test_keyframes():
    p = make_param(0.0)
    set_keyframe(p, 0.0, 0.0)
    set_keyframe(p, 2.0, 100.0)
    assert param_value(p, 1.0) == 50.0
    set_keyframe(p, 0.0, 0.0, "ease_in_out")
    assert 0 < param_value(p, 0.5) < 25


def test_render_and_effects(proj):
    seq = proj.sequence
    comp = Compositor(proj)
    t0 = time.time()
    frame = comp.render(seq, 1.0, 960, 540)
    assert frame.shape == (540, 960, 3) and frame.dtype == np.uint8
    assert frame.mean() > 10
    c = seq.video_tracks[0].clips[0]
    for eid in EFFECTS:
        if eid == "ai_bg_removal":
            continue
        c.effects = [create_effect(eid)]
        f = comp.render(seq, 1.0, 480, 270)
        assert f.shape == (270, 480, 3), eid
    c.effects = look_effects("Cinematic")
    comp.render(seq, 1.0, 480, 270)
    c.effects = []
    print("render ok", time.time() - t0)


def test_transform_chroma(proj):
    seq = proj.sequence
    g = proj.media[1]
    clips = edit_ops.add_media_to_timeline(proj, seq, g, 0.0, vtrack=1, atrack=2)
    gc = clips[0]
    gc.effects = [create_effect("chroma_key")]
    gc.transform["scale"] = make_param(50.0)
    gc.transform["pos_x"] = make_param(400.0)
    comp = Compositor(proj)
    f = comp.render(seq, 1.0, 960, 540)
    # the red box should be visible (keyed green removed) in the right half
    right = f[:, 480:]
    red = (right[..., 0] > 200) & (right[..., 1] < 60)
    assert red.sum() > 500
    # with the background track hidden, no green may remain (keyed to transparent -> black)
    seq.video_tracks[0].hidden = True
    f2 = comp.render(seq, 1.0, 960, 540)
    seq.video_tracks[0].hidden = False
    green = (f2[..., 1] > 40) & (f2[..., 0] < 40)
    assert green.sum() < 200, green.sum()
    edit_ops.delete_clips(seq, {gc.id})


def test_transitions(proj):
    seq = proj.sequence
    l, r = seq.video_tracks[0].clips[:2]
    comp = Compositor(proj)
    for k in TRANSITIONS:
        r.transition_in = {"type": k, "duration": 1.0}
        f = comp.render(seq, r.start + 0.5, 320, 180)
        assert f.shape == (180, 320, 3)
    r.transition_in = {}


def test_titles_captions(proj):
    seq = proj.sequence
    c = edit_ops.add_title(seq, 0.0, 3.0)
    seq.captions["segments"] = [{"start": 0.0, "end": 2.0, "text": "Hello world from ProEdit",
                                 "words": [{"start": 0.0, "end": 0.5, "word": "Hello"},
                                           {"start": 0.5, "end": 1.0, "word": "world"},
                                           {"start": 1.0, "end": 1.5, "word": "from"},
                                           {"start": 1.5, "end": 2.0, "word": "ProEdit"}]}]
    from proedit.captions.style import PRESETS, preset_style
    comp = Compositor(proj)
    for name in PRESETS:
        seq.captions["style"] = preset_style(name)
        comp.invalidate_captions()
        f = comp.render(seq, 0.7, 640, 360)
        assert f.shape == (360, 640, 3)
    comp.draw_captions = False
    a = comp.render(seq, 0.7, 640, 360)
    comp.draw_captions = True
    b = comp.render(seq, 0.7, 640, 360)
    assert np.abs(a.astype(int) - b).sum() > 0
    edit_ops.delete_clips(seq, {c.id})


def test_audio_mix(proj):
    seq = proj.sequence
    m = proj.media[2]
    edit_ops.add_media_to_timeline(proj, seq, m, 0.0, atrack=1)
    mix = Mixer(proj)
    buf = mix.mix(seq, 0.5, 48000)
    assert buf.shape == (48000, 2) and np.abs(buf).max() > 0.05
    for eid in AUDIO_EFFECTS:
        y = apply_audio_effects(buf.copy(), [create_audio_effect(eid)])
        assert y.shape == buf.shape and np.isfinite(y).all(), eid
    seq.ducking["enabled"] = True
    buf2 = mix.mix(seq, 0.5, 48000)
    assert np.abs(buf2).max() <= np.abs(buf).max() + 1e-3


def test_nested_and_undo(proj, tmp_path):
    holder = {"p": proj}
    um = UndoManager(lambda: holder["p"], lambda p: holder.__setitem__("p", p))
    seq = proj.sequence
    ids = {c.id for c in seq.video_tracks[0].clips}
    before = len(proj.sequences)
    with um.edit("nest"):
        m = edit_ops.nest_clips(proj, seq, ids)
    assert m is not None and len(holder["p"].sequences) == before + 1
    comp = Compositor(holder["p"])
    f = comp.render(holder["p"].sequence, 1.0, 320, 180)
    assert f.mean() > 5
    um.undo()
    assert len(holder["p"].sequences) == before
    um.redo()
    assert len(holder["p"].sequences) == before + 1
    path = tmp_path / "t.pep"
    project_io.save_project(holder["p"], path)
    p2 = project_io.load_project(path)
    assert p2.to_dict() == holder["p"].to_dict() or len(p2.sequences) == before + 1


def test_lut(tmp_path):
    from proedit.render.lut import identity_lut, write_cube, load_cube, apply_lut
    f = tmp_path / "id.cube"
    write_cube(str(f), identity_lut(9))
    lut = load_cube(str(f))
    x = np.random.rand(20, 20, 3).astype(np.float32)
    assert np.abs(apply_lut(x, lut) - x).max() < 1e-4


def test_subtitles(tmp_path):
    from proedit.captions.subtitles import to_srt, to_vtt, parse_srt
    segs = [{"start": 1.0, "end": 2.5, "text": "Hello there."}, {"start": 3.0, "end": 4.0, "text": "Second"}]
    s = to_srt(segs)
    assert "00:00:01,000 --> 00:00:02,500" in s
    assert "WEBVTT" in to_vtt(segs)
    back = parse_srt(s)
    assert len(back) == 2 and back[1]["text"] == "Second"


def test_export_formats(proj, tmp_path):
    from proedit.export.exporter import ExportJob, ExportSettings, PRESETS, apply_preset
    seq = proj.sequence
    for container, vc, ac in (("mp4", "h264", "aac"), ("mov", "prores", "pcm"), ("mkv", "hevc", "flac"),
                              ("avi", "mpeg4", "mp3"), ("webm", "vp9", "opus")):
        s = ExportSettings(path=str(tmp_path / f"out.{container}"), container=container, vcodec=vc, acodec=ac,
                           width=320, height=180, fps=15, range_start=0, range_end=1.0, speed="Fastest", hardware=False)
        job = ExportJob(proj, seq.id, s)
        job.start(); job.wait(120)
        assert job.status == "Finished", (container, job.error)
        from proedit.media.probe import _probe_av
        info = _probe_av(s.path)
        assert info["has_video"] and info["has_audio"], container
        assert abs(info["duration"] - 1.0) < 0.3, (container, info["duration"])


def test_ai_analysis(proj):
    from proedit.ai import analysis
    import numpy as np
    sr = 48000
    x = np.zeros((sr * 6, 2), np.float32)
    x[:sr * 2] = 0.3 * np.sin(np.arange(sr * 2) / sr * 2 * np.pi * 200)[:, None]
    x[sr * 4:] = 0.3
    sil = analysis.detect_silence(x, -40, 0.5)
    assert len(sil) == 1 and abs(sil[0][0] - 2.0) < 0.1 and abs(sil[0][1] - 4.0) < 0.1
    v = proj.media[0]
    cuts = analysis.detect_scenes(v.path)
    assert isinstance(cuts, list)
    hl = analysis.detect_highlights(v, n=2, length=2.0)
    assert 1 <= len(hl) <= 2
    stab = analysis.analyze_stabilization(v.path)
    assert len(stab["data"]) >= 290
    tr = analysis.track_region(v.path, 1.0, 2.0, (0.5, 0.5, 0.2, 0.2))
    assert len(tr) > 20
    off = analysis.audio_offset(v.path, v.path)
    assert abs(off) < 0.01
    sugg = analysis.editing_suggestions(proj, proj.sequence)
    assert isinstance(sugg, list)
    bins = analysis.smart_bins(proj.media)
    assert len(bins) == len(proj.media)


def test_speakers():
    from proedit.ai.transcribe import label_speakers
    sr = 16000
    t = np.arange(sr * 2) / sr
    a = np.concatenate([np.sin(2 * np.pi * 150 * t) * (1 + 0.5 * np.sin(2 * np.pi * 3 * t)),
                        np.random.default_rng(0).standard_normal(sr * 2) * 0.3,
                        np.sin(2 * np.pi * 150 * t) * (1 + 0.5 * np.sin(2 * np.pi * 3 * t)),
                        np.random.default_rng(1).standard_normal(sr * 2) * 0.3]).astype(np.float32)
    segs = [{"start": i * 2.0, "end": i * 2.0 + 2.0, "text": "x"} for i in range(4)]
    out = label_speakers(a, segs, 2)
    assert out[0]["speaker"] == out[2]["speaker"] and out[1]["speaker"] == out[3]["speaker"]
    assert out[0]["speaker"] != out[1]["speaker"]


def test_auto_reframe(proj, tmp_path):
    """Vertical reframe follows a moving subject (motion path) and the face detector loads."""
    import subprocess
    from proedit.ai import analysis
    from proedit.ffmpeg_util import ffmpeg_exe
    from proedit.core.model import Sequence
    assert analysis._face_detector() is not False, "Haar face detector missing (OpenCV 5? see requirements)"
    # white square moving left -> right over 3 s on black
    src = tmp_path / "moving.mp4"
    subprocess.run([ffmpeg_exe(), "-v", "error", "-y", "-f", "lavfi", "-i", "color=black:s=1280x720:r=30:d=3",
                    "-f", "lavfi", "-i", "color=white:s=160x160:r=30:d=3",
                    "-filter_complex", "[0][1]overlay=x='100+t*300':y=280", "-pix_fmt", "yuv420p", str(src)],
                   check=True)
    p = Project.create()
    m = probe(str(src))
    p.media.append(m)
    seq = Sequence.create("H")
    p.sequences.append(seq)
    edit_ops.add_media_to_timeline(p, seq, m, 0.0)
    v = analysis.auto_reframe(p, seq)
    assert (v.width, v.height) == (1080, 1920)
    c = v.video_tracks[0].clips[0]
    assert c.transform["fit"] == "fill"
    keys = c.transform["pos_x"].get("k") or []
    assert len(keys) >= 3
    # subject moves right -> the frame pans right -> picture shifts left (pos_x decreases)
    assert keys[-1][1] < keys[0][1] - 50, keys
