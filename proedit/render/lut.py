"""3D LUT (.cube) loading and application."""
from __future__ import annotations

import threading

import numpy as np

_cache: dict = {}
_lock = threading.Lock()


def load_cube(path: str) -> np.ndarray:
    with _lock:
        if path in _cache:
            return _cache[path]
    size = 0
    dmin, dmax = np.zeros(3, np.float32), np.ones(3, np.float32)
    vals = []
    with open(path, "r", encoding="utf-8", errors="ignore") as f:
        for line in f:
            s = line.strip()
            if not s or s.startswith("#"):
                continue
            up = s.upper()
            if up.startswith("LUT_3D_SIZE"):
                size = int(s.split()[1])
            elif up.startswith("DOMAIN_MIN"):
                dmin = np.array([float(x) for x in s.split()[1:4]], np.float32)
            elif up.startswith("DOMAIN_MAX"):
                dmax = np.array([float(x) for x in s.split()[1:4]], np.float32)
            elif up.startswith(("TITLE", "LUT_1D", "LUT_3D_INPUT")):
                if up.startswith("LUT_1D_SIZE"):
                    raise ValueError("1D LUTs are not supported, use a 3D .cube")
                continue
            else:
                parts = s.split()
                if len(parts) == 3:
                    try:
                        vals.append([float(x) for x in parts])
                    except ValueError:
                        pass
    if size < 2 or len(vals) != size ** 3:
        raise ValueError(f"Invalid .cube file (size {size}, {len(vals)} entries)")
    # .cube: red changes fastest -> index [b][g][r]
    lut = np.array(vals, np.float32).reshape(size, size, size, 3)
    lut = (lut - dmin) / np.maximum(dmax - dmin, 1e-6)
    with _lock:
        _cache[path] = lut
    return lut


def apply_lut(rgb: np.ndarray, lut: np.ndarray, strength: float = 1.0) -> np.ndarray:
    """rgb float32 HxWx3 in 0..1. Trilinear interpolation."""
    n = lut.shape[0]
    x = np.clip(rgb, 0, 1) * (n - 1)
    i0 = np.floor(x).astype(np.int32)
    i0 = np.minimum(i0, n - 2)
    f = x - i0
    r0, g0, b0 = i0[..., 0], i0[..., 1], i0[..., 2]
    fr, fg, fb = f[..., 0:1], f[..., 1:2], f[..., 2:3]
    out = np.zeros_like(rgb)
    for db in (0, 1):
        wb = fb if db else (1 - fb)
        for dg in (0, 1):
            wg = fg if dg else (1 - fg)
            for dr in (0, 1):
                wr = fr if dr else (1 - fr)
                out += lut[b0 + db, g0 + dg, r0 + dr] * (wr * wg * wb)
    if strength >= 1.0:
        return out
    return rgb + (out - rgb) * strength


def write_cube(path: str, lut: np.ndarray, title: str = "ProEdit LUT"):
    n = lut.shape[0]
    with open(path, "w") as f:
        f.write(f'TITLE "{title}"\nLUT_3D_SIZE {n}\n')
        for b in range(n):
            for g in range(n):
                for r in range(n):
                    v = lut[b, g, r]
                    f.write(f"{v[0]:.6f} {v[1]:.6f} {v[2]:.6f}\n")


def identity_lut(n: int = 17) -> np.ndarray:
    ax = np.linspace(0, 1, n, dtype=np.float32)
    b, g, r = np.meshgrid(ax, ax, ax, indexing="ij")
    return np.stack([r, g, b], -1)
