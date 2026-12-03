"""Video effects library.

Every effect works on float32 RGB (0..1, HxWx3) plus an alpha plane (HxW).
Effect parameters are declared in EFFECTS so the inspector can build editors
automatically; numeric params are keyframable.
"""
from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from typing import Callable

import cv2
import numpy as np

from ..core.model import make_param, new_id, param_value
from ..paths import app_data_dir


@dataclass
class P:
    name: str
    label: str
    type: str = "float"        # float | int | bool | color | choice | file
    default: object = 0.0
    min: float = 0.0
    max: float = 1.0
    step: float = 0.01
    choices: tuple = ()

    @property
    def keyframable(self):
        return self.type in ("float", "int")


@dataclass
class EffectSpec:
    id: str
    name: str
    category: str
    params: list
    fn: Callable
    description: str = ""
    pro: bool = False


EFFECTS: dict[str, EffectSpec] = {}


def effect(id, name, category, params, description="", pro=False):
    def deco(fn):
        EFFECTS[id] = EffectSpec(id, name, category, params, fn, description, pro)
        return fn
    return deco


def hex_to_rgb(h: str) -> np.ndarray:
    h = (h or "#000000").lstrip("#")
    if len(h) == 8:
        h = h[2:]
    try:
        return np.array([int(h[i:i + 2], 16) / 255.0 for i in (0, 2, 4)], np.float32)
    except ValueError:
        return np.zeros(3, np.float32)


def _k(r: float) -> int:
    r = max(1, int(round(r)))
    return r * 2 + 1


# ---------------------------------------------------------------------------
# Blur
# ---------------------------------------------------------------------------
@effect("gaussian_blur", "Gaussian Blur", "Blur",
        [P("radius", "Radius (px)", default=8.0, min=0, max=200, step=0.5)],
        "Smooth, soft blur.")
def _gaussian(rgb, a, p, ctx):
    r = p["radius"] * ctx["scale"]
    if r < 0.3:
        return rgb, a
    return cv2.GaussianBlur(rgb, (0, 0), r / 2.0 + 0.01), a


@effect("motion_blur", "Directional / Motion Blur", "Blur",
        [P("length", "Length (px)", default=20.0, min=0, max=300, step=1),
         P("angle", "Angle", default=0.0, min=-180, max=180, step=1)],
        "Streaks along a direction to simulate fast motion.")
def _motion_blur(rgb, a, p, ctx):
    L = int(round(p["length"] * ctx["scale"]))
    if L < 2:
        return rgb, a
    k = np.zeros((L, L), np.float32)
    k[L // 2, :] = 1.0
    M = cv2.getRotationMatrix2D(((L - 1) / 2, (L - 1) / 2), p["angle"], 1.0)
    k = cv2.warpAffine(k, M, (L, L))
    k /= max(k.sum(), 1e-6)
    return cv2.filter2D(rgb, -1, k, borderType=cv2.BORDER_REFLECT), a


@effect("zoom_blur", "Radial Zoom Blur", "Blur",
        [P("amount", "Amount", default=0.15, min=0, max=0.6),
         P("cx", "Center X %", default=50.0, min=0, max=100, step=1),
         P("cy", "Center Y %", default=50.0, min=0, max=100, step=1)])
def _zoom_blur(rgb, a, p, ctx):
    amt = p["amount"]
    if amt <= 0.001:
        return rgb, a
    h, w = rgb.shape[:2]
    cx, cy = p["cx"] / 100 * w, p["cy"] / 100 * h
    acc = np.zeros_like(rgb)
    n = 8
    for i in range(n):
        s = 1.0 + amt * i / n
        M = np.float32([[s, 0, cx - s * cx], [0, s, cy - s * cy]])
        acc += cv2.warpAffine(rgb, M, (w, h), borderMode=cv2.BORDER_REFLECT)
    return acc / n, a


# ---------------------------------------------------------------------------
# Stylize
# ---------------------------------------------------------------------------
@effect("glow", "Glow", "Stylize",
        [P("threshold", "Threshold", default=0.6, min=0, max=1),
         P("radius", "Radius (px)", default=25.0, min=1, max=200, step=1),
         P("intensity", "Intensity", default=1.0, min=0, max=4),
         P("color", "Tint", "color", "#FFFFFF")],
        "Bright areas bloom with a soft light.")
def _glow(rgb, a, p, ctx):
    lum = rgb.max(axis=2, keepdims=True)
    bright = rgb * np.clip((lum - p["threshold"]) / max(1e-3, 1 - p["threshold"]), 0, 1)
    r = max(0.5, p["radius"] * ctx["scale"])
    blur = cv2.GaussianBlur(bright, (0, 0), r / 2)
    out = rgb + blur * hex_to_rgb(p["color"]) * p["intensity"]
    return np.clip(out, 0, 1), a


@effect("sharpen", "Sharpen", "Stylize",
        [P("amount", "Amount", default=0.8, min=0, max=5),
         P("radius", "Radius", default=1.5, min=0.3, max=10, step=0.1)])
def _sharpen(rgb, a, p, ctx):
    blur = cv2.GaussianBlur(rgb, (0, 0), max(0.3, p["radius"] * ctx["scale"]))
    return np.clip(rgb + (rgb - blur) * p["amount"], 0, 1), a


@effect("film_grain", "Film Grain", "Stylize",
        [P("amount", "Amount", default=0.08, min=0, max=0.5),
         P("size", "Grain size", default=1.2, min=0.5, max=4),
         P("animated", "Animated", "bool", True),
         P("color", "Color grain", "bool", False)])
def _grain(rgb, a, p, ctx):
    h, w = rgb.shape[:2]
    seed = (ctx["frame"] if p["animated"] else 0) & 0xFFFFFFF
    rng = np.random.default_rng(seed)
    gs = max(0.5, p["size"])
    gh, gw = max(1, int(h / gs)), max(1, int(w / gs))
    ch = 3 if p["color"] else 1
    n = rng.standard_normal((gh, gw, ch)).astype(np.float32)
    n = cv2.resize(n, (w, h), interpolation=cv2.INTER_LINEAR)
    if n.ndim == 2:
        n = n[..., None]
    lum = rgb.mean(axis=2, keepdims=True)
    weight = 1.0 - np.abs(lum - 0.5) * 1.2  # grain strongest in mid-tones
    return np.clip(rgb + n * p["amount"] * weight, 0, 1), a


@effect("vignette", "Vignette", "Stylize",
        [P("amount", "Amount", default=0.5, min=-1, max=1),
         P("size", "Size", default=0.6, min=0.1, max=1.5),
         P("softness", "Softness", default=0.5, min=0.01, max=1),
         P("roundness", "Roundness", default=0.0, min=0, max=1)])
def _vignette(rgb, a, p, ctx):
    h, w = rgb.shape[:2]
    y, x = np.ogrid[-1:1:complex(0, h), -1:1:complex(0, w)]
    aspect = w / h
    xx = x * (1 - p["roundness"] + p["roundness"] * aspect) / 1.0
    d = np.sqrt(xx ** 2 + y ** 2).astype(np.float32)
    m = np.clip((d - p["size"]) / max(0.01, p["softness"]), 0, 1)
    m = m * m * (3 - 2 * m)
    if p["amount"] >= 0:
        out = rgb * (1 - m[..., None] * p["amount"])
    else:
        out = rgb + (1 - rgb) * m[..., None] * (-p["amount"])
    return out, a


@effect("glitch", "Digital Glitch", "Stylize",
        [P("intensity", "Intensity", default=0.5, min=0, max=1),
         P("block", "Block height (px)", default=24.0, min=2, max=200, step=1),
         P("rgb_split", "RGB split (px)", default=12.0, min=0, max=100, step=1),
         P("speed", "Change every N frames", "int", 2, 1, 30, 1)])
def _glitch(rgb, a, p, ctx):
    h, w = rgb.shape[:2]
    seed = ctx["frame"] // max(1, int(p["speed"])) + 7
    rng = np.random.default_rng(seed)
    out = rgb.copy()
    bh = max(2, int(p["block"] * ctx["scale"]))
    nblocks = int(p["intensity"] * 12)
    for _ in range(nblocks):
        y0 = rng.integers(0, max(1, h - bh))
        hh = rng.integers(bh // 2, bh * 2)
        shift = int(rng.integers(-w // 8, w // 8 + 1) * p["intensity"])
        out[y0:y0 + hh] = np.roll(out[y0:y0 + hh], shift, axis=1)
    s = int(p["rgb_split"] * ctx["scale"] * p["intensity"] * (0.5 + rng.random()))
    if s:
        out[..., 0] = np.roll(out[..., 0], s, axis=1)
        out[..., 2] = np.roll(out[..., 2], -s, axis=1)
    if p["intensity"] > 0.3 and rng.random() < p["intensity"] * 0.3:
        y0 = rng.integers(0, h)
        out[y0:y0 + 3] = rng.random(3)
    return out, a


@effect("chromatic_aberration", "Chromatic Aberration", "Lens",
        [P("amount", "Amount (px)", default=6.0, min=0, max=60, step=0.5),
         P("radial", "Radial (lens style)", "bool", True)])
def _chroma_ab(rgb, a, p, ctx):
    amt = p["amount"] * ctx["scale"]
    if amt < 0.2:
        return rgb, a
    h, w = rgb.shape[:2]
    out = rgb.copy()
    if p["radial"]:
        for ch, k in ((0, 1), (2, -1)):
            s = 1 + k * amt / max(w, h)
            M = np.float32([[s, 0, (1 - s) * w / 2], [0, s, (1 - s) * h / 2]])
            out[..., ch] = cv2.warpAffine(rgb[..., ch], M, (w, h), borderMode=cv2.BORDER_REFLECT)
    else:
        for ch, k in ((0, 1), (2, -1)):
            M = np.float32([[1, 0, k * amt], [0, 1, 0]])
            out[..., ch] = cv2.warpAffine(rgb[..., ch], M, (w, h), borderMode=cv2.BORDER_REFLECT)
    return out, a


@effect("light_leak", "Light Leak", "Lens",
        [P("intensity", "Intensity", default=0.6, min=0, max=1.5),
         P("color", "Color", "color", "#FF7A2E"),
         P("color2", "Second color", "color", "#FF2E9A"),
         P("position", "Position", default=0.2, min=0, max=1),
         P("drift", "Drift speed", default=0.15, min=0, max=2),
         P("size", "Size", default=0.7, min=0.1, max=2)],
        "Warm film-style light flare washing over the frame.")
def _light_leak(rgb, a, p, ctx):
    h, w = rgb.shape[:2]
    t = ctx["time"]
    y, x = np.mgrid[0:h, 0:w].astype(np.float32)
    x /= w
    y /= h
    cx = (p["position"] + p["drift"] * t * 0.3) % 1.4 - 0.2
    cy = 0.3 + 0.2 * math.sin(t * p["drift"] * 2)
    d1 = np.exp(-(((x - cx) ** 2) * 2 + (y - cy) ** 2 * 3) / (0.15 * p["size"] ** 2))
    d2 = np.exp(-(((x - cx - 0.25) ** 2) * 2 + (y - cy - 0.3) ** 2 * 3) / (0.25 * p["size"] ** 2))
    leak = d1[..., None] * hex_to_rgb(p["color"]) + d2[..., None] * hex_to_rgb(p["color2"]) * 0.7
    leak *= p["intensity"]
    return 1 - (1 - rgb) * (1 - np.clip(leak, 0, 1)), a   # screen blend


@effect("lens_distortion", "Lens Distortion", "Lens",
        [P("k", "Curvature (- pincushion / + barrel)", default=0.2, min=-1, max=1),
         P("zoom", "Zoom", default=1.0, min=0.5, max=2)])
def _lens(rgb, a, p, ctx):
    h, w = rgb.shape[:2]
    key = ("lens", w, h, round(p["k"], 3), round(p["zoom"], 3))
    maps = _MAP_CACHE.get(key)
    if maps is None:
        y, x = np.mgrid[0:h, 0:w].astype(np.float32)
        nx = (x - w / 2) / (w / 2)
        ny = (y - h / 2) / (w / 2)
        r2 = nx * nx + ny * ny
        f = (1 + p["k"] * r2) / p["zoom"]
        maps = ((nx * f * (w / 2) + w / 2).astype(np.float32), (ny * f * (w / 2) + h / 2).astype(np.float32))
        _cache_put(key, maps)
    out = cv2.remap(rgb, maps[0], maps[1], cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT)
    aa = cv2.remap(a, maps[0], maps[1], cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT)
    return out, aa


_MAP_CACHE: dict = {}


def _cache_put(k, v):
    if len(_MAP_CACHE) > 16:
        _MAP_CACHE.clear()
    _MAP_CACHE[k] = v


# ---------------------------------------------------------------------------
# Distort
# ---------------------------------------------------------------------------
@effect("wave", "Wave Warp", "Distort",
        [P("amplitude", "Amplitude (px)", default=10.0, min=0, max=200, step=1),
         P("wavelength", "Wavelength (px)", default=120.0, min=4, max=2000, step=1),
         P("speed", "Speed", default=1.0, min=0, max=10),
         P("direction", "Direction", "choice", "horizontal", choices=("horizontal", "vertical"))])
def _wave(rgb, a, p, ctx):
    h, w = rgb.shape[:2]
    s = ctx["scale"]
    amp, wl = p["amplitude"] * s, max(1.0, p["wavelength"] * s)
    y, x = np.mgrid[0:h, 0:w].astype(np.float32)
    ph = ctx["time"] * p["speed"] * 2 * math.pi
    if p["direction"] == "horizontal":
        mx = x + amp * np.sin(2 * np.pi * y / wl + ph)
        my = y
    else:
        mx = x
        my = y + amp * np.sin(2 * np.pi * x / wl + ph)
    return (cv2.remap(rgb, mx, my, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT),
            cv2.remap(a, mx, my, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT))


@effect("swirl", "Twirl", "Distort",
        [P("angle", "Angle", default=90.0, min=-720, max=720, step=1),
         P("radius", "Radius %", default=50.0, min=1, max=150, step=1)])
def _swirl(rgb, a, p, ctx):
    h, w = rgb.shape[:2]
    y, x = np.mgrid[0:h, 0:w].astype(np.float32)
    dx, dy = x - w / 2, y - h / 2
    r = np.sqrt(dx * dx + dy * dy)
    R = p["radius"] / 100 * min(w, h)
    t = np.clip(1 - r / R, 0, 1)
    ang = np.radians(p["angle"]) * t * t
    c, s_ = np.cos(ang), np.sin(ang)
    mx = (dx * c - dy * s_ + w / 2).astype(np.float32)
    my = (dx * s_ + dy * c + h / 2).astype(np.float32)
    return (cv2.remap(rgb, mx, my, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT),
            cv2.remap(a, mx, my, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT))


@effect("pixelate", "Pixelate / Mosaic", "Distort",
        [P("size", "Block size (px)", default=16.0, min=1, max=200, step=1)])
def _pixelate(rgb, a, p, ctx):
    h, w = rgb.shape[:2]
    b = max(1, int(p["size"] * ctx["scale"]))
    if b <= 1:
        return rgb, a
    small = cv2.resize(rgb, (max(1, w // b), max(1, h // b)), interpolation=cv2.INTER_AREA)
    return cv2.resize(small, (w, h), interpolation=cv2.INTER_NEAREST), a


@effect("mirror", "Mirror", "Distort",
        [P("mode", "Mode", "choice", "left-to-right", choices=("left-to-right", "right-to-left", "top-to-bottom", "bottom-to-top"))])
def _mirror(rgb, a, p, ctx):
    h, w = rgb.shape[:2]
    out, aa = rgb.copy(), a.copy()
    m = p["mode"]
    if m == "left-to-right":
        out[:, w - w // 2:] = rgb[:, :w // 2][:, ::-1]; aa[:, w - w // 2:] = a[:, :w // 2][:, ::-1]
    elif m == "right-to-left":
        out[:, :w // 2] = rgb[:, w - w // 2:][:, ::-1]; aa[:, :w // 2] = a[:, w - w // 2:][:, ::-1]
    elif m == "top-to-bottom":
        out[h - h // 2:] = rgb[:h // 2][::-1]; aa[h - h // 2:] = a[:h // 2][::-1]
    else:
        out[:h // 2] = rgb[h - h // 2:][::-1]; aa[:h // 2] = a[h - h // 2:][::-1]
    return out, aa


# ---------------------------------------------------------------------------
# Color
# ---------------------------------------------------------------------------
def _luma(rgb):
    return rgb[..., 0] * 0.2126 + rgb[..., 1] * 0.7152 + rgb[..., 2] * 0.0722


@effect("color_correct", "Basic Color Correction", "Color",
        [P("exposure", "Exposure (stops)", default=0.0, min=-4, max=4),
         P("contrast", "Contrast", default=0.0, min=-1, max=1),
         P("brightness", "Brightness", default=0.0, min=-1, max=1),
         P("highlights", "Highlights", default=0.0, min=-1, max=1),
         P("shadows", "Shadows", default=0.0, min=-1, max=1),
         P("saturation", "Saturation", default=1.0, min=0, max=3),
         P("vibrance", "Vibrance", default=0.0, min=-1, max=1),
         P("temperature", "Temperature", default=0.0, min=-1, max=1),
         P("tint", "Tint", default=0.0, min=-1, max=1)],
        "Exposure, contrast, white balance and saturation.")
def _color_correct(rgb, a, p, ctx):
    x = rgb * (2.0 ** p["exposure"])
    t, tn = p["temperature"], p["tint"]
    if t or tn:
        x = x * np.array([1 + 0.25 * t, 1 - 0.2 * tn, 1 - 0.25 * t], np.float32)
    if p["brightness"]:
        x = x + p["brightness"] * 0.5
    if p["contrast"]:
        c = 1 + p["contrast"]
        x = (x - 0.5) * c + 0.5
    if p["highlights"] or p["shadows"]:
        l = np.clip(_luma(x), 0, 1)[..., None]
        x = x + p["highlights"] * 0.4 * (l ** 2)
        x = x + p["shadows"] * 0.4 * ((1 - l) ** 2)
    if p["saturation"] != 1.0 or p["vibrance"]:
        l = _luma(x)[..., None]
        sat = p["saturation"]
        if p["vibrance"]:
            cur = x.max(axis=2, keepdims=True) - x.min(axis=2, keepdims=True)
            sat = sat * (1 + p["vibrance"] * (1 - np.clip(cur, 0, 1)))
        x = l + (x - l) * sat
    return np.clip(x, 0, 1), a


@effect("color_wheels", "Color Wheels (Lift / Gamma / Gain)", "Color",
        [P("lift_r", "Lift R", default=0.0, min=-0.5, max=0.5), P("lift_g", "Lift G", default=0.0, min=-0.5, max=0.5),
         P("lift_b", "Lift B", default=0.0, min=-0.5, max=0.5),
         P("gamma_r", "Gamma R", default=1.0, min=0.2, max=3), P("gamma_g", "Gamma G", default=1.0, min=0.2, max=3),
         P("gamma_b", "Gamma B", default=1.0, min=0.2, max=3),
         P("gain_r", "Gain R", default=1.0, min=0, max=3), P("gain_g", "Gain G", default=1.0, min=0, max=3),
         P("gain_b", "Gain B", default=1.0, min=0, max=3)],
        "Professional three-way colour grading.", pro=True)
def _wheels(rgb, a, p, ctx):
    lift = np.array([p["lift_r"], p["lift_g"], p["lift_b"]], np.float32)
    gamma = np.array([p["gamma_r"], p["gamma_g"], p["gamma_b"]], np.float32)
    gain = np.array([p["gain_r"], p["gain_g"], p["gain_b"]], np.float32)
    x = rgb * gain + lift * (1 - rgb)
    x = np.power(np.clip(x, 0, 1), 1.0 / np.maximum(gamma, 1e-3))
    return x, a


@effect("levels", "Levels", "Color",
        [P("in_black", "Input black", default=0.0, min=0, max=1),
         P("in_white", "Input white", default=1.0, min=0, max=1),
         P("gamma", "Gamma", default=1.0, min=0.1, max=5),
         P("out_black", "Output black", default=0.0, min=0, max=1),
         P("out_white", "Output white", default=1.0, min=0, max=1)], pro=True)
def _levels(rgb, a, p, ctx):
    x = np.clip((rgb - p["in_black"]) / max(1e-4, p["in_white"] - p["in_black"]), 0, 1)
    x = np.power(x, 1.0 / max(p["gamma"], 1e-3))
    return p["out_black"] + x * (p["out_white"] - p["out_black"]), a


@effect("hue_shift", "Hue / Saturation", "Color",
        [P("hue", "Hue shift (deg)", default=0.0, min=-180, max=180, step=1),
         P("saturation", "Saturation", default=1.0, min=0, max=3),
         P("lightness", "Lightness", default=0.0, min=-1, max=1)])
def _hue(rgb, a, p, ctx):
    hsv = cv2.cvtColor(np.clip(rgb, 0, 1), cv2.COLOR_RGB2HSV)
    hsv[..., 0] = (hsv[..., 0] + p["hue"]) % 360
    hsv[..., 1] = np.clip(hsv[..., 1] * p["saturation"], 0, 1)
    out = cv2.cvtColor(hsv, cv2.COLOR_HSV2RGB)
    if p["lightness"]:
        out = out + (1 - out) * p["lightness"] if p["lightness"] > 0 else out * (1 + p["lightness"])
    return out, a


@effect("lut", "LUT (.cube)", "Color",
        [P("file", "LUT file", "file", ""), P("strength", "Strength", default=1.0, min=0, max=1)],
        "Apply a 3D look-up table (.cube).")
def _lut(rgb, a, p, ctx):
    if not p["file"]:
        return rgb, a
    from .lut import load_cube, apply_lut
    try:
        lut = load_cube(p["file"])
    except Exception:
        return rgb, a
    return apply_lut(rgb, lut, p["strength"]), a


@effect("black_white", "Black & White", "Color",
        [P("amount", "Amount", default=1.0, min=0, max=1),
         P("tint", "Tint color", "color", "#FFFFFF")])
def _bw(rgb, a, p, ctx):
    l = _luma(rgb)[..., None] * hex_to_rgb(p["tint"])
    return rgb + (l - rgb) * p["amount"], a


@effect("sepia", "Sepia / Vintage", "Color", [P("amount", "Amount", default=0.8, min=0, max=1)])
def _sepia(rgb, a, p, ctx):
    m = np.array([[0.393, 0.769, 0.189], [0.349, 0.686, 0.168], [0.272, 0.534, 0.131]], np.float32)
    s = np.clip(rgb @ m.T, 0, 1)
    return rgb + (s - rgb) * p["amount"], a


@effect("invert", "Invert", "Color", [P("amount", "Amount", default=1.0, min=0, max=1)])
def _invert(rgb, a, p, ctx):
    return rgb + ((1 - rgb) - rgb) * p["amount"], a


@effect("posterize", "Posterize", "Color", [P("levels", "Levels", "int", 6, 2, 32, 1)])
def _posterize(rgb, a, p, ctx):
    n = max(2, int(p["levels"]))
    return np.round(rgb * (n - 1)) / (n - 1), a


@effect("duotone", "Duotone", "Color",
        [P("shadow", "Shadow color", "color", "#1B0A4A"), P("highlight", "Highlight color", "color", "#3DE1FF"),
         P("amount", "Amount", default=1.0, min=0, max=1)])
def _duotone(rgb, a, p, ctx):
    l = _luma(rgb)[..., None]
    d = hex_to_rgb(p["shadow"]) * (1 - l) + hex_to_rgb(p["highlight"]) * l
    return rgb + (d - rgb) * p["amount"], a


# ---------------------------------------------------------------------------
# Keying & masking
# ---------------------------------------------------------------------------
@effect("chroma_key", "Chroma Key (Green Screen)", "Keying",
        [P("key_color", "Key color", "color", "#00FF00"),
         P("tolerance", "Tolerance", default=0.35, min=0, max=1),
         P("softness", "Edge softness", default=0.12, min=0, max=1),
         P("spill", "Spill suppression", default=0.6, min=0, max=1),
         P("choke", "Choke (px)", default=0.0, min=-10, max=10, step=0.5)],
        "Remove a green/blue screen background.")
def _chroma(rgb, a, p, ctx):
    # Brightness-independent keying: how strongly the key's dominant channel
    # exceeds the other two, relative to the pixel's own brightness.
    key = hex_to_rgb(p["key_color"])
    dom = int(np.argmax(key))
    o1, o2 = [i for i in range(3) if i != dom]
    key_ratio = (key[dom] - max(key[o1], key[o2])) / max(key[dom], 0.02)
    key_ratio = max(0.15, float(key_ratio))
    e = rgb[..., dom] - np.maximum(rgb[..., o1], rgb[..., o2])
    ratio = e / np.maximum(rgb[..., dom], 0.02)
    ratio = ratio * np.clip(rgb[..., dom] / 0.08, 0, 1)        # ignore near-black noise
    thr = key_ratio * (1.0 - p["tolerance"])
    soft = max(1e-3, p["softness"] * key_ratio)
    m = np.clip((thr - ratio) / soft + 0.0, 0, 1).astype(np.float32)
    ch = p["choke"] * ctx["scale"]
    if abs(ch) >= 0.5:
        k = np.ones((_k(abs(ch) / 2), _k(abs(ch) / 2)), np.uint8)
        m = cv2.erode(m, k) if ch > 0 else cv2.dilate(m, k)
    out = rgb
    if p["spill"] > 0:
        dom = int(np.argmax(key))
        others = [i for i in range(3) if i != dom]
        lim = (rgb[..., others[0]] + rgb[..., others[1]]) / 2
        out = rgb.copy()
        excess = np.maximum(rgb[..., dom] - lim, 0)
        out[..., dom] = rgb[..., dom] - excess * p["spill"]
    return out, a * m


@effect("luma_key", "Luma Key", "Keying",
        [P("threshold", "Threshold", default=0.1, min=0, max=1),
         P("softness", "Softness", default=0.05, min=0, max=1),
         P("invert", "Key out bright areas", "bool", False)])
def _luma_key(rgb, a, p, ctx):
    l = _luma(rgb)
    m = np.clip((l - p["threshold"]) / max(1e-3, p["softness"]), 0, 1)
    if p["invert"]:
        m = 1 - m
    return rgb, a * m.astype(np.float32)


@effect("mask", "Shape Mask", "Keying",
        [P("shape", "Shape", "choice", "ellipse", choices=("ellipse", "rectangle")),
         P("cx", "Center X %", default=50.0, min=-50, max=150, step=0.5),
         P("cy", "Center Y %", default=50.0, min=-50, max=150, step=0.5),
         P("w", "Width %", default=50.0, min=0, max=200, step=0.5),
         P("h", "Height %", default=50.0, min=0, max=200, step=0.5),
         P("rotation", "Rotation", default=0.0, min=-180, max=180, step=1),
         P("feather", "Feather (px)", default=20.0, min=0, max=300, step=1),
         P("invert", "Invert", "bool", False)],
        "Reveal or hide an area. Keyframe / motion-track the centre to follow objects.")
def _mask(rgb, a, p, ctx):
    h, w = rgb.shape[:2]
    m = np.zeros((h, w), np.float32)
    c = (p["cx"] / 100 * w, p["cy"] / 100 * h)
    ax = (max(0.5, p["w"] / 200 * w), max(0.5, p["h"] / 200 * h))
    if p["shape"] == "ellipse":
        cv2.ellipse(m, (c, (ax[0] * 2, ax[1] * 2), p["rotation"]), 1.0, -1, cv2.LINE_AA)
    else:
        box = cv2.boxPoints((c, (ax[0] * 2, ax[1] * 2), p["rotation"]))
        cv2.fillPoly(m, [np.round(box).astype(np.int32)], 1.0, cv2.LINE_AA)
    f = p["feather"] * ctx["scale"]
    if f > 0.5:
        m = cv2.GaussianBlur(m, (0, 0), f / 2)
    if p["invert"]:
        m = 1 - m
    return rgb, a * m


@effect("ai_bg_removal", "AI Background Removal", "Keying",
        [P("threshold", "Threshold", default=0.5, min=0, max=1),
         P("softness", "Edge softness", default=0.2, min=0, max=1),
         P("model", "Model", "choice", "u2net_human_seg", choices=("u2net_human_seg", "u2netp"))],
        "Removes the background around people using a local AI model (Model Manager).")
def _ai_bg(rgb, a, p, ctx):
    from ..ai.segmentation import person_mask
    m = person_mask(rgb, p["model"])
    if m is None:
        return rgb, a
    lo = p["threshold"] - p["softness"] / 2
    m = np.clip((m - lo) / max(1e-3, p["softness"]), 0, 1).astype(np.float32)
    return rgb, a * m


@effect("drop_shadow", "Drop Shadow", "Stylize",
        [P("distance", "Distance (px)", default=12.0, min=0, max=200, step=1),
         P("angle", "Angle", default=135.0, min=-180, max=180, step=1),
         P("softness", "Softness (px)", default=12.0, min=0, max=100, step=1),
         P("opacity", "Opacity", default=0.6, min=0, max=1),
         P("color", "Color", "color", "#000000")])
def _shadow(rgb, a, p, ctx):
    h, w = a.shape
    d = p["distance"] * ctx["scale"]
    dx, dy = d * math.cos(math.radians(p["angle"])), d * math.sin(math.radians(p["angle"]))
    M = np.float32([[1, 0, dx], [0, 1, dy]])
    sh = cv2.warpAffine(a, M, (w, h))
    if p["softness"] > 0:
        sh = cv2.GaussianBlur(sh, (0, 0), max(0.3, p["softness"] * ctx["scale"] / 2))
    sh = sh * p["opacity"]
    out_a = a + sh * (1 - a)
    col = hex_to_rgb(p["color"])
    out_rgb = (rgb * a[..., None] + col * (sh * (1 - a))[..., None]) / np.maximum(out_a, 1e-4)[..., None]
    return out_rgb, out_a


# ---------------------------------------------------------------------------
# Effect instances & presets
# ---------------------------------------------------------------------------
def create_effect(effect_id: str, overrides: dict | None = None) -> dict:
    spec = EFFECTS[effect_id]
    params = {}
    for prm in spec.params:
        val = (overrides or {}).get(prm.name, prm.default)
        params[prm.name] = make_param(val) if prm.keyframable else val
    return {"id": new_id(), "type": effect_id, "enabled": True, "params": params}


def evaluate_params(eff: dict, t: float) -> dict:
    spec = EFFECTS[eff["type"]]
    out = {}
    for prm in spec.params:
        raw = eff["params"].get(prm.name, prm.default)
        v = param_value(raw, t)
        if prm.type == "int":
            v = int(round(v))
        out[prm.name] = v
    return out


def apply_effects(rgb, alpha, effects: list, ctx: dict):
    for eff in effects:
        if not eff.get("enabled", True) or eff.get("type") not in EFFECTS:
            continue
        spec = EFFECTS[eff["type"]]
        try:
            rgb, alpha = spec.fn(rgb, alpha, evaluate_params(eff, ctx["time"]), ctx)
            rgb = rgb.astype(np.float32, copy=False)
            alpha = alpha.astype(np.float32, copy=False)
        except Exception as e:  # a broken effect must never crash rendering
            import logging
            logging.getLogger("proedit").exception("Effect %s failed: %s", eff["type"], e)
    return rgb, alpha


# One-click looks used by Easy Mode and the effects panel
LOOKS = {
    "Cinematic": [("color_correct", {"contrast": 0.15, "saturation": 0.9, "temperature": 0.08}),
                  ("duotone", {"shadow": "#0B2A3A", "highlight": "#FFC98A", "amount": 0.18}),
                  ("vignette", {"amount": 0.35})],
    "Vintage Film": [("sepia", {"amount": 0.35}), ("film_grain", {"amount": 0.07}),
                     ("vignette", {"amount": 0.5}), ("color_correct", {"contrast": -0.1})],
    "Vivid": [("color_correct", {"saturation": 1.35, "vibrance": 0.3, "contrast": 0.1})],
    "Black & White": [("black_white", {}), ("color_correct", {"contrast": 0.2})],
    "Dreamy Glow": [("glow", {"threshold": 0.5, "radius": 40, "intensity": 0.7}),
                    ("color_correct", {"brightness": 0.03, "saturation": 1.1})],
    "Cyberpunk": [("duotone", {"shadow": "#2A0055", "highlight": "#00E5FF", "amount": 0.45}),
                  ("glow", {"threshold": 0.65, "radius": 20}), ("chromatic_aberration", {"amount": 4})],
    "Glitch": [("glitch", {"intensity": 0.6}), ("chromatic_aberration", {"amount": 8})],
    "Warm Sunset": [("color_correct", {"temperature": 0.35, "saturation": 1.15}),
                    ("light_leak", {"intensity": 0.35})],
    "Cool Teal": [("color_correct", {"temperature": -0.25, "tint": -0.05, "contrast": 0.1})],
}


def look_effects(name: str) -> list:
    return [create_effect(eid, ov) for eid, ov in LOOKS[name]]


def _presets_file():
    return app_data_dir() / "effect_presets.json"


def load_presets() -> dict:
    f = _presets_file()
    if f.exists():
        try:
            return json.loads(f.read_text(encoding="utf-8"))
        except Exception:
            return {}
    return {}


def save_preset(name: str, effects: list) -> None:
    d = load_presets()
    d[name] = effects
    _presets_file().write_text(json.dumps(d, indent=1), encoding="utf-8")


def delete_preset(name: str) -> None:
    d = load_presets()
    d.pop(name, None)
    _presets_file().write_text(json.dumps(d, indent=1), encoding="utf-8")


def instantiate_preset(effects: list) -> list:
    import copy
    out = copy.deepcopy(effects)
    for e in out:
        e["id"] = new_id()
    return out
