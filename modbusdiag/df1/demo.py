"""Capturas sintéticas de ejemplo (DF1 dentro de TCP y PCCC en EtherNet/IP).

Sirven para los tests y para ver el analizador funcionando sin un PLC. Reproducen una
conversación típica SCADA ↔ pasarela ↔ SLC 500 con algunos problemas habituales.
"""

from __future__ import annotations

import struct
from pathlib import Path

from . import pccc as P
from .capture import PcapWriter
from .enip import build_execute_pccc
from .link import ACK, DLE, ENQ, NAK, build_frame

HOST = ("192.168.1.20", 50123)        # PC con el SCADA / RSLinx
GATEWAY = ("192.168.1.50", 4000)      # pasarela serie transparente
ENI = ("192.168.1.60", 44818)         # interfaz Ethernet/IP (tipo 1761-NET-ENI)


def _diag_reply_data(ptype: str) -> bytes:
    return b"\x00\x2e\x95\x00\x00" + ptype.ljust(11).encode("ascii") + b"\x00" * 8


def df1_conversation(check: str = "crc") -> list[tuple[float, str, bytes]]:
    """Lista de (tiempo, 'h'|'g', bytes): h = PC → pasarela, g = pasarela → PC."""
    ack = bytes((DLE, ACK))
    out: list[tuple[float, str, bytes]] = []
    t = 1000.0

    def exchange(req: bytes, rep: bytes | None, dt: float = 0.035):
        nonlocal t
        out.append((t, "h", build_frame(req, check)))
        out.append((t + 0.004, "g", ack))
        if rep is not None:
            out.append((t + dt, "g", build_frame(rep, check)))
            out.append((t + dt + 0.003, "h", ack))
        t += 0.25

    diag = bytes((1, 0, 0x06, 0x00)) + struct.pack("<H", 0x0101) + b"\x03"
    exchange(diag, P.build_reply(diag, _diag_reply_data("1747-L551")))
    r = P.build_read(0x0102, "N", 7, 0, 20)
    exchange(r, P.build_reply(r, struct.pack("<10h", 125, -3, 16, 4112, 0, 7, 9, 1000, 2, 1)))
    r = P.build_read(0x0103, "F", 8, 0, 8)
    exchange(r, P.build_reply(r, struct.pack("<2f", 23.75, -0.5)))
    r = P.build_read(0x0110, "T", 4, 0, 12)        # TNS 0110h: contiene un byte DLE
    exchange(r, P.build_reply(r, struct.pack("<HhhHhh", 0xE000, 100, 37, 0x2000, 50, 50)))
    r = P.build_read(0x0111, "B", 3, 0, 4)
    exchange(r, P.build_reply(r, struct.pack("<2H", 0x0013, 0x8001)))
    w = P.build_write(0x0112, "N", 7, 10, struct.pack("<h", 500))
    exchange(w, P.build_reply(w))
    r = P.build_read(0x0113, "N", 9, 0, 2)          # archivo inexistente
    exchange(r, P.build_reply(r, sts=0x10))
    r = P.build_read(0x0114, "N", 7, 200, 2)        # elemento fuera de rango
    exchange(r, P.build_reply(r, sts=0xF0, ext=0x06))
    # trama dañada: CRC/BCC corrupto -> NAK -> retransmisión correcta
    r = P.build_read(0x0115, "N", 7, 1, 2)
    bad = bytearray(build_frame(r, check)); bad[-1] ^= 0x5A
    out.append((t, "h", bytes(bad))); out.append((t + 0.004, "g", bytes((DLE, NAK))))
    t += 0.05
    exchange(r, P.build_reply(r, struct.pack("<h", -3)))
    # comando sin respuesta y reintento con el mismo TNS
    r = P.build_read(0x0116, "N", 7, 2, 2)
    out.append((t, "h", build_frame(r, check))); out.append((t + 0.004, "g", ack))
    t += 1.2
    exchange(r, P.build_reply(r, struct.pack("<h", 16)))
    # el PC no recibió el ACK a tiempo: ENQ
    out.append((t, "h", bytes((DLE, ENQ)))); out.append((t + 0.004, "g", ack))
    t += 0.2
    for i in range(6):                              # sondeo periódico normal
        r = P.build_read(0x0120 + i, "N", 7, 0, 4)
        exchange(r, P.build_reply(r, struct.pack("<2h", 125 + i, -3)), dt=0.028 + 0.003 * i)
    return out


def write_df1_tcp_capture(path: str | Path, check: str = "crc") -> None:
    w = PcapWriter(path)
    w.connect(999.0, HOST, GATEWAY)
    for ts, who, data in df1_conversation(check):
        src, dst = (HOST, GATEWAY) if who == "h" else (GATEWAY, HOST)
        w.send(ts, src, dst, data)
    w.close()


def write_enip_capture(path: str | Path) -> None:
    w = PcapWriter(path)
    w.connect(999.0, HOST, ENI)
    reg = struct.pack("<HHII", 0x0065, 4, 0, 0) + b"\0" * 8 + struct.pack("<I", 0) + struct.pack("<HH", 1, 0)
    w.send(999.1, HOST, ENI, reg)
    w.send(999.11, ENI, HOST, reg[:4] + struct.pack("<I", 0x11223344) + reg[8:])
    t = 1000.0
    reads = [("N", 7, 0, 10, struct.pack("<5h", 1, 2, 3, 4, 5), 0, None),
             ("F", 8, 0, 4, struct.pack("<f", 3.25), 0, None),
             ("N", 9, 0, 2, b"", 0x10, None),
             ("N", 7, 0, 10, struct.pack("<5h", 1, 2, 3, 4, 6), 0, None)]
    for i, (ft, fno, el, size, data, sts, ext) in enumerate(reads):
        req = P.build_read(0x0200 + i, ft, fno, el, size, dst=None)
        w.send(t, HOST, ENI, build_execute_pccc(req))
        rep = P.build_reply(req, data, sts=sts, ext=ext, with_nodes=False)
        w.send(t + 0.012, ENI, HOST, build_execute_pccc(rep, reply=True))
        t += 0.5
    w.close()
