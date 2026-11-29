"""Modbus TCP y RTU sobre TCP con sockets reales contra el simulador."""

import socket
import struct
import time

import pytest
from PySide6.QtCore import QCoreApplication

from modbusdiag import worker as W
from modbusdiag.core.client import ModbusClient
from modbusdiag.core.errors import ModbusInvalidResponse, ModbusTimeout, TransportError
from modbusdiag.core.framer import MbapFramer
from modbusdiag.core.profiles import template_hg702
from modbusdiag.core.stats import diagnose
from modbusdiag.sim import ModbusTcpServer, make_hg702_simulator
from modbusdiag.transport import TcpConfig, TcpTransport


@pytest.fixture(params=["mbap", "rtu"])
def server(request):
    srv = ModbusTcpServer(make_hg702_simulator(seed=1), framing=request.param)
    yield srv
    srv.close()


def test_read_whole_hg702_profile_over_tcp(server):
    tr = TcpTransport(TcpConfig("127.0.0.1", server.port, server.framing))
    tr.open()
    c = ModbusClient(tr); c.timeout = 0.5
    for r in template_hg702().resolved_registers()[0]:
        v = r.value(c.read(2, r.function, r.address, r.count))
        if r.name == "pH":
            assert 7.0 < v < 7.5
    assert c.stats.ok == 15 and c.stats.timeouts == 0
    with pytest.raises(ModbusTimeout):          # Unit ID que no existe: el servidor calla
        c.read(9, 4, 0, 2)
    tr.close()


def test_mbap_strict_validation():
    f = MbapFramer()
    req = f.encode(2, bytes.fromhex("0400000002"))
    assert req[:7] == struct.pack(">HHHB", 1, 0, 6, 2)
    good = struct.pack(">HHHB", 1, 0, 7, 2) + bytes.fromhex("0404 3F59999A")
    assert f.extract(good, 2, 4).frame == good
    stale = struct.pack(">HHHB", 7, 0, 7, 2) + bytes.fromhex("0404 3F59999A")
    assert any("transacción 7" in r for r in f.extract(stale, 2, 4).reasons)
    other = struct.pack(">HHHB", 1, 0, 7, 5) + bytes.fromhex("0404 3F59999A")
    assert f.extract(other, 2, 4).other_slave == 5
    short = good[:-1]
    assert any("longitud MBAP" in r for r in f.extract(short, 2, 4).reasons)


def test_tcp_connection_errors():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]; s.close()
    with pytest.raises(TransportError, match="rechazó la conexión"):
        TcpTransport(TcpConfig("127.0.0.1", port)).open()
    with pytest.raises(TransportError, match="IP / host"):
        TcpTransport(TcpConfig("")).open()


def test_peer_close_is_transport_error():
    srv = ModbusTcpServer(make_hg702_simulator(seed=2))
    tr = TcpTransport(TcpConfig("127.0.0.1", srv.port)); tr.open()
    c = ModbusClient(tr); c.timeout = 0.3
    c.read(2, 4, 0, 2)
    srv.close()
    time.sleep(0.3)
    with pytest.raises(TransportError):
        for _ in range(3):
            c.read(2, 4, 0, 2)


def test_tcp_hint_does_not_talk_about_ab_wires():
    s = {"requests": 5, "ok": 0, "timeouts": 5, "crc_errors": 0, "exceptions": {}, "exceptions_total": 0,
         "invalid": 0, "wrong_slave": {}, "echoes": 0, "transport_errors": 0, "lat_max": None,
         "garbage": [], "link": "tcp"}
    hint = diagnose(s)[0]
    assert "TCP" in hint.title and "A/B" not in hint.detail


# -- worker ---------------------------------------------------------------------------------------
@pytest.fixture(scope="module")
def app():
    return QCoreApplication.instance()


def spin(app, cond, timeout=10.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        app.processEvents()
        if cond():
            return True
        time.sleep(0.01)
    return False


def test_worker_tcp_poll_scan_and_reconnect(app):
    srv = ModbusTcpServer(make_hg702_simulator(seed=3))
    port = srv.port
    w = W.ModbusWorker()        # fábrica real: make_transport
    values, states, rows, done = {}, [], [], []
    w.value.connect(lambda pv: values.__setitem__(pv.key, pv))
    w.state_changed.connect(lambda st, m: states.append(st))
    w.scan_row.connect(rows.append)
    w.scan_done.connect(done.append)
    w.start()
    try:
        p = template_hg702()
        regs = p.resolved_registers()[0]
        w.set_registers(regs)
        cfg = TcpConfig("127.0.0.1", port)
        w.connect_device(W.ConnSettings(unit=2, timeout_ms=300, poll_interval_ms=200, link="tcp", tcp=cfg))
        assert spin(app, lambda: len(values) == len(regs) and all(v.error is None for v in values.values()))

        # escáner de Unit ID por TCP (reutiliza la conexión)
        w.start_scan(W.ScanParams("", [], [], [], 1, 4, function=4, count=2, timeout_ms=150,
                                  stop_on_first=False, tcp=cfg, addresses=[(0, "")]))
        assert spin(app, lambda: done)
        assert [(r.unit, r.status) for r in rows] == [(1, "timeout"), (2, "ok"), (3, "timeout"), (4, "timeout")]
        assert states[-1] == W.CONNECTED

        # el servidor se cae y vuelve en el mismo puerto
        srv.close()
        assert spin(app, lambda: states[-1] == W.RECONNECTING), states
        srv = ModbusTcpServer(make_hg702_simulator(seed=4), port=port)
        values.clear()
        assert spin(app, lambda: states[-1] == W.CONNECTED and len(values) == len(regs), 15), states
    finally:
        w.shutdown()
        srv.close()
