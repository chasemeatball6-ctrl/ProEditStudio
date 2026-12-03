"""Timeline compositor: renders a sequence frame at any time and resolution.

Used for both the preview and the final export, so what you see is exactly what
gets exported. One Compositor per thread (it owns its decoders).
"""
from __future__ import annotations

import logging
import math

import cv2
import numpy as np
from PySide6.QtGui import QImage

from ..core.model import Clip, Project, Sequence, param_value
from ..media.decoder import VideoDecoder, load_image_rgba
from .effects import apply_effects, hex_to_rgb
from .transitions import apply_transition

log = logging.getLogger("proedit")

BLEND_MODES = ("normal", "screen", "multiply", "add", "overlay", "lighten", "darken")


class Compositor:
    def __init__(self, project: Project, use_proxies: bool = True):
        self.project = project
        self.use_proxies = use_proxies
        self._decoders: dict[str, VideoDecoder] = {}
        self._caption_pages = {}
        self.draw_captions = True

    def set_project(self, project: Project):
        self.project = project
        self._caption_pages.clear()

    def close(self):
        for d in self._decoders.values():
            d.close()
        self._decoders.clear()

    def invalidate_captions(self):
        self._caption_pages.clear()

    # ------------------------------------------------------------------
    def _decoder(self, path: str) -> VideoDecoder:
        d = self._decoders.get(path)
        if d is None:
            if len(self._decoders) > 24:      # cap open files
                k, old = next(iter(self._decoders.items()))
                old.close()
                del self._decoders[k]
            d = VideoDecoder(path)
            self._decoders[path] = d
        return d

    def _media_path(self, m) -> str:
        if self.use_proxies and m.use_proxy and m.proxy_path:
            return m.proxy_path
        return m.path

    # ------------------------------------------------------------------
    def render(self, seq: Sequence, t: float, out_w: int, out_h: int, depth: int = 0) -> np.ndarray:
        """Return uint8 RGB HxWx3."""
        rgb = self.render_float(seq, t, out_w, out_h, depth)
        out = (np.clip(rgb, 0, 1) * 255 + 0.5).astype(np.uint8)
        if self.draw_captions and depth == 0:
            out = self._captions(seq, t, out)
        return out

    def render_float(self, seq: Sequence, t: float, out_w: int, out_h: int, depth: int = 0) -> np.ndarray:
        canvas = np.empty((out_h, out_w, 3), np.float32)
        canvas[:] = hex_to_rgb(seq.bg_color)
        scale = out_w / float(seq.width)
        for track in seq.video_tracks:
            if track.hidden:
                continue
            clip = track.clip_at(t)
            if clip is None or not clip.enabled:
                continue
            try:
                layer = self._clip_layer(seq, clip, t, out_w, out_h, scale, depth)
                tr = clip.transition_in or {}
                tdur = float(tr.get("duration", 0) or 0)
                local = t - clip.start
                if tr.get("type") and tdur > 0 and local < tdur:
                    prev = self._prev_adjacent(track, clip)
                    if prev is not None:
                        A = self._clip_layer(seq, prev, t, out_w, out_h, scale, depth, beyond=True)
                    else:
                        A = (np.zeros_like(layer[0]), np.zeros_like(layer[1]))
                    layer = apply_transition(tr["type"], A, layer, local / tdur)
                if layer is None:
                    continue
                mode = clip.transform.get("blend", "normal")
                canvas = _composite(canvas, layer[0], layer[1], mode)
            except Exception as e:
                log.exception("render clip %s failed: %s", clip.name, e)
        return canvas

    @staticmethod
    def _prev_adjacent(track, clip):
        best = None
        for c in track.clips:
            if c is clip:
                continue
            if abs(c.end - clip.start) < 0.051 and c.enabled:
                best = c
        return best

    # ------------------------------------------------------------------
    def _clip_layer(self, seq, clip: Clip, t, out_w, out_h, scale, depth, beyond=False):
        local = t - clip.start
        m = self.project.media_by_id(clip.media_id) if clip.media_id else None
        tf = clip.transform
        sc = param_value(tf["scale"], local) / 100.0
        # determine the native size of the source
        if clip.text and not clip.media_id:
            return self._title_layer(seq, clip, local, out_w, out_h, scale)
        if m is None:
            return None
        src_media = m
        angle_offset = 0.0
        if m.kind == "multicam" and m.angles:
            ang = m.angles[min(max(0, clip.angle), len(m.angles) - 1)]
            src_media = self.project.media_by_id(ang["media_id"])
            angle_offset = ang.get("offset", 0.0)
            if src_media is None:
                return None
        if src_media.kind == "sequence":
            nested = self.project.sequence_by_id(src_media.sequence_id)
            if nested is None or depth > 4:
                return None
            sw, sh = nested.width, nested.height
        else:
            sw, sh = max(1, src_media.width), max(1, src_media.height)
            if src_media.missing:
                return _missing_layer(out_w, out_h)
        # fit into sequence frame
        fit = tf.get("fit", "fit")
        if fit == "fill":
            k = max(seq.width / sw, seq.height / sh)
            fw, fh = sw * k, sh * k
        elif fit == "stretch":
            fw, fh = seq.width, seq.height
        elif fit == "none":
            fw, fh = sw, sh
        else:
            k = min(seq.width / sw, seq.height / sh)
            fw, fh = sw * k, sh * k
        # resolution we decode at (output space, never above source)
        dec_scale = scale * max(1.0, sc)
        dw = int(max(2, min(sw * 1.0 if fit != "stretch" else 1e9, fw * dec_scale)))
        dh = int(max(2, min(sh * 1.0 if fit != "stretch" else 1e9, fh * dec_scale)))
        if fit == "stretch":
            dw, dh = int(max(2, fw * dec_scale)), int(max(2, fh * dec_scale))
        dw -= dw % 2
        dh -= dh % 2
        dw, dh = max(2, dw), max(2, dh)

        if src_media.kind == "image":
            rgba = load_image_rgba(src_media.path, dw, dh)
            rgb = rgba[..., :3].astype(np.float32) / 255.0
            alpha = rgba[..., 3].astype(np.float32) / 255.0
        elif src_media.kind == "sequence":
            nt = clip.source_time(t)
            nested = self.project.sequence_by_id(src_media.sequence_id)
            rgb = self.render_float(nested, nt, dw, dh, depth + 1)
            alpha = np.ones((dh, dw), np.float32)
        else:
            if not src_media.has_video:
                return None
            st = clip.source_time(t, None if beyond else src_media.duration) + angle_offset
            st = min(max(0.0, st), max(0.0, src_media.duration - 1e-3))
            dec = self._decoder(self._media_path(src_media))
            arr = dec.get(st, dw, dh)
            rgb = arr.astype(np.float32) * (1.0 / 255.0)
            alpha = np.ones((dh, dw), np.float32)
            stab = clip.stabilize or {}
            if stab.get("enabled") and stab.get("data"):
                rgb, alpha = _apply_stabilization(rgb, alpha, stab, st)

        # crop (percent of the source)
        cl, cr = param_value(tf["crop_l"], local), param_value(tf["crop_r"], local)
        ct, cb = param_value(tf["crop_t"], local), param_value(tf["crop_b"], local)
        if cl or cr or ct or cb:
            h_, w_ = alpha.shape
            x0, x1 = int(w_ * cl / 100), int(w_ * (1 - cr / 100))
            y0, y1 = int(h_ * ct / 100), int(h_ * (1 - cb / 100))
            alpha = alpha.copy()
            alpha[:, :max(0, x0)] = 0
            alpha[:, max(0, x1):] = 0
            alpha[:max(0, y0), :] = 0
            alpha[max(0, y1):, :] = 0

        # effects (in clip space; pixel params are in sequence pixels)
        if clip.effects:
            fps = seq.fps
            ctx = {"time": local, "frame": int(round(t * fps)), "scale": scale * (dw / max(1.0, fw * scale)),
                   "fps": fps}
            rgb, alpha = apply_effects(rgb, alpha, clip.effects, ctx)

        if tf.get("flip_h"):
            rgb, alpha = rgb[:, ::-1], alpha[:, ::-1]
        if tf.get("flip_v"):
            rgb, alpha = rgb[::-1], alpha[::-1]

        opacity = param_value(tf["opacity"], local) / 100.0
        # place into the frame
        px = param_value(tf["pos_x"], local) * scale
        py = param_value(tf["pos_y"], local) * scale
        rot = param_value(tf["rotation"], local)
        target_w, target_h = fw * scale * sc, fh * scale * sc
        kx, ky = target_w / dw, target_h / dh
        cx, cy = out_w / 2 + px, out_h / 2 + py
        if (abs(kx - 1) < 1e-3 and abs(ky - 1) < 1e-3 and abs(rot) < 1e-3 and dw == out_w and dh == out_h
                and abs(px) < 0.5 and abs(py) < 0.5):
            out_rgb, out_a = rgb, alpha
        else:
            a = math.radians(rot)
            ca, sa = math.cos(a), math.sin(a)
            M = np.array([[kx * ca, -ky * sa, 0], [kx * sa, ky * ca, 0]], np.float32)
            M[0, 2] = cx - (M[0, 0] * dw / 2 + M[0, 1] * dh / 2)
            M[1, 2] = cy - (M[1, 0] * dw / 2 + M[1, 1] * dh / 2)
            interp = cv2.INTER_LINEAR if kx >= 0.5 else cv2.INTER_AREA
            out_rgb = cv2.warpAffine(np.ascontiguousarray(rgb), M, (out_w, out_h), flags=interp,
                                     borderMode=cv2.BORDER_CONSTANT)
            out_a = cv2.warpAffine(np.ascontiguousarray(alpha), M, (out_w, out_h), flags=interp,
                                   borderMode=cv2.BORDER_CONSTANT)
        if opacity < 0.999:
            out_a = out_a * opacity
        return out_rgb, out_a

    def _title_layer(self, seq, clip, local, out_w, out_h, scale):
        from ..captions.style import draw_title
        img = QImage(out_w, out_h, QImage.Format_RGBA8888)
        img.fill(0)
        draw_title(img, clip.text, scale, local, clip.duration - local)
        arr = _qimage_to_array(img, 4)
        rgb = arr[..., :3].astype(np.float32) / 255.0
        alpha = arr[..., 3].astype(np.float32) / 255.0
        rgb = rgb / np.maximum(alpha, 1e-4)[..., None]   # un-premultiply
        tf = clip.transform
        if clip.effects:
            ctx = {"time": local, "frame": int(round((clip.start + local) * seq.fps)), "scale": scale, "fps": seq.fps}
            rgb, alpha = apply_effects(rgb, alpha, clip.effects, ctx)
        px = param_value(tf["pos_x"], local) * scale
        py = param_value(tf["pos_y"], local) * scale
        sc = param_value(tf["scale"], local) / 100
        rot = param_value(tf["rotation"], local)
        if abs(sc - 1) > 1e-3 or abs(rot) > 1e-3 or abs(px) > 0.5 or abs(py) > 0.5:
            M = cv2.getRotationMatrix2D((out_w / 2, out_h / 2), -rot, sc)
            M[0, 2] += px
            M[1, 2] += py
            rgb = cv2.warpAffine(rgb, M, (out_w, out_h))
            alpha = cv2.warpAffine(alpha, M, (out_w, out_h))
        alpha = alpha * (param_value(tf["opacity"], local) / 100)
        return np.clip(rgb, 0, 1), alpha

    # ------------------------------------------------------------------
    def _captions(self, seq: Sequence, t: float, frame: np.ndarray) -> np.ndarray:
        cap = seq.captions or {}
        segs = cap.get("segments") or []
        if not cap.get("enabled", True) or not segs:
            return frame
        from ..captions.style import build_pages, draw_captions
        style = cap.get("style", {})
        key = (seq.id, id(segs), len(segs), int(style.get("max_words", 6)))
        pages = self._caption_pages.get(key)
        if pages is None:
            pages = build_pages(segs, int(style.get("max_words", 6)))
            self._caption_pages.clear()
            self._caption_pages[key] = pages
        frame = np.ascontiguousarray(frame)
        h, w = frame.shape[:2]
        img = QImage(frame.data, w, h, w * 3, QImage.Format_RGB888)
        draw_captions(img, segs, style, t, seq.width, pages)
        return _qimage_to_array(img, 3)


def _qimage_to_array(img: QImage, ch: int) -> np.ndarray:
    w, h = img.width(), img.height()
    ptr = img.constBits()
    bpl = img.bytesPerLine()
    arr = np.frombuffer(ptr, np.uint8, count=bpl * h).reshape(h, bpl)
    return arr[:, :w * ch].reshape(h, w, ch).copy()


def _composite(canvas, rgb, a, mode="normal"):
    a3 = a[..., None]
    if mode == "normal":
        res = rgb
    elif mode == "screen":
        res = 1 - (1 - canvas) * (1 - rgb)
    elif mode == "multiply":
        res = canvas * rgb
    elif mode == "add":
        res = np.minimum(canvas + rgb, 1)
    elif mode == "overlay":
        res = np.where(canvas < 0.5, 2 * canvas * rgb, 1 - 2 * (1 - canvas) * (1 - rgb))
    elif mode == "lighten":
        res = np.maximum(canvas, rgb)
    elif mode == "darken":
        res = np.minimum(canvas, rgb)
    else:
        res = rgb
    return canvas + (res - canvas) * a3


def _apply_stabilization(rgb, alpha, stab, st):
    data = stab["data"]
    fps = stab.get("fps", 30.0) or 30.0
    i = int(min(len(data) - 1, max(0, round(st * fps))))
    dx, dy, da = data[i]
    h, w = alpha.shape
    zoom = stab.get("zoom", 1.08)
    c, s = math.cos(da), math.sin(da)
    M = np.array([[c, -s, dx * w], [s, c, dy * w]], np.float32)
    # zoom about centre to hide moving borders
    Z = cv2.getRotationMatrix2D((w / 2, h / 2), 0, zoom)
    M3 = np.vstack([M, [0, 0, 1]])
    Z3 = np.vstack([Z, [0, 0, 1]])
    T = (Z3 @ M3)[:2].astype(np.float32)
    return (cv2.warpAffine(rgb, T, (w, h), borderMode=cv2.BORDER_REFLECT),
            alpha)


def _missing_layer(w, h):
    rgb = np.zeros((h, w, 3), np.float32)
    rgb[..., 0] = 0.55
    rgb[..., 2] = 0.25
    img = (rgb * 255).astype(np.uint8)
    cv2.putText(img, "MEDIA OFFLINE", (w // 2 - int(w * 0.18), h // 2), cv2.FONT_HERSHEY_SIMPLEX,
                max(0.4, w / 900), (255, 255, 255), max(1, w // 600), cv2.LINE_AA)
    return img.astype(np.float32) / 255, np.ones((h, w), np.float32)
