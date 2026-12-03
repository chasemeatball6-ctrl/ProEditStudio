"""Frame and audio access with caching.

* VideoDecoder: PyAV (FFmpeg) decoder with NVDEC (CUDA) hardware decoding when
  available, smart forward-decode vs. seek, and output scaled directly by swscale.
* FrameCache: global LRU frame cache with a hard memory budget.
* AudioSource: decodes a file's audio once to a disk cache (float32 .npy) and
  memory-maps it, so hours of audio never sit in RAM.
* ImageSource: still images and SVG rendered with Qt.
"""
from __future__ import annotations

import hashlib
import os
import threading
from collections import OrderedDict
from pathlib import Path

import numpy as np

from ..paths import cache_dir
from .. import ffmpeg_util

SAMPLE_RATE = 48000


class FrameCache:
    def __init__(self, budget_mb: int = 512):
        self.budget = budget_mb * 1024 * 1024
        self.used = 0
        self._d: OrderedDict = OrderedDict()
        self._lock = threading.Lock()

    def set_budget(self, mb: int):
        with self._lock:
            self.budget = mb * 1024 * 1024
            self._evict()

    def get(self, key):
        with self._lock:
            v = self._d.get(key)
            if v is not None:
                self._d.move_to_end(key)
            return v

    def put(self, key, arr: np.ndarray):
        with self._lock:
            if key in self._d:
                return
            self._d[key] = arr
            self.used += arr.nbytes
            self._evict()

    def _evict(self):
        while self.used > self.budget and self._d:
            _, v = self._d.popitem(last=False)
            self.used -= v.nbytes

    def clear(self):
        with self._lock:
            self._d.clear()
            self.used = 0


FRAME_CACHE = FrameCache(512)
HW_DECODE = {"enabled": False}


class VideoDecoder:
    """Sequential-friendly decoder for one file. Not thread-safe: one per thread."""

    def __init__(self, path: str):
        import av
        self.path = path
        self._av = av
        self._open()

    def _open(self):
        av = self._av
        kw = {}
        if HW_DECODE["enabled"]:
            try:
                from av.codec.hwaccel import HWAccel
                kw["hwaccel"] = HWAccel("cuda", allow_software_fallback=True)
            except Exception:
                kw = {}
        try:
            self.container = av.open(self.path, **kw)
        except Exception:
            self.container = av.open(self.path)
        self.stream = self.container.streams.video[0]
        self.stream.thread_type = "AUTO"
        rate = self.stream.average_rate or self.stream.guessed_rate or 30
        self.fps = float(rate)
        self.tb = float(self.stream.time_base)
        self.start_time = float(self.stream.start_time * self.stream.time_base) if self.stream.start_time else 0.0
        self._iter = None
        self._last_t = -1e9
        self._last_frame = None

    def close(self):
        # Release the demux generator and decoded frames BEFORE closing the container: if they
        # outlive it, the garbage collector may free them later on another thread (e.g. the GUI
        # thread mid-paint) and touch the already-freed codec context -> segfault.
        it, self._iter, self._last_frame = getattr(self, "_iter", None), None, None
        if it is not None:
            try:
                it.close()
            except Exception:
                pass
            del it
        c = getattr(self, "container", None)
        self.container = None
        if c is not None:
            try:
                c.close()
            except Exception:
                pass

    def __del__(self):
        try:
            self.close()
        except Exception:
            pass

    def _frames(self):
        # The generator must not reference `self`: a self<->generator cycle can only be freed by the
        # cyclic GC, which may run on any thread (including the GUI thread) at any moment.
        container, stream = self.container, self.stream
        return (frame for packet in container.demux(stream) for frame in packet.decode())

    def get(self, t: float, width: int, height: int) -> np.ndarray:
        """RGB uint8 frame nearest to source time t, scaled to (width, height)."""
        fidx = int(round(t * self.fps))
        key = (self.path, fidx, width, height)
        hit = FRAME_CACHE.get(key)
        if hit is not None:
            return hit
        target = fidx / self.fps
        half = 0.5 / self.fps
        need_seek = self._iter is None or target < self._last_t - 1e-6 or target > self._last_t + 2.0
        if need_seek:
            ts = int((target + self.start_time) / self.tb)
            try:
                self.container.seek(max(0, ts), stream=self.stream, backward=True, any_frame=False)
            except Exception:
                self.close()
                self._open()
            self._iter = self._frames()
            self._last_frame = None
        frame = self._last_frame
        if frame is not None and self._frame_time(frame) >= target - half:
            pass
        else:
            frame = None
            try:
                while True:
                    f = next(self._iter)
                    ft = self._frame_time(f)
                    self._last_frame = f
                    self._last_t = ft
                    if ft >= target - half:
                        frame = f
                        break
            except StopIteration:
                frame = self._last_frame
                self._iter = None
        if frame is None:
            return np.zeros((height, width, 3), np.uint8)
        arr = frame.to_ndarray(format="rgb24", width=width, height=height)
        FRAME_CACHE.put(key, arr)
        return arr

    def _frame_time(self, f) -> float:
        if f.pts is None:
            return self._last_t + 1.0 / self.fps
        return f.pts * self.tb - self.start_time


_image_cache: dict = {}
_image_lock = threading.Lock()


def load_image_rgba(path: str, width: int, height: int) -> np.ndarray:
    """Load a still image (incl. SVG) as float32 RGBA premultiplied=False, scaled to size."""
    key = (path, width, height)
    with _image_lock:
        if key in _image_cache:
            return _image_cache[key]
    from PySide6.QtGui import QImage, QPainter
    from PySide6.QtCore import Qt
    if path.lower().endswith(".svg"):
        from PySide6.QtSvg import QSvgRenderer
        r = QSvgRenderer(path)
        img = QImage(width, height, QImage.Format_RGBA8888)
        img.fill(0)
        p = QPainter(img)
        r.render(p)
        p.end()
    else:
        img = QImage(path)
        if img.isNull():
            arr = np.zeros((height, width, 4), np.uint8)
            return arr
        img = img.convertToFormat(QImage.Format_RGBA8888).scaled(
            width, height, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
    ptr = img.constBits()
    arr = np.frombuffer(ptr, np.uint8, count=img.sizeInBytes()).reshape(
        img.height(), img.bytesPerLine() // 4, 4)[:, :img.width()].copy()
    with _image_lock:
        if len(_image_cache) > 64:
            _image_cache.clear()
        _image_cache[key] = arr
    return arr


# ---------------------------------------------------------------------------
# Audio
# ---------------------------------------------------------------------------
def _audio_cache_file(path: str) -> Path:
    st = os.stat(path)
    h = hashlib.sha1(f"{path}|{st.st_mtime}|{st.st_size}".encode()).hexdigest()[:20]
    return cache_dir() / f"audio_{h}.npy"


_audio_lock = threading.Lock()
_audio_sources: dict = {}


_decode_locks: dict = {}
_decode_locks_guard = threading.Lock()


def decode_audio_to_cache(path: str) -> Path:
    """Decode once to a float32 .npy cache. Concurrent callers for the same file wait for the
    first one instead of writing the same temp file (and never replace a memory-mapped cache)."""
    out = _audio_cache_file(path)
    if out.exists():
        return out
    with _decode_locks_guard:
        lock = _decode_locks.setdefault(str(out), threading.Lock())
    with lock:
        if out.exists():
            return out
        proc = ffmpeg_util.run(["-v", "error", "-i", path, "-vn", "-ac", "2", "-ar", str(SAMPLE_RATE),
                                "-f", "f32le", "-"])
        if proc.returncode != 0:
            raise RuntimeError(proc.stderr.decode("utf-8", "ignore")[-500:])
        data = np.frombuffer(proc.stdout, np.float32).reshape(-1, 2)
        tmp = out.with_name(f"{out.stem}.{os.getpid()}.{threading.get_ident()}.tmp.npy")
        np.save(tmp, data)
        tmp.replace(out)
    return out


class AudioSource:
    def __init__(self, path: str):
        self.path = path
        self.data = np.load(decode_audio_to_cache(path), mmap_mode="r")
        self.sr = SAMPLE_RATE

    @property
    def duration(self):
        return len(self.data) / self.sr

    def read(self, start_s: float, n: int) -> np.ndarray:
        """Return n stereo frames starting at start_s (zero-padded)."""
        i0 = int(round(start_s * self.sr))
        out = np.zeros((n, 2), np.float32)
        a = max(0, i0)
        b = min(len(self.data), i0 + n)
        if b > a:
            out[a - i0:b - i0] = self.data[a:b]
        return out

    def peaks(self, per_second: int = 100) -> np.ndarray:
        f = Path(str(_audio_cache_file(self.path)).replace(".npy", f"_peaks{per_second}.npy"))
        if f.exists():
            return np.load(f)
        hop = self.sr // per_second
        n = len(self.data) // hop
        if n == 0:
            return np.zeros(0, np.float32)
        mono = np.abs(np.asarray(self.data[:n * hop])).max(axis=1)
        pk = mono.reshape(n, hop).max(axis=1).astype(np.float32)
        np.save(f, pk)
        return pk


def get_audio_source(path: str) -> AudioSource:
    with _audio_lock:
        src = _audio_sources.get(path)
    if src is not None:
        return src
    src = AudioSource(path)            # decodes outside the global lock (per-file lock inside)
    with _audio_lock:
        return _audio_sources.setdefault(path, src)
