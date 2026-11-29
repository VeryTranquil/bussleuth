"""Capa de aplicación PCCC (comandos DF1 de Allen-Bradley).

Mensaje DF1:      DST SRC CMD STS TNS(lo,hi) [FNC] [datos]          (petición)
                  DST SRC CMD|40h STS TNS(lo,hi) [EXT STS] [datos]   (respuesta)
En EtherNet/IP (Execute PCCC) el mensaje empieza directamente en CMD (sin DST/SRC).
Los datos numéricos van en little-endian.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass, field
from ..i18n import tr

# Tipos de archivo SLC/MicroLogix (lectura/escritura lógica tipada)
FILE_TYPES = {
    0x82: "O", 0x83: "I", 0x84: "S", 0x85: "B", 0x86: "T", 0x87: "C", 0x88: "R", 0x89: "N",
    0x8A: "F", 0x8B: "O", 0x8C: "I", 0x8D: "ST", 0x8E: "A", 0x91: "L", 0x92: "MG", 0x93: "PD",
    0x94: "PLS",
}
FILE_TYPE_NAMES = {
    "O": "salidas", "I": "entradas", "S": "estado", "B": "bits", "T": "temporizadores",
    "C": "contadores", "R": "control", "N": "enteros", "F": tr("coma flotante"), "ST": "cadenas",
    "A": "ASCII", "L": tr("enteros largos"), "MG": "mensajes", "PD": "PID", "PLS": "PLS",
}
ELEMENT_SIZE = {"N": 2, "B": 2, "S": 2, "O": 2, "I": 2, "A": 2, "F": 4, "L": 4,
                "T": 6, "C": 6, "R": 6, "ST": 84, "MG": 50, "PD": 46}
SUB_NAMES = {"T": {0: "", 1: ".PRE", 2: ".ACC"}, "C": {0: "", 1: ".PRE", 2: ".ACC"},
             "R": {0: "", 1: ".LEN", 2: ".POS"}}

# STS (byte de estado): nibble alto = error remoto, nibble bajo = error local
STS_REMOTE = {
    0x10: tr("Comando o formato ilegal (la dirección puede no existir o el archivo es más pequeño)"),
    0x20: tr("El PLC tiene un problema y no se comunica"),
    0x30: tr("Nodo remoto ausente, desconectado o apagado"),
    0x40: tr("No se pudo completar por fallo de hardware"),
    0x50: tr("Problema de direccionamiento o protección de memoria"),
    0x60: tr("Función no permitida por la protección de comandos"),
    0x70: tr("El procesador está en modo programa"),
    0x80: tr("Falta el archivo de compatibilidad o problema de zona de comunicación"),
    0x90: tr("El nodo remoto no puede almacenar el comando"),
    0xF0: tr("Error indicado en el byte EXT STS"),
}
STS_LOCAL = {
    0x01: tr("El nodo destino no tiene espacio en el búfer"),
    0x02: tr("El nodo remoto no respondió con ACK"),
    0x03: tr("Dos nodos con la misma dirección"),
    0x04: tr("El puerto local está desconectado"),
    0x05: tr("El enlace no responde"),
    0x06: tr("Nodo duplicado detectado"),
    0x07: tr("La estación está fuera de línea"),
    0x08: tr("Problema de hardware"),
}
# EXT STS (cuando STS = F0h). Lista habitual de la referencia DF1; puede variar según el equipo.
EXT_STS = {
    0x01: tr("Un campo tiene un valor ilegal"),
    0x02: tr("La dirección tiene menos niveles de los necesarios"),
    0x03: tr("La dirección tiene más niveles de los admitidos"),
    0x04: tr("Símbolo no encontrado"),
    0x05: tr("Símbolo con formato incorrecto"),
    0x06: tr("La dirección no apunta a nada utilizable (¿archivo o elemento inexistente?)"),
    0x07: tr("El archivo tiene un tamaño incorrecto"),
    0x08: tr("No se puede completar: la situación cambió durante la petición"),
    0x09: tr("Datos o archivo demasiado grandes"),
    0x0A: tr("El tamaño de la transacción más la dirección es demasiado grande"),
    0x0B: tr("Acceso denegado: privilegio insuficiente"),
    0x0C: tr("Recurso no disponible"),
    0x0D: tr("El recurso ya está disponible / la condición ya existe"),
    0x0E: tr("El comando no se puede ejecutar"),
    0x0F: tr("Desbordamiento del histograma"),
    0x10: tr("Sin acceso"),
    0x11: tr("Tipo de dato ilegal"),
    0x12: tr("Parámetro o dato no válido"),
    0x13: tr("La referencia apunta a un área eliminada"),
    0x14: tr("Fallo de ejecución por causa desconocida"),
    0x15: tr("Error de conversión de datos"),
    0x16: tr("El escáner no se comunica con el adaptador de rack 1771"),
    0x17: tr("Tipos no coincidentes"),
    0x18: tr("Respuesta no válida del módulo 1771"),
    0x19: tr("Etiqueta duplicada"),
    0x1A: tr("El archivo está abierto: otro nodo es su propietario"),
    0x1B: tr("Otro nodo es el propietario del programa"),
}

# CMD / FNC
CMD_0F_FNC = {
    0xA1: ("read", tr("Lectura tipada"), 2),          # lógica protegida, 2 campos de dirección
    0xA2: ("read", tr("Lectura tipada"), 3),          # lógica protegida, 3 campos
    0xA9: ("write", tr("Escritura tipada"), 2),
    0xAA: ("write", tr("Escritura tipada"), 3),
    0xAB: ("mwrite", tr("Escritura enmascarada"), 3),
    0x68: ("other", tr("Lectura tipada (PLC-5)"), 0),
    0x67: ("other", tr("Escritura tipada (PLC-5)"), 0),
    0x01: ("other", tr("Lectura de rango de palabras (PLC-5)"), 0),
    0x00: ("other", tr("Escritura de rango de palabras (PLC-5)"), 0),
    0x26: ("other", tr("Lectura-modificación-escritura (PLC-5)"), 0),
    0x80: ("other", tr("Cambio de modo"), 0),
    0x11: ("other", tr("Obtener/liberar edición"), 0),
    0x95: ("other", tr("Lectura de archivo (SLC)"), 0),
}
CMD_06_FNC = {0x00: tr("Eco"), 0x01: tr("Leer contadores de diagnóstico"), 0x02: tr("Establecer variables"),
              0x03: tr("Estado de diagnóstico"), 0x04: tr("Establecer tiempo de espera ENQ"),
              0x07: tr("Reiniciar contadores de diagnóstico")}
CMD_SIMPLE = {0x00: tr("Escritura protegida (PLC-2)"), 0x01: tr("Lectura no protegida (PLC-2)"),
              0x02: tr("Escritura de bit protegida (PLC-2)"), 0x05: tr("Escritura de bit no protegida (PLC-2)"),
              0x08: tr("Escritura no protegida (PLC-2)")}


@dataclass
class TypedAddress:
    size: int                 # bytes de datos
    file: int
    ftype: str
    element: int
    sub: int | None = None

    def text(self) -> str:
        if self.ftype in ("O", "I"):
            base = f"{self.ftype}:{self.element}"
        else:
            base = f"{self.ftype}{self.file}:{self.element}"
        if self.sub:
            base += SUB_NAMES.get(self.ftype, {}).get(self.sub) or f".{self.sub}"
        return base

    def count(self) -> int:
        es = 2 if (self.sub and self.ftype in ("T", "C", "R")) else ELEMENT_SIZE.get(self.ftype, 2)
        return max(1, self.size // es) if self.size else 1


@dataclass
class PcccMessage:
    cmd: int
    sts: int
    tns: int
    dst: int | None = None
    src: int | None = None
    fnc: int | None = None
    ext_sts: int | None = None
    data: bytes = b""
    is_reply: bool = False
    description: str = ""
    action: str = "other"           # read · write · mwrite · diag · other
    address: TypedAddress | None = None
    write_data: bytes = b""
    mask: bytes = b""
    errors: list[str] = field(default_factory=list)

    @property
    def request_cmd(self) -> int:
        return self.cmd & ~0x40

    @property
    def status_text(self) -> str:
        return sts_text(self.sts, self.ext_sts)

    @property
    def ok(self) -> bool:
        return self.sts == 0


def sts_text(sts: int, ext: int | None = None) -> str:
    if sts == 0:
        return "OK"
    parts = []
    if sts & 0xF0:
        hi = sts & 0xF0
        if hi == 0xF0 and ext is not None:
            parts.append(tr("EXT STS {ext:02X}h: {get}").format(ext=ext, get=EXT_STS.get(ext) or tr('código desconocido')))
        else:
            parts.append(STS_REMOTE.get(hi) or tr("Error remoto {code:02X}h").format(code=hi))
    if sts & 0x0F:
        parts.append(STS_LOCAL.get(sts & 0x0F, tr("Error local {code:02X}h").format(code=sts & 0x0F)))
    return f"STS {sts:02X}h · " + " · ".join(parts)


def _field(data: bytes, pos: int) -> tuple[int, int]:
    """Campo de dirección: 1 byte, o FFh seguido de 2 bytes (little-endian)."""
    if data[pos] == 0xFF:
        return struct.unpack_from("<H", data, pos + 1)[0], pos + 3
    return data[pos], pos + 1


def parse_typed_address(data: bytes, fields: int) -> tuple[TypedAddress, int]:
    size = data[0]
    pos = 1
    file_no, pos = _field(data, pos)
    ftype_code = data[pos]; pos += 1
    elem, pos = _field(data, pos)
    sub = None
    if fields == 3:
        sub, pos = _field(data, pos)
    ftype = FILE_TYPES.get(ftype_code, f"?{ftype_code:02X}")
    return TypedAddress(size, file_no, ftype, elem, sub), pos


def decode(msg: bytes, with_nodes: bool = True) -> PcccMessage:
    """Decodifica un mensaje PCCC. Lanza ValueError si es demasiado corto."""
    off = 2 if with_nodes else 0
    if len(msg) < off + 4:
        raise ValueError(tr("Mensaje PCCC demasiado corto ({len} bytes)").format(len=len(msg)))
    dst, src = (msg[0], msg[1]) if with_nodes else (None, None)
    cmd, sts = msg[off], msg[off + 1]
    tns = struct.unpack_from("<H", msg, off + 2)[0]
    m = PcccMessage(cmd, sts, tns, dst, src, is_reply=bool(cmd & 0x40))
    body = msg[off + 4:]
    base = m.request_cmd
    if m.is_reply:
        if sts == 0xF0 and body:
            m.ext_sts, body = body[0], body[1:]
        m.data = body
        m.description = tr("Respuesta")
        return m
    if base in (0x0F, 0x06):
        if not body:
            m.errors.append(tr("Falta el código de función (FNC)"))
            m.description = tr("Comando {base:02X}h").format(base=base)
            return m
        m.fnc, body = body[0], body[1:]
        if base == 0x06:
            m.action = "diag"
            m.description = CMD_06_FNC.get(m.fnc, tr("Diagnóstico FNC {fnc:02X}h").format(fnc=m.fnc))
            m.data = body
            return m
        action, desc, fields = CMD_0F_FNC.get(m.fnc, ("other", tr("Comando 0Fh FNC {fnc:02X}h").format(fnc=m.fnc), 0))
        m.action, m.description = action, desc
        if fields and body:
            try:
                m.address, pos = parse_typed_address(body, fields)
            except (IndexError, struct.error):
                m.errors.append(tr("Dirección incompleta"))
                return m
            rest = body[pos:]
            if action == "mwrite":
                m.mask, m.write_data = rest[:2], rest[2:]
            elif action == "write":
                m.write_data = rest
        else:
            m.data = body
        return m
    m.description = CMD_SIMPLE.get(base) or tr("Comando {base:02X}h").format(base=base)
    m.data = body
    return m


# -- valores -------------------------------------------------------------------------------
def decode_values(addr: TypedAddress | None, data: bytes, limit: int = 12) -> str:
    """Texto legible de los datos leídos/escritos según el tipo de archivo."""
    if not data:
        return ""
    if addr is None:
        return data[:24].hex(" ").upper() + (" …" if len(data) > 24 else "")
    t = addr.ftype
    vals: list[str] = []
    try:
        if t == "F":
            vals = [f"{v:.6g}" for v in struct.unpack(f"<{len(data) // 4}f", data[:len(data) // 4 * 4])]
        elif t == "L":
            vals = [str(v) for v in struct.unpack(f"<{len(data) // 4}i", data[:len(data) // 4 * 4])]
        elif t in ("T", "C", "R") and not addr.sub and len(data) % 6 == 0:
            for i in range(0, len(data), 6):
                ctrl, a, b = struct.unpack_from("<Hhh", data, i)
                names = {"T": ("EN", "TT", "DN"), "C": ("CU", "CD", "DN"), "R": ("EN", "EU", "DN")}[t]
                flags = " ".join(n for n, bit in zip(names, (15, 14, 13)) if ctrl >> bit & 1) or "—"
                k = ("PRE", "ACC") if t != "R" else ("LEN", "POS")
                vals.append(f"[{flags} {k[0]}={a} {k[1]}={b}]")
        elif t == "ST" and len(data) >= 2:
            n = struct.unpack_from("<H", data)[0]
            raw = data[2:84]
            swapped = bytes(b for i in range(0, len(raw) - 1, 2) for b in (raw[i + 1], raw[i]))
            vals = [repr(swapped[:n].decode("latin-1", "replace"))]
        elif t in ("B", "S", "O", "I"):
            vals = [f"{v:016b}" for v in struct.unpack(f"<{len(data) // 2}H", data[:len(data) // 2 * 2])]
        else:   # N, A, subelementos de T/C/R…
            vals = [str(v) for v in struct.unpack(f"<{len(data) // 2}h", data[:len(data) // 2 * 2])]
    except struct.error:
        return data.hex(" ").upper()
    more = f" … (+{len(vals) - limit})" if len(vals) > limit else ""
    return ", ".join(vals[:limit]) + more


def processor_type(data: bytes) -> str | None:
    """Tipo de procesador en la respuesta a «Estado de diagnóstico» (CMD 06h FNC 03h)."""
    if len(data) >= 16:
        try:
            text = data[5:16].decode("ascii", "ignore").strip()
            return text or None
        except Exception:
            return None
    return None


# -- construcción (pruebas, simulador y capturas de ejemplo) -------------------------------
def _enc_field(v: int) -> bytes:
    return bytes((v,)) if v < 0xFF else b"\xff" + struct.pack("<H", v)


FTYPE_CODE = {"O": 0x82, "I": 0x83, "S": 0x84, "B": 0x85, "T": 0x86, "C": 0x87, "R": 0x88,
              "N": 0x89, "F": 0x8A, "ST": 0x8D, "A": 0x8E, "L": 0x91}


def build_read(tns: int, ftype: str, file_no: int, elem: int, size: int, sub: int = 0,
               dst: int | None = 1, src: int | None = 0) -> bytes:
    head = bytes((dst, src)) if dst is not None else b""
    return (head + bytes((0x0F, 0x00)) + struct.pack("<H", tns) + bytes((0xA2, size)) + _enc_field(file_no)
            + bytes((FTYPE_CODE[ftype],)) + _enc_field(elem) + _enc_field(sub))


def build_write(tns: int, ftype: str, file_no: int, elem: int, data: bytes, sub: int = 0,
                dst: int | None = 1, src: int | None = 0) -> bytes:
    head = bytes((dst, src)) if dst is not None else b""
    return (head + bytes((0x0F, 0x00)) + struct.pack("<H", tns) + bytes((0xAA, len(data)))
            + _enc_field(file_no) + bytes((FTYPE_CODE[ftype],)) + _enc_field(elem) + _enc_field(sub) + data)


def build_reply(request: bytes, data: bytes = b"", sts: int = 0, ext: int | None = None,
                with_nodes: bool = True) -> bytes:
    off = 2 if with_nodes else 0
    head = bytes((request[1], request[0])) if with_nodes else b""
    cmd = request[off] | 0x40
    tail = (bytes((ext,)) if sts == 0xF0 and ext is not None else b"") + data
    return head + bytes((cmd, sts)) + request[off + 2:off + 4] + tail
