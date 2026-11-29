"""Variables vigiladas del modo DF1: tarjetas con el valor actual sacado del tráfico."""

from __future__ import annotations

import time
from datetime import datetime

from PySide6.QtCore import QSettings, Qt, Signal
from PySide6.QtGui import QColor, QKeySequence
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QDialog, QDialogButtonBox,
                               QDoubleSpinBox, QFileDialog, QFormLayout, QFrame, QGridLayout,
                               QHBoxLayout, QLineEdit, QListWidget, QListWidgetItem, QMenu,
                               QMessageBox, QScrollArea, QSpinBox, QSplitter, QVBoxLayout, QWidget)

from ..df1.watch import (STRUCT_FILES, WatchState, WatchVar, evaluate, parse_address, seen_addresses,
                         vars_from_json, vars_to_json)
from . import theme as T
from .shortcuts import add_shortcut
from .widgets import ValueCard, button, label, section_title
from ..i18n import tr

STALE_S = 15.0       # en escucha en vivo: sin actualizar desde hace más de esto -> atenuado



def _source_text(source: str) -> str:
    return {"lectura": tr("lectura"), "escritura": tr("escritura")}.get(source, source)

class VarDialog(QDialog):
    def __init__(self, var: WatchVar | None, parent=None):
        super().__init__(parent)
        self.setWindowTitle(tr("Editar variable") if var else tr("Vigilar una variable"))
        self.setMinimumWidth(420)
        var = var or WatchVar("")
        form = QFormLayout(self)
        form.setVerticalSpacing(8)
        self.address = QLineEdit(var.address)
        self.address.setPlaceholderText(tr("N7:0 · F8:1 · T4:0.ACC · B3:0/5 · C5:2.DN"))
        self.preview = label("", "Muted", wrap=True)
        self.name = QLineEdit(var.name)
        self.name.setPlaceholderText(tr("Opcional, p. ej. «Nivel del tanque»"))
        self.unit = QLineEdit(var.unit)
        self.divisor = QDoubleSpinBox(); self.divisor.setDecimals(4); self.divisor.setRange(0.0001, 1e9)
        self.divisor.setValue(var.divisor)
        self.divisor.setToolTip(tr("Valor mostrado = valor del PLC ÷ divisor (p. ej. 10 si el PLC guarda décimas)"))
        self.decimals = QSpinBox(); self.decimals.setRange(-1, 6); self.decimals.setSpecialValueText(tr("Auto"))
        self.decimals.setValue(-1 if var.decimals is None else var.decimals)
        form.addRow(tr("Dirección"), self.address)
        form.addRow("", self.preview)
        form.addRow(tr("Nombre"), self.name)
        form.addRow(tr("Unidad"), self.unit)
        form.addRow(tr("Divisor"), self.divisor)
        form.addRow(tr("Decimales"), self.decimals)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self._accept)
        bb.rejected.connect(self.reject)
        form.addRow(bb)
        self.address.textChanged.connect(self._preview)
        self._preview()
        self.result_var: WatchVar | None = None

    def _preview(self) -> None:
        text = self.address.text().strip()
        if not text:
            self.preview.setText(tr("Ejemplos: N7:0 (entero), F8:1 (real), T4:0.ACC (acumulado de un temporizador), T4:0.DN (bit hecho), B3:0/5 (bit 5 de B3:0)"))
            T.set_tone(self.preview, "muted")
            return
        try:
            p = parse_address(text)
            self.preview.setText(f"→ {p.text()} · {p.describe()}")
            T.set_tone(self.preview, "accent")
        except ValueError as e:
            self.preview.setText(str(e))
            T.set_tone(self.preview, "error")

    def _accept(self) -> None:
        try:
            p = parse_address(self.address.text())
        except ValueError as e:
            QMessageBox.warning(self, tr("Dirección no válida"), str(e))
            return
        self.result_var = WatchVar(p.text(), self.name.text().strip(), self.unit.text().strip(),
                                   self.divisor.value(),
                                   None if self.decimals.value() < 0 else self.decimals.value())
        self.accept()


class VarCard(ValueCard):
    edit_requested = Signal(int)
    delete_requested = Signal(int)

    def __init__(self, index: int, var: WatchVar, parent=None):
        try:
            p = var.parsed()
            bits = p.bit is None and (p.ftype in ("B", "S", "O", "I") or (p.ftype in STRUCT_FILES and p.word == 0))
            text = p.ftype in STRUCT_FILES and p.word is None and p.bit is None
        except ValueError:
            bits = text = False
        super().__init__(str(index), var.label, var.unit, var.address, bits=bits, text=text or False)
        self.index = index
        self.setFocusPolicy(Qt.ClickFocus)
        self.setContextMenuPolicy(Qt.CustomContextMenu)
        self.customContextMenuRequested.connect(self._menu)
        self.clicked.connect(lambda _k: self.edit_requested.emit(self.index))
        self.setToolTip(tr("Doble clic para editar · Supr para dejar de vigilar · clic derecho para más opciones"))

    def _menu(self, pos) -> None:
        m = QMenu(self)
        m.addAction(tr("Editar…"), lambda: self.edit_requested.emit(self.index))
        m.addAction(tr("Copiar valor"), lambda: QApplication.clipboard().setText(self.value.text()))
        m.addSeparator()
        m.addAction(tr("Dejar de vigilar"), lambda: self.delete_requested.emit(self.index))
        m.exec(self.mapToGlobal(pos))

    def keyPressEvent(self, e):
        if e.matches(QKeySequence.Delete) or e.key() == Qt.Key_Backspace:
            self.delete_requested.emit(self.index)
            return
        if e.key() in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_F2):
            self.edit_requested.emit(self.index)
            return
        super().keyPressEvent(e)

    def show_state(self, st: WatchState, live: bool) -> None:
        if st.error:
            self.set_error(tr("Dirección no válida"), st.error)
            self.meta.setText(st.var.address)
            return
        if st.ts is None:
            self.value.setText(tr("no vista"))
            T.set_tone(self.value, "faint")
            self.led.set_color(T.FAINT)
            self.meta.setText(tr("{address} · el SCADA no la ha leído ni escrito").format(address=st.var.address))
            self.setToolTip(tr("Esta dirección no aparece en el tráfico analizado: el analizador es pasivo y solo ve lo que el SCADA lee o escribe."))
            return
        p = st.var.parsed()
        tone = "text"
        if p.bit is not None:
            tone = "accent" if st.value else "muted"
        bits = int(st.value) if isinstance(st.value, int) and self.bits is not None else None
        self.set_value(st.text(), "", bits, tone)
        age = time.time() - st.ts
        if live:
            when = (tr("hace {age:.0f} s").format(age=age) if age < 120
                    else tr("a las {time}").format(time=f"{datetime.fromtimestamp(st.ts):%H:%M:%S}"))
        else:
            when = f"{datetime.fromtimestamp(st.ts):%H:%M:%S}"
        parts = [st.var.address, when, _source_text(st.source),
                 tr("{count} vez").format(count=st.count) if st.count == 1 else tr("{count} veces").format(count=st.count)]
        if st.flags():
            parts.insert(1, st.flags())
        if st.vmin is not None and st.vmax is not None and st.vmin != st.vmax and p.bit is None:
            parts.append(tr("mín {vmin:g} · máx {vmax:g}").format(vmin=st.vmin, vmax=st.vmax))
        self.meta.setText(" · ".join(parts))
        self.setToolTip(tr("Último valor visto en el tráfico ({source}). Doble clic para editar.").format(source=_source_text(st.source)))
        if live and age > STALE_S:
            self.set_stale()


class Df1WatchPanel(QWidget):
    """Pestaña «Variables»: lo que el usuario quiere mirar y su valor actual."""

    changed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.vars: list[WatchVar] = []
        self._cards: list[VarCard] = []
        self._observations = []
        self._live = False
        self._cols = 0

        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 8, 0, 0)
        split = QSplitter(Qt.Horizontal)
        lay.addWidget(split)

        # --- tarjetas
        left = QWidget()
        ll = QVBoxLayout(left); ll.setContentsMargins(0, 0, 0, 0)
        bar = QHBoxLayout()
        self.add_btn = button(tr("＋ Vigilar variable"), "primary", tooltip="Ctrl+N")
        self.import_btn = button(tr("Importar…"))
        self.export_btn = button(tr("Exportar…"))
        self.summary = label("", "Muted")
        bar.addWidget(self.add_btn)
        bar.addWidget(self.summary, 1)
        bar.addWidget(self.import_btn)
        bar.addWidget(self.export_btn)
        ll.addLayout(bar)
        self.hint = label(tr("Los valores salen del tráfico: se actualizan cada vez que el SCADA lee o escribe esa dirección."), "Faint", wrap=True)
        ll.addWidget(self.hint)
        self.scroll = QScrollArea(); self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        inner = QWidget()
        self.grid = QGridLayout(inner)
        self.grid.setContentsMargins(0, 4, 6, 4)
        self.grid.setSpacing(12)
        self.scroll.setWidget(inner)
        ll.addWidget(self.scroll, 1)
        self.empty = label(tr("Aún no vigilas ninguna variable.\n\nPulsa «＋ Vigilar variable» y escribe su dirección (p. ej. N7:0, F8:1, T4:0.ACC, B3:0/5), o haz doble clic en una de las direcciones detectadas en el tráfico →"), "Muted", wrap=True)
        self.empty.setAlignment(Qt.AlignCenter)
        ll.addWidget(self.empty, 1)
        split.addWidget(left)

        # --- detectadas
        right = QFrame(); right.setObjectName("Panel"); right.setMinimumWidth(240); right.setMaximumWidth(320)
        rl = QVBoxLayout(right); rl.setContentsMargins(14, 12, 14, 12)
        rl.addWidget(section_title(tr("Detectadas en el tráfico")))
        self.seen_info = label(tr("Direcciones que el SCADA lee o escribe. Doble clic o «Vigilar» para añadirlas."), "Muted", wrap=True)
        rl.addWidget(self.seen_info)
        self.seen = QListWidget()
        self.seen.setSelectionMode(QAbstractItemView.ExtendedSelection)
        rl.addWidget(self.seen, 1)
        self.watch_sel = button(tr("Vigilar seleccionadas"))
        rl.addWidget(self.watch_sel)
        split.addWidget(right)
        split.setStretchFactor(0, 1)
        split.setStretchFactor(1, 0)

        self.add_btn.clicked.connect(lambda: self.edit(None))
        self.import_btn.clicked.connect(self._import)
        self.export_btn.clicked.connect(self._export)
        self.watch_sel.clicked.connect(self._watch_selected)
        self.seen.itemDoubleClicked.connect(lambda it: self._watch_addresses([it.data(Qt.UserRole)]))
        add_shortcut(self, "Ctrl+N", lambda: self.edit(None), Qt.WidgetWithChildrenShortcut)
        add_shortcut(self.seen, ["Return", "Enter"], self._watch_selected, Qt.WidgetShortcut)
        self._load()
        self._rebuild()

    # -- persistencia -----------------------------------------------------------------------
    def _load(self) -> None:
        raw = QSettings().value("df1/watch", "", str)
        if raw:
            try:
                self.vars = vars_from_json(raw)
            except ValueError:
                self.vars = []

    def _save(self) -> None:
        QSettings().setValue("df1/watch", vars_to_json(self.vars))
        self.changed.emit()

    # -- edición ------------------------------------------------------------------------------
    def edit(self, index: int | None) -> None:
        d = VarDialog(self.vars[index] if index is not None else None, self)
        if not d.exec() or not d.result_var:
            return
        if index is None:
            self.vars.append(d.result_var)
        else:
            self.vars[index] = d.result_var
        self._save()
        self._rebuild()

    def remove(self, index: int) -> None:
        if 0 <= index < len(self.vars):
            del self.vars[index]
            self._save()
            self._rebuild()

    def _watch_addresses(self, addresses: list[str]) -> None:
        existing = {v.address for v in self.vars}
        new = [WatchVar(a) for a in addresses if a not in existing]
        if new:
            self.vars.extend(new)
            self._save()
            self._rebuild()

    def _watch_selected(self) -> None:
        self._watch_addresses([it.data(Qt.UserRole) for it in self.seen.selectedItems()])

    def _import(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, tr("Importar variables DF1"), "", tr("JSON (*.json)"))
        if not path:
            return
        try:
            with open(path, encoding="utf-8") as f:
                new = vars_from_json(f.read())
        except (OSError, ValueError) as e:
            QMessageBox.critical(self, tr("No se pudo importar"), str(e))
            return
        existing = {v.address for v in self.vars}
        self.vars.extend(v for v in new if v.address not in existing)
        self._save()
        self._rebuild()

    def _export(self) -> None:
        if not self.vars:
            QMessageBox.information(self, tr("Sin variables"), tr("Todavía no vigilas ninguna variable."))
            return
        path, _ = QFileDialog.getSaveFileName(self, tr("Exportar variables DF1"), "variables_df1.json", tr("JSON (*.json)"))
        if path:
            try:
                with open(path, "w", encoding="utf-8") as f:
                    f.write(vars_to_json(self.vars))
            except OSError as e:
                QMessageBox.critical(self, tr("No se pudo exportar"), str(e))

    # -- datos --------------------------------------------------------------------------------
    def set_observations(self, observations, live: bool) -> None:
        self._observations = observations
        self._live = live
        self.refresh()
        self._fill_seen()

    def refresh(self) -> None:
        states = evaluate(self.vars, self._observations)
        seen = 0
        for card, st in zip(self._cards, states):
            card.show_state(st, self._live)
            seen += st.ts is not None
        n = len(self.vars)
        self.summary.setText(tr("Variables: {n} · vistas en el tráfico: {seen}").format(n=n, seen=seen) if n else "")

    def _fill_seen(self) -> None:
        watched = {v.address for v in self.vars}
        cur = {it.data(Qt.UserRole) for it in self.seen.selectedItems()}
        self.seen.clear()
        for addr, n in seen_addresses(self._observations):
            times = tr("{count} vez").format(count=n) if n == 1 else tr("{count} veces").format(count=n)
            it = QListWidgetItem(f"{addr}   ·   {times}" + ("   ✓" if addr in watched else ""))
            it.setData(Qt.UserRole, addr)
            if addr in watched:
                it.setForeground(QColor(T.FAINT))
            self.seen.addItem(it)
            if addr in cur:
                it.setSelected(True)
        if not self.seen.count():
            it = QListWidgetItem(tr("(abre una captura o escucha un puerto)"))
            it.setFlags(Qt.NoItemFlags)
            self.seen.addItem(it)

    # -- tarjetas -----------------------------------------------------------------------------
    def _rebuild(self) -> None:
        for c in self._cards:
            c.hide(); c.setParent(None); c.deleteLater()
        self._cards = []
        for i, v in enumerate(self.vars):
            c = VarCard(i, v)
            c.edit_requested.connect(self.edit)
            c.delete_requested.connect(self.remove)
            self._cards.append(c)
        self._cols = 0
        self._relayout()
        self.empty.setVisible(not self.vars)
        self.scroll.setVisible(bool(self.vars))
        self.refresh()
        self._fill_seen()

    def _relayout(self) -> None:
        cols = max(1, (self.scroll.viewport().width() - 6) // 250)
        if cols == self._cols:
            return
        self._cols = cols
        while self.grid.count():
            self.grid.takeAt(0)
        for i, c in enumerate(self._cards):
            self.grid.addWidget(c, i // cols, i % cols)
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
