"""HG-702: validación estricta, direccionamiento, escáner por combinación y modo solo escucha."""

import time

import pytest
from PySide6.QtCore import QCoreApplication

from modbusdiag import worker as W
from modbusdiag.core.client import ModbusClient
from modbusdiag.core.crc import append_crc
from modbusdiag.core.errors import ModbusCrcError, ModbusExceptionResponse, ModbusInvalidResponse
from modbusdiag.core.framer import describe_frame, extract_response, split_frames
from modbusdiag.core.profiles import ProfileStore, template_comap, template_generic, template_hg702
from modbusdiag.sim import LoopbackTransport, make_hg702_simulator
from modbusdiag.transport.serial_transport import SerialConfig

RESP = append_crc(bytes.fromhex("020404" "3F59999A"))       # Slave 2, FC04, 2 registros


# -- validación estricta ------------------------------------------------------------------
def test_strict_validation():
    assert extract_response(RESP, 2, 4).frame == RESP
    junk = extract_response(b"\x00" + RESP + b"\xff", 2, 4)
    assert junk.frame == RESP and junk.prefix == b"\x00" and junk.suffix == b"\xff"
    bad = bytearray(RESP); bad[4] ^= 0x10
    chk = extract_response(bytes(bad), 2, 4)
    assert chk.frame is None and chk.crc_bad and chk.plausible
    assert any("CRC recibido" in r for r in chk.reasons)
    swapped = RESP[:-2] + bytes((RESP[-1], RESP[-2]))
    assert extract_response(swapped, 2, 4).crc_swapped
    other = append_crc(bytes.fromhex("050404" "3F59999A"))
    assert extract_response(other, 2, 4).other_slave == 5
    wrong_func = append_crc(bytes.fromhex("020304" "3F59999A"))
    chk = extract_response(wrong_func, 2, 4)
    assert chk.frame is None and any("función 03h" in r for r in chk.reasons)
    seven = bytes.fromhex("02 04 02 00 01 AA BB")         # 7 bytes con CRC malo
    chk = extract_response(seven, 2, 4)
    assert chk.frame is None and chk.crc_bad and chk.plausible


def test_client_rejects_noise_and_accepts_junk():
    sim = make_hg702_simulator(seed=1)
    tr = LoopbackTransport(sim)
    frames = []
    c = ModbusClient(tr, on_frame=frames.append); c.timeout = 0.05
    sim.junk_prefix = b"\x00"
    assert len(c.read(2, 4, 0, 2)) == 2               # respuesta válida tras ruido
    assert c.stats.junk_events == 1 and "ruido descartado" in frames[-1].note
    sim.junk_prefix = b""
    sim.swap_crc = True
    with pytest.raises(ModbusCrcError) as ei:
        c.read(2, 4, 0, 2)
    assert "Ruido / trama no válida" in str(ei.value) and "invertidos" in str(ei.value)
    assert frames[-1].kind == "noise" and frames[-1].is_error
    assert c.stats.swapped_crc == 1


def test_split_and_describe():
    req = append_crc(bytes.fromhex("020400000002"))
    data = req + RESP
    assert split_frames(data) == [req, RESP]
    assert "petición: leer 2 desde dirección 0" in describe_frame(req)
    assert "respuesta: 2 registro(s) [3F59 999A]" in describe_frame(RESP)
    assert "CRC no válido" in describe_frame(RESP[:-1] + b"\x00")


# -- direccionamiento ---------------------------------------------------------------------
def test_addressing_modes():
    p = template_hg702()
    assert (p.default_unit, p.default_baudrate, p.default_parity, p.default_stopbits) == (2, 19200, "E", 2)
    regs, bad = p.resolved_registers()
    assert not bad
    by = {r.name: r for r in regs}
    assert by["Cloro libre"].address == 0 and by["Conductividad"].address == 16
    assert by["Formato Modbus"].address == 0 and by["Entradas discretas 10015–10057"].address == 15
    assert by["Alarmas colorímetro"].bit_names[8] == "Pistón atascado"
    assert all(r.read_only for r in regs)
    p.address_mode = "literal"
    assert p.resolved_registers()[0][0].address == 30000
    comap = template_comap()                       # el ComAp no cambia
    assert comap.address_mode == "literal" and comap.resolved_registers()[0][0].address == 8209
    comap.address_mode = "offset"                  # en offset, 8209 < 40000: se informa, no se rompe
    assert len(comap.resolved_registers()[1]) == 20


@pytest.mark.parametrize("literal", [False, True])
def test_hg702_profile_reads_in_both_device_modes(literal):
    sim = make_hg702_simulator(literal=literal, seed=2)
    c = ModbusClient(LoopbackTransport(sim)); c.timeout = 0.05
    p = template_hg702()
    p.address_mode = "literal" if literal else "offset"
    for r in p.resolved_registers()[0]:
        v = r.value(c.read(2, r.function, r.address, r.count))
        if r.name == "pH":
            assert 7.0 < v < 7.5
    p.address_mode = "offset" if literal else "literal"     # el modo equivocado da excepción 02
    r = p.resolved_registers()[0][0]
    with pytest.raises(ModbusExceptionResponse):
        c.read(2, r.function, r.address, r.count)


def test_swapped_float():
    sim = make_hg702_simulator(swapped_float=True, seed=3)
    c = ModbusClient(LoopbackTransport(sim)); c.timeout = 0.05
    reg = next(r for r in template_hg702().resolved_registers()[0] if r.name == "pH")
    regs = c.read(2, 4, reg.address, 2)
    assert not 6 < reg.value(regs) < 8
    reg.byte_order = "CDAB"
    assert 7.0 < reg.value(regs) < 7.5


def test_seeding_upgrade_from_v2(tmp_path):
    store = ProfileStore(tmp_path)
    store.save(template_comap()); store.save(template_generic())     # instalación v2
    store.ensure_seeded()
    assert "HYDROGUARD HG-702" in store.names() and len(store.names()) == 3


# -- worker: escáner y escucha ------------------------------------------------------------------
@pytest.fixture(scope="module")
def app():
    return QCoreApplication.instance()


def spin(app, cond, timeout=8.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        app.processEvents()
        if cond():
            return True
        time.sleep(0.01)
    return False



def test_scan_rows_priority_and_both_addresses(app):
    sim = make_hg702_simulator(seed=4)
    w = W.ModbusWorker(lambda cfg: LoopbackTransport(sim, config=cfg, device_line=(19200, "E")))
    rows, done = [], []
    w.scan_row.connect(rows.append)
    w.scan_done.connect(done.append)
    w.start()
    try:
        p = W.ScanParams("SIM", [9600, 19200], ["N", "E"], [1, 2], 2, 2, function=4, count=2,
                         timeout_ms=20, stop_on_first=False,
                         addresses=[(30000, "literal"), (0, "offset")])
        assert [c for c in p.combo_list()[:2]] == [(19200, "E", 2), (9600, "N", 1)]
        w.start_scan(p)
        assert spin(app, lambda: done)
        assert len(rows) == 2 * 2 * 2 * 2              # una fila por combinación × dirección
        first = rows[:2]
        assert (first[0].baudrate, first[0].parity, first[0].stopbits) == (19200, "E", 2)
        assert first[0].status == "exception" and first[1].status == "ok"   # 30000 no existe; 0 sí
        assert {r.status for r in rows[2:4]} == {"timeout"}
        assert any(h.addr_label == "offset" for h in done[0]["hits"])

        # botón «probar primero»: solo esas dos combinaciones
        rows.clear(); done.clear()
        w.start_scan(W.ScanParams("SIM", [], [], [], 1, 3, function=4, count=2, timeout_ms=20,
                                  combos=list(W.PRIORITY_COMBOS), addresses=[(0, "")]))
        assert spin(app, lambda: done)
        assert done[0]["hits"][0].unit == 2 and done[0]["hits"][0].stopbits == 2
    finally:
        w.shutdown()


def test_listen_only_never_transmits(app):
    tr_holder = {}

    def factory(cfg):
        tr_holder["t"] = LoopbackTransport(None, config=cfg)
        return tr_holder["t"]
    w = W.ModbusWorker(factory)
    frames, states, listen = [], [], []
    w.frames.connect(frames.extend)
    w.state_changed.connect(lambda s, m: states.append(s))
    w.listen_state.connect(listen.append)
    w.start()
    try:
        w.start_listening(SerialConfig("SIM", 19200, "E", 2), gap_ms=5)
        assert spin(app, lambda: listen == [True])
        tr = tr_holder["t"]
        req = append_crc(bytes.fromhex("050300000002"))
        tr.inject(req + RESP)                         # dos tramas pegadas
        time.sleep(0.05)
        tr.inject(bytes.fromhex("02 04 02 00 01 AA BB"))   # trama de 7 bytes con CRC malo
        assert spin(app, lambda: len(frames) >= 3)
        assert [f.kind for f in frames[:3]] == ["listen"] * 3
        assert frames[0].data == req and frames[0].crc_ok and "petición" in frames[0].note
        assert frames[1].data == RESP and frames[1].crc_ok
        assert not frames[2].crc_ok and frames[2].is_error
        w.manual_read(2, 4, 0, 2)                     # rechazado en modo escucha
        w.write(2, 6, 0, [1])
        w.stop_listening()
        assert spin(app, lambda: listen == [True, False])
        assert tr.written == [], "el modo escucha no debe transmitir nunca"
        assert states[-1] == W.DISCONNECTED
    finally:
        w.shutdown()


def test_scan_survives_unsupported_settings(app):
    """Un adaptador que rechaza 8E2 no debe dejar el escáner colgado."""
    from modbusdiag.transport.serial_transport import UnsupportedSettings

    class PickyTransport(LoopbackTransport):
        def open(self):
            if self.config.stopbits == 2:
                raise UnsupportedSettings("no admite 2 bits de parada")
            super().open()

        def reconfigure(self, config):
            if config.stopbits == 2:
                raise UnsupportedSettings("no admite 2 bits de parada")
            self.config = config

    sim = make_hg702_simulator(seed=5)
    w = W.ModbusWorker(lambda cfg: PickyTransport(sim, config=cfg))
    rows, done, states = [], [], []
    w.scan_row.connect(rows.append)
    w.scan_done.connect(done.append)
    w.state_changed.connect(lambda s, m: states.append(s))
    w.start()
    try:
        w.start_scan(W.ScanParams("SIM", [], [], [], 2, 2, function=4, count=2, timeout_ms=20,
                                  combos=list(W.PRIORITY_COMBOS), addresses=[(0, "")]))
        assert spin(app, lambda: done)
        assert [r.status for r in rows] == ["error", "ok"]
        assert states[-1] == W.DISCONNECTED
    finally:
        w.shutdown()
