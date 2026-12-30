"""Draws the icon of the Qt Quick app: a pencil closing a revision cloud. Writes packaging/icon/openrevu.icns
(macOS), .ico (Windows) and openrevu/quick/icon.png (the window).  python packaging/make_icon.py

The results are committed, so a build needs neither this script nor Pillow. Uses PySide6 only.
"""
import math
import os
import struct
import sys
from pathlib import Path

from PySide6.QtCore import QBuffer, QIODevice, QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QGuiApplication, QImage, QLinearGradient, QPainter, QPainterPath, QPen

ROOT = Path(__file__).resolve().parent.parent
TILE = QRectF(100, 100, 824, 824)              # Apple's grid on a 1024 canvas; nothing may stick out of it


def cloud(centre, radius, scallops, drawn, start, bulge=1.22):
    """`drawn` of `scallops` outward arcs round a circle, clockwise from `start`, and where they end."""
    points = [QPointF(centre.x() + radius * math.cos(start + math.tau * i / scallops),
                      centre.y() + radius * math.sin(start + math.tau * i / scallops)) for i in range(drawn + 1)]
    path = QPainterPath(points[0])
    for a, b in zip(points, points[1:]):
        chord = math.hypot(b.x() - a.x(), b.y() - a.y())
        r = chord / 2 * bulge
        sag = math.sqrt(r * r - chord * chord / 4)
        c = QPointF((a.x() + b.x()) / 2 - (b.y() - a.y()) / chord * sag,
                    (a.y() + b.y()) / 2 + (b.x() - a.x()) / chord * sag)
        first, last = (math.degrees(math.atan2(c.y() - p.y(), p.x() - c.x())) for p in (a, b))
        path.arcTo(QRectF(c.x() - r, c.y() - r, 2 * r, 2 * r), first, -((first - last) % 360))
    return path, points[-1]


def polygon(painter, colour, *points):
    path = QPainterPath(QPointF(*points[0]))
    for p in points[1:]:
        path.lineTo(QPointF(*p))
    path.closeSubpath()
    painter.fillPath(path, QColor(colour))


def pencil(painter, tip, angle, wide):
    painter.save()
    painter.translate(tip)
    painter.rotate(angle)
    painter.scale(wide, 1)
    polygon(painter, "#ffe3b3", (0, 0), (-56, -122), (56, -122))
    polygon(painter, "#14213d", (0, 0), (-24, -52), (24, -52))
    polygon(painter, "#ffb020", (-56, -121), (56, -121), (56, -268), (-56, -268))
    polygon(painter, "#e58f00", (20, -121), (56, -121), (56, -268), (20, -268))
    end = QPainterPath()
    end.addRoundedRect(QRectF(-56, -326, 112, 80), 30, 30)
    painter.fillPath(end, QColor("#ffffff"))
    painter.restore()


def draw(size):
    image = QImage(size, size, QImage.Format_ARGB32)
    image.fill(0)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.Antialiasing)
    painter.scale(size / 1024, size / 1024)
    tile = QPainterPath()
    tile.addRoundedRect(TILE, 186, 186)
    blue = QLinearGradient(0, TILE.top(), 0, TILE.bottom())
    blue.setColorAt(0, QColor("#3d92ff"))
    blue.setColorAt(1, QColor("#0a4fd0"))
    painter.fillPath(tile, blue)
    small = size <= 32                          # fewer, heavier strokes survive at these sizes
    path, end = cloud(QPointF(478, 544), 232, 10, 9, 0.44)
    painter.setPen(QPen(QColor("#ffffff"), 78 if small else 58, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    painter.drawPath(path)
    pencil(painter, end, 32, 1.3 if small else 1)
    painter.end()
    return image


def png(size) -> bytes:
    held = QBuffer()
    held.open(QIODevice.WriteOnly)
    draw(size).save(held, "PNG")
    return bytes(held.data())


def main():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    app = QGuiApplication(sys.argv)             # noqa: F841  (QImage needs it)
    out = ROOT / "packaging" / "icon"
    out.mkdir(exist_ok=True)
    made = {s: png(s) for s in (16, 24, 32, 48, 64, 128, 256, 512, 1024)}

    # Both formats are a small table in front of PNG files.
    kinds = [(b"icp4", 16), (b"icp5", 32), (b"icp6", 64), (b"ic07", 128), (b"ic08", 256), (b"ic09", 512),
             (b"ic10", 1024), (b"ic11", 32), (b"ic12", 64), (b"ic13", 256), (b"ic14", 512)]
    body = b"".join(kind + struct.pack(">I", 8 + len(made[s])) + made[s] for kind, s in kinds)
    (out / "openrevu.icns").write_bytes(b"icns" + struct.pack(">I", 8 + len(body)) + body)

    sizes = [16, 24, 32, 48, 64, 128, 256]
    at = 6 + 16 * len(sizes)
    table = struct.pack("<HHH", 0, 1, len(sizes))
    for s in sizes:
        table += struct.pack("<BBBBHHII", s % 256, s % 256, 0, 0, 1, 32, len(made[s]), at)
        at += len(made[s])
    (out / "openrevu.ico").write_bytes(table + b"".join(made[s] for s in sizes))
    (ROOT / "openrevu" / "quick" / "icon.png").write_bytes(made[512])


if __name__ == "__main__":
    main()
