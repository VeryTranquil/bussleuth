"""Interfaz común de transporte.

Un transporte solo abre/cierra el medio y lee/escribe bytes. Para añadir Modbus TCP
se implementa `TcpTransport(Transport)` con `kind = "tcp"` y un framer MBAP.
"""

from __future__ import annotations

from abc import ABC, abstractmethod


class Transport(ABC):
    kind: str = "?"
    listen_only: bool = False     # modo solo escucha: cualquier write() se rechaza

    @abstractmethod
    def open(self) -> None:
        """Abre el medio. Lanza TransportError si falla."""

    @abstractmethod
    def close(self) -> None: ...

    @property
    @abstractmethod
    def is_open(self) -> bool: ...

    @abstractmethod
    def write(self, data: bytes) -> None:
        """Escribe todos los bytes (bloquea hasta que salen). Lanza TransportError."""

    @abstractmethod
    def read(self, size: int, timeout: float) -> bytes:
        """Lee hasta `size` bytes esperando como máximo `timeout` s. Puede devolver menos."""

    @abstractmethod
    def discard_input(self) -> None:
        """Descarta bytes pendientes en el búfer de entrada."""

    def reconfigure(self, config) -> None:
        """Aplica una nueva configuración (por defecto: cerrar y reabrir)."""
        self.close()
        self.config = config
        self.open()

    def read_available(self, timeout: float) -> bytes:
        """Espera hasta `timeout` al primer byte y devuelve todo lo que haya llegado."""
        first = self.read(1, timeout)
        if not first:
            return b""
        return first + self.read(4096, 0)

    def check_alive(self) -> None:
        """Lanza TransportError si el medio ha desaparecido (por defecto no comprueba nada)."""

    @abstractmethod
    def describe(self) -> str:
        """Descripción corta para la interfaz, p. ej. 'COM5 19200 8N1'."""

    @property
    def char_time(self) -> float:
        """Duración de un carácter en segundos (0 en transportes sin temporización)."""
        return 0.0

    @property
    def byte_time(self) -> float:
        return self.char_time
