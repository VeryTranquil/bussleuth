"""Diálogo de propiedades de un perfil de dispositivo."""

from __future__ import annotations

from PySide6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QFormLayout, QLineEdit,
                               QMessageBox, QPlainTextEdit, QSpinBox)

from ..core import pdu as P
from ..core.profiles import ADDRESS_MODES, DeviceProfile
from ..transport.serial_transport import PARITY_NAMES
from .widgets import label, section_title
from ..i18n import tr


class ProfileDialog(QDialog):
    def __init__(self, profile: DeviceProfile, parent=None):
        super().__init__(parent)
        self.setWindowTitle(tr("Propiedades del perfil"))
        self.setMinimumWidth(480)
        self._profile = profile
        form = QFormLayout(self)
        form.setVerticalSpacing(8)
        self.name = QLineEdit(profile.name)
        self.manufacturer = QLineEdit(profile.manufacturer)
        self.notes = QPlainTextEdit(profile.notes)
        self.notes.setMinimumHeight(90)
        self.notes.setPlaceholderText(tr("Velocidad habitual, particularidades del equipo, origen del mapa…"))
        form.addRow(tr("Nombre"), self.name)
        form.addRow(tr("Fabricante"), self.manufacturer)
        form.addRow(tr("Notas"), self.notes)

        form.addRow(section_title(tr("Lectura")))
        self.max_block = QSpinBox(); self.max_block.setRange(1, 125); self.max_block.setValue(profile.max_block)
        self.max_block.setSpecialValueText(tr("1 (cada registro por separado)"))
        self.max_block.setToolTip(tr("Registros contiguos que se leen en una sola consulta. Acelera mucho el sondeo. Si el equipo rechaza un bloque, la app vuelve automáticamente a leer esos registros por separado."))
        self.max_gap = QSpinBox(); self.max_gap.setRange(0, 100); self.max_gap.setValue(profile.max_gap)
        self.max_gap.setToolTip(tr("Registros intermedios no definidos que se pueden leer de más para unir dos bloques. 0 = solo direcciones estrictamente contiguas."))
        form.addRow(tr("Registros por consulta"), self.max_block)
        form.addRow(tr("Hueco máximo"), self.max_gap)
        form.addRow("", label(tr("Algunos equipos (p. ej. ComAp) solo admiten un objeto por consulta: deja 1."), "Faint", wrap=True))

        form.addRow(section_title(tr("Direccionamiento")))
        self.addr_mode = QComboBox()
        for k, text in ADDRESS_MODES.items():
            self.addr_mode.addItem(text, k)
        self.addr_mode.setCurrentIndex(self.addr_mode.findData(profile.address_mode))
        form.addRow(tr("Modo"), self.addr_mode)
        self.bases = {}
        for f, name in ((4, tr("Base input (04)")), (3, tr("Base holding (03)")), (2, tr("Base discretas (02)")),
                        (1, tr("Base bobinas (01)"))):
            sp = QSpinBox(); sp.setRange(0, 65535); sp.setValue(profile.offset_bases.get(f, 0))
            self.bases[f] = sp
            form.addRow(name, sp)
        self.addr_mode.currentIndexChanged.connect(self._upd_bases)
        self._upd_bases()

        form.addRow(section_title(tr("Conexión por defecto (se aplica al elegir el perfil)")))
        self.baud = QComboBox()
        self.baud.addItem(tr("No cambiar"), None)
        for b in (1200, 2400, 4800, 9600, 19200, 38400, 57600, 115200):
            self.baud.addItem(str(b), b)
        self.baud.setCurrentIndex(max(0, self.baud.findData(profile.default_baudrate)))
        self.parity = QComboBox()
        self.parity.addItem(tr("No cambiar"), None)
        for k, v in PARITY_NAMES.items():
            self.parity.addItem(v, k)
        self.parity.setCurrentIndex(max(0, self.parity.findData(profile.default_parity)))
        self.stop = QComboBox()
        self.stop.addItem(tr("No cambiar"), None); self.stop.addItem("1", 1); self.stop.addItem("2", 2)
        self.stop.setCurrentIndex(max(0, self.stop.findData(profile.default_stopbits)))
        self.unit = QSpinBox(); self.unit.setRange(0, 247); self.unit.setSpecialValueText(tr("No cambiar"))
        self.unit.setValue(profile.default_unit or 0)
        form.addRow(tr("Velocidad"), self.baud)
        form.addRow(tr("Paridad"), self.parity)
        form.addRow(tr("Bits de parada"), self.stop)
        form.addRow(tr("Slave ID"), self.unit)

        form.addRow(section_title(tr("Sonda del escáner")))
        self.probe_func = QComboBox()
        for f, t in P.READ_FUNCTION_LABELS.items():
            self.probe_func.addItem(t, f)
        self.probe_func.setCurrentIndex(self.probe_func.findData(profile.probe_function))
        self.probe_addr = QSpinBox(); self.probe_addr.setRange(0, 65535); self.probe_addr.setValue(profile.probe_address)
        self.probe_addr.setToolTip(tr("Dirección como en el perfil/manual (el escáner aplica el direccionamiento)"))
        self.probe_count = QSpinBox(); self.probe_count.setRange(1, 125); self.probe_count.setValue(profile.probe_count)
        form.addRow(tr("Función"), self.probe_func)
        form.addRow(tr("Dirección"), self.probe_addr)
        form.addRow(tr("Cantidad"), self.probe_count)

        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self._accept)
        bb.rejected.connect(self.reject)
        form.addRow(bb)
        self.result_profile: DeviceProfile | None = None

    def _upd_bases(self) -> None:
        for sp in self.bases.values():
            sp.setEnabled(self.addr_mode.currentData() == "offset")

    def _accept(self) -> None:
        if not self.name.text().strip():
            QMessageBox.warning(self, tr("Nombre"), tr("El perfil necesita un nombre."))
            return
        p = self._profile.copy(self.name.text().strip())
        p.manufacturer = self.manufacturer.text().strip()
        p.notes = self.notes.toPlainText().strip()
        p.max_block = self.max_block.value()
        p.max_gap = self.max_gap.value()
        p.probe_function = self.probe_func.currentData()
        p.probe_address = self.probe_addr.value()
        p.probe_count = self.probe_count.value()
        p.address_mode = self.addr_mode.currentData()
        p.offset_bases = {f: sp.value() for f, sp in self.bases.items()}
        p.default_baudrate = self.baud.currentData()
        p.default_parity = self.parity.currentData()
        p.default_stopbits = self.stop.currentData()
        p.default_unit = self.unit.value() or None
        self.result_profile = p
        self.accept()
