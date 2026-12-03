"""Multi-track audio mixer (used for playback and export)."""
from __future__ import annotations

import numpy as np

from ..core.model import Project, Sequence, param_value
from ..media.decoder import get_audio_source, SAMPLE_RATE
from .dsp import apply_audio_effects, db_to_gain, stereo_pan, _one_pole, gain_to_db

PREROLL = 0.35   # seconds rendered before the window so filters have settled state


def _param_curve(p, local_times: np.ndarray):
    """Evaluate a keyframable param for an array of clip-local times."""
    if isinstance(p, dict) and p.get("k"):
        keys = p["k"]
        if len(keys) == 1:
            return np.full(len(local_times), keys[0][1], np.float32)
        kt = np.array([k[0] for k in keys])
        # sample param at ~200 Hz and interpolate (supports easing curves)
        n = max(2, int((local_times[-1] - local_times[0]) * 200) + 2)
        grid = np.linspace(local_times[0], local_times[-1], n)
        vals = np.array([param_value(p, g) for g in grid], np.float32)
        return np.interp(local_times, grid, vals).astype(np.float32)
    return float(param_value(p, 0.0))


class Mixer:
    def __init__(self, project: Project):
        self.project = project
        self.levels: dict = {}      # track id -> peak (last mix), 'master' -> peak

    def mix(self, seq: Sequence, start: float, n: int, depth: int = 0, master=True) -> np.ndarray:
        sr = SAMPLE_RATE
        pre = int(PREROLL * sr)
        t0 = start - PREROLL
        N = n + pre
        out = np.zeros((N, 2), np.float32)
        tracks = seq.audio_tracks
        solo = any(t.solo for t in tracks)
        dialogue_sum = None
        music_mix = []
        for track in tracks:
            if track.muted or (solo and not track.solo):
                continue
            tbuf = np.zeros((N, 2), np.float32)
            used = False
            for clip in track.clips:
                if not clip.enabled or clip.audio.get("muted"):
                    continue
                if clip.end <= t0 or clip.start >= t0 + N / sr:
                    continue
                buf = self._clip_audio(seq, clip, t0, N, depth)
                if buf is not None:
                    tbuf += buf
                    used = True
            if not used:
                continue
            if track.effects:
                tbuf = apply_audio_effects(tbuf, track.effects, t0)
            g = float(db_to_gain(track.volume))
            tbuf = stereo_pan(tbuf * g, track.pan) if track.pan else tbuf * g
            if depth == 0:
                self.levels[track.id] = float(np.abs(tbuf[pre:]).max()) if len(tbuf) > pre else 0.0
            if track.role == "dialogue":
                dialogue_sum = tbuf.copy() if dialogue_sum is None else dialogue_sum + tbuf
            if track.role == "music":
                music_mix.append(tbuf)
            else:
                out += tbuf
        # ducking: lower music while dialogue is present
        if music_mix:
            music = np.sum(music_mix, axis=0)
            dk = seq.ducking or {}
            if dk.get("enabled") and dialogue_sum is not None:
                env = np.abs(dialogue_sum).max(axis=1)
                from scipy.ndimage import maximum_filter1d
                env = maximum_filter1d(env, int(0.05 * sr))
                active = (gain_to_db(env) > dk.get("threshold_db", -35)).astype(np.float32)
                g = _one_pole(active, dk.get("release", 0.5))
                g = np.maximum(g, _one_pole(active, dk.get("attack", 0.15)))
                duck = db_to_gain(dk.get("amount_db", -12.0))
                music = music * (1 - (1 - duck) * np.clip(g, 0, 1))[:, None]
            out += music
        if master and depth == 0:
            if seq.master_effects:
                out = apply_audio_effects(out, seq.master_effects, t0)
            out *= float(db_to_gain(seq.master_volume))
            self.levels["master"] = float(np.abs(out[pre:]).max()) if len(out) > pre else 0.0
        return out[pre:]

    def _clip_audio(self, seq, clip, t0, N, depth):
        sr = SAMPLE_RATE
        m = self.project.media_by_id(clip.media_id)
        if m is None:
            return None
        # overlap of the window with the clip
        a = max(t0, clip.start)
        b = min(t0 + N / sr, clip.end)
        if b <= a:
            return None
        i0 = int(round((a - t0) * sr))
        cnt = min(N - i0, int(round((b - a) * sr)))
        if cnt <= 0:
            return None
        local = a - clip.start
        local_t = local + np.arange(cnt) / sr
        if m.kind == "sequence":
            nested = self.project.sequence_by_id(m.sequence_id)
            if nested is None or depth > 4:
                return None
            st0 = clip.source_time(a)
            if clip.speed == 1 and not clip.reverse:
                data = self.mix(nested, st0, cnt, depth + 1)
            else:
                span = cnt / sr * clip.speed
                s0 = st0 - span if clip.reverse else st0
                raw = self.mix(nested, s0, int(span * sr) + 2, depth + 1)
                data = _resample(raw, cnt, clip.reverse)
        else:
            src_media = m
            offset = 0.0
            if m.kind == "multicam" and m.angles:
                ai = m.angles[0]   # multicam audio follows angle 1 (the reference)
                src_media = self.project.media_by_id(ai["media_id"])
                offset = ai.get("offset", 0.0)
                if src_media is None:
                    return None
            if not src_media.has_audio or src_media.missing:
                return None
            try:
                src = get_audio_source(src_media.path)
            except Exception:
                return None
            st0 = clip.source_time(a) + offset
            if clip.speed == 1 and not clip.reverse:
                data = src.read(st0, cnt)
            else:
                span = cnt / sr * clip.speed
                s0 = st0 - span if clip.reverse else st0
                raw = src.read(s0, int(span * sr) + 2)
                data = _resample(raw, cnt, clip.reverse)
        if clip.audio_effects:
            data = apply_audio_effects(data, clip.audio_effects, local)
        # volume (dB, keyframable), pan, fades
        vol = _param_curve(clip.audio["volume"], local_t)
        g = db_to_gain(vol).astype(np.float32)
        fi = float(clip.audio.get("fade_in", 0) or 0)
        fo = float(clip.audio.get("fade_out", 0) or 0)
        tr = clip.transition_in or {}
        if tr.get("type") and tr.get("duration", 0) > 0:
            fi = max(fi, float(tr["duration"]))
        env = np.ones(cnt, np.float32)
        if fi > 0:
            env *= np.clip(local_t / fi, 0, 1)
        if fo > 0:
            env *= np.clip((clip.duration - local_t) / fo, 0, 1)
        data = data * (g * env)[:, None] if np.ndim(g) else data * (g * env)[:, None]
        pan = _param_curve(clip.audio["pan"], local_t)
        if np.ndim(pan) or pan:
            data = stereo_pan(data, pan)
        out = np.zeros((N, 2), np.float32)
        out[i0:i0 + cnt] = data
        return out


def _resample(raw: np.ndarray, n: int, reverse: bool) -> np.ndarray:
    if len(raw) < 2:
        return np.zeros((n, 2), np.float32)
    if reverse:
        raw = raw[::-1]
    x = np.linspace(0, len(raw) - 1, n)
    xi = np.arange(len(raw))
    return np.stack([np.interp(x, xi, raw[:, 0]), np.interp(x, xi, raw[:, 1])], 1).astype(np.float32)
