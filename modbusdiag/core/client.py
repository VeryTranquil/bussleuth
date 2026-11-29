"""Cliente Modbus maestro, independiente del transporte.

No es thread-safe: lo usa un único hilo (el worker).
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from datetime import datetime
from typing import Callable

from . import pdu as P
from .errors import (ModbusCrcError, ModbusError, ModbusExceptionResponse,
                     ModbusInvalidResponse, ModbusTimeout, ModbusWrongSlave,
                     TransportError, WriteBlockedError)
from .framer import Framer, framer_for
from .stats import DiagStats
from ..transport.base import Transport
from ..i18n import tr


@dataclass
class FrameEvent:
    timestamp: datetime
    direction: str            # "TX" | "RX"
    data: bytes
    crc_ok: bool | None       # None: no aplica (TX o transporte sin checksum)
    note: str = ""
    unit: int | None = None
    is_error: bool = False
    kind: str = ""            # tx · ok · exception · noise · timeout · listen · error

    @property
    def hex(self) -> str:
        return self.data.hex(" ").upper()


@dataclass
class Transaction:
    unit: int
    request: bytes
    response: bytes
    latency: float
    raw_tx: bytes
    raw_rx: bytes = field(default=b"")


class ModbusClient:
    def __init__(self, transport: Transport, framer: Framer | None = None,
                 on_frame: Callable[[FrameEvent], None] | None = None,
                 stats: DiagStats | None = None):
        self.transport = transport
        self.framer = framer or framer_for(transport)
        self.on_frame = on_frame
        self.stats = stats or DiagStats()
        self.timeout = 0.5
        self.retries = 0
        self.writes_enabled = False
        self._last_activity = 0.0
        self._echo_seen = False

    # -- utilidades -------------------------------------------------------------------
    def _emit(self, direction: str, data: bytes, crc_ok: bool | None, note: str = "",
              unit: int | None = None, is_error: bool = False, kind: str = "") -> None:
        if self.on_frame and (data or note):
            self.on_frame(FrameEvent(datetime.now(), direction, data, crc_ok, note, unit, is_error,
                                     kind or ("error" if is_error else "tx" if direction == "TX" else "ok")))

    def _wait_bus_idle(self) -> None:
        gap = self.framer.pre_send_delay(self.transport)
        remaining = self._last_activity + gap - time.monotonic()
        if remaining > 0:
            time.sleep(remaining)

    # -- transacción --------------------------------------------------------------------
    def execute(self, unit: int, request_pdu: bytes, timeout: float | None = None) -> Transaction:
        """Envía una PDU y devuelve la respuesta validada. Reintenta según `retries`.

        Las excepciones Modbus no se reintentan (el esclavo respondió).
        """
        attempts = self.retries + 1
        last_exc: ModbusError | None = None
        for _ in range(attempts):
            try:
                return self._execute_once(unit, request_pdu, timeout or self.timeout)
            except (ModbusExceptionResponse, TransportError):
                raise
            except ModbusError as e:
                last_exc = e
        assert last_exc is not None
        raise last_exc

    def _execute_once(self, unit: int, request_pdu: bytes, timeout: float) -> Transaction:
        function = request_pdu[0]
        adu = self.framer.encode(unit, request_pdu)
        self._wait_bus_idle()
        try:
            self.transport.discard_input()
            t0 = time.monotonic()   # incluye el tiempo de transmisión de la petición
            self.transport.write(adu)
        except TransportError as e:
            self.stats.record_transport_error(str(e))
            self._emit("TX", adu, None, tr("Fallo de transporte: {e}").format(e=e), unit, True)
            raise
        self.stats.record_request(len(adu))
        self._emit("TX", adu, None, P.FUNCTION_NAMES.get(function, tr("Función {function:02X}h").format(function=function)), unit)

        try:
            raw = self._receive_skipping_echo(adu, function, timeout)
        except ModbusTimeout:
            self._last_activity = time.monotonic()
            self.stats.record_timeout()
            self._emit("RX", b"", None, tr("Timeout ({timeout_1000:.0f} ms) — sin respuesta").format(timeout_1000=timeout * 1000), unit, True, "timeout")
            raise
        except TransportError as e:
            self.stats.record_transport_error(str(e))
            self._emit("RX", b"", None, tr("Fallo de transporte: {e}").format(e=e), unit, True)
            raise
        latency = time.monotonic() - t0
        self._last_activity = time.monotonic()
        self.stats.record_rx_bytes(len(raw))
        crc_ok = self.framer.checksum_ok(raw)
        junk_note = ""

        try:
            check = self.framer.extract(raw, unit, function)
            if check.frame is None:
                msg = tr("Ruido / trama no válida: ") + "; ".join(check.reasons)
                if check.crc_swapped:
                    msg += tr(" (el CRC sería correcto con sus 2 bytes invertidos)")
                if check.other_slave is not None:
                    raise ModbusWrongSlave(msg, raw, check.other_slave)
                if check.crc_bad:
                    raise ModbusCrcError(msg, raw)
                err = ModbusInvalidResponse(msg, raw)
                err.noise = True
                raise err
            if check.prefix or check.suffix:
                self.stats.record_junk(len(check.prefix) + len(check.suffix))
                junk = [(tr("{n} byte(s) antes: {hex}") if b is check.prefix else tr("{n} byte(s) después: {hex}")).format(n=len(b), hex=b.hex(' ').upper())
                        for b in (check.prefix, check.suffix) if b]
                junk_note = tr(" · ruido descartado (") + "; ".join(junk) + ")"
                crc_ok = True
            resp = self.framer.pdu(check.frame)
            if resp and resp[0] == (function | 0x80):
                P.check_exception(resp, function, raw)
            if not resp or resp[0] != function:
                raise ModbusInvalidResponse(
                    tr("Función de respuesta {resp_0:02X}h ≠ {function:02X}h").format(resp_0=resp[0], function=function) if resp else tr("PDU vacía"), raw)
            if function in P.READ_FUNCTIONS:
                expected = P.expected_read_pdu_length(function, request_pdu[3] << 8 | request_pdu[4])
                if len(resp) != expected:
                    raise ModbusInvalidResponse(
                        tr("Longitud de PDU {len} ≠ {expected} esperada").format(len=len(resp), expected=expected), raw)
        except ModbusExceptionResponse as e:
            self.stats.record_exception(e.code, latency)
            self._emit("RX", raw, crc_ok, str(e) + junk_note, unit, True, "exception")
            raise
        except ModbusCrcError as e:
            self.stats.record_crc_error(raw, check.plausible, check.crc_swapped)
            self._emit("RX", raw, False, str(e), unit, True, "noise")
            raise
        except ModbusWrongSlave as e:
            self.stats.record_wrong_slave(e.unit)
            self._emit("RX", raw, crc_ok, str(e), unit, True, "noise")
            raise
        except ModbusInvalidResponse as e:
            self.stats.record_invalid(raw)
            noise = getattr(e, "noise", False)       # ya viene con «Ruido / trama no válida»
            self._emit("RX", raw, crc_ok, str(e) if noise else
                       tr("Ruido / trama no válida: {e}").format(e=e), unit, True, "noise")
            raise

        self.stats.record_ok(latency)
        self._emit("RX", raw, crc_ok, tr("OK · {latency_1000:.0f} ms").format(latency_1000=latency * 1000) + junk_note, unit, kind="ok")
        return Transaction(unit, request_pdu, resp, latency, adu, raw)

    def _receive_skipping_echo(self, adu: bytes, function: int, timeout: float) -> bytes:
        """Algunos adaptadores RS-485 devuelven el eco de lo transmitido: se detecta y se quita."""
        deadline = time.monotonic() + timeout
        raw = self.framer.receive(self.transport, function, timeout)
        if not self.framer.has_echo:
            return raw
        if raw == adu and function in (P.WRITE_SINGLE_REGISTER, P.WRITE_SINGLE_COIL) and not self._echo_seen:
            # La respuesta correcta a 05/06 es idéntica a la petición: solo es eco si ya se vio eco antes.
            return raw
        if raw.startswith(adu):
            self._echo_seen = True
            self.stats.record_echo()
            rest = raw[len(adu):]
            if rest:
                return rest
            remaining = deadline - time.monotonic()
            # El eco llega casi inmediatamente; se concede como mínimo el 50 % del timeout.
            return self.framer.receive(self.transport, function, max(remaining, timeout * 0.5))
        return raw

    # -- funciones Modbus -----------------------------------------------------------------
    def read(self, unit: int, function: int, address: int, count: int,
             timeout: float | None = None) -> list[int]:
        """Lectura genérica: registros (03/04) o bits 0/1 (01/02)."""
        req = P.read_request(function, address, count)
        link = self.execute(unit, req, timeout)
        return P.parse_read_response(link.response, function, count, link.raw_rx)

    def read_registers(self, unit: int, address: int, count: int,
                       function: int = P.READ_HOLDING_REGISTERS,
                       timeout: float | None = None) -> list[int]:
        return self.read(unit, function, address, count, timeout)

    def read_device_identification(self, unit: int) -> dict[int, str]:
        """FC 43/14. Intenta la identificación «regular» y, si no la admite, la «básica»."""
        result: dict[int, str] = {}
        for code in (2, 1):
            try:
                object_id = 0
                for _ in range(16):   # límite de seguridad frente a bucles
                    link = self.execute(unit, P.device_id_request(code, object_id))
                    more, next_id, objs = P.parse_device_id_response(link.response, link.raw_rx)
                    result.update(objs)
                    if more != 0xFF or next_id <= object_id:
                        break
                    object_id = next_id
                return result
            except ModbusExceptionResponse as e:
                if code == 2 and e.code in (0x02, 0x03):
                    continue
                raise
        return result

    def _check_write(self) -> None:
        if not self.writes_enabled:
            raise WriteBlockedError(tr("Escritura bloqueada: activa el interruptor de escritura"))

    def _write(self, unit: int, req: bytes) -> None:
        self._check_write()
        link = self.execute(unit, req)
        P.parse_write_response(link.response, req, link.raw_rx)

    def write_register(self, unit: int, address: int, value: int) -> None:
        self._check_write()
        self._write(unit, P.write_single_request(address, value))

    def write_registers(self, unit: int, address: int, values: list[int]) -> None:
        self._check_write()
        self._write(unit, P.write_multiple_request(address, values))

    def write_coil(self, unit: int, address: int, on: bool) -> None:
        self._check_write()
        self._write(unit, P.write_coil_request(address, on))

    def write_coils(self, unit: int, address: int, bits: list[int]) -> None:
        self._check_write()
        self._write(unit, P.write_coils_request(address, bits))
