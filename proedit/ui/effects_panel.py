"""Effects browser: video effects, transitions, audio effects, looks and user presets."""
from __future__ import annotations

import json

from PySide6.QtCore import Qt, QMimeData, Signal
from PySide6.QtGui import QDrag
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QTreeWidget, QTreeWidgetItem, QLineEdit, QLabel,
                               QPushButton, QHBoxLayout, QMenu, QAbstractItemView)

from ..audio.dsp import AUDIO_EFFECTS, create_audio_effect
from ..render.effects import EFFECTS, LOOKS, create_effect, look_effects, load_presets, instantiate_preset, delete_preset
from ..render.transitions import TRANSITIONS
from .timeline import MIME_EFFECT


class EffectTree(QTreeWidget):
    def __init__(self):
        super().__init__()
        self.setHeaderHidden(True)
        self.setDragEnabled(True)
        self.setSelectionMode(QAbstractItemView.SingleSelection)

    def startDrag(self, actions):
        it = self.currentItem()
        if it is None or not it.data(0, Qt.UserRole):
            return
        md = QMimeData()
        md.setData(MIME_EFFECT, json.dumps(it.data(0, Qt.UserRole)).encode())
        d = QDrag(self)
        d.setMimeData(md)
        d.exec(Qt.CopyAction)


class EffectsPanel(QWidget):
    def __init__(self, state):
        super().__init__()
        self.state = state
        lay = QVBoxLayout(self)
        lay.setContentsMargins(4, 4, 4, 4)
        self.search = QLineEdit()
        self.search.setPlaceholderText("🔍 Search effects…")
        self.search.textChanged.connect(self.refresh)
        lay.addWidget(self.search)
        self.tree = EffectTree()
        self.tree.itemDoubleClicked.connect(lambda it, c: self.apply(it.data(0, Qt.UserRole)))
        self.tree.setContextMenuPolicy(Qt.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self._menu)
        lay.addWidget(self.tree, 1)
        row = QHBoxLayout()
        b = QPushButton("Apply to selected clip")
        b.setProperty("accent", True)
        b.clicked.connect(lambda: self.apply(self.tree.currentItem().data(0, Qt.UserRole) if self.tree.currentItem() else None))
        row.addWidget(b)
        lay.addLayout(row)
        hint = QLabel("Double-click or drag onto a clip.")
        hint.setProperty("dim", True)
        lay.addWidget(hint)
        state.mode_changed.connect(lambda m: self.refresh())
        self.refresh()

    def refresh(self):
        q = self.search.text().lower().strip()
        pro = self.state.mode == "pro"
        self.tree.clear()

        def cat(name):
            it = QTreeWidgetItem([name])
            f = it.font(0)
            f.setBold(True)
            it.setFont(0, f)
            self.tree.addTopLevelItem(it)
            return it

        looks = cat("✨ One-Click Looks")
        for name in LOOKS:
            if q and q not in name.lower():
                continue
            it = QTreeWidgetItem([name])
            it.setData(0, Qt.UserRole, {"kind": "look", "id": name})
            looks.addChild(it)
        presets = load_presets()
        if presets:
            pc = cat("⭐ My Presets")
            for name in presets:
                if q and q not in name.lower():
                    continue
                it = QTreeWidgetItem([name])
                it.setData(0, Qt.UserRole, {"kind": "preset", "id": name})
                pc.addChild(it)
        cats = {}
        for eid, spec in EFFECTS.items():
            if spec.pro and not pro:
                continue
            if q and q not in spec.name.lower() and q not in spec.category.lower():
                continue
            parent = cats.get(spec.category) or cats.setdefault(spec.category, cat(f"🎨 Video · {spec.category}"))
            it = QTreeWidgetItem([spec.name])
            it.setToolTip(0, spec.description or spec.name)
            it.setData(0, Qt.UserRole, {"kind": "video", "id": eid})
            parent.addChild(it)
        tr = cat("🔀 Transitions")
        for k, v in TRANSITIONS.items():
            if q and q not in v.lower():
                continue
            it = QTreeWidgetItem([v])
            it.setData(0, Qt.UserRole, {"kind": "transition", "id": k})
            tr.addChild(it)
        au = cat("🎚 Audio Effects")
        for k, (name, _) in AUDIO_EFFECTS.items():
            if q and q not in name.lower():
                continue
            it = QTreeWidgetItem([name])
            it.setData(0, Qt.UserRole, {"kind": "audio", "id": k})
            au.addChild(it)
        for i in range(self.tree.topLevelItemCount()):
            top = self.tree.topLevelItem(i)
            top.setExpanded(bool(q) or i < 2 or top.childCount() < 12)
            top.setHidden(top.childCount() == 0)

    def _menu(self, pos):
        it = self.tree.itemAt(pos)
        if it is None or not it.data(0, Qt.UserRole):
            return
        d = it.data(0, Qt.UserRole)
        m = QMenu(self)
        m.addAction("Apply to selected clip(s)", lambda: self.apply(d))
        if d["kind"] == "preset":
            m.addAction("Delete preset", lambda: (delete_preset(d["id"]), self.refresh()))
        m.exec(self.tree.viewport().mapToGlobal(pos))

    def apply(self, d):
        st = self.state
        if not d:
            return
        clips = st.selected_clips()
        if not clips:
            st.status.emit("Select a clip first")
            return
        aclips = [c for c in clips if any(c in t.clips for t in st.seq.audio_tracks)]
        vclips = [c for c in clips if c not in aclips]
        kind = d["kind"]
        with st.edit("Apply effect"):
            if kind == "video":
                for c in vclips:
                    c.effects.append(create_effect(d["id"]))
            elif kind == "look":
                for c in vclips:
                    c.effects.extend(look_effects(d["id"]))
            elif kind == "preset":
                p = load_presets().get(d["id"], [])
                for c in vclips:
                    c.effects.extend(instantiate_preset(p))
            elif kind == "transition":
                for c in vclips:
                    c.transition_in = {"type": d["id"], "duration": min(0.75, c.duration / 2)}
            elif kind == "audio":
                for c in aclips:
                    c.audio_effects.append(create_audio_effect(d["id"]))
        if kind == "audio" and not aclips:
            st.status.emit("Audio effects apply to clips on audio tracks")
        elif kind != "audio" and not vclips:
            st.status.emit("Video effects apply to clips on video tracks")
        else:
            st.status.emit("Effect applied")
        st.selection_changed.emit()
