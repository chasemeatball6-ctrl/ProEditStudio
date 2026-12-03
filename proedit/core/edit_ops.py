"""Timeline editing operations. They mutate the project; callers wrap them in undo.edit()."""
from __future__ import annotations

import copy

from .model import (Clip, MediaItem, Project, Sequence, Track, new_id, shift_keyframes,
                    default_transform)

EPS = 1e-6


def snap_time(seq: Sequence, t: float) -> float:
    """Round to the nearest frame."""
    f = seq.fps
    return round(t * f) / f


def _all_params(clip: Clip):
    for v in clip.transform.values():
        yield v
    for v in clip.audio.values():
        yield v
    for e in clip.effects + clip.audio_effects:
        for v in e["params"].values():
            yield v


def track_of(seq: Sequence, clip: Clip) -> Track | None:
    for t in seq.all_tracks():
        if clip in t.clips:
            return t
    return None


# ---------------------------------------------------------------------------
# overwrite helper: clear a range on a track (used for placing clips)
# ---------------------------------------------------------------------------
def clear_range(track: Track, start: float, end: float, keep: set | None = None) -> None:
    keep = keep or set()
    new = []
    for c in track.clips:
        if c.id in keep or c.end <= start + EPS or c.start >= end - EPS:
            new.append(c)
            continue
        if c.start < start and c.end > end:          # range inside clip -> split into two
            right = split_clip_obj(c, end)
            trim_end(c, start)
            new.append(c)
            if right:
                new.append(right)
        elif c.start < start:                         # overlaps tail
            trim_end(c, start)
            new.append(c)
        elif c.end > end:                             # overlaps head
            trim_start(c, end)
            new.append(c)
        # else fully covered -> removed
    track.clips = new
    track.sort()


def trim_start(c: Clip, new_start: float) -> None:
    d = new_start - c.start
    if c.reverse:
        pass   # in-point unchanged when reversed: we drop the end of the source span
    else:
        c.in_point += d * c.speed
    c.start = new_start
    c.duration -= d
    for p in _all_params(c):
        shift_keyframes(p, -d)


def trim_end(c: Clip, new_end: float) -> None:
    d = c.end - new_end
    if c.reverse:
        c.in_point += d * c.speed
    c.duration = new_end - c.start


def split_clip_obj(c: Clip, t: float) -> Clip | None:
    """Split clip at timeline time t. c keeps the left part; returns the right part."""
    if t <= c.start + EPS or t >= c.end - EPS:
        return None
    right = Clip.from_dict(copy.deepcopy(c.to_dict()))
    right.id = new_id()
    trim_end(c, t)
    trim_start(right, t)
    right.transition_in = {}
    c.audio["fade_out"] = 0.0
    right.audio["fade_in"] = 0.0
    return right


# ---------------------------------------------------------------------------
def add_media_to_timeline(project: Project, seq: Sequence, media: MediaItem, start: float,
                          vtrack: int = 0, atrack: int = 0, overwrite: bool = True) -> list[Clip]:
    clips = []
    link = new_id()
    dur = media.duration
    has_v = media.kind in ("video", "image", "sequence", "multicam") and (media.has_video or media.kind != "video")
    has_a = media.has_audio or (media.kind == "sequence") or (media.kind == "multicam")
    if media.kind == "image":
        has_a = False
    if media.kind == "sequence":
        nested = project.sequence_by_id(media.sequence_id)
        dur = nested.duration if nested else 1.0
        has_a = bool(nested and any(t.clips for t in nested.audio_tracks))
        has_v = bool(nested and any(t.clips for t in nested.video_tracks)) or not has_a
    if media.kind == "audio":
        has_v = False
    dur = max(dur, 1.0 / seq.fps)
    if has_v:
        while vtrack >= len(seq.video_tracks):
            add_track(seq, "video")
        tr = seq.video_tracks[vtrack]
        c = Clip(media_id=media.id, name=media.name, start=start, duration=dur, link_id=link if has_a else "")
        if overwrite:
            clear_range(tr, c.start, c.end)
        tr.clips.append(c)
        tr.sort()
        clips.append(c)
    if has_a:
        while atrack >= len(seq.audio_tracks):
            add_track(seq, "audio")
        tr = seq.audio_tracks[atrack]
        c = Clip(media_id=media.id, name=media.name, start=start, duration=dur, link_id=link if has_v else "")
        if overwrite:
            clear_range(tr, c.start, c.end)
        tr.clips.append(c)
        tr.sort()
        clips.append(c)
    return clips


def append_media(project: Project, seq: Sequence, media: MediaItem) -> list[Clip]:
    end = 0.0
    for t in seq.video_tracks[:1] + seq.audio_tracks[:1]:
        for c in t.clips:
            end = max(end, c.end)
    return add_media_to_timeline(project, seq, media, end)


def add_track(seq: Sequence, kind: str) -> Track:
    lst = seq.video_tracks if kind == "video" else seq.audio_tracks
    t = Track(kind=kind, name=f"{'V' if kind == 'video' else 'A'}{len(lst) + 1}")
    lst.append(t)
    return t


def remove_track(seq: Sequence, track: Track) -> bool:
    lst = seq.video_tracks if track.kind == "video" else seq.audio_tracks
    if len(lst) <= 1:
        return False
    lst.remove(track)
    return True


def split_at(seq: Sequence, t: float, clip_ids: set | None = None) -> int:
    """Split clips under time t (only clip_ids if given, else all unlocked tracks)."""
    n = 0
    for tr in seq.all_tracks():
        if tr.locked:
            continue
        for c in list(tr.clips):
            if clip_ids is not None and c.id not in clip_ids:
                continue
            if c.start + EPS < t < c.end - EPS:
                r = split_clip_obj(c, t)
                if r:
                    if c.link_id:
                        r.link_id = c.link_id + "_" + str(round(t, 4))
                    tr.clips.append(r)
                    n += 1
        tr.sort()
    return n


def delete_clips(seq: Sequence, clip_ids: set, ripple: bool = False) -> None:
    removed = []
    for tr in seq.all_tracks():
        if tr.locked:
            continue
        keep = []
        for c in tr.clips:
            if c.id in clip_ids:
                removed.append((tr, c))
            else:
                keep.append(c)
        tr.clips = keep
    if ripple:
        for tr, c in removed:
            _close_gap(tr, c.start, c.duration)


def _close_gap(tr: Track, at: float, dur: float):
    for c in tr.clips:
        if c.start >= at - EPS:
            c.start = max(0.0, c.start - dur)


def ripple_delete_range(seq: Sequence, start: float, end: float) -> None:
    """Remove a time range from every unlocked track and close the gap."""
    for tr in seq.all_tracks():
        if tr.locked:
            continue
        clear_range(tr, start, end)
        for c in tr.clips:
            if c.start >= end - EPS:
                c.start -= (end - start)
        tr.sort()
    _shift_captions(seq, start, end)


def _shift_captions(seq: Sequence, start: float, end: float):
    d = end - start
    segs = []
    for s in seq.captions.get("segments", []):
        if s["end"] <= start:
            segs.append(s)
        elif s["start"] >= end:
            s["start"] -= d
            s["end"] -= d
            for w in s.get("words", []):
                w["start"] -= d
                w["end"] -= d
            segs.append(s)
        else:
            # partially inside: keep words outside the range
            words = [w for w in s.get("words", []) if w["end"] <= start or w["start"] >= end]
            for w in words:
                if w["start"] >= end:
                    w["start"] -= d
                    w["end"] -= d
            if words:
                s["words"] = words
                s["text"] = " ".join(w["word"] for w in words)
                s["start"] = words[0]["start"]
                s["end"] = words[-1]["end"]
                segs.append(s)
    seq.captions["segments"] = segs


def close_gap_at(seq: Sequence, t: float) -> bool:
    """Ripple-delete the empty gap containing time t on all tracks (if empty everywhere)."""
    for tr in seq.all_tracks():
        if tr.clip_at(t):
            return False
    prev_end = 0.0
    next_start = None
    for tr in seq.all_tracks():
        for c in tr.clips:
            if c.end <= t + EPS:
                prev_end = max(prev_end, c.end)
            elif c.start >= t - EPS:
                next_start = c.start if next_start is None else min(next_start, c.start)
    if next_start is None or next_start - prev_end < EPS:
        return False
    ripple_delete_range(seq, prev_end, next_start)
    return True


def set_speed(seq: Sequence, clip: Clip, speed: float, ripple: bool = True) -> None:
    speed = max(0.05, min(16.0, speed))
    src_span = clip.duration * clip.speed
    old_end = clip.end
    for c in seq.linked_clips(clip):
        c.speed = speed
        c.duration = src_span / speed
    if ripple:
        delta = clip.end - old_end
        for tr in seq.all_tracks():
            for c in tr.clips:
                if c.start >= old_end - EPS and c not in seq.linked_clips(clip):
                    c.start += delta


def set_reverse(seq: Sequence, clip: Clip, rev: bool) -> None:
    for c in seq.linked_clips(clip):
        c.reverse = rev


def roll_edit(seq: Sequence, left: Clip, right: Clip, new_cut: float, media_dur=None) -> bool:
    """Move the cut point between two adjacent clips (total length unchanged)."""
    if not (left.start + 0.04 < new_cut < right.end - 0.04):
        return False
    if media_dur:
        ldur, rdur = media_dur.get(left.id), media_dur.get(right.id)
        if ldur is not None and left.in_point + (new_cut - left.start) * left.speed > ldur + 1e-3:
            return False
        if rdur is not None and right.in_point + (new_cut - right.start) * right.speed < -1e-3:
            return False
    trim_end(left, new_cut)
    trim_start(right, new_cut)
    return True


def ripple_trim(seq: Sequence, track: Track, clip: Clip, edge: str, new_t: float) -> None:
    """Trim an edge and shift later clips on all tracks to keep everything in sync."""
    if edge == "end":
        delta = new_t - clip.end
        old_end = clip.end
        trim_end(clip, new_t)
        for tr in seq.all_tracks():
            if tr.locked:
                continue
            for c in tr.clips:
                if c is not clip and c.start >= old_end - EPS:
                    c.start += delta
    else:
        delta = new_t - clip.start
        old_start = clip.start
        trim_start(clip, new_t)
        # pull the clip (and everything after) back to the original start
        for tr in seq.all_tracks():
            if tr.locked:
                continue
            for c in tr.clips:
                if c.start >= old_start + delta - EPS:
                    c.start -= delta
    for tr in seq.all_tracks():
        tr.sort()


def detach_audio(seq: Sequence, clip: Clip):
    for c in seq.linked_clips(clip):
        c.link_id = ""


def add_title(seq: Sequence, start: float, duration: float = 4.0, vtrack: int | None = None) -> Clip:
    from ..captions.style import default_title
    if vtrack is None:
        vtrack = len(seq.video_tracks) - 1
        # find highest track free at this time, else add a new track
        for i in range(len(seq.video_tracks) - 1, -1, -1):
            tr = seq.video_tracks[i]
            if all(c.end <= start or c.start >= start + duration for c in tr.clips):
                vtrack = i
                break
        else:
            add_track(seq, "video")
            vtrack = len(seq.video_tracks) - 1
    tr = seq.video_tracks[vtrack]
    c = Clip(name="Title", start=start, duration=duration, text=default_title())
    clear_range(tr, c.start, c.end)
    tr.clips.append(c)
    tr.sort()
    return c


def nest_clips(project: Project, seq: Sequence, clip_ids: set) -> MediaItem | None:
    """Move clips into a new sequence and replace them with one nested clip."""
    sel = [(tr, c) for tr in seq.all_tracks() for c in tr.clips if c.id in clip_ids]
    if not sel:
        return None
    start = min(c.start for _, c in sel)
    end = max(c.end for _, c in sel)
    nested = Sequence(name=f"Nested {len(project.sequences)}", width=seq.width, height=seq.height, fps=seq.fps)
    for kind, lst, nlst in (("video", seq.video_tracks, nested.video_tracks),
                            ("audio", seq.audio_tracks, nested.audio_tracks)):
        for i, tr in enumerate(lst):
            nt = Track(kind=kind, name=tr.name)
            for c in [c for c in tr.clips if c.id in clip_ids]:
                tr.clips.remove(c)
                c.start -= start
                nt.clips.append(c)
            nlst.append(nt)
    project.sequences.append(nested)
    m = MediaItem(name=nested.name, kind="sequence", sequence_id=nested.id, duration=end - start,
                  width=seq.width, height=seq.height, fps=seq.fps, has_video=True, has_audio=True)
    project.media.append(m)
    # place the nested clip on the lowest video track used
    vt = min([seq.video_tracks.index(tr) for tr, _ in sel if tr.kind == "video"] or [0])
    at = min([seq.audio_tracks.index(tr) for tr, _ in sel if tr.kind == "audio"] or [0])
    add_media_to_timeline(project, seq, m, start, vt, at)
    return m


def freeze_frame_clip(project: Project, seq: Sequence, track: Track, clip: Clip, t: float,
                      png_path: str, hold: float = 2.0) -> Clip:
    """Insert a still image (already written to png_path) at t, rippling later clips."""
    from ..media.probe import probe
    m = probe(png_path)
    m.name = f"Freeze {clip.name}"
    m.duration = hold
    project.media.append(m)
    right = split_clip_obj(clip, t) if clip.start + EPS < t < clip.end - EPS else None
    for tr in seq.all_tracks():
        for c in tr.clips:
            if c.start >= t - EPS and c is not clip:
                c.start += hold
    if right:
        right.start = t + hold
        track.clips.append(right)
    fc = Clip(media_id=m.id, name=m.name, start=t, duration=hold, transform=copy.deepcopy(clip.transform))
    track.clips.append(fc)
    track.sort()
    return fc


def create_multicam(project: Project, media_items: list[MediaItem], offsets: list[float]) -> MediaItem:
    ref = media_items[0]
    dur = min(m.duration - off for m, off in zip(media_items, offsets))
    mc = MediaItem(name=f"Multicam ({len(media_items)} angles)", kind="multicam",
                   angles=[{"media_id": m.id, "offset": off, "name": m.name}
                           for m, off in zip(media_items, offsets)],
                   duration=max(0.1, dur), width=ref.width, height=ref.height, fps=ref.fps,
                   has_video=True, has_audio=ref.has_audio)
    project.media.append(mc)
    return mc


def multicam_switch(seq: Sequence, clip: Clip, t: float, angle: int) -> Clip:
    """Cut the multicam clip at t and set the new angle on the right part."""
    tr = track_of(seq, clip)
    if clip.start + EPS < t < clip.end - EPS:
        right = split_clip_obj(clip, t)
        right.link_id = ""
        tr.clips.append(right)
        tr.sort()
        right.angle = angle
        return right
    clip.angle = angle
    return clip


def move_clips(seq: Sequence, clips: list[Clip], dt: float, dtrack: int = 0) -> None:
    """Move clips by dt seconds and dtrack tracks (overwrite on landing)."""
    ids = {c.id for c in clips}
    moves = []
    for c in clips:
        tr = track_of(seq, c)
        lst = seq.video_tracks if tr.kind == "video" else seq.audio_tracks
        idx = lst.index(tr)
        nidx = min(max(0, idx + dtrack), len(lst) - 1) if dtrack else idx
        moves.append((c, tr, lst[nidx]))
    for c, src, dst in moves:
        src.clips.remove(c)
        c.start = max(0.0, c.start + dt)
    for c, src, dst in moves:
        clear_range(dst, c.start, c.end, keep=ids)
        dst.clips.append(c)
        dst.sort()


def ripple_insert_gap(seq: Sequence, at: float, dur: float):
    for tr in seq.all_tracks():
        if tr.locked:
            continue
        for c in list(tr.clips):
            if c.start < at < c.end:
                r = split_clip_obj(c, at)
                if r:
                    tr.clips.append(r)
        for c in tr.clips:
            if c.start >= at - EPS:
                c.start += dur
        tr.sort()


def reset_transform(clip: Clip):
    clip.transform = default_transform()
