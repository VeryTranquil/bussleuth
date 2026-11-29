"""Panel lateral: parámetros de conexión, estado e interruptor de escritura."""

from __future__ import annotations

from PySide6.QtCore import QSettings, Qt, QTimer, Signal
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFormLayout, QFrame, QHBoxLayout, QLabel,
                               QLineEdit, QMessageBox, QPushButton, QSpinBox, QVBoxLayout, QWidget)

from .. import worker as W
from ..transport import DEMO_PORT, is_demo_port
from ..transport.serial_transport import PARITY_NAMES, SerialConfig, list_serial_ports
from ..transport.tcp_transport import TCP_FRAMINGS, TcpConfig
from . import theme as T
from .widgets import StatusLed, ToggleSwitch, button, label, section_title
from ..i18n import tr

BAUDRATES = [9600, 19200, 38400, 57600, 115200, 4800, 2400, 1200]


class ConnectionPanel(QFrame):
    connect_requested = Signal(object)      # ConnSettings
    disconnect_requested = Signal()
    settings_changed = Signal(object)       # ConnSettings (en caliente)
    writes_toggled = Signal(bool)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("Sidebar")
        self.setFixedWidth(290)
        self._state = W.DISCONNECTED
        self._loading = False

        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 16, 16, 16)
        lay.setSpacing(10)

        # --- estado
        st = QHBoxLayout()
        self.led = StatusLed(T.FAINT, 10)
        self.state_label = label(tr("Desconectado"))
        self.state_label.setStyleSheet("font-weight: 600;")
        st.addWidget(self.led)
        st.addWidget(self.state_label, 1)
        lay.addLayout(st)
        self.state_detail = label(tr("Selecciona el puerto y pulsa Conectar."), "Muted", wrap=True)
        self.state_detail.setStyleSheet("font-size: 9pt;")
        lay.addWidget(self.state_detail)

        # --- tipo de conexión
        lay.addSpacing(4)
        self.link = QComboBox()
        self.link.addItem(tr("Serie RS485 · Modbus RTU"), "serial")
        self.link.addItem(tr("Ethernet · Modbus TCP"), "tcp")
        self.link.hide()      # lo controla el selector de modo de la cabecera (Modbus RTU / TCP)
        lay.addWidget(self.link)

        # --- puerto serie
        self.serial_box = QWidget()
        self.serial_box.setProperty("transparent", "true")
        sl = QVBoxLayout(self.serial_box)
        sl.setContentsMargins(0, 0, 0, 0)
        sl.addWidget(section_title(tr("Puerto serie · RTU")))
        form = QFormLayout()
        form.setLabelAlignment(Qt.AlignLeft)
        form.setHorizontalSpacing(10)
        form.setVerticalSpacing(8)

        port_row = QHBoxLayout()
        self.port = QComboBox()
        self.port.setEditable(True)
        self.port.setInsertPolicy(QComboBox.NoInsert)
        self.port.setMinimumWidth(120)
        self.refresh_btn = QPushButton("⟳")
        self.refresh_btn.setFixedWidth(34)
        self.refresh_btn.setToolTip(tr("Actualizar lista de puertos"))
        self.refresh_btn.clicked.connect(self.refresh_ports)
        port_row.addWidget(self.port, 1)
        port_row.addWidget(self.refresh_btn)
        form.addRow(tr("Puerto"), port_row)
        self.port_desc = label("", "Faint", wrap=True)
        self.port_desc.setStyleSheet("font-size: 8pt;")
        form.addRow("", self.port_desc)

        self.baud = QComboBox()
        self.baud.setEditable(True)
        for b in BAUDRATES:
            self.baud.addItem(str(b), b)
        form.addRow(tr("Velocidad"), self.baud)

        self.parity = QComboBox()
        for k, v in PARITY_NAMES.items():
            self.parity.addItem(v, k)
        form.addRow(tr("Paridad"), self.parity)

        self.stopbits = QComboBox()
        self.stopbits.addItem("1", 1)
        self.stopbits.addItem("2", 2)
        form.addRow(tr("Bits de parada"), self.stopbits)
        bits = label(tr("8 (fijo en RTU)"), "Muted")
        form.addRow(tr("Bits de datos"), bits)
        sl.addLayout(form)
        lay.addWidget(self.serial_box)

        # --- TCP
        self.tcp_box = QWidget()
        self.tcp_box.setProperty("transparent", "true")
        tl = QVBoxLayout(self.tcp_box)
        tl.setContentsMargins(0, 0, 0, 0)
        tl.addWidget(section_title(tr("Ethernet · TCP")))
        tform = QFormLayout()
        tform.setHorizontalSpacing(10)
        tform.setVerticalSpacing(8)
        self.host = QLineEdit()
        self.host.setPlaceholderText("192.168.1.50")
        self.host.setToolTip(tr("Dirección IP o nombre del equipo / pasarela Modbus TCP"))
        self.tcp_port = QSpinBox()
        self.tcp_port.setRange(1, 65535)
        self.tcp_port.setValue(502)
        self.tcp_port.setToolTip(tr("Puerto TCP del servidor Modbus (502 es el estándar)"))
        self.framing = QComboBox()
        for k, v in TCP_FRAMINGS.items():
            self.framing.addItem(v, k)
        self.framing.setToolTip(tr("Modbus TCP: lo normal en equipos con Ethernet.\nRTU sobre TCP: pasarelas Ethernet-RS485 «transparentes» que reenvían las tramas RTU tal cual (con CRC)."))
        tform.addRow(tr("IP / host"), self.host)
        tform.addRow(tr("Puerto"), self.tcp_port)
        tform.addRow(tr("Trama"), self.framing)
        tl.addLayout(tform)
        lay.addWidget(self.tcp_box)

        # --- Modbus
        lay.addWidget(section_title("Modbus"))
        form2 = QFormLayout()
        form2.setHorizontalSpacing(10)
        form2.setVerticalSpacing(8)
        self.unit = QSpinBox()
        self.unit.setRange(1, 247)
        self.unit.setToolTip(tr("Dirección del esclavo por defecto (1–247). En TCP es el Unit ID: en una pasarela TCP→RS485, el Slave ID del equipo serie.\nCada registro puede usar otra."))
        self.unit_label = QLabel(tr("Slave ID"))
        form2.addRow(self.unit_label, self.unit)
        self.timeout = QSpinBox()
        self.timeout.setRange(20, 10000)
        self.timeout.setSingleStep(50)
        self.timeout.setSuffix(" ms")
        self.timeout.setToolTip(tr("Tiempo máximo de espera de cada respuesta. Serie: 300–500 ms suele bastar. "
                                   "TCP a través de una pasarela: 1000–2000 ms (cada medio recuerda su valor)."))
        form2.addRow("Timeout", self.timeout)
        self.retries = QSpinBox()
        self.retries.setRange(0, 5)
        form2.addRow(tr("Reintentos"), self.retries)
        self.interval = QSpinBox()
        self.interval.setRange(100, 3_600_000)
        self.interval.setSingleStep(250)
        self.interval.setSuffix(" ms")
        self.interval.setToolTip(tr("Periodo de actualización del panel en vivo (un ciclo = todos los registros con sondeo)."))
        form2.addRow(tr("Actualización"), self.interval)
        self.delay = QSpinBox()
        self.delay.setRange(0, 2000)
        self.delay.setSuffix(" ms")
        self.delay.setToolTip(tr("Pausa entre consultas consecutivas. Súbela si hay timeouts intermitentes."))
        form2.addRow(tr("Entre consultas"), self.delay)
        lay.addLayout(form2)
        self.auto_reconnect = QCheckBox(tr("Reconexión automática"))
        lay.addWidget(self.auto_reconnect)

        self.connect_btn = button(tr("Conectar"), "primary")
        self.connect_btn.setMinimumHeight(38)
        self.connect_btn.clicked.connect(self._on_connect_clicked)
        lay.addWidget(self.connect_btn)

        lay.addStretch(1)

        # --- escritura
        wbox = QFrame()
        wbox.setObjectName("WriteBox")
        wl = QVBoxLayout(wbox)
        wl.setContentsMargins(12, 10, 12, 10)
        row = QHBoxLayout()
        col = QVBoxLayout()
        col.setSpacing(0)
        col.addWidget(label(tr("Escrituras 05/06/15/16")))
        self.write_state = label(tr("BLOQUEADAS · solo lectura"))
        col.addWidget(self.write_state)
        row.addLayout(col, 1)
        self.write_switch = ToggleSwitch(on_tone="error")
        self.write_switch.setToolTip(tr("Permite enviar funciones de escritura (05/06/15/16) al equipo"))
        self.write_switch.clicked.connect(self._on_write_switch)
        row.addWidget(self.write_switch)
        wl.addLayout(row)
        lay.addWidget(wbox)
        self._wbox = wbox
        self._update_write_style(False)

        # señales de cambio en caliente
        for w in (self.unit, self.timeout, self.retries, self.interval, self.delay):
            w.valueChanged.connect(self._emit_changed)
        for w in (self.baud, self.parity, self.stopbits):
            w.currentIndexChanged.connect(self._emit_changed)
        self.baud.lineEdit().editingFinished.connect(self._emit_changed)
        self.auto_reconnect.toggled.connect(self._emit_changed)
        self.link.currentIndexChanged.connect(self._link_changed)
        self.framing.currentIndexChanged.connect(self._emit_changed)
        self.host.editingFinished.connect(self._emit_changed)
        self.tcp_port.valueChanged.connect(self._emit_changed)
        self.port.currentIndexChanged.connect(self._update_port_desc)

        self._port_timer = QTimer(self)
        self._port_timer.timeout.connect(self._auto_refresh)
        self._port_timer.start(3000)
        self._known_ports: list[tuple[str, str]] = []
        self.refresh_ports()
        self.load_settings()

    # -- puertos --------------------------------------------------------------------------
    def refresh_ports(self) -> None:
        current = self.port.currentText().split(" ")[0]
        ports = list_serial_ports()
        self._known_ports = ports
        self.port.blockSignals(True)
        self.port.clear()
        for dev, desc in ports:
            self.port.addItem(dev, dev)
            self.port.setItemData(self.port.count() - 1, desc, Qt.ToolTipRole)
        self.port.addItem(DEMO_PORT, DEMO_PORT)
        self.port.setItemData(self.port.count() - 1, self._demo_text(), Qt.ToolTipRole)
        if current:
            i = self.port.findData(current)
            if i >= 0:
                self.port.setCurrentIndex(i)
            else:
                self.port.setEditText(current)
        self.port.blockSignals(False)
        self._update_port_desc()

    def _link_changed(self, *_) -> None:
        tcp = self.link.currentData() == "tcp"
        # cada medio recuerda su propio timeout (TCP suele necesitar más: pasarela + bus serie)
        link = "tcp" if tcp else "serial"
        prev = getattr(self, "_timeout_link", None)
        if prev and prev != link:
            self._timeouts[prev] = self.timeout.value()
            self.timeout.setValue(self._timeouts[link])
        self._timeout_link = link
        self.serial_box.setVisible(not tcp)
        self.tcp_box.setVisible(tcp)
        self.unit_label.setText(tr("Unit ID") if tcp else tr("Slave ID"))
        if self._state == W.DISCONNECTED:
            self.state_detail.setText(tr("Indica la IP y pulsa Conectar.") if tcp else
                                      tr("Selecciona el puerto y pulsa Conectar."))
        self._emit_changed()

    def set_link(self, link: str) -> None:
        i = self.link.findData(link)
        if i >= 0 and i != self.link.currentIndex():
            self.link.setCurrentIndex(i)      # dispara _link_changed

    @property
    def is_tcp(self) -> bool:
        return self.link.currentData() == "tcp"

    def _auto_refresh(self) -> None:
        if self.is_tcp:
            return
        if self._state in (W.DISCONNECTED, W.RECONNECTING) and not self.port.view().isVisible():
            if list_serial_ports() != self._known_ports:
                self.refresh_ports()

    @staticmethod
    def _demo_text() -> str:
        return tr("Equipos simulados para probar la app sin hardware: medidor (Slave 1, perfil Eastron SDM630), "
                  "HG-702 (Slave 2) y ComAp (Slave 5)")

    def select_demo(self) -> None:
        self.set_link("serial")
        i = self.port.findData(DEMO_PORT)
        if i >= 0:
            self.port.setCurrentIndex(i)

    def _update_port_desc(self) -> None:
        dev = self.port.currentText().strip()
        desc = dict(self._known_ports).get(dev, "")
        if is_demo_port(dev):
            desc = tr("Equipos simulados · no necesita hardware")
        elif not self._known_ports:
            desc = tr("No se detectan puertos. ¿Está conectado el adaptador USB-RS485 y su driver instalado? Para probar sin hardware elige DEMO.")
        elif dev and dev not in dict(self._known_ports):
            desc = tr("Puerto no presente ahora mismo")
        self.port_desc.setText(desc)

    # -- configuración ----------------------------------------------------------------------
    def _baud_value(self) -> int:
        try:
            return int(self.baud.currentText())
        except ValueError:
            return 9600

    def settings(self) -> W.ConnSettings:
        return W.ConnSettings(
            serial=SerialConfig(self.port.currentText().strip(), self._baud_value(),
                                self.parity.currentData(), self.stopbits.currentData()),
            unit=self.unit.value(), timeout_ms=self.timeout.value(), retries=self.retries.value(),
            poll_interval_ms=self.interval.value(), inter_delay_ms=self.delay.value(),
            auto_reconnect=self.auto_reconnect.isChecked(), link=self.link.currentData(),
            tcp=TcpConfig(self.host.text().strip(), self.tcp_port.value(), self.framing.currentData()))

    def apply_serial(self, baud: int, parity: str, stopbits: int, unit: int) -> None:
        i = self.baud.findData(baud)
        if i >= 0:
            self.baud.setCurrentIndex(i)
        else:
            self.baud.setEditText(str(baud))
        self.parity.setCurrentIndex(self.parity.findData(parity))
        self.stopbits.setCurrentIndex(self.stopbits.findData(stopbits))
        self.unit.setValue(unit)
        self._emit_changed()

    def apply_defaults(self, baud: int | None, parity: str | None, stopbits: int | None,
                       unit: int | None) -> None:
        """Aplica solo los parámetros indicados (None = no tocar)."""
        cur = self.settings()
        self.apply_serial(baud or cur.serial.baudrate, parity or cur.serial.parity,
                          stopbits or cur.serial.stopbits, unit or cur.unit)

    def load_settings(self) -> None:
        s = QSettings()
        self._loading = True
        port = s.value("conn/port", "", str)
        if port:
            i = self.port.findData(port)
            if i >= 0:
                self.port.setCurrentIndex(i)
            else:
                self.port.setEditText(port)
        self.apply_serial(int(s.value("conn/baud", 9600)), s.value("conn/parity", "N", str),
                          int(s.value("conn/stopbits", 1)), int(s.value("conn/unit", 1)))
        self._timeouts = {"serial": int(s.value("conn/timeout", 500)),
                          "tcp": int(s.value("conn/timeout_tcp", 1000))}
        self._timeout_link = None
        self.retries.setValue(int(s.value("conn/retries", 1)))
        self.interval.setValue(int(s.value("conn/interval", 1000)))
        self.delay.setValue(int(s.value("conn/delay", 20)))
        self.auto_reconnect.setChecked(s.value("conn/auto_reconnect", "true") in (True, "true"))
        self.host.setText(s.value("conn/host", "", str))
        self.tcp_port.setValue(int(s.value("conn/tcp_port", 502)))
        self.framing.setCurrentIndex(max(0, self.framing.findData(s.value("conn/tcp_framing", "mbap", str))))
        self.link.setCurrentIndex(max(0, self.link.findData(s.value("conn/link", "serial", str))))
        self._link_changed()
        self.timeout.setValue(self._timeouts[self._timeout_link])
        self._loading = False
        self._update_port_desc()

    def save_settings(self) -> None:
        st = self.settings()
        s = QSettings()
        s.setValue("conn/port", st.serial.port)
        s.setValue("conn/baud", st.serial.baudrate)
        s.setValue("conn/parity", st.serial.parity)
        s.setValue("conn/stopbits", st.serial.stopbits)
        s.setValue("conn/unit", st.unit)
        if hasattr(self, "_timeouts"):
            self._timeouts[self._timeout_link or "serial"] = st.timeout_ms
            s.setValue("conn/timeout", self._timeouts["serial"])
            s.setValue("conn/timeout_tcp", self._timeouts["tcp"])
        s.setValue("conn/retries", st.retries)
        s.setValue("conn/interval", st.poll_interval_ms)
        s.setValue("conn/delay", st.inter_delay_ms)
        s.setValue("conn/auto_reconnect", "true" if st.auto_reconnect else "false")
        s.setValue("conn/link", st.link)
        s.setValue("conn/host", st.tcp.host)
        s.setValue("conn/tcp_port", st.tcp.port)
        s.setValue("conn/tcp_framing", st.tcp.framing)
        # El interruptor de escritura NUNCA se guarda: siempre arranca bloqueado.

    def _emit_changed(self, *_):
        if not self._loading:
            self.settings_changed.emit(self.settings())

    # -- conexión ----------------------------------------------------------------------------
    def _on_connect_clicked(self) -> None:
        if self._state == W.DISCONNECTED:
            if self.is_tcp and not self.host.text().strip():
                QMessageBox.warning(self, tr("Sin dirección"), tr("Indica la dirección IP o el nombre del equipo."))
                return
            if not self.is_tcp and not self.port.currentText().strip():
                QMessageBox.warning(self, tr("Sin puerto"), tr("Selecciona un puerto COM."))
                return
            self.save_settings()
            self.connect_requested.emit(self.settings())
        else:
            self.disconnect_requested.emit()

    def set_state(self, state: str, msg: str) -> None:
        self._state = state
        names = {W.DISCONNECTED: (tr("Desconectado"), T.FAINT, False),
                 W.CONNECTING: (tr("Conectando…"), T.WARN, True),
                 W.CONNECTED: (tr("Conectado"), T.OK, False),
                 W.RECONNECTING: (tr("Reconectando…"), T.WARN, True),
                 W.SCANNING: (tr("Escaneando…"), T.BLUE, True),
                 W.LISTENING: (tr("Solo escucha"), T.WARN, True)}
        text, color, blink = names.get(state, (state, T.FAINT, False))
        self.state_label.setText(text)
        self.led.set_color(color, blink)
        self.state_detail.setText(msg)
        busy = state != W.DISCONNECTED
        self.connect_btn.setText(tr("Conectar") if not busy else
                                 (tr("Cancelar") if state == W.RECONNECTING else tr("Desconectar")))
        self.connect_btn.setProperty("kind", "primary" if not busy else None)
        self.connect_btn.style().unpolish(self.connect_btn)
        self.connect_btn.style().polish(self.connect_btn)
        self.connect_btn.setEnabled(state != W.SCANNING)
        for w in (self.port, self.refresh_btn, self.link, self.host, self.tcp_port, self.framing):
            w.setEnabled(not busy)

    def set_link_quality(self, consecutive_timeouts: int) -> None:
        if self._state == W.CONNECTED:
            if consecutive_timeouts >= 3:
                self.led.set_color(T.ERROR, True)
                self.state_label.setText(tr("Conectado · sin respuesta"))
            else:
                self.led.set_color(T.OK)
                self.state_label.setText(tr("Conectado"))

    # -- escritura ---------------------------------------------------------------------------
    def _on_write_switch(self, checked: bool) -> None:
        if checked:
            r = QMessageBox.warning(
                self, tr("Habilitar escrituras"),
                tr("Vas a permitir el envío de funciones de ESCRITURA (05/06/15/16).\n\nUna escritura puede cambiar la configuración del equipo o actuar sobre salidas, motores o procesos. Úsalo solo si sabes exactamente qué vas a escribir.\n\n¿Habilitar escrituras?"),
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
            if r != QMessageBox.Yes:
                self.write_switch.setChecked(False)
                return
        self._update_write_style(checked)
        self.writes_toggled.emit(checked)

    def force_writes_off(self) -> None:
        if self.write_switch.isChecked():
            self.write_switch.setChecked(False)
            self._update_write_style(False)
            self.writes_toggled.emit(False)

    def _update_write_style(self, on: bool) -> None:
        T.set_prop(self._wbox, "armed", "true" if on else "false")
        self.write_state.setText(tr("HABILITADAS") if on else tr("BLOQUEADAS · solo lectura"))
        self.write_state.setStyleSheet("font-size: 8pt;")
        T.set_tone(self.write_state, "error" if on else "muted", bold=on)
