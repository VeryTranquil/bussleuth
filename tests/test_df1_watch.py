"""Variables vigiladas en modo DF1: direcciones, valores desde el tráfico e interfaz."""

import struct
import time

import pytest
from PySide6.QtCore import QSettings, Qt
from PySide6.QtWidgets import QApplication

from modbusdiag.df1 import demo
from modbusdiag.df1.analyzer import Df1Analyzer
from modbusdiag.df1.pccc import TypedAddress
from modbusdiag.df1.watch import (Observation, WatchVar, evaluate, parse_address, seen_addresses,
                                  vars_from_json, vars_to_json)


@pytest.fixture(scope="module")
def demo_obs(tmp_path_factory):
    p = tmp_path_factory.mktemp("w") / "demo.pcap"
    demo.write_df1_tcp_capture(p)
    a = Df1Analyzer()
    a.load_capture(p)
    return a.observations


@pytest.mark.parametrize("text,canon", [("n7:0", "N7:0"), ("T4:0.acc", "T4:0.ACC"), ("T4:0.2", "T4:0.ACC"),
                                        ("C5:1.DN", "C5:1.DN"), ("B3/17", "B3:1/1"), ("I:1/3", "I:1/3"),
                                        ("O:0", "O:0"), ("F8:12", "F8:12")])
def test_parse_address(text, canon):
    assert parse_address(text).text() == canon


@pytest.mark.parametrize("bad", ["N7", "X3:0", "N7:0.ACC", "B3:0/16", "F8:0/1", "T4:0.FOO", ""])
def test_parse_address_errors(bad):
    with pytest.raises(ValueError):
        parse_address(bad)


def test_values_from_demo_traffic(demo_obs):
    vs = [WatchVar("N7:0"), WatchVar("N7:10"), WatchVar("F8:1", unit="°C"), WatchVar("T4:0.ACC"),
          WatchVar("T4:0.DN"), WatchVar("T4:0"), WatchVar("B3:0/4"), WatchVar("B3:0/2"), WatchVar("N9:0"),
          WatchVar("N7:3", divisor=10), WatchVar("F8:0", decimals=1)]
    st = {s.var.address: s for s in evaluate(vs, demo_obs)}
    assert st["N7:0"].text() == "130" and (st["N7:0"].vmin, st["N7:0"].vmax, st["N7:0"].count) == (125, 130, 7)
    assert st["N7:10"].text() == "500" and st["N7:10"].source == "escritura"
    assert st["F8:1"].text() == "-0.500"
    assert st["T4:0.ACC"].text() == "37" and st["T4:0.DN"].text() == "ON"
    assert st["T4:0"].text() == "ACC 37  /  PRE 100" and st["T4:0"].flags() == "EN TT DN"
    assert st["B3:0/4"].text() == "ON" and st["B3:0/2"].text() == "OFF"
    assert st["N9:0"].ts is None and st["N9:0"].text() == "—"           # nunca vista
    assert st["N7:3"].text() == "411.2" and st["F8:0"].text() == "23.8"
    seen = dict(seen_addresses(demo_obs))
    assert seen["N7:0"] == 7 and seen["T4:0"] == 1 and "N9:0" not in seen


def test_masked_write_and_subelement_reads():
    a_bits = TypedAddress(2, 3, "B", 0, 0)
    obs = [Observation(1.0, a_bits, struct.pack("<H", 0x0000), "lectura"),
           Observation(2.0, a_bits, struct.pack("<H", 0x0020), "escritura", mask=struct.pack("<H", 0x0020))]
    st = evaluate([WatchVar("B3:0/5"), WatchVar("B3:0/1"), WatchVar("B3:0")], obs)
    assert st[0].text() == "ON" and st[0].source == "escritura"
    assert st[1].text() == "OFF" and st[1].source == "lectura"      # la máscara no tocó el bit 1
    assert st[2].source == "lectura"                                # palabra no escrita entera
    # lectura de subelemento: T4:2.PRE y .ACC (2 palabras desde la palabra 1)
    t = TypedAddress(4, 4, "T", 2, 1)
    st = evaluate([WatchVar("T4:2.PRE"), WatchVar("T4:2.ACC"), WatchVar("T4:2.DN")],
                  [Observation(1.0, t, struct.pack("<2h", 300, 120), "lectura")])
    assert [s.text() for s in st] == ["300", "120", "—"]


def test_json_roundtrip():
    vs = [WatchVar("N7:0", "Nivel", "%", 10, 1), WatchVar("T4:0.DN")]
    back = vars_from_json(vars_to_json(vs))
    assert [v.to_dict() for v in back] == [v.to_dict() for v in vs]
    with pytest.raises(ValueError, match="n.º 1"):
        vars_from_json('{"variables": [{"address": "X9"}]}')


def test_watch_panel_ui(tmp_path):
    from PySide6.QtTest import QTest
    from modbusdiag.ui.df1_view import Df1Workspace
    from modbusdiag.ui.df1_watch import VarDialog
    app = QApplication.instance()
    QSettings().remove("df1/watch")
    p = tmp_path / "demo.pcap"
    demo.write_df1_tcp_capture(p)
    w = Df1Workspace()
    w.resize(1300, 800)
    w.show()
    assert w.open_file(str(p))
    panel = w.watch
    assert w.result_tabs.currentWidget() is panel
    assert panel.empty.isVisibleTo(w) and panel.seen.count() >= 15
    # doble clic en una detectada -> se vigila
    item = next(panel.seen.item(i) for i in range(panel.seen.count()) if panel.seen.item(i).data(Qt.UserRole) == "N7:0")
    panel.seen.itemDoubleClicked.emit(item)
    panel._watch_addresses(["T4:0", "N9:0"])
    app.processEvents()
    assert [c.value.text() for c in panel._cards] == ["130", "ACC 37  /  PRE 100", "no vista"]
    assert "7 veces" in panel._cards[0].meta.text() and "lectura" in panel._cards[0].meta.text()
    assert "EN TT DN" in panel._cards[1].meta.text()
    assert "N7:0" in QSettings().value("df1/watch")                     # se recuerda
    # Supr sobre una tarjeta: deja de vigilarla
    panel._cards[2].setFocus()
    QTest.keyClick(panel._cards[2], Qt.Key_Delete)
    app.processEvents()
    assert [v.address for v in panel.vars] == ["N7:0", "T4:0"]
    # el diálogo valida la dirección
    d = VarDialog(None, w)
    d.address.setText("T4:0.ACC")
    assert "Archivo T4" in d.preview.text()
    d.address.setText("N7:0.ACC")
    assert "solo vale" in d.preview.text()
    d.close()
    # al cerrar el análisis las variables se conservan
    w.clear()
    assert w.pages.currentIndex() == 0 and len(panel.vars) == 2
    w.close()
    QSettings().remove("df1/watch")
