"""SRT / VTT import & export, punctuation clean-up and caption re-segmentation."""
from __future__ import annotations

import re


def _ts(t: float, sep: str) -> str:
    t = max(0.0, t)
    ms = int(round(t * 1000))
    h, ms = divmod(ms, 3600000)
    m, ms = divmod(ms, 60000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d}{sep}{ms:03d}"


def to_srt(segments: list, speakers: bool = False) -> str:
    out = []
    for i, s in enumerate(segments, 1):
        text = s["text"].strip()
        if speakers and s.get("speaker"):
            text = f"[{s['speaker']}] {text}"
        out.append(f"{i}\n{_ts(s['start'], ',')} --> {_ts(s['end'], ',')}\n{text}\n")
    return "\n".join(out)


def to_vtt(segments: list, speakers: bool = False) -> str:
    out = ["WEBVTT", ""]
    for s in segments:
        text = s["text"].strip()
        if speakers and s.get("speaker"):
            text = f"<v {s['speaker']}>{text}"
        out.append(f"{_ts(s['start'], '.')} --> {_ts(s['end'], '.')}\n{text}\n")
    return "\n".join(out)


_TS_RX = re.compile(r"(\d+):(\d+):(\d+)[,.](\d+)\s*-->\s*(\d+):(\d+):(\d+)[,.](\d+)")


def _sec(h, m, s, ms):
    return int(h) * 3600 + int(m) * 60 + int(s) + int(ms.ljust(3, "0")[:3]) / 1000


def parse_srt(text: str) -> list:
    """Parses SRT or VTT."""
    segs = []
    blocks = re.split(r"\n\s*\n", text.replace("\r", ""))
    for b in blocks:
        lines = [l for l in b.strip().split("\n") if l.strip()]
        for i, l in enumerate(lines):
            m = _TS_RX.search(l)
            if m:
                g = m.groups()
                body = " ".join(lines[i + 1:])
                body = re.sub(r"<[^>]+>", "", body).strip()
                if body:
                    segs.append({"start": _sec(*g[:4]), "end": _sec(*g[4:]), "text": body, "words": []})
                break
    return segs


def auto_punctuate(text: str) -> str:
    """Light-weight punctuation/capitalisation clean-up (Whisper already punctuates;
    this fixes hand-typed or unpunctuated captions)."""
    t = re.sub(r"\s+", " ", text).strip()
    if not t:
        return t
    t = re.sub(r"\bi\b", "I", t)
    t = re.sub(r"\s+([,.!?;:])", r"\1", t)
    # capitalise sentence starts
    t = re.sub(r"(^|[.!?]\s+)([a-z])", lambda m: m.group(1) + m.group(2).upper(), t)
    if t[-1] not in ".!?…\"'":
        q = re.match(r"^(who|what|when|where|why|how|is|are|do|does|did|can|could|would|will|should)\b", t, re.I)
        t += "?" if q else "."
    return t


def resegment(segments: list, max_chars: int = 42, max_dur: float = 5.0) -> list:
    """Split long segments into readable subtitle lines using word timings."""
    out = []
    for s in segments:
        words = s.get("words") or []
        if not words or (len(s["text"]) <= max_chars and s["end"] - s["start"] <= max_dur):
            out.append(s)
            continue
        cur = []
        for w in words:
            cand = " ".join(x["word"] for x in cur + [w])
            if cur and (len(cand) > max_chars or w["end"] - cur[0]["start"] > max_dur):
                out.append({"start": cur[0]["start"], "end": cur[-1]["end"],
                            "text": " ".join(x["word"] for x in cur), "words": cur,
                            "speaker": s.get("speaker", "")})
                cur = []
            cur.append(w)
        if cur:
            out.append({"start": cur[0]["start"], "end": cur[-1]["end"],
                        "text": " ".join(x["word"] for x in cur), "words": cur,
                        "speaker": s.get("speaker", "")})
    return out
