"""Gráficas en tiempo real de los registros marcados con «Gráfica»."""

from __future__ import annotations

import os
import time
from ..i18n import tr

os.environ.setdefault("PYQTGRAPH_QT_LIB", "PySide6")

import pyqtgraph as pg  # noqa: E402
from PySide6.QtCore import Qt, QTimer, Signal  # noqa: E402
from PySide6.QtGui import QColor  # noqa: E402
from PySide6.QtWidgets import (QCheckBox, QComboBox, QHBoxLayout, QListWidget,  # noqa: E402
                               QListWidgetItem, QSplitter, QVBoxLayout, QWidget)

from ..core.history import History  # noqa: E402
from ..core.registers import RegisterDef  # noqa: E402
from . import theme as T  # noqa: E402
from .widgets import button, label, section_title  # noqa: E402

WINDOWS = [("1 min", 60), ("5 min", 300), ("15 min", 900), ("1 h", 3600), (tr("Todo"), None)]


class ChartsView(QWidget):
    export_requested = Signal()

    def __init__(self, history: History, parent=None):
        super().__init__(parent)
        self.history = history
        self._regs: dict[str, RegisterDef] = {}
        self._curves: dict[str, pg.PlotDataItem] = {}
        self._colors: dict[str, str] = {}
        self._paused = False

        pg.setConfigOptions(antialias=True, background=T.SURFACE, foreground=T.MUTED)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 8, 0, 0)
        bar = QHBoxLayout()
        bar.addWidget(label(tr("Ventana"), "Muted"))
        self.window = QComboBox()
        for name, sec in WINDOWS:
            self.window.addItem(name, sec)
        self.window.setCurrentIndex(1)
        bar.addWidget(self.window)
        self.split_axes = QCheckBox(tr("Normalizar (0–100 %)"))
        self.split_axes.setToolTip(tr("Escala cada serie entre su mínimo y máximo para comparar magnitudes distintas"))
        bar.addWidget(self.split_axes)
        bar.addStretch(1)
        self.pause_btn = button(tr("Pausar")); self.pause_btn.setCheckable(True)
        self.clear_btn = button(tr("Borrar historial"))
        self.export_btn = button(tr("Exportar CSV…"))
        for b in (self.pause_btn, self.clear_btn, self.export_btn):
            bar.addWidget(b)
        lay.addLayout(bar)

        split = QSplitter(Qt.Horizontal)
        left = QWidget()
        ll = QVBoxLayout(left); ll.setContentsMargins(0, 0, 0, 0)
        ll.addWidget(section_title(tr("Series")))
        self.list = QListWidget()
        self.list.setMaximumWidth(240)
        ll.addWidget(self.list, 1)
        ll.addWidget(label(tr("Marca «Gráfica» en la tabla de\nregistros para añadir series."), "Faint"))
        split.addWidget(left)

        axis = pg.DateAxisItem(orientation="bottom")
        self.plot = pg.PlotWidget(axisItems={"bottom": axis})
        self.plot.showGrid(x=True, y=True, alpha=0.15)
        self.plot.getPlotItem().getViewBox().setBackgroundColor(T.SURFACE)
        self.legend = self.plot.addLegend(offset=(10, 10), labelTextColor=T.TEXT,
                                          brush=pg.mkBrush(self._legend_bg()))
        self.plot.setMouseEnabled(x=True, y=True)
        split.addWidget(self.plot)
        split.setStretchFactor(1, 1)
        lay.addWidget(split, 1)
        self.info = label("", "Faint")
        lay.addWidget(self.info)

        self.list.itemChanged.connect(self._item_toggled)
        self.pause_btn.toggled.connect(self._pause)
        self.clear_btn.clicked.connect(self._clear)
        self.export_btn.clicked.connect(self.export_requested)
        self.split_axes.toggled.connect(self.redraw)
        self.window.currentIndexChanged.connect(self.redraw)
        self._timer = QTimer(self)
        self._timer.timeout.connect(self.redraw)
        self._timer.start(500)
        self._apply_theme()
        T.theme_signals.changed.connect(self._apply_theme)

    @staticmethod
    def _legend_bg() -> QColor:
        c = QColor(T.SURFACE)
        c.setAlpha(215)
        return c

    def _apply_theme(self, *_) -> None:
        """Fondo, ejes, leyenda y colores de las series según el tema activo."""
        self.plot.setBackground(T.SURFACE)
        self.plot.getPlotItem().getViewBox().setBackgroundColor(T.SURFACE)
        for name in ("bottom", "left"):
            ax = self.plot.getAxis(name)
            ax.setPen(pg.mkPen(T.BORDER_STRONG))
            ax.setTextPen(pg.mkPen(T.MUTED))
        self.legend.setBrush(pg.mkBrush(self._legend_bg()))
        self.legend.setPen(pg.mkPen(T.BORDER))
        self.legend.setLabelTextColor(T.TEXT)
        for _sample, lbl in self.legend.items:      # etiquetas ya existentes
            lbl.setText(lbl.text, color=T.TEXT)
        for i in range(self.list.count()):
            it = self.list.item(i)
            key = it.data(Qt.UserRole)
            color = T.CHART_COLORS[i % len(T.CHART_COLORS)]
            self._colors[key] = color
            it.setForeground(QColor(color))
            if key in self._curves:
                self._curves[key].setPen(pg.mkPen(color, width=2))
        self.redraw()

    def set_registers(self, regs: list[RegisterDef]) -> None:
        chartable = [r for r in regs if r.chart and r.poll and r.is_numeric]
        prev_checked = {self.list.item(i).data(Qt.UserRole) for i in range(self.list.count())
                        if self.list.item(i).checkState() == Qt.Checked}
        prev_known = set(self._regs)
        self._regs = {r.key: r for r in chartable}
        self.list.blockSignals(True)
        self.list.clear()
        for curve in self._curves.values():
            self.plot.removeItem(curve)
        self._curves.clear()
        for i, r in enumerate(chartable):
            color = T.CHART_COLORS[i % len(T.CHART_COLORS)]
            self._colors[r.key] = color
            it = QListWidgetItem(f"  {r.name}" + (f" [{r.unit}]" if r.unit else ""))
            it.setData(Qt.UserRole, r.key)
            it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
            checked = r.key in prev_checked or r.key not in prev_known
            it.setCheckState(Qt.Checked if checked else Qt.Unchecked)
            it.setForeground(QColor(color))
            self.list.addItem(it)
            if checked:
                self._add_curve(r)
        self.list.blockSignals(False)
        self.redraw()

    def _add_curve(self, r: RegisterDef) -> None:
        name = r.name + (f" [{r.unit}]" if r.unit else "")
        self._curves[r.key] = self.plot.plot([], [], name=name,
                                             pen=pg.mkPen(self._colors[r.key], width=2))

    def _item_toggled(self, it: QListWidgetItem) -> None:
        key = it.data(Qt.UserRole)
        if it.checkState() == Qt.Checked and key not in self._curves:
            self._add_curve(self._regs[key])
        elif it.checkState() != Qt.Checked and key in self._curves:
            self.plot.removeItem(self._curves.pop(key))
        self.redraw()

    def _pause(self, p: bool) -> None:
        self._paused = p
        self.pause_btn.setText(tr("Reanudar") if p else tr("Pausar"))
        if not p:
            self.redraw()

    def _clear(self) -> None:
        self.history.clear()
        self.redraw()

    def redraw(self, *_) -> None:
        if self._paused or not self.isVisible():
            return
        win = self.window.currentData()
        now = time.time()
        since = now - win if win else None
        norm = self.split_axes.isChecked()
        points = 0
        for key, curve in self._curves.items():
            xs, ys = self.history.series(key, since)
            if norm and ys:
                lo, hi = min(ys), max(ys)
                ys = [50.0 for _ in ys] if hi == lo else [(y - lo) / (hi - lo) * 100 for y in ys]
            curve.setData(xs, ys)
            points += len(xs)
        firsts = [t for t in (self.history.first_time(k) for k in self._curves) if t is not None]
        first = min(firsts, default=None)
        if win:
            start = now - win if first is None else max(now - win, first)
            self.plot.setXRange(start, now + max(1.0, (now - start) * 0.02), padding=0)
        else:
            self.plot.enableAutoRange(axis="x")
        self.plot.enableAutoRange(axis="y")
        self.info.setText(tr("{len} series · {points} puntos visibles · {len2} en memoria · rueda: zoom, arrastrar: desplazar").format(len=len(self._curves), points=points, len2=len(self.history)))

    def showEvent(self, e):
        super().showEvent(e)
        self.redraw()
