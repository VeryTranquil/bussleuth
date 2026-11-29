"""Icono de BusSleuth dibujado por código: una lupa que encuentra la onda de la señal."""

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QIcon, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap

# Variantes de color del fondo (de arriba-izquierda a abajo-derecha)
STYLES = {
    "neon": ("#7C3AED", "#EC4899"),     # violeta → rosado (por defecto)
    "sunset": ("#F97316", "#DB2777"),   # naranja → fucsia
    "night": ("#1E293B", "#312E81"),    # azul noche, lupa en degradado
}
DEFAULT_STYLE = "neon"


def render_icon(size: int, style: str = DEFAULT_STYLE) -> QPixmap:
    c0, c1 = STYLES.get(style, STYLES[DEFAULT_STYLE])
    pm = QPixmap(size, size)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    s = size / 64

    # fondo
    grad = QLinearGradient(0, 0, size, size)
    grad.setColorAt(0, QColor(c0))
    grad.setColorAt(1, QColor(c1))
    p.setPen(Qt.NoPen)
    p.setBrush(grad)
    p.drawRoundedRect(QRectF(2 * s, 2 * s, 60 * s, 60 * s), 15 * s, 15 * s)
    # brillo sutil arriba
    shine = QLinearGradient(0, 2 * s, 0, 32 * s)
    shine.setColorAt(0, QColor(255, 255, 255, 46))
    shine.setColorAt(1, QColor(255, 255, 255, 0))
    p.setBrush(shine)
    p.drawRoundedRect(QRectF(2 * s, 2 * s, 60 * s, 30 * s), 15 * s, 15 * s)

    if style == "night":
        ring = QLinearGradient(12 * s, 10 * s, 44 * s, 42 * s)
        ring.setColorAt(0, QColor("#22D3EE"))
        ring.setColorAt(1, QColor("#F472B6"))
        ring_brush, wave_color = ring, QColor("#E0F2FE")
    else:
        ring_brush, wave_color = QColor("#FFFFFF"), QColor("#FFFFFF")

    cx, cy, r = 27 * s, 27 * s, 15 * s
    # cristal de la lupa
    p.setBrush(QColor(255, 255, 255, 38))
    p.setPen(Qt.NoPen)
    p.drawEllipse(QPointF(cx, cy), r, r)
    # mango
    pen = QPen(ring_brush, 7 * s, Qt.SolidLine, Qt.RoundCap)
    p.setPen(pen)
    p.drawLine(QPointF(cx + r * 0.74, cy + r * 0.74), QPointF(52 * s, 52 * s))
    # aro
    p.setPen(QPen(ring_brush, 4.6 * s))
    p.setBrush(Qt.NoBrush)
    p.drawEllipse(QPointF(cx, cy), r, r)
    # onda de señal dentro del cristal (una trama con un pico «sospechoso»)
    p.save()
    clip = QPainterPath()
    clip.addEllipse(QPointF(cx, cy), r - 2.4 * s, r - 2.4 * s)
    p.setClipPath(clip)
    path = QPainterPath(QPointF(10 * s, 28 * s))
    for x, y in ((17, 28), (20, 23), (23, 33), (27, 15), (31, 38), (34, 26), (37, 28), (44, 28)):
        path.lineTo(QPointF(x * s, y * s))
    p.setPen(QPen(wave_color, max(1.2, 3.2 * s), Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    p.drawPath(path)
    p.restore()
    p.end()
    return pm


def app_icon() -> QIcon:
    icon = QIcon()
    for sz in (16, 24, 32, 48, 64, 128, 256):
        icon.addPixmap(render_icon(sz))
    return icon
