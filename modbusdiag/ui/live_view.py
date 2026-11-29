"""Panel en vivo: tarjetas con el último valor de cada registro sondeado."""

from __future__ import annotations

import time

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import QGridLayout, QHBoxLayout, QScrollArea, QVBoxLayout, QWidget

from ..core.registers import RegisterDef, format_hex
from ..worker import PollValue
from . import theme as T
from .widgets import ValueCard, label
from ..i18n import tr

SHORT_ERRORS = {"timeout": "Timeout", "crc": "CRC", "exception": tr("Excepción"),
                "invalid": tr("Inválida"), "wrong_slave": tr("Otro ID")}


class LiveView(QWidget):
    edit_requested = Signal(str)   # clave del registro

    def __init__(self, parent=None):
        super().__init__(parent)
        self._cards: dict[str, ValueCard] = {}
        self._regs: dict[str, RegisterDef] = {}
        self._last: dict[str, float] = {}
        self._interval = 1.0
        self._cols = 0

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 8, 0, 0)
        head = QHBoxLayout()
        self.info = label("", "Muted")
        head.addWidget(self.info, 1)
        hint = label(tr("Doble clic en una tarjeta para editar el registro"), "Faint")
        head.addWidget(hint)
        lay.addLayout(head)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.inner = QWidget()
        self.grid = QGridLayout(self.inner)
        self.grid.setContentsMargins(0, 4, 6, 4)
        self.grid.setSpacing(12)
        self.scroll.setWidget(self.inner)
        lay.addWidget(self.scroll, 1)

        self.empty = label(tr("No hay registros con sondeo activo. Actívalos en la pestaña Registros."), "Muted")
        self.empty.setAlignment(Qt.AlignCenter)
        lay.addWidget(self.empty)

        self._stale_timer = QTimer(self)
        self._stale_timer.timeout.connect(self._check_stale)
        self._stale_timer.start(1000)

    def set_interval(self, ms: int) -> None:
        self._interval = ms / 1000

    def set_registers(self, regs: list[RegisterDef], wire_of=None) -> None:
        wire_of = wire_of or (lambda f, a: a)
        polled = [r for r in regs if r.poll]
        old = self._cards
        self._cards = {}
        self._regs = {r.key: r for r in polled}
        for card in old.values():
            card.setParent(None)
            card.deleteLater()
        for r in polled:
            try:
                wire = wire_of(r.function, r.address)
            except ValueError:
                wire = None
            meta = f"{r.address}" + (f" → {wire}" if wire is not None and wire != r.address else
                                     tr(" → fuera de base") if wire is None else "")
            meta += f" · {r.type_text()}"
            if r.scale_text() != "—":
                meta += f" · {r.scale_text()}"
            if r.slave:
                meta = f"ID {r.slave} · " + meta
            if r.is_bit_block:
                labels = [r.bit_names.get(i, str(r.address + i)) for i in range(r.count)]
                card = ValueCard(r.key, r.name, r.unit, meta, bits=True, nbits=r.count, bit_labels=labels)
            else:
                card = ValueCard(r.key, r.name, r.unit, meta, bits=r.is_bits,
                                 text=r.is_text or (r.is_bits and bool(r.bit_names)))
            card.clicked.connect(self.edit_requested)
            self._cards[r.key] = card
        self._cols = 0
        self._relayout()
        self.empty.setVisible(not polled)
        self.scroll.setVisible(bool(polled))
        self.info.setText(tr("{len} registros en sondeo").format(len=len(polled)))

    def _relayout(self) -> None:
        cols = max(1, (self.scroll.viewport().width() - 6) // 232)
        if cols == self._cols:
            return
        self._cols = cols
        while self.grid.count():
            self.grid.takeAt(0)
        for i, card in enumerate(self._cards.values()):
            self.grid.addWidget(card, i // cols, i % cols)
        for c in range(cols):
            self.grid.setColumnStretch(c, 1)
        self.grid.setRowStretch(len(self._cards) // cols + 1, 1)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._relayout()

    def showEvent(self, e):
        super().showEvent(e)
        self._cols = 0
        self._relayout()

    def update_value(self, pv: PollValue) -> None:
        card = self._cards.get(pv.key)
        reg = self._regs.get(pv.key)
        if not card or not reg:
            return
        if pv.error:
            card.set_error(SHORT_ERRORS.get(pv.error_kind, "Error"), pv.error)
        elif reg.is_bit_block:
            n_on = len(reg.active_bits(pv.value))
            card.set_value(tr("{n_on} de {count} activos").format(n_on=n_on, count=reg.count), "", int(pv.value), "text", reg.bit_names)
        elif reg.is_bits and reg.bit_names:
            on = reg.active_bits(pv.value)
            card.set_value(reg.alarm_text(pv.value) if on else tr("Sin alarmas"), format_hex(pv.regs),
                           int(pv.value), "error" if on else "ok", reg.bit_names)
        elif reg.is_bit:
            card.set_value("ON" if pv.value else "OFF", str(pv.value), None,
                           "accent" if pv.value else "muted")
        else:
            raw_text = format_hex(pv.regs, reg.byte_order) if len(pv.regs) <= 4 else f"{len(pv.regs)} reg."
            card.set_value(reg.format_value(pv.value) or tr("(vacío)"), raw_text,
                           int(pv.value) if reg.is_bits else None)
            self._last[pv.key] = time.monotonic()

    def _check_stale(self) -> None:
        limit = max(3 * self._interval, 3.0)
        now = time.monotonic()
        for key, t in list(self._last.items()):
            if now - t > limit and key in self._cards:
                self._cards[key].set_stale()
                del self._last[key]
