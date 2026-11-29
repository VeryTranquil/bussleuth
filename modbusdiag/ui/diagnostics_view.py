"""Estadísticas de diagnóstico y pistas de causa probable."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QFrame, QGridLayout, QHBoxLayout, QScrollArea, QVBoxLayout, QWidget)

from ..core.pdu import DEVICE_ID_OBJECTS, exception_text
from ..core.stats import diagnose
from . import theme as T
from .widgets import HintCard, StatTile, button, label, section_title
from ..i18n import tr


def _ms(v):
    return "—" if v is None else f"{v * 1000:.0f} ms"


class DiagnosticsView(QWidget):
    reset_requested = Signal()
    identify_requested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._last_hints = None
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 8, 0, 0)
        scroll = QScrollArea(); scroll.setWidgetResizable(True)
        inner = QWidget()
        lay = QVBoxLayout(inner)
        lay.setContentsMargins(0, 0, 8, 0)
        lay.setSpacing(12)
        scroll.setWidget(inner)
        outer.addWidget(scroll)

        ident = QFrame(); ident.setObjectName("Panel")
        il = QHBoxLayout(ident); il.setContentsMargins(14, 10, 14, 10)
        col = QVBoxLayout(); col.setSpacing(2)
        col.addWidget(section_title(tr("Identificación del dispositivo · FC 43/14")))
        self.ident_text = label(tr("Pulsa «Identificar» con el equipo conectado. No todos los equipos lo admiten."), "Muted", wrap=True)
        self.ident_text.setTextInteractionFlags(Qt.TextSelectableByMouse)
        col.addWidget(self.ident_text)
        il.addLayout(col, 1)
        self.ident_btn = button(tr("Identificar"))
        self.ident_btn.setEnabled(False)
        self.ident_btn.clicked.connect(self.identify_requested)
        il.addWidget(self.ident_btn, 0, Qt.AlignTop)
        lay.addWidget(ident)

        head = QHBoxLayout()
        head.addWidget(section_title(tr("Contadores")))
        head.addStretch(1)
        self.reset_btn = button(tr("Reiniciar contadores"))
        self.reset_btn.clicked.connect(self.reset_requested)
        head.addWidget(self.reset_btn)
        lay.addLayout(head)

        grid = QGridLayout()
        grid.setSpacing(10)
        self.t_req = StatTile(tr("Peticiones"))
        self.t_ok = StatTile("OK", "ok")
        self.t_rate = StatTile(tr("Éxito"), "accent")
        self.t_to = StatTile("Timeouts", "warn", tr("Sin respuesta en el tiempo de espera"))
        self.t_crc = StatTile(tr("CRC malo / ruido"), "error", tr("Tramas recibidas que no son respuesta: CRC incorrecto"))
        self.t_exc = StatTile(tr("Excepciones"), "warn", tr("El esclavo respondió con un código de excepción Modbus"))
        self.t_inv = StatTile(tr("Tramas no válidas"), "error", tr("ID, función o longitud no coinciden con la petición"))
        self.t_ws = StatTile(tr("Otro Slave ID"), "warn", tr("Respondió un esclavo distinto al consultado"))
        self.t_lat = StatTile(tr("Latencia media"))
        self.t_latmm = StatTile(tr("Latencia mín / máx"))
        self.t_echo = StatTile(tr("Ecos filtrados"), "info")
        self.t_bytes = StatTile(tr("Bytes TX / RX"))
        tiles = [self.t_req, self.t_ok, self.t_rate, self.t_lat, self.t_to, self.t_crc, self.t_exc, self.t_inv,
                 self.t_ws, self.t_echo, self.t_latmm, self.t_bytes]
        for i, t in enumerate(tiles):
            grid.addWidget(t, i // 4, i % 4)
        lay.addLayout(grid)

        self.recent_label = section_title(tr("Últimas 50 peticiones"))
        lay.addWidget(self.recent_label)
        self.recent = label("", wrap=True)
        self.recent.setFont(T.mono_font(11))
        self.recent.setTextFormat(Qt.RichText)
        lay.addWidget(self.recent)

        self.exc_label = label("", "Muted", wrap=True)
        lay.addWidget(self.exc_label)

        lay.addWidget(section_title(tr("Causa probable")))
        self.hints_box = QVBoxLayout()
        self.hints_box.setSpacing(8)
        lay.addLayout(self.hints_box)
        lay.addStretch(1)
        self._last_stats = None
        self.update_stats(None)
        T.theme_signals.changed.connect(self._on_theme)

    def _on_theme(self, _name: str) -> None:
        self._last_hints = None          # recrear las tarjetas de pistas con el tema nuevo
        self.update_stats(self._last_stats)

    def set_connected(self, connected: bool) -> None:
        self.ident_btn.setEnabled(connected)

    def show_identification(self, res: dict) -> None:
        if res.get("error"):
            self.ident_text.setText(res["error"])
            T.set_tone(self.ident_text, "warn")
            return
        objs = res.get("objects", {})
        if not objs:
            self.ident_text.setText(tr("El equipo respondió sin datos de identificación."))
            T.set_tone(self.ident_text, "warn")
            return
        lines = [f"<b>{DEVICE_ID_OBJECTS.get(k) or tr("Objeto {k:02X}h").format(k=k)}:</b> {v}" for k, v in sorted(objs.items())]
        self.ident_text.setText(f"Slave {res.get('unit', '?')} · " + tr(" &nbsp;·&nbsp; ").join(lines))
        T.set_tone(self.ident_text, "text")

    def update_stats(self, s: dict | None) -> None:
        if s is None:
            s = {"requests": 0, "ok": 0, "timeouts": 0, "crc_errors": 0, "exceptions": {},
                 "exceptions_total": 0, "invalid": 0, "wrong_slave": {}, "echoes": 0,
                 "transport_errors": 0, "bytes_tx": 0, "bytes_rx": 0, "lat_avg": None,
                 "lat_min": None, "lat_max": None, "recent": [], "garbage": [],
                 "consecutive_timeouts": 0, "last_error": ""}
        done = s["ok"] + s["timeouts"] + s["crc_errors"] + s["exceptions_total"] + s["invalid"] + \
            sum(s["wrong_slave"].values())
        self.t_req.set(str(s["requests"]), tr("{s_transport_errors} fallos de puerto").format(s_transport_errors=s['transport_errors']) if s["transport_errors"] else "")
        self.t_ok.set(str(s["ok"]))
        self.t_rate.set(f"{s['ok'] / done:.1%}" if done else "—")
        self.t_to.set(str(s["timeouts"]), tr("{n} seguidos").format(n=s['consecutive_timeouts']) if s["consecutive_timeouts"] else "",
                      s["timeouts"] > 0)
        sub = []
        if s.get("plausible_crc"):
            sub.append(tr("{s_plausible_crc} con ID/función correctos").format(s_plausible_crc=s['plausible_crc']))
        if s.get("swapped_crc"):
            sub.append(tr("{s_swapped_crc} con CRC invertido").format(s_swapped_crc=s['swapped_crc']))
        self.t_crc.set(str(s["crc_errors"]), " · ".join(sub), s["crc_errors"] > 0)
        self.t_exc.set(str(s["exceptions_total"]), highlight=s["exceptions_total"] > 0)
        self.t_inv.set(str(s["invalid"]), highlight=s["invalid"] > 0)
        ws = sum(s["wrong_slave"].values())
        self.t_ws.set(str(ws), ", ".join(f"ID {k}" for k in s["wrong_slave"]), ws > 0)
        self.t_echo.set(str(s["echoes"]), tr("{get} bytes de ruido descartados").format(get=s.get('junk_bytes', 0))
                        if s.get("junk_bytes") else "", s["echoes"] > 0)
        self.t_lat.set(_ms(s["lat_avg"]))
        self.t_latmm.set(f"{_ms(s['lat_min'])} / {_ms(s['lat_max'])}" if s["lat_min"] is not None else "—")
        self.t_bytes.set(f"{s['bytes_tx']} / {s['bytes_rx']}")

        self._last_stats = s
        colors = {"ok": T.OK, "timeout": T.WARN, "crc": T.ERROR, "exception": T.CHART_COLORS[2],
                  "invalid": T.ERROR, "wrong_slave": T.WARN, "transport": T.ERROR}
        self.recent.setText("".join(f'<span style="color:{colors.get(o, T.FAINT)}">■</span>'
                                    for o in s["recent"]) or f'<span style="color:{T.FAINT}">—</span>')
        self.recent.setToolTip(tr("Verde: OK · Ámbar: timeout · Naranja: excepción · Rojo: CRC/inválida/puerto"))
        if s["exceptions"]:
            self.exc_label.setText(tr("Excepciones: ") + " · ".join(
                f"{c:02X}h {exception_text(c)} ×{n}" for c, n in sorted(s["exceptions"].items())))
        else:
            self.exc_label.setText("")

        hints = diagnose(s, s.get("timeout_s"))
        sig = [(h.level, h.title, h.detail) for h in hints]
        if sig != self._last_hints:
            self._last_hints = sig
            while self.hints_box.count():
                w = self.hints_box.takeAt(0).widget()
                if w:
                    w.hide()              # fuera de la vista ya, sin esperar al borrado diferido
                    w.setParent(None)
                    w.deleteLater()
            for h in hints:
                self.hints_box.addWidget(HintCard(h.level, h.title, h.detail))
