"""Local speech recognition with faster-whisper (CTranslate2; CUDA on NVIDIA GPUs).

No internet or paid API is used: models come from the Model Manager.
"""
from __future__ import annotations

import logging

import numpy as np
from scipy import signal

from . import model_manager

log = logging.getLogger("proedit")

LANGUAGES = {
    "": "Auto-detect", "en": "English", "es": "Spanish", "fr": "French", "de": "German", "it": "Italian",
    "pt": "Portuguese", "nl": "Dutch", "pl": "Polish", "ru": "Russian", "uk": "Ukrainian", "tr": "Turkish",
    "ar": "Arabic", "hi": "Hindi", "bn": "Bengali", "ur": "Urdu", "fa": "Persian", "he": "Hebrew",
    "ja": "Japanese", "ko": "Korean", "zh": "Chinese", "vi": "Vietnamese", "th": "Thai", "id": "Indonesian",
    "ms": "Malay", "tl": "Tagalog", "sv": "Swedish", "no": "Norwegian", "da": "Danish", "fi": "Finnish",
    "cs": "Czech", "el": "Greek", "hu": "Hungarian", "ro": "Romanian", "bg": "Bulgarian", "sr": "Serbian",
    "hr": "Croatian", "sk": "Slovak", "ta": "Tamil", "te": "Telugu", "sw": "Swahili",
}

_model_cache: dict = {}


def _load(key: str, device: str):
    from faster_whisper import WhisperModel
    ck = (key, device)
    if ck in _model_cache:
        return _model_cache[ck]
    path = str(model_manager.model_path(key))
    if device == "cuda":
        try:
            m = WhisperModel(path, device="cuda", compute_type="float16")
            _model_cache.clear()
            _model_cache[ck] = m
            return m
        except Exception as e:
            log.warning("CUDA Whisper unavailable (%s); falling back to CPU", e)
            device = "cpu"
            ck = (key, device)
    import os
    m = WhisperModel(path, device="cpu", compute_type="int8", cpu_threads=max(1, (os.cpu_count() or 4) - 1))
    _model_cache.clear()
    _model_cache[ck] = m
    return m


def to_16k_mono(stereo48k: np.ndarray) -> np.ndarray:
    mono = stereo48k.mean(axis=1) if stereo48k.ndim == 2 else stereo48k
    return signal.resample_poly(mono, 1, 3).astype(np.float32)


def transcribe(audio16k: np.ndarray, model_key: str, language: str = "", translate: bool = False,
               use_gpu: bool = True, progress=None, cancelled=lambda: False, offset: float = 0.0) -> dict:
    if not model_manager.is_installed(model_key):
        raise RuntimeError(f"Model '{model_key}' is not installed. Open AI > Model Manager to download it.")
    try:
        return _transcribe(audio16k, model_key, language, translate, "cuda" if use_gpu else "cpu",
                           progress, cancelled, offset)
    except RuntimeError as e:
        msg = str(e).lower()
        if use_gpu and any(k in msg for k in ("cuda", "cublas", "cudnn", "library", "dll")):
            log.warning("GPU transcription failed (%s); retrying on CPU", e)
            _model_cache.clear()
            return _transcribe(audio16k, model_key, language, translate, "cpu", progress, cancelled, offset)
        raise


def _transcribe(audio16k, model_key, language, translate, device, progress, cancelled, offset):
    model = _load(model_key, device)
    total = len(audio16k) / 16000.0
    segs_iter, info = model.transcribe(
        audio16k, language=language or None, task="translate" if translate else "transcribe",
        word_timestamps=True, vad_filter=True, vad_parameters={"min_silence_duration_ms": 400},
        beam_size=5, condition_on_previous_text=True)
    segments = []
    for s in segs_iter:
        if cancelled():
            raise RuntimeError("Transcription cancelled")
        words = [{"start": float(w.start) + offset, "end": float(w.end) + offset, "word": w.word.strip()}
                 for w in (s.words or []) if w.word.strip()]
        segments.append({"start": float(s.start) + offset, "end": float(s.end) + offset,
                         "text": s.text.strip(), "words": words, "speaker": ""})
        if progress and total > 0:
            progress(min(1.0, s.end / total))
    return {"language": info.language, "language_probability": info.language_probability,
            "segments": segments}


# ---------------------------------------------------------------------------
# Approximate speaker labelling (unsupervised clustering of voice features)
# ---------------------------------------------------------------------------
def _voice_features(audio16k: np.ndarray, start: float, end: float) -> np.ndarray | None:
    a = audio16k[int(start * 16000):int(end * 16000)]
    if len(a) < 4000:
        return None
    f, t, S = signal.stft(a, fs=16000, nperseg=512, noverlap=256)
    mag = np.abs(S) + 1e-8
    # 40 log-spaced bands between 80 Hz and 7.6 kHz
    edges = np.searchsorted(f, np.geomspace(80, 7600, 41))
    edges = np.maximum.accumulate(np.maximum(edges, np.arange(len(edges)) + edges[0]))
    edges = np.minimum(edges, len(f) - 1)
    bands = np.stack([mag[lo:max(hi, lo + 1)].mean(axis=0) for lo, hi in zip(edges[:-1], edges[1:])])
    logb = np.log(bands)
    energy = logb.mean(axis=0)
    voiced = energy > np.percentile(energy, 40)
    if voiced.sum() < 5:
        voiced[:] = True
    lb = logb[:, voiced]
    # cepstral-like decorrelation
    from scipy.fft import dct
    cep = dct(lb, axis=0, norm="ortho")[1:14]
    return np.concatenate([cep.mean(axis=1), cep.std(axis=1)])


def label_speakers(audio16k: np.ndarray, segments: list, n_speakers: int = 0, offset: float = 0.0) -> list:
    """Assign 'Speaker N' labels. n_speakers=0 -> estimate 1..4 automatically."""
    feats, idx = [], []
    for i, s in enumerate(segments):
        v = _voice_features(audio16k, s["start"] - offset, s["end"] - offset)
        if v is not None:
            feats.append(v)
            idx.append(i)
    if len(feats) < 2:
        for s in segments:
            s["speaker"] = "Speaker 1"
        return segments
    X = np.array(feats)
    X = (X - X.mean(0)) / (X.std(0) + 1e-6)

    def kmeans(k, iters=50, seed=0):
        rng = np.random.default_rng(seed)
        C = X[rng.choice(len(X), k, replace=False)]
        for _ in range(iters):
            d = ((X[:, None] - C[None]) ** 2).sum(-1)
            lab = d.argmin(1)
            newC = np.array([X[lab == j].mean(0) if (lab == j).any() else C[j] for j in range(k)])
            if np.allclose(newC, C):
                break
            C = newC
        inertia = ((X - C[lab]) ** 2).sum()
        return lab, inertia

    if n_speakers and n_speakers > 0:
        k = min(n_speakers, len(X))
        lab, _ = kmeans(k)
    else:
        best = None
        for k in range(1, min(4, len(X)) + 1):
            lab, inertia = kmeans(k)
            score = inertia * (1 + 0.35 * k)   # penalise extra speakers
            if best is None or score < best[0]:
                best = (score, lab)
        lab = best[1]
    # relabel in order of first appearance
    order = {}
    for l in lab:
        order.setdefault(int(l), len(order) + 1)
    for i, l in zip(idx, lab):
        segments[i]["speaker"] = f"Speaker {order[int(l)]}"
    last = "Speaker 1"
    for s in segments:
        if not s.get("speaker"):
            s["speaker"] = last
        last = s["speaker"]
    return segments
