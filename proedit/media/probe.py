"""Media inspection and import."""
from __future__ import annotations

import os
from pathlib import Path

from ..core.model import MediaItem
from ..settings import Settings

VIDEO_EXT = {".mp4", ".mov", ".mkv", ".avi", ".webm", ".m4v", ".mts", ".m2ts", ".ts", ".wmv", ".flv", ".mpg", ".mpeg", ".3gp"}
AUDIO_EXT = {".mp3", ".wav", ".aac", ".m4a", ".flac", ".ogg", ".opus", ".wma", ".aiff", ".aif"}
IMAGE_EXT = {".png", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff", ".webp", ".svg"}
ANIM_EXT = {".gif"}
ALL_EXT = VIDEO_EXT | AUDIO_EXT | IMAGE_EXT | ANIM_EXT

IMAGE_DEFAULT_DURATION = 5.0


def is_supported(path: str) -> bool:
    return Path(path).suffix.lower() in ALL_EXT


def _probe_av(path: str) -> dict:
    import av
    info = {"has_video": False, "has_audio": False, "duration": 0.0, "width": 0, "height": 0,
            "fps": 0.0, "audio_channels": 0, "sample_rate": 0, "codec": "", "frames": 0}
    with av.open(path) as c:
        if c.duration:
            info["duration"] = c.duration / 1_000_000
        vs = next((s for s in c.streams.video), None)
        as_ = next((s for s in c.streams.audio), None)
        if vs is not None:
            info["has_video"] = True
            info["width"] = vs.codec_context.width
            info["height"] = vs.codec_context.height
            rate = vs.average_rate or vs.guessed_rate or vs.base_rate
            info["fps"] = float(rate) if rate else 30.0
            info["codec"] = vs.codec_context.name
            info["frames"] = vs.frames or 0
            if vs.duration and vs.time_base:
                info["duration"] = max(info["duration"], float(vs.duration * vs.time_base))
        if as_ is not None:
            info["has_audio"] = True
            info["audio_channels"] = as_.codec_context.channels
            info["sample_rate"] = as_.codec_context.sample_rate
            if not info["codec"]:
                info["codec"] = as_.codec_context.name
            if as_.duration and as_.time_base and not info["duration"]:
                info["duration"] = float(as_.duration * as_.time_base)
    return info


def probe(path: str) -> MediaItem:
    p = Path(path)
    ext = p.suffix.lower()
    m = MediaItem(path=str(p.resolve()), name=p.name)
    if ext in IMAGE_EXT:
        from PySide6.QtGui import QImageReader
        if ext == ".svg":
            from PySide6.QtSvg import QSvgRenderer
            r = QSvgRenderer(str(p))
            if not r.isValid():
                raise ValueError(f"Invalid SVG: {p.name}")
            sz = r.defaultSize()
            m.width, m.height = max(1, sz.width()), max(1, sz.height())
        else:
            reader = QImageReader(str(p))
            sz = reader.size()
            if not sz.isValid():
                raise ValueError(f"Cannot read image: {p.name}")
            m.width, m.height = sz.width(), sz.height()
        m.kind = "image"
        m.has_video = True
        m.duration = IMAGE_DEFAULT_DURATION
        m.fps = 0
        return m

    st = p.stat()
    settings = Settings.get()
    info = settings.media_info(m.path, st.st_mtime)
    if info is None:
        info = _probe_av(m.path)
        settings.set_media_info(m.path, st.st_mtime, info)
    for k in ("has_video", "has_audio", "duration", "width", "height", "fps",
              "audio_channels", "sample_rate", "codec"):
        setattr(m, k, info[k])
    if ext in ANIM_EXT and info.get("frames", 0) <= 1 and info["duration"] <= 0.05:
        m.kind = "image"
        m.duration = IMAGE_DEFAULT_DURATION
    elif m.has_video:
        m.kind = "video"
    elif m.has_audio:
        m.kind = "audio"
    else:
        raise ValueError(f"No audio or video streams in {p.name}")
    if m.duration <= 0:
        m.duration = IMAGE_DEFAULT_DURATION if m.kind == "image" else 1.0
    return m


def scan_folder(folder: str) -> list[str]:
    out = []
    for root, _dirs, files in os.walk(folder):
        for fn in sorted(files):
            if is_supported(fn):
                out.append(os.path.join(root, fn))
    return out
