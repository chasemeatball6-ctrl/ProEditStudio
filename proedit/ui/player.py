"""Playback engine: background frame rendering + audio output, synced to a clock."""
from __future__ import annotations

import collections
import logging
import threading
import time

import numpy as np
from PySide6.QtCore import QObject, QTimer, Signal, QElapsedTimer, Qt
from PySide6.QtGui import QImage

from ..audio.mixer import Mixer
from ..media.decoder import SAMPLE_RATE
from ..render.compositor import Compositor
from .state import snapshot

log = logging.getLogger("proedit")


def array_to_qimage(arr: np.ndarray) -> QImage:
    h, w = arr.shape[:2]
    arr = np.ascontiguousarray(arr)
    img = QImage(arr.data, w, h, w * 3, QImage.Format_RGB888)
    return img.copy()


class RenderThread(threading.Thread):
    """Renders frames off the UI thread. Scrub requests: latest wins. Play: read-ahead."""

    def __init__(self, player):
        super().__init__(daemon=True)
        self.player = player
        self.cv = threading.Condition()
        self.request = None            # (t, w, h)
        self.play_from = None          # (start_frame, w, h, rate)
        self.buffer: dict[int, QImage] = {}
        self.stop_flag = False
        self.version = -1
        self.project = None
        self.comp = None
        self.cur_frame = 0

    def _sync_project(self):
        st = self.player.state
        if self.version != st.version or self.project is None:
            self.project = snapshot(st.project)
            self.version = st.version
            if self.comp is None:
                self.comp = Compositor(self.project)
            else:
                self.comp.set_project(self.project)

    def run(self):
        while not self.stop_flag:
            with self.cv:
                while not self.stop_flag and self.request is None and self.play_from is None:
                    self.cv.wait(0.2)
                req = self.request
                self.request = None
                play = self.play_from
            if self.stop_flag:
                break
            try:
                if req is not None:
                    self._sync_project()
                    t, w, h = req
                    arr = self.comp.render(self.project.sequence, t, w, h)
                    self.player.frame_ready.emit(array_to_qimage(arr), t)
                elif play is not None:
                    self._play_step(play)
            except Exception as e:
                log.exception("render error: %s", e)
                time.sleep(0.05)
        if self.comp:
            self.comp.close()

    def _play_step(self, play):
        start_frame, w, h, rate = play
        fps = self.project.sequence.fps if self.project else 30
        ahead = 10
        cur = self.cur_frame
        step = 1 if rate > 0 else -1
        # skip frames when playing faster than real time
        stride = max(1, int(round(abs(rate))))
        target = None
        for k in range(0, ahead * stride, stride):
            f = cur + step * k
            if f < 0:
                break
            if f not in self.buffer:
                target = f
                break
        if target is None:
            time.sleep(0.004)
            return
        self._sync_project()
        t = target / fps
        if t > self.project.sequence.duration + 0.5:
            time.sleep(0.01)
            return
        arr = self.comp.render(self.project.sequence, t, w, h)
        img = array_to_qimage(arr)
        with self.cv:
            if self.play_from is play:
                self.buffer[target] = img
                for k in [k for k in self.buffer if (k - cur) * step < -2]:
                    del self.buffer[k]


class AudioThread(threading.Thread):
    def __init__(self, player, start_t: float):
        super().__init__(daemon=True)
        self.player = player
        self.t = start_t
        self.queue: collections.deque = collections.deque()
        self.stop_flag = False
        self.chunk = 0.1
        self.mixer = None
        self.version = -1

    def run(self):
        st = self.player.state
        project = None
        while not self.stop_flag:
            if len(self.queue) >= 4:
                time.sleep(0.01)
                continue
            if self.version != st.version or project is None:
                project = snapshot(st.project)
                self.mixer = Mixer(project)
                self.version = st.version
            n = int(self.chunk * SAMPLE_RATE)
            try:
                buf = self.mixer.mix(project.sequence, self.t, n)
                self.player.levels_ready.emit(dict(self.mixer.levels))
            except Exception as e:
                log.exception("audio mix error %s", e)
                buf = np.zeros((n, 2), np.float32)
            self.queue.append(np.clip(buf, -1, 1).astype("<f4").tobytes())
            self.t += self.chunk


class Player(QObject):
    frame_ready = Signal(QImage, float)
    levels_ready = Signal(dict)
    playing_changed = Signal(bool)

    def __init__(self, state):
        super().__init__()
        self.state = state
        state.player = self
        self.quality = "auto"        # auto | full | half | quarter
        self.target_size = (960, 540)
        self.playing = False
        self.rate = 1.0
        self.loop = False
        self.render = RenderThread(self)
        self.render.start()
        self.timer = QTimer(self)
        self.timer.setTimerType(Qt.PreciseTimer)
        self.timer.timeout.connect(self._tick)
        self.clock = QElapsedTimer()
        self.play_t0 = 0.0
        self.audio_thread = None
        self.sink = None
        self.io = None
        self._audio_ok = True
        self.levels_ready.connect(state.levels)
        state.time_changed.connect(self._on_time)
        state.project_changed.connect(self._on_project)

    # ---------------------------------------------------------------
    def shutdown(self):
        self.stop()
        self.render.stop_flag = True
        with self.render.cv:
            self.render.cv.notify_all()
        self.render.join(1.0)

    def render_size(self):
        seq = self.state.seq
        w, h = self.target_size
        q = self.quality
        if q == "auto":
            hw = self.state.hardware
            factor = hw.preview_scale if hw else 0.5
        else:
            factor = {"full": 1.0, "half": 0.5, "quarter": 0.25}[q]
        sw, sh = seq.width * factor, seq.height * factor
        k = min(1.0, w / max(1, seq.width), h / max(1, seq.height))
        # never bigger than the widget or the chosen quality
        k = min(k, sw / seq.width)
        rw = max(16, int(seq.width * k) // 2 * 2)
        rh = max(16, int(seq.height * k) // 2 * 2)
        return rw, rh

    def request_frame(self, t: float | None = None):
        if self.playing:
            return
        t = self.state.time if t is None else t
        w, h = self.render_size()
        with self.render.cv:
            self.render.request = (t, w, h)
            self.render.cv.notify_all()

    def _on_time(self, t):
        if not self.playing:
            self.request_frame(t)

    def _on_project(self):
        if self.playing:
            with self.render.cv:
                self.render.buffer.clear()
        else:
            self.request_frame()

    # ---------------------------------------------------------------
    def toggle(self):
        if self.playing:
            self.stop()
        else:
            self.play()

    def play(self, rate: float = 1.0):
        if self.playing:
            self.stop()
        seq = self.state.seq
        if seq.duration <= 0:
            return
        self.rate = rate
        t = self.state.time
        if rate > 0 and t >= seq.duration - 1e-3:
            t = 0.0
            self.state.set_time(0.0)
        self.play_t0 = t
        fps = seq.fps
        w, h = self.render_size()
        with self.render.cv:
            self.render.buffer.clear()
            self.render.cur_frame = int(round(t * fps))
            self.render.play_from = (self.render.cur_frame, w, h, rate)
            self.render.request = None
            self.render.cv.notify_all()
        self.playing = True
        if abs(rate - 1.0) < 1e-6:
            self._start_audio(t)
        self.clock.start()
        self.timer.start(max(4, int(500 / fps)))
        self.playing_changed.emit(True)

    def stop(self):
        if not self.playing:
            return
        self.playing = False
        self.timer.stop()
        with self.render.cv:
            self.render.play_from = None
            self.render.buffer.clear()
        self._stop_audio()
        self.playing_changed.emit(False)
        self.request_frame()

    def _start_audio(self, t):
        try:
            from PySide6.QtMultimedia import QAudioFormat, QAudioSink, QMediaDevices
            fmt = QAudioFormat()
            fmt.setSampleRate(SAMPLE_RATE)
            fmt.setChannelCount(2)
            fmt.setSampleFormat(QAudioFormat.Float)
            dev = QMediaDevices.defaultAudioOutput()
            if dev is None or dev.isNull() or not dev.isFormatSupported(fmt):
                raise RuntimeError("no audio output")
            self.sink = QAudioSink(dev, fmt, self)
            self.sink.setBufferSize(int(SAMPLE_RATE * 8 * 0.25))
            self.io = self.sink.start()
            self.audio_thread = AudioThread(self, t)
            self.audio_thread.start()
            self._pending = b""
        except Exception as e:
            log.info("audio playback disabled: %s", e)
            self.sink = None
            self.io = None

    def _stop_audio(self):
        if self.audio_thread:
            self.audio_thread.stop_flag = True
            self.audio_thread = None
        if self.sink:
            try:
                self.sink.stop()
            except Exception:
                pass
            self.sink.deleteLater()
            self.sink = None
            self.io = None

    def _feed_audio(self):
        if not (self.sink and self.io and self.audio_thread):
            return
        free = self.sink.bytesFree()
        while free > 0:
            if not self._pending:
                if not self.audio_thread.queue:
                    break
                self._pending = self.audio_thread.queue.popleft()
            n = self.io.write(self._pending[:free])
            if n <= 0:
                break
            self._pending = self._pending[n:]
            free -= n

    def _tick(self):
        seq = self.state.seq
        fps = seq.fps
        self._feed_audio()
        t = self.play_t0 + self.clock.elapsed() / 1000.0 * self.rate
        end = seq.duration
        lo = self.state.in_point if (self.loop and self.state.in_point is not None) else 0.0
        hi = self.state.out_point if (self.loop and self.state.out_point is not None) else end
        if self.rate > 0 and t >= hi:
            if self.loop:
                self.stop()
                self.state.set_time(lo)
                self.play()
                return
            self.stop()
            self.state.set_time(end)
            return
        if self.rate < 0 and t <= 0:
            self.stop()
            self.state.set_time(0.0)
            return
        f = int(t * fps)
        with self.render.cv:
            self.render.cur_frame = f
            img = None
            best = None
            for k in self.render.buffer:
                if k <= f if self.rate > 0 else k >= f:
                    if best is None or abs(f - k) < abs(f - best):
                        best = k
            if best is not None:
                img = self.render.buffer.pop(best)
                for k in [k for k in self.render.buffer if (k < best if self.rate > 0 else k > best)]:
                    del self.render.buffer[k]
            self.render.cv.notify_all()
        self.state.time = t
        self.state.time_changed.emit(t)
        if img is not None:
            self.frame_ready.emit(img, t)
