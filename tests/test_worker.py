"""Pruebas del worker (hilo) con QCoreApplication: escáner, sondeo, escritura y reconexión."""

import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest
from PySide6.QtCore import QCoreApplication

from modbusdiag.core.registers import default_registers
from modbusdiag.sim import ComApSimulator, LoopbackTransport
from modbusdiag.transport.serial_transport import SerialConfig
from modbusdiag import worker as W

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def app():
    return QCoreApplication.instance() or QCoreApplication([])


def spin(app, cond, timeout=10.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        app.processEvents()
        if cond():
            return True
        time.sleep(0.01)
    return False


class Recorder:
    def __init__(self, w):
        self.states, self.values, self.cycles, self.frames = [], {}, [], []
        self.hits, self.done, self.writes, self.manual, self.stats = [], [], [], [], None
        w.state_changed.connect(lambda s, m: self.states.append((s, m)))
        w.value.connect(lambda pv: self.values.__setitem__(pv.key, pv))
        w.cycle_done.connect(lambda t, v: self.cycles.append(v))
        w.frames.connect(self.frames.extend)
        w.scan_hit.connect(self.hits.append)
        w.scan_done.connect(self.done.append)
        w.write_result.connect(self.writes.append)
        w.manual_result.connect(self.manual.append)
        w.stats.connect(lambda s: setattr(self, "stats", s))

    @property
    def state(self):
        return self.states[-1][0] if self.states else None


def test_scanner_finds_device_and_poll(app):
    sim = ComApSimulator(slave_id=12, seed=3)
    w = W.ModbusWorker(lambda cfg: LoopbackTransport(sim, config=cfg, device_line=(38400, "N")))
    rec = Recorder(w)
    w.start()
    try:
        w.start_scan(W.ScanParams("SIM", [9600, 19200, 38400, 57600], ["N", "E"], [1],
                                  1, 32, timeout_ms=10))
        assert spin(app, lambda: rec.done, 30)
        res = rec.done[0]
        assert res["error"] is None and not res["cancelled"]
        assert [(h.baudrate, h.parity, h.unit) for h in res["hits"]] == [(38400, "N", 12)]
        assert rec.state == W.DISCONNECTED

        regs = default_registers()
        w.set_registers(regs)
        w.connect_device(W.ConnSettings(SerialConfig("SIM", 38400), unit=12, timeout_ms=50,
                                        poll_interval_ms=100, inter_delay_ms=0))
        assert spin(app, lambda: len(rec.cycles) >= 3)
        rpm = rec.values[regs[0].key]
        assert rpm.error is None and 1480 <= rpm.value <= 1520
        hours = rec.values[next(r.key for r in regs if r.address == 8206)]
        assert hours.regs[0] == 0 and hours.value >= 12345
        assert spin(app, lambda: rec.stats and rec.stats["ok"] >= 60)
        assert rec.stats["timeouts"] == 0

        # escritura bloqueada por defecto
        w.write(12, 6, 9000, [77])
        assert spin(app, lambda: rec.writes)
        assert not rec.writes[-1].ok and "bloqueada" in rec.writes[-1].message
        assert sim.writable[9000] == 0
        w.set_writes_enabled(True)
        w.write(12, 16, 9000, [77, 78])
        assert spin(app, lambda: len(rec.writes) == 2)
        assert rec.writes[-1].ok, rec.writes[-1].message
        assert sim.writable[9001] == 78

        # lectura manual con cantidad incorrecta -> excepción 02 del "ComAp"
        w.manual_read(12, 3, 8206, 1)
        assert spin(app, lambda: rec.manual)
        assert "02h" in rec.manual[0].error
    finally:
        w.shutdown()


def test_scan_cancel(app):
    w = W.ModbusWorker(lambda cfg: LoopbackTransport(None, config=cfg))
    rec = Recorder(w)
    w.start()
    try:
        w.start_scan(W.ScanParams("SIM", [9600, 19200], ["N", "E", "O"], [1, 2], 1, 247, timeout_ms=20))
        time.sleep(0.3)
        w.cancel_scan()
        assert spin(app, lambda: rec.done, 5)
        assert rec.done[0]["cancelled"] and rec.done[0]["probes"] < 100
    finally:
        w.shutdown()


@pytest.mark.skipif(not shutil.which("socat") or sys.platform == "win32", reason="requiere socat")
def test_real_serial_with_reconnect(app, tmp_path):
    a, b = str(tmp_path / "ttyA"), str(tmp_path / "ttyB")

    def start_socat():
        p = subprocess.Popen(["socat", f"pty,raw,echo=0,link={a}", f"pty,raw,echo=0,link={b}"],
                             stderr=subprocess.DEVNULL)
        assert spin(app, lambda: os.path.exists(a) and os.path.exists(b), 5)
        sim = subprocess.Popen([sys.executable, str(ROOT / "tools" / "simulator.py"),
                                "--port", b, "--baud", "19200", "--slave", "3", "--echo"],
                               stdout=subprocess.DEVNULL)
        time.sleep(0.5)
        return p, sim

    socat, sim = start_socat()
    w = W.ModbusWorker()
    rec = Recorder(w)
    w.start()
    try:
        regs = default_registers()[:4]
        w.set_registers(regs)
        w.connect_device(W.ConnSettings(SerialConfig(a, 19200), unit=3, timeout_ms=300,
                                        poll_interval_ms=200))
        assert spin(app, lambda: len(rec.cycles) >= 2), rec.states
        assert rec.values[regs[0].key].error is None
        assert any(f.direction == "RX" and f.crc_ok for f in rec.frames)
        assert spin(app, lambda: rec.stats and rec.stats["echoes"] > 0)   # eco filtrado

        # el "adaptador USB" desaparece
        sim.kill(); socat.kill(); socat.wait(); sim.wait()
        assert spin(app, lambda: rec.state == W.RECONNECTING, 10), rec.states
        # vuelve a aparecer
        socat, sim = start_socat()
        n = len(rec.cycles)
        assert spin(app, lambda: rec.state == W.CONNECTED and len(rec.cycles) > n + 1, 15), rec.states
    finally:
        w.shutdown()
        sim.kill(); socat.kill()
