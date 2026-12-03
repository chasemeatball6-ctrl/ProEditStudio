"""AI person/background segmentation with ONNX Runtime (CUDA when available)."""
from __future__ import annotations

import logging
import threading

import cv2
import numpy as np

from . import model_manager

log = logging.getLogger("proedit")
_sessions: dict = {}
_lock = threading.Lock()


def _session(key: str):
    with _lock:
        if key in _sessions:
            return _sessions[key]
        if not model_manager.is_installed(key):
            _sessions[key] = None
            return None
        import onnxruntime as ort
        providers = [p for p in ("CUDAExecutionProvider", "DmlExecutionProvider", "CPUExecutionProvider")
                     if p in ort.get_available_providers()]
        try:
            s = ort.InferenceSession(str(model_manager.model_path(key)), providers=providers)
        except Exception as e:
            log.warning("ONNX session failed (%s), using CPU", e)
            s = ort.InferenceSession(str(model_manager.model_path(key)), providers=["CPUExecutionProvider"])
        _sessions[key] = s
        return s


def reset():
    with _lock:
        _sessions.clear()


def person_mask(rgb: np.ndarray, key: str = "u2net_human_seg") -> np.ndarray | None:
    """rgb float32 HxWx3 (0..1) -> mask float32 HxW (1 = foreground) or None if no model."""
    sess = _session(key)
    if sess is None and key != "u2netp":
        sess = _session("u2netp")
    if sess is None:
        return None
    h, w = rgb.shape[:2]
    x = cv2.resize(rgb, (320, 320), interpolation=cv2.INTER_AREA)
    x = x / max(float(x.max()), 1e-6)
    x = (x - np.array([0.485, 0.456, 0.406], np.float32)) / np.array([0.229, 0.224, 0.225], np.float32)
    x = x.transpose(2, 0, 1)[None].astype(np.float32)
    inp = sess.get_inputs()[0].name
    out = sess.run(None, {inp: x})[0][0, 0]
    mn, mx = out.min(), out.max()
    out = (out - mn) / max(mx - mn, 1e-6)
    return cv2.resize(out.astype(np.float32), (w, h), interpolation=cv2.INTER_LINEAR)
