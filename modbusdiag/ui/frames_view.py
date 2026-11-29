"""Registro de tramas TX/RX en hexadecimal con CRC verificado, filtros y exportación."""

from __future__ import annotations

from PySide6.QtCore import (QAbstractTableModel, QLocale, QModelIndex, QSortFilterProxyModel, Qt,
                            QTimer, Signal)
from PySide6.QtGui import QColor, QKeySequence
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QCheckBox, QDoubleSpinBox,
                               QFileDialog, QHBoxLayout,
                               QHeaderView, QLineEdit, QMessageBox, QTableView, QVBoxLayout,
                               QWidget)

from ..core.client import FrameEvent
from ..core.csvlog import export_rows_csv
from . import theme as T
from .shortcuts import add_shortcut
from .widgets import button, label
from ..i18n import tr

HEADERS = [tr("Hora"), tr("Dir"), tr("Esclavo"), "Bytes", tr("Trama (hex)"), "CRC", tr("Nota")]
MAX_ROWS = 50_000


class FrameModel(QAbstractTableModel):
    def __init__(self):
        super().__init__()
        self.rows: list[FrameEvent] = []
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
    def cell(f: FrameEvent, col: int) -> str:
        if col == 0:
            return f.timestamp.strftime("%H:%M:%S.%f")[:-3]
        if col == 1:
            return tr("ESC") if f.kind == "listen" else f.direction
        if col == 2:
            return "" if f.unit is None else str(f.unit)
        if col == 3:
            return str(len(f.data)) if f.data else ""
        if col == 4:
            return f.hex
        if col == 5:
            return "" if f.crc_ok is None else ("OK" if f.crc_ok else "ERROR")
        return f.note

    def data(self, index, role=Qt.DisplayRole):
        f = self.rows[index.row()]
        col = index.column()
        if role == Qt.DisplayRole:
            return self.cell(f, col)
        if role == Qt.ForegroundRole:
            if col == 1:
                if f.kind == "listen":
                    return QColor(T.WARN)
                return QColor(T.BLUE if f.direction == "TX" else T.ACCENT)
            if col == 4 and (f.kind == "noise" or (f.kind == "listen" and not f.crc_ok)):
                return QColor(T.ERROR)
            if col == 5 and f.crc_ok is not None:
                return QColor(T.OK if f.crc_ok else T.ERROR)
            if col == 6 and f.is_error:
                return QColor(T.ERROR)
            if col == 0:
                return QColor(T.MUTED)
        if role == Qt.FontRole and col in (0, 4):
            return self._mono
        if role == Qt.ToolTipRole and col == 4 and f.data:
            return f.hex
        if role == Qt.ToolTipRole and col == 6 and f.note:
            return f.note
        return None

    def append(self, frames: list[FrameEvent]) -> None:
        if not frames:
            return
        overflow = len(self.rows) + len(frames) - MAX_ROWS
        if overflow > 0:
            overflow = min(overflow, len(self.rows))
            self.beginRemoveRows(QModelIndex(), 0, overflow - 1)
            del self.rows[:overflow]
            self.endRemoveRows()
        frames = frames[-MAX_ROWS:]
        start = len(self.rows)
        self.beginInsertRows(QModelIndex(), start, start + len(frames) - 1)
        self.rows.extend(frames)
        self.endInsertRows()

    def clear(self) -> None:
        self.beginResetModel()
        self.rows.clear()
        self.endResetModel()


class FrameFilter(QSortFilterProxyModel):
    def __init__(self):
        super().__init__()
        self.show_tx = True
        self.show_rx = True
        self.errors_only = False
        self.noise_only = False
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
        f: FrameEvent = self.sourceModel().rows[row]
        if f.direction == "TX" and not self.show_tx:
            return False
        if f.direction == "RX" and not self.show_rx:
            return False
        if self.errors_only and not f.is_error:
            return False
        if self.noise_only and not (f.kind == "noise" or (f.kind == "listen" and not f.crc_ok)):
            return False
        if self.text:
            t = self.text.upper()
            hay = f"{f.hex} {f.note} {f.unit}".upper()
            if t.replace(" ", "") not in f.data.hex().upper() and t not in hay:
                return False
        return True


class FramesView(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.model = FrameModel()
        self.proxy = FrameFilter()
        self.proxy.setSourceModel(self.model)
        self._paused = False
        self._buffer: list[FrameEvent] = []

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 8, 0, 0)
        bar = QHBoxLayout()
        self.tx = QCheckBox("TX"); self.tx.setChecked(True)
        self.rx = QCheckBox("RX"); self.rx.setChecked(True)
        self.err = QCheckBox(tr("Solo errores"))
        self.noise = QCheckBox(tr("Solo ruido"))
        self.noise.setToolTip(tr("Tramas recibidas que no son una respuesta válida (ID, función o CRC no cuadran)"))
        self.search = QLineEdit(); self.search.setPlaceholderText(tr("Buscar hex o texto…  (p. ej. 01 03 20 11)"))
        self.search.setClearButtonEnabled(True)
        self.search.setMaximumWidth(320)
        self.autoscroll = QCheckBox(tr("Autodesplazar")); self.autoscroll.setChecked(True)
        self.pause_btn = button(tr("Pausar")); self.pause_btn.setCheckable(True)
        self.copy_btn = button(tr("Copiar"))
        self.clear_btn = button(tr("Limpiar"))
        self.export_btn = button(tr("Exportar…"))
        for w in (self.tx, self.rx, self.err, self.noise):
            bar.addWidget(w)
        bar.addSpacing(8)
        bar.addWidget(self.search, 1)
        bar.addStretch(0)
        for w in (self.autoscroll, self.pause_btn, self.copy_btn, self.clear_btn, self.export_btn):
            bar.addWidget(w)
        lay.addLayout(bar)

        # --- modo solo escucha
        lbar = QHBoxLayout()
        self.listen_btn = button(tr("●  Solo escucha"), tooltip=tr("Captura lo que circula por el bus sin transmitir nada (para ver si el equipo transmite por su cuenta)"))
        self.listen_btn.setCheckable(True)
        self.gap = QDoubleSpinBox()
        self.gap.setRange(0, 500); self.gap.setDecimals(1); self.gap.setSingleStep(0.5)
        self.gap.setSuffix(" ms"); self.gap.setSpecialValueText(tr("Auto (3,5 caracteres)"))
        self.gap.setToolTip(tr("Silencio que separa una trama de la siguiente. Auto = 3,5 caracteres a la velocidad del panel.\nCon adaptadores USB, los bytes llegan en paquetes de ~1-16 ms: si ves tramas partidas, sube este valor (p. ej. 10 ms)."))
        self.listen_info = label(tr("Usa el puerto y los parámetros del panel lateral. Mientras escucha no se envía ni un byte."), "Faint")
        lbar.addWidget(self.listen_btn)
        lbar.addWidget(label(tr("Separación"), "Muted"))
        lbar.addWidget(self.gap)
        lbar.addWidget(self.listen_info, 1)
        lay.addLayout(lbar)

        self.view = QTableView()
        self.view.setModel(self.proxy)
        self.view.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.view.verticalHeader().setVisible(False)
        self.view.verticalHeader().setDefaultSectionSize(24)
        self.view.setShowGrid(False)
        self.view.setAlternatingRowColors(True)
        self.view.setWordWrap(False)
        hh = self.view.horizontalHeader()
        for c, w in enumerate((118, 44, 70, 60, 400, 64)):
            self.view.setColumnWidth(c, w)
        hh.setSectionResizeMode(4, QHeaderView.Interactive)
        hh.setStretchLastSection(True)
        lay.addWidget(self.view, 1)
        self.count = label("", "Faint")
        lay.addWidget(self.count)

        self.tx.toggled.connect(lambda v: self.proxy.update(show_tx=v))
        self.rx.toggled.connect(lambda v: self.proxy.update(show_rx=v))
        self.err.toggled.connect(lambda v: self.proxy.update(errors_only=v))
        self.noise.toggled.connect(lambda v: self.proxy.update(noise_only=v))
        self.listen_btn.toggled.connect(self._listen_clicked)
        add_shortcut(self.view, QKeySequence.Copy, self._copy, Qt.WidgetShortcut)
        add_shortcut(self.view, "Space", self.pause_btn.toggle, Qt.WidgetShortcut)
        self.copy_btn.setToolTip(tr("Copiar las tramas seleccionadas (Ctrl+C)"))
        self.clear_btn.setToolTip("Ctrl+L")
        self.export_btn.setToolTip("Ctrl+E")
        self.search.setToolTip("Ctrl+F")
        self._search_timer = QTimer(self); self._search_timer.setSingleShot(True)
        self._search_timer.timeout.connect(lambda: self.proxy.update(text=self.search.text().strip()))
        self.search.textChanged.connect(lambda: self._search_timer.start(250))
        self.pause_btn.toggled.connect(self._toggle_pause)
        self.clear_btn.clicked.connect(self.clear)
        self.export_btn.clicked.connect(self._export)
        self.copy_btn.clicked.connect(self._copy)
        self._upd_count()

    listen_toggled = Signal(bool, object)   # activo, separación en ms (None = auto)

    def _listen_clicked(self, on: bool) -> None:
        self.listen_toggled.emit(on, self.gap.value() or None)

    def set_link(self, tcp: bool) -> None:
        self.listen_btn.setEnabled(not tcp)
        self.gap.setEnabled(not tcp)
        if tcp:
            self.listen_info.setText(tr("Modo solo escucha: solo para buses RS485. En TCP el equipo solo responde a peticiones."))

    def set_listening(self, on: bool) -> None:
        self.listen_btn.blockSignals(True)
        self.listen_btn.setChecked(on)
        self.listen_btn.blockSignals(False)
        self.listen_btn.setText(tr("■  Detener escucha") if on else tr("●  Solo escucha"))
        self.gap.setEnabled(not on)
        self.listen_info.setText(tr("Escuchando: cada trama aparece como «ESC» con su interpretación.") if on else
                                 tr("Usa el puerto y los parámetros del panel lateral. Mientras escucha no se envía ni un byte."))
        T.set_tone(self.listen_info, "warn" if on else "faint")

    def add_frames(self, frames: list[FrameEvent]) -> None:
        if self._paused:
            self._buffer.extend(frames)
            del self._buffer[:-MAX_ROWS]
            self._upd_count()
            return
        self.model.append(frames)
        if self.autoscroll.isChecked():
            self.view.scrollToBottom()
        self._upd_count()

    def _toggle_pause(self, paused: bool) -> None:
        self._paused = paused
        self.pause_btn.setText(tr("Reanudar") if paused else tr("Pausar"))
        if not paused and self._buffer:
            buf, self._buffer = self._buffer, []
            self.add_frames(buf)

    def _upd_count(self):
        extra = tr(" · {len} en espera (pausado)").format(len=len(self._buffer)) if self._buffer else ""
        self.count.setText(tr("{shown} de {total} tramas mostradas (máx. {max})").format(
            shown=self.proxy.rowCount(), total=self.model.rowCount(), max=f"{MAX_ROWS:,}".replace(",", ".")) + extra)

    def clear(self) -> None:
        self.model.clear()
        self._buffer.clear()
        self._upd_count()

    def _visible_rows(self, selected_only: bool = False) -> list[list[str]]:
        if selected_only:
            idx = sorted({self.proxy.mapToSource(i).row() for i in self.view.selectionModel().selectedRows()})
        else:
            idx = [self.proxy.mapToSource(self.proxy.index(r, 0)).row() for r in range(self.proxy.rowCount())]
        out = []
        for i in idx:
            f = self.model.rows[i]
            out.append([f.timestamp.isoformat(sep=" ", timespec="milliseconds")] +
                       [FrameModel.cell(f, c) for c in range(1, len(HEADERS))])
        return out

    def _copy(self) -> None:
        rows = self._visible_rows(selected_only=True)
        if rows:
            QApplication.clipboard().setText("\n".join("\t".join(r) for r in rows))

    def _export(self) -> None:
        path, flt = QFileDialog.getSaveFileName(self, tr("Exportar tramas"), "tramas.csv",
                                                tr("CSV (*.csv);;Texto (*.txt)"))
        if not path:
            return
        rows = self._visible_rows()
        try:
            if path.lower().endswith(".txt"):
                with open(path, "w", encoding="utf-8") as f:
                    for r in rows:
                        f.write(f"{r[0]}  {r[1]:<2}  {r[4]:<60}  CRC:{r[5] or '-':<5}  {r[6]}\n")
            else:
                export_rows_csv(path, [tr("Fecha y hora")] + HEADERS[1:], rows, QLocale.system().decimalPoint())
        except OSError as e:
            QMessageBox.critical(self, tr("Error al exportar"), str(e))
            return
        QMessageBox.information(self, tr("Exportado"), tr("{len} tramas exportadas a\n{path}").format(len=len(rows), path=path))
