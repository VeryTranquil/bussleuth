"""Lectura de capturas .pcap / .pcapng (Wireshark, tcpdump) y reensamblado de TCP.

Python puro, sin dependencias. Admite Ethernet (con VLAN), Linux cooked (SLL/SLL2),
IP sin cabecera de enlace y loopback; IPv4 e IPv6; TCP (UDP se ignora).
"""

from __future__ import annotations

import struct
from dataclasses import dataclass, field
from pathlib import Path
from ..i18n import tr

LINKTYPE_NULL, LINKTYPE_ETHERNET, LINKTYPE_RAW, LINKTYPE_LOOP = 0, 1, 101, 108
LINKTYPE_SLL, LINKTYPE_IPV4, LINKTYPE_IPV6, LINKTYPE_SLL2 = 113, 228, 229, 276


class CaptureError(Exception):
    pass


@dataclass
class TcpSegment:
    ts: float
    src: str
    sport: int
    dst: str
    dport: int
    seq: int
    flags: int
    payload: bytes


@dataclass
class TcpChunk:
    """Trozo de datos reensamblado de una conexión, en orden."""
    ts: float
    conn: tuple            # ((ip_a, puerto_a), (ip_b, puerto_b)) normalizado
    src: tuple             # (ip, puerto) que envía
    dst: tuple
    data: bytes
    gap: bool = False      # faltaban bytes antes de este trozo (paquetes perdidos en la captura)


@dataclass
class CaptureSummary:
    packets: int = 0
    tcp_segments: int = 0
    ignored: int = 0
    gaps: int = 0
    connections: dict = field(default_factory=dict)   # conn -> bytes


# -- lectura de paquetes ---------------------------------------------------------------------
def read_packets(path: str | Path):
    """Generador de (timestamp, linktype, bytes del paquete)."""
    data = Path(path).read_bytes()
    if len(data) < 24:
        raise CaptureError(tr("El archivo es demasiado pequeño para ser una captura"))
    magic = data[:4]
    if magic in (b"\xd4\xc3\xb2\xa1", b"\xa1\xb2\xc3\xd4", b"\x4d\x3c\xb2\xa1", b"\xa1\xb2\x3c\x4d"):
        yield from _read_pcap(data)
    elif magic == b"\x0a\x0d\x0d\x0a":
        yield from _read_pcapng(data)
    else:
        raise CaptureError(tr("Formato no reconocido: se esperaba .pcap o .pcapng (guárdalo así desde Wireshark)"))


def _read_pcap(data: bytes):
    magic = data[:4]
    e = "<" if magic in (b"\xd4\xc3\xb2\xa1", b"\x4d\x3c\xb2\xa1") else ">"
    nano = magic in (b"\x4d\x3c\xb2\xa1", b"\xa1\xb2\x3c\x4d")
    linktype = struct.unpack_from(e + "I", data, 20)[0] & 0xFFFF
    pos = 24
    while pos + 16 <= len(data):
        sec, frac, incl, _orig = struct.unpack_from(e + "IIII", data, pos)
        pos += 16
        pkt = data[pos:pos + incl]
        pos += incl
        yield sec + frac / (1e9 if nano else 1e6), linktype, pkt


def _read_pcapng(data: bytes):
    pos = 0
    e = "<"
    ifaces: list[tuple[int, float]] = []    # (linktype, resolución en s)
    while pos + 12 <= len(data):
        btype = struct.unpack_from(e + "I", data, pos)[0]
        if btype == 0x0A0D0D0A:             # Section Header: determina el orden de bytes
            bom = data[pos + 8:pos + 12]
            e = "<" if bom == b"\x4d\x3c\x2b\x1a" else ">"
            ifaces = []
        blen = struct.unpack_from(e + "I", data, pos + 4)[0]
        if blen < 12 or pos + blen > len(data):
            break
        body = data[pos + 8:pos + blen - 4]
        if btype == 1:                      # Interface Description
            linktype = struct.unpack_from(e + "H", body, 0)[0]
            res = 1e-6
            opos = 8
            while opos + 4 <= len(body):
                code, olen = struct.unpack_from(e + "HH", body, opos)
                if code == 0:
                    break
                if code == 9 and olen >= 1:   # if_tsresol
                    v = body[opos + 4]
                    res = 2.0 ** -(v & 0x7F) if v & 0x80 else 10.0 ** -v
                opos += 4 + ((olen + 3) & ~3)
            ifaces.append((linktype, res))
        elif btype == 6:                    # Enhanced Packet
            iface, hi, lo, cap = struct.unpack_from(e + "IIII", body, 0)
            linktype, res = ifaces[iface] if iface < len(ifaces) else (LINKTYPE_ETHERNET, 1e-6)
            yield ((hi << 32) | lo) * res, linktype, body[20:20 + cap]
        elif btype == 3:                    # Simple Packet (sin hora)
            linktype, _res = ifaces[0] if ifaces else (LINKTYPE_ETHERNET, 1e-6)
            yield 0.0, linktype, body[4:]
        pos += blen


# -- desencapsulado hasta TCP ---------------------------------------------------------------
def _ip_payload(linktype: int, pkt: bytes) -> bytes | None:
    if linktype == LINKTYPE_ETHERNET:
        if len(pkt) < 14:
            return None
        etype, pos = struct.unpack_from(">H", pkt, 12)[0], 14
        while etype in (0x8100, 0x88A8) and len(pkt) >= pos + 4:   # VLAN
            etype, pos = struct.unpack_from(">H", pkt, pos + 2)[0], pos + 4
        return pkt[pos:] if etype in (0x0800, 0x86DD) else None
    if linktype == LINKTYPE_SLL:
        return pkt[16:] if len(pkt) > 16 and struct.unpack_from(">H", pkt, 14)[0] in (0x0800, 0x86DD) else None
    if linktype == LINKTYPE_SLL2:
        return pkt[20:] if len(pkt) > 20 and struct.unpack_from(">H", pkt, 0)[0] in (0x0800, 0x86DD) else None
    if linktype in (LINKTYPE_RAW, LINKTYPE_IPV4, LINKTYPE_IPV6):
        return pkt
    if linktype in (LINKTYPE_NULL, LINKTYPE_LOOP):
        return pkt[4:]
    return None


def _tcp_segment(ts: float, ip: bytes) -> TcpSegment | None:
    if not ip:
        return None
    ver = ip[0] >> 4
    if ver == 4:
        ihl = (ip[0] & 0x0F) * 4
        if len(ip) < ihl or ip[9] != 6:
            return None
        total = struct.unpack_from(">H", ip, 2)[0]
        src = ".".join(str(b) for b in ip[12:16])
        dst = ".".join(str(b) for b in ip[16:20])
        tcp = ip[ihl:total] if total >= ihl else ip[ihl:]
    elif ver == 6:
        if len(ip) < 40 or ip[6] != 6:      # sin cabeceras de extensión
            return None
        plen = struct.unpack_from(">H", ip, 4)[0]
        src = _ipv6(ip[8:24])
        dst = _ipv6(ip[24:40])
        tcp = ip[40:40 + plen]
    else:
        return None
    if len(tcp) < 20:
        return None
    sport, dport, seq = struct.unpack_from(">HHI", tcp, 0)
    off = (tcp[12] >> 4) * 4
    flags = tcp[13]
    return TcpSegment(ts, src, sport, dst, dport, seq, flags, tcp[off:])


def _ipv6(b: bytes) -> str:
    return ":".join(f"{b[i] << 8 | b[i + 1]:x}" for i in range(0, 16, 2))


# -- reensamblado ---------------------------------------------------------------------------
def read_tcp_streams(path: str | Path) -> tuple[list[TcpChunk], CaptureSummary]:
    """Devuelve los datos TCP de la captura, en orden y sin retransmisiones."""
    summary = CaptureSummary()
    chunks: list[TcpChunk] = []
    next_seq: dict[tuple, int] = {}
    for ts, linktype, pkt in read_packets(path):
        summary.packets += 1
        seg = _tcp_segment(ts, _ip_payload(linktype, pkt) or b"")
        if seg is None:
            summary.ignored += 1
            continue
        summary.tcp_segments += 1
        key = ((seg.src, seg.sport), (seg.dst, seg.dport))
        conn = tuple(sorted(key))
        if seg.flags & 0x02:                    # SYN: el primer byte de datos es seq+1
            next_seq[key] = (seg.seq + 1) & 0xFFFFFFFF
            continue
        if not seg.payload:
            continue
        gap = False
        exp = next_seq.get(key)
        data = seg.payload
        if exp is not None:
            diff = (seg.seq - exp) & 0xFFFFFFFF
            if diff == 0:
                pass
            elif diff > 0x7FFFFFFF:             # retransmisión (total o parcial)
                already = (exp - seg.seq) & 0xFFFFFFFF
                if already >= len(data):
                    continue
                data = data[already:]
            else:                               # faltan bytes en la captura
                gap = True
                summary.gaps += 1
        next_seq[key] = (seg.seq + len(seg.payload)) & 0xFFFFFFFF
        summary.connections[conn] = summary.connections.get(conn, 0) + len(data)
        chunks.append(TcpChunk(ts, conn, key[0], key[1], data, gap))
    return chunks, summary


# -- escritura (para pruebas y capturas de ejemplo) -----------------------------------------
class PcapWriter:
    """Escribe una captura .pcap Ethernet/IPv4/TCP con conversaciones sintéticas."""

    def __init__(self, path: str | Path):
        self._f = Path(path).open("wb")
        self._f.write(struct.pack("<IHHiIII", 0xA1B2C3D4, 2, 4, 0, 0, 65535, LINKTYPE_ETHERNET))
        self._seq: dict[tuple, int] = {}

    def connect(self, ts: float, client: tuple, server: tuple) -> None:
        self._seq[(client, server)] = 1000
        self._seq[(server, client)] = 5000
        self._packet(ts, client, server, 999, 0x02, b"")
        self._packet(ts, server, client, 4999, 0x12, b"")

    def send(self, ts: float, src: tuple, dst: tuple, data: bytes, skip: bool = False) -> None:
        seq = self._seq.setdefault((src, dst), 1)
        if not skip:
            self._packet(ts, src, dst, seq, 0x18, data)
        self._seq[(src, dst)] = seq + len(data)

    def _packet(self, ts, src, dst, seq, flags, data):
        tcp = struct.pack(">HHIIBBHHH", src[1], dst[1], seq, 0, 5 << 4, flags, 65535, 0, 0) + data
        ip = struct.pack(">BBHHHBBH4s4s", 0x45, 0, 20 + len(tcp), 0, 0, 64, 6, 0,
                         bytes(int(x) for x in src[0].split(".")), bytes(int(x) for x in dst[0].split("."))) + tcp
        eth = b"\x00\x11\x22\x33\x44\x55" + b"\x66\x77\x88\x99\xaa\xbb" + b"\x08\x00" + ip
        sec = int(ts)
        self._f.write(struct.pack("<IIII", sec, int((ts - sec) * 1e6), len(eth), len(eth)) + eth)

    def close(self) -> None:
        self._f.close()
