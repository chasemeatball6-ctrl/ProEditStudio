"""Media library: import files/folders, bins, thumbnails, proxies, relinking."""
from __future__ import annotations

import json
import os

import numpy as np
from PySide6.QtCore import Qt, QMimeData, QSize, Signal
from PySide6.QtGui import QImage, QIcon, QPixmap, QDrag, QColor, QPainter
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QTreeWidget, QTreeWidgetItem,
                               QPushButton, QLineEdit, QMenu, QFileDialog, QInputDialog, QMessageBox,
                               QAbstractItemView, QLabel, QToolButton)

from ..core import edit_ops, project_io
from ..core.model import MediaItem
from ..media import probe as probe_mod
from . import theme
from .timeline import MIME_MEDIA

ROLE_ID = Qt.UserRole
ROLE_BIN = Qt.UserRole + 1


def make_thumbnail(m: MediaItem, w=160, h=90) -> QImage:
    img = QImage(w, h, QImage.Format_RGB888)
    img.fill(QColor("#101014"))
    try:
        if m.kind == "image":
            from ..media.decoder import load_image_rgba
            k = min(w / max(1, m.width), h / max(1, m.height))
            tw, th = max(2, int(m.width * k)), max(2, int(m.height * k))
            arr = load_image_rgba(m.path, tw, th)
            src = QImage(arr.data, tw, th, tw * 4, QImage.Format_RGBA8888).copy()
            p = QPainter(img)
            p.drawImage((w - tw) // 2, (h - th) // 2, src)
            p.end()
        elif m.kind == "video" and not m.missing:
            from ..media.decoder import VideoDecoder
            d = VideoDecoder(m.path)
            k = min(w / max(1, m.width), h / max(1, m.height))
            tw, th = max(2, int(m.width * k) // 2 * 2), max(2, int(m.height * k) // 2 * 2)
            arr = d.get(min(1.0, m.duration * 0.1), tw, th)
            d.close()
            src = QImage(np.ascontiguousarray(arr).data, tw, th, tw * 3, QImage.Format_RGB888).copy()
            p = QPainter(img)
            p.drawImage((w - tw) // 2, (h - th) // 2, src)
            p.end()
        elif m.kind == "audio" and not m.missing:
            from ..media.decoder import get_audio_source
            pk = get_audio_source(m.path).peaks(100)
            p = QPainter(img)
            p.setPen(QColor(theme.BLUE))
            n = len(pk)
            for x in range(w):
                i0, i1 = int(x / w * n), int((x + 1) / w * n) + 1
                v = float(pk[i0:i1].max()) if i1 > i0 and i0 < n else 0
                p.drawLine(x, int(h / 2 - v * h / 2), x, int(h / 2 + v * h / 2))
            p.end()
    except Exception:
        pass
    return img


def _icon_for(m: MediaItem) -> str:
    return {"video": "🎬", "audio": "🎵", "image": "🖼", "sequence": "🎞", "multicam": "🎥"}.get(m.kind, "•")


def _fmt_dur(d):
    d = int(round(d))
    return f"{d // 3600}:{(d // 60) % 60:02d}:{d % 60:02d}" if d >= 3600 else f"{d // 60}:{d % 60:02d}"


class MediaTree(QTreeWidget):
    def __init__(self, panel):
        super().__init__()
        self.panel = panel
        self.setHeaderLabels(["Name", "Duration", "Info"])
        self.setColumnWidth(0, 230)
        self.setColumnWidth(1, 64)
        self.setIconSize(QSize(64, 36))
        self.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.setDragEnabled(True)
        self.setAcceptDrops(True)
        self.setDropIndicatorShown(True)
        self.setDragDropMode(QAbstractItemView.DragDrop)

    def mimeTypes(self):
        return [MIME_MEDIA, "text/uri-list"]

    def startDrag(self, actions):
        ids = [it.data(0, ROLE_ID) for it in self.selectedItems() if it.data(0, ROLE_ID)]
        if not ids:
            return
        md = QMimeData()
        md.setData(MIME_MEDIA, json.dumps(ids).encode())
        drag = QDrag(self)
        drag.setMimeData(md)
        it = self.selectedItems()[0]
        if not it.icon(0).isNull():
            drag.setPixmap(it.icon(0).pixmap(64, 36))
        drag.exec(Qt.CopyAction | Qt.MoveAction)

    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls() or e.mimeData().hasFormat(MIME_MEDIA):
            e.acceptProposedAction()

    def dragMoveEvent(self, e):
        e.acceptProposedAction()

    def dropEvent(self, e):
        md = e.mimeData()
        target = self.itemAt(e.position().toPoint())
        bin_path = ""
        if target is not None:
            bin_path = target.data(0, ROLE_BIN) if target.data(0, ROLE_BIN) is not None else ""
            if target.data(0, ROLE_ID):
                m = self.panel.state.project.media_by_id(target.data(0, ROLE_ID))
                bin_path = m.bin if m else ""
        if md.hasUrls() and not md.hasFormat(MIME_MEDIA):
            paths = [u.toLocalFile() for u in md.urls() if u.isLocalFile()]
            self.panel.import_paths(paths, bin_path)
        elif md.hasFormat(MIME_MEDIA):
            ids = json.loads(bytes(md.data(MIME_MEDIA)).decode())
            with self.panel.state.edit("Move to bin"):
                for mid in ids:
                    m = self.panel.state.project.media_by_id(mid)
                    if m:
                        m.bin = bin_path
        e.acceptProposedAction()


class MediaPanel(QWidget):
    imported = Signal(list)

    def __init__(self, state):
        super().__init__()
        self.state = state
        self.thumbs: dict[str, QIcon] = {}
        lay = QVBoxLayout(self)
        lay.setContentsMargins(4, 4, 4, 4)
        top = QHBoxLayout()
        b1 = QPushButton("⤓ Import")
        b1.setProperty("accent", True)
        b1.setToolTip("Import media files (Ctrl+I)")
        b1.clicked.connect(self.import_dialog)
        top.addWidget(b1)
        b2 = QPushButton("📁 Folder")
        b2.setToolTip("Import an entire folder (recursively)")
        b2.clicked.connect(self.import_folder_dialog)
        top.addWidget(b2)
        b3 = QToolButton()
        b3.setText("＋Bin")
        b3.setToolTip("New bin (folder)")
        b3.clicked.connect(self.new_bin)
        top.addWidget(b3)
        lay.addLayout(top)
        self.search = QLineEdit()
        self.search.setPlaceholderText("🔍 Search media…")
        self.search.textChanged.connect(self.refresh)
        lay.addWidget(self.search)
        self.tree = MediaTree(self)
        self.tree.itemDoubleClicked.connect(self._double)
        self.tree.setContextMenuPolicy(Qt.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self._menu)
        lay.addWidget(self.tree, 1)
        self.hint = QLabel("Drag media onto the timeline, or double-click to append.")
        self.hint.setProperty("dim", True)
        self.hint.setWordWrap(True)
        lay.addWidget(self.hint)
        state.media_changed.connect(self.refresh)
        state.project_replaced.connect(self._reset)
        self.refresh()

    def _reset(self):
        self.thumbs.clear()
        self.refresh()

    # ----------------------------------------------------------------
    def refresh(self):
        q = self.search.text().lower().strip()
        proj = self.state.project
        expanded = {self.tree.topLevelItem(i).data(0, ROLE_BIN) for i in range(self.tree.topLevelItemCount())
                    if self.tree.topLevelItem(i).isExpanded()}
        self.tree.clear()
        bins: dict[str, QTreeWidgetItem] = {}

        def bin_item(path):
            if not path:
                return None
            if path in bins:
                return bins[path]
            parent_path, _, name = path.rpartition("/")
            parent = bin_item(parent_path)
            it = QTreeWidgetItem([f"📂 {name}", "", ""])
            it.setData(0, ROLE_BIN, path)
            it.setFlags(it.flags() | Qt.ItemIsDropEnabled)
            if parent:
                parent.addChild(it)
            else:
                self.tree.addTopLevelItem(it)
            it.setExpanded(True)
            bins[path] = it
            return it

        for b in sorted(set(proj.bins) | {m.bin for m in proj.media if m.bin}):
            bin_item(b)
        for m in proj.media:
            if q and q not in m.name.lower():
                continue
            info = m.kind
            if m.kind in ("video", "image", "multicam") and m.width:
                info = f"{m.width}×{m.height}"
                if m.fps and m.kind == "video":
                    info += f" {m.fps:.3g}fps"
            if m.use_proxy and m.proxy_path:
                info += " · proxy"
            if m.missing:
                info = "⚠ OFFLINE – right-click to relink"
            it = QTreeWidgetItem([f"{_icon_for(m)} {m.name}", _fmt_dur(m.duration), info])
            it.setData(0, ROLE_ID, m.id)
            it.setToolTip(0, m.path or m.name)
            if m.missing:
                it.setForeground(0, QColor(theme.RED))
            ic = self.thumbs.get(m.id)
            if ic is not None:
                it.setIcon(0, ic)
            elif m.kind in ("video", "image", "audio"):
                self._thumb(m)
            parent = bin_item(m.bin)
            if parent:
                parent.addChild(it)
            else:
                self.tree.addTopLevelItem(it)

    def _thumb(self, m):
        self.thumbs[m.id] = QIcon()

        def work(task):
            return make_thumbnail(m, 128, 72)

        def done(img):
            self.thumbs[m.id] = QIcon(QPixmap.fromImage(img))
            self._set_icon(m.id)

        self.state.run_task(f"Thumbnail {m.name}", work, done, lambda e: None)

    def _set_icon(self, mid):
        it = self._find_item(mid)
        if it is not None:
            it.setIcon(0, self.thumbs[mid])

    def _find_item(self, mid):
        from PySide6.QtWidgets import QTreeWidgetItemIterator
        itr = QTreeWidgetItemIterator(self.tree)
        while itr.value():
            if itr.value().data(0, ROLE_ID) == mid:
                return itr.value()
            itr += 1
        return None

    def selected_media(self) -> list[MediaItem]:
        out = []
        for it in self.tree.selectedItems():
            mid = it.data(0, ROLE_ID)
            m = self.state.project.media_by_id(mid) if mid else None
            if m:
                out.append(m)
        return out

    # ----------------------------------------------------------------
    def import_dialog(self):
        exts = " ".join(f"*{e}" for e in sorted(probe_mod.ALL_EXT))
        paths, _ = QFileDialog.getOpenFileNames(self, "Import media", "", f"Media ({exts});;All files (*)")
        if paths:
            self.import_paths(paths)

    def import_folder_dialog(self):
        d = QFileDialog.getExistingDirectory(self, "Import folder")
        if d:
            self.import_paths([d])

    def import_paths(self, paths, bin_path="", place_at=None):
        files = []
        folder_bins = {}
        for p in paths:
            if os.path.isdir(p):
                base = os.path.basename(os.path.normpath(p))
                for f in probe_mod.scan_folder(p):
                    rel = os.path.relpath(os.path.dirname(f), p).replace("\\", "/")
                    b = "/".join(x for x in (bin_path, base, "" if rel == "." else rel) if x)
                    files.append(f)
                    folder_bins[f] = b
            elif probe_mod.is_supported(p):
                files.append(p)
        if not files:
            QMessageBox.information(self, "Import", "No supported media files found.")
            return
        existing = {m.path for m in self.state.project.media}

        def work(task):
            out, errors = [], []
            for i, f in enumerate(files):
                if task.cancelled:
                    break
                if os.path.abspath(f) in existing:
                    continue
                try:
                    m = probe_mod.probe(f)
                    m.bin = folder_bins.get(f, bin_path)
                    out.append(m)
                    if m.has_audio:
                        from ..media.decoder import decode_audio_to_cache
                        decode_audio_to_cache(m.path)     # pre-cache audio for instant playback
                except Exception as e:
                    errors.append(f"{os.path.basename(f)}: {e}")
                task.set_progress((i + 1) / len(files))
            return out, errors

        def done(res):
            items, errors = res
            if items:
                with self.state.edit("Import media"):
                    self.state.project.media.extend(items)
                    if place_at is not None:
                        t = place_at
                        for m in items:
                            cl = edit_ops.add_media_to_timeline(self.state.project, self.state.seq, m, t)
                            if cl:
                                t = max(c.end for c in cl)
                self._maybe_offer_proxies(items)
                self.imported.emit(items)
            if errors:
                QMessageBox.warning(self, "Import", "Some files could not be imported:\n\n" + "\n".join(errors[:20]))
            self.state.status.emit(f"Imported {len(items)} file(s)")

        self.state.run_task(f"Importing {len(files)} file(s)", work, done)

    def _maybe_offer_proxies(self, items):
        heavy = [m for m in items if m.kind == "video" and (m.width * m.height > 2560 * 1440
                                                          or m.codec in ("hevc", "av1", "prores"))]
        from ..settings import Settings
        if heavy and Settings.get().value("auto_proxy", True):
            hw = self.state.hardware
            if hw is not None and not hw.use_proxies_default and all(m.width * m.height <= 3840 * 2160 for m in heavy):
                return   # strong machine: 4K plays fine without proxies
            self.generate_proxies(heavy)

    def new_bin(self):
        name, ok = QInputDialog.getText(self, "New bin", "Bin name:")
        if ok and name.strip():
            with self.state.edit("New bin"):
                self.state.project.bins.append(name.strip().replace("\\", "/"))

    def _double(self, it, col):
        mid = it.data(0, ROLE_ID)
        m = self.state.project.media_by_id(mid) if mid else None
        if m is None:
            return
        if m.kind == "sequence":
            self.state.project.active_sequence = m.sequence_id
            self.state.select([])
            self.state.changed()
            self.state.project_replaced.emit()
            return
        with self.state.edit("Append to timeline"):
            cl = edit_ops.append_media(self.state.project, self.state.seq, m)
        self.state.select([c.id for c in cl])

    # ----------------------------------------------------------------
    def _menu(self, pos):
        sel = self.selected_media()
        m = QMenu(self)
        m.addAction("Import files…", self.import_dialog)
        m.addAction("Import folder…", self.import_folder_dialog)
        m.addAction("New bin…", self.new_bin)
        if sel:
            m.addSeparator()
            m.addAction("Append to timeline", lambda: self._append(sel))
            m.addAction("Insert at playhead", lambda: self._insert(sel))
            m.addAction("Rename…", lambda: self._rename(sel[0]))
            m.addSeparator()
            vids = [x for x in sel if x.kind == "video"]
            if vids:
                m.addAction("Generate proxies", lambda: self.generate_proxies(vids))
                pm = m.addAction("Use proxies for playback")
                pm.setCheckable(True)
                pm.setChecked(all(x.use_proxy for x in vids))
                pm.toggled.connect(lambda on: self._use_proxy(vids, on))
                m.addAction("Detect scenes (markers)", lambda: self.window().ai_panel.detect_scenes_media(vids[0]))
            if len(vids) >= 2:
                m.addAction("Create multicam clip (sync by audio)…", lambda: self.window().create_multicam(vids))
            if any(x.missing for x in sel):
                m.addAction("Relink…", lambda: self.relink(sel))
            m.addSeparator()
            m.addAction("Delete from project", lambda: self.delete(sel))
        m.addSeparator()
        m.addAction("Smart organize into bins", lambda: self.window().ai_panel.smart_organize())
        m.addAction("Relink all offline media in folder…", self.relink_folder)
        m.exec(self.tree.viewport().mapToGlobal(pos))

    def _append(self, sel):
        with self.state.edit("Append"):
            ids = []
            for x in sel:
                ids += [c.id for c in edit_ops.append_media(self.state.project, self.state.seq, x)]
        self.state.select(ids)

    def _insert(self, sel):
        st = self.state
        with st.edit("Insert at playhead"):
            t = st.time
            for x in sel:
                dur = x.duration
                edit_ops.ripple_insert_gap(st.seq, t, dur)
                cl = edit_ops.add_media_to_timeline(st.project, st.seq, x, t)
                t += dur

    def _rename(self, m):
        name, ok = QInputDialog.getText(self, "Rename", "Name:", text=m.name)
        if ok and name:
            with self.state.edit("Rename media"):
                m.name = name

    def delete(self, sel):
        used = {c.media_id for s in self.state.project.sequences for t in s.all_tracks() for c in t.clips}
        in_use = [m for m in sel if m.id in used]
        if in_use and QMessageBox.question(
                self, "Delete media", f"{len(in_use)} item(s) are used in sequences. Remove them and their clips?") != QMessageBox.Yes:
            return
        ids = {m.id for m in sel}
        with self.state.edit("Delete media"):
            for s in self.state.project.sequences:
                for t in s.all_tracks():
                    t.clips = [c for c in t.clips if c.media_id not in ids]
            seq_ids = {m.sequence_id for m in sel if m.kind == "sequence"}
            self.state.project.media = [m for m in self.state.project.media if m.id not in ids]
            if seq_ids and len(self.state.project.sequences) > len(seq_ids):
                self.state.project.sequences = [s for s in self.state.project.sequences if s.id not in seq_ids]

    def generate_proxies(self, vids):
        from ..media.proxy import generate_proxy
        hw = self.state.hardware
        nv = bool(hw and hw.nvenc_h264)

        def work(task):
            res = {}
            for i, m in enumerate(vids):
                if task.cancelled:
                    break
                res[m.id] = generate_proxy(m.path, m.duration, 540, nv,
                                           lambda p, i=i: task.set_progress((i + p) / len(vids)),
                                           task.is_cancelled)
            return res

        def done(res):
            with self.state.edit("Proxies"):
                for mid, path in res.items():
                    m = self.state.project.media_by_id(mid)
                    if m:
                        m.proxy_path = path
                        m.use_proxy = True
            self.state.status.emit(f"Created {len(res)} proxy file(s) – playback now uses proxies")

        self.state.run_task(f"Generating {len(vids)} prox{'y' if len(vids) == 1 else 'ies'}", work, done)

    def _use_proxy(self, vids, on):
        with self.state.edit("Toggle proxies"):
            for m in vids:
                m.use_proxy = on and bool(m.proxy_path)
        if on and any(not m.proxy_path for m in vids):
            self.generate_proxies([m for m in vids if not m.proxy_path])

    def relink(self, sel):
        for m in [x for x in sel if x.missing]:
            path, _ = QFileDialog.getOpenFileName(self, f"Locate {m.name}", "", f"{m.name};;All files (*)")
            if path:
                with self.state.edit("Relink media"):
                    m.path = path
                    m.missing = False
                    m.proxy_path = ""
                    m.use_proxy = False
        self.thumbs.clear()
        self.refresh()

    def relink_folder(self):
        d = QFileDialog.getExistingDirectory(self, "Search folder for offline media")
        if not d:
            return
        with self.state.edit("Relink folder"):
            n = project_io.relink_folder(self.state.project, d)
        self.thumbs.clear()
        self.refresh()
        QMessageBox.information(self, "Relink", f"Relinked {n} file(s).")
