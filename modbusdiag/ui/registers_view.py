"""Tabla de registros del perfil (alta/edición/baja), lectura manual y escritura protegida."""

from __future__ import annotations

from datetime import datetime

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QKeySequence
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QCheckBox, QComboBox, QDialog,
                               QDialogButtonBox,
                               QDoubleSpinBox, QFormLayout, QFrame, QHBoxLayout, QHeaderView,
                               QLineEdit, QMessageBox, QPlainTextEdit, QSpinBox, QSplitter,
                               QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from ..core import pdu as P
from ..core.crc import append_crc
from ..core.profiles import ADDRESS_MODES
from ..core.registers import (BIT_TYPES, BYTE_ORDERS, REGISTER_TYPES, RegisterDef, decode,
                              format_bin, format_hex, modbus_reference, parse_reference)
from ..worker import ManualResult, PollValue, WriteResult
from . import theme as T
from .shortcuts import add_shortcut
from .widgets import button, label, section_title
from ..i18n import tr

COLS = [tr("Nombre"), "Slave", tr("Func"), tr("Dirección"), tr("En trama"), tr("Tipo"), tr("Escala"), tr("Unidad"), tr("Acceso"),
        tr("Sondeo"), tr("Gráfica"), tr("Valor"), tr("Crudo"), "Hex", tr("Binario"), tr("Estado")]
(C_NAME, C_SLAVE, C_FUNC, C_ADDR, C_WIRE, C_TYPE, C_SCALE, C_UNIT, C_ACCESS, C_POLL, C_CHART, C_VAL,
 C_RAW, C_HEX, C_BIN, C_STATE) = range(len(COLS))

ADDR_MODES = [("base0", tr("Dirección en la trama (base 0)")),
              ("base1", tr("Número del manual (base 1)")),
              ("ref", tr("Referencia 4xxxx / 3xxxx / 1xxxx / 0xxxx"))]


def slave_spin(tooltip: str) -> QSpinBox:
    sp = QSpinBox()
    sp.setRange(0, 247)
    sp.setSpecialValueText(tr("Conexión"))
    sp.setToolTip(tooltip)
    return sp


def function_combo(functions=(1, 2, 3, 4)) -> QComboBox:
    cb = QComboBox()
    for f in functions:
        cb.addItem(P.READ_FUNCTION_LABELS[f], f)
    return cb


class RegisterDialog(QDialog):
    def __init__(self, reg: RegisterDef | None, parent=None, wire_of=None):
        super().__init__(parent)
        self.setWindowTitle(tr("Editar registro") if reg else tr("Nuevo registro"))
        self.setMinimumWidth(460)
        reg = reg or RegisterDef(tr("Nuevo registro"), 0)
        self._key = reg.key
        self._wire_of = wire_of or (lambda f, a: a)
        form = QFormLayout(self)
        form.setVerticalSpacing(8)

        self.name = QLineEdit(reg.name)
        form.addRow(tr("Nombre"), self.name)

        form.addRow(section_title(tr("Dirección")))
        self.addr_mode = QComboBox()
        for k, text in ADDR_MODES:
            self.addr_mode.addItem(text, k)
        self.addr_mode.setToolTip(tr("Escribe la dirección tal como aparece en el manual del fabricante.\nBase 1: el manual empieza a contar en 1 (dirección en trama = número − 1).\nReferencia: notación clásica 40001 (holding), 30001 (input), 10001 (entradas discretas), 00001 (bobinas)."))
        self.addr = QLineEdit(str(reg.address))
        self.addr.setPlaceholderText(tr("p. ej. 100, 0x64 o 40101"))
        self.func = function_combo()
        self.func.setCurrentIndex(self.func.findData(reg.function))
        self.addr_preview = label("", "Muted")
        form.addRow(tr("Formato"), self.addr_mode)
        form.addRow(tr("Dirección"), self.addr)
        form.addRow(tr("Función"), self.func)
        form.addRow("", self.addr_preview)

        form.addRow(section_title(tr("Dato")))
        self.dtype = QComboBox()
        self.length = QSpinBox(); self.length.setRange(1, 2000); self.length.setValue(reg.length)
        self.length.setToolTip(tr("ASCII: registros (2 caracteres por registro). Bits: cantidad de bits."))
        self.order = QComboBox()
        for k, text in BYTE_ORDERS.items():
            self.order.addItem(text, k)
        self.order.setCurrentIndex(self.order.findData(reg.byte_order))
        self.order.setToolTip(tr("Cada fabricante ordena los bytes de los valores de 32/64 bits a su manera.\nSi un Float32 sale con valores absurdos, prueba CDAB."))
        self.count_info = label("", "Muted")
        form.addRow(tr("Tipo"), self.dtype)
        form.addRow(tr("Longitud"), self.length)
        form.addRow(tr("Orden de bytes"), self.order)
        form.addRow("", self.count_info)

        form.addRow(section_title(tr("Escala")))
        self.divisor = QDoubleSpinBox(); self.divisor.setDecimals(4); self.divisor.setRange(0.0001, 1e9)
        self.divisor.setValue(reg.divisor)
        self.divisor.setToolTip(tr("Valor = crudo ÷ divisor + desplazamiento. 10 → una décima; 0.1 → ×10."))
        self.offset = QDoubleSpinBox(); self.offset.setDecimals(4); self.offset.setRange(-1e9, 1e9)
        self.offset.setValue(reg.offset)
        self.decimals = QSpinBox(); self.decimals.setRange(-1, 6); self.decimals.setSpecialValueText(tr("Auto"))
        self.decimals.setValue(-1 if reg.decimals is None else reg.decimals)
        self.unit = QLineEdit(reg.unit)
        form.addRow(tr("Divisor"), self.divisor)
        form.addRow(tr("Desplazamiento"), self.offset)
        form.addRow(tr("Decimales"), self.decimals)
        form.addRow(tr("Unidad"), self.unit)

        form.addRow(section_title(tr("Otros")))
        self.slave = slave_spin(tr("Slave ID propio para este registro (para varios equipos en el mismo bus).\n«Conexión» = el Slave ID del panel lateral."))
        self.slave.setValue(reg.slave or 0)
        self.desc = QLineEdit(reg.description)
        self.bit_names = QPlainTextEdit("\n".join(f"{k}={v}" for k, v in sorted(reg.bit_names.items())))
        self.bit_names.setPlaceholderText(tr("Una línea por bit: 0=Reactivo bajo\n1=Sin reactivos"))
        self.bit_names.setMaximumHeight(110)
        self.read_only = QCheckBox(tr("Solo lectura (el panel de escritura no podrá escribir aquí)"))
        self.read_only.setChecked(reg.read_only)
        self.poll = QCheckBox(tr("Leer periódicamente")); self.poll.setChecked(reg.poll)
        self.chart = QCheckBox(tr("Mostrar en gráficas")); self.chart.setChecked(reg.chart)
        form.addRow(tr("Slave ID"), self.slave)
        form.addRow(tr("Descripción"), self.desc)
        form.addRow(tr("Nombres de bits"), self.bit_names)
        form.addRow("", self.read_only)
        form.addRow("", self.poll)
        form.addRow("", self.chart)

        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self._accept)
        bb.rejected.connect(self.reject)
        form.addRow(bb)
        self._form = form

        self._fill_types(reg.dtype)
        self.addr_mode.currentIndexChanged.connect(self._mode_changed)
        self.addr.textChanged.connect(self._upd)
        self.func.currentIndexChanged.connect(lambda: (self._fill_types(self.dtype.currentText()), self._upd()))
        self.dtype.currentTextChanged.connect(self._upd)
        self.length.valueChanged.connect(self._upd)
        self._upd()
        self.result_reg: RegisterDef | None = None

    def _fill_types(self, current: str) -> None:
        types = BIT_TYPES if self.func.currentData() in (1, 2) else REGISTER_TYPES
        self.dtype.blockSignals(True)
        self.dtype.clear()
        self.dtype.addItems(types)
        self.dtype.setCurrentText(current if current in types else types[0])
        self.dtype.blockSignals(False)

    def _mode_changed(self) -> None:
        # Convierte la dirección escrita al nuevo formato para no perderla
        old = getattr(self, "_last_parsed", None)
        mode = self.addr_mode.currentData()
        if old:
            func, addr = old
            self.addr.blockSignals(True)
            self.addr.setText(str(addr) if mode == "base0" else str(addr + 1) if mode == "base1"
                              else modbus_reference(func, addr))
            self.addr.blockSignals(False)
        self._upd()

    def _parse_address(self) -> tuple[int, int]:
        text = self.addr.text().strip()
        mode = self.addr_mode.currentData()
        if mode == "ref":
            return parse_reference(text)
        n = int(text, 0)
        if mode == "base1":
            if n < 1:
                raise ValueError(tr("En base 1 el número mínimo es 1"))
            n -= 1
        if not 0 <= n <= 0xFFFF:
            raise ValueError(tr("Dirección fuera de rango (0–65535)"))
        return self.func.currentData(), n

    def _upd(self, *_) -> None:
        mode = self.addr_mode.currentData()
        self.func.setEnabled(mode != "ref")
        try:
            func, addr = self._parse_address()
            if mode == "ref" and func != self.func.currentData():
                self.func.blockSignals(True)
                self.func.setCurrentIndex(self.func.findData(func))
                self.func.blockSignals(False)
                self._fill_types(self.dtype.currentText())
            self._last_parsed = (func, addr)
            wire = self._wire_of(func, addr)
            extra = tr(" (perfil {addr})").format(addr=addr) if wire != addr else ""
            self.addr_preview.setText(tr("→ función {func:02d} · dirección en trama {wire}{extra} · ref. {modbus_reference}").format(func=func, wire=wire, extra=extra, modbus_reference=modbus_reference(func, wire)))
            T.set_tone(self.addr_preview, "accent")
        except ValueError as e:
            self.addr_preview.setText(str(e) if self.addr.text().strip() else "")
            T.set_tone(self.addr_preview, "error")
        dt = self.dtype.currentText()
        numeric = dt not in ("Binary16", "ASCII", "Bit")
        for w in (self.divisor, self.offset, self.decimals):
            w.setEnabled(numeric)
        self._form.setRowVisible(self.length, dt in ("ASCII", "Bits"))
        self.length.setSuffix(" bits" if dt == "Bits" else " registros")
        self._form.setRowVisible(self.bit_names, dt in ("Binary16", "Bits"))
        self.order.setEnabled(dt not in ("Bit", "Bits"))
        self.chart.setEnabled(dt not in ("ASCII", "Binary16", "Bits"))
        n = self.length.value() if dt == "ASCII" else (0 if dt == "Bit" else
                                                        {"U32": 2, "I32": 2, "F32": 2, "U64": 4,
                                                         "I64": 4, "F64": 4}.get(dt, 1))
        self.count_info.setText(tr("Se lee 1 bit") if dt == "Bit" else
                                tr("Se leen {value} bits").format(value=self.length.value()) if dt == "Bits" else
                                tr("Se leen {n} registro(s)").format(n=n))

    def _parse_bit_names(self) -> dict[int, str]:
        names = {}
        for line in self.bit_names.toPlainText().splitlines():
            line = line.strip()
            if not line:
                continue
            k, sep, v = line.partition("=")
            if not sep:
                k, sep, v = line.partition(":")
            k = k.strip().lower().removeprefix("bit").strip()
            if not sep or not k.isdigit():
                raise ValueError(tr("Línea de nombres de bits no válida: «{line}» (usa 0=Nombre)").format(line=line))
            names[int(k)] = v.strip()
        return names

    def _accept(self):
        try:
            func, addr = self._parse_address()
            self._wire_of(func, addr)       # valida contra el direccionamiento del perfil
            r = RegisterDef(self.name.text().strip() or tr("Sin nombre"), addr, self.dtype.currentText(),
                            self.divisor.value(), self.unit.text().strip(), func,
                            self.order.currentData(), self.poll.isChecked(),
                            self.chart.isChecked() and self.chart.isEnabled(),
                            None if self.decimals.value() < 0 else self.decimals.value(),
                            self.desc.text().strip(), self.offset.value(), self.length.value(),
                            self.slave.value() or None, self.read_only.isChecked(),
                            self._parse_bit_names() if self.dtype.currentText() in ("Binary16", "Bits") else {},
                            key=self._key)
        except ValueError as e:
            QMessageBox.warning(self, tr("Registro no válido"), str(e))
            return
        self.result_reg = r
        self.accept()


class RegistersView(QWidget):
    registers_changed = Signal(object)          # list[RegisterDef]
    read_now = Signal(object)                   # RegisterDef
    manual_read = Signal(int, int, int, int)    # unit, func, address, count
    write_requested = Signal(int, int, int, object)  # unit, func, address, values
    addressing_changed = Signal(str)            # literal | offset

    def __init__(self, unit_provider, parent=None):
        super().__init__(parent)
        self._unit = unit_provider
        self._regs: list[RegisterDef] = []
        self._row_of: dict[str, int] = {}
        self._last_raw: dict[str, list[int]] = {}
        self._filling = False
        self._connected = False
        self._writes = False
        self._manual: ManualResult | None = None
        self._wire_of = lambda f, a: a

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 8, 0, 0)
        split = QSplitter(Qt.Vertical)
        lay.addWidget(split)

        # --- tabla
        top = QWidget()
        tl = QVBoxLayout(top)
        tl.setContentsMargins(0, 0, 0, 0)
        bar = QHBoxLayout()
        self.add_btn = button(tr("＋ Añadir"))
        self.edit_btn = button(tr("Editar"))
        self.dup_btn = button(tr("Duplicar"))
        self.del_btn = button(tr("Eliminar"))
        self.read_btn = button(tr("Leer seleccionados"), tooltip=tr("Lectura inmediata de las filas seleccionadas"))
        for b in (self.add_btn, self.edit_btn, self.dup_btn, self.del_btn):
            bar.addWidget(b)
        bar.addSpacing(12)
        bar.addWidget(self.read_btn)
        bar.addStretch(1)
        bar.addWidget(label(tr("Direccionamiento"), "Muted"))
        self.addr_mode = QComboBox()
        self.addr_mode.addItem(tr("Tal cual"), "literal")
        self.addr_mode.addItem(tr("Desplazamiento"), "offset")
        self.addr_mode.setToolTip("\n".join(ADDRESS_MODES.values()) +
                                  tr("\nSi no sabes cuál usa el equipo, prueba los dos (o el escáner con «ambas»)."))
        bar.addWidget(self.addr_mode)
        bar.addWidget(label("Float32", "Muted"))
        self.float_order = QComboBox()
        self.float_order.addItem(tr("Normal (ABCD)"), "ABCD")
        self.float_order.addItem(tr("Swapped (CDAB)"), "CDAB")
        self.float_order.addItem(tr("Mixto"), "")
        self.float_order.setToolTip(tr("Orden de palabras de TODOS los valores de 32 bits del perfil.\n«Swapped floating point» = palabras intercambiadas (CDAB)."))
        bar.addWidget(self.float_order)
        tl.addLayout(bar)
        self.profile_info = label("", "Faint")
        tl.addWidget(self.profile_info)

        self.table = QTableWidget(0, len(COLS))
        self.table.setHorizontalHeaderLabels(COLS)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(28)
        self.table.setShowGrid(False)
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(QHeaderView.ResizeToContents)
        hh.setSectionResizeMode(C_STATE, QHeaderView.Stretch)
        hh.setMinimumSectionSize(44)
        self.table.horizontalHeaderItem(C_SLAVE).setToolTip(tr("Slave ID propio del registro («—» = el de la conexión)"))
        self.table.horizontalHeaderItem(C_ADDR).setToolTip(tr("Dirección tal como está en el perfil / manual"))
        self.table.horizontalHeaderItem(C_WIRE).setToolTip(tr("Dirección que viaja en la trama según el direccionamiento del perfil"))
        tl.addWidget(self.table)
        split.addWidget(top)

        # --- lectura manual y escritura
        bottom = QWidget()
        bl = QHBoxLayout(bottom)
        bl.setContentsMargins(0, 8, 0, 0)
        bl.setSpacing(12)
        bl.addWidget(self._build_manual(), 3)
        bl.addWidget(self._build_write(), 2)
        split.addWidget(bottom)
        split.setStretchFactor(0, 3)
        split.setStretchFactor(1, 2)

        self.add_btn.clicked.connect(self._add)
        self.edit_btn.clicked.connect(self._edit_selected)
        self.dup_btn.clicked.connect(self._duplicate)
        self.del_btn.clicked.connect(self._delete)
        self.read_btn.clicked.connect(self._read_selected)
        self.table.cellDoubleClicked.connect(lambda r, c: c not in (C_POLL, C_CHART) and self._edit_row(r))
        self.table.itemChanged.connect(self._item_changed)
        self.table.itemSelectionChanged.connect(self._sel_changed)
        self.addr_mode.activated.connect(lambda: self.addressing_changed.emit(self.addr_mode.currentData()))
        self.float_order.activated.connect(self._apply_float_order)
        T.theme_signals.changed.connect(lambda _n: self._refill())
        self._install_shortcuts()
        self._sel_changed()
        self.set_connected(False)

    # ---------------------------------------------------------------- paneles inferiores
    def _build_manual(self) -> QFrame:
        box = QFrame(); box.setObjectName("Panel")
        l = QVBoxLayout(box); l.setContentsMargins(14, 12, 14, 12)
        l.addWidget(section_title(tr("Lectura manual · cualquier dirección")))
        row = QHBoxLayout()
        self.m_slave = slave_spin(tr("Slave ID para esta lectura («Conexión» = el del panel lateral)"))
        self.m_func = function_combo()
        self.m_func.setCurrentIndex(2)
        self.m_addr = QSpinBox(); self.m_addr.setRange(0, 65535)
        self.m_addr.setToolTip(tr("Dirección en la trama (base 0)"))
        self.m_count = QSpinBox(); self.m_count.setRange(1, 125); self.m_count.setValue(1)
        self.m_btn = button(tr("Leer"), "primary")
        for text, w in (("Slave", self.m_slave), (tr("Función"), self.m_func), (tr("Dirección"), self.m_addr),
                        (tr("Cantidad"), self.m_count)):
            row.addWidget(label(text, "Muted")); row.addWidget(w)
        row.addStretch(1)
        row.addWidget(self.m_btn)
        l.addLayout(row)
        info = QHBoxLayout()
        self.m_ref = label("", "Faint")
        self.m_status = label("", "Muted", wrap=True)
        self.m_add = button(tr("Añadir al perfil"), tooltip=tr("Crea registros con las filas seleccionadas del resultado"))
        self.m_add.setEnabled(False)
        info.addWidget(self.m_ref)
        info.addWidget(self.m_status, 1)
        info.addWidget(self.m_add)
        l.addLayout(info)
        self.m_table = QTableWidget(0, 7)
        self.m_table.setHorizontalHeaderLabels([tr("Dirección"), tr("Ref."), "U16 / bit", "I16", "Hex", tr("Binario"),
                                                tr("ASCII · 32 bits con el siguiente")])
        self.m_table.verticalHeader().setVisible(False)
        self.m_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.m_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.m_table.setShowGrid(False)
        self.m_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.m_table.horizontalHeader().setStretchLastSection(True)
        self.m_table.setFont(T.mono_font(9))
        l.addWidget(self.m_table, 1)
        self.m_btn.clicked.connect(self._manual_read)
        self.m_add.clicked.connect(self._manual_add)
        self.m_func.currentIndexChanged.connect(self._upd_manual_ref)
        self.m_addr.valueChanged.connect(self._upd_manual_ref)
        self.m_table.itemSelectionChanged.connect(
            lambda: self.m_add.setEnabled(bool(self.m_table.selectedItems())))
        self._upd_manual_ref()
        return box

    def _build_write(self) -> QFrame:
        box = QFrame(); box.setObjectName("Panel")
        l = QVBoxLayout(box); l.setContentsMargins(14, 12, 14, 12)
        l.addWidget(section_title(tr("Escritura · funciones 05 / 06 / 15 / 16")))
        self.w_lock = label("", "Muted", wrap=True)
        l.addWidget(self.w_lock)
        form = QFormLayout()
        self.w_func = QComboBox()
        for f, text in ((6, tr("06 · Un registro")), (16, tr("16 · Varios registros")),
                        (5, tr("05 · Una bobina")), (15, tr("15 · Varias bobinas"))):
            self.w_func.addItem(text, f)
        self.w_slave = slave_spin(tr("Slave ID destino («Conexión» = el del panel lateral)"))
        self.w_addr = QSpinBox(); self.w_addr.setRange(0, 65535)
        self.w_values = QLineEdit()
        form.addRow(tr("Función"), self.w_func)
        form.addRow("Slave", self.w_slave)
        form.addRow(tr("Dirección"), self.w_addr)
        form.addRow(tr("Valor(es)"), self.w_values)
        l.addLayout(form)
        self.w_btn = button(tr("Escribir…"), "danger")
        l.addWidget(self.w_btn)
        self.w_status = label("", "Muted", wrap=True)
        l.addWidget(self.w_status)
        l.addStretch(1)
        self.w_btn.clicked.connect(self._write)
        self.w_func.currentIndexChanged.connect(self._upd_write_hint)
        self._write_widgets = (self.w_func, self.w_slave, self.w_addr, self.w_values, self.w_btn)
        self._upd_write_hint()
        return box

    # ---------------------------------------------------------------- datos
    def registers(self) -> list[RegisterDef]:
        return list(self._regs)

    def set_registers(self, regs: list[RegisterDef], emit: bool = True) -> None:
        self._regs = list(regs)
        self._refill()
        if emit:
            self.registers_changed.emit(self.registers())

    def set_profile_info(self, text: str) -> None:
        self.profile_info.setText(text)

    def set_addressing(self, mode: str, wire_of) -> None:
        self._wire_of = wire_of
        self.addr_mode.setCurrentIndex(self.addr_mode.findData(mode))
        self._refill()

    def _update_float_combo(self) -> None:
        orders = {r.byte_order for r in self._regs if r.count == 2 and not r.is_bit_block and not r.is_text}
        idx = self.float_order.findData(orders.pop() if len(orders) == 1 else "")
        self.float_order.setCurrentIndex(idx if idx >= 0 else 2)

    def _apply_float_order(self) -> None:
        order = self.float_order.currentData()
        if not order:
            self._update_float_combo()
            return
        n = 0
        for r in self._regs:
            if r.count == 2 and not r.is_bit_block and not r.is_text and r.byte_order != order:
                r.byte_order = order
                n += 1
                self._last_raw.pop(r.key, None)
        if n:
            self.set_registers(self._regs)

    def _wire_text(self, r: RegisterDef) -> tuple[str, bool]:
        try:
            return str(self._wire_of(r.function, r.address)), True
        except ValueError:
            return tr("fuera de base"), False

    def add_registers(self, regs: list[RegisterDef]) -> None:
        self._regs.extend(regs)
        self.set_registers(self._regs)

    def _refill(self) -> None:
        self._filling = True
        sel = {self._regs[i.row()].key for i in self.table.selectionModel().selectedRows()
               if i.row() < len(self._regs)} if self.table.rowCount() else set()
        self.table.clearSelection()
        self.table.setRowCount(len(self._regs))
        self._row_of = {}
        for row, r in enumerate(self._regs):
            self._row_of[r.key] = row
            wire, wire_ok = self._wire_text(r)
            vals = [r.name, str(r.slave) if r.slave else "—", f"{r.function:02d}", str(r.address),
                    wire, r.type_text(), r.scale_text(), r.unit, tr("Lectura") if r.read_only else tr("L/E")]
            for c, v in enumerate(vals):
                it = QTableWidgetItem(v)
                if c in (C_ADDR, C_FUNC, C_SLAVE, C_WIRE):
                    it.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                if c in (C_SLAVE, C_ACCESS) or (c == C_WIRE and wire == str(r.address)):
                    it.setForeground(QColor(T.MUTED))
                if c == C_WIRE:
                    if not wire_ok:
                        it.setForeground(QColor(T.ERROR))
                        it.setToolTip(tr("Esta dirección es menor que la base del direccionamiento por desplazamiento"))
                    else:
                        it.setToolTip(f"ref. {modbus_reference(r.function, int(wire))}")
                if c == C_NAME and r.description:
                    it.setToolTip(r.description)
                self.table.setItem(row, c, it)
            for c, flag in ((C_POLL, r.poll), (C_CHART, r.chart)):
                it = QTableWidgetItem()
                it.setFlags(Qt.ItemIsUserCheckable | Qt.ItemIsEnabled | Qt.ItemIsSelectable)
                it.setCheckState(Qt.Checked if flag else Qt.Unchecked)
                self.table.setItem(row, c, it)
            for c in (C_VAL, C_RAW, C_HEX, C_BIN, C_STATE):
                it = QTableWidgetItem("")
                if c in (C_HEX, C_BIN, C_RAW):
                    it.setFont(T.mono_font(9))
                if c in (C_VAL, C_RAW):
                    it.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                self.table.setItem(row, c, it)
            if r.key in self._last_raw:
                self._show_raw(row, r, self._last_raw[r.key])
            if r.key in sel:
                self.table.selectRow(row)
        self._filling = False
        self._update_float_combo()

    def _show_raw(self, row: int, r: RegisterDef, regs: list[int]) -> None:
        try:
            v = r.value(regs)
        except (ValueError, Exception):
            return
        if r.is_bit:
            text, raw, hx, bn = ("ON" if v else "OFF"), str(v), "", ""
        elif r.is_bit_block:
            text, raw, hx, bn = "activos: " + r.alarm_text(v), "", "", r.format_value(v)
        else:
            if r.is_bits:
                text = r.alarm_text(v) if r.bit_names else (
                    "bits " + ",".join(str(i) for i in r.active_bits(v)) if r.active_bits(v) else "ninguno")
            else:
                text = r.format_value(v, with_unit=True)
            dec = decode(r.dtype, regs, r.byte_order)
            raw = "" if r.is_text else (f"{dec:g}" if isinstance(dec, float) else str(dec))
            hx, bn = format_hex(regs, r.byte_order), ("" if r.count > 4 else format_bin(regs, r.byte_order))
        self.table.item(row, C_VAL).setText(text)
        self.table.item(row, C_RAW).setText(raw)
        self.table.item(row, C_HEX).setText(hx)
        self.table.item(row, C_BIN).setText(bn)

    def update_value(self, pv: PollValue) -> None:
        row = self._row_of.get(pv.key)
        if row is None:
            return
        r = self._regs[row]
        st = self.table.item(row, C_STATE)
        if pv.error:
            st.setText(pv.error)
            st.setForeground(QColor(T.ERROR))
            st.setToolTip(pv.error)
        else:
            self._last_raw[pv.key] = pv.regs
            self._show_raw(row, r, pv.regs)
            st.setText("OK " + datetime.fromtimestamp(pv.timestamp).strftime("%H:%M:%S"))
            st.setForeground(QColor(T.OK))
            st.setToolTip("")

    def set_connected(self, connected: bool) -> None:
        self._connected = connected
        self.m_btn.setEnabled(connected)
        self._sel_changed()
        self._update_write_enabled()

    def set_writes_enabled(self, on: bool) -> None:
        self._writes = on
        self._update_write_enabled()

    def _update_write_enabled(self) -> None:
        on = self._writes
        for w in self._write_widgets:
            w.setEnabled(on)
        self.w_btn.setEnabled(on and self._connected)
        self.w_lock.setText(tr("⚠ Escrituras HABILITADAS: cada envío pide confirmación.") if on else
                            tr("🔒 Bloqueada. Activa el interruptor «Escrituras» del panel lateral."))
        T.set_tone(self.w_lock, "error" if on else "muted")

    # ---------------------------------------------------------------- acciones de tabla
    def _install_shortcuts(self) -> None:
        tbl = Qt.WidgetWithChildrenShortcut
        add_shortcut(self.table, QKeySequence.Delete, self._delete, tbl)
        add_shortcut(self.table, ["Return", "Enter", "F2"], self._edit_selected, tbl)
        add_shortcut(self.table, "Ctrl+D", self._duplicate, tbl)
        add_shortcut(self.table, "Ctrl+R", lambda: self.read_btn.isEnabled() and self._read_selected(), tbl)
        add_shortcut(self.table, QKeySequence.Copy, self._copy_rows, tbl)
        for b, key in ((self.add_btn, "Ctrl+N"), (self.edit_btn, "Intro / F2"), (self.dup_btn, "Ctrl+D"),
                       (self.del_btn, tr("Supr")), (self.read_btn, "Ctrl+R")):
            b.setToolTip((b.toolTip() + " · " if b.toolTip() else "") + key)

    def _copy_rows(self) -> None:
        rows = self._selected_rows()
        if not rows:
            return
        cols = range(self.table.columnCount())
        lines = ["\t".join(self.table.horizontalHeaderItem(c).text() for c in cols)]
        for r in rows:
            cells = []
            for c in cols:
                it = self.table.item(r, c)
                if c in (C_POLL, C_CHART):
                    cells.append(tr("sí") if it and it.checkState() == Qt.Checked else "no")
                else:
                    cells.append(it.text() if it else "")
            lines.append("\t".join(cells))
        QApplication.clipboard().setText("\n".join(lines))

    def _selected_rows(self) -> list[int]:
        return sorted({i.row() for i in self.table.selectionModel().selectedRows()})

    def _sel_changed(self) -> None:
        n = len(self._selected_rows())
        self.edit_btn.setEnabled(n == 1)
        self.dup_btn.setEnabled(n == 1)
        self.del_btn.setEnabled(n >= 1)
        self.read_btn.setEnabled(n >= 1 and self._connected)

    def _item_changed(self, it: QTableWidgetItem) -> None:
        if self._filling or it.column() not in (C_POLL, C_CHART):
            return
        r = self._regs[it.row()]
        checked = it.checkState() == Qt.Checked
        if it.column() == C_POLL:
            r.poll = checked
        else:
            r.chart = checked
        self.registers_changed.emit(self.registers())

    def _add(self) -> None:
        d = RegisterDialog(None, self, self._wire_of)
        if d.exec() and d.result_reg:
            self._regs.append(d.result_reg)
            self.set_registers(self._regs)
            self.table.selectRow(len(self._regs) - 1)

    def edit_key(self, key: str) -> None:
        if key in self._row_of:
            self._edit_row(self._row_of[key])

    def _edit_row(self, row: int) -> None:
        d = RegisterDialog(self._regs[row], self, self._wire_of)
        if d.exec() and d.result_reg:
            old, new = self._regs[row], d.result_reg
            if (old.address, old.dtype, old.function, old.length) != (new.address, new.dtype,
                                                                     new.function, new.length):
                self._last_raw.pop(old.key, None)
            self._regs[row] = new
            self.set_registers(self._regs)

    def _edit_selected(self) -> None:
        rows = self._selected_rows()
        if rows:
            self._edit_row(rows[0])

    def _duplicate(self) -> None:
        rows = self._selected_rows()
        if rows:
            copy = RegisterDef.from_dict(self._regs[rows[0]].to_dict())
            copy.name += " (copia)"
            self._regs.insert(rows[0] + 1, copy)
            self.set_registers(self._regs)

    def _delete(self) -> None:
        rows = self._selected_rows()
        if not rows:
            return
        names = ", ".join(self._regs[r].name for r in rows[:5]) + ("…" if len(rows) > 5 else "")
        if QMessageBox.question(self, tr("Eliminar"), tr("¿Eliminar {len} registro(s)?\n{names}").format(len=len(rows), names=names)) != QMessageBox.Yes:
            return
        for r in reversed(rows):
            self._last_raw.pop(self._regs[r].key, None)
            del self._regs[r]
        self.set_registers(self._regs)

    def _read_selected(self) -> None:
        for row in self._selected_rows():
            self.read_now.emit(self._regs[row])

    # ---------------------------------------------------------------- lectura manual
    def _upd_manual_ref(self, *_) -> None:
        f = self.m_func.currentData()
        self.m_count.setMaximum(P.MAX_READ[f])
        self.m_ref.setText(f"ref. {modbus_reference(f, self.m_addr.value())}")

    def _manual_unit(self, spin: QSpinBox) -> int:
        return spin.value() or self._unit()

    def _manual_read(self) -> None:
        self.m_status.setText(tr("Leyendo…"))
        T.set_tone(self.m_status, "muted")
        self.manual_read.emit(self._manual_unit(self.m_slave), self.m_func.currentData(),
                              self.m_addr.value(), self.m_count.value())

    def show_manual_result(self, res: ManualResult) -> None:
        if res.error:
            self.m_status.setText(f"{res.address} ×{res.count}: {res.error}")
            T.set_tone(self.m_status, "error")
            return
        self._manual = res
        self.m_status.setText(tr("OK · Slave {unit} · {count} {function_in} · {latency_ms:.0f} ms").format(unit=res.unit, count=res.count, function_in='bits' if res.function in (1, 2) else 'reg.', latency_ms=res.latency_ms))
        T.set_tone(self.m_status, "ok")
        vals = res.regs
        self.m_table.setRowCount(len(vals))
        bits = res.function in (1, 2)
        for i, v in enumerate(vals):
            addr = res.address + i
            if bits:
                cells = [str(addr), modbus_reference(res.function, addr), "ON (1)" if v else "OFF (0)",
                         "", "", "", ""]
            else:
                s16 = v - 0x10000 if v & 0x8000 else v
                ascii_ = "".join(chr(b) if 32 <= b < 127 else "·" for b in (v >> 8, v & 0xFF))
                extra = f"'{ascii_}'"
                if i + 1 < len(vals):
                    pair = [v, vals[i + 1]]
                    extra += (f"   U32 {decode('U32', pair)} · I32 {decode('I32', pair)} · "
                              f"F32 {decode('F32', pair):.6g} · F32 CDAB {decode('F32', pair, 'CDAB'):.6g}")
                cells = [str(addr), modbus_reference(res.function, addr), str(v), str(s16),
                         f"0x{v:04X}", format_bin([v]), extra]
            for c, text in enumerate(cells):
                it = QTableWidgetItem(text)
                if c in (2, 3):
                    it.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                self.m_table.setItem(i, c, it)

    def _manual_add(self) -> None:
        res = self._manual
        if not res or not res.regs:
            return
        rows = sorted({i.row() for i in self.m_table.selectedItems()})
        slave = self.m_slave.value() or None
        new = [RegisterDef(f"{'Bit' if res.function in (1, 2) else 'Reg'} {res.address + r}",
                           res.address + r, "Bit" if res.function in (1, 2) else "U16",
                           function=res.function, slave=slave)
               for r in rows if r < len(res.regs)]
        if new:
            self.add_registers(new)
            self.m_status.setText(tr("{len} registro(s) añadidos al perfil. Edítalos para darles nombre, tipo y escala.").format(len=len(new)))
            T.set_tone(self.m_status, "accent")

    # ---------------------------------------------------------------- escritura
    def _upd_write_hint(self, *_) -> None:
        f = self.w_func.currentData()
        self.w_values.setPlaceholderText({6: tr("p. ej. 100  ·  0x1F  ·  -5"), 16: tr("p. ej. 1, 2, 3"),
                                          5: tr("1 / 0  ·  on / off"), 15: tr("p. ej. 1, 0, 1, 1")}[f])

    @staticmethod
    def _parse_values(text: str, coils: bool = False) -> list[int]:
        out = []
        for tok in text.replace(";", ",").replace(" ", ",").split(","):
            tok = tok.strip().lower()
            if not tok:
                continue
            if coils:
                if tok in ("1", "on", "true", "si", "sí"):
                    out.append(1)
                elif tok in ("0", "off", "false", "no"):
                    out.append(0)
                else:
                    raise ValueError(tr("Valor de bobina no válido: {tok} (usa 1/0 u on/off)").format(tok=tok))
                continue
            v = int(tok, 0)
            if -0x8000 <= v < 0:
                v &= 0xFFFF   # complemento a dos (I16)
            if not 0 <= v <= 0xFFFF:
                raise ValueError(tr("Valor fuera de rango 16 bits: {tok}").format(tok=tok))
            out.append(v)
        if not out:
            raise ValueError(tr("Introduce al menos un valor"))
        return out

    def _write(self) -> None:
        if not self._writes:
            return
        try:
            func = self.w_func.currentData()
            values = self._parse_values(self.w_values.text(), coils=func in (5, 15))
            addr = self.w_addr.value()
            unit = self._manual_unit(self.w_slave)
            if func in (5, 6) and len(values) != 1:
                raise ValueError(tr("La función {func:02d} escribe un único valor").format(func=func))
            blocked = self._read_only_overlap(func, addr, len(values))
            if blocked:
                raise ValueError(tr("Escritura rechazada: «{blocked}» está marcado como solo lectura en el perfil activo").format(blocked=blocked))
            req = {5: lambda: P.write_coil_request(addr, bool(values[0])),
                   6: lambda: P.write_single_request(addr, values[0]),
                   15: lambda: P.write_coils_request(addr, values),
                   16: lambda: P.write_multiple_request(addr, values)}[func]()
        except ValueError as e:
            self.w_status.setText(str(e))
            T.set_tone(self.w_status, "error")
            return
        frame = append_crc(bytes((unit,)) + req).hex(" ").upper()
        msg = (tr("Se va a ESCRIBIR en el esclavo {unit}:\n\n  {function_names_func} · dirección {addr}\n  Valor(es): {values}\n\nTrama: {frame}\n\n¿Enviar?").format(unit=unit, function_names_func=P.FUNCTION_NAMES[func], addr=addr, values=values, frame=frame))
        if QMessageBox.warning(self, tr("Confirmar escritura"), msg, QMessageBox.Yes | QMessageBox.No,
                               QMessageBox.No) != QMessageBox.Yes:
            return
        self.w_status.setText(tr("Enviando…"))
        self.write_requested.emit(unit, func, addr, values)

    def _read_only_overlap(self, func: int, addr: int, n: int) -> str | None:
        """Nombre del primer registro de solo lectura que pisaría esta escritura."""
        table = 1 if func in (5, 15) else 3          # bobinas o holding registers
        for r in self._regs:
            if not r.read_only or r.function != table:
                continue
            try:
                start = self._wire_of(r.function, r.address)
            except ValueError:
                continue
            if start < addr + n and addr < start + r.count:
                return r.name
        return None

    def show_write_result(self, res: WriteResult) -> None:
        self.w_status.setText(res.message)
        T.set_tone(self.w_status, "ok" if res.ok else "error")
