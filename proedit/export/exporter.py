"""Export: renders the timeline with the same compositor as the preview and encodes
with FFmpeg (NVIDIA NVENC when available, CPU encoders otherwise)."""
from __future__ import annotations

import os
import queue
import subprocess
import tempfile
import threading
import time
from dataclasses import dataclass, asdict, field
from pathlib import Path

import numpy as np

from .. import ffmpeg_util
from ..audio.mixer import Mixer
from ..core.model import Project
from ..media.decoder import SAMPLE_RATE
from ..render.compositor import Compositor

CONTAINERS = {
    "mp4": {"video": ["h264", "hevc", "av1"], "audio": ["aac", "mp3"]},
    "mov": {"video": ["h264", "hevc", "prores"], "audio": ["aac", "pcm"]},
    "mkv": {"video": ["h264", "hevc", "av1", "vp9"], "audio": ["aac", "flac", "opus", "pcm"]},
    "avi": {"video": ["mpeg4", "h264"], "audio": ["mp3", "pcm"]},
    "webm": {"video": ["vp9", "av1"], "audio": ["opus"]},
}

SPEEDS = ["Fastest", "Fast", "Balanced", "Quality", "Best"]
_NV_PRESET = {"Fastest": "p1", "Fast": "p3", "Balanced": "p4", "Quality": "p6", "Best": "p7"}
_X_PRESET = {"Fastest": "ultrafast", "Fast": "veryfast", "Balanced": "medium", "Quality": "slow", "Best": "veryslow"}
_SVT_PRESET = {"Fastest": "12", "Fast": "10", "Balanced": "8", "Quality": "6", "Best": "4"}
_VP9_SPEED = {"Fastest": "8", "Fast": "5", "Balanced": "3", "Quality": "2", "Best": "1"}


@dataclass
class ExportSettings:
    path: str = ""
    container: str = "mp4"
    vcodec: str = "h264"
    hardware: bool = True                # use NVENC when possible
    width: int = 1920
    height: int = 1080
    fps: float = 30.0
    rate_mode: str = "quality"           # quality | bitrate
    quality: int = 20                    # CRF/CQ (lower = better)
    bitrate_kbps: int = 16000
    speed: str = "Balanced"
    acodec: str = "aac"
    abitrate_kbps: int = 320
    sample_rate: int = 48000
    range_start: float = 0.0
    range_end: float = -1.0              # -1 = sequence end
    burn_captions: bool = True
    sidecar_srt: bool = False
    include_audio: bool = True
    include_video: bool = True

    def to_dict(self):
        return asdict(self)


PRESETS = {
    "YouTube 1080p": dict(container="mp4", vcodec="h264", width=1920, height=1080, fps=30, rate_mode="bitrate", bitrate_kbps=16000, acodec="aac", abitrate_kbps=384),
    "YouTube 1440p": dict(container="mp4", vcodec="h264", width=2560, height=1440, fps=30, rate_mode="bitrate", bitrate_kbps=24000, acodec="aac", abitrate_kbps=384),
    "YouTube 4K": dict(container="mp4", vcodec="hevc", width=3840, height=2160, fps=30, rate_mode="bitrate", bitrate_kbps=45000, acodec="aac", abitrate_kbps=384),
    "YouTube Shorts": dict(container="mp4", vcodec="h264", width=1080, height=1920, fps=30, rate_mode="bitrate", bitrate_kbps=12000, acodec="aac", abitrate_kbps=256),
    "TikTok": dict(container="mp4", vcodec="h264", width=1080, height=1920, fps=30, rate_mode="bitrate", bitrate_kbps=10000, acodec="aac", abitrate_kbps=256),
    "Instagram Reels": dict(container="mp4", vcodec="h264", width=1080, height=1920, fps=30, rate_mode="bitrate", bitrate_kbps=8000, acodec="aac", abitrate_kbps=256),
    "Twitch (1080p60 6 Mbps)": dict(container="mp4", vcodec="h264", width=1920, height=1080, fps=60, rate_mode="bitrate", bitrate_kbps=6000, acodec="aac", abitrate_kbps=160),
    "High Quality 1080p": dict(container="mp4", vcodec="h264", width=1920, height=1080, rate_mode="quality", quality=16, speed="Quality", acodec="aac", abitrate_kbps=320),
    "High Quality 4K (HEVC)": dict(container="mp4", vcodec="hevc", width=3840, height=2160, rate_mode="quality", quality=18, speed="Quality", acodec="aac", abitrate_kbps=320),
    "720p (small file)": dict(container="mp4", vcodec="h264", width=1280, height=720, rate_mode="quality", quality=24, acodec="aac", abitrate_kbps=160),
    "8K (HEVC, NVENC recommended)": dict(container="mp4", vcodec="hevc", width=7680, height=4320, rate_mode="bitrate", bitrate_kbps=100000, acodec="aac", abitrate_kbps=384),
    "ProRes 422 HQ master (MOV)": dict(container="mov", vcodec="prores", rate_mode="quality", acodec="pcm"),
    "WebM VP9": dict(container="webm", vcodec="vp9", rate_mode="quality", quality=30, acodec="opus", abitrate_kbps=192),
    "MKV AV1": dict(container="mkv", vcodec="av1", rate_mode="quality", quality=28, acodec="opus", abitrate_kbps=192),
    "AVI (MPEG-4, legacy)": dict(container="avi", vcodec="mpeg4", rate_mode="bitrate", bitrate_kbps=12000, acodec="mp3", abitrate_kbps=320),
}

VERTICAL_PRESETS = {"YouTube Shorts", "TikTok", "Instagram Reels"}


def apply_preset(s: ExportSettings, name: str, seq=None) -> ExportSettings:
    for k, v in PRESETS[name].items():
        setattr(s, k, v)
    if "fps" not in PRESETS[name] and seq is not None:
        s.fps = seq.fps
    if "width" not in PRESETS[name] and seq is not None:
        s.width, s.height = seq.width, seq.height
    return s


def video_encoder_args(s: ExportSettings) -> tuple[list[str], str]:
    """Returns (ffmpeg args, human-readable encoder name)."""
    nv = s.hardware
    vc = s.vcodec
    q = str(s.quality)
    br = f"{s.bitrate_kbps}k"
    if vc in ("h264", "hevc", "av1") and nv and ffmpeg_util.encoder_works(f"{vc}_nvenc"):
        enc = f"{vc}_nvenc"
        a = ["-c:v", enc, "-preset", _NV_PRESET[s.speed], "-tune", "hq"]
        if s.rate_mode == "quality":
            a += ["-rc", "vbr", "-cq", q, "-b:v", "0"]
        else:
            a += ["-rc", "vbr", "-b:v", br, "-maxrate", f"{int(s.bitrate_kbps * 1.5)}k",
                  "-bufsize", f"{s.bitrate_kbps * 2}k"]
        if vc != "av1":
            a += ["-spatial-aq", "1", "-temporal-aq", "1", "-rc-lookahead", "20"]
        a += ["-pix_fmt", "yuv420p" if vc == "h264" else "yuv420p"]
        return a, f"NVIDIA NVENC ({vc.upper()})"
    if vc == "h264":
        a = ["-c:v", "libx264", "-preset", _X_PRESET[s.speed]]
        a += ["-crf", q] if s.rate_mode == "quality" else ["-b:v", br, "-maxrate", f"{int(s.bitrate_kbps * 1.5)}k", "-bufsize", f"{s.bitrate_kbps * 2}k"]
        return a + ["-pix_fmt", "yuv420p"], "CPU x264"
    if vc == "hevc":
        a = ["-c:v", "libx265", "-preset", _X_PRESET[s.speed], "-tag:v", "hvc1"]
        a += ["-crf", q] if s.rate_mode == "quality" else ["-b:v", br]
        return a + ["-pix_fmt", "yuv420p"], "CPU x265"
    if vc == "av1":
        a = ["-c:v", "libsvtav1", "-preset", _SVT_PRESET[s.speed]]
        a += ["-crf", q] if s.rate_mode == "quality" else ["-b:v", br]
        return a + ["-pix_fmt", "yuv420p"], "CPU SVT-AV1"
    if vc == "vp9":
        a = ["-c:v", "libvpx-vp9", "-row-mt", "1", "-cpu-used", _VP9_SPEED[s.speed]]
        a += ["-crf", q, "-b:v", "0"] if s.rate_mode == "quality" else ["-b:v", br]
        return a + ["-pix_fmt", "yuv420p"], "CPU VP9"
    if vc == "prores":
        return ["-c:v", "prores_ks", "-profile:v", "3", "-pix_fmt", "yuv422p10le"], "ProRes 422 HQ"
    if vc == "mpeg4":
        a = ["-c:v", "mpeg4", "-q:v", "3"] if s.rate_mode == "quality" else ["-c:v", "mpeg4", "-b:v", br]
        return a + ["-pix_fmt", "yuv420p"], "MPEG-4 Part 2"
    raise ValueError(f"Unsupported codec {vc}")


def audio_encoder_args(s: ExportSettings) -> list[str]:
    ab = f"{s.abitrate_kbps}k"
    return {
        "aac": ["-c:a", "aac", "-b:a", ab],
        "mp3": ["-c:a", "libmp3lame", "-b:a", ab],
        "opus": ["-c:a", "libopus", "-b:a", ab],
        "flac": ["-c:a", "flac"],
        "pcm": ["-c:a", "pcm_s16le"],
    }[s.acodec] + ["-ar", str(s.sample_rate)]


class ExportJob:
    """Runs an export in a background thread. Poll .progress / .status / .done."""

    def __init__(self, project: Project, seq_id: str, settings: ExportSettings):
        # export works on a private copy so the user can keep editing
        self.project = Project.from_dict(project.to_dict())
        self.seq = self.project.sequence_by_id(seq_id)
        self.s = settings
        self.progress = 0.0
        self.status = "Waiting"
        self.error = ""
        self.done = False
        self.cancelled = False
        self.encoder_name = ""
        self.fps_rate = 0.0
        self.eta = 0.0
        self._thread = None

    def start(self):
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def cancel(self):
        self.cancelled = True

    def wait(self, timeout=None):
        if self._thread:
            self._thread.join(timeout)

    def _run(self):
        try:
            self._export()
            if self.cancelled:
                self.status = "Cancelled"
            else:
                self.status = "Finished"
                self.progress = 1.0
        except Exception as e:
            import traceback
            self.error = f"{e}\n{traceback.format_exc()[-1500:]}"
            self.status = "Failed"
        finally:
            self.done = True

    def _export(self):
        s, seq = self.s, self.seq
        start = max(0.0, s.range_start)
        end = seq.duration if s.range_end < 0 else min(s.range_end, seq.duration)
        if end - start <= 0:
            raise RuntimeError("Nothing to export: the timeline is empty.")
        if s.vcodec == "h264" and (s.width > 4096 or s.height > 4096):
            raise RuntimeError("H.264 supports at most 4096 pixels; use HEVC or AV1 for 8K.")
        W, H = s.width - s.width % 2, s.height - s.height % 2
        fps = s.fps
        nframes = max(1, int(round((end - start) * fps)))
        tmpdir = tempfile.mkdtemp(prefix="proedit_export_")
        audio_file = os.path.join(tmpdir, "audio.f32")

        # 1. audio mixdown to a raw file (chunked, low memory)
        has_audio = s.include_audio and any(t.clips for t in seq.audio_tracks)
        if has_audio:
            self.status = "Mixing audio"
            mixer = Mixer(self.project)
            chunk = 10.0
            total = end - start
            with open(audio_file, "wb") as f:
                t = start
                while t < end and not self.cancelled:
                    d = min(chunk, end - t)
                    buf = mixer.mix(seq, t, int(round(d * SAMPLE_RATE)))
                    f.write(np.clip(buf, -1, 1).astype("<f4").tobytes())
                    t += d
                    self.progress = 0.05 * (t - start) / total
        if self.cancelled:
            return

        # 2. ffmpeg process
        venc, self.encoder_name = video_encoder_args(s)
        args = ["-y", "-v", "error"]
        if s.include_video:
            args += ["-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", f"{fps}", "-i", "-"]
        if has_audio:
            args += ["-f", "f32le", "-ar", str(SAMPLE_RATE), "-ac", "2", "-i", audio_file]
        if s.include_video:
            args += venc + ["-r", f"{fps}"]
            if s.container in ("mp4", "mov"):
                args += ["-movflags", "+faststart"]
            args += ["-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709"]
        else:
            args += ["-vn"]
        if has_audio:
            args += audio_encoder_args(s)
            if s.include_video:
                args += ["-shortest"]
        args += [s.path]
        Path(s.path).parent.mkdir(parents=True, exist_ok=True)
        err_file = open(os.path.join(tmpdir, "ffmpeg.log"), "wb")
        proc = ffmpeg_util.popen(args, stdin=subprocess.PIPE if s.include_video else None,
                                 stdout=subprocess.DEVNULL, stderr=err_file)

        # 3. render frames on this thread, write in a writer thread
        if s.include_video:
            self.status = f"Rendering ({self.encoder_name})"
            comp = Compositor(self.project, use_proxies=False)
            comp.draw_captions = s.burn_captions
            q: queue.Queue = queue.Queue(maxsize=8)
            werr = []

            def writer():
                try:
                    while True:
                        item = q.get()
                        if item is None:
                            break
                        proc.stdin.write(item)
                except Exception as e:  # broken pipe -> ffmpeg failed
                    werr.append(e)

            wt = threading.Thread(target=writer, daemon=True)
            wt.start()
            t_begin = time.time()
            try:
                for i in range(nframes):
                    if self.cancelled or werr:
                        break
                    t = start + i / fps
                    frame = comp.render(seq, t, W, H)
                    q.put(frame.tobytes())
                    if i % 5 == 0:
                        el = time.time() - t_begin
                        self.fps_rate = (i + 1) / max(el, 1e-6)
                        self.eta = (nframes - i - 1) / max(self.fps_rate, 1e-6)
                        self.progress = 0.05 + 0.95 * (i + 1) / nframes
            finally:
                q.put(None)
                wt.join()
                comp.close()
                try:
                    proc.stdin.close()
                except Exception:
                    pass
        else:
            self.status = "Encoding audio"
        if self.cancelled:
            proc.kill()
            proc.wait()
            try:
                os.remove(s.path)
            except OSError:
                pass
            return
        proc.wait()
        err_file.close()
        if proc.returncode != 0:
            log = Path(err_file.name).read_text(errors="ignore")[-1500:]
            raise RuntimeError(f"FFmpeg failed ({self.encoder_name}):\n{log}")
        if s.sidecar_srt and seq.captions.get("segments"):
            from ..captions.subtitles import to_srt
            segs = [dict(x, start=x["start"] - start, end=x["end"] - start)
                    for x in seq.captions["segments"] if x["end"] > start and x["start"] < end]
            Path(s.path).with_suffix(".srt").write_text(to_srt(segs), encoding="utf-8")
        try:
            os.remove(audio_file)
        except OSError:
            pass
