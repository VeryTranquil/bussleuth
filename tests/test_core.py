import json

import pytest

from modbusdiag.core import pdu as P
from modbusdiag.core.client import ModbusClient
from modbusdiag.core.crc import append_crc, check_crc, crc16
from modbusdiag.core.errors import (ModbusCrcError, ModbusExceptionResponse, ModbusTimeout,
                                    ModbusWrongSlave, TransportError, WriteBlockedError)
from modbusdiag.core.registers import (RegisterDef, decode, default_registers, format_bin,
                                       format_hex, load_registers, save_registers)
from modbusdiag.core.stats import diagnose
from modbusdiag.sim import ComApSimulator, LoopbackTransport


# -- CRC -----------------------------------------------------------------------------
def test_crc_known_vector():
    # Ejemplo clásico: 01 03 00 00 00 0A -> CRC C5 CD
    assert append_crc(bytes.fromhex("01030000000A")).hex() == "01030000000ac5cd"
    assert crc16(b"") == 0xFFFF


def test_crc_check():
    f = append_crc(bytes.fromhex("0103201100 01".replace(" ", "")))
    assert check_crc(f)
    bad = bytearray(f); bad[2] ^= 1
    assert not check_crc(bytes(bad))


def test_request_for_comap_rpm():
    adu = append_crc(bytes((1,)) + P.read_registers_request(3, 8209, 1))
    assert adu[:6].hex() == "010320110001"


# -- tipos -----------------------------------------------------------------------------
def test_decode_types():
    assert decode("U16", [0xFFFF]) == 65535
    assert decode("I16", [0xFFFF]) == -1
    assert decode("I32", [0xFFFF, 0xFFFE]) == -2
    assert decode("U32", [0x0001, 0x0000]) == 65536
    assert decode("U32", [0x0000, 0x0001], "CDAB") == 65536
    assert abs(decode("F32", [0x4049, 0x0FDB]) - 3.14159) < 1e-4
    with pytest.raises(ValueError):
        decode("I32", [1])


def test_format():
    assert format_hex([0x2011]) == "0x2011"
    assert format_bin([0x0013]) == "0000 0000 0001 0011"
    r = RegisterDef("Bat", 8213, "I16", 10, "V")
    assert r.format_value(r.value([276]), True) == "27.6 V"
    assert r.format_value(r.value([(-5) & 0xFFFF])) == "-0.5"
    assert RegisterDef("RPM", 8209).format_value(1500) == "1500"
    assert RegisterDef("x", 1, divisor=0.1).scale_text() == "×10"


def test_registers_json_roundtrip(tmp_path):
    regs = default_registers()
    assert len(regs) == 20 and {r.address for r in regs} >= {8209, 8206, 9630}
    hours = next(r for r in regs if r.address == 8206)
    assert hours.dtype == "I32" and hours.count == 2
    p = tmp_path / "r.json"
    save_registers(p, regs)
    back = load_registers(p)
    assert [r.to_dict() for r in back] == [r.to_dict() for r in regs]
    assert json.loads(p.read_text(encoding="utf-8"))["registers"][12]["name"] == "Presión aceite"


def test_registers_invalid_file(tmp_path):
    p = tmp_path / "bad.json"
    p.write_text('{"registers": [{"name": "x", "address": 70000}]}')
    with pytest.raises(ValueError, match="n.º 1"):
        load_registers(p)


# -- cliente contra simulador -------------------------------------------------------------
def make_client(**kw):
    sim = ComApSimulator(slave_id=kw.pop("slave", 1), seed=1)
    tr = LoopbackTransport(sim, **kw)
    tr.open()
    frames = []
    c = ModbusClient(tr, on_frame=frames.append)
    c.timeout = 0.05
    return c, tr, sim, frames


def test_read_all_default_registers():
    c, *_ , frames = make_client()
    for r in default_registers():
        regs = c.read_registers(1, r.address, r.count)
        assert len(regs) == r.count
    assert c.stats.ok == 20
    assert all(f.crc_ok for f in frames if f.direction == "RX")


def test_comap_one_object_per_query():
    c, *_ = make_client()
    with pytest.raises(ModbusExceptionResponse) as ei:
        c.read_registers(1, 8209, 2)   # cantidad ≠ longitud del objeto
    assert ei.value.code == 2
    with pytest.raises(ModbusExceptionResponse) as ei:
        c.read_registers(1, 8209, 1, function=4)
    assert ei.value.code == 1
    assert c.stats.exceptions[2] == 1 and c.stats.exceptions[1] == 1


def test_timeout_wrong_id_and_diagnosis():
    c, *_ = make_client(slave=7)
    for _ in range(4):
        with pytest.raises(ModbusTimeout):
            c.read_registers(1, 8209, 1)
    hints = diagnose(c.stats.snapshot())
    assert hints[0].title == "El equipo no responde nunca"
    assert "A/B" in hints[0].detail


def test_wrong_slave_response():
    sims = [ComApSimulator(3)]
    sims[0].slave_id = 3
    tr = LoopbackTransport(sims)
    # el simulador solo contesta a su ID; forzamos que conteste a todo con otro ID
    sims[0].handle = lambda adu, s=sims[0]: append_crc(bytes((9, 3, 2, 0, 1)))
    c = ModbusClient(tr); c.timeout = 0.05
    with pytest.raises(ModbusWrongSlave):
        c.read_registers(3, 8209, 1)
    assert "Responde otro Slave ID" in " ".join(h.title for h in diagnose(c.stats.snapshot()))


def test_crc_errors_detected_and_retries():
    c, tr, _, _ = make_client(corrupt=1.0)
    with pytest.raises(ModbusCrcError):
        c.read_registers(1, 8209, 1)
    c.retries = 2
    with pytest.raises(ModbusCrcError):
        c.read_registers(1, 8209, 1)
    assert c.stats.crc_errors == 4
    titles = [h.title for h in diagnose(c.stats.snapshot())]
    assert "Tramas con estructura correcta pero CRC malo" in titles or "Llegan bytes pero ninguna trama es válida" in titles


def test_inverted_ab_hint():
    c, *_ = make_client(invert=True)
    for _ in range(5):
        with pytest.raises(Exception):
            c.read_registers(1, 8209, 1)
    assert any("A/B invertido" in h.title for h in diagnose(c.stats.snapshot()))


def test_echo_is_filtered():
    c, *_ = make_client(echo=True)
    assert c.read_registers(1, 8206, 2)[0] == 0
    assert c.stats.echoes == 1 and c.stats.ok == 1


def test_slow_device_timeout():
    c, *_ = make_client(delay=0.2)
    with pytest.raises(ModbusTimeout):
        c.read_registers(1, 8209, 1)
    c.timeout = 0.5
    assert c.read_registers(1, 8209, 1)


def test_writes_blocked_by_default():
    c, tr, sim, _ = make_client()
    n = len(tr.written)
    with pytest.raises(WriteBlockedError):
        c.write_register(1, 9000, 5)
    with pytest.raises(WriteBlockedError):
        c.write_registers(1, 9000, [1, 2])
    assert len(tr.written) == n, "no debe salir ningún byte al bus"
    c.writes_enabled = True
    c.write_register(1, 9000, 5)
    c.write_registers(1, 9001, [7, 8])
    assert sim.writable[9000] == 5 and sim.writable[9002] == 8


def test_transport_error_propagates():
    c, tr, *_ = make_client()
    tr.fail_next_write = True
    with pytest.raises(TransportError):
        c.read_registers(1, 8209, 1)
    assert c.stats.transport_errors == 1


def test_write_single_with_echo_adapter():
    c, tr, sim, _ = make_client(echo=True)
    c.writes_enabled = True
    c.read_registers(1, 8209, 1)       # aprende que el adaptador hace eco
    c.write_register(1, 9003, 42)
    assert sim.writable[9003] == 42


def test_csv_locale(tmp_path):
    from modbusdiag.core.csvlog import CsvRecorder, export_history_csv
    from modbusdiag.core.history import History
    regs = [RegisterDef("Bat", 8213, "I16", 10, "V"), RegisterDef("DI", 8235, "Binary16")]
    rec = CsvRecorder(tmp_path / "es.csv", regs, decimal=",")
    rec.write_cycle(1_700_000_000, {regs[0].key: 27.6, regs[1].key: 3})
    rec.close()
    lines = (tmp_path / "es.csv").read_text(encoding="utf-8-sig").splitlines()
    assert lines[0] == "Fecha y hora;Bat [V];DI"
    assert lines[1].endswith(";27,6;0000 0000 0000 0011")
    h = History(); h.add(regs[0].key, 1_700_000_000, 12.5)
    assert export_history_csv(tmp_path / "en.csv", regs, h, decimal=".") == 1
    assert (tmp_path / "en.csv").read_text(encoding="utf-8-sig").splitlines()[1].endswith(",8213,12.5,V")
