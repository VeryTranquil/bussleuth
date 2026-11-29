from ..i18n import tr
"""Jerarquía de errores Modbus. Cada clase corresponde a un contador de diagnóstico."""


class ModbusError(Exception):
    """Error base."""

    def __init__(self, message: str = "", raw: bytes = b""):
        super().__init__(message)
        self.raw = raw


class ModbusTimeout(ModbusError):
    """No llegó ningún byte en el tiempo de espera."""


class ModbusCrcError(ModbusError):
    """Llegó una trama pero su CRC no es válido."""


class ModbusInvalidResponse(ModbusError):
    """Trama recibida pero malformada o inesperada (longitud, función, etc.)."""


class ModbusWrongSlave(ModbusInvalidResponse):
    """Respondió un esclavo con un ID distinto del consultado."""

    def __init__(self, message: str, raw: bytes, unit: int):
        super().__init__(message, raw)
        self.unit = unit


class ModbusExceptionResponse(ModbusError):
    """El esclavo respondió con una excepción Modbus (función | 0x80)."""

    def __init__(self, code: int, function: int, raw: bytes = b""):
        from .pdu import exception_text

        super().__init__(tr("Excepción Modbus {code:02X}h: {exception_text}").format(code=code, exception_text=exception_text(code)), raw)
        self.code = code
        self.function = function


class TransportError(ModbusError):
    """Fallo del medio físico (puerto desaparecido, socket cerrado...). Dispara reconexión."""


class WriteBlockedError(ModbusError):
    """Se intentó escribir con el interruptor de escritura desactivado."""
