"""Analysis tools: silence, scenes, highlights, stabilization, tracking, reframing,
audio sync, smart organisation and editing suggestions. All run locally."""
from __future__ import annotations

import math

import cv2
import numpy as np
from scipy import signal
from scipy.ndimage import uniform_filter1d

from ..audio.mixer import Mixer
from ..core.model import Clip, MediaItem, Project, Sequence, make_param, set_keyframe
from ..media.decoder import SAMPLE_RATE, get_audio_source


# ---------------------------------------------------------------------------
# Silence
# ---------------------------------------------------------------------------
def rms_db(stereo: np.ndarray, hop_s: float = 0.02) -> tuple[np.ndarray, float]:
    hop = int(SAMPLE_RATE * hop_s)
    mono = np.abs(stereo).max(axis=1) if stereo.ndim == 2 else np.abs(stereo)
    n = len(mono) // hop
    if n == 0:
        return np.zeros(0), hop_s
    frames = (stereo[:n * hop] if stereo.ndim == 2 else stereo[:n * hop, None]).reshape(n, hop, -1)
    rms = np.sqrt((frames.astype(np.float64) ** 2).mean(axis=(1, 2)))
    return 20 * np.log10(np.maximum(rms, 1e-9)), hop_s


def detect_silence(stereo: np.ndarray, threshold_db: float = -40.0, min_dur: float = 0.6,
                   offset: float = 0.0) -> list[tuple[float, float]]:
    db, hop = rms_db(stereo)
    if len(db) == 0:
        return []
    db = uniform_filter1d(db, 3)
    quiet = db < threshold_db
    out = []
    i = 0
    n = len(quiet)
    while i < n:
        if quiet[i]:
            j = i
            while j < n and quiet[j]:
                j += 1
            s, e = i * hop, j * hop
            if e - s >= min_dur:
                out.append((s + offset, e + offset))
            i = j
        else:
            i += 1
    return out


def auto_threshold(stereo: np.ndarray) -> float:
    """Pick a silence threshold from the audio's own noise floor / speech level."""
    db, _ = rms_db(stereo)
    db = db[db > -100]
    if len(db) == 0:
        return -40.0
    floor = np.percentile(db, 10)
    speech = np.percentile(db, 80)
    return float(min(-20.0, floor + (speech - floor) * 0.3))


def sequence_audio(project: Project, seq: Sequence, start=0.0, end=None) -> np.ndarray:
    end = seq.duration if end is None else end
    return Mixer(project).mix(seq, start, max(1, int((end - start) * SAMPLE_RATE)))


def remove_silences(seq: Sequence, silences: list, padding: float = 0.12) -> float:
    """Ripple-delete silent ranges (keeping `padding` on each side). Returns seconds removed."""
    from ..core.edit_ops import ripple_delete_range
    removed = 0.0
    for s, e in sorted(silences, reverse=True):     # from the end so times stay valid
        a, b = s + padding, e - padding
        if b - a > 0.05:
            ripple_delete_range(seq, a, b)
            removed += b - a
    return removed


# ---------------------------------------------------------------------------
# Scene detection
# ---------------------------------------------------------------------------
def detect_scenes(path: str, threshold: float = 0.45, min_scene: float = 0.6, progress=None,
                  cancelled=lambda: False) -> list[float]:
    import av
    cuts = []
    prev = None
    last_cut = -1e9
    with av.open(path) as c:
        st = c.streams.video[0]
        st.thread_type = "AUTO"
        dur = float(c.duration / 1e6) if c.duration else 0
        tb = float(st.time_base)
        for i, fr in enumerate(c.decode(st)):
            if cancelled():
                break
            t = (fr.pts or 0) * tb
            img = fr.to_ndarray(format="rgb24", width=160, height=90)
            hsv = cv2.cvtColor(img, cv2.COLOR_RGB2HSV)
            h = cv2.calcHist([hsv], [0, 1, 2], None, [16, 8, 8], [0, 180, 0, 256, 0, 256])
            h = cv2.normalize(h, h).flatten()
            if prev is not None:
                d = cv2.compareHist(prev, h, cv2.HISTCMP_BHATTACHARYYA)
                if d > threshold and t - last_cut >= min_scene:
                    cuts.append(round(t, 3))
                    last_cut = t
            prev = h
            if progress and dur and i % 15 == 0:
                progress(min(1.0, t / dur))
    return cuts


# ---------------------------------------------------------------------------
# Highlights
# ---------------------------------------------------------------------------
def motion_curve(path: str, step: float = 0.25, cancelled=lambda: False) -> tuple[np.ndarray, float]:
    import av
    vals, prev = [], None
    next_t = 0.0
    with av.open(path) as c:
        st = c.streams.video[0]
        st.thread_type = "AUTO"
        tb = float(st.time_base)
        for fr in c.decode(st):
            if cancelled():
                break
            t = (fr.pts or 0) * tb
            if t < next_t:
                continue
            next_t = t + step
            g = cv2.cvtColor(fr.to_ndarray(format="rgb24", width=160, height=90), cv2.COLOR_RGB2GRAY).astype(np.float32)
            vals.append(0.0 if prev is None else float(np.abs(g - prev).mean()))
            prev = g
    return np.array(vals, np.float32), step


def detect_highlights(media: MediaItem, n: int = 5, length: float = 6.0, cancelled=lambda: False) -> list[dict]:
    """Score windows by loudness peaks + visual motion; returns top n non-overlapping windows."""
    step = 0.25
    dur = media.duration
    m = int(dur / step) + 1
    score = np.zeros(m, np.float32)
    if media.has_audio:
        a = get_audio_source(media.path)
        db, hop = rms_db(np.asarray(a.data), step)
        db = db[:m]
        z = (db - np.median(db)) / (np.std(db) + 1e-6)
        score[:len(z)] += np.clip(z, -2, 4)
    if media.has_video and media.kind == "video":
        mc, _ = motion_curve(media.path, step, cancelled)
        mc = mc[:m]
        z = (mc - np.median(mc)) / (np.std(mc) + 1e-6)
        score[:len(z)] += 0.8 * np.clip(z, -2, 4)
    win = max(1, int(length / step))
    sm = uniform_filter1d(score, win)
    picks = []
    used = np.zeros(m, bool)
    order = np.argsort(-sm)
    for i in order:
        if len(picks) >= n:
            break
        s = max(0, i - win // 2)
        e = min(m, s + win)
        if used[s:e].any():
            continue
        used[s:e] = True
        picks.append({"start": s * step, "end": min(dur, e * step), "score": float(sm[i])})
    return sorted(picks, key=lambda p: p["start"])


# ---------------------------------------------------------------------------
# Stabilisation
# ---------------------------------------------------------------------------
def analyze_stabilization(path: str, smoothing: float = 1.0, progress=None, cancelled=lambda: False,
                          analysis_width: int = 640) -> dict:
    """Returns {'data': [[dx,dy,da],...] corrections (dx,dy as fraction of width), 'fps':..}."""
    import av
    transforms = []
    prev = None
    with av.open(path) as c:
        st = c.streams.video[0]
        st.thread_type = "AUTO"
        fps = float(st.average_rate or 30)
        w0, h0 = st.codec_context.width, st.codec_context.height
        aw = analysis_width
        ah = int(round(h0 * aw / w0 / 2) * 2)
        total = st.frames or int((c.duration or 0) / 1e6 * fps)
        for i, fr in enumerate(c.decode(st)):
            if cancelled():
                raise RuntimeError("Cancelled")
            g = cv2.cvtColor(fr.to_ndarray(format="rgb24", width=aw, height=ah), cv2.COLOR_RGB2GRAY)
            if prev is None:
                transforms.append((0.0, 0.0, 0.0))
            else:
                pts = cv2.goodFeaturesToTrack(prev, 200, 0.01, 20, blockSize=3)
                dx = dy = da = 0.0
                if pts is not None and len(pts) >= 8:
                    nxt, stt, _ = cv2.calcOpticalFlowPyrLK(prev, g, pts, None)
                    good = stt.reshape(-1) == 1
                    if good.sum() >= 6:
                        M, _ = cv2.estimateAffinePartial2D(pts[good], nxt[good])
                        if M is not None:
                            dx, dy = M[0, 2], M[1, 2]
                            da = math.atan2(M[1, 0], M[0, 0])
                transforms.append((dx, dy, da))
            prev = g
            if progress and total and i % 10 == 0:
                progress(min(1.0, i / total))
    T = np.array(transforms, np.float64)
    traj = np.cumsum(T, axis=0)
    radius = max(1, int(fps * 0.5 * smoothing))
    k = np.ones(2 * radius + 1) / (2 * radius + 1)
    padded = np.pad(traj, ((radius, radius), (0, 0)), mode="edge")
    smooth = np.stack([np.convolve(padded[:, j], k, mode="valid") for j in range(3)], 1)
    corr = smooth - traj
    corr[:, 0] /= aw
    corr[:, 1] /= aw          # dy is also stored relative to width (compositor multiplies by width)
    data = [[float(a), float(b), float(c_)] for a, b, c_ in corr]
    maxshift = float(np.abs(corr[:, :2]).max()) if len(corr) else 0
    zoom = 1.0 + min(0.25, maxshift * 2.2 + 0.02)
    return {"enabled": True, "data": data, "fps": fps, "zoom": round(zoom, 3), "smoothing": smoothing}


# ---------------------------------------------------------------------------
# Motion tracking
# ---------------------------------------------------------------------------
def track_region(path: str, t0: float, t1: float, box: tuple, fps: float | None = None,
                 progress=None, cancelled=lambda: False, analysis_width: int = 640) -> list[tuple]:
    """Track box=(cx,cy,w,h) normalised 0..1 from source time t0 to t1.
    Returns [(time, cx, cy), ...] normalised centre positions."""
    import av
    out = []
    with av.open(path) as c:
        st = c.streams.video[0]
        st.thread_type = "AUTO"
        tb = float(st.time_base)
        w0, h0 = st.codec_context.width, st.codec_context.height
        aw = analysis_width
        ah = int(round(h0 * aw / w0))
        c.seek(int(max(0, t0 - 1) / tb), stream=st)
        tracker = None
        cx, cy, bw, bh = box
        span = max(1e-3, t1 - t0)
        for fr in c.decode(st):
            if cancelled():
                break
            t = (fr.pts or 0) * tb
            if t < t0 - 1e-3:
                continue
            if t > t1:
                break
            img = cv2.cvtColor(fr.to_ndarray(format="rgb24", width=aw, height=ah), cv2.COLOR_RGB2BGR)
            if tracker is None:
                rect = (int((cx - bw / 2) * aw), int((cy - bh / 2) * ah), max(4, int(bw * aw)), max(4, int(bh * ah)))
                tracker = cv2.TrackerMIL_create()
                tracker.init(img, rect)
                out.append((t, cx, cy))
                continue
            ok, r = tracker.update(img)
            if ok:
                ncx = (r[0] + r[2] / 2) / aw
                ncy = (r[1] + r[3] / 2) / ah
                out.append((t, ncx, ncy))
            elif out:
                out.append((t, out[-1][1], out[-1][2]))
            if progress:
                progress(min(1.0, (t - t0) / span))
    # light smoothing to remove jitter
    if len(out) > 5:
        arr = np.array(out)
        arr[:, 1] = uniform_filter1d(arr[:, 1], 3)
        arr[:, 2] = uniform_filter1d(arr[:, 2], 3)
        out = [tuple(x) for x in arr]
    return out


def apply_track_to_mask(clip: Clip, effect: dict, track: list, every: int = 2) -> None:
    """Write tracked positions as keyframes on a Shape Mask's centre (clip-local times)."""
    pcx, pcy = effect["params"]["cx"], effect["params"]["cy"]
    pcx["k"], pcy["k"] = [], []
    for i, (st, x, y) in enumerate(track):
        if i % every:
            continue
        lt = _source_to_local(clip, st)
        if lt is None:
            continue
        set_keyframe(pcx, lt, x * 100)
        set_keyframe(pcy, lt, y * 100)


def apply_track_to_position(target: Clip, src_clip: Clip, track: list, seq: Sequence, src_media: MediaItem,
                            every: int = 2) -> None:
    """Make `target` (e.g. a title or image) follow a tracked point in `src_clip`."""
    target.transform["pos_x"]["k"] = []
    target.transform["pos_y"]["k"] = []
    sw, sh = src_media.width or seq.width, src_media.height or seq.height
    k = min(seq.width / sw, seq.height / sh)
    fw, fh = sw * k, sh * k
    for i, (st, x, y) in enumerate(track):
        if i % every:
            continue
        lt_src = _source_to_local(src_clip, st)
        if lt_src is None:
            continue
        tl = src_clip.start + lt_src - target.start
        px = (x - 0.5) * fw
        py = (y - 0.5) * fh
        set_keyframe(target.transform["pos_x"], tl, px)
        set_keyframe(target.transform["pos_y"], tl, py)


def _source_to_local(clip: Clip, st: float):
    if clip.reverse:
        lt = (clip.in_point + clip.duration * clip.speed - st) / clip.speed
    else:
        lt = (st - clip.in_point) / clip.speed
    if -1e-3 <= lt <= clip.duration + 1e-3:
        return lt
    return None


# ---------------------------------------------------------------------------
# Auto reframe (horizontal -> vertical) using face detection
# ---------------------------------------------------------------------------
_face = None


def _face_detector():
    """Haar face detector, or False when unavailable (OpenCV 5 builds / missing data):
    reframing then follows the motion centroid only."""
    global _face
    if _face is None:
        _face = False
        try:
            c = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_default.xml")
            if not c.empty():
                _face = c
        except Exception as e:        # noqa: BLE001
            import logging
            logging.getLogger("proedit").warning("Face detector unavailable (%s); using motion only", e)
    return _face


def subject_track(path: str, t0: float, t1: float, step: float = 0.2, cancelled=lambda: False) -> list[tuple]:
    """[(source_time, cx_norm)] following the largest face, else the motion centroid."""
    import av
    det = _face_detector()
    out = []
    prev = None
    next_t = t0
    with av.open(path) as c:
        st = c.streams.video[0]
        st.thread_type = "AUTO"
        tb = float(st.time_base)
        c.seek(int(max(0, t0 - 1) / tb), stream=st)
        for fr in c.decode(st):
            if cancelled():
                break
            t = (fr.pts or 0) * tb
            if t < next_t:
                continue
            if t > t1:
                break
            next_t = t + step
            img = fr.to_ndarray(format="rgb24", width=480, height=270)
            g = cv2.cvtColor(img, cv2.COLOR_RGB2GRAY)
            faces = det.detectMultiScale(g, 1.15, 5, minSize=(24, 24)) if det else ()
            cx = None
            if len(faces):
                x, y, w, h = max(faces, key=lambda f: f[2] * f[3])
                cx = (x + w / 2) / 480
            elif prev is not None:
                d = cv2.absdiff(g, prev)
                _, th = cv2.threshold(d, 25, 255, cv2.THRESH_BINARY)
                M = cv2.moments(th)
                if M["m00"] > 2000:
                    cx = M["m10"] / M["m00"] / 480
            prev = g
            out.append((t, cx))
    # fill gaps & smooth
    xs = [x for _, x in out]
    last = 0.5
    for i, x in enumerate(xs):
        if x is None:
            xs[i] = last
        else:
            last = x
    if len(xs) > 3:
        xs = list(uniform_filter1d(np.array(xs), max(3, int(1.2 / step))))
    return [(t, float(x)) for (t, _), x in zip(out, xs)]


def auto_reframe(project: Project, seq: Sequence, width: int = 1080, height: int = 1920,
                 progress=None, cancelled=lambda: False) -> Sequence:
    """Create a vertical copy of `seq` where each video clip follows its subject."""
    new = Sequence.from_dict(seq.to_dict())
    from ..core.model import new_id
    new.id = new_id()
    new.name = f"{seq.name} (Vertical)"
    new.width, new.height = width, height
    for tr in new.all_tracks():
        tr.id = new_id()
        for c in tr.clips:
            c.id = new_id()
    clips = [c for tr in new.video_tracks for c in tr.clips if c.media_id]
    for i, c in enumerate(clips):
        if cancelled():
            break
        m = project.media_by_id(c.media_id)
        if m is None or m.kind != "video" or m.missing:
            continue
        c.transform["fit"] = "fill"
        st0, st1 = sorted((c.source_time(c.start), c.source_time(c.end - 1e-3)))
        track = subject_track(m.path, st0, st1, cancelled=cancelled)
        # filled width of the source in the vertical frame
        k = max(width / m.width, height / m.height)
        fw = m.width * k
        maxshift = (fw - width) / 2
        c.transform["pos_x"] = make_param(0.0)
        for t, cx in track[::2]:
            lt = _source_to_local(c, t)
            if lt is None:
                continue
            px = float(np.clip(-(cx - 0.5) * fw, -maxshift, maxshift))
            set_keyframe(c.transform["pos_x"], lt, px, "ease_in_out")
        if progress:
            progress((i + 1) / max(1, len(clips)))
    project.sequences.append(new)
    return new


# ---------------------------------------------------------------------------
# Audio sync (multicam / dual-system sound)
# ---------------------------------------------------------------------------
def audio_offset(ref_path: str, other_path: str, max_offset: float = 30.0) -> float:
    """Seconds to add to `other` source time so it lines up with `ref`."""
    def env(path):
        a = np.asarray(get_audio_source(path).data[:int(SAMPLE_RATE * 180)]).mean(axis=1)
        a = signal.resample_poly(a, 1, 48)            # 1 kHz
        e = np.abs(signal.hilbert(a)) if len(a) < 400000 else np.abs(a)
        e = e - uniform_filter1d(e, 200)
        return e.astype(np.float32)
    r, o = env(ref_path), env(other_path)
    if len(r) < 100 or len(o) < 100:
        return 0.0
    corr = signal.correlate(r, o, mode="full", method="fft")
    lags = signal.correlation_lags(len(r), len(o), mode="full")
    mask = np.abs(lags) <= max_offset * 1000
    lag = lags[mask][np.argmax(corr[mask])]
    return float(-lag / 1000.0)


# ---------------------------------------------------------------------------
# Loudness normalisation
# ---------------------------------------------------------------------------
def normalize_gain_db(project: Project, clip: Clip, target: str = "speech") -> float:
    """dB to apply so the clip hits -1 dBFS peak ('peak') or ~-16 LUFS-ish RMS ('speech')."""
    m = project.media_by_id(clip.media_id)
    if m is None or not m.has_audio:
        return 0.0
    src = get_audio_source(m.path)
    a = clip.in_point
    data = np.asarray(src.read(a, int(clip.duration * clip.speed * SAMPLE_RATE)))
    if len(data) == 0:
        return 0.0
    if target == "peak":
        pk = float(np.abs(data).max())
        return float(-1.0 - 20 * math.log10(max(pk, 1e-6)))
    db, _ = rms_db(data, 0.4)
    act = db[db > np.percentile(db, 30)] if len(db) else db
    level = float(np.mean(act)) if len(act) else -60
    gain = -18.0 - level
    pk = float(np.abs(data).max())
    # never push peaks above -1 dBFS
    gain = min(gain, -1.0 - 20 * math.log10(max(pk, 1e-6)))
    return float(np.clip(gain, -30, 30))


# ---------------------------------------------------------------------------
# Smart organisation & suggestions
# ---------------------------------------------------------------------------
def smart_bins(media: list) -> dict:
    """media_id -> bin path suggestion."""
    out = {}
    for m in media:
        if m.kind == "sequence":
            out[m.id] = "Sequences"
        elif m.kind == "multicam":
            out[m.id] = "Multicam"
        elif m.kind == "audio":
            out[m.id] = "Audio/Music" if m.duration > 60 else "Audio/SFX & Short"
        elif m.kind == "image":
            out[m.id] = "Images/Graphics" if m.path.lower().endswith((".png", ".svg", ".gif")) else "Images/Photos"
        else:
            orient = "Vertical" if m.height > m.width else "Horizontal"
            res = "4K+" if max(m.width, m.height) >= 3000 else ("HD" if max(m.width, m.height) >= 1200 else "SD")
            length = "Long" if m.duration > 120 else "Short"
            out[m.id] = f"Video/{orient} {res}/{length}"
    return out


def editing_suggestions(project: Project, seq: Sequence) -> list[dict]:
    """Rule-based suggestions with actionable ids for the AI assistant panel."""
    sug = []
    vclips = [c for t in seq.video_tracks for c in t.clips]
    aclips = [c for t in seq.audio_tracks for c in t.clips]
    if not vclips and not aclips:
        return [{"id": "import", "text": "Your timeline is empty. Import media and drag it onto the timeline.", "action": ""}]
    if any(t.clips for t in seq.audio_tracks) and not seq.captions.get("segments"):
        sug.append({"id": "captions", "text": "Add automatic captions — most viewers watch with sound off.",
                    "action": "captions"})
    try:
        dur = min(seq.duration, 600)
        audio = sequence_audio(project, seq, 0, dur)
        thr = auto_threshold(audio)
        sil = detect_silence(audio, thr, 0.8)
        total = sum(e - s for s, e in sil)
        if len(sil) >= 2 and total > 2:
            sug.append({"id": "silence", "text": f"Found {len(sil)} pauses ({total:.1f}s). Remove them to tighten pacing.",
                        "action": "remove_silence"})
        pk = float(np.abs(audio).max()) if len(audio) else 0
        if pk > 0.99:
            sug.append({"id": "clip", "text": "Audio is clipping (peaks at 0 dBFS). Add a limiter to the master.",
                        "action": "limiter"})
        db, _ = rms_db(audio, 0.4)
        if len(db) and np.percentile(db, 80) < -30:
            sug.append({"id": "quiet", "text": "Dialogue is quiet. Normalize audio clips.", "action": "normalize"})
    except Exception:
        pass
    long_clips = [c for c in vclips if c.duration > 20 and c.media_id]
    if long_clips:
        sug.append({"id": "scenes", "text": f"{len(long_clips)} long clip(s) without cuts. Detect scenes or add B-roll to keep attention.",
                    "action": "scenes"})
    for c in vclips:
        m = project.media_by_id(c.media_id) if c.media_id else None
        if m and m.kind == "video" and m.width and (m.width < seq.width * 0.6):
            sug.append({"id": "lowres", "text": f"'{m.name}' is {m.width}x{m.height}, lower than the sequence. Consider a sharpen effect.",
                        "action": ""})
            break
        if m and m.kind == "video" and m.width and (m.height > m.width) != (seq.height > seq.width):
            sug.append({"id": "aspect", "text": f"'{m.name}' orientation doesn't match the sequence. Use Auto Reframe or set Fit to 'Fill'.",
                        "action": "reframe" if seq.height > seq.width else ""})
            break
    if len(vclips) > 3 and not any(c.transition_in for c in vclips):
        sug.append({"id": "transitions", "text": "No transitions yet. Add a short cross dissolve between scene changes.",
                    "action": "transitions"})
    if seq.duration > 60 and seq.height > seq.width:
        sug.append({"id": "shortlen", "text": "Vertical videos over 60s may not qualify as Shorts. Try highlight detection.",
                    "action": "highlights"})
    music = [t for t in seq.audio_tracks if t.role == "music" and t.clips]
    dialog = [t for t in seq.audio_tracks if t.role == "dialogue" and t.clips]
    if music and dialog and not seq.ducking.get("enabled"):
        sug.append({"id": "duck", "text": "Music and dialogue overlap. Enable auto-ducking to keep speech clear.",
                    "action": "ducking"})
    return sug
