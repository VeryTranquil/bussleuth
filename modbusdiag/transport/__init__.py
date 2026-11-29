"""Transportes: mueven bytes, no saben nada de Modbus."""

from .base import Transport
from .serial_transport import SerialConfig, SerialTransport, list_serial_ports
from .tcp_transport import TCP_FRAMINGS, TcpConfig, TcpTransport


def make_transport(config) -> Transport:
    """Crea el transporte adecuado para una configuración (serie o TCP)."""
    if isinstance(config, TcpConfig):
        return TcpTransport(config)
    if is_demo_port(getattr(config, "port", "")):
        from ..sim import make_demo_transport
        return make_demo_transport(config)
    return SerialTransport(config)


DEMO_PORT = "DEMO"


def is_demo_port(port: str) -> bool:
    """El puerto «DEMO» conecta con un medidor simulado dentro de la propia app."""
    return (port or "").strip().upper() == DEMO_PORT


__all__ = ["Transport", "SerialConfig", "SerialTransport", "list_serial_ports", "TcpConfig",
           "TcpTransport", "TCP_FRAMINGS", "make_transport", "DEMO_PORT", "is_demo_port"]
