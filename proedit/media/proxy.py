"""Proxy (low-resolution editing copy) generation."""
from __future__ import annotations

import hashlib
import os
import re
from pathlib import Path

from .. import ffmpeg_util
from ..paths import proxies_dir


def proxy_path_for(path: str, height: int = 540) -> Path:
    st = os.stat(path)
    h = hashlib.sha1(f"{path}|{st.st_mtime}|{st.st_size}|{height}".encode()).hexdigest()[:16]
    return proxies_dir() / f"{Path(path).stem}_{h}_proxy.mp4"


def generate_proxy(path: str, duration: float, height: int = 540, use_nvenc: bool = False,
                   progress=None, cancelled=lambda: False) -> str:
    out = proxy_path_for(path, height)
    if out.exists():
        return str(out)
    tmp = out.with_suffix(".tmp.mp4")
    if use_nvenc and ffmpeg_util.encoder_works("h264_nvenc"):
        venc = ["-c:v", "h264_nvenc", "-preset", "p4", "-cq", "23", "-g", "12", "-bf", "0"]
    else:
        venc = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "23", "-g", "12", "-bf", "0",
                "-tune", "fastdecode"]
    args = ["-y", "-v", "error", "-progress", "pipe:1", "-i", path,
            "-vf", f"scale=-2:{height}", *venc, "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "128k", str(tmp)]
    import subprocess
    proc = ffmpeg_util.popen(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    rx = re.compile(r"out_time_us=(\d+)")
    for line in proc.stdout:
        if cancelled():
            proc.kill()
            break
        m = rx.search(line.decode("utf-8", "ignore"))
        if m and progress and duration > 0:
            progress(min(1.0, int(m.group(1)) / 1e6 / duration))
    proc.wait()
    if proc.returncode != 0 or cancelled():
        try:
            tmp.unlink()
        except OSError:
            pass
        if cancelled():
            raise RuntimeError("Proxy generation cancelled")
        raise RuntimeError(proc.stderr.read().decode("utf-8", "ignore")[-400:])
    tmp.replace(out)
    return str(out)
