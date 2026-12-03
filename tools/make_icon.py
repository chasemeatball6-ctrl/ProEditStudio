"""Generates resources/icon.png and resources/icon.ico (run once; output is committed)."""
import sys
from pathlib import Path

from PySide6.QtCore import Qt, QRectF, QBuffer, QByteArray, QIODevice
from PySide6.QtGui import QImage, QPainter, QColor, QLinearGradient, QPainterPath, QFont, QGuiApplication

OUT = Path(__file__).resolve().parent.parent / "resources"


def render(size: int) -> QImage:
    img = QImage(size, size, QImage.Format_ARGB32)
    img.fill(Qt.transparent)
    p = QPainter(img)
    p.setRenderHint(QPainter.Antialiasing)
    r = QRectF(size * 0.04, size * 0.04, size * 0.92, size * 0.92)
    g = QLinearGradient(r.topLeft(), r.bottomRight())
    g.setColorAt(0, QColor("#8b5cf6"))
    g.setColorAt(1, QColor("#22b8ff"))
    path = QPainterPath()
    path.addRoundedRect(r, size * 0.22, size * 0.22)
    p.fillPath(path, g)
    # play triangle
    tri = QPainterPath()
    tri.moveTo(size * 0.38, size * 0.28)
    tri.lineTo(size * 0.38, size * 0.72)
    tri.lineTo(size * 0.74, size * 0.50)
    tri.closeSubpath()
    p.fillPath(tri, QColor("white"))
    # timeline bars
    p.setBrush(QColor(255, 255, 255, 170))
    p.setPen(Qt.NoPen)
    p.drawRoundedRect(QRectF(size * 0.20, size * 0.80, size * 0.30, size * 0.05), size * 0.02, size * 0.02)
    p.drawRoundedRect(QRectF(size * 0.54, size * 0.80, size * 0.26, size * 0.05), size * 0.02, size * 0.02)
    p.end()
    return img


def png_bytes(img: QImage) -> bytes:
    ba = QByteArray()
    buf = QBuffer(ba)
    buf.open(QIODevice.WriteOnly)
    img.save(buf, "PNG")
    return bytes(ba)


def main():
    QGuiApplication.instance() or QGuiApplication(sys.argv)
    OUT.mkdir(exist_ok=True)
    render(512).save(str(OUT / "icon.png"))
    sizes = [16, 24, 32, 48, 64, 128, 256]
    blobs = [png_bytes(render(s)) for s in sizes]
    import struct
    header = struct.pack("<HHH", 0, 1, len(sizes))
    off = 6 + 16 * len(sizes)
    entries = b""
    for s, b in zip(sizes, blobs):
        entries += struct.pack("<BBBBHHII", s % 256, s % 256, 0, 0, 1, 32, len(b), off)
        off += len(b)
    (OUT / "icon.ico").write_bytes(header + entries + b"".join(blobs))
    print("wrote", OUT / "icon.ico")


if __name__ == "__main__":
    main()
