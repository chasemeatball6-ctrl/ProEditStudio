"""Local AI model manager.

Models are NOT bundled in the .exe (they are 40 MB - 3 GB). They are downloaded
once into %APPDATA%\\ProEditStudio\\models and then work fully offline.
"""
from __future__ import annotations

import json
import shutil
import urllib.request
from dataclasses import dataclass
from pathlib import Path

from ..paths import models_dir

HF = "https://huggingface.co"


@dataclass
class ModelInfo:
    key: str
    name: str
    kind: str           # whisper | segmentation
    size_mb: int
    description: str
    repo: str = ""      # huggingface repo (whisper)
    url: str = ""       # direct url (onnx)
    files: tuple = ()


WHISPER_FILES = ("config.json", "model.bin", "tokenizer.json", "vocabulary.txt", "vocabulary.json",
                 "preprocessor_config.json")

CATALOG = [
    ModelInfo("whisper-tiny", "Whisper Tiny (multilingual)", "whisper", 75,
              "Fastest, lowest accuracy. Good for quick drafts.", repo="Systran/faster-whisper-tiny"),
    ModelInfo("whisper-base", "Whisper Base (multilingual)", "whisper", 145,
              "Fast with reasonable accuracy.", repo="Systran/faster-whisper-base"),
    ModelInfo("whisper-small", "Whisper Small (multilingual)", "whisper", 485,
              "Recommended balance of speed and accuracy.", repo="Systran/faster-whisper-small"),
    ModelInfo("whisper-medium", "Whisper Medium (multilingual)", "whisper", 1530,
              "High accuracy. Best with an NVIDIA GPU.", repo="Systran/faster-whisper-medium"),
    ModelInfo("whisper-large-v3", "Whisper Large v3 (multilingual)", "whisper", 3090,
              "Highest accuracy. Needs an NVIDIA GPU (RTX 5070 Ti: fast).", repo="Systran/faster-whisper-large-v3"),
    ModelInfo("whisper-large-v3-turbo", "Whisper Large v3 Turbo", "whisper", 1620,
              "Near large-v3 accuracy, much faster. Recommended for RTX GPUs.",
              repo="mobiuslabsgmbh/faster-whisper-large-v3-turbo"),
    ModelInfo("cuda-libs", "NVIDIA CUDA acceleration pack (cuBLAS + cuDNN)", "cuda", 1600,
              "Windows + NVIDIA only: GPU-accelerated captions and AI background removal. "
              "Official NVIDIA libraries from PyPI (nvidia-cublas-cu12, nvidia-cudnn-cu12)."),
    ModelInfo("u2netp", "U2-Net Portable (background removal)", "segmentation", 5,
              "Small general background-removal model (fast, lower quality).",
              url="https://github.com/danielgatis/rembg/releases/download/v0.0.0/u2netp.onnx"),
    ModelInfo("u2net_human_seg", "U2-Net Human Segmentation", "segmentation", 168,
              "High quality person/background separation.",
              url="https://github.com/danielgatis/rembg/releases/download/v0.0.0/u2net_human_seg.onnx"),
]


def get_info(key: str) -> ModelInfo | None:
    return next((m for m in CATALOG if m.key == key), None)


CUDA_PACKAGES = ("nvidia-cublas-cu12", "nvidia-cudnn-cu12", "nvidia-cuda-runtime-cu12", "nvidia-cuda-nvrtc-cu12",
                 "nvidia-cufft-cu12", "nvidia-curand-cu12")


def cuda_libs_dir() -> Path:
    return models_dir() / "cuda-libs"


def model_path(key: str) -> Path:
    info = get_info(key)
    if info and info.kind == "cuda":
        return cuda_libs_dir()
    if info and info.kind == "segmentation":
        return models_dir() / f"{key}.onnx"
    return models_dir() / key


def is_installed(key: str) -> bool:
    p = model_path(key)
    info = get_info(key)
    if info and info.kind == "segmentation":
        return p.exists() and p.stat().st_size > 1_000_000
    if info and info.kind == "cuda":
        return (p / ".complete").exists()
    return (p / "model.bin").exists() and (p / "config.json").exists() and (p / ".complete").exists()


def installed_whisper_models() -> list[str]:
    return [m.key for m in CATALOG if m.kind == "whisper" and is_installed(m.key)]


def delete_model(key: str) -> None:
    p = model_path(key)
    if p.is_dir():
        shutil.rmtree(p, ignore_errors=True)
    elif p.exists():
        p.unlink()


def _download(url: str, dest: Path, progress, base: int, total: int, cancelled) -> int:
    tmp = dest.with_suffix(dest.suffix + ".part")
    req = urllib.request.Request(url, headers={"User-Agent": "ProEditStudio/1.0"})
    got = 0
    with urllib.request.urlopen(req, timeout=60) as r, open(tmp, "wb") as f:
        while True:
            if cancelled():
                raise RuntimeError("Download cancelled")
            chunk = r.read(1 << 20)
            if not chunk:
                break
            f.write(chunk)
            got += len(chunk)
            if progress:
                progress(base + got, total)
    tmp.replace(dest)
    return got


def _hf_files(repo: str) -> list[tuple[str, int]]:
    url = f"{HF}/api/models/{repo}/tree/main"
    req = urllib.request.Request(url, headers={"User-Agent": "ProEditStudio/1.0"})
    with urllib.request.urlopen(req, timeout=30) as r:
        items = json.loads(r.read().decode())
    out = []
    for it in items:
        if it.get("type") == "file" and it["path"] in WHISPER_FILES:
            size = it.get("size", 0)
            if it.get("lfs"):
                size = it["lfs"].get("size", size)
            out.append((it["path"], int(size)))
    return out


def _pypi_wheel(package: str, platform_tag: str = "win_amd64") -> tuple[str, int]:
    req = urllib.request.Request(f"https://pypi.org/pypi/{package}/json", headers={"User-Agent": "ProEditStudio/1.0"})
    with urllib.request.urlopen(req, timeout=30) as r:
        data = json.loads(r.read().decode())
    def vkey(v):
        return [int(x) if x.isdigit() else -1 for x in v.split(".")]

    # newest stable release that ships a wheel for this platform
    for v in sorted((v for v in data["releases"] if "dev" not in v and "rc" not in v), key=vkey, reverse=True):
        for f in data["releases"][v]:
            if f["filename"].endswith(".whl") and platform_tag in f["filename"] and \
                    ("x86_64" in f["filename"] or "amd64" in f["filename"]):
                return f["url"], int(f["size"])
    raise RuntimeError(f"No {platform_tag} wheel for {package}")


def _install_cuda(progress, cancelled, platform_tag="win_amd64") -> Path:
    import tempfile
    import zipfile
    dest = cuda_libs_dir()
    dest.mkdir(parents=True, exist_ok=True)
    wheels = [(p, *_pypi_wheel(p, platform_tag)) for p in CUDA_PACKAGES]
    total = sum(w[2] for w in wheels)
    done = 0
    ext = (".dll",) if "win" in platform_tag else (".so",)
    for pkg, url, size in wheels:
        with tempfile.TemporaryDirectory() as td:
            whl = Path(td) / "pkg.whl"
            done += _download(url, whl, progress, done, total, cancelled)
            with zipfile.ZipFile(whl) as z:
                for name in z.namelist():
                    base = name.rsplit("/", 1)[-1]
                    if base and (base.endswith(ext) or ".so." in base):
                        with z.open(name) as src, open(dest / base, "wb") as out:
                            shutil.copyfileobj(src, out)
    (dest / ".complete").write_text("ok")
    return dest


def register_cuda_libs() -> bool:
    """Make downloaded CUDA DLLs visible to CTranslate2 / ONNX Runtime (call at startup)."""
    import os
    import sys
    d = cuda_libs_dir()
    if not (d / ".complete").exists():
        return False
    os.environ["PATH"] = str(d) + os.pathsep + os.environ.get("PATH", "")
    if sys.platform == "win32" and hasattr(os, "add_dll_directory"):
        try:
            os.add_dll_directory(str(d))
        except OSError:
            return False
    return True


def download_model(key: str, progress=None, cancelled=lambda: False) -> Path:
    """progress(done_bytes, total_bytes). Raises on failure."""
    info = get_info(key)
    if info is None:
        raise ValueError(key)
    if info.kind == "cuda":
        import sys
        p = _install_cuda(progress, cancelled, "win_amd64" if sys.platform == "win32" else "manylinux")
        register_cuda_libs()
        return p
    dest = model_path(key)
    if info.kind == "segmentation":
        total = info.size_mb * 1024 * 1024
        _download(info.url, dest, progress, 0, total, cancelled)
        return dest
    dest.mkdir(parents=True, exist_ok=True)
    files = _hf_files(info.repo)
    if not any(f == "model.bin" for f, _ in files):
        raise RuntimeError(f"model.bin not found in {info.repo}")
    total = sum(s for _, s in files) or info.size_mb * 1024 * 1024
    done = 0
    for fn, size in files:
        target = dest / fn
        if target.exists() and size and target.stat().st_size == size:
            done += size
            continue
        done += _download(f"{HF}/{info.repo}/resolve/main/{fn}", target, progress, done, total, cancelled)
    (dest / ".complete").write_text("ok")
    return dest


def install_from_folder(key: str, folder: str) -> Path:
    """Offline install: copy an already-downloaded model folder / .onnx file."""
    info = get_info(key)
    dest = model_path(key)
    src = Path(folder)
    if info.kind == "segmentation":
        shutil.copy2(src, dest)
        return dest
    if not (src / "model.bin").exists():
        raise RuntimeError("Folder does not contain a CTranslate2 Whisper model (model.bin)")
    if dest.exists():
        shutil.rmtree(dest)
    shutil.copytree(src, dest)
    (dest / ".complete").write_text("ok")
    return dest
