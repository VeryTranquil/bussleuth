"""Modo DF1: analizador pasivo DF1/PCCC (capturas de red o escucha serie), con panel lateral propio."""

from __future__ import annotations

import time
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import (QAbstractTableModel, QLocale, QModelIndex, QSettings, QSortFilterProxyModel,
                            QStandardPaths, Qt, QThread, QTimer, Signal)
from PySide6.QtGui import QColor, QKeySequence
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QCheckBox, QComboBox, QFileDialog,
                               QFormLayout, QFrame, QGridLayout, QHBoxLayout, QLineEdit, QMessageBox,
                               QPlainTextEdit, QPushButton, QScrollArea, QSplitter, QStackedWidget,
                               QTableView, QTabWidget, QVBoxLayout, QWidget)

from ..core.csvlog import export_rows_csv
from ..core.errors import TransportError
from ..df1 import demo
from ..df1.analyzer import Df1Analyzer, Df1Event
from ..df1.capture import CaptureError
from ..transport.serial_transport import PARITY_NAMES, SerialConfig, SerialTransport, list_serial_ports
from . import theme as T
from .df1_watch import Df1WatchPanel
from .shortcuts import add_shortcut
from .widgets import HintCard, StatTile, StatusLed, button, label, section_title
from ..i18n import tr

HEADERS = [tr("Hora"), tr("Origen"), tr("Medio"), tr("Tipo"), tr("Nodos"), "TNS", tr("Comando"), tr("Dirección"), tr("Datos"),
           tr("Estado"), tr("Resp."), tr("Comprobación"), tr("Nota")]
KIND_TONE = {"cmd": "info", "reply": "accent", "ack": "faint", "enq": "warn", "nak": "error",
             "poll": "muted", "eot": "faint", "garbage": "error", "incomplete": "error", "gap": "warn",
             "info": "muted"}


def _fmt_ts(ts: float) -> str:
    try:
        return datetime.fromtimestamp(ts).strftime("%H:%M:%S.%f")[:-3]
    except (OSError, OverflowError, ValueError):
        return f"{ts:.3f}"


class Df1Model(QAbstractTableModel):
    def __init__(self):
        super().__init__()
        self.rows: list[Df1Event] = []
        self._mono = T.mono_font(9)

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()):
        return len(HEADERS)

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if orientation == Qt.Horizontal and role == Qt.DisplayRole:
            return HEADERS[section]
        return None

    @staticmethod
    def cell(e: Df1Event, col: int) -> str:
        if col == 0:
            return _fmt_ts(e.ts)
        if col == 1:
            return e.source
        if col == 2:
            return e.transport
        if col == 3:
            return e.kind_text
        if col == 4:
            if e.src_node is None and e.dst_node is None:
                return ""
            return f"{'' if e.src_node is None else e.src_node} → {'' if e.dst_node is None else e.dst_node}"
        if col == 5:
            return "" if e.tns is None else f"{e.tns:04X}"
        if col == 6:
            return e.command
        if col == 7:
            return e.address
        if col == 8:
            return e.values
        if col == 9:
            return e.status
        if col == 10:
            return "" if e.latency_ms is None else f"{e.latency_ms:.0f} ms"
        if col == 11:
            return e.check
        return e.note

    def data(self, index, role=Qt.DisplayRole):
        e = self.rows[index.row()]
        col = index.column()
        if role == Qt.DisplayRole:
            return self.cell(e, col)
        if role == Qt.ForegroundRole:
            if col == 3:
                return QColor(T.tone_color("error" if e.is_error else KIND_TONE.get(e.kind, "text")))
            if col in (9, 12) and e.is_error:
                return QColor(T.ERROR)
            if col == 11 and e.check_ok is not None:
                return QColor(T.OK if e.check_ok else T.ERROR)
            if col == 0:
                return QColor(T.MUTED)
        if role == Qt.FontRole and col in (0, 5):
            return self._mono
        if role == Qt.ToolTipRole and col in (8, 9, 12):
            return self.cell(e, col) or None
        return None

    def set_rows(self, rows: list[Df1Event]) -> None:
        self.beginResetModel()
        self.rows = list(rows)
        self.endResetModel()

    def append(self, rows: list[Df1Event]) -> None:
        if not rows:
            return
        start = len(self.rows)
        self.beginInsertRows(QModelIndex(), start, start + len(rows) - 1)
        self.rows.extend(rows)
        self.endInsertRows()


class Df1Filter(QSortFilterProxyModel):
    def __init__(self):
        super().__init__()
        self.errors_only = False
        self.hide_ack = True
        self.text = ""

    def update(self, **kw):
        if hasattr(self, "beginFilterChange"):      # Qt ≥ 6.10
            self.beginFilterChange()
            for k, v in kw.items():
                setattr(self, k, v)
            self.endFilterChange(QSortFilterProxyModel.Direction.Rows)
            return
        for k, v in kw.items():
            setattr(self, k, v)
        self.invalidateFilter()

    def filterAcceptsRow(self, row, parent):
        e: Df1Event = self.sourceModel().rows[row]
        if self.hide_ack and e.kind == "ack":
            return False
        if self.errors_only and not e.is_error:
            return False
        if self.text:
            t = self.text.lower()
            hay = " ".join(Df1Model.cell(e, c) for c in range(len(HEADERS))).lower()
            if t not in hay and t.replace(" ", "") not in e.raw.hex():
                return False
        return True


class SerialCapture(QThread):
    """Escucha pasiva de un puerto serie: nunca transmite."""
    chunk = Signal(bytes, float)
    silence = Signal()
    failed = Signal(str)

    def __init__(self, config: SerialConfig, gap: float, parent=None):
        super().__init__(parent)
        self.config = config
        self.gap = gap
        self._stop = False

    def stop(self) -> None:
        self._stop = True
        self.wait(2000)

    def run(self) -> None:
        link = SerialTransport(self.config)
        link.listen_only = True
        try:
            link.open()
        except TransportError as e:
            self.failed.emit(str(e))
            return
        pending = False
        last = 0.0
        try:
            while not self._stop:
                data = link.read_available(min(self.gap, 0.05))
                now = time.time()
                if data:
                    self.chunk.emit(data, now)
                    pending, last = True, now
                elif pending and now - last > self.gap:
                    self.silence.emit()
                    pending = False
        except TransportError as e:
            self.failed.emit(str(e))
        finally:
            link.close()


class Df1Sidebar(QFrame):
    """Panel lateral del modo DF1: origen de los datos (captura o puerto serie) y opciones."""

    open_requested = Signal()
    listen_toggled = Signal(bool)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("Sidebar")
        self.setFixedWidth(290)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 16, 16, 16)
        lay.setSpacing(10)

        st = QHBoxLayout()
        self.led = StatusLed(T.FAINT, 10)
        self.state = label(tr("Sin datos"))
        self.state.setStyleSheet("font-weight: 600;")
        st.addWidget(self.led); st.addWidget(self.state, 1)
        lay.addLayout(st)
        self.detail = label(tr("Abre una captura o escucha un puerto serie."), "Muted", wrap=True)
        self.detail.setStyleSheet("font-size: 9pt;")
        lay.addWidget(self.detail)

        lay.addSpacing(4)
        lay.addWidget(section_title(tr("Captura de red")))
        lay.addWidget(label(tr("Archivo .pcap / .pcapng de Wireshark con el tráfico entre el PC/SCADA y la pasarela."), "Muted", wrap=True))
        self.open_btn = button(tr("Abrir captura…"), "primary", tooltip="Ctrl+O")
        self.open_btn.setMinimumHeight(36)
        lay.addWidget(self.open_btn)
        self.file_label = label("", "Faint", wrap=True)
        self.file_label.setStyleSheet("font-size: 8pt;")
        lay.addWidget(self.file_label)

        lay.addSpacing(4)
        lay.addWidget(section_title(tr("Puerto serie · solo escucha")))
        form = QFormLayout()
        form.setHorizontalSpacing(10); form.setVerticalSpacing(8)
        port_row = QHBoxLayout()
        self.port = QComboBox(); self.port.setEditable(True); self.port.setInsertPolicy(QComboBox.NoInsert)
        self.refresh_btn = QPushButton("⟳"); self.refresh_btn.setFixedWidth(34)
        self.refresh_btn.setToolTip(tr("Actualizar lista de puertos"))
        port_row.addWidget(self.port, 1); port_row.addWidget(self.refresh_btn)
        form.addRow(tr("Puerto"), port_row)
        self.baud = QComboBox(); self.baud.setEditable(True)
        for b in (19200, 9600, 38400, 4800, 2400, 1200, 57600, 115200):
            self.baud.addItem(str(b), b)
        form.addRow(tr("Velocidad"), self.baud)
        self.parity = QComboBox()
        for k, v in PARITY_NAMES.items():
            self.parity.addItem(v, k)
        form.addRow(tr("Paridad"), self.parity)
        self.stopbits = QComboBox(); self.stopbits.addItem("1", 1); self.stopbits.addItem("2", 2)
        form.addRow(tr("Bits de parada"), self.stopbits)
        lay.addLayout(form)
        self.listen_btn = button(tr("●  Escuchar"))
        self.listen_btn.setCheckable(True)
        self.listen_btn.setToolTip(tr("Escucha pasiva: captura lo que circula sin enviar nada"))
        lay.addWidget(self.listen_btn)

        lay.addSpacing(4)
        lay.addWidget(section_title(tr("Opciones")))
        form2 = QFormLayout(); form2.setHorizontalSpacing(10)
        self.check = QComboBox()
        self.check.addItem(tr("Automática"), "auto")
        self.check.addItem("BCC", "bcc")
        self.check.addItem("CRC-16", "crc")
        self.check.setToolTip(tr("Normalmente «Automática»: se detecta si el canal usa BCC o CRC"))
        form2.addRow(tr("Comprobación"), self.check)
        lay.addLayout(form2)
        lay.addStretch(1)

        note = QFrame(); note.setObjectName("WriteBox")
        nl = QVBoxLayout(note); nl.setContentsMargins(12, 10, 12, 10)
        nl.addWidget(label(tr("Modo pasivo")))
        sub = label(tr("El analizador nunca transmite: ni a la red ni al puerto serie."), "Muted", wrap=True)
        sub.setStyleSheet("font-size: 8pt;")
        nl.addWidget(sub)
        lay.addWidget(note)

        self.open_btn.clicked.connect(self.open_requested)
        self.listen_btn.toggled.connect(self.listen_toggled)
        self.refresh_btn.clicked.connect(self.refresh_ports)
        self.refresh_ports()
        self._load()

    def refresh_ports(self) -> None:
        cur = self.port.currentText()
        self.port.clear()
        for dev, desc in list_serial_ports():
            self.port.addItem(dev, dev)
            self.port.setItemData(self.port.count() - 1, desc, Qt.ToolTipRole)
        if cur:
            i = self.port.findData(cur)
            self.port.setCurrentIndex(i) if i >= 0 else self.port.setEditText(cur)

    def serial_config(self) -> SerialConfig:
        try:
            baud = int(self.baud.currentText())
        except ValueError:
            baud = 19200
        return SerialConfig(self.port.currentText().strip(), baud, self.parity.currentData(),
                            self.stopbits.currentData())

    def _load(self) -> None:
        s = QSettings()
        port = s.value("df1/port", "", str)
        if port:
            i = self.port.findData(port)
            self.port.setCurrentIndex(i) if i >= 0 else self.port.setEditText(port)
        baud = int(s.value("df1/baud", 19200))
        i = self.baud.findData(baud)
        self.baud.setCurrentIndex(i) if i >= 0 else self.baud.setEditText(str(baud))
        self.parity.setCurrentIndex(max(0, self.parity.findData(s.value("df1/parity", "N", str))))
        self.stopbits.setCurrentIndex(max(0, self.stopbits.findData(int(s.value("df1/stopbits", 1)))))
        self.check.setCurrentIndex(max(0, self.check.findData(s.value("df1/check", "auto", str))))

    def save(self) -> None:
        c = self.serial_config()
        s = QSettings()
        s.setValue("df1/port", c.port); s.setValue("df1/baud", c.baudrate)
        s.setValue("df1/parity", c.parity); s.setValue("df1/stopbits", c.stopbits)
        s.setValue("df1/check", self.check.currentData())

    def set_status(self, state: str, detail: str, tone: str, blink: bool = False) -> None:
        self.state.setText(state)
        self.detail.setText(detail)
        self.led.set_color(T.tone_color(tone) if tone != "faint" else T.FAINT, blink)

    def set_listening(self, on: bool) -> None:
        self.listen_btn.blockSignals(True)
        self.listen_btn.setChecked(on)
        self.listen_btn.blockSignals(False)
        self.listen_btn.setText(tr("■  Detener escucha") if on else tr("●  Escuchar"))
        for w in (self.port, self.refresh_btn, self.baud, self.parity, self.stopbits, self.check, self.open_btn):
            w.setEnabled(not on)


class Df1Workspace(QWidget):
    """Modo DF1 completo: panel lateral + resultados (o pantalla de inicio sin datos)."""

    message = Signal(str, str)      # nivel, texto (aviso de la ventana principal)
    status = Signal(str)            # texto para la barra de estado

    def __init__(self, parent=None):
        super().__init__(parent)
        self.analyzer = Df1Analyzer()
        self._capture: SerialCapture | None = None
        self._shown = 0
        self._source = ""

        outer = QHBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(14)
        self.sidebar = Df1Sidebar()
        outer.addWidget(self.sidebar)

        content = QWidget()
        lay = QVBoxLayout(content)
        lay.setContentsMargins(0, 0, 0, 0)
        self.pages = QStackedWidget()
        lay.addWidget(self.pages)
        outer.addWidget(content, 1)

        # --- pantalla de inicio (sin datos)
        empty = QWidget()
        el = QVBoxLayout(empty)
        el.addStretch(2)
        card = QFrame(); card.setObjectName("Panel"); card.setFixedWidth(660)
        cl = QVBoxLayout(card)
        cl.setContentsMargins(28, 24, 28, 24)
        cl.setSpacing(10)
        cl.addWidget(label(tr("Analizador DF1 · Allen-Bradley · Beta"), "H1"))
        cl.addWidget(label(tr("Interpreta el tráfico DF1 entre un SCADA/RSLinx y un PLC Allen-Bradley (SLC 500, MicroLogix, PLC-5): comandos, respuestas, direcciones como N7:0, valores, tiempos de respuesta y errores. Nunca transmite nada."), "Muted", wrap=True))
        cl.addSpacing(8)
        for title, text in (
                (tr("1 · Con una pasarela Ethernet"),
                 tr("Captura con Wireshark el tráfico hacia la pasarela (filtro «host IP_DE_LA_PASARELA»), guárdalo como .pcapng y ábrelo con «Abrir captura…».")),
                (tr("2 · Por puerto serie"),
                 tr("Elige el puerto y sus parámetros en el panel lateral y pulsa «Escuchar». En RS-232, para ver los dos sentidos hace falta un cable en Y.")),
                (tr("3 · Elige qué variables mirar"),
                 tr("En la pestaña «Variables» añade las direcciones que te interesan (N7:0, F8:1, T4:0.ACC…) o elígelas de las detectadas en el tráfico, y verás su valor actual."))):
            t = label(title)
            T.set_tone(t, "accent", bold=True)
            cl.addWidget(t)
            cl.addWidget(label(text, wrap=True))
        cl.addSpacing(10)
        br = QHBoxLayout()
        self.empty_open = button(tr("Abrir captura…"), "primary"); self.empty_open.setMinimumHeight(38)
        self.empty_demo = button(tr("Ver un ejemplo"), tooltip=tr("Abre una captura de demostración incluida"))
        self.empty_demo.setMinimumHeight(38)
        br.addWidget(self.empty_open); br.addWidget(self.empty_demo); br.addStretch(1)
        cl.addLayout(br)
        row = QHBoxLayout(); row.addStretch(1); row.addWidget(card); row.addStretch(1)
        el.addLayout(row)
        el.addStretch(3)
        self.pages.addWidget(empty)

        # --- resultados: «Variables» (lo que el usuario quiere mirar) y «Tramas» (análisis detallado)
        results = QWidget()
        rl = QVBoxLayout(results)
        rl.setContentsMargins(0, 0, 0, 0)
        self.info = label("", "Muted", wrap=True)
        info_row = QHBoxLayout()
        info_row.addWidget(self.info, 1)
        rl.addLayout(info_row)
        self.result_tabs = QTabWidget()
        self.result_tabs.setDocumentMode(True)
        self.watch = Df1WatchPanel()
        self.result_tabs.addTab(self.watch, "Variables")
        frames_tab = QWidget()
        rl_f = QVBoxLayout(frames_tab)
        rl_f.setContentsMargins(0, 8, 0, 0)
        self.result_tabs.addTab(frames_tab, tr("Tramas"))
        rl.addWidget(self.result_tabs, 1)
        bar = QHBoxLayout()
        self.search = QLineEdit(); self.search.setPlaceholderText(tr("Buscar: N7:0, TNS, hex, texto…"))
        self.search.setClearButtonEnabled(True)
        self.err = QCheckBox(tr("Solo errores"))
        self.hide_ack = QCheckBox(tr("Ocultar ACK")); self.hide_ack.setChecked(True)
        self.clear_btn = button(tr("Cerrar análisis"), tooltip=tr("Vuelve a la pantalla de inicio (las variables vigiladas se conservan)"))
        self.export_btn = button(tr("Exportar CSV…"))
        bar.addWidget(self.search, 1)
        for w in (self.err, self.hide_ack, self.export_btn):
            bar.addWidget(w)
        rl_f.addLayout(bar)
        info_row.addWidget(self.clear_btn)

        vsplit = QSplitter(Qt.Vertical)
        self.model = Df1Model()
        self.proxy = Df1Filter(); self.proxy.setSourceModel(self.model)
        self.view = QTableView()
        self.view.setModel(self.proxy)
        self.view.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.view.setSelectionMode(QAbstractItemView.SingleSelection)
        self.view.verticalHeader().setVisible(False)
        self.view.verticalHeader().setDefaultSectionSize(24)
        self.view.setShowGrid(False)
        self.view.setAlternatingRowColors(True)
        self.view.setWordWrap(False)
        for c, w in enumerate((104, 250, 92, 92, 60, 52, 170, 84, 250, 130, 64, 110)):
            self.view.setColumnWidth(c, w)
        self.view.horizontalHeader().setStretchLastSection(True)
        vsplit.addWidget(self.view)

        bottom = QSplitter(Qt.Horizontal)
        self.details = QPlainTextEdit(); self.details.setReadOnly(True)
        self.details.setLineWrapMode(QPlainTextEdit.NoWrap)
        self.details.setMinimumWidth(440)
        self.details.setFont(T.mono_font(9))
        self.details.setPlaceholderText(tr("Selecciona una fila para ver la trama en hexadecimal y sus campos."))
        bottom.addWidget(self.details)
        side = QWidget()
        sl = QVBoxLayout(side); sl.setContentsMargins(0, 0, 0, 0)
        grid = QGridLayout(); grid.setSpacing(8)
        self.t_cmd = StatTile(tr("Comandos"), "info")
        self.t_resp = StatTile(tr("Respuestas"), "ok")
        self.t_lat = StatTile(tr("Resp. media"))
        self.t_noresp = StatTile(tr("Sin respuesta"), "error")
        self.t_check = StatTile(tr("BCC/CRC malos"), "error")
        self.t_nak = StatTile(tr("NAK / ENQ"), "warn")
        self.t_sts = StatTile(tr("Errores STS"), "warn")
        self.t_mode = StatTile(tr("Enlace"))
        for i, t in enumerate((self.t_cmd, self.t_resp, self.t_lat, self.t_noresp, self.t_check,
                               self.t_nak, self.t_sts, self.t_mode)):
            grid.addWidget(t, i // 4, i % 4)
        sl.addLayout(grid)
        sl.addWidget(section_title(tr("Causa probable")))
        scroll = QScrollArea(); scroll.setWidgetResizable(True)
        hint_host = QWidget(); hint_host.setProperty("transparent", "true")
        self.hints_box = QVBoxLayout(hint_host); self.hints_box.setContentsMargins(0, 0, 4, 0)
        self.hints_box.addStretch(1)
        scroll.setWidget(hint_host)
        sl.addWidget(scroll, 1)
        bottom.addWidget(side)
        bottom.setStretchFactor(0, 1)
        bottom.setStretchFactor(1, 1)
        vsplit.addWidget(bottom)
        vsplit.setStretchFactor(0, 3)
        vsplit.setStretchFactor(1, 2)
        rl_f.addWidget(vsplit, 1)
        self.pages.addWidget(results)

        # --- señales
        self.sidebar.open_requested.connect(self._open)
        self.sidebar.listen_toggled.connect(self._toggle_listen)
        self.empty_open.clicked.connect(self._open)
        self.empty_demo.clicked.connect(self._open_demo)
        self.clear_btn.clicked.connect(self.clear)
        self.export_btn.clicked.connect(self._export)
        self.err.toggled.connect(lambda v: self.proxy.update(errors_only=v))
        self.hide_ack.toggled.connect(lambda v: self.proxy.update(hide_ack=v))
        self._search_timer = QTimer(self); self._search_timer.setSingleShot(True)
        self._search_timer.timeout.connect(lambda: self.proxy.update(text=self.search.text().strip()))
        self.search.textChanged.connect(lambda: self._search_timer.start(250))
        self.view.selectionModel().currentRowChanged.connect(self._show_details)
        self._live_timer = QTimer(self)
        self._live_timer.timeout.connect(self._refresh_live)
        T.theme_signals.changed.connect(lambda _n: self._refresh_summary())
        add_shortcut(self.view, QKeySequence.Copy, self._copy_row, Qt.WidgetShortcut)
        self._refresh_summary()
        self._update_status()

    # -- estado ----------------------------------------------------------------------------
    @property
    def is_listening(self) -> bool:
        return self._capture is not None

    def _has_data(self) -> bool:
        return bool(self.analyzer.events) or self.is_listening

    def _update_status(self) -> None:
        self.pages.setCurrentIndex(1 if self._has_data() else 0)
        n = len(self.analyzer.events)
        if self.is_listening:
            self.sidebar.set_status(tr("Escuchando"), tr("{source} · {n} eventos · no se transmite nada").format(source=self._source, n=n),
                                    "warn", True)
            self.status.emit(tr("DF1 · escuchando {source} · {n} eventos").format(source=self._source, n=n))
        elif self.analyzer.events:
            self.sidebar.set_status(tr("Análisis cargado"), tr("{source} · {n} eventos").format(source=self._source, n=n), "ok")
            self.status.emit(tr("DF1 · {source} · {n} eventos").format(source=self._source, n=n))
        else:
            self.sidebar.set_status(tr("Sin datos"), tr("Abre una captura o escucha un puerto serie."), "faint")
            self.status.emit(tr("DF1 · sin datos"))

    # -- fuentes ---------------------------------------------------------------------------
    def open_file(self, path: str) -> bool:
        self._stop_listen()
        analyzer = Df1Analyzer(self.sidebar.check.currentData())
        try:
            info = analyzer.load_capture(path)
        except (CaptureError, OSError) as e:
            QMessageBox.critical(self, tr("No se pudo abrir la captura"), f"{path}\n\n{e}")
            return False
        self.sidebar.save()
        self.analyzer = analyzer
        self.model.set_rows(analyzer.events)
        self._shown = len(analyzer.events)
        s = analyzer.summary()
        self._source = Path(path).name
        self.sidebar.file_label.setText(str(path))
        parts = [tr("{source}: {info_packets} paquetes, {info_analyzed} de {info_connections} conexiones analizadas, {s_events} eventos").format(source=self._source, info_packets=info['packets'], info_analyzed=info['analyzed'], info_connections=info['connections'], s_events=s['events'])]
        if info["gaps"]:
            parts.append(tr("{n} huecos").format(n=info['gaps']))
        if analyzer.ignored_streams:
            parts.append("ignoradas: " + "; ".join(analyzer.ignored_streams[:3]))
        self.info.setText(" · ".join(parts))
        self._refresh_summary()
        self.watch.set_observations(analyzer.observations, live=False)
        self.result_tabs.setCurrentWidget(self.watch)
        self._update_status()
        if not s["events"]:
            self.message.emit("warn", tr("La captura no contiene tráfico DF1 ni PCCC. Mira «Causa probable»."))
            self.pages.setCurrentIndex(1)
        else:
            self.view.selectRow(0)
        return True

    def _open(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, tr("Abrir captura de Wireshark"), "",
                                              tr("Capturas (*.pcap *.pcapng *.cap);;Todos los archivos (*)"))
        if path:
            self.open_file(path)

    def _open_demo(self) -> None:
        tmp = Path(QStandardPaths.writableLocation(QStandardPaths.TempLocation) or ".") / "bussleuth"
        tmp.mkdir(parents=True, exist_ok=True)
        path = tmp / "demo_df1_gateway.pcap"
        demo.write_df1_tcp_capture(path)
        self.open_file(str(path))

    def _toggle_listen(self, on: bool) -> None:
        if on:
            cfg = self.sidebar.serial_config()
            if not cfg.port:
                self.sidebar.set_listening(False)
                self.message.emit("warn", tr("Elige el puerto serie en el panel lateral."))
                return
            self.sidebar.save()
            self.analyzer = Df1Analyzer(self.sidebar.check.currentData())
            self.model.set_rows([])
            self._shown = 0
            self.details.clear()
            gap = max(3.5 * 11 / cfg.baudrate, 0.01) * 4     # margen por la latencia USB
            self._capture = SerialCapture(cfg, gap, self)
            self._capture.chunk.connect(self._on_chunk)
            self._capture.silence.connect(lambda: self.analyzer.flush_df1())
            self._capture.failed.connect(self._on_capture_failed)
            self._capture.start()
            self._source = f"{cfg.port} {cfg.short()}"
            self.sidebar.file_label.setText("")
            self.watch.set_observations(self.analyzer.observations, live=True)
            self.result_tabs.setCurrentWidget(self.watch)
            self._seen_n = 0
            self.info.setText(tr("Escuchando {source} sin transmitir nada…").format(source=self._source))
            self.sidebar.set_listening(True)
            self._live_timer.start(500)
            self._refresh_summary()
            self._update_status()
        else:
            self._stop_listen()

    def _stop_listen(self) -> None:
        if self._capture:
            self._capture.stop()
            self._capture = None
            self.analyzer.finish()
            self._refresh_live()
            self.info.setText(tr("Escucha detenida ({source}): {len} eventos.").format(source=self._source, len=len(self.analyzer.events)))
        self._live_timer.stop()
        self.sidebar.set_listening(False)
        self._update_status()

    def _on_chunk(self, data: bytes, ts: float) -> None:
        self.analyzer.feed_df1("serie", data, ts)

    def _on_capture_failed(self, msg: str) -> None:
        self.message.emit("error", tr("Escucha DF1: {msg}").format(msg=msg))
        self._stop_listen()

    def _refresh_live(self) -> None:
        live = self.is_listening
        obs = self.analyzer.observations
        if live and len(obs) != getattr(self, "_seen_n", 0) and time.monotonic() - getattr(self, "_seen_t", 0) > 3:
            self.watch.set_observations(obs, live=True)         # también la lista de detectadas
            self._seen_n, self._seen_t = len(obs), time.monotonic()
        else:
            self.watch._observations, self.watch._live = obs, live
            self.watch.refresh()
        new = self.analyzer.events[self._shown:]
        if new:
            self.model.append(new)
            self._shown = len(self.analyzer.events)
            self.view.scrollToBottom()
        self.view.viewport().update()           # latencias de comandos ya mostrados
        self._refresh_summary()
        self._update_status()

    def shutdown(self) -> None:
        self._stop_listen()
        self.sidebar.save()

    # -- resumen ---------------------------------------------------------------------------
    def _refresh_summary(self) -> None:
        a = self.analyzer
        s = a.summary()
        self.t_cmd.set(str(s["commands"]), tr("{n} reintentos").format(n=s['retries']) if s["retries"] else "")
        self.t_resp.set(str(s["replies"]))
        self.t_lat.set(f"{s['lat_avg']:.0f} ms" if s["lat_avg"] is not None else "—",
                       tr("máx. {s_lat_max:.0f} ms").format(s_lat_max=s['lat_max']) if s["lat_max"] is not None else "")
        self.t_noresp.set(str(s["unanswered"]), highlight=s["unanswered"] > 0)
        self.t_check.set(str(s["check_errors"]), highlight=s["check_errors"] > 0)
        self.t_nak.set(f"{s['nak']} / {s['enq']}", highlight=bool(s["nak"] or s["enq"]))
        self.t_sts.set(str(s["sts_errors"]), highlight=s["sts_errors"] > 0)
        mode = s["check_mode"] or "—"
        duplex = {"full": "full-duplex", "half": "half-duplex"}.get(s["duplex"], "")
        sub = " · ".join(x for x in (duplex, tr("nodos {nodes}").format(nodes=', '.join(map(str, s['nodes']))) if s["nodes"] else "",
                                     s["processor"] or "") if x)
        if "EtherNet/IP" in s["transports"] and not s["check_mode"]:
            mode = "EtherNet/IP"
        self.t_mode.set(mode, sub, False)
        while self.hints_box.count() > 1:
            w = self.hints_box.takeAt(0).widget()
            if w:
                w.hide(); w.setParent(None); w.deleteLater()
        for h in a.hints():
            self.hints_box.insertWidget(self.hints_box.count() - 1, HintCard(h.level, h.title, h.detail))

    # -- detalle ----------------------------------------------------------------------------
    def _show_details(self, current: QModelIndex, _prev=None) -> None:
        if not current.isValid():
            self.details.clear()
            return
        e = self.model.rows[self.proxy.mapToSource(current).row()]
        lines = [f"{e.kind_text}  ·  {_fmt_ts(e.ts)}  ·  {e.transport}", e.source]
        if e.command:
            lines.append(f"{e.command}" + (f"  ·  {e.address}" if e.address else ""))
        if e.status:
            lines.append(tr("Estado: {status}").format(status=e.status))
        if e.latency_ms is not None:
            lines.append(tr("Tiempo de respuesta: {latency_ms:.1f} ms").format(latency_ms=e.latency_ms))
        if e.values:
            lines.append(tr("Datos: {values}").format(values=e.values))
        if e.check:
            lines.append(tr("Comprobación: {check}").format(check=e.check))
        if e.note:
            lines.append(tr("Nota: {note}").format(note=e.note))
        if e.details:
            lines.append("")
            lines += [f"  {k:<22} {v}" for k, v in e.details]
        if e.raw:
            lines.append("")
            lines.append(tr("Bytes ({n}):").format(n=len(e.raw)))
            for i in range(0, len(e.raw), 16):
                chunk = e.raw[i:i + 16]
                asc = "".join(chr(b) if 32 <= b < 127 else "·" for b in chunk)
                lines.append(f"  {i:04X}  {chunk.hex(' ').upper():<48}  {asc}")
        self.details.setPlainText("\n".join(lines))

    def _copy_row(self) -> None:
        idx = self.view.currentIndex()
        if idx.isValid():
            e = self.model.rows[self.proxy.mapToSource(idx).row()]
            QApplication.clipboard().setText("\t".join(Df1Model.cell(e, c) for c in range(len(HEADERS)))
                                             + "\t" + e.raw.hex(" ").upper())

    # -- varios -----------------------------------------------------------------------------
    def clear(self) -> None:
        if self._capture:
            return
        self.analyzer = Df1Analyzer(self.sidebar.check.currentData())
        self.model.set_rows([])
        self._shown = 0
        self.details.clear()
        self.sidebar.file_label.setText("")
        self.watch.set_observations([], live=False)
        self._refresh_summary()
        self._update_status()

    def _export(self) -> None:
        if not self.proxy.rowCount():
            QMessageBox.information(self, tr("Sin datos"), tr("No hay eventos que exportar."))
            return
        name = (Path(self._source).stem if self._source else "df1") + "_analisis.csv"
        path, _ = QFileDialog.getSaveFileName(self, tr("Exportar análisis DF1"), name, tr("CSV (*.csv)"))
        if not path:
            return
        rows = []
        for r in range(self.proxy.rowCount()):
            e = self.model.rows[self.proxy.mapToSource(self.proxy.index(r, 0)).row()]
            rows.append([datetime.fromtimestamp(e.ts).isoformat(sep=" ", timespec="milliseconds")]
                        + [Df1Model.cell(e, c) for c in range(1, len(HEADERS))] + [e.raw.hex(" ").upper()])
        try:
            export_rows_csv(path, [tr("Fecha y hora")] + HEADERS[1:] + [tr("Bytes (hex)")], rows,
                            QLocale.system().decimalPoint())
        except OSError as err:
            QMessageBox.critical(self, tr("Error al exportar"), str(err))
            return
        self.message.emit("ok", tr("{len} eventos exportados a {path}").format(len=len(rows), path=path))
