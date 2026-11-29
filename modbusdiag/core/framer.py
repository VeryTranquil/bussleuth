"""Framers: encapsulan una PDU en una ADU y leen/validan la respuesta del transporte.

* `RtuFramer`: [esclavo][PDU][CRC] — RS485, y también «RTU sobre TCP» (pasarelas transparentes).
* `MbapFramer`: Modbus TCP, cabecera MBAP [transacción][protocolo][longitud][unidad][PDU].
"""

from __future__ import annotations

import struct
import time
from abc import ABC, abstractmethod

from .crc import append_crc, check_crc
from .errors import (ModbusCrcError, ModbusInvalidResponse, ModbusTimeout,
                     ModbusWrongSlave)
from .pdu import expected_pdu_length
from ..transport.base import Transport
from ..i18n import tr


class Framer(ABC):
    name = "?"

    @abstractmethod
    def encode(self, unit: int, pdu: bytes) -> bytes: ...

    @abstractmethod
    def receive(self, transport: Transport, function: int, timeout: float) -> bytes:
        """Lee una ADU de respuesta cruda. Lanza ModbusTimeout si no llega nada."""

    @abstractmethod
    def decode(self, raw: bytes, unit: int) -> bytes:
        """Valida la ADU y devuelve la PDU."""

    @abstractmethod
    def checksum_ok(self, raw: bytes) -> bool | None:
        """True/False si el framer usa checksum; None si no aplica."""

    def pre_send_delay(self, transport: Transport) -> float:
        return 0.0

    def extract(self, raw: bytes, unit: int, function: int) -> "FrameCheck":
        """Busca una respuesta válida en lo recibido (validación estricta)."""
        raise NotImplementedError

    def pdu(self, frame: bytes) -> bytes:
        """PDU de una trama ya validada por extract()."""
        raise NotImplementedError

    @property
    def has_echo(self) -> bool:
        """Si en este medio puede aparecer el eco de lo transmitido (solo RS485)."""
        return False


class RtuFramer(Framer):
    """Modbus RTU: [esclavo][PDU][CRC lo][CRC hi]."""

    name = "RTU"

    def __init__(self, silence: float = 0.05):
        # Silencio que se considera fin de trama si su longitud no se puede deducir.
        # Los adaptadores USB en Windows agrupan bytes (~16 ms), así que 3,5 caracteres
        # (≈4 ms a 9600) no es fiable: se usa un margen mayor.
        self.silence = silence

    def encode(self, unit: int, pdu: bytes) -> bytes:
        if not 0 <= unit <= 247:
            raise ValueError(tr("Slave ID fuera de rango (0–247): {unit}").format(unit=unit))
        return append_crc(bytes((unit,)) + pdu)

    def _target_length(self, buf: bytes, function: int) -> int | None:
        if len(buf) < 2:
            return None
        pdu_len = expected_pdu_length(function, buf[1:])
        return None if pdu_len is None else 1 + pdu_len + 2

    def receive(self, transport: Transport, function: int, timeout: float) -> bytes:
        deadline = time.monotonic() + timeout
        buf = bytearray()
        while True:
            target = self._target_length(buf, function)
            if target is not None and len(buf) >= target:
                break
            now = time.monotonic()
            if not buf:
                wait = deadline - now
                if wait <= 0:
                    raise ModbusTimeout(tr("Sin respuesta (timeout)"))
                chunk = transport.read(2, wait)
                if not chunk:
                    raise ModbusTimeout(tr("Sin respuesta (timeout)"))
            elif target is None:
                # Longitud desconocida (aún o nunca): se lee hasta que haya silencio.
                need = 3 - len(buf) if len(buf) < 3 else 256
                chunk = transport.read(need, self.silence if len(buf) >= 3 else
                                       max(self.silence, deadline - now))
                if not chunk:
                    break
            else:
                # Longitud conocida: se da margen para que termine aunque pase el timeout.
                wait = max(deadline - now, 0) + self.silence + transport.byte_time * (target - len(buf))
                chunk = transport.read(target - len(buf), wait)
                if not chunk:
                    break
            buf += chunk
        return bytes(buf)

    def decode(self, raw: bytes, unit: int) -> bytes:
        if len(raw) < 4:
            raise ModbusInvalidResponse(tr("Trama demasiado corta ({len} bytes)").format(len=len(raw)), raw)
        if not check_crc(raw):
            raise ModbusCrcError(tr("CRC incorrecto"), raw)
        if raw[0] != unit:
            raise ModbusWrongSlave(tr("Respondió el esclavo {raw_0} en lugar del {unit}").format(raw_0=raw[0], unit=unit), raw, raw[0])
        return raw[1:-2]

    def checksum_ok(self, raw: bytes) -> bool | None:
        return check_crc(raw) if len(raw) >= 4 else False

    def pre_send_delay(self, transport: Transport) -> float:
        # Silencio de 3,5 caracteres exigido por RTU antes de una nueva trama.
        return 3.5 * transport.char_time

    def extract(self, raw: bytes, unit: int, function: int) -> "FrameCheck":
        return extract_response(raw, unit, function)

    def pdu(self, frame: bytes) -> bytes:
        return frame[1:-2]

    @property
    def has_echo(self) -> bool:
        return True


class MbapFramer(Framer):
    """Modbus TCP: cabecera MBAP de 7 bytes, sin CRC (de eso se encarga TCP)."""

    name = "TCP"

    def __init__(self):
        self._tid = 0
        self.last_tid = 0

    def encode(self, unit: int, pdu: bytes) -> bytes:
        if not 0 <= unit <= 255:
            raise ValueError(tr("Unit ID fuera de rango (0–255): {unit}").format(unit=unit))
        self._tid = (self._tid + 1) & 0xFFFF
        self.last_tid = self._tid
        return struct.pack(">HHHB", self._tid, 0, len(pdu) + 1, unit) + pdu

    def receive(self, transport: Transport, function: int, timeout: float) -> bytes:
        deadline = time.monotonic() + timeout
        buf = bytearray()
        target = 7
        while len(buf) < target:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                if not buf:
                    raise ModbusTimeout(tr("Sin respuesta (timeout)"))
                if len(buf) < 7 or time.monotonic() > deadline + 1.0:
                    break        # trama incompleta: la validación lo explicará
                remaining = 0.05
            chunk = transport.read(target - len(buf), remaining)
            if not chunk:
                if not buf:
                    raise ModbusTimeout(tr("Sin respuesta (timeout)"))
                continue
            buf += chunk
            if len(buf) >= 7 and target == 7:
                length = buf[4] << 8 | buf[5]
                target = 6 + length if 2 <= length <= 254 else len(buf)
                deadline = max(deadline, time.monotonic() + 1.0)
        return bytes(buf)

    def decode(self, raw: bytes, unit: int) -> bytes:
        chk = self.extract(raw, unit, raw[7] if len(raw) > 7 else 0)
        if chk.frame is None:
            raise ModbusInvalidResponse("; ".join(chk.reasons), raw)
        return self.pdu(chk.frame)

    def checksum_ok(self, raw: bytes) -> bool | None:
        return None

    def extract(self, raw: bytes, unit: int, function: int) -> "FrameCheck":
        chk = FrameCheck(None)
        if len(raw) < 8:
            chk.reasons.append(tr("trama TCP demasiado corta ({len} bytes)").format(len=len(raw)))
            return chk
        tid, proto, length, u = struct.unpack(">HHHB", raw[:7])
        func = raw[7]
        if proto != 0:
            chk.reasons.append(tr("identificador de protocolo {proto} ≠ 0").format(proto=proto))
        if tid != self.last_tid:
            chk.reasons.append(tr("transacción {tid} ≠ {last_tid} (respuesta atrasada o de otra petición)").format(tid=tid, last_tid=self.last_tid))
        if 6 + length != len(raw):
            chk.reasons.append(tr("longitud MBAP {length} no coincide con {len} bytes recibidos").format(length=length, len=len(raw) - 6))
        if func not in (function, function | 0x80):
            chk.reasons.append(tr("función {func:02X}h ≠ {function:02X}h / {function_0x80:02X}h").format(func=func, function=function, function_0x80=function | 0x80))
        if u != unit:
            if not chk.reasons:
                chk.other_slave = u
            chk.reasons.append(tr("Unit ID {u} ≠ {unit}").format(u=u, unit=unit))
        if not chk.reasons:
            chk.frame = raw
        return chk

    def pdu(self, frame: bytes) -> bytes:
        return frame[7:]


def framer_for(transport: Transport) -> Framer:
    if transport.kind == "serial":
        return RtuFramer()
    if transport.kind == "tcp":
        return RtuFramer() if getattr(transport, "framing", "mbap") == "rtu" else MbapFramer()
    raise NotImplementedError(tr("Sin framer para transporte '{kind}'").format(kind=transport.kind))


# ======================================================================================
# Validación estricta y análisis de tramas RTU
# ======================================================================================
from dataclasses import dataclass, field  # noqa: E402

from .crc import crc16  # noqa: E402


@dataclass
class FrameCheck:
    """Resultado de buscar una respuesta válida dentro de lo recibido."""
    frame: bytes | None                 # respuesta válida (ID + función + CRC correctos)
    prefix: bytes = b""                 # bytes de ruido descartados antes de la respuesta
    suffix: bytes = b""                 # bytes de ruido descartados después
    reasons: list[str] = field(default_factory=list)
    plausible: bool = False             # ID y función coinciden pero algo más falla
    crc_bad: bool = False
    crc_swapped: bool = False           # el CRC cuadra con sus dos bytes invertidos
    other_slave: int | None = None      # trama válida, pero de otro esclavo


def _frame_len(buf: bytes, function: int) -> int | None:
    """Longitud total de una respuesta RTU que empieza en buf[0] (o None si no se sabe)."""
    if len(buf) < 2:
        return None
    pdu_len = expected_pdu_length(function, buf[1:])
    return None if pdu_len is None else 1 + pdu_len + 2


def extract_response(raw: bytes, unit: int, function: int) -> FrameCheck:
    """Una trama RX solo es respuesta si: 1.er byte = Slave ID pedido, función = la pedida
    (o función + 0x80) y CRC correcto. Si hay ruido alrededor de una respuesta válida, se
    separa. Si no hay ninguna, se explica por qué es «ruido / trama no válida»."""
    valid_funcs = (function, function | 0x80)
    for k in range(max(0, len(raw) - 3)):
        if raw[k] != unit or raw[k + 1] not in valid_funcs:
            continue
        length = _frame_len(raw[k:], function)
        if length is None:            # longitud variable (p. ej. FC43): se valida todo el resto
            length = len(raw) - k
        if k + length > len(raw):
            continue
        cand = raw[k:k + length]
        if check_crc(cand):
            return FrameCheck(cand, raw[:k], raw[k + length:])

    chk = FrameCheck(None)
    if len(raw) >= 4 and check_crc(raw) and raw[1] in valid_funcs and raw[0] != unit:
        chk.other_slave = raw[0]
        chk.reasons.append(tr("trama correcta pero del esclavo {raw_0}, no del {unit}").format(raw_0=raw[0], unit=unit))
        return chk
    if not raw:
        chk.reasons.append(tr("sin datos"))
        return chk
    if raw[0] != unit:
        chk.reasons.append(tr("1.er byte {raw_0:02X}h ≠ Slave ID {unit} ({unit:02X}h)").format(raw_0=raw[0], unit=unit))
    if len(raw) >= 2 and raw[1] not in valid_funcs:
        chk.reasons.append(tr("función {raw_1:02X}h ≠ {function:02X}h / {function_0x80:02X}h").format(raw_1=raw[1], function=function, function_0x80=function | 0x80))
    if len(raw) < 4:
        chk.reasons.append(tr("demasiado corta ({len} bytes)").format(len=len(raw)))
    else:
        calc = crc16(raw[:-2])
        recv = raw[-2] | (raw[-1] << 8)
        if calc != recv:
            chk.crc_bad = True
            chk.reasons.append(tr("CRC recibido {raw_2:02X} {raw_1:02X} ≠ calculado {calc_0xff:02X} {calc_8:02X}").format(raw_2=raw[-2], raw_1=raw[-1], calc_0xff=calc & 0xFF, calc_8=calc >> 8))
            chk.crc_swapped = (raw[-1] | (raw[-2] << 8)) == calc
    expected = _frame_len(raw, function) if len(raw) >= 2 and raw[1] in valid_funcs else None
    if expected is not None and expected != len(raw):
        chk.reasons.append(tr("longitud {len} ≠ {expected} esperada").format(len=len(raw), expected=expected))
    chk.plausible = len(raw) >= 2 and raw[0] == unit and raw[1] in valid_funcs
    return chk


def _structural_lengths(buf: bytes) -> list[int]:
    """Longitudes posibles de una trama (petición o respuesta) que empieza en buf[0]."""
    if len(buf) < 2:
        return []
    f = buf[1]
    out = []
    if f & 0x80:
        out.append(5)
    elif f in (1, 2, 3, 4):
        out.append(8)                                   # petición
        if len(buf) >= 3:
            out.append(5 + buf[2])                      # respuesta
    elif f in (5, 6):
        out.append(8)
    elif f in (15, 16):
        out.append(8)                                   # respuesta
        if len(buf) >= 7:
            out.append(9 + buf[6])                      # petición
    return sorted(set(out))


def split_frames(data: bytes) -> list[bytes]:
    """Separa tramas pegadas (sin silencio entre ellas) usando estructura + CRC."""
    frames: list[bytes] = []
    pos = 0
    while pos < len(data):
        rest = data[pos:]
        cut = next((n for n in _structural_lengths(rest) if 4 <= n <= len(rest) and check_crc(rest[:n])), None)
        if cut is None or cut == len(rest):
            frames.append(rest)
            break
        frames.append(rest[:cut])
        pos += cut
    return frames


def describe_frame(frame: bytes) -> str:
    """Interpretación legible de una trama RTU capturada (modo escucha / ruido)."""
    if len(frame) < 4:
        return tr("Fragmento de {len} byte(s)").format(len=len(frame))
    if not check_crc(frame):
        calc = crc16(frame[:-2])
        swapped = (frame[-1] | (frame[-2] << 8)) == calc
        return (tr("CRC no válido") + (tr(" (sería válido con sus 2 bytes invertidos)") if swapped else "")
                + tr(" · {len} bytes · 1.er byte {frame_0:02X}h · 2.º {frame_1:02X}h").format(len=len(frame), frame_0=frame[0], frame_1=frame[1]))
    u, f = frame[0], frame[1]
    if f & 0x80 and len(frame) == 5:
        return tr("Esclavo {u} · excepción {frame_2:02X}h de la función {f_0x7f:02d}").format(u=u, frame_2=frame[2], f_0x7f=f & 0x7F)
    parts = []
    if f in (1, 2, 3, 4):
        if len(frame) == 8:
            addr, n = frame[2] << 8 | frame[3], frame[4] << 8 | frame[5]
            parts.append(tr("petición: leer {n} desde dirección {addr}").format(n=n, addr=addr))
        if len(frame) == 5 + frame[2]:
            data = frame[3:-2]
            if f in (3, 4) and len(data) % 2 == 0:
                regs = [data[i] << 8 | data[i + 1] for i in range(0, min(len(data), 16), 2)]
                vals = " ".join(f"{r:04X}" for r in regs) + (" …" if len(data) > 16 else "")
                parts.append(tr("respuesta: {len} registro(s) [{vals}]").format(len=len(data) // 2, vals=vals))
            else:
                parts.append(tr("respuesta: {len} byte(s) de bits").format(len=len(data)))
    elif f in (5, 6) and len(frame) == 8:
        parts.append(tr("escritura/confirmación dir {frame_2_8_frame_3} = {frame_4_8_frame_5}").format(frame_2_8_frame_3=frame[2] << 8 | frame[3], frame_4_8_frame_5=frame[4] << 8 | frame[5]))
    elif f in (15, 16):
        parts.append(tr("escritura múltiple") if len(frame) > 8 else tr("confirmación de escritura múltiple"))
    else:
        parts.append(tr("función {f:02X}h").format(f=f))
    return tr("Esclavo {u} · función {f:02d} · ").format(u=u, f=f) + " o ".join(parts)
