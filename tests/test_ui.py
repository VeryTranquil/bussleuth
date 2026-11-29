"""Prueba de humo de la interfaz completa (offscreen) contra el simulador en memoria."""

import os
import time

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QSettings  # noqa: E402
from PySide6.QtWidgets import QApplication, QMessageBox  # noqa: E402

from modbusdiag import worker as W  # noqa: E402
from modbusdiag.sim import ComApSimulator, LoopbackTransport  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    QApplication.setOrganizationName("ModbusDiagPytest")
    QApplication.setApplicationName("ModbusDiagPytest")
    app = QApplication.instance() or QApplication([])
    QSettings().clear()
    from modbusdiag.ui.theme import apply_theme
    apply_theme(app)
    return app


def spin(app, cond, timeout=8.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        app.processEvents()
        if cond():
            return True
        time.sleep(0.01)
    return False


def test_full_ui_flow(qapp, monkeypatch, tmp_path):
    monkeypatch.setattr("modbusdiag.ui.main_window.data_dir", lambda: tmp_path)
    answers = {"warning": QMessageBox.No}
    monkeypatch.setattr(QMessageBox, "warning", staticmethod(lambda *a, **k: answers["warning"]))
    monkeypatch.setattr(QMessageBox, "question", staticmethod(lambda *a, **k: QMessageBox.Yes))
    monkeypatch.setattr(QMessageBox, "information", staticmethod(lambda *a, **k: QMessageBox.Ok))

    sim = ComApSimulator(slave_id=9, seed=1)
    from modbusdiag.ui.main_window import MainWindow
    w = MainWindow(lambda: W.ModbusWorker(lambda cfg: LoopbackTransport(sim, config=cfg,
                                                                      device_line=(19200, "N"))))
    w.show()
    try:
        # escáner -> aplicar -> conectar
        w.conn.port.setEditText("SIM")
        w.scanner.port_scan.id_to.setValue(10)
        w.scanner.port_scan.timeout.setValue(30)
        w.scanner.port_scan.stop_first.setChecked(True)
        w.scanner.port_scan.start_btn.click()
        assert spin(qapp, lambda: w.scanner.port_scan.apply_btn.isEnabled())
        w.scanner.port_scan.apply_btn.click()
        s = w.conn.settings()
        assert (s.serial.baudrate, s.unit) == (19200, 9)
        w.conn.interval.setValue(200)
        w.conn.connect_btn.click()
        assert spin(qapp, lambda: w._state == W.CONNECTED)
        rpm_key = w.regs.registers()[0].key
        assert spin(qapp, lambda: w.live._cards[rpm_key].value.text().isdigit())
        assert spin(qapp, lambda: w.history.series(rpm_key)[0])
        assert w.frames.model.rowCount() > 0

        # interruptor de escritura: si el usuario dice "No", sigue bloqueado
        w.conn.write_switch.click()
        assert not w.conn.write_switch.isChecked() and not w.regs.w_btn.isEnabled()
        answers["warning"] = QMessageBox.Yes
        w.conn.write_switch.click()
        assert w.conn.write_switch.isChecked() and w.regs.w_btn.isEnabled()
        w.regs.w_addr.setValue(9004); w.regs.w_values.setText("0x10")
        w.regs.w_btn.click()
        assert spin(qapp, lambda: sim.writable[9004] == 16)

        # al desconectar, el interruptor vuelve a bloqueado
        w.conn.connect_btn.click()
        assert spin(qapp, lambda: w._state == W.DISCONNECTED)
        assert not w.conn.write_switch.isChecked()
        assert (tmp_path / "profiles").is_dir() and len(w.store.names()) == 3
    finally:
        w.close()


def test_hg702_profile_end_to_end(qapp, monkeypatch, tmp_path):
    """Regresión: conectar / leer todo deben usar las direcciones traducidas (30000 → 0)."""
    from modbusdiag.sim import make_hg702_simulator
    monkeypatch.setattr("modbusdiag.ui.main_window.data_dir", lambda: tmp_path)
    monkeypatch.setattr(QMessageBox, "warning", staticmethod(lambda *a, **k: QMessageBox.No))
    sim = make_hg702_simulator(seed=7)
    from modbusdiag.ui.main_window import MainWindow
    w = MainWindow(lambda: W.ModbusWorker(lambda cfg: LoopbackTransport(sim, config=cfg,
                                                                      device_line=(19200, "E"))))
    w.show()
    try:
        w._switch_profile("HYDROGUARD HG-702")
        assert w.profile_combo.currentText() == "HYDROGUARD HG-702"
        s = w.conn.settings()
        assert (s.serial.baudrate, s.serial.parity, s.serial.stopbits, s.unit) == (19200, "E", 2, 2)
        w.conn.port.setEditText("SIM")
        w.conn.interval.setValue(200)
        w.conn.connect_btn.click()
        regs = w.profile.registers
        assert spin(qapp, lambda: all(k in w.live._cards for k in (r.key for r in regs)) and
                    w.worker.diag.snapshot()["ok"] >= len(regs))
        snap = w.worker.diag.snapshot()
        assert snap["exceptions_total"] == 0, snap["exceptions"]
        ph = next(r for r in regs if r.name == "pH")
        assert spin(qapp, lambda: w.live._cards[ph.key].value.text().startswith("7."))
        w.readall_btn.click()
        w.regs.table.selectRow(0)
        w.regs.read_btn.click()
        spin(qapp, lambda: False, 0.5)
        assert w.worker.diag.snapshot()["exceptions_total"] == 0

        # escritura sobre un registro de solo lectura: rechazada antes de enviar nada
        monkeypatch.setattr(QMessageBox, "warning", staticmethod(lambda *a, **k: QMessageBox.Yes))
        w.conn.write_switch.click()
        w.regs.w_func.setCurrentIndex(w.regs.w_func.findData(6))
        w.regs.w_addr.setValue(1)                # = 40001 «Intervalo de medición» (solo lectura)
        w.regs.w_values.setText("5")
        w.regs.w_btn.click()
        assert "solo lectura" in w.regs.w_status.text()
        spin(qapp, lambda: False, 0.3)
        assert sim.holding[1] == 10
    finally:
        w.close()


def test_shortcuts_and_theme_switch(qapp, monkeypatch, tmp_path):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from modbusdiag.ui import theme as T
    monkeypatch.setattr("modbusdiag.ui.main_window.data_dir", lambda: tmp_path)
    monkeypatch.setattr(QMessageBox, "question", staticmethod(lambda *a, **k: QMessageBox.Yes))
    from modbusdiag.ui.main_window import MainWindow
    w = MainWindow(lambda: W.ModbusWorker(lambda cfg: LoopbackTransport(None, config=cfg)))
    w.show(); w.activateWindow(); qapp.processEvents()
    try:
        # Supr elimina el registro seleccionado (con confirmación)
        w.tabs.setCurrentWidget(w.regs)
        n = len(w.regs.registers())
        w.regs.table.setFocus(); w.regs.table.selectRow(0); qapp.processEvents()
        QTest.keyClick(w.regs.table, Qt.Key_Delete)
        assert len(w.regs.registers()) == n - 1
        assert len(w.profile.registers) == n - 1          # y se guarda en el perfil

        # Ctrl+C copia las filas seleccionadas
        w.regs.table.selectRow(0)
        QTest.keyClick(w.regs.table, Qt.Key_C, Qt.ControlModifier)
        assert QApplication.clipboard().text().startswith("Nombre\tSlave")

        # Ctrl+3 cambia de pestaña
        QTest.keyClick(w, Qt.Key_3, Qt.ControlModifier)
        assert w.tabs.currentWidget() is w.charts

        # Ctrl+T recorre los temas en caliente y vuelve al inicial
        start = T.current
        seen = []
        for _ in range(len(T.THEMES)):
            QTest.keyClick(w, Qt.Key_T, Qt.ControlModifier)
            seen.append(T.current)
            assert T.tone_color("accent") == T.THEMES[T.current]["ACCENT"]
            assert T.THEMES[T.current]["SURFACE"] in qapp.styleSheet()
            assert T.THEMES[T.current]["label"] in w.theme_btn.text()
        assert seen[-1] == start and set(seen) == set(T.THEMES)
    finally:
        w.close()


def test_mode_selector(qapp, monkeypatch, tmp_path):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    monkeypatch.setattr("modbusdiag.ui.main_window.data_dir", lambda: tmp_path)
    answer = {"v": QMessageBox.No}
    monkeypatch.setattr(QMessageBox, "question", staticmethod(lambda *a, **k: answer["v"]))
    sim = ComApSimulator(slave_id=1, seed=1)
    from modbusdiag.ui.main_window import MainWindow
    QSettings().setValue("ui/mode", "rtu")
    w = MainWindow(lambda: W.ModbusWorker(lambda cfg: LoopbackTransport(sim, config=cfg)))
    w.show(); w.activateWindow(); qapp.processEvents()
    try:
        assert w.mode == "rtu" and w.stack.currentWidget() is not w.df1 and not w.conn.is_tcp
        # Modbus TCP: el panel lateral pasa a IP/puerto
        w.mode_sel.button("tcp").click()
        assert w.mode == "tcp" and w.conn.is_tcp and w.conn.tcp_box.isVisibleTo(w)
        # DF1: espacio propio, sin pestañas ni perfiles de Modbus
        w.mode_sel.button("df1").click()
        assert w.mode == "df1" and w.stack.currentWidget() is w.df1
        assert not w.tabs.isVisible() and not w.profile_combo.isVisible() and w.df1.sidebar.isVisible()
        assert "DF1" in w.windowTitle()
        # con Modbus conectado, cambiar de modo pide confirmación
        QTest.keyClick(w, Qt.Key_1, Qt.AltModifier)
        assert w.mode == "rtu"
        w.conn.port.setEditText("SIM")
        w.conn.connect_btn.click()
        assert spin(qapp, lambda: w._state == W.CONNECTED)
        w.mode_sel.button("df1").click()                 # el usuario dice «No»
        assert w.mode == "rtu" and w.mode_sel.current() == "rtu" and w._state == W.CONNECTED
        answer["v"] = QMessageBox.Yes
        QTest.keyClick(w, Qt.Key_3, Qt.AltModifier)      # ahora «Sí»: desconecta y cambia
        assert w.mode == "df1"
        assert spin(qapp, lambda: w._state == W.DISCONNECTED)
    finally:
        w.close()
    assert QSettings().value("ui/mode") == "df1"         # se recuerda el modo


def test_demo_port_and_about(qapp, monkeypatch, tmp_path):
    """El puerto DEMO conecta con equipos simulados; «Acerca de» se abre sin errores."""
    import time
    from modbusdiag.ui.about import AboutDialog, diagnostic_info
    monkeypatch.setattr("modbusdiag.ui.main_window.data_dir", lambda: tmp_path)
    from modbusdiag.ui.main_window import MainWindow
    w = MainWindow()
    w.show(); qapp.processEvents()
    try:
        w._start_demo()
        assert "SDM630" in w.profile.name
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline and w._state != W.CONNECTED:
            qapp.processEvents(); time.sleep(0.02)
        assert w._state == W.CONNECTED
        dlg = AboutDialog(w)
        assert "BusSleuth" in dlg.windowTitle()
        dlg.close()
        assert "BusSleuth" in diagnostic_info()
    finally:
        w.close()


def test_translations_complete():
    import json
    import sys
    from pathlib import Path
    root = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(root / "tools"))
    import i18n_keys
    assert i18n_keys.check("en") == []
    json.loads((root / "modbusdiag" / "locales" / "en.json").read_text(encoding="utf-8"))


def test_legacy_migration(qapp, tmp_path, monkeypatch):
    """Los ajustes de «Modbus Diag» pasan a BusSleuth en el primer arranque."""
    from PySide6.QtCore import QSettings
    from modbusdiag import app as A, branding
    monkeypatch.setattr(branding, "LEGACY_APP_ID", "ModbusDiagPytestLegacy")
    old = QSettings("ModbusDiagPytestLegacy", "ModbusDiagPytestLegacy")
    old.setValue("ui/theme", "tokyo"); old.sync()
    new = QSettings(); new.clear()
    A._migrate_legacy_data()
    assert QSettings().value("ui/theme") == "tokyo"
    assert QSettings().value("migration/legacy_done", False, bool)
    old.clear(); QSettings().clear()
