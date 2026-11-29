"""Transporte TCP (Modbus TCP o RTU encapsulado en TCP a través de una pasarela)."""

from __future__ import annotations

import socket
from dataclasses import asdict, dataclass

from ..core.errors import TransportError
from .base import Transport
from ..i18n import tr

TCP_FRAMINGS = {
    "mbap": tr("Modbus TCP (MBAP)"),
    "rtu": tr("RTU sobre TCP (pasarela transparente)"),
}


@dataclass
class TcpConfig:
    host: str = ""
    port: int = 502
    framing: str = "mbap"          # mbap | rtu
    connect_timeout: float = 3.0

    def short(self) -> str:
        return f"{self.host}:{self.port}" + (tr(" · RTU/TCP") if self.framing == "rtu" else "")

    def label(self) -> str:
        return f"{self.host}:{self.port}"

    def to_dict(self) -> dict:
        return asdict(self)


class TcpTransport(Transport):
    kind = "tcp"

    def __init__(self, config: TcpConfig):
        self.config = config
        self._sock: socket.socket | None = None

    @property
    def framing(self) -> str:
        return self.config.framing

    # -- ciclo de vida --------------------------------------------------------------
    def open(self) -> None:
        if not self.config.host.strip():
            raise TransportError(tr("No se ha indicado la dirección IP / host"))
        self.close()
        addr = (self.config.host.strip(), int(self.config.port))
        try:
            sock = socket.create_connection(addr, timeout=self.config.connect_timeout)
        except socket.timeout as e:
            raise TransportError(tr("Sin respuesta de {label} (¿IP correcta? ¿misma red? ¿cortafuegos?)").format(label=self.config.label())) from e
        except ConnectionRefusedError as e:
            raise TransportError(tr("{label} rechazó la conexión (¿puerto correcto? ¿servidor Modbus TCP activo?)").format(label=self.config.label())) from e
        except socket.gaierror as e:
            raise TransportError(tr("No se encuentra el host «{host}»").format(host=self.config.host)) from e
        except OSError as e:
            raise TransportError(tr("No se pudo conectar a {label}: {strerror_or_e}").format(label=self.config.label(), strerror_or_e=e.strerror or e)) from e
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        self._sock = sock

    def close(self) -> None:
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass
            self._sock = None

    @property
    def is_open(self) -> bool:
        return self._sock is not None

    def reconfigure(self, config) -> None:
        if config != self.config or not self.is_open:
            self.config = config
            self.open()

    # -- E/S ---------------------------------------------------------------------------
    def _require(self) -> socket.socket:
        if self._sock is None:
            raise TransportError(tr("Conexión TCP cerrada"))
        return self._sock

    def _closed(self) -> TransportError:
        self.close()
        return TransportError(tr("{label} cerró la conexión TCP").format(label=self.config.label()))

    def write(self, data: bytes) -> None:
        if self.listen_only:
            raise TransportError(tr("Modo solo escucha: transmisión bloqueada"))
        sock = self._require()
        try:
            sock.settimeout(5.0)
            sock.sendall(data)
        except OSError as e:
            self.close()
            raise TransportError(tr("Error enviando a {label}: {strerror_or_e}").format(label=self.config.label(), strerror_or_e=e.strerror or e)) from e

    def read(self, size: int, timeout: float) -> bytes:
        sock = self._require()
        try:
            sock.settimeout(max(timeout, 0.0))
            data = sock.recv(size)
        except (socket.timeout, BlockingIOError):
            return b""
        except OSError as e:
            self.close()
            raise TransportError(tr("Error leyendo de {label}: {strerror_or_e}").format(label=self.config.label(), strerror_or_e=e.strerror or e)) from e
        if not data:
            raise self._closed()
        return data

    def discard_input(self) -> None:
        sock = self._require()
        try:
            sock.settimeout(0.0)
            while True:
                data = sock.recv(4096)
                if not data:
                    raise self._closed()
        except (BlockingIOError, socket.timeout):
            pass
        except OSError as e:
            self.close()
            raise TransportError(tr("Conexión con {label} perdida: {strerror_or_e}").format(label=self.config.label(), strerror_or_e=e.strerror or e)) from e

    def describe(self) -> str:
        return f"TCP {self.config.short()}"
