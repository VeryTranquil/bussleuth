"""Widgets reutilizables: interruptor, LED, tarjeta de valor, bits, mosaicos y avisos."""

from __future__ import annotations

from PySide6.QtCore import (Property, QEasingCurve, QPropertyAnimation, QRectF, QSize, Qt,
                            QTimer, Signal)
from PySide6.QtGui import QColor, QFont, QPainter, QPen
from PySide6.QtWidgets import (QAbstractButton, QFrame, QHBoxLayout, QLabel, QPushButton,
                               QSizePolicy, QVBoxLayout, QWidget)

from . import theme as T
from ..i18n import tr


def section_title(text: str) -> QLabel:
    lbl = QLabel(text.upper())
    lbl.setObjectName("SectionTitle")
    return lbl


def label(text: str, obj: str | None = None, wrap: bool = False) -> QLabel:
    lbl = QLabel(text)
    if obj:
        lbl.setObjectName(obj)
    lbl.setWordWrap(wrap)
    return lbl


def button(text: str, kind: str | None = None, tooltip: str = "") -> QPushButton:
    b = QPushButton(text)
    if kind:
        b.setProperty("kind", kind)
    if tooltip:
        b.setToolTip(tooltip)
    b.setCursor(Qt.PointingHandCursor)
    return b


class ToggleSwitch(QAbstractButton):
    """Interruptor deslizante animado."""

    def __init__(self, parent=None, on_tone: str = "accent"):
        super().__init__(parent)
        self.setCheckable(True)
        self.setCursor(Qt.PointingHandCursor)
        self._on_tone = on_tone          # se resuelve con el tema activo en cada repintado
        self._pos = 0.0
        self._anim = QPropertyAnimation(self, b"knob", self)
        self._anim.setDuration(140)
        self._anim.setEasingCurve(QEasingCurve.OutCubic)
        self.toggled.connect(self._animate)
        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)

    def sizeHint(self) -> QSize:
        return QSize(42, 24)

    def _animate(self, checked: bool) -> None:
        self._anim.stop()
        self._anim.setStartValue(self._pos)
        self._anim.setEndValue(1.0 if checked else 0.0)
        self._anim.start()

    def _get_knob(self) -> float:
        return self._pos

    def _set_knob(self, v: float) -> None:
        self._pos = v
        self.update()

    knob = Property(float, _get_knob, _set_knob)

    def setChecked(self, checked: bool) -> None:  # sin animación cuando se fija por código
        super().setChecked(checked)
        self._anim.stop()
        self._pos = 1.0 if checked else 0.0
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(1, 1, self.width() - 2, self.height() - 2)
        on_color = QColor(T.tone_color(self._on_tone))
        off = QColor(T.SURFACE_3)
        track = QColor(
            int(off.red() + (on_color.red() - off.red()) * self._pos),
            int(off.green() + (on_color.green() - off.green()) * self._pos),
            int(off.blue() + (on_color.blue() - off.blue()) * self._pos))
        if not self.isEnabled():
            track = QColor(T.SURFACE_2)
        p.setPen(QPen(QColor(T.BORDER_STRONG), 1))
        p.setBrush(track)
        p.drawRoundedRect(r, r.height() / 2, r.height() / 2)
        d = r.height() - 6
        x = r.left() + 3 + (r.width() - d - 6) * self._pos
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(T.KNOB) if self.isEnabled() else QColor(T.FAINT))
        p.drawEllipse(QRectF(x, r.top() + 3, d, d))


class StatusLed(QWidget):
    def __init__(self, color: str = T.FAINT, size: int = 10, parent=None):
        super().__init__(parent)
        self._color = QColor(color)
        self._size = size
        self._blink = False
        self._phase = True
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self.setFixedSize(size + 6, size + 6)

    def set_color(self, color: str, blink: bool = False) -> None:
        self._color = QColor(color)
        self._blink = blink
        if blink and not self._timer.isActive():
            self._timer.start(500)
        elif not blink:
            self._timer.stop()
            self._phase = True
        self.update()

    def _tick(self):
        self._phase = not self._phase
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        c = QColor(self._color)
        if not self._phase:
            c.setAlpha(70)
        glow = QColor(c)
        glow.setAlpha(min(c.alpha(), 60))
        p.setPen(Qt.NoPen)
        p.setBrush(glow)
        p.drawEllipse(0, 0, self._size + 6, self._size + 6)
        p.setBrush(c)
        p.drawEllipse(3, 3, self._size, self._size)


class BitsWidget(QWidget):
    """Casillas de bits. Binary16: bit 15 a la izquierda. Bloques: dirección creciente, 16 por fila."""

    def __init__(self, nbits: int = 16, labels: list[str] | None = None, msb_first: bool = True,
                 parent=None):
        super().__init__(parent)
        self._value: int | None = None
        self._n = nbits
        self._labels = labels or [str(i) for i in range(nbits)]
        self._msb_first = msb_first
        self._rows = (nbits + 15) // 16
        self.setFixedHeight(30 * self._rows)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

    def set_value(self, value: int | None, names: dict[int, str] | None = None) -> None:
        self._value = value
        if value is not None:
            on = [i for i in range(self._n) if value >> i & 1]
            names = names or {}
            self.setToolTip(tr("Activos: ") + (", ".join(names.get(i, self._labels[i]) for i in on) if on else "ninguno"))
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w = self.width()
        gap, group_gap = 3, 6
        cell = max(6.0, (w - 15 * gap - 3 * group_gap) / 16)
        f = QFont(self.font())
        f.setPointSizeF(6.5 if self._n <= 16 else 6.0)
        p.setFont(f)
        for row in range(self._rows):
            x = 0.0
            y = row * 30
            for col in range(16):
                i = row * 16 + col
                if i >= self._n:
                    break
                bit = (15 - col) if (self._msb_first and self._n == 16) else i
                on = self._value is not None and (self._value >> bit) & 1
                p.setPen(Qt.NoPen)
                p.setBrush(QColor(T.ACCENT) if on else QColor(T.SURFACE_3))
                p.drawRoundedRect(QRectF(x, y, cell, 16), 3, 3)
                p.setPen(QColor(T.FAINT))
                lab = self._labels[bit]
                p.drawText(QRectF(x - 4, y + 17, cell + 8, 12), Qt.AlignCenter, lab[-3:] if self._n > 16 else lab)
                x += cell + gap + (group_gap if col % 4 == 3 else 0)


class ValueCard(QFrame):
    clicked = Signal(str)

    def __init__(self, key: str, title: str, unit: str, meta: str, bits: bool = False,
                 text: bool = False, nbits: int = 16, bit_labels: list[str] | None = None, parent=None):
        super().__init__(parent)
        self.key = key
        self.setObjectName("Card")
        self.setMinimumSize(210, 118)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 12, 14, 10)
        lay.setSpacing(2)
        top = QHBoxLayout()
        self.title = label(title, "CardTitle")
        self.led = StatusLed(T.FAINT, 7)
        top.addWidget(self.title, 1)
        top.addWidget(self.led)
        lay.addLayout(top)
        row = QHBoxLayout()
        row.setSpacing(6)
        self.value = QLabel("—")
        f = QFont(self.font())
        f.setPointSize(11 if bits else 14 if text else 22)
        f.setWeight(QFont.DemiBold)
        self.value.setFont(T.mono_font(11) if bits else f)
        if text:
            self.value.setWordWrap(True)
        self._color = T.TEXT
        self.unit = label(unit, "CardUnit")
        row.addWidget(self.value)
        row.addWidget(self.unit, 0, Qt.AlignBottom)
        row.addStretch(1)
        lay.addLayout(row)
        self.bits = BitsWidget(nbits, bit_labels, msb_first=nbits == 16 and bit_labels is None) if bits else None
        if self.bits:
            lay.addWidget(self.bits)
        lay.addStretch(1)
        self.meta = label(meta, "CardMeta")
        lay.addWidget(self.meta)
        self._meta_base = meta
        self._flash = QTimer(self)
        self._flash.setSingleShot(True)
        self._flash.timeout.connect(lambda: self.led.set_color(T.OK))

    def set_value(self, text: str, raw_text: str, bits: int | None = None, tone: str = "text",
                  bit_names: dict[int, str] | None = None) -> None:
        self.value.setText(text)
        T.set_tone(self.value, tone)
        if self.bits is not None:
            self.bits.set_value(bits, bit_names)
        self.meta.setText(tr("{meta} · crudo {raw}").format(meta=self._meta_base, raw=raw_text))
        self.led.set_color(T.ACCENT)
        self._flash.start(180)
        self.setToolTip("")

    def set_error(self, short: str, detail: str) -> None:
        self.led.set_color(T.ERROR)
        T.set_tone(self.value, "error")
        self.value.setText(short)
        self.setToolTip(detail)
        if self.bits is not None:
            self.bits.set_value(None)

    def set_stale(self) -> None:
        self.led.set_color(T.FAINT)
        T.set_tone(self.value, "faint")

    def mouseDoubleClickEvent(self, e):
        self.clicked.emit(self.key)
        super().mouseDoubleClickEvent(e)


class StatTile(QFrame):
    def __init__(self, title: str, tone: str = "text", hint: str = "", parent=None):
        super().__init__(parent)
        self.setObjectName("Card")
        self.setMinimumWidth(130)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 10, 14, 10)
        lay.setSpacing(0)
        t = label(title.upper(), "SectionTitle")
        self.num = QLabel("0")
        f = QFont(self.font())
        f.setPointSize(18)
        f.setWeight(QFont.DemiBold)
        self.num.setFont(f)
        self._tone = tone
        T.set_tone(self.num, tone)
        self.sub = label("", "CardMeta")
        lay.addWidget(t)
        lay.addWidget(self.num)
        lay.addWidget(self.sub)
        if hint:
            self.setToolTip(hint)

    def set(self, value: str, sub: str = "", highlight: bool = True) -> None:
        self.num.setText(value)
        T.set_tone(self.num, self._tone if highlight else "text")
        self.sub.setText(sub)


class Banner(QFrame):
    """Aviso no bloqueante que desaparece solo."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("Banner")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(14, 8, 8, 8)
        self.text = label("", wrap=True)
        close = QPushButton("×")
        close.setObjectName("BannerClose")
        close.setFixedSize(26, 26)
        close.clicked.connect(self.hide)
        lay.addWidget(self.text, 1)
        lay.addWidget(close)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.hide)
        self.hide()

    def show_message(self, level: str, text: str, ms: int = 7000) -> None:
        T.set_prop(self, "level", level if level in T.LEVEL_COLORS else "info")
        self.text.setText(text)
        self.show()
        self._timer.start(ms)


class HintCard(QFrame):
    def __init__(self, level: str, title: str, detail: str, parent=None):
        super().__init__(parent)
        self.setObjectName("HintCard")
        self.setProperty("level", level if level in ("ok", "info", "warn", "error") else "info")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 10, 14, 10)
        t = label(title)
        T.set_tone(t, level if level in ("ok", "info", "warn", "error") else "info", bold=True)
        d = label(detail, wrap=True)
        d.setTextInteractionFlags(Qt.TextSelectableByMouse)
        lay.addWidget(t)
        lay.addWidget(d)


class SegmentedControl(QFrame):
    """Selector de opciones exclusivas en forma de botones unidos (p. ej. RTU | TCP | DF1)."""

    changed = Signal(str)

    def __init__(self, options: list[tuple[str, str, str]], parent=None):
        """options: [(clave, texto, tooltip)]."""
        super().__init__(parent)
        self.setObjectName("Segmented")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(3, 3, 3, 3)
        lay.setSpacing(2)
        self._buttons: dict[str, QPushButton] = {}
        for key, text, tip in options:
            b = QPushButton(text)
            b.setObjectName("Segment")
            b.setCheckable(True)
            b.setCursor(Qt.PointingHandCursor)
            b.setToolTip(tip)
            b.clicked.connect(lambda _c=False, k=key: self._clicked(k))
            lay.addWidget(b)
            self._buttons[key] = b
        self._current = options[0][0]
        self._buttons[self._current].setChecked(True)

    def _clicked(self, key: str) -> None:
        # Se restaura el estado visual: quien decide si el cambio procede es el receptor,
        # que llamará a set_current() si lo acepta.
        self._buttons[key].setChecked(key == self._current)
        self._buttons[self._current].setChecked(True)
        if key != self._current:
            self.changed.emit(key)

    def current(self) -> str:
        return self._current

    def set_current(self, key: str) -> None:
        self._current = key
        for k, b in self._buttons.items():
            b.setChecked(k == key)

    def button(self, key: str) -> QPushButton:
        return self._buttons[key]
