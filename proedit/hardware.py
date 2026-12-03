"""Hardware detection and automatic performance profile."""
from __future__ import annotations

import os
import platform
import subprocess
import sys
from dataclasses import dataclass, field, asdict

import psutil

from .ffmpeg_util import encoder_works, CREATE_NO_WINDOW


@dataclass
class GPUInfo:
    name: str = ""
    vram_mb: int = 0
    driver: str = ""
    vendor: str = ""


@dataclass
class HardwareProfile:
    cpu: str = ""
    cpu_threads: int = 1
    ram_mb: int = 0
    os: str = ""
    gpus: list = field(default_factory=list)
    nvenc_h264: bool = False
    nvenc_hevc: bool = False
    nvenc_av1: bool = False
    cuda_decode: bool = False
    cuda_ai: bool = False
    # derived performance settings
    frame_cache_mb: int = 512
    preview_scale: float = 0.5
    render_threads: int = 2
    use_proxies_default: bool = False

    def to_dict(self):
        d = asdict(self)
        return d

    @property
    def has_nvidia(self) -> bool:
        return any(g.get("vendor") == "NVIDIA" for g in self.gpus)

    def summary(self) -> str:
        g = ", ".join(f"{x['name']} ({x['vram_mb']} MB)" for x in self.gpus) or "No dedicated GPU detected"
        enc = [n for n, ok in (("NVENC H.264", self.nvenc_h264), ("NVENC HEVC", self.nvenc_hevc),
                               ("NVENC AV1", self.nvenc_av1)) if ok]
        return (f"CPU: {self.cpu} ({self.cpu_threads} threads)\n"
                f"RAM: {self.ram_mb / 1024:.1f} GB\nGPU: {g}\n"
                f"Hardware encoding: {', '.join(enc) if enc else 'not available (CPU x264/x265)'}\n"
                f"Hardware decoding (NVDEC): {'yes' if self.cuda_decode else 'no'}\n"
                f"GPU AI (CUDA): {'yes' if self.cuda_ai else 'no (CPU)'}\n"
                f"Frame cache: {self.frame_cache_mb} MB, preview scale {int(self.preview_scale * 100)}%")


def _query_nvidia() -> list[dict]:
    try:
        out = subprocess.run(
            ["nvidia-smi", "--query-gpu=name,memory.total,driver_version", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=10, creationflags=CREATE_NO_WINDOW).stdout
    except Exception:
        return []
    gpus = []
    for line in out.strip().splitlines():
        parts = [p.strip() for p in line.split(",")]
        if len(parts) >= 3:
            try:
                vram = int(float(parts[1]))
            except ValueError:
                vram = 0
            gpus.append({"name": parts[0], "vram_mb": vram, "driver": parts[2], "vendor": "NVIDIA"})
    return gpus


def gpu_memory_usage() -> tuple[int, int] | None:
    """(used_mb, total_mb) on the first NVIDIA GPU, or None."""
    try:
        out = subprocess.run(["nvidia-smi", "--query-gpu=memory.used,memory.total",
                              "--format=csv,noheader,nounits"], capture_output=True, text=True,
                             timeout=5, creationflags=CREATE_NO_WINDOW).stdout
        a, b = out.strip().splitlines()[0].split(",")
        return int(float(a)), int(float(b))
    except Exception:
        return None


def _cpu_name() -> str:
    if sys.platform == "win32":
        try:
            import winreg
            k = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                               r"HARDWARE\DESCRIPTION\System\CentralProcessor\0")
            return winreg.QueryValueEx(k, "ProcessorNameString")[0].strip()
        except Exception:
            pass
    try:
        with open("/proc/cpuinfo") as f:
            for line in f:
                if line.startswith("model name"):
                    return line.split(":", 1)[1].strip()
    except Exception:
        pass
    return platform.processor() or "Unknown CPU"


def _cuda_ai_available() -> bool:
    try:
        import ctranslate2
        return ctranslate2.get_cuda_device_count() > 0
    except Exception:
        return False


def detect() -> HardwareProfile:
    hp = HardwareProfile()
    hp.cpu = _cpu_name()
    hp.cpu_threads = os.cpu_count() or 1
    hp.ram_mb = int(psutil.virtual_memory().total / (1024 * 1024))
    hp.os = f"{platform.system()} {platform.release()}"
    hp.gpus = _query_nvidia()
    if hp.has_nvidia:
        hp.nvenc_h264 = encoder_works("h264_nvenc")
        hp.nvenc_hevc = encoder_works("hevc_nvenc")
        hp.nvenc_av1 = encoder_works("av1_nvenc")
        try:
            from av.codec.hwaccel import hwdevices_available
            hp.cuda_decode = "cuda" in hwdevices_available()
        except Exception:
            hp.cuda_decode = False
        hp.cuda_ai = _cuda_ai_available()
    # --- automatic performance settings ---
    # Never use more than ~1/8 of RAM for the frame cache (cap 4 GB).
    hp.frame_cache_mb = int(max(256, min(4096, hp.ram_mb / 8)))
    hp.render_threads = max(1, min(8, hp.cpu_threads - 2))
    vram = max([g["vram_mb"] for g in hp.gpus] or [0])
    if hp.ram_mb >= 24000 and hp.cpu_threads >= 8:
        hp.preview_scale = 0.5 if vram < 8000 else 0.75
    elif hp.ram_mb >= 12000:
        hp.preview_scale = 0.5
    else:
        hp.preview_scale = 0.33
    hp.use_proxies_default = hp.ram_mb < 12000 or hp.cpu_threads < 6
    return hp


def memory_guard_ok(reserve_mb: int = 2048) -> bool:
    """True if there is comfortably enough free system memory."""
    return psutil.virtual_memory().available / (1024 * 1024) > reserve_mb


def profile_from_dict(d: dict) -> HardwareProfile:
    hp = HardwareProfile()
    for k, v in d.items():
        if hasattr(hp, k):
            setattr(hp, k, v)
    return hp
