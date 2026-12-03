"""Native project format (.pep = ProEdit Project), autosave, recovery and relinking.

A .pep file is UTF-8 JSON. Saves are atomic (write temp file, fsync, rename) and
the previous version is kept as <name>.pep.bak so a crash during save can never
destroy a project.
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

from .model import Project
from ..paths import autosave_dir, templates_dir

FORMAT_TAG = "ProEditStudioProject"
EXT = ".pep"


def project_to_json(project: Project) -> str:
    data = {"format": FORMAT_TAG, "saved": time.time(), "project": project.to_dict()}
    return json.dumps(data, indent=1)


def project_from_json(text: str) -> Project:
    data = json.loads(text)
    if data.get("format") != FORMAT_TAG:
        raise ValueError("Not a ProEdit Studio project file")
    return Project.from_dict(data["project"])


def save_project(project: Project, path: str | os.PathLike) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    text = project_to_json(project)
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    if path.exists():
        bak = path.with_suffix(path.suffix + ".bak")
        try:
            if bak.exists():
                bak.unlink()
            path.replace(bak)
        except OSError:
            pass
    tmp.replace(path)


def load_project(path: str | os.PathLike) -> Project:
    path = Path(path)
    with open(path, "r", encoding="utf-8") as f:
        project = project_from_json(f.read())
    check_missing_media(project, base_dir=path.parent)
    return project


def check_missing_media(project: Project, base_dir: Path | None = None) -> list:
    """Mark media whose file is missing. Tries paths relative to the project first."""
    missing = []
    for m in project.media:
        if m.kind in ("sequence", "multicam") or not m.path:
            continue
        if Path(m.path).exists():
            m.missing = False
            continue
        if base_dir is not None:
            cand = base_dir / Path(m.path).name
            if cand.exists():
                m.path = str(cand)
                m.missing = False
                continue
        m.missing = True
        missing.append(m)
    return missing


def relink_folder(project: Project, folder: str) -> int:
    """Search a folder (recursively) for missing files by name. Returns relinked count."""
    wanted = {Path(m.path).name.lower(): m for m in project.media if m.missing}
    if not wanted:
        return 0
    n = 0
    for root, _dirs, files in os.walk(folder):
        for fn in files:
            m = wanted.get(fn.lower())
            if m is not None and m.missing:
                m.path = str(Path(root) / fn)
                m.missing = False
                n += 1
    return n


# ---- autosave / recovery ----------------------------------------------------
def autosave_path(project: Project, project_path: str | None) -> Path:
    stem = Path(project_path).stem if project_path else f"untitled_{project.name}"
    return autosave_dir() / f"{stem}.autosave{EXT}"


def write_autosave(project: Project, project_path: str | None, keep: int = 5) -> Path:
    """Writes the rolling autosave plus timestamped backups (keeps the last `keep`)."""
    p = autosave_path(project, project_path)
    save_project(project, p)
    # recovery marker records where the real project lives
    marker = {"autosave": str(p), "project_path": project_path or "", "time": time.time()}
    (autosave_dir() / "recovery.json").write_text(json.dumps(marker), encoding="utf-8")
    stamp = time.strftime("%Y%m%d-%H%M%S")
    backup = autosave_dir() / f"{p.stem}.{stamp}.bak{EXT}"
    save_project(project, backup)
    backups = sorted(autosave_dir().glob(f"{p.stem}.*.bak{EXT}"))
    for old in backups[:-keep]:
        try:
            old.unlink()
        except OSError:
            pass
    return p


def pending_recovery() -> dict | None:
    """Return recovery marker if the previous session did not exit cleanly."""
    f = autosave_dir() / "recovery.json"
    if not f.exists():
        return None
    try:
        info = json.loads(f.read_text(encoding="utf-8"))
        if Path(info["autosave"]).exists():
            return info
    except Exception:
        pass
    return None


def clear_recovery() -> None:
    f = autosave_dir() / "recovery.json"
    try:
        f.unlink()
    except OSError:
        pass


def list_backups() -> list[Path]:
    return sorted(autosave_dir().glob(f"*{EXT}"), key=lambda p: p.stat().st_mtime, reverse=True)


# ---- templates --------------------------------------------------------------
BUILTIN_TEMPLATES = {
    "YouTube 1080p (16:9, 30 fps)": (1920, 1080, 30.0),
    "YouTube 4K (16:9, 30 fps)": (3840, 2160, 30.0),
    "Cinematic 4K (24 fps)": (3840, 2160, 24.0),
    "TikTok / Reels / Shorts (9:16, 30 fps)": (1080, 1920, 30.0),
    "Instagram Square (1:1)": (1080, 1080, 30.0),
    "Instagram Portrait (4:5)": (1080, 1350, 30.0),
    "Twitch / Gaming 1080p60": (1920, 1080, 60.0),
    "1440p (60 fps)": (2560, 1440, 60.0),
    "720p (30 fps)": (1280, 720, 30.0),
}


def user_templates() -> dict[str, Path]:
    return {p.stem: p for p in templates_dir().glob(f"*{EXT}")}


def save_as_template(project: Project, name: str) -> Path:
    tpl = Project.from_dict(project.to_dict())
    tpl.media = []
    for s in tpl.sequences:
        for t in s.all_tracks():
            t.clips = []
        s.captions["segments"] = []
    p = templates_dir() / f"{name}{EXT}"
    save_project(tpl, p)
    return p
