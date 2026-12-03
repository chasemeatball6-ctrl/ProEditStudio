"""Central application state shared by all panels."""
from __future__ import annotations

import json
import traceback

from PySide6.QtCore import QObject, Signal, QRunnable, QThreadPool, Slot

from ..core.model import Project
from ..core.undo import UndoManager


class AppState(QObject):
    project_changed = Signal()          # anything in the project changed (re-read model)
    project_replaced = Signal()         # whole project swapped (open/new/undo)
    selection_changed = Signal()
    time_changed = Signal(float)
    media_changed = Signal()
    mode_changed = Signal(str)
    status = Signal(str)
    levels = Signal(dict)               # audio levels during playback
    tasks_changed = Signal()

    def __init__(self, hardware=None):
        super().__init__()
        self.project = Project.create()
        self.project_path: str | None = None
        self.hardware = hardware
        self.selection: list[str] = []          # selected clip ids
        self.selected_caption: int = -1
        self.time = 0.0
        self.in_point: float | None = None
        self.out_point: float | None = None
        self.version = 0                        # bumped on every change (render threads re-snapshot)
        self.undo = UndoManager(lambda: self.project, self._set_project_from_undo)
        self.undo.listeners.append(self._on_undo_change)
        self.clipboard: list = []
        self.tasks: list = []
        self.pool = QThreadPool.globalInstance()
        self.pool.setMaxThreadCount(max(2, self.pool.maxThreadCount()))
        self.player = None

    # ---- project ---------------------------------------------------------
    @property
    def seq(self):
        return self.project.sequence

    def set_project(self, project: Project, path: str | None = None):
        self.project = project
        self.project_path = path
        self.selection = []
        self.time = 0.0
        self.in_point = self.out_point = None
        self.undo.clear()
        self.version += 1
        self.project_replaced.emit()
        self.project_changed.emit()
        self.media_changed.emit()
        self.selection_changed.emit()
        self.time_changed.emit(0.0)

    def _set_project_from_undo(self, project: Project):
        self.project = project
        ids = {c.id for t in project.sequence.all_tracks() for c in t.clips}
        self.selection = [s for s in self.selection if s in ids]

    def _on_undo_change(self):
        self.version += 1
        self.project_changed.emit()
        self.media_changed.emit()
        self.selection_changed.emit()

    def edit(self, label: str):
        return self.undo.edit(label)

    def changed(self, media=False):
        """Call after modifying the project outside undo.edit (e.g. live slider drags)."""
        self.version += 1
        self.project_changed.emit()
        if media:
            self.media_changed.emit()

    # ---- selection ---------------------------------------------------------
    def selected_clips(self):
        out = []
        for t in self.seq.all_tracks():
            for c in t.clips:
                if c.id in self.selection:
                    out.append(c)
        return out

    def primary_clip(self):
        sel = self.selected_clips()
        if not sel:
            return None
        # prefer the clip clicked first
        for cid in self.selection:
            for c in sel:
                if c.id == cid:
                    return c
        return sel[0]

    def select(self, ids: list[str]):
        self.selection = list(ids)
        self.selection_changed.emit()

    def set_time(self, t: float):
        t = max(0.0, t)
        if abs(t - self.time) < 1e-9:
            return
        self.time = t
        self.time_changed.emit(t)

    def frame_step(self, n: int):
        fps = self.seq.fps
        f = round(self.time * fps) + n
        self.set_time(max(0, f) / fps)

    @property
    def mode(self):
        return self.project.mode

    def set_mode(self, mode: str):
        self.project.mode = mode
        self.mode_changed.emit(mode)

    # ---- background tasks ---------------------------------------------------
    def run_task(self, name: str, fn, on_done=None, on_error=None, cancellable=True):
        """Run fn(task) in the thread pool. fn may call task.set_progress(x) and check task.cancelled."""
        task = Task(name, fn)
        task.signals.finished.connect(lambda res: self._task_finished(task, res, on_done))
        task.signals.failed.connect(lambda err: self._task_failed(task, err, on_error))
        task.signals.progress.connect(lambda _p: self.tasks_changed.emit())
        self.tasks.append(task)
        self.tasks_changed.emit()
        self.status.emit(f"{name}…")
        self.pool.start(task)
        return task

    def _task_finished(self, task, res, cb):
        if task in self.tasks:
            self.tasks.remove(task)
        self.tasks_changed.emit()
        self.status.emit(f"{task.name}: done")
        if cb:
            try:
                cb(res)
            except Exception:
                traceback.print_exc()

    def _task_failed(self, task, err, cb):
        if task in self.tasks:
            self.tasks.remove(task)
        self.tasks_changed.emit()
        self.status.emit(f"{task.name}: {err.splitlines()[0] if err else 'failed'}")
        if cb:
            cb(err)
        else:
            from PySide6.QtWidgets import QMessageBox, QApplication
            w = QApplication.activeWindow()
            if not task.cancelled:
                QMessageBox.warning(w, task.name, err[-1200:])


class TaskSignals(QObject):
    finished = Signal(object)
    failed = Signal(str)
    progress = Signal(float)


class Task(QRunnable):
    def __init__(self, name, fn):
        super().__init__()
        self.name = name
        self.fn = fn
        self.progress = 0.0
        self.cancelled = False
        self.signals = TaskSignals()
        self.setAutoDelete(False)

    def set_progress(self, p: float):
        self.progress = float(p)
        self.signals.progress.emit(self.progress)

    def cancel(self):
        self.cancelled = True

    def is_cancelled(self):
        return self.cancelled

    @Slot()
    def run(self):
        try:
            res = self.fn(self)
            if self.cancelled:
                self.signals.failed.emit("Cancelled")
            else:
                self.signals.finished.emit(res)
        except Exception as e:
            self.signals.failed.emit(f"{e}\n\n{traceback.format_exc()}")


def snapshot(project: Project) -> Project:
    return Project.from_dict(json.loads(json.dumps(project.to_dict())))
