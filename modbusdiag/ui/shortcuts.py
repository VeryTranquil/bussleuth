"""Atajos de teclado: definición centralizada y ventana de ayuda (F1)."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (QDialog, QDialogButtonBox, QHeaderView, QTableWidget,
                               QTableWidgetItem, QVBoxLayout, QWidget)

from . import theme as T
from .widgets import label
from ..i18n import tr

# (sección, tecla visible, descripción)
SHORTCUTS = [
    (tr("Modo"), tr("Alt+1 · Alt+2 · Alt+3"), tr("Cambiar a Modbus RTU · Modbus TCP · DF1 Allen-Bradley")),
    ("Modbus", tr("Ctrl+Intro"), tr("Conectar / desconectar")),
    ("Modbus", "F5", tr("Leer todo ahora")),
    ("Modbus", "Ctrl+P", tr("Pausar / reanudar el sondeo")),
    (tr("General"), "Ctrl+T", tr("Cambiar de tema")),
    ("Modbus", tr("Ctrl+1 … Ctrl+6"), tr("Ir a En vivo, Registros, Gráficas, Tramas, Diagnóstico, Escáner")),
    (tr("General"), "Ctrl+E", tr("Exportar (tramas o historial en Modbus; el análisis en DF1)")),
    (tr("General"), "Esc", tr("Cancelar el escaneo o la exploración en curso")),
    (tr("General"), "F1", tr("Mostrar esta ayuda")),
    (tr("Registros"), tr("Supr"), tr("Eliminar los registros seleccionados")),
    (tr("Registros"), "Ctrl+N", tr("Añadir un registro")),
    (tr("Registros"), "Intro · F2", tr("Editar el registro seleccionado")),
    (tr("Registros"), "Ctrl+D", tr("Duplicar el registro seleccionado")),
    (tr("Registros"), "Ctrl+R", tr("Leer ahora los registros seleccionados")),
    (tr("Registros"), "Ctrl+C", tr("Copiar las filas seleccionadas")),
    (tr("Registros"), "Ctrl+A", tr("Seleccionar todos")),
    (tr("Tramas"), "Ctrl+F", tr("Buscar en las tramas")),
    (tr("Tramas"), "Ctrl+L", tr("Limpiar el registro de tramas")),
    (tr("Tramas"), "Ctrl+C", tr("Copiar las tramas seleccionadas")),
    (tr("Tramas"), tr("Espacio"), tr("Pausar / reanudar la captura (con la tabla enfocada)")),
    ("DF1", "Ctrl+O", tr("Abrir una captura de Wireshark (.pcap / .pcapng)")),
    ("DF1", "Ctrl+F", tr("Buscar en el análisis")),
    ("DF1", "Ctrl+N", tr("Vigilar una variable (pestaña Variables)")),
    ("DF1", tr("Supr · Intro"), tr("Dejar de vigilar · editar la variable seleccionada")),
]


def add_shortcut(parent: QWidget, keys, slot, context=Qt.WindowShortcut) -> list[QShortcut]:
    """Registra uno o varios atajos (QKeySequence, texto o StandardKey) sobre `parent`."""
    out = []
    for k in keys if isinstance(keys, (list, tuple)) else [keys]:
        sc = QShortcut(QKeySequence(k), parent)
        sc.setContext(context)
        sc.activated.connect(slot)
        out.append(sc)
    return out


class ShortcutsDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle(tr("Atajos de teclado"))
        self.setMinimumSize(760, 640)
        lay = QVBoxLayout(self)
        lay.addWidget(label(tr("Atajos de teclado"), "H1"))
        table = QTableWidget(len(SHORTCUTS), 3)
        table.setHorizontalHeaderLabels([tr("Dónde"), tr("Tecla"), tr("Acción")])
        table.verticalHeader().setVisible(False)
        table.setEditTriggers(QTableWidget.NoEditTriggers)
        table.setSelectionMode(QTableWidget.NoSelection)
        table.setShowGrid(False)
        table.setFocusPolicy(Qt.NoFocus)
        table.setWordWrap(True)
        for r, (sec, key, desc) in enumerate(SHORTCUTS):
            for c, text in enumerate((sec, key, desc)):
                it = QTableWidgetItem(text)
                if c == 1:
                    it.setFont(T.mono_font(10))
                table.setItem(r, c, it)
        hh = table.horizontalHeader()
        hh.setSectionResizeMode(0, QHeaderView.ResizeToContents)
        hh.setSectionResizeMode(1, QHeaderView.ResizeToContents)
        hh.setSectionResizeMode(2, QHeaderView.Stretch)
        table.resizeRowsToContents()
        lay.addWidget(table, 1)
        bb = QDialogButtonBox(QDialogButtonBox.Close)
        bb.rejected.connect(self.reject)
        bb.accepted.connect(self.accept)
        lay.addWidget(bb)
