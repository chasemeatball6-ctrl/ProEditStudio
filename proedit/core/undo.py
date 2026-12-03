"""Snapshot-based undo/redo.

Every edit is wrapped as   with undo.edit("Split clip"): ...mutate project...
A JSON snapshot of the project before the edit is pushed on the stack. This is
simple and extremely robust: undo can never get out of sync with the model.
"""
from __future__ import annotations

import json
from contextlib import contextmanager
from typing import Callable

from .model import Project


class UndoManager:
    def __init__(self, get_project: Callable[[], Project], set_project: Callable[[Project], None],
                 limit: int = 300):
        self._get = get_project
        self._set = set_project
        self._undo: list[tuple[str, str]] = []
        self._redo: list[tuple[str, str]] = []
        self.limit = limit
        self._depth = 0
        self.listeners: list[Callable[[], None]] = []
        self.dirty = False

    def _snap(self) -> str:
        return json.dumps(self._get().to_dict())

    @contextmanager
    def edit(self, label: str):
        if self._depth > 0:          # nested edits collapse into the outer one
            self._depth += 1
            try:
                yield
            finally:
                self._depth -= 1
            return
        before = self._snap()
        self._depth = 1
        try:
            yield
        except Exception:
            # roll back a failed edit
            self._set(Project.from_dict(json.loads(before)))
            raise
        finally:
            self._depth = 0
        if self._snap() != before:
            self._undo.append((label, before))
            if len(self._undo) > self.limit:
                self._undo.pop(0)
            self._redo.clear()
            self.dirty = True
            self._notify()

    def push_snapshot(self, label: str, before_json: str):
        """Register an edit that was performed interactively (e.g. a drag)."""
        if before_json == self._snap():
            return
        self._undo.append((label, before_json))
        if len(self._undo) > self.limit:
            self._undo.pop(0)
        self._redo.clear()
        self.dirty = True
        self._notify()

    def snapshot(self) -> str:
        return self._snap()

    def can_undo(self):
        return bool(self._undo)

    def can_redo(self):
        return bool(self._redo)

    def undo_label(self):
        return self._undo[-1][0] if self._undo else ""

    def redo_label(self):
        return self._redo[-1][0] if self._redo else ""

    def undo(self):
        if not self._undo:
            return
        label, snap = self._undo.pop()
        self._redo.append((label, self._snap()))
        self._set(Project.from_dict(json.loads(snap)))
        self.dirty = True
        self._notify()

    def redo(self):
        if not self._redo:
            return
        label, snap = self._redo.pop()
        self._undo.append((label, self._snap()))
        self._set(Project.from_dict(json.loads(snap)))
        self.dirty = True
        self._notify()

    def clear(self):
        self._undo.clear()
        self._redo.clear()
        self.dirty = False
        self._notify()

    def _notify(self):
        for cb in list(self.listeners):
            cb()
