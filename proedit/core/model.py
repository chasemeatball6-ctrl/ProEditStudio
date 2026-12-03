"""Project data model.

All times are in seconds (float). Clip keyframe times are relative to the clip's
start on the timeline. The model is plain data; serialisation is via to_dict /
from_dict so projects are human-readable JSON (see project_io).
"""
from __future__ import annotations

import copy
import math
import uuid
from dataclasses import dataclass, field, fields, asdict
from typing import Any


def new_id() -> str:
    return uuid.uuid4().hex[:12]


# --------------------------------------------------------------------------
# Keyframable parameters
# --------------------------------------------------------------------------
EASINGS = ("linear", "ease_in", "ease_out", "ease_in_out", "hold")


def _ease(x: float, mode: str) -> float:
    if mode == "ease_in":
        return x * x
    if mode == "ease_out":
        return 1 - (1 - x) * (1 - x)
    if mode == "ease_in_out":
        return 0.5 - 0.5 * math.cos(math.pi * x)
    if mode == "hold":
        return 0.0
    return x


def make_param(value) -> dict:
    return {"v": value, "k": []}


def param_value(p: Any, t: float):
    """Evaluate a parameter (plain value or {'v':..,'k':[[t,v,ease],..]}) at clip time t."""
    if not isinstance(p, dict) or "v" not in p:
        return p
    keys = p.get("k") or []
    if not keys:
        return p["v"]
    if t <= keys[0][0]:
        return keys[0][1]
    if t >= keys[-1][0]:
        return keys[-1][1]
    for i in range(len(keys) - 1):
        t0, v0 = keys[i][0], keys[i][1]
        t1, v1 = keys[i + 1][0], keys[i + 1][1]
        if t0 <= t <= t1:
            ease = keys[i][2] if len(keys[i]) > 2 else "linear"
            if not isinstance(v0, (int, float)) or isinstance(v0, bool):
                return v0
            x = 0.0 if t1 == t0 else (t - t0) / (t1 - t0)
            return v0 + (v1 - v0) * _ease(x, ease)
    return p["v"]


def set_keyframe(p: dict, t: float, value, ease: str | None = None) -> None:
    """Add/update a keyframe. ease=None keeps an existing keyframe's easing (new ones: linear)."""
    keys = p.setdefault("k", [])
    for k in keys:
        if abs(k[0] - t) < 1e-3:
            k[1] = value
            if len(k) < 3:
                k.append(ease or "linear")
            elif ease:
                k[2] = ease
            return
    keys.append([t, value, ease or "linear"])
    keys.sort(key=lambda k: k[0])


def remove_keyframe(p: dict, t: float, tol: float = 1e-3) -> bool:
    keys = p.get("k") or []
    for i, k in enumerate(keys):
        if abs(k[0] - t) <= tol:
            keys.pop(i)
            return True
    return False


def shift_keyframes(p: Any, dt: float) -> None:
    if isinstance(p, dict) and p.get("k"):
        p["k"] = [[k[0] + dt, *k[1:]] for k in p["k"]]


def has_keyframes(p: Any) -> bool:
    return isinstance(p, dict) and bool(p.get("k"))


# --------------------------------------------------------------------------
# Core data classes
# --------------------------------------------------------------------------
class Serializable:
    def to_dict(self) -> dict:
        out = {}
        for f in fields(self):
            v = getattr(self, f.name)
            out[f.name] = _ser(v)
        return out

    @classmethod
    def from_dict(cls, d: dict):
        obj = cls()
        hints = {f.name: f for f in fields(cls)}
        for k, v in d.items():
            if k in hints:
                setattr(obj, k, cls._deser_field(k, v))
        return obj

    @classmethod
    def _deser_field(cls, name, v):
        return copy.deepcopy(v)


def _ser(v):
    if isinstance(v, Serializable):
        return v.to_dict()
    if isinstance(v, list):
        return [_ser(x) for x in v]
    if isinstance(v, dict):
        return {k: _ser(x) for k, x in v.items()}
    return v


@dataclass
class MediaItem(Serializable):
    id: str = field(default_factory=new_id)
    path: str = ""
    name: str = ""
    kind: str = "video"            # video | audio | image | sequence | multicam
    duration: float = 0.0
    width: int = 0
    height: int = 0
    fps: float = 0.0
    has_video: bool = False
    has_audio: bool = False
    audio_channels: int = 0
    sample_rate: int = 0
    codec: str = ""
    bin: str = ""                  # folder path inside the media library ("" = root)
    proxy_path: str = ""
    use_proxy: bool = False
    missing: bool = False
    sequence_id: str = ""          # for nested sequences
    angles: list = field(default_factory=list)   # multicam: [{"media_id":..,"offset":sec}]
    tags: list = field(default_factory=list)
    scenes: list = field(default_factory=list)   # detected scene cut times


def default_transform() -> dict:
    return {
        "pos_x": make_param(0.0),       # pixels offset from centre (sequence space)
        "pos_y": make_param(0.0),
        "scale": make_param(100.0),     # percent
        "rotation": make_param(0.0),    # degrees
        "opacity": make_param(100.0),   # percent
        "crop_l": make_param(0.0), "crop_r": make_param(0.0),   # percent
        "crop_t": make_param(0.0), "crop_b": make_param(0.0),
        "flip_h": False, "flip_v": False,
        "fit": "fit",                   # fit | fill | stretch | none
    }


def default_audio() -> dict:
    return {
        "volume": make_param(0.0),      # dB
        "pan": make_param(0.0),         # -1 .. 1
        "fade_in": 0.0, "fade_out": 0.0,
        "muted": False,
    }


@dataclass
class Clip(Serializable):
    id: str = field(default_factory=new_id)
    media_id: str = ""
    name: str = ""
    start: float = 0.0             # timeline position
    duration: float = 1.0          # timeline length
    in_point: float = 0.0          # source time at clip start (before speed)
    speed: float = 1.0
    reverse: bool = False
    enabled: bool = True
    color: str = ""
    link_id: str = ""              # clips sharing a link_id move/trim together
    transform: dict = field(default_factory=default_transform)
    effects: list = field(default_factory=list)       # video effects
    audio: dict = field(default_factory=default_audio)
    audio_effects: list = field(default_factory=list)
    transition_in: dict = field(default_factory=dict)  # {"type":..,"duration":..}
    angle: int = 0                 # multicam angle index
    stabilize: dict = field(default_factory=dict)      # {"enabled":bool,"data":[[dx,dy,da],..],"fps":..,"zoom":..}
    text: dict = field(default_factory=dict)           # for title clips

    @property
    def end(self) -> float:
        return self.start + self.duration

    def source_time(self, timeline_t: float, media_duration: float | None = None) -> float:
        """Map a timeline time inside the clip to the source media time."""
        local = timeline_t - self.start
        span = self.duration * self.speed
        if self.reverse:
            st = self.in_point + span - local * self.speed
        else:
            st = self.in_point + local * self.speed
        if media_duration is not None and media_duration > 0:
            st = min(max(0.0, st), max(0.0, media_duration - 1e-3))
        return st

    @property
    def source_out(self) -> float:
        return self.in_point + self.duration * self.speed


@dataclass
class Track(Serializable):
    id: str = field(default_factory=new_id)
    kind: str = "video"            # video | audio
    name: str = ""
    muted: bool = False
    solo: bool = False
    locked: bool = False
    hidden: bool = False
    volume: float = 0.0            # dB
    pan: float = 0.0
    effects: list = field(default_factory=list)   # track-level audio effects
    clips: list = field(default_factory=list)     # list[Clip]
    height: int = 56
    role: str = ""                 # audio role: "dialogue" | "music" | "" (used by ducking)

    @classmethod
    def _deser_field(cls, name, v):
        if name == "clips":
            return [Clip.from_dict(c) for c in v]
        return copy.deepcopy(v)

    def sort(self):
        self.clips.sort(key=lambda c: c.start)

    def clip_at(self, t: float) -> "Clip | None":
        for c in self.clips:
            if c.start <= t < c.end:
                return c
        return None


def default_caption_style() -> dict:
    return {
        "preset": "Clean",
        "font": "Arial", "size": 64, "bold": True, "italic": False,
        "color": "#FFFFFF", "highlight_color": "#FFD400",
        "outline_color": "#000000", "outline_width": 4,
        "bg_enabled": False, "bg_color": "#000000", "bg_opacity": 60, "bg_padding": 18, "bg_radius": 12,
        "shadow": True,
        "position_y": 82.0,          # percent from top
        "position_x": 50.0,
        "max_words": 6,              # words per caption line group (0 = whole segment)
        "max_lines": 2,
        "uppercase": False,
        "word_highlight": True,
        "animation": "none",         # none | pop | fade | bounce | karaoke | typewriter
        "word_by_word": False,       # show only the current word
    }


@dataclass
class Sequence(Serializable):
    id: str = field(default_factory=new_id)
    name: str = "Sequence 1"
    width: int = 1920
    height: int = 1080
    fps: float = 30.0
    sample_rate: int = 48000
    video_tracks: list = field(default_factory=list)   # index 0 = bottom
    audio_tracks: list = field(default_factory=list)
    captions: dict = field(default_factory=lambda: {
        "enabled": True, "segments": [], "style": default_caption_style(), "language": ""})
    markers: list = field(default_factory=list)        # [{"t":..,"name":..,"color":..}]
    master_volume: float = 0.0
    master_effects: list = field(default_factory=list)   # audio effects on the master bus
    ducking: dict = field(default_factory=lambda: {
        "enabled": False, "amount_db": -12.0, "threshold_db": -35.0,
        "attack": 0.15, "release": 0.5})
    bg_color: str = "#000000"

    @classmethod
    def _deser_field(cls, name, v):
        if name in ("video_tracks", "audio_tracks"):
            return [Track.from_dict(t) for t in v]
        return copy.deepcopy(v)

    @staticmethod
    def create(name="Sequence 1", width=1920, height=1080, fps=30.0, vtracks=3, atracks=3):
        s = Sequence(name=name, width=width, height=height, fps=fps)
        for i in range(vtracks):
            s.video_tracks.append(Track(kind="video", name=f"V{i + 1}"))
        for i in range(atracks):
            s.audio_tracks.append(Track(kind="audio", name=f"A{i + 1}",
                                        role="dialogue" if i == 0 else ("music" if i == 1 else "")))
        return s

    @property
    def duration(self) -> float:
        end = 0.0
        for t in self.video_tracks + self.audio_tracks:
            for c in t.clips:
                end = max(end, c.end)
        for s in self.captions.get("segments", []):
            end = max(end, s.get("end", 0))
        return end

    def all_tracks(self):
        return self.video_tracks + self.audio_tracks

    def find_clip(self, clip_id: str):
        for t in self.all_tracks():
            for c in t.clips:
                if c.id == clip_id:
                    return t, c
        return None, None

    def linked_clips(self, clip: Clip) -> list:
        if not clip.link_id:
            return [clip]
        return [c for t in self.all_tracks() for c in t.clips if c.link_id == clip.link_id]

    def frame_duration(self) -> float:
        return 1.0 / self.fps


@dataclass
class Project(Serializable):
    version: int = 1
    name: str = "Untitled"
    media: list = field(default_factory=list)       # list[MediaItem]
    bins: list = field(default_factory=list)        # folder paths
    sequences: list = field(default_factory=list)   # list[Sequence]
    active_sequence: str = ""
    mode: str = "easy"                              # easy | pro

    @classmethod
    def _deser_field(cls, name, v):
        if name == "media":
            return [MediaItem.from_dict(m) for m in v]
        if name == "sequences":
            return [Sequence.from_dict(s) for s in v]
        return copy.deepcopy(v)

    @staticmethod
    def create(width=1920, height=1080, fps=30.0) -> "Project":
        p = Project()
        s = Sequence.create(width=width, height=height, fps=fps)
        p.sequences.append(s)
        p.active_sequence = s.id
        return p

    def media_by_id(self, mid: str) -> "MediaItem | None":
        for m in self.media:
            if m.id == mid:
                return m
        return None

    def sequence_by_id(self, sid: str) -> "Sequence | None":
        for s in self.sequences:
            if s.id == sid:
                return s
        return None

    @property
    def sequence(self) -> Sequence:
        s = self.sequence_by_id(self.active_sequence)
        if s is None:
            s = self.sequences[0]
            self.active_sequence = s.id
        return s
