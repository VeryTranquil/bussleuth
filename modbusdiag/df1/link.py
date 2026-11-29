"""Capa de enlace DF1: delimitación, DLE, ACK/NAK/ENQ, BCC/CRC.

Formato (full-duplex):   DLE STX  <datos>  DLE ETX  BCC | CRC(lo, hi)
Formato (half-duplex):   DLE SOH STN DLE STX <datos> DLE ETX BCC | CRC
Dentro de <datos>, el byte 0x10 (DLE) se transmite duplicado (DLE DLE).

Comprobación de errores (publicación 1770-6.5.16):
  * BCC: complemento a dos de la suma de 8 bits de los datos.
  * CRC-16: polinomio 0xA001 (reflejado), valor inicial 0x0000, sobre los datos sin
    duplicar más el byte ETX; se envía byte bajo primero.
Como no siempre se conoce la configuración del canal, el analizador prueba BCC y CRC
(y variantes de CRC) e informa de la que encaja.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from ..core.crc import _TABLE
from ..i18n import tr

DLE, STX, ETX, SOH, ENQ, ACK, NAK, EOT = 0x10, 0x02, 0x03, 0x01, 0x05, 0x06, 0x15, 0x04

KIND_TEXT = {"data": tr("Mensaje"), "ack": "ACK", "nak": "NAK", "enq": "ENQ", "poll": tr("Sondeo"),
             "eot": "EOT", "garbage": tr("Ruido"), "incomplete": tr("Incompleta")}


def df1_crc(data: bytes, init: int = 0x0000) -> int:
    crc = init
    for b in data:
        crc = (crc >> 8) ^ _TABLE[(crc ^ b) & 0xFF]
    return crc


def df1_bcc(data: bytes) -> int:
    return (-sum(data)) & 0xFF


def stuff(data: bytes) -> bytes:
    return data.replace(bytes((DLE,)), bytes((DLE, DLE)))


def build_frame(payload: bytes, check: str = "crc", station: int | None = None) -> bytes:
    """Construye una trama DF1 (para pruebas, simulador y capturas de ejemplo)."""
    head = bytes((DLE, SOH, station, DLE, STX)) if station is not None else bytes((DLE, STX))
    covered = (bytes((station,)) if station is not None else b"") + payload
    if check == "bcc":
        tail = bytes((df1_bcc(covered),))
    else:
        c = df1_crc(covered + bytes((ETX,)))
        tail = bytes((c & 0xFF, c >> 8))
    return head + stuff(payload) + bytes((DLE, ETX)) + tail


# Variantes de CRC que se prueban (la primera es la de la especificación).
CRC_VARIANTS = [
    ("CRC-16", lambda d: df1_crc(d + bytes((ETX,)))),
    (tr("CRC-16 sin ETX"), lambda d: df1_crc(d)),
    (tr("CRC-16 inicio FFFF"), lambda d: df1_crc(d + bytes((ETX,)), 0xFFFF)),
]


@dataclass
class LinkFrame:
    kind: str                       # data · ack · nak · enq · poll · eot · garbage · incomplete
    raw: bytes                      # bytes tal como circularon (con DLE duplicados)
    payload: bytes = b""            # datos de aplicación (sin duplicar): DST SRC CMD STS TNS…
    station: int | None = None      # half-duplex: estación del sondeo o del mensaje
    duplex: str = "full"
    check: str | None = None        # "BCC" | "CRC-16" | variante | None
    check_ok: bool | None = None
    errors: list[str] = field(default_factory=list)
    ts: float = 0.0                 # hora del primer byte de la trama
    bcc_would_match: bool = False   # CRC malo, pero la trama cuadra como BCC


class LinkParser:
    """Analizador de flujo: acepta bytes en trozos arbitrarios y devuelve tramas completas.

    check: "auto" | "bcc" | "crc". Con "auto" aprende el modo de la primera trama válida.
    """

    def __init__(self, check: str = "auto"):
        self.check = check
        self.learned: str | None = None          # "bcc" | "crc" detectado
        self.crc_variant: str | None = None
        self.half_duplex_seen = False
        self._buf = bytearray()
        self._chunks: list[tuple[int, float]] = []   # (posición absoluta, hora) de cada trozo
        self._consumed = 0
        self._total = 0

    # -- API -------------------------------------------------------------------------------
    def feed(self, data: bytes, ts: float = 0.0) -> list[LinkFrame]:
        if data:
            self._chunks.append((self._total, ts))
            self._total += len(data)
            self._buf += data
        return self._parse(final=False)

    def _start_ts(self) -> float:
        ts = 0.0
        for start, t in self._chunks:
            if start <= self._consumed:
                ts = t
            else:
                break
        return ts

    def _emit(self, out: list, frame: LinkFrame, n: int) -> None:
        frame.ts = self._start_ts()
        out.append(frame)
        del self._buf[:n]
        self._consumed += n
        while len(self._chunks) > 1 and self._chunks[1][0] <= self._consumed:
            self._chunks.pop(0)

    def flush(self) -> list[LinkFrame]:
        """Fin de flujo o silencio prolongado: lo pendiente se emite como incompleto/ruido."""
        frames = self._parse(final=True)
        if self._buf:
            raw = bytes(self._buf)
            kind = "incomplete" if raw[:1] == bytes((DLE,)) else "garbage"
            self._emit(frames, LinkFrame(kind, raw, errors=[tr("Trama incompleta (se cortó antes de terminar)")
                                                            if kind == "incomplete" else tr("Bytes fuera de trama")]),
                       len(raw))
        return frames

    def reset(self) -> None:
        self._consumed += len(self._buf)
        self._buf.clear()

    @property
    def mode(self) -> str:
        return self.learned or (self.check if self.check != "auto" else "?")

    # -- interno -------------------------------------------------------------------------
    def _parse(self, final: bool) -> list[LinkFrame]:
        out: list[LinkFrame] = []
        buf = self._buf
        while buf:
            # bytes antes del siguiente DLE: ruido
            if buf[0] != DLE:
                i = buf.find(bytes((DLE,)))
                if i < 0:
                    if not final:
                        break
                    i = len(buf)
                self._emit(out, LinkFrame("garbage", bytes(buf[:i]), errors=[tr("Bytes fuera de trama")]), i)
                continue
            if len(buf) < 2:
                break
            c = buf[1]
            if c in (ACK, NAK, EOT):
                kind = {ACK: "ack", NAK: "nak", EOT: "eot"}[c]
                self._emit(out, LinkFrame(kind, bytes(buf[:2]), duplex="half" if c == EOT else "full"), 2)
                continue
            if c == ENQ:
                # half-duplex: DLE ENQ STN BCC (sondeo del maestro); full-duplex: DLE ENQ
                if len(buf) >= 4 and buf[2] != DLE and df1_bcc(bytes((buf[2],))) == buf[3]:
                    self.half_duplex_seen = True
                    self._emit(out, LinkFrame("poll", bytes(buf[:4]), station=buf[2], duplex="half",
                                              check="BCC", check_ok=True), 4)
                    continue
                if len(buf) < 4 and not final and self.half_duplex_seen:
                    break           # puede ser un sondeo aún incompleto
                self._emit(out, LinkFrame("enq", bytes(buf[:2])), 2)
                continue
            if c in (STX, SOH):
                frame, used = self._parse_message(buf, final)
                if frame is None:
                    break           # faltan bytes
                self._emit(out, frame, used)
                continue
            self._emit(out, LinkFrame("garbage", bytes(buf[:2]), errors=[tr("Secuencia DLE {c:02X}h no válida").format(c=c)]), 2)
        return out

    def _parse_message(self, buf: bytearray, final: bool) -> tuple[LinkFrame | None, int]:
        pos = 2
        station = None
        duplex = "full"
        if buf[1] == SOH:                       # half-duplex: DLE SOH STN DLE STX
            if len(buf) < 5:
                return (self._incomplete(buf, tr("Cabecera half-duplex incompleta")), len(buf)) if final else (None, 0)
            station = buf[2]
            if buf[3] != DLE or buf[4] != STX:
                return LinkFrame("garbage", bytes(buf[:3]), errors=[tr("Cabecera half-duplex no válida")]), 3
            pos = 5
            duplex = "half"
            self.half_duplex_seen = True
        payload = bytearray()
        while True:
            if pos >= len(buf):
                return (self._incomplete(buf, tr("Falta DLE ETX")), len(buf)) if final else (None, 0)
            b = buf[pos]
            if b != DLE:
                payload.append(b); pos += 1; continue
            if pos + 1 >= len(buf):
                return (self._incomplete(buf, tr("Falta DLE ETX")), len(buf)) if final else (None, 0)
            n = buf[pos + 1]
            if n == DLE:
                payload.append(DLE); pos += 2; continue
            if n == ETX:
                pos += 2
                break
            # DLE inesperado dentro de los datos: la trama termina aquí con error
            return LinkFrame("incomplete", bytes(buf[:pos]), bytes(payload), station, duplex,
                             errors=[tr("DLE {n:02X}h inesperado dentro de los datos (¿byte 10h sin duplicar?)").format(n=n)]), pos
        # bytes de comprobación: 1 (BCC) o 2 (CRC). Si aún no se sabe cuál, se esperan 2.
        need = 1 if self.mode == "bcc" else 2
        if len(buf) - pos < need and not final:
            return None, 0
        covered = (bytes((station,)) if station is not None else b"") + bytes(payload)
        frame = LinkFrame("data", b"", bytes(payload), station, duplex)
        used = self._check(frame, covered, buf, pos)
        frame.raw = bytes(buf[:used])
        return frame, used

    def _check(self, frame: LinkFrame, covered: bytes, buf: bytearray, pos: int) -> int:
        tail = bytes(buf[pos:pos + 2])
        bcc_ok = len(tail) >= 1 and df1_bcc(covered) == tail[0]
        crc_hit = None
        if len(tail) == 2:
            got = tail[0] | (tail[1] << 8)
            for name, fn in CRC_VARIANTS:
                if fn(covered) == got or (frame.station is not None and fn(covered[1:]) == got):
                    crc_hit = name
                    break
        mode = self.check if self.check != "auto" else self.learned
        if mode == "bcc" or (mode is None and bcc_ok and not crc_hit):
            frame.check, frame.check_ok = "BCC", bcc_ok
            if bcc_ok and self.check == "auto":
                self.learned = "bcc"
            if not bcc_ok:
                frame.errors.append(tr("BCC recibido {hex} ≠ calculado {df1_bcc:02X}").format(hex=tail[:1].hex().upper() or '—', df1_bcc=df1_bcc(covered)))
            return pos + 1
        # CRC (configurado, aprendido o por defecto)
        frame.check = crc_hit or "CRC-16"
        frame.check_ok = crc_hit is not None
        if crc_hit:
            if self.check == "auto":
                self.learned = "crc"
            self.crc_variant = crc_hit
        else:
            frame.bcc_would_match = bcc_ok
            calc = CRC_VARIANTS[0][1](covered)
            frame.errors.append(tr("CRC recibido {hex} ≠ calculado {calc_0xff:02X} {calc_8:02X}").format(hex=tail.hex(' ').upper() or '—', calc_0xff=calc & 0xFF, calc_8=calc >> 8)
                                + (tr(" (el BCC sí cuadra: ¿canal configurado en BCC?)") if bcc_ok else ""))
        return pos + min(2, len(tail))

    @staticmethod
    def _incomplete(buf: bytearray, why: str) -> LinkFrame:
        return LinkFrame("incomplete", bytes(buf), errors=[why])
