"""EtherNet/IP: extracción de mensajes PCCC (servicio CIP 4Bh «Execute PCCC», clase 67h).

Es lo que usan las interfaces Ethernet↔DF1 de Allen-Bradley (1761-NET-ENI…) y RSLinx con
SLC/MicroLogix/PLC-5: por la red no viajan tramas DF1, sino PCCC dentro de EtherNet/IP.

Encapsulado (24 bytes, little-endian): comando(2) longitud(2) sesión(4) estado(4) contexto(8) opciones(4)
SendRRData (6Fh) / SendUnitData (70h): interfaz(4) timeout(2) n.º de ítems(2) ítems[tipo(2) long(2) datos]
  ítem B2h: mensaje CIP no conectado · ítem B1h: secuencia(2) + mensaje CIP conectado
Petición CIP 4Bh: servicio, tamaño de ruta (palabras), ruta, ID del solicitante (long + datos), PCCC
Respuesta CIP CBh: servicio, reservado, estado general, tamaño ext.(palabras), [ext.], ID solicitante, PCCC
"""

from __future__ import annotations

import struct
from dataclasses import dataclass
from ..i18n import tr

ENCAP_COMMANDS = {0x0004: "ListServices", 0x0063: "ListIdentity", 0x0064: "ListInterfaces",
                  0x0065: "RegisterSession", 0x0066: "UnRegisterSession", 0x006F: "SendRRData",
                  0x0070: "SendUnitData"}
CIP_STATUS = {0x00: tr("Correcto"), 0x01: tr("Fallo de conexión"), 0x04: tr("Error de ruta"), 0x05: tr("Destino desconocido"),
              0x08: tr("Servicio no soportado"), 0x0C: tr("Estado del objeto en conflicto"), 0x13: tr("Datos insuficientes"),
              0x15: tr("Demasiados datos"), 0x1E: tr("Error en servicio integrado")}


@dataclass
class EnipItem:
    """Lo que interesa de un mensaje de encapsulado."""
    command: str
    pccc: bytes | None = None          # mensaje PCCC (desde CMD) si lo hay
    is_reply: bool = False
    cip_status: int | None = None
    note: str = ""
    raw: bytes = b""


class EnipStream:
    """Reensambla mensajes de encapsulado de un sentido de una conexión TCP."""

    def __init__(self):
        self._buf = bytearray()
        self._ts = 0.0

    def feed(self, data: bytes, ts: float) -> list[tuple[float, EnipItem]]:
        if not self._buf:
            self._ts = ts
        self._buf += data
        out = []
        while len(self._buf) >= 24:
            cmd, length = struct.unpack_from("<HH", self._buf, 0)
            if cmd not in ENCAP_COMMANDS or length > 65511:
                # desincronizado (captura empezada a mitad): se descarta hasta el final del trozo
                out.append((self._ts, EnipItem("?", note=tr("Datos EtherNet/IP no reconocidos (¿captura empezada a mitad de un mensaje?)"), raw=bytes(self._buf))))
                self._buf.clear()
                break
            if len(self._buf) < 24 + length:
                break
            msg = bytes(self._buf[:24 + length])
            del self._buf[:24 + length]
            out.append((self._ts, parse_encap(msg)))
            self._ts = ts
        return out


def parse_encap(msg: bytes) -> EnipItem:
    cmd, length, _session, status = struct.unpack_from("<HHII", msg, 0)
    name = ENCAP_COMMANDS.get(cmd, f"0x{cmd:04X}")
    item = EnipItem(name, raw=msg)
    if status:
        item.note = tr("Estado de encapsulado {status:#x}").format(status=status)
    if cmd not in (0x006F, 0x0070):
        return item
    body = msg[24:]
    try:
        count = struct.unpack_from("<H", body, 6)[0]
        pos = 8
        for _ in range(count):
            itype, ilen = struct.unpack_from("<HH", body, pos)
            data = body[pos + 4:pos + 4 + ilen]
            pos += 4 + ilen
            if itype == 0x00B2:
                _parse_cip(data, item)
            elif itype == 0x00B1 and len(data) > 2:
                _parse_cip(data[2:], item)       # 2 bytes de secuencia
    except struct.error:
        item.note = tr("Mensaje EtherNet/IP truncado")
    return item


def _parse_cip(cip: bytes, item: EnipItem) -> None:
    if not cip:
        return
    service = cip[0]
    if service & 0x80:                           # respuesta
        item.is_reply = True
        if len(cip) < 4:
            return
        gen, ext_words = cip[2], cip[3]
        item.cip_status = gen
        rest = cip[4 + 2 * ext_words:]
        if (service & 0x7F) == 0x4B:
            if gen != 0 and not rest:
                item.note = "CIP: " + (CIP_STATUS.get(gen) or tr("estado {code:02X}h").format(code=gen))
                return
            if rest:
                rid = rest[0]
                item.pccc = rest[rid:]
        elif gen:
            item.note = f"CIP {service & 0x7F:02X}h: " + (CIP_STATUS.get(gen) or tr("estado {code:02X}h").format(code=gen))
        return
    path_words = cip[1] if len(cip) > 1 else 0
    rest = cip[2 + 2 * path_words:]
    if service == 0x4B:                          # Execute PCCC
        if rest:
            rid = rest[0]
            item.pccc = rest[rid:]
    elif service == 0x52 and len(rest) >= 4:     # Unconnected Send: mensaje integrado
        size = struct.unpack_from("<H", rest, 2)[0]
        _parse_cip(rest[4:4 + size], item)
    else:
        item.note = tr("Servicio CIP {service:02X}h (no PCCC)").format(service=service)


# -- construcción (pruebas y capturas de ejemplo) -------------------------------------------
def build_execute_pccc(pccc: bytes, session: int = 0x11223344, reply: bool = False,
                       cip_status: int = 0) -> bytes:
    rid = bytes((7,)) + struct.pack("<H", 0x0009) + struct.pack("<I", 0x71191009)
    if reply:
        cip = bytes((0xCB, 0, cip_status, 0)) + rid + pccc
    else:
        cip = bytes((0x4B, 0x02, 0x20, 0x67, 0x24, 0x01)) + rid + pccc
    cpf = struct.pack("<IHH", 0, 10, 2) + struct.pack("<HH", 0, 0) + struct.pack("<HH", 0xB2, len(cip)) + cip
    return struct.pack("<HHII", 0x006F, len(cpf), session, 0) + b"\0" * 8 + struct.pack("<I", 0) + cpf
