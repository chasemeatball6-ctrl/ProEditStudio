"""Audio DSP: EQ, compressor, limiter, gate, noise reduction, voice enhancement.

All processors take float32 stereo arrays (N x 2) at 48 kHz and return the same shape.
"""
from __future__ import annotations

import math

import numpy as np
from scipy import signal
from scipy.ndimage import maximum_filter1d, minimum_filter1d

from ..core.model import make_param, new_id, param_value
from ..render.effects import P

SR = 48000


def db_to_gain(db):
    return np.power(10.0, np.asarray(db) / 20.0)


def gain_to_db(g):
    return 20 * np.log10(np.maximum(np.asarray(g), 1e-9))


# --- RBJ biquads -------------------------------------------------------------
def _biquad(kind, f0, q=0.707, gain_db=0.0, sr=SR):
    f0 = min(max(10.0, f0), sr * 0.45)
    A = 10 ** (gain_db / 40)
    w0 = 2 * math.pi * f0 / sr
    cw, sw = math.cos(w0), math.sin(w0)
    alpha = sw / (2 * q)
    if kind == "lowpass":
        b = [(1 - cw) / 2, 1 - cw, (1 - cw) / 2]; a = [1 + alpha, -2 * cw, 1 - alpha]
    elif kind == "highpass":
        b = [(1 + cw) / 2, -(1 + cw), (1 + cw) / 2]; a = [1 + alpha, -2 * cw, 1 - alpha]
    elif kind == "peak":
        b = [1 + alpha * A, -2 * cw, 1 - alpha * A]; a = [1 + alpha / A, -2 * cw, 1 - alpha / A]
    elif kind == "lowshelf":
        sq = 2 * math.sqrt(A) * alpha
        b = [A * ((A + 1) - (A - 1) * cw + sq), 2 * A * ((A - 1) - (A + 1) * cw), A * ((A + 1) - (A - 1) * cw - sq)]
        a = [(A + 1) + (A - 1) * cw + sq, -2 * ((A - 1) + (A + 1) * cw), (A + 1) + (A - 1) * cw - sq]
    elif kind == "highshelf":
        sq = 2 * math.sqrt(A) * alpha
        b = [A * ((A + 1) + (A - 1) * cw + sq), -2 * A * ((A - 1) + (A + 1) * cw), A * ((A + 1) + (A - 1) * cw - sq)]
        a = [(A + 1) - (A - 1) * cw + sq, 2 * ((A - 1) - (A + 1) * cw), (A + 1) - (A - 1) * cw - sq]
    else:
        raise ValueError(kind)
    b = np.array(b) / a[0]
    a = np.array(a) / a[0]
    return np.concatenate([b, a])[None, :]


def eq(x, low_gain=0.0, low_freq=120.0, mid_gain=0.0, mid_freq=1000.0, mid_q=1.0,
       high_gain=0.0, high_freq=8000.0, highpass=0.0, lowpass=0.0):
    sos = []
    if highpass and highpass > 10:
        sos.append(_biquad("highpass", highpass))
    if low_gain:
        sos.append(_biquad("lowshelf", low_freq, 0.707, low_gain))
    if mid_gain:
        sos.append(_biquad("peak", mid_freq, max(0.1, mid_q), mid_gain))
    if high_gain:
        sos.append(_biquad("highshelf", high_freq, 0.707, high_gain))
    if lowpass and lowpass > 10:
        sos.append(_biquad("lowpass", lowpass))
    if not sos:
        return x
    return signal.sosfilt(np.vstack(sos), x, axis=0).astype(np.float32)


def _one_pole(x, tau_s, sr=SR):
    if tau_s <= 0:
        return x
    a = math.exp(-1.0 / (tau_s * sr))
    return signal.lfilter([1 - a], [1, -a], x).astype(np.float32)


def compressor(x, threshold=-18.0, ratio=4.0, attack=0.01, release=0.15, makeup=0.0, knee=6.0):
    lvl = np.abs(x).max(axis=1)
    # peak hold for attack window, then smooth with release
    win = max(1, int(attack * SR))
    env = maximum_filter1d(lvl, win)
    env = _one_pole(env, release * 0.5)
    env_db = gain_to_db(env)
    over = env_db - threshold
    gr = np.where(over <= -knee / 2, 0.0,
                  np.where(over >= knee / 2, over * (1 - 1 / ratio),
                           (1 - 1 / ratio) * (over + knee / 2) ** 2 / (2 * max(knee, 1e-3))))
    g = db_to_gain(-gr + makeup).astype(np.float32)
    return x * g[:, None]


def limiter(x, ceiling=-1.0, release=0.05):
    c = db_to_gain(ceiling)
    lvl = np.abs(x).max(axis=1)
    g = np.minimum(1.0, c / np.maximum(lvl, 1e-9))
    look = int(0.003 * SR)
    g = minimum_filter1d(g, look * 2 + 1)
    g = np.minimum(g, _one_pole(g, release))
    y = x * g[:, None].astype(np.float32)
    return np.clip(y, -c, c).astype(np.float32)


def noise_gate(x, threshold=-45.0, attack=0.005, release=0.12, floor=-60.0):
    lvl = maximum_filter1d(np.abs(x).max(axis=1), int(0.01 * SR))
    open_ = (gain_to_db(lvl) > threshold).astype(np.float32)
    g = _one_pole(open_, release)
    g = np.maximum(g, _one_pole(open_, attack))
    fl = db_to_gain(floor)
    return x * (fl + (1 - fl) * np.clip(g, 0, 1))[:, None]


def noise_reduction(x, amount=0.8, sensitivity=1.5, noise_profile=None):
    """Spectral gating. noise_profile: per-bin magnitude (n_fft/2+1) or None to estimate."""
    nper = 2048
    if len(x) < nper:
        return x
    out = np.empty_like(x)
    for ch in range(x.shape[1]):
        f, t, Z = signal.stft(x[:, ch], fs=SR, nperseg=nper, noverlap=nper * 3 // 4)
        mag = np.abs(Z)
        if noise_profile is not None:
            noise = noise_profile[:, None]
        else:
            noise = np.percentile(mag, 15, axis=1, keepdims=True)
        thresh = noise * sensitivity * 1.5
        mask = np.clip((mag - thresh) / np.maximum(thresh, 1e-9), 0, 1)
        # smooth mask over time/frequency to avoid musical noise
        mask = signal.convolve2d(mask, np.ones((3, 5)) / 15, mode="same", boundary="symm")
        gain = (1 - amount) + amount * mask
        _, y = signal.istft(Z * gain, fs=SR, nperseg=nper, noverlap=nper * 3 // 4)
        n = len(x)
        y = y[:n]
        if len(y) < n:
            y = np.pad(y, (0, n - len(y)))
        out[:, ch] = y
    return out.astype(np.float32)


def estimate_noise_profile(x, nper=2048):
    """Noise profile from the quietest 10% of frames of a mono-mixed signal."""
    mono = x.mean(axis=1) if x.ndim == 2 else x
    f, t, Z = signal.stft(mono, fs=SR, nperseg=nper, noverlap=nper * 3 // 4)
    mag = np.abs(Z)
    energy = mag.sum(axis=0)
    idx = np.argsort(energy)[:max(1, len(energy) // 10)]
    return mag[:, idx].mean(axis=1)


def voice_enhance(x, amount=1.0):
    y = eq(x, highpass=85, low_gain=-2 * amount, low_freq=200, mid_gain=-2.5 * amount, mid_freq=320,
           mid_q=1.2, high_gain=4 * amount, high_freq=3500)
    y = compressor(y, threshold=-24, ratio=3, attack=0.005, release=0.12, makeup=4 * amount)
    return limiter(y, -1.0)


def voice_isolation(x, amount=1.0):
    y = eq(x, highpass=100, lowpass=9000)
    y = noise_reduction(y, amount=min(1.0, 0.7 + 0.3 * amount), sensitivity=2.0)
    y = noise_gate(y, threshold=-50, floor=-40 * amount)
    return y


def stereo_pan(x, pan):
    """Constant-power pan; pan may be scalar or per-sample array in -1..1."""
    pan = np.clip(pan, -1, 1)
    ang = (pan + 1) * math.pi / 4
    l = np.cos(ang) * math.sqrt(2)
    r = np.sin(ang) * math.sqrt(2)
    if np.ndim(pan) == 0:
        return x * np.array([min(1, l), min(1, r)], np.float32)
    return x * np.stack([np.minimum(1, l), np.minimum(1, r)], 1).astype(np.float32)


# ---------------------------------------------------------------------------
# Audio effect registry (clip/track effects)
# ---------------------------------------------------------------------------
AUDIO_EFFECTS = {
    "eq": ("Equalizer (5-band)", [
        P("highpass", "Low cut (Hz, 0=off)", default=0.0, min=0, max=1000, step=5),
        P("low_gain", "Low shelf (dB)", default=0.0, min=-24, max=24, step=0.5),
        P("low_freq", "Low freq (Hz)", default=120.0, min=30, max=500, step=5),
        P("mid_gain", "Mid (dB)", default=0.0, min=-24, max=24, step=0.5),
        P("mid_freq", "Mid freq (Hz)", default=1000.0, min=100, max=8000, step=10),
        P("mid_q", "Mid Q", default=1.0, min=0.1, max=10, step=0.1),
        P("high_gain", "High shelf (dB)", default=0.0, min=-24, max=24, step=0.5),
        P("high_freq", "High freq (Hz)", default=8000.0, min=1000, max=18000, step=100),
        P("lowpass", "High cut (Hz, 0=off)", default=0.0, min=0, max=20000, step=100)]),
    "compressor": ("Compressor", [
        P("threshold", "Threshold (dB)", default=-18.0, min=-60, max=0, step=0.5),
        P("ratio", "Ratio", default=4.0, min=1, max=20, step=0.1),
        P("attack", "Attack (s)", default=0.01, min=0.001, max=0.2, step=0.001),
        P("release", "Release (s)", default=0.15, min=0.01, max=2, step=0.01),
        P("makeup", "Makeup gain (dB)", default=0.0, min=0, max=24, step=0.5)]),
    "limiter": ("Limiter", [P("ceiling", "Ceiling (dB)", default=-1.0, min=-20, max=0, step=0.1),
                            P("release", "Release (s)", default=0.05, min=0.005, max=1, step=0.005)]),
    "noise_gate": ("Noise Gate", [P("threshold", "Threshold (dB)", default=-45.0, min=-80, max=0, step=0.5),
                                  P("floor", "Floor (dB)", default=-60.0, min=-90, max=0, step=1)]),
    "noise_reduction": ("Noise Reduction", [P("amount", "Amount", default=0.8, min=0, max=1),
                                            P("sensitivity", "Sensitivity", default=1.5, min=0.5, max=4)]),
    "voice_enhance": ("Voice Enhance", [P("amount", "Amount", default=1.0, min=0, max=2)]),
    "voice_isolation": ("Voice Isolation", [P("amount", "Amount", default=1.0, min=0, max=1)]),
    "gain": ("Gain", [P("gain", "Gain (dB)", default=0.0, min=-40, max=24, step=0.5)]),
}


def create_audio_effect(eid: str, overrides=None) -> dict:
    name, params = AUDIO_EFFECTS[eid]
    vals = {}
    for p in params:
        v = (overrides or {}).get(p.name, p.default)
        vals[p.name] = make_param(v) if p.keyframable else v
    return {"id": new_id(), "type": eid, "enabled": True, "params": vals}


def apply_audio_effects(x: np.ndarray, effects: list, t: float = 0.0) -> np.ndarray:
    for e in effects:
        if not e.get("enabled", True) or e["type"] not in AUDIO_EFFECTS:
            continue
        p = {k: param_value(v, t) for k, v in e["params"].items()}
        typ = e["type"]
        try:
            if typ == "eq":
                x = eq(x, **p)
            elif typ == "compressor":
                x = compressor(x, **p)
            elif typ == "limiter":
                x = limiter(x, **p)
            elif typ == "noise_gate":
                x = noise_gate(x, threshold=p["threshold"], floor=p["floor"])
            elif typ == "noise_reduction":
                x = noise_reduction(x, p["amount"], p["sensitivity"])
            elif typ == "voice_enhance":
                x = voice_enhance(x, p["amount"])
            elif typ == "voice_isolation":
                x = voice_isolation(x, p["amount"])
            elif typ == "gain":
                x = x * float(db_to_gain(p["gain"]))
        except Exception:
            import logging
            logging.getLogger("proedit").exception("audio effect %s failed", typ)
    return x.astype(np.float32, copy=False)
