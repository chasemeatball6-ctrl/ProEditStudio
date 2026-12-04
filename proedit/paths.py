"""Filesystem locations used by ProEdit Studio.

All user data lives in a per-user application folder:
  Windows: %APPDATA%\\ProEditStudio
  Other:   ~/.proedit_studio
"""
from __future__ import annotations

import os
import sys
from pathlib import Path


def app_data_dir() -> Path:
    """%APPDATA%\\ProEditStudio (Windows) or ~/.proedit_studio; PROEDIT_HOME overrides both
    (portable mode, tests)."""
    if os.environ.get("PROEDIT_HOME"):
        d = Path(os.environ["PROEDIT_HOME"])
    elif sys.platform == "win32":
        base = Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming"))
        d = base / "ProEditStudio"
    else:
        d = Path.home() / ".proedit_studio"
    d.mkdir(parents=True, exist_ok=True)
    return d


def sub_dir(name: str) -> Path:
    d = app_data_dir() / name
    d.mkdir(parents=True, exist_ok=True)
    return d


def models_dir() -> Path:
    return sub_dir("models")


def cache_dir() -> Path:
    return sub_dir("cache")


def proxies_dir() -> Path:
    return sub_dir("proxies")


def autosave_dir() -> Path:
    return sub_dir("autosave")


def templates_dir() -> Path:
    return sub_dir("templates")


def luts_dir() -> Path:
    return sub_dir("luts")


def resource_path(rel: str) -> Path:
    """Path to a bundled read-only resource (works inside PyInstaller onefile)."""
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
    return base / rel
