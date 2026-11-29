"""Funciones genéricas: bits, órdenes de bytes, referencias, perfiles, bloques, explorador, FC43."""

import time

import pytest
from PySide6.QtCore import QCoreApplication

from modbusdiag import worker as W
from modbusdiag.core.client import ModbusClient
from modbusdiag.core.errors import ModbusExceptionResponse, WriteBlockedError
from modbusdiag.core.profiles import (TEMPLATES, DeviceProfile, ProfileStore, load_profile_file,
                                      save_profile_file)
from modbusdiag.core.registers import (RegisterDef, decode, format_hex, modbus_reference,
                                       parse_reference, save_registers)
from modbusdiag.sim import LoopbackTransport, SlaveSimulator, make_meter_simulator
from modbusdiag.transport.serial_transport import SerialConfig


# -- tipos y referencias --------------------------------------------------------------------
@pytest.mark.parametrize("order,regs", [("ABCD", [0x1234, 0x5678]), ("CDAB", [0x5678, 0x1234]),
                                        ("BADC", [0x3412, 0x7856]), ("DCBA", [0x7856, 0x3412])])
def test_byte_orders(order, regs):
    assert decode("U32", regs, order) == 0x12345678
    assert format_hex(regs, order) == "0x12345678"


def test_64bit_ascii_and_bits():
    assert decode("U64", [0, 0, 0, 5]) == 5
    assert decode("I64", [0xFFFF] * 4) == -1
    assert decode("F64", [0x4009, 0x21FB, 0x5444, 0x2D18]) == pytest.approx(3.141592653589793)
    assert decode("ASCII", [0x5345, 0x5249, 0x0000]) == "SERI"
    assert decode("ASCII", [0x4553, 0x4952], "BADC") == "SERI"
    assert decode("Bit", [1]) == 1


def test_offset_and_validation():
    r = RegisterDef("T", 10, "I16", divisor=10, offset=-40)
    assert r.value([650]) == pytest.approx(25.0)
    assert r.scale_text() == "÷10 -40"
    with pytest.raises(ValueError):
        RegisterDef("x", 0, "U16", function=1)
    with pytest.raises(ValueError):
        RegisterDef("x", 0, "Bit", function=3)
    with pytest.raises(ValueError):
        RegisterDef("x", 65535, "U32")


def test_references():
    assert parse_reference("40001") == (3, 0)
    assert parse_reference("400001") == (3, 0)
    assert parse_reference("4x0010") == (3, 9)
    assert parse_reference("30001") == (4, 0)
    assert parse_reference("00005") == (1, 4)
    assert parse_reference("10001") == (2, 0)
    assert modbus_reference(4, 70) == "300071"
    with pytest.raises(ValueError):
        parse_reference("50001")


def test_legacy_register_json_migrates(tmp_path):
    p = tmp_path / "old.json"
    p.write_text('{"registers": [{"name": "X", "address": 5, "type": "I32", "word_order": "little"}]}')
    prof = load_profile_file(p)
    assert prof.registers[0].byte_order == "CDAB"


# -- perfiles ---------------------------------------------------------------------------------
def test_profile_store(tmp_path):
    legacy = tmp_path / "registers.json"
    regs = TEMPLATES["ComAp InteliLite NT (MRS 16)"]().registers
    regs[1].divisor = 100     # el usuario ya había ajustado una escala
    save_registers(legacy, regs)
    store = ProfileStore(tmp_path / "profiles")
    store.ensure_seeded(legacy)
    assert store.names() == ["ComAp InteliLite NT", "Genérico", "HYDROGUARD HG-702"]
    assert store.load("ComAp InteliLite NT").registers[1].divisor == 100   # migrado
    p = store.load("Genérico")
    p2 = p.copy(store.unique_name("Genérico"))
    assert p2.name == "Genérico (2)"
    store.save(p2)
    p2b = p2.copy("Mi PLC/Planta: 1")
    store.rename(p2.name, p2b)
    assert "Mi PLC/Planta: 1" in store.names() and "Genérico (2)" not in store.names()
    with pytest.raises(ValueError):
        store.rename("Mi PLC/Planta: 1", p.copy("Genérico"))
    store.delete("Mi PLC/Planta: 1")
    assert len(store.names()) == 3
    store.delete("HYDROGUARD HG-702")
    store.ensure_seeded()              # una plantilla borrada no vuelve a aparecer
    assert "HYDROGUARD HG-702" not in store.names()
    for make in TEMPLATES.values():   # todas las plantillas son válidas y serializables
        t = make()
        save_profile_file(tmp_path / "t.json", t)
        assert load_profile_file(tmp_path / "t.json").to_dict() == t.to_dict()


# -- plan de lectura agrupada --------------------------------------------------------------------
def test_build_plan_groups():
    regs = TEMPLATES["Eastron SDM630 (medidor de energía)"]().registers
    plan = W.build_plan(regs, 1, max_block=40, max_gap=10)
    assert [(b.address, b.count) for b in plan] == [(0, 18), (52, 22), (342, 2)]
    assert sum(len(b.members) for b in plan) == len(regs)
    other = RegisterDef("otro", 0, "U16", slave=7)
    plan2 = W.build_plan([other, RegisterDef("a", 0, "U16"), RegisterDef("b", 1, "U16")], 1, 10, 0)
    assert [(b.unit, b.address, b.count) for b in plan2] == [(1, 0, 2), (7, 0, 1)]
    assert len(W.build_plan(regs, 1, 1, 0)) == len(regs)


# -- cliente: bits, escritura de bobinas e identificación ------------------------------------------
def test_client_bits_coils_ident():
    sim = make_meter_simulator(3, seed=1)
    c = ModbusClient(LoopbackTransport(sim)); c.timeout = 0.05
    assert c.read(3, 2, 0, 8) == [1, 0, 0, 1, 0, 0, 0, 0]
    assert c.read(3, 1, 0, 3) == [0, 0, 0]
    with pytest.raises(WriteBlockedError):
        c.write_coil(3, 1, True)
    c.writes_enabled = True
    c.write_coil(3, 1, True)
    c.write_coils(3, 4, [1, 1, 0])
    assert c.read(3, 1, 0, 8) == [0, 1, 0, 0, 1, 1, 0, 0]
    v = RegisterDef("f", 70, "F32", function=4).value(c.read(3, 4, 70, 2))
    assert v == pytest.approx(50.0, rel=0.01)
    ident = c.read_device_identification(3)
    assert ident[0] == "SimuMeter" and ident[5] == "SM-630-MOD"


def test_ident_not_supported():
    sim = SlaveSimulator(1, holding={0: 1})
    c = ModbusClient(LoopbackTransport(sim)); c.timeout = 0.05
    with pytest.raises(ModbusExceptionResponse) as ei:
        c.read_device_identification(1)
    assert ei.value.code == 1


# -- worker: fallback de bloque y explorador ---------------------------------------------------------
@pytest.fixture(scope="module")
def app():
    return QCoreApplication.instance() or QCoreApplication([])


def spin(app, cond, timeout=8.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        app.processEvents()
        if cond():
            return True
        time.sleep(0.01)
    return False


def test_worker_block_fallback_and_explorer(app):
    # holding 0..3 existen, 4..5 no, 6..7 sí: un bloque 0..7 fallará con excepción 02
    sim = SlaveSimulator(2, holding={0: 10, 1: 11, 2: 12, 3: 13, 6: 16, 7: 17},
                         coils={0: 1, 1: 0})
    w = W.ModbusWorker(lambda cfg: LoopbackTransport(sim, config=cfg))
    values, msgs, rows, done = {}, [], [], []
    w.value.connect(lambda pv: values.__setitem__(pv.key, pv))
    w.message.connect(lambda lvl, m: msgs.append(m))
    w.explore_row.connect(rows.append)
    w.explore_done.connect(done.append)
    idents = []
    w.identify_result.connect(idents.append)
    w.start()
    try:
        regs = [RegisterDef("a", 0, "U16"), RegisterDef("b", 3, "U16"), RegisterDef("c", 7, "U16"),
                RegisterDef("bobina", 0, "Bit", function=1)]
        w.set_read_options(20, 4)
        w.set_registers(regs)
        w.connect_device(W.ConnSettings(SerialConfig("SIM", 9600), unit=2, timeout_ms=40,
                                        poll_interval_ms=50, inter_delay_ms=0))
        assert spin(app, lambda: all(r.key in values and values[r.key].error is None for r in regs))
        assert values[regs[2].key].value == 17 and values[regs[3].key].value == 1
        assert any("lectura agrupada" in m for m in msgs)

        w.explore(W.ExploreParams(2, 3, 0, 9, 1))
        assert spin(app, lambda: done)
        ok = [r.address for r in rows if r.status == "ok"]
        assert ok == [0, 1, 2, 3, 6, 7]
        assert done[0]["exceptions"] == 4 and not done[0]["error"]

        w.identify(2)
        assert spin(app, lambda: idents)
        assert "no admite" in idents[0]["error"]
    finally:
        w.shutdown()
