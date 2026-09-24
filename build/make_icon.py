"""Generate build/leadgen.ico (multi-size, PNG-in-ICO) with Qt. No third-party image libs needed."""
import os, struct, sys
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QGuiApplication, QImage, QLinearGradient, QPainter, QPainterPath

app = QGuiApplication(sys.argv[:1])
out = sys.argv[1]
sizes = [16, 24, 32, 48, 64, 128, 256]
pngs = []
for s in sizes:
    img = QImage(s, s, QImage.Format_ARGB32)
    img.fill(Qt.transparent)
    p = QPainter(img)
    p.setRenderHint(QPainter.Antialiasing)
    g = QLinearGradient(0, 0, s, s)
    g.setColorAt(0, QColor("#2563EB")); g.setColorAt(1, QColor("#7C3AED"))
    path = QPainterPath(); path.addRoundedRect(QRectF(0, 0, s, s), s * 0.22, s * 0.22)
    p.fillPath(path, g)
    f = QFont("Segoe UI"); f.setBold(True); f.setPixelSize(int(s * 0.62)); p.setFont(f)
    p.setPen(QColor("white")); p.drawText(QRectF(0, 0, s, s), Qt.AlignCenter, "L")
    p.end()
    ba = QByteArray(); buf = QBuffer(ba); buf.open(QIODevice.WriteOnly); img.save(buf, "PNG")
    pngs.append(bytes(ba))
hdr = struct.pack("<HHH", 0, 1, len(sizes))
off = 6 + 16 * len(sizes); ents = b""; data = b""
for s, b in zip(sizes, pngs):
    ents += struct.pack("<BBBBHHII", s % 256, s % 256, 0, 0, 1, 32, len(b), off + len(data))
    data += b
open(out, "wb").write(hdr + ents + data)
print("wrote", out)
