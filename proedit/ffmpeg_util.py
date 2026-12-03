"""Locate and run the FFmpeg binary (bundled via imageio-ffmpeg or next to the exe)."""
from __future__ import annotations

import functools
import os
import shutil
import subprocess
import sys
from pathlib import Path

CREATE_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0


@functools.lru_cache(maxsize=1)
def ffmpeg_exe() -> str:
    # 1. explicit override
    env = os.environ.get("PROEDIT_FFMPEG")
    if env and Path(env).exists():
        return env
    # 2. next to the executable / bundled resources
    candidates = []
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
    exe_dir = Path(sys.executable).resolve().parent
    for d in (base, base / "bin", exe_dir, exe_dir / "bin"):
        candidates += [d / "ffmpeg.exe", d / "ffmpeg"]
    for c in candidates:
        if c.exists():
            return str(c)
    # 3. imageio-ffmpeg bundled binary
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        pass
    # 4. system PATH
    p = shutil.which("ffmpeg")
    if p:
        return p
    raise RuntimeError("FFmpeg binary not found")


def run(args: list[str], **kw) -> subprocess.CompletedProcess:
    return subprocess.run([ffmpeg_exe(), "-hide_banner", *args], capture_output=True,
                          creationflags=CREATE_NO_WINDOW, **kw)


def popen(args: list[str], **kw) -> subprocess.Popen:
    return subprocess.Popen([ffmpeg_exe(), "-hide_banner", *args],
                            creationflags=CREATE_NO_WINDOW, **kw)


@functools.lru_cache(maxsize=1)
def available_encoders() -> set[str]:
    try:
        out = run(["-encoders"], timeout=20).stdout.decode("utf-8", "ignore")
    except Exception:
        return set()
    enc = set()
    for line in out.splitlines():
        parts = line.split()
        if len(parts) >= 2 and len(parts[0]) == 6 and parts[0][0] in "VAS":
            enc.add(parts[1])
    return enc


@functools.lru_cache(maxsize=8)
def encoder_works(name: str) -> bool:
    """Actually try a tiny encode - NVENC is listed even without an NVIDIA GPU."""
    if name not in available_encoders():
        return False
    try:
        r = run(["-f", "lavfi", "-i", "color=c=black:s=256x256:d=0.1", "-frames:v", "2",
                 "-c:v", name, "-f", "null", "-"], timeout=30)
        return r.returncode == 0
    except Exception:
        return False
