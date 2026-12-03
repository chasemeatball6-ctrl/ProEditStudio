"""Transitions between an outgoing layer (A) and incoming layer (B).

A layer is (rgb HxWx3 float32, alpha HxW float32) in output-frame space.
"""
from __future__ import annotations

import cv2
import numpy as np

TRANSITIONS = {
    "cross_dissolve": "Cross Dissolve",
    "dip_black": "Dip to Black",
    "dip_white": "Dip to White",
    "wipe_left": "Wipe Left",
    "wipe_right": "Wipe Right",
    "wipe_up": "Wipe Up",
    "wipe_down": "Wipe Down",
    "slide_left": "Slide Left",
    "slide_right": "Slide Right",
    "push_left": "Push Left",
    "zoom_in": "Zoom In",
    "circle_reveal": "Circle Reveal",
    "blur_dissolve": "Blur Dissolve",
    "flash": "Flash",
}


def _smooth(p):
    return p * p * (3 - 2 * p)


def _mix(a, b, m):
    """m: HxW or scalar weight of B."""
    ra, aa = a
    rb, ab = b
    if np.isscalar(m):
        alpha = aa * (1 - m) + ab * m
        num = ra * (aa * (1 - m))[..., None] + rb * (ab * m)[..., None]
    else:
        alpha = aa * (1 - m) + ab * m
        num = ra * (aa * (1 - m))[..., None] + rb * (ab * m)[..., None]
    rgb = num / np.maximum(alpha, 1e-5)[..., None]
    return rgb.astype(np.float32), alpha.astype(np.float32)


def _shift(layer, dx, dy):
    rgb, a = layer
    h, w = a.shape
    M = np.float32([[1, 0, dx], [0, 1, dy]])
    return (cv2.warpAffine(rgb, M, (w, h)), cv2.warpAffine(a, M, (w, h)))


def apply_transition(kind: str, A, B, p: float):
    p = float(np.clip(p, 0, 1))
    h, w = B[1].shape
    if kind == "cross_dissolve":
        return _mix(A, B, p)
    if kind in ("dip_black", "dip_white"):
        c = 0.0 if kind == "dip_black" else 1.0
        if p < 0.5:
            rgb, a = A
            k = p * 2
        else:
            rgb, a = B
            k = (1 - p) * 2
        rgb = rgb * (1 - k) + c * k
        # dip fills the frame
        a = a * (1 - k) + k
        return rgb.astype(np.float32), a.astype(np.float32)
    if kind == "flash":
        base = _mix(A, B, 1.0 if p > 0.5 else 0.0)
        k = 1 - abs(p - 0.5) * 2
        return np.clip(base[0] + k * 0.9, 0, 1), base[1]
    if kind.startswith("wipe_"):
        sp = _smooth(p)
        if kind == "wipe_left":
            m = (np.arange(w) >= w * (1 - sp)).astype(np.float32)[None, :].repeat(h, 0)
        elif kind == "wipe_right":
            m = (np.arange(w) < w * sp).astype(np.float32)[None, :].repeat(h, 0)
        elif kind == "wipe_up":
            m = (np.arange(h) >= h * (1 - sp)).astype(np.float32)[:, None].repeat(w, 1)
        else:
            m = (np.arange(h) < h * sp).astype(np.float32)[:, None].repeat(w, 1)
        m = cv2.GaussianBlur(m, (0, 0), max(1.0, w * 0.004))
        return _mix(A, B, m)
    if kind in ("slide_left", "slide_right"):
        sp = _smooth(p)
        d = (1 - sp) * w * (1 if kind == "slide_left" else -1)
        Bs = _shift(B, d, 0)
        return _over(Bs, A)
    if kind == "push_left":
        sp = _smooth(p)
        As = _shift(A, -sp * w, 0)
        Bs = _shift(B, (1 - sp) * w, 0)
        return _over(Bs, As)
    if kind == "zoom_in":
        sp = _smooth(p)
        s = 1 + sp * 0.6
        M = np.float32([[s, 0, (1 - s) * w / 2], [0, s, (1 - s) * h / 2]])
        Az = (cv2.warpAffine(A[0], M, (w, h)), cv2.warpAffine(A[1], M, (w, h)))
        return _mix(Az, B, sp)
    if kind == "circle_reveal":
        sp = _smooth(p)
        y, x = np.ogrid[0:h, 0:w]
        r = np.sqrt((x - w / 2) ** 2 + (y - h / 2) ** 2)
        R = sp * np.hypot(w, h) / 2
        m = np.clip((R - r) / max(2.0, w * 0.01), 0, 1).astype(np.float32)
        return _mix(A, B, m)
    if kind == "blur_dissolve":
        k = 1 - abs(p - 0.5) * 2
        mixed = _mix(A, B, _smooth(p))
        sig = k * w * 0.015
        if sig > 0.3:
            return cv2.GaussianBlur(mixed[0], (0, 0), sig), cv2.GaussianBlur(mixed[1], (0, 0), sig)
        return mixed
    return _mix(A, B, p)


def _over(top, bottom):
    rt, at = top
    rb, ab = bottom
    a = at + ab * (1 - at)
    rgb = (rt * at[..., None] + rb * (ab * (1 - at))[..., None]) / np.maximum(a, 1e-5)[..., None]
    return rgb.astype(np.float32), a.astype(np.float32)
