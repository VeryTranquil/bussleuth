"""Transporte serie (RS-485 mediante adaptador USB) con pyserial."""

from __future__ import annotations

import os
from dataclasses import asdict, dataclass

import serial
from serial.tools import list_ports

from ..core.errors import TransportError
from .base import Transport
from ..i18n import tr

PARITY_NAMES = {"N": tr("Ninguna"), "E": tr("Par"), "O": tr("Impar")}
_PARITY = {"N": serial.PARITY_NONE, "E": serial.PARITY_EVEN, "O": serial.PARITY_ODD}
_STOPBITS = {1: serial.STOPBITS_ONE, 2: serial.STOPBITS_TWO}


@dataclass
class SerialConfig:
    port: str = ""
    baudrate: int = 9600
    parity: str = "N"   # N / E / O
    stopbits: int = 1
    bytesize: int = 8

    def short(self) -> str:
        return f"{self.baudrate} {self.bytesize}{self.parity}{self.stopbits}"

    def label(self) -> str:
        return self.port

    def to_dict(self) -> dict:
        return asdict(self)


def list_serial_ports() -> list[tuple[str, str]]:
    """[(dispositivo, descripción)] ordenado de forma natural (COM2 antes que COM10)."""
    ports = []
    for p in list_ports.comports():
        desc = p.description if p.description and p.description != "n/a" else ""
        ports.append((p.device, desc))

    def key(item):
        dev = item[0]
        digits = "".join(ch for ch in dev if ch.isdigit())
        return (dev.rstrip("0123456789"), int(digits) if digits else 0)

    return sorted(ports, key=key)


class UnsupportedSettings(TransportError):
    """El puerto sigue abierto, pero el adaptador/driver rechaza esa configuración."""


class SerialTransport(Transport):
    kind = "serial"

    def __init__(self, config: SerialConfig):
        self.config = config
        self._ser: serial.Serial | None = None

    # -- ciclo de vida --------------------------------------------------------------
    def open(self) -> None:
        if not self.config.port:
            raise TransportError(tr("No se ha seleccionado ningún puerto"))
        self.close()
        try:
            self._ser = serial.Serial(
                port=self.config.port,
                baudrate=self.config.baudrate,
                bytesize=self.config.bytesize,
                parity=_PARITY[self.config.parity],
                stopbits=_STOPBITS[self.config.stopbits],
                timeout=0.1,
                write_timeout=2.0,
            )
        except Exception as e:   # SerialException, OSError, ValueError, termios.error…
            self._ser = None
            raise TransportError(tr("No se pudo abrir {port} a {short}: {clean}").format(port=self.config.port, short=self.config.short(), clean=_clean(e))) from e

    def close(self) -> None:
        if self._ser is not None:
            try:
                self._ser.close()
            except Exception:
                pass
            self._ser = None

    @property
    def is_open(self) -> bool:
        return self._ser is not None and self._ser.is_open

    def reconfigure(self, config: SerialConfig) -> None:
        """Cambia parámetros en caliente; reabre si cambia el puerto."""
        if not self.is_open or config.port != self.config.port:
            self.config = config
            self.open()
            return
        self.config = config
        try:
            self._ser.baudrate = config.baudrate
            self._ser.parity = _PARITY[config.parity]
            self._ser.stopbits = _STOPBITS[config.stopbits]
            self._ser.bytesize = config.bytesize
        except Exception as e:   # p. ej. el adaptador no admite 2 bits de parada o esa paridad
            raise UnsupportedSettings(tr("El puerto {port} no admite {short}: {clean}").format(port=config.port, short=config.short(), clean=_clean(e))) from e

    # -- E/S ---------------------------------------------------------------------------
    def _require(self) -> serial.Serial:
        if self._ser is None:
            raise TransportError(tr("Puerto cerrado"))
        return self._ser

    def write(self, data: bytes) -> None:
        if self.listen_only:
            raise TransportError(tr("Modo solo escucha: transmisión bloqueada"))
        ser = self._require()
        try:
            ser.write(data)
            ser.flush()
        except Exception as e:  # SerialException, OSError, termios.error...
            raise TransportError(tr("Error escribiendo en {port}: {clean}").format(port=self.config.port, clean=_clean(e))) from e

    def read(self, size: int, timeout: float) -> bytes:
        ser = self._require()
        try:
            ser.timeout = max(timeout, 0.0)
            return ser.read(size)
        except Exception as e:
            # TypeError: pyserial en Linux cuando el dispositivo desaparece a mitad de lectura
            raise TransportError(tr("Error leyendo de {port}: {clean}").format(port=self.config.port, clean=_clean(e))) from e

    def discard_input(self) -> None:
        ser = self._require()
        try:
            ser.reset_input_buffer()
        except Exception as e:  # SerialException, OSError, termios.error...
            raise TransportError(tr("Puerto {port} no disponible: {clean}").format(port=self.config.port, clean=_clean(e))) from e

    def check_alive(self) -> None:
        # Algunos drivers USB-serie (p. ej. CH340 en Windows) no dan error al desenchufar:
        # solo dejan de llegar bytes. Se comprueba si el puerto sigue en el sistema.
        port = self.config.port
        if os.name != "nt" and os.path.exists(port):
            return
        if not any(p.device == port for p in list_ports.comports()) and not os.path.exists(port):
            self.close()
            raise TransportError(tr("El puerto {port} ha desaparecido (¿adaptador desconectado?)").format(port=port))

    def describe(self) -> str:
        return f"{self.config.port} {self.config.short()}"

    @property
    def char_time(self) -> float:
        bits = 1 + self.config.bytesize + (0 if self.config.parity == "N" else 1) + self.config.stopbits
        return bits / self.config.baudrate


def _clean(e: Exception) -> str:
    msg = str(e)
    if "Invalid argument" in msg or "(22," in msg or "Parámetro incorrecto" in msg or "parameter is incorrect" in msg:
        return tr("el adaptador o su driver no admite esta combinación de parámetros")
    if "PermissionError" in msg or "Acceso denegado" in msg or "Access is denied" in msg:
        return tr("acceso denegado (¿otro programa tiene el puerto abierto?)")
    if "FileNotFoundError" in msg or "could not open port" in msg and "No such file" in msg:
        return tr("el puerto no existe (¿adaptador desconectado?)")
    return msg
