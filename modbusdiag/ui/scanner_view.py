"""Escáner: búsqueda de parámetros de puerto/Slave ID y explorador de direcciones."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QFrame, QGridLayout,
                               QHBoxLayout, QHeaderView, QPlainTextEdit, QProgressBar, QSpinBox,
                               QTableWidget, QTableWidgetItem, QTabWidget, QVBoxLayout, QWidget)

from ..core import pdu as P
from ..core.registers import RegisterDef, modbus_reference
from ..transport.serial_transport import PARITY_NAMES
from ..worker import PRIORITY_COMBOS, ExploreParams, ExploreRow, ScanHit, ScanParams, ScanRow
from . import theme as T
from .widgets import button, label, section_title
from ..i18n import tr

SCAN_BAUDS = [9600, 19200, 4800, 38400, 57600, 115200]


STATUS_TEXT = {"ok": "OK", "exception": tr("Excepción"), "timeout": "Timeout", "crc": tr("CRC malo / ruido"),
               "noise": tr("Trama no válida"), "wrong_slave": tr("Otro esclavo"), "error": tr("Error")}
def addr_mode_text(code: str) -> str:
    """Texto visible de los códigos de direccionamiento del escáner."""
    return {"literal": tr("tal cual"), "offset": tr("desplazada")}.get(code, code)


STATUS_TONE = {"ok": "ok", "exception": "warn", "timeout": "faint", "crc": "error", "noise": "error",
               "wrong_slave": "warn", "error": "error"}


class PortScanPage(QWidget):
    start_requested = Signal(object)   # ScanParams
    cancel_requested = Signal()
    apply_requested = Signal(object)   # ScanRow

    def __init__(self, conn_provider, parent=None):
        super().__init__(parent)
        self._conn = conn_provider          # -> ConnSettings del panel lateral
        self._tcp = False
        self._rows: list[ScanRow] = []
        self._visible: list[ScanRow] = []
        self._running = False
        self._bases = {1: 0, 2: 10000, 3: 40000, 4: 30000}

        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 8, 0, 0)
        lay.setSpacing(12)

        # --- parámetros
        cfg = QFrame(); cfg.setObjectName("Panel"); cfg.setFixedWidth(340)
        cl = QVBoxLayout(cfg); cl.setContentsMargins(16, 14, 16, 14); cl.setSpacing(7)
        cl.addWidget(section_title(tr("Velocidades")))
        g = QGridLayout()
        self.bauds: list[QCheckBox] = []
        for i, b in enumerate(SCAN_BAUDS):
            cb = QCheckBox(str(b)); cb.setChecked(b in (9600, 19200)); cb.setProperty("baud", b)
            self.bauds.append(cb); g.addWidget(cb, i // 3, i % 3)
        cl.addLayout(g)
        cl.addWidget(section_title(tr("Paridad y bits de parada")))
        pr = QHBoxLayout()
        self.parities: list[QCheckBox] = []
        for k, v in PARITY_NAMES.items():
            cb = QCheckBox(v); cb.setChecked(True); cb.setProperty("parity", k)
            self.parities.append(cb); pr.addWidget(cb)
        cl.addLayout(pr)
        sr = QHBoxLayout()
        self.sb1 = QCheckBox(tr("1 bit de parada")); self.sb1.setChecked(True)
        self.sb2 = QCheckBox("2 bits"); self.sb2.setChecked(True)
        sr.addWidget(self.sb1); sr.addWidget(self.sb2); sr.addStretch(1)
        cl.addLayout(sr)

        cl.addWidget(section_title(tr("Slave ID")))
        ir = QHBoxLayout()
        self.id_fixed = QCheckBox(tr("Fijo"))
        self.id_from = QSpinBox(); self.id_from.setRange(1, 247); self.id_from.setValue(1)
        self.id_to = QSpinBox(); self.id_to.setRange(1, 247); self.id_to.setValue(32)
        ir.addWidget(self.id_fixed); ir.addWidget(self.id_from); ir.addWidget(label(tr("a"), "Muted")); ir.addWidget(self.id_to)
        cl.addLayout(ir)

        cl.addWidget(section_title(tr("Consulta de prueba")))
        g2 = QGridLayout(); g2.setVerticalSpacing(7)
        self.func = QComboBox()
        for f in (1, 2, 3, 4):
            self.func.addItem(P.READ_FUNCTION_LABELS[f], f)
        self.func.setCurrentIndex(2)
        self.addr = QSpinBox(); self.addr.setRange(0, 65535); self.addr.setValue(0)
        self.addr.setToolTip(tr("Dirección de prueba tal como aparece en el manual / perfil.\nUna excepción Modbus también cuenta como «el equipo responde»."))
        self.addr_mode = QComboBox()
        self.addr_mode.addItem(tr("Tal cual"), "literal")
        self.addr_mode.addItem(tr("Desplazada"), "offset")
        self.addr_mode.addItem(tr("Ambas"), "both")
        self.addr_mode.setToolTip(tr("Desplazada: se resta la base (30000 input, 40000 holding, 10000 discretas).\nAmbas: prueba las dos direcciones en cada combinación."))
        self.count = QSpinBox(); self.count.setRange(1, 125); self.count.setValue(1)
        self.timeout = QSpinBox(); self.timeout.setRange(30, 5000); self.timeout.setValue(250)
        self.timeout.setSuffix(" ms"); self.timeout.setSingleStep(50)
        rows = [(tr("Función"), self.func), (tr("Dirección"), self.addr), (tr("Direccionamiento"), self.addr_mode),
                (tr("Cantidad"), self.count), ("Timeout", self.timeout)]
        for i, (t, w) in enumerate(rows):
            g2.addWidget(label(t, "Muted"), i, 0)
            g2.addWidget(w, i, 1)
        cl.addLayout(g2)
        self.addr_preview = label("", "Faint", wrap=True)
        cl.addWidget(self.addr_preview)
        self.stop_first = QCheckBox(tr("Detener al encontrar el equipo")); self.stop_first.setChecked(False)
        cl.addWidget(self.stop_first)
        self.estimate = label("", "Faint", wrap=True)
        cl.addWidget(self.estimate)
        cl.addStretch(1)
        self.priority_btn = button(tr("Probar primero 19200 8E2 y 9600 8N1"))
        self.priority_btn.setToolTip(tr("Prueba solo esas dos combinaciones con el Slave ID y la consulta elegidos"))
        cl.addWidget(self.priority_btn)
        self.start_btn = button(tr("Escanear todo"), "primary"); self.start_btn.setMinimumHeight(36)
        self.cancel_btn = button(tr("Cancelar"), "danger"); self.cancel_btn.setEnabled(False)
        br = QHBoxLayout(); br.addWidget(self.start_btn, 1); br.addWidget(self.cancel_btn)
        cl.addLayout(br)
        lay.addWidget(cfg)

        # --- progreso y resultados
        right = QVBoxLayout()
        right.setSpacing(8)
        self.current = label(tr("Listo. El escáner usa la conexión elegida en el panel lateral."), "Muted")
        right.addWidget(self.current)
        self.progress = QProgressBar(); self.progress.setFixedHeight(10)
        right.addWidget(self.progress)
        fr = QHBoxLayout()
        fr.addWidget(section_title(tr("Resultado por combinación")))
        fr.addStretch(1)
        self.hide_timeouts = QCheckBox(tr("Ocultar timeouts"))
        fr.addWidget(self.hide_timeouts)
        self.progress_text = label("", "Faint")
        fr.addWidget(self.progress_text)
        right.addLayout(fr)
        self.table = QTableWidget(0, 7)
        self.table.setHorizontalHeaderLabels([tr("Velocidad"), tr("Formato"), "Slave", tr("Dirección"), tr("Resultado"),
                                              tr("Latencia"), tr("Detalle")])
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(24)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setShowGrid(False)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setStretchLastSection(True)
        right.addWidget(self.table, 3)
        ar = QHBoxLayout()
        self.summary = label("", "Faint")
        ar.addWidget(self.summary, 1)
        self.apply_btn = button(tr("Aplicar a la conexión"), "primary"); self.apply_btn.setEnabled(False)
        ar.addWidget(self.apply_btn)
        right.addLayout(ar)
        right.addWidget(section_title(tr("Notas")))
        self.notes = QPlainTextEdit(); self.notes.setReadOnly(True); self.notes.setMaximumHeight(110)
        right.addWidget(self.notes, 1)
        lay.addLayout(right, 1)

        self.start_btn.clicked.connect(self._start)
        self.priority_btn.clicked.connect(lambda: self._start(priority=True))
        self.cancel_btn.clicked.connect(self.cancel_requested)
        self.apply_btn.clicked.connect(self._apply)
        self.table.itemSelectionChanged.connect(self._upd_apply)
        self.table.cellDoubleClicked.connect(lambda *_: self._apply())
        self.hide_timeouts.toggled.connect(self._refill)
        T.theme_signals.changed.connect(self._refill)
        self.id_fixed.toggled.connect(self._fixed_toggled)
        self.id_from.valueChanged.connect(lambda v: self.id_fixed.isChecked() and self.id_to.setValue(v))
        for w in self.bauds + self.parities + [self.sb1, self.sb2]:
            w.toggled.connect(self._update_estimate)
        for w in (self.id_from, self.id_to, self.timeout, self.addr):
            w.valueChanged.connect(self._update_estimate)
        self.addr_mode.currentIndexChanged.connect(self._update_estimate)
        self.func.currentIndexChanged.connect(self._update_estimate)
        self._update_estimate()

    # -- parámetros ---------------------------------------------------------------------------
    def _fixed_toggled(self, fixed: bool) -> None:
        self.id_to.setEnabled(not fixed)
        if fixed:
            self.id_to.setValue(self.id_from.value())
        self._update_estimate()

    def _addresses(self) -> list[tuple[int, str]]:
        a, f, mode = self.addr.value(), self.func.currentData(), self.addr_mode.currentData()
        out = []
        if mode in ("literal", "both"):
            out.append((a, "literal"))
        off = a - self._bases.get(f, 0)
        if mode in ("offset", "both") and 0 <= off and (off, "literal") not in out:
            out.append((off, "offset"))
        return out

    def set_link(self, tcp: bool) -> None:
        """En TCP no hay velocidad ni paridad: solo se barren los Unit ID."""
        self._tcp = tcp
        for w in self.bauds + self.parities + [self.sb1, self.sb2, self.priority_btn]:
            w.setEnabled(not tcp)
        self.start_btn.setText(tr("Escanear Unit ID") if tcp else tr("Escanear todo"))
        self._update_estimate()

    def _params(self, priority: bool = False) -> ScanParams:
        id_from = self.id_from.value()
        id_to = id_from if self.id_fixed.isChecked() else self.id_to.value()
        conn = self._conn()
        return ScanParams(
            port=conn.serial.port,
            tcp=conn.tcp if self._tcp else None,
            bauds=[cb.property("baud") for cb in self.bauds if cb.isChecked()],
            parities=[cb.property("parity") for cb in self.parities if cb.isChecked()],
            stopbits=[n for n, cb in ((1, self.sb1), (2, self.sb2)) if cb.isChecked()],
            id_from=min(id_from, id_to), id_to=max(id_from, id_to),
            address=self.addr.value(), count=self.count.value(), function=self.func.currentData(),
            timeout_ms=self.timeout.value(), stop_on_first=self.stop_first.isChecked(),
            combos=list(PRIORITY_COMBOS) if priority else None, addresses=self._addresses())

    def _update_estimate(self, *_):
        p = self._params()
        addrs = p.address_list()
        n = len(p.combo_list()) * (p.id_to - p.id_from + 1) * len(addrs)
        secs = n * (p.timeout_ms + 25) / 1000
        self.estimate.setText(tr("{n} intentos · peor caso ≈ {secs_60:.0f} min {secs_602:.0f} s").format(n=n, secs_60=secs // 60, secs_602=secs % 60))
        self.addr_preview.setText(tr("En trama: ") + ", ".join(f"{a} ({addr_mode_text(lbl)})" for a, lbl in addrs)
                                  if addrs else tr("La dirección es menor que la base: no hay dirección desplazada"))
        self.start_btn.setEnabled(n > 0 and not self._running)

    def set_probe(self, function: int, address: int, count: int, bases: dict[int, int] | None = None,
                  mode: str = "literal") -> None:
        if bases:
            self._bases = dict(bases)
        self.func.setCurrentIndex(self.func.findData(function))
        self.addr.setValue(address)
        self.count.setValue(count)
        self.addr_mode.setCurrentIndex(self.addr_mode.findData(mode))

    def set_unit_range(self, unit: int | None) -> None:
        """Con Slave ID por defecto en el perfil: ID fijo. Sin él: rango 1–32."""
        if unit:
            self.id_fixed.setChecked(True)
            self.id_from.setValue(unit)
        else:
            self.id_fixed.setChecked(False)
            self.id_from.setValue(1)
            self.id_to.setValue(32)

    def set_line(self, baud: int | None, parity: str | None, stopbits: int | None) -> None:
        """Marca la velocidad/paridad/bits de parada sugeridos por el perfil (sin desmarcar otras)."""
        for cb in self.bauds:
            if cb.property("baud") == baud:
                cb.setChecked(True)
        for cb in self.parities:
            if cb.property("parity") == parity:
                cb.setChecked(True)
        if stopbits == 2:
            self.sb2.setChecked(True)

    # -- ejecución ----------------------------------------------------------------------------
    def _start(self, priority: bool = False) -> None:
        p = self._params(priority)
        if (p.tcp is None and not p.port) or (p.tcp is not None and not p.tcp.host):
            self.current.setText(tr("Indica la IP en el panel lateral.") if p.tcp else
                                 tr("Selecciona un puerto en el panel lateral."))
            T.set_tone(self.current, "error")
            return
        if not p.address_list():
            self.current.setText(tr("No hay ninguna dirección de prueba válida."))
            T.set_tone(self.current, "error")
            return
        self._rows.clear()
        self._refill()
        self.notes.clear()
        T.set_tone(self.current, None, bold=False)
        self.set_running(True)
        self.start_requested.emit(p)

    def set_running(self, running: bool) -> None:
        self._running = running
        self.start_btn.setEnabled(not running)
        self.priority_btn.setEnabled(not running)
        self.cancel_btn.setEnabled(running)
        self._upd_apply()
        if not running:
            self._update_estimate()

    def on_progress(self, done: int, total: int, text: str) -> None:
        self.progress.setMaximum(max(total, 1))
        self.progress.setValue(done)
        self.current.setText(tr("Probando {text}").format(text=text) if text else tr("Terminado"))
        self.progress_text.setText(f"{done} / {total}")

    def on_row(self, row: ScanRow) -> None:
        self._rows.append(row)
        if self._shown(row):
            self._append(row)
        self._upd_summary()

    def on_hit(self, hit: ScanHit) -> None:
        pass   # los aciertos ya llegan como filas (on_row)

    def _shown(self, row: ScanRow) -> bool:
        return not (self.hide_timeouts.isChecked() and row.status == "timeout")

    def _append(self, row: ScanRow) -> None:
        r = self.table.rowCount()
        self.table.insertRow(r)
        self._visible.append(row)
        addr = str(row.address) + (f" ({addr_mode_text(row.addr_label)})" if row.addr_label else "")
        tcp_row = row.baudrate == 0
        cells = ["TCP" if tcp_row else str(row.baudrate), "—" if tcp_row else f"8{row.parity}{row.stopbits}",
                 str(row.unit), addr,
                 STATUS_TEXT.get(row.status, row.status),
                 f"{row.latency_ms:.0f} ms" if row.latency_ms else "", row.text]
        for c, t in enumerate(cells):
            it = QTableWidgetItem(t)
            if c == 4:
                it.setForeground(QColor(T.tone_color(STATUS_TONE.get(row.status, "text"))))
            if c == 6:
                it.setToolTip(t)
            self.table.setItem(r, c, it)
        if row.status == "ok" and not self.table.selectedItems():
            self.table.selectRow(r)

    def _refill(self, *_) -> None:
        self.table.setRowCount(0)
        self._visible = []
        for row in self._rows:
            if self._shown(row):
                self._append(row)
        self._upd_summary()

    def _upd_summary(self) -> None:
        counts: dict[str, int] = {}
        for r in self._rows:
            counts[r.status] = counts.get(r.status, 0) + 1
        self.summary.setText(" · ".join(f"{STATUS_TEXT.get(k, k)}: {v}" for k, v in counts.items()))

    def _selected_row(self) -> ScanRow | None:
        rows = sorted({i.row() for i in self.table.selectedItems()})
        if not rows or rows[0] >= len(self._visible):
            return None
        return self._visible[rows[0]]

    def _upd_apply(self) -> None:
        row = self._selected_row()
        self.apply_btn.setEnabled(not self._running and row is not None
                                  and row.status in ("ok", "exception", "wrong_slave"))

    def on_note(self, text: str) -> None:
        self.notes.appendPlainText("• " + text)

    def on_done(self, res: dict) -> None:
        self.set_running(False)
        if not res.get("error"):
            self.progress.setValue(self.progress.maximum())
        if res.get("error"):
            self.current.setText(tr("Error: {res_error}").format(res_error=res['error']))
            T.set_tone(self.current, "error")
        elif res["cancelled"]:
            self.current.setText(tr("Cancelado tras {res_probes} intentos.").format(res_probes=res['probes']))
            T.set_tone(self.current, "warn")
        elif res["hits"]:
            oks = [h for h in res["hits"] if h.response == "OK"] or res["hits"]
            h = oks[0]
            where = tr(", dirección {address} ({addr_label})").format(address=h.address, addr_label=addr_mode_text(h.addr_label)) if h.addr_label else ""
            line = "TCP" if h.baudrate == 0 else f"{h.baudrate} 8{h.parity}{h.stopbits}"
            self.current.setText(tr("✔ Responde: {line}, Slave ID {unit}{where}  ({get:.1f} s)").format(line=line, unit=h.unit, where=where, get=res.get('elapsed', 0)))
            T.set_tone(self.current, "ok", bold=True)
        else:
            self.current.setText(tr("No respondió ningún equipo."))
            T.set_tone(self.current, "error")
            if any(r.status in ("crc", "noise") for r in self._rows):
                self.on_note(tr("Hubo tramas ilegibles: el equipo transmite pero con otros parámetros (paridad, bits de parada) o hay otro maestro en el bus. Prueba el modo solo escucha (pestaña Tramas)."))
            self.on_note(tr("Sin respuestas válidas: revisa cableado A/B (prueba a intercambiarlos), alimentación del adaptador, que el puerto del equipo esté en modo Modbus RTU esclavo y amplía el rango de ID/velocidades."))
        self._upd_apply()

    def _apply(self) -> None:
        row = self._selected_row()
        if row and not self._running and row.status in ("ok", "exception", "wrong_slave"):
            self.apply_requested.emit(row)


class AddressExplorerPage(QWidget):
    """Barre un rango de direcciones para descubrir cuáles existen en un equipo desconocido."""

    start_requested = Signal(object)   # ExploreParams
    cancel_requested = Signal()
    add_requested = Signal(object)     # list[RegisterDef]

    def __init__(self, unit_provider, parent=None):
        super().__init__(parent)
        self._unit = unit_provider
        self._rows: list[ExploreRow] = []
        self._visible: list[ExploreRow] = []
        self._running = False
        self._connected = False
        self._function = 3

        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 8, 0, 0)
        lay.setSpacing(12)
        cfg = QFrame(); cfg.setObjectName("Panel"); cfg.setFixedWidth(330)
        cl = QVBoxLayout(cfg); cl.setContentsMargins(16, 14, 16, 14); cl.setSpacing(8)
        cl.addWidget(section_title(tr("Rango a explorar")))
        cl.addWidget(label(tr("Útil cuando no tienes el mapa de registros: muestra qué direcciones responden. Usa la conexión actual."), "Muted", wrap=True))
        g = QGridLayout(); g.setVerticalSpacing(8)
        self.slave = QSpinBox(); self.slave.setRange(0, 247); self.slave.setSpecialValueText(tr("Conexión"))
        self.func = QComboBox()
        for f, t in P.READ_FUNCTION_LABELS.items():
            self.func.addItem(t, f)
        self.func.setCurrentIndex(2)
        self.start = QSpinBox(); self.start.setRange(0, 65535)
        self.end = QSpinBox(); self.end.setRange(0, 65535); self.end.setValue(99)
        self.block = QSpinBox(); self.block.setRange(1, 125); self.block.setValue(1)
        self.block.setToolTip(tr("Registros por consulta. 1 = dirección a dirección (más lento, pero funciona con equipos que exigen leer objetos exactos)."))
        rows = [("Slave", self.slave), (tr("Función"), self.func), (tr("Desde"), self.start),
                (tr("Hasta"), self.end), (tr("Por consulta"), self.block)]
        for i, (t, w) in enumerate(rows):
            g.addWidget(label(t, "Muted"), i, 0)
            g.addWidget(w, i, 1)
        cl.addLayout(g)
        self.only_ok = QCheckBox(tr("Mostrar solo las que responden")); self.only_ok.setChecked(True)
        cl.addWidget(self.only_ok)
        self.estimate = label("", "Faint", wrap=True)
        cl.addWidget(self.estimate)
        cl.addStretch(1)
        self.start_btn = button(tr("Explorar"), "primary"); self.start_btn.setMinimumHeight(36)
        self.cancel_btn = button(tr("Cancelar"), "danger"); self.cancel_btn.setEnabled(False)
        br = QHBoxLayout(); br.addWidget(self.start_btn, 1); br.addWidget(self.cancel_btn)
        cl.addLayout(br)
        lay.addWidget(cfg)

        right = QVBoxLayout()
        self.status = label(tr("Conecta primero y elige un rango."), "Muted")
        right.addWidget(self.status)
        self.progress = QProgressBar(); self.progress.setFixedHeight(10)
        right.addWidget(self.progress)
        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels([tr("Dirección"), tr("Ref."), tr("Estado"), tr("Valor(es)"), "Hex"])
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setShowGrid(False)
        self.table.setFont(T.mono_font(9))
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setStretchLastSection(True)
        right.addWidget(self.table, 1)
        ar = QHBoxLayout()
        self.summary = label("", "Faint")
        ar.addWidget(self.summary, 1)
        self.add_btn = button(tr("Añadir seleccionadas al perfil"))
        self.add_btn.setEnabled(False)
        ar.addWidget(self.add_btn)
        right.addLayout(ar)
        lay.addLayout(right, 1)

        self.start_btn.clicked.connect(self._start)
        self.cancel_btn.clicked.connect(self.cancel_requested)
        self.add_btn.clicked.connect(self._add)
        self.only_ok.toggled.connect(self._refill)
        T.theme_signals.changed.connect(self._refill)
        self.table.itemSelectionChanged.connect(self._upd_buttons)
        for w in (self.start, self.end, self.block):
            w.valueChanged.connect(self._upd_estimate)
        self.func.currentIndexChanged.connect(self._func_changed)
        self._func_changed()
        self.set_connected(False)

    def _func_changed(self, *_) -> None:
        bits = self.func.currentData() in (1, 2)
        self.block.setMaximum(2000 if bits else 125)
        self._upd_estimate()

    def _upd_estimate(self, *_) -> None:
        n = max(0, self.end.value() - self.start.value()) // self.block.value() + 1
        self.estimate.setText(tr("{n} consultas").format(n=n))

    def set_connected(self, connected: bool) -> None:
        self._connected = connected
        self._upd_buttons()

    def _upd_buttons(self) -> None:
        self.start_btn.setEnabled(self._connected and not self._running)
        self.cancel_btn.setEnabled(self._running)
        ok_sel = any(self._visible[i.row()].status == "ok" for i in self.table.selectedItems()
                     if i.row() < len(getattr(self, "_visible", [])))
        self.add_btn.setEnabled(ok_sel and not self._running)

    def _start(self) -> None:
        start, end = sorted((self.start.value(), self.end.value()))
        if end - start > 20000:
            self.status.setText(tr("Rango demasiado grande (máx. 20 000 direcciones por exploración)."))
            T.set_tone(self.status, "error")
            return
        self._rows.clear()
        self._function = self.func.currentData()
        self._refill()
        self._running = True
        self._upd_buttons()
        self.status.setText(tr("Explorando…"))
        T.set_tone(self.status, None, bold=False)
        self.start_requested.emit(ExploreParams(self.slave.value() or self._unit(), self._function,
                                                start, end, self.block.value()))

    def on_progress(self, done: int, total: int) -> None:
        self.progress.setMaximum(max(total, 1))
        self.progress.setValue(done)

    def on_row(self, row: ExploreRow) -> None:
        self._rows.append(row)
        if row.status == "ok" or not self.only_ok.isChecked():
            self._append(row)
        self._upd_summary()

    def _row_items(self, row: ExploreRow) -> list[list[str]]:
        f = self._function
        if row.status != "ok":
            return [[str(row.address) + (f"–{row.address + row.count - 1}" if row.count > 1 else ""),
                     modbus_reference(f, row.address), row.text, "", ""]]
        out = []
        for i, v in enumerate(row.values or []):
            a = row.address + i
            hx = "" if f in (1, 2) else f"0x{v:04X}"
            out.append([str(a), modbus_reference(f, a), "OK", str(v), hx])
        return out

    def _append(self, row: ExploreRow) -> None:
        colors = {"ok": T.OK, "exception": T.WARN, "timeout": T.ERROR, "error": T.ERROR}   # tema activo
        for cells in self._row_items(row):
            r = self.table.rowCount()
            self.table.insertRow(r)
            self._visible.append(row)
            for c, t in enumerate(cells):
                it = QTableWidgetItem(t)
                if c == 2:
                    it.setForeground(QColor(colors[row.status]))
                it.setData(Qt.UserRole, int(cells[0].split("–")[0]))
                self.table.setItem(r, c, it)

    def _refill(self, *_) -> None:
        self.table.setRowCount(0)
        self._visible: list[ExploreRow] = []
        for row in self._rows:
            if row.status == "ok" or not self.only_ok.isChecked():
                self._append(row)
        self._upd_summary()

    def _upd_summary(self) -> None:
        ok = sum(len(r.values or []) for r in self._rows if r.status == "ok")
        exc = sum(1 for r in self._rows if r.status == "exception")
        self.summary.setText(tr("{ok} direcciones responden · {exc} consultas con excepción").format(ok=ok, exc=exc))

    def on_done(self, res: dict) -> None:
        self._running = False
        self._upd_buttons()
        if res.get("error"):
            self.status.setText(res["error"])
            T.set_tone(self.status, "error")
        elif res.get("cancelled"):
            self.status.setText(tr("Exploración cancelada."))
            T.set_tone(self.status, "warn")
        else:
            self.status.setText(tr("Exploración terminada. Selecciona filas OK y añádelas al perfil."))
            T.set_tone(self.status, "ok")
            if res.get("ok") == 0 and res.get("exceptions") and self.block.value() > 1:
                self.status.setText(tr("Ninguna consulta en bloque fue aceptada: prueba con 1 registro por consulta (algunos equipos exigen leer objetos exactos)."))
                T.set_tone(self.status, "warn")

    def _add(self) -> None:
        f = self._function
        slave = self.slave.value() or None
        addrs = sorted({self.table.item(i.row(), 0).data(Qt.UserRole) for i in self.table.selectedItems()
                        if self._visible[i.row()].status == "ok"})
        regs = [RegisterDef(f"{'Bit' if f in (1, 2) else 'Reg'} {a}", a, "Bit" if f in (1, 2) else "U16",
                            function=f, slave=slave) for a in addrs]
        if regs:
            self.add_requested.emit(regs)
            self.status.setText(tr("{len} registro(s) añadidos al perfil (pestaña Registros).").format(len=len(regs)))
            T.set_tone(self.status, "accent")


class ScannerView(QWidget):
    def __init__(self, conn_provider, unit_provider, parent=None):
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.tabs = QTabWidget()
        self.port_scan = PortScanPage(conn_provider)
        self.explorer = AddressExplorerPage(unit_provider)
        self.tabs.addTab(self.port_scan, tr("Puerto y Slave ID"))
        self.tabs.addTab(self.explorer, tr("Direcciones"))
        lay.addWidget(self.tabs)
