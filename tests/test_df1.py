"""Analizador DF1/PCCC: enlace, PCCC, EtherNet/IP, capturas, escucha serie e interfaz."""

import os
import shutil
import struct
import subprocess
import sys
import time

import pytest
from PySide6.QtCore import QCoreApplication

from modbusdiag.df1 import demo
from modbusdiag.df1 import pccc as P
from modbusdiag.df1.analyzer import Df1Analyzer
from modbusdiag.df1.capture import CaptureError, PcapWriter, read_tcp_streams
from modbusdiag.df1.link import (ACK, DLE, ENQ, EOT, LinkParser, build_frame, df1_bcc, df1_crc)

READ_N7 = P.build_read(0x0110, "N", 7, 0, 4)           # TNS 0110h contiene un byte DLE


# -- enlace -----------------------------------------------------------------------------------
@pytest.mark.parametrize("check", ["crc", "bcc"])
def test_roundtrip_with_dle_bytes_and_byte_by_byte(check):
    payload = READ_N7 + b"\x10\x10\x10"                 # datos con DLE: deben ir duplicados
    frame = build_frame(payload, check)
    assert frame.count(b"\x10\x10") >= 4
    lp = LinkParser()
    out = []
    for i, b in enumerate(frame + bytes((DLE, ACK))):
        out += lp.feed(bytes((b,)), float(i))
    out += lp.flush()
    data = [f for f in out if f.kind == "data"]
    assert len(data) == 1 and data[0].payload == payload and data[0].check_ok
    assert data[0].check.startswith("CRC" if check == "crc" else "BCC")
    assert data[0].ts == 0.0 and out[-1].kind == "ack"
    assert lp.mode == check


def test_crc_definition():
    # CRC-16 DF1: polinomio A001h reflejado, inicio 0, incluye ETX (03h)
    assert df1_crc(b"") == 0
    assert df1_crc(b"\x03") == df1_crc(b"\x03", 0)
    assert df1_bcc(b"\x01\x02\xFD") == 0
    frame = build_frame(b"\x01\x00\x06\x00\x01\x00\x03", "crc")
    crc = df1_crc(b"\x01\x00\x06\x00\x01\x00\x03\x03")
    assert frame[-2:] == bytes((crc & 0xFF, crc >> 8))


def test_mismatched_check_and_corruption():
    lp = LinkParser("crc")
    fr = (lp.feed(build_frame(READ_N7, "bcc") + bytes((DLE, ACK))) + lp.flush())[0]
    assert fr.check_ok is False and "el BCC sí cuadra" in fr.errors[0]
    bad = bytearray(build_frame(READ_N7, "crc")); bad[-1] ^= 1
    fr = LinkParser().feed(bytes(bad) + bytes((DLE, ACK)))[0]
    assert fr.kind == "data" and fr.check_ok is False


def test_half_duplex_poll_message_eot_and_garbage():
    lp = LinkParser()
    poll = bytes((DLE, ENQ, 0x05, df1_bcc(b"\x05")))
    msg = build_frame(READ_N7, "bcc", station=5)
    out = lp.feed(b"\xff\x00" + poll + msg + bytes((DLE, EOT))) + lp.flush()
    kinds = [f.kind for f in out]
    assert kinds == ["garbage", "poll", "data", "eot"]
    assert out[1].station == 5 and out[2].station == 5 and out[2].duplex == "half" and out[2].check_ok


def test_unstuffed_dle_is_reported():
    raw = bytes((DLE, 0x02, 1, 0, DLE, 0x99, DLE, 0x03, 0, 0))
    fr = LinkParser().feed(raw)[0]
    assert fr.kind == "incomplete" and "sin duplicar" in fr.errors[0]


# -- PCCC -------------------------------------------------------------------------------------
def test_pccc_commands_and_addresses():
    m = P.decode(P.build_read(1, "N", 300, 1000, 2))         # campos >254: FFh + 2 bytes
    assert m.address.text() == "N300:1000" and m.action == "read"
    w = P.decode(P.build_write(2, "F", 8, 3, struct.pack("<f", 1.5)))
    assert w.action == "write" and P.decode_values(w.address, w.write_data) == "1.5"
    assert P.decode(P.build_read(3, "C", 5, 2, 2, sub=1)).address.text() == "C5:2.PRE"
    assert P.decode(P.build_read(3, "O", 0, 1, 2)).address.text() == "O:1"
    mw = P.decode(bytes((1, 0, 0x0F, 0, 4, 0, 0xAB, 2, 3, 0x85, 0, 0)) + b"\x01\x00" + b"\x01\x00")
    assert mw.action == "mwrite" and mw.mask == b"\x01\x00" and mw.address.text() == "B3:0"
    st = struct.pack("<H", 4) + b"oHal" + b"\x00o" + b"\x00" * 76
    assert P.decode_values(P.TypedAddress(84, 9, "ST", 0), st) == "'Hola'"
    assert P.decode_values(P.TypedAddress(8, 10, "L", 0), struct.pack("<2i", -5, 70000)) == "-5, 70000"
    assert "modo programa" in P.sts_text(0x70)
    assert "EXT STS 06h" in P.sts_text(0xF0, 0x06)


# -- capturas -----------------------------------------------------------------------------------
@pytest.mark.parametrize("check", ["crc", "bcc"])
def test_demo_df1_tcp_capture(tmp_path, check):
    p = tmp_path / "df1.pcap"
    demo.write_df1_tcp_capture(p, check)
    a = Df1Analyzer()
    info = a.load_capture(p)
    s = a.summary()
    assert info["analyzed"] == 1 and info["gaps"] == 0
    assert s["check_mode"] == ("CRC-16" if check == "crc" else "BCC")
    assert s["processor"] == "1747-L551"
    assert (s["nak"], s["enq"], s["check_errors"], s["retries"], s["sts_errors"]) == (1, 1, 1, 2, 2)
    assert s["replies"] == 16 and s["unanswered"] == 0
    assert 25 < s["lat_avg"] < 50
    n7 = next(e for e in a.events if e.kind == "reply" and e.address == "N7:0" and "4112" in e.values)
    assert n7.values.startswith("125, -3, 16, 4112")
    t4 = next(e for e in a.events if e.kind == "reply" and e.address == "T4:0")
    assert "[EN TT DN PRE=100 ACC=37]" in t4.values
    times = [e.ts for e in a.events]
    assert times == sorted(times)
    titles = " ".join(h.title for h in a.hints())
    assert "NAK" in titles and "ENQ" in titles and "Reintentos" in titles


def test_demo_enip_capture(tmp_path):
    p = tmp_path / "eni.pcap"
    demo.write_enip_capture(p)
    a = Df1Analyzer()
    a.load_capture(p)
    s = a.summary()
    assert (s["commands"], s["replies"], s["sts_errors"]) == (4, 4, 1)
    assert [e.values for e in a.events if e.kind == "reply"][:2] == ["1, 2, 3, 4, 5", "3.25"]
    assert all(e.transport == "EtherNet/IP" for e in a.events if e.kind in ("cmd", "reply"))


def _to_pcapng(src, dst):
    """Convierte una .pcap (Ethernet, µs) a .pcapng para probar ese lector."""
    data = open(src, "rb").read()
    out = bytearray()

    def block(btype, body):
        body += b"\0" * ((4 - len(body) % 4) % 4)
        n = 12 + len(body)
        out.extend(struct.pack("<II", btype, n) + body + struct.pack("<I", n))
    block(0x0A0D0D0A, struct.pack("<IHHq", 0x1A2B3C4D, 1, 0, -1))
    block(1, struct.pack("<HHI", 1, 0, 65535))
    pos = 24
    while pos + 16 <= len(data):
        sec, usec, incl, orig = struct.unpack_from("<IIII", data, pos)
        pkt = data[pos + 16:pos + 16 + incl]
        pos += 16 + incl
        t = sec * 1_000_000 + usec
        block(6, struct.pack("<IIIII", 0, t >> 32, t & 0xFFFFFFFF, incl, orig) + pkt)
    open(dst, "wb").write(out)


def test_pcapng_and_gaps(tmp_path):
    p = tmp_path / "a.pcap"
    demo.write_df1_tcp_capture(p)
    _to_pcapng(p, tmp_path / "a.pcapng")
    a1, a2 = Df1Analyzer(), Df1Analyzer()
    a1.load_capture(p); a2.load_capture(tmp_path / "a.pcapng")
    s1, s2 = a1.summary(), a2.summary()
    assert s1.pop("lat_avg") == pytest.approx(s2.pop("lat_avg")) and s1 == s2

    w = PcapWriter(tmp_path / "gap.pcap")
    c, s = demo.HOST, demo.GATEWAY
    w.connect(1.0, c, s)
    w.send(1.1, c, s, build_frame(READ_N7)[:6], skip=True)    # paquete perdido
    w.send(1.2, c, s, build_frame(READ_N7)[6:])
    w.send(1.3, c, s, build_frame(P.build_read(7, "N", 7, 0, 2)))
    w.close()
    a = Df1Analyzer(); info = a.load_capture(tmp_path / "gap.pcap")
    assert info["gaps"] == 1 and a.summary()["gaps"] == 1
    assert any(e.kind == "cmd" and e.tns == 7 for e in a.events)     # se recupera tras el hueco

    (tmp_path / "x.txt").write_text("no es una captura" * 3)
    with pytest.raises(CaptureError):
        read_tcp_streams(tmp_path / "x.txt")


def test_serial_feed_chunks():
    a = Df1Analyzer()
    conv = demo.df1_conversation("bcc")
    for ts, _who, data in conv:
        for i in range(0, len(data), 3):
            a.feed_df1("serie", data[i:i + 3], ts)
    a.finish()
    s = a.summary()
    assert s["commands"] == 18 and s["replies"] == 16 and s["check_mode"] == "BCC"


# -- escucha serie real y pestaña de la interfaz ---------------------------------------------------
def spin(app, cond, timeout=8.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        app.processEvents()
        if cond():
            return True
        time.sleep(0.01)
    return False


@pytest.mark.skipif(not shutil.which("socat") or sys.platform == "win32", reason="requiere socat")
def test_serial_capture_thread_never_transmits(tmp_path):
    import serial
    from modbusdiag.transport.serial_transport import SerialConfig
    from modbusdiag.ui.df1_view import SerialCapture
    app = QCoreApplication.instance()
    a_dev, b_dev = str(tmp_path / "A"), str(tmp_path / "B")
    socat = subprocess.Popen(["socat", f"pty,raw,echo=0,link={a_dev}", f"pty,raw,echo=0,link={b_dev}"],
                             stderr=subprocess.DEVNULL)
    try:
        assert spin(app, lambda: os.path.exists(a_dev) and os.path.exists(b_dev), 5)
        an = Df1Analyzer()
        cap = SerialCapture(SerialConfig(a_dev, 19200), 0.05)
        cap.chunk.connect(lambda d, t: an.feed_df1("serie", d, t))
        cap.silence.connect(an.flush_df1)
        cap.start()
        time.sleep(0.3)
        peer = serial.Serial(b_dev, 19200, timeout=0.2)
        req = READ_N7
        peer.write(build_frame(req)); time.sleep(0.1)
        peer.write(build_frame(P.build_reply(req, struct.pack("<2h", 7, 8))))
        assert spin(app, lambda: an.summary()["replies"] == 1)
        assert peer.read(100) == b"", "la escucha no debe transmitir"
        cap.stop()
        peer.close()
        assert [e.values for e in an.events if e.kind == "reply"] == ["7, 8"]
    finally:
        socat.kill()


def test_df1_tab(tmp_path, monkeypatch):
    from PySide6.QtWidgets import QApplication
    from modbusdiag.ui.df1_view import Df1Workspace
    app = QApplication.instance()
    p = tmp_path / "demo.pcap"
    demo.write_df1_tcp_capture(p)
    v = Df1Workspace()
    v.show()
    assert v.pages.currentIndex() == 0                          # pantalla de inicio sin datos
    assert v.open_file(str(p))
    assert v.pages.currentIndex() == 1
    assert v.proxy.rowCount() > 20                              # ACK ocultos por defecto
    total = v.model.rowCount()
    v.hide_ack.setChecked(False)
    assert v.proxy.rowCount() == total
    v.err.setChecked(True)
    assert 0 < v.proxy.rowCount() < 15
    assert v.hints_box.count() > 2
    v.err.setChecked(False)
    v.proxy.update(text="N7:0")
    assert all("N7:0" in v.model.rows[v.proxy.mapToSource(v.proxy.index(r, 0)).row()].address
               for r in range(v.proxy.rowCount()))
    v.view.selectRow(0)
    app.processEvents()
    assert "Bytes" in v.details.toPlainText()
    v.clear()
    assert v.pages.currentIndex() == 0
    v.close()
