"""Construcción y análisis de PDU Modbus. Independiente del transporte (RTU o TCP)."""

from __future__ import annotations

import struct

from .errors import ModbusExceptionResponse, ModbusInvalidResponse
from ..i18n import tr

READ_COILS = 0x01
READ_DISCRETE_INPUTS = 0x02
READ_HOLDING_REGISTERS = 0x03
READ_INPUT_REGISTERS = 0x04
WRITE_SINGLE_COIL = 0x05
WRITE_SINGLE_REGISTER = 0x06
WRITE_MULTIPLE_COILS = 0x0F
WRITE_MULTIPLE_REGISTERS = 0x10
ENCAPSULATED_INTERFACE = 0x2B   # MEI 0x0E = Read Device Identification

BIT_READ_FUNCTIONS = (READ_COILS, READ_DISCRETE_INPUTS)
REGISTER_READ_FUNCTIONS = (READ_HOLDING_REGISTERS, READ_INPUT_REGISTERS)
READ_FUNCTIONS = BIT_READ_FUNCTIONS + REGISTER_READ_FUNCTIONS
WRITE_FUNCTIONS = (WRITE_SINGLE_COIL, WRITE_SINGLE_REGISTER, WRITE_MULTIPLE_COILS,
                   WRITE_MULTIPLE_REGISTERS)

MAX_READ = {1: 2000, 2: 2000, 3: 125, 4: 125}

FUNCTION_NAMES = {
    READ_COILS: tr("01 Leer bobinas"),
    READ_DISCRETE_INPUTS: tr("02 Leer entradas discretas"),
    READ_HOLDING_REGISTERS: tr("03 Leer holding"),
    READ_INPUT_REGISTERS: tr("04 Leer input"),
    WRITE_SINGLE_COIL: tr("05 Escribir bobina"),
    WRITE_SINGLE_REGISTER: tr("06 Escribir registro"),
    WRITE_MULTIPLE_COILS: tr("15 Escribir bobinas"),
    WRITE_MULTIPLE_REGISTERS: tr("16 Escribir registros"),
    ENCAPSULATED_INTERFACE: tr("43 Identificación"),
}

READ_FUNCTION_LABELS = {
    1: tr("01 · Bobinas (coils)"),
    2: tr("02 · Entradas discretas"),
    3: tr("03 · Holding registers"),
    4: tr("04 · Input registers"),
}

DEVICE_ID_OBJECTS = {
    0x00: tr("Fabricante"), 0x01: tr("Código de producto"), 0x02: tr("Versión"),
    0x03: tr("URL del fabricante"), 0x04: tr("Nombre del producto"), 0x05: tr("Modelo"),
    0x06: tr("Aplicación de usuario"),
}

_EXCEPTIONS = {
    0x01: tr("Función ilegal"),
    0x02: tr("Dirección de datos ilegal"),
    0x03: tr("Valor de datos ilegal"),
    0x04: tr("Fallo del dispositivo esclavo"),
    0x05: tr("Reconocido (procesando)"),
    0x06: tr("Esclavo ocupado"),
    0x08: tr("Error de paridad de memoria"),
    0x0A: tr("Ruta de gateway no disponible"),
    0x0B: tr("Destino del gateway no responde"),
}


def exception_text(code: int) -> str:
    return _EXCEPTIONS.get(code, "Desconocida")


def _check_u16(name: str, value: int) -> None:
    if not 0 <= value <= 0xFFFF:
        raise ValueError(tr("{name} fuera de rango (0–65535): {value}").format(name=name, value=value))


def read_request(function: int, address: int, count: int) -> bytes:
    if function not in READ_FUNCTIONS:
        raise ValueError(tr("Función de lectura no soportada: {function}").format(function=function))
    _check_u16(tr("Dirección"), address)
    limit = MAX_READ[function]
    if not 1 <= count <= limit:
        raise ValueError(tr("Cantidad fuera de rango (1–{limit}): {count}").format(limit=limit, count=count))
    if address + count > 0x10000:
        raise ValueError(tr("La lectura sobrepasa la dirección 65535"))
    return struct.pack(">BHH", function, address, count)


# Compatibilidad con el nombre anterior
read_registers_request = read_request


def write_single_request(address: int, value: int) -> bytes:
    _check_u16(tr("Dirección"), address)
    _check_u16(tr("Valor"), value)
    return struct.pack(">BHH", WRITE_SINGLE_REGISTER, address, value)


def write_multiple_request(address: int, values: list[int]) -> bytes:
    _check_u16(tr("Dirección"), address)
    if not 1 <= len(values) <= 123:
        raise ValueError(tr("Cantidad de registros fuera de rango (1–123)"))
    for v in values:
        _check_u16(tr("Valor"), v)
    return struct.pack(f">BHHB{len(values)}H", WRITE_MULTIPLE_REGISTERS, address,
                       len(values), len(values) * 2, *values)


def write_coil_request(address: int, on: bool) -> bytes:
    _check_u16(tr("Dirección"), address)
    return struct.pack(">BHH", WRITE_SINGLE_COIL, address, 0xFF00 if on else 0x0000)


def pack_bits(bits: list[int]) -> bytes:
    out = bytearray((len(bits) + 7) // 8)
    for i, b in enumerate(bits):
        if b:
            out[i // 8] |= 1 << (i % 8)
    return bytes(out)


def unpack_bits(data: bytes, count: int) -> list[int]:
    return [(data[i // 8] >> (i % 8)) & 1 for i in range(count)]


def write_coils_request(address: int, bits: list[int]) -> bytes:
    _check_u16(tr("Dirección"), address)
    if not 1 <= len(bits) <= 1968:
        raise ValueError(tr("Cantidad de bobinas fuera de rango (1–1968)"))
    data = pack_bits(bits)
    return struct.pack(">BHHB", WRITE_MULTIPLE_COILS, address, len(bits), len(data)) + data


def device_id_request(read_code: int = 1, object_id: int = 0) -> bytes:
    return bytes((ENCAPSULATED_INTERFACE, 0x0E, read_code, object_id))


def expected_read_pdu_length(function: int, count: int) -> int:
    if function in BIT_READ_FUNCTIONS:
        return 2 + (count + 7) // 8
    return 2 + count * 2


def expected_pdu_length(function: int, pdu_head: bytes) -> int | None:
    """Longitud total esperada de la PDU de respuesta, o None si aún no se puede saber.

    `pdu_head` son los bytes de PDU recibidos hasta ahora (empezando por el código de función).
    """
    if not pdu_head:
        return None
    func = pdu_head[0]
    if func & 0x80:
        return 2
    if func != function:
        return None  # respuesta inesperada: el framer decidirá por silencio
    if func in READ_FUNCTIONS:
        return 2 + pdu_head[1] if len(pdu_head) >= 2 else None
    if func in WRITE_FUNCTIONS:
        return 5
    return None   # p. ej. FC43: longitud variable, se detecta por silencio


def check_exception(pdu: bytes, function: int, raw: bytes = b"") -> None:
    if pdu and pdu[0] == (function | 0x80):
        if len(pdu) < 2:
            raise ModbusInvalidResponse(tr("Respuesta de excepción truncada"), raw)
        raise ModbusExceptionResponse(pdu[1], function, raw)


def parse_read_response(pdu: bytes, function: int, count: int, raw: bytes = b"") -> list[int]:
    """Devuelve registros (03/04) o bits 0/1 (01/02)."""
    check_exception(pdu, function, raw)
    if not pdu or pdu[0] != function:
        raise ModbusInvalidResponse(
            tr("Código de función inesperado: {pdu_0:02X}h").format(pdu_0=pdu[0]) if pdu else tr("PDU vacía"), raw)
    if len(pdu) < 2 or len(pdu) != 2 + pdu[1]:
        raise ModbusInvalidResponse(tr("Longitud de respuesta incoherente con el contador de bytes"), raw)
    expected = expected_read_pdu_length(function, count) - 2
    if pdu[1] != expected:
        unit = tr("bytes de bits") if function in BIT_READ_FUNCTIONS else "bytes"
        raise ModbusInvalidResponse(tr("Se esperaban {expected} {unit} y llegaron {pdu_1}").format(expected=expected, unit=unit, pdu_1=pdu[1]), raw)
    if function in BIT_READ_FUNCTIONS:
        return unpack_bits(pdu[2:], count)
    return list(struct.unpack(f">{count}H", pdu[2:]))


def parse_write_response(pdu: bytes, request: bytes, raw: bytes = b"") -> None:
    function = request[0]
    check_exception(pdu, function, raw)
    if len(pdu) != 5 or pdu[:5] != request[:5]:
        raise ModbusInvalidResponse(tr("La confirmación de escritura no coincide con la petición"), raw)


def parse_device_id_response(pdu: bytes, raw: bytes = b"") -> tuple[int, int, dict[int, str]]:
    """Devuelve (more_follows, next_object_id, {id: texto})."""
    check_exception(pdu, ENCAPSULATED_INTERFACE, raw)
    if len(pdu) < 7 or pdu[0] != ENCAPSULATED_INTERFACE or pdu[1] != 0x0E:
        raise ModbusInvalidResponse(tr("Respuesta de identificación no válida"), raw)
    more, next_id, n = pdu[4], pdu[5], pdu[6]
    objects: dict[int, str] = {}
    pos = 7
    for _ in range(n):
        if pos + 2 > len(pdu):
            raise ModbusInvalidResponse(tr("Objeto de identificación truncado"), raw)
        oid, length = pdu[pos], pdu[pos + 1]
        value = pdu[pos + 2:pos + 2 + length]
        if len(value) != length:
            raise ModbusInvalidResponse(tr("Objeto de identificación truncado"), raw)
        objects[oid] = value.decode("latin-1", "replace").strip("\x00 ")
        pos += 2 + length
    return more, next_id, objects
