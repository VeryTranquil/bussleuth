"""CRC16 Modbus (polinomio 0xA001 reflejado, valor inicial 0xFFFF)."""


def _make_table() -> tuple[int, ...]:
    table = []
    for i in range(256):
        crc = i
        for _ in range(8):
            crc = (crc >> 1) ^ 0xA001 if crc & 1 else crc >> 1
        table.append(crc)
    return tuple(table)


_TABLE = _make_table()


def crc16(data: bytes) -> int:
    crc = 0xFFFF
    for b in data:
        crc = (crc >> 8) ^ _TABLE[(crc ^ b) & 0xFF]
    return crc


def append_crc(frame: bytes) -> bytes:
    """Añade el CRC en orden little-endian (byte bajo primero), como exige RTU."""
    c = crc16(frame)
    return bytes(frame) + bytes((c & 0xFF, c >> 8))


def check_crc(frame: bytes) -> bool:
    if len(frame) < 3:
        return False
    return crc16(frame[:-2]) == (frame[-2] | (frame[-1] << 8))
