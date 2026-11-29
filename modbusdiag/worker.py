"""Hilo de comunicaciones. La interfaz solo habla con él mediante comandos y señales.

Se lee un registro por iteración del bucle, de modo que los comandos de la interfaz
(desconectar, lectura manual, cancelar...) se atienden entre lectura y lectura.
"""

from __future__ import annotations

import queue
import struct
import threading
import time
from datetime import datetime
from dataclasses import dataclass, field, replace
from typing import Callable

from PySide6.QtCore import QThread, Signal

from .core.client import FrameEvent, ModbusClient
from .core.crc import check_crc
from .core.framer import describe_frame, split_frames
from .core.errors import (ModbusCrcError, ModbusError, ModbusExceptionResponse,
                          ModbusInvalidResponse, ModbusTimeout, ModbusWrongSlave,
                          TransportError, WriteBlockedError)
from .core.registers import RegisterDef
from .core.stats import DiagStats
from .transport.base import Transport
from .transport import make_transport
from .transport.serial_transport import SerialConfig, UnsupportedSettings
from .transport.tcp_transport import TcpConfig
from .i18n import tr

DISCONNECTED = "disconnected"
CONNECTING = "connecting"
CONNECTED = "connected"
RECONNECTING = "reconnecting"
SCANNING = "scanning"
LISTENING = "listening"

PRIORITY_COMBOS = [(19200, "E", 2), (9600, "N", 1)]   # se prueban antes que el resto

RECONNECT_INTERVAL = 2.0


@dataclass
class ConnSettings:
    serial: SerialConfig = field(default_factory=SerialConfig)
    unit: int = 1
    timeout_ms: int = 500
    retries: int = 1
    poll_interval_ms: int = 1000
    inter_delay_ms: int = 20
    auto_reconnect: bool = True
    link: str = "serial"                # serial | tcp
    tcp: TcpConfig = field(default_factory=TcpConfig)

    def transport_config(self) -> SerialConfig | TcpConfig:
        return self.tcp if self.link == "tcp" else self.serial


@dataclass
class PollValue:
    key: str
    timestamp: float
    regs: list[int] | None = None
    value: float | int | None = None
    error: str | None = None
    error_kind: str | None = None   # timeout / crc / exception / invalid / wrong_slave


@dataclass
class ManualResult:
    unit: int
    function: int
    address: int
    count: int
    regs: list[int] | None = None
    error: str | None = None
    latency_ms: float | None = None


@dataclass
class WriteResult:
    ok: bool
    message: str


@dataclass
class ScanParams:
    port: str
    bauds: list[int]
    parities: list[str]
    stopbits: list[int]
    id_from: int = 1
    id_to: int = 32
    address: int = 8209
    count: int = 1
    function: int = 3
    timeout_ms: int = 150
    stop_on_first: bool = True
    tcp: TcpConfig | None = None                         # escaneo por TCP: solo se barren Unit ID
    combos: list[tuple[int, str, int]] | None = None     # orden explícito (sustituye al producto)
    addresses: list[tuple[int, str]] | None = None       # [(dirección en trama, "literal" | "offset" | "")]

    def combo_list(self) -> list[tuple[int, str, int]]:
        if self.tcp is not None:
            return [(0, "", 0)]
        if self.combos:
            return list(self.combos)
        combos = [(b, par, sb) for b in self.bauds for par in self.parities for sb in self.stopbits]
        first = [c for c in PRIORITY_COMBOS if c in combos]
        return first + [c for c in combos if c not in first]

    def address_list(self) -> list[tuple[int, str]]:
        return list(self.addresses) if self.addresses else [(self.address, "")]


@dataclass
class ScanRow:
    """Resultado de un intento del escáner (una combinación + Slave ID + dirección)."""
    baudrate: int
    parity: str
    stopbits: int
    unit: int
    address: int
    addr_label: str
    status: str              # ok · exception · timeout · crc · noise · wrong_slave · error
    text: str
    latency_ms: float | None = None
    responder: int | None = None    # Slave ID que contestó realmente (si es otro)


@dataclass
class ReadBlock:
    """Una consulta del plan de sondeo: puede cubrir varios registros contiguos."""
    unit: int
    function: int
    address: int
    count: int
    members: list[tuple[RegisterDef, int]] = field(default_factory=list)   # (registro, desplazamiento)


def build_plan(regs: list[RegisterDef], default_unit: int, max_block: int = 1,
               max_gap: int = 0) -> list[ReadBlock]:
    """Agrupa registros contiguos (mismo esclavo y función) en el mínimo de consultas."""
    def unit_of(r: RegisterDef) -> int:
        return r.slave or default_unit

    if max_block <= 1:
        return [ReadBlock(unit_of(r), r.function, r.address, r.count, [(r, 0)]) for r in regs]
    blocks: list[ReadBlock] = []
    for r in sorted(regs, key=lambda r: (unit_of(r), r.function, r.address)):
        limit = max_block * 16 if r.function in (1, 2) else max_block
        b = blocks[-1] if blocks else None
        if (b and b.unit == unit_of(r) and b.function == r.function
                and r.address - (b.address + b.count) <= max_gap
                and max(b.address + b.count, r.address + r.count) - b.address <= limit):
            b.count = max(b.address + b.count, r.address + r.count) - b.address
            b.members.append((r, r.address - b.address))
        else:
            blocks.append(ReadBlock(unit_of(r), r.function, r.address, r.count, [(r, 0)]))
    return blocks


@dataclass
class ExploreParams:
    unit: int
    function: int
    start: int
    end: int
    block: int = 1


@dataclass
class ExploreRow:
    address: int
    count: int
    status: str            # "ok" | "exception" | "timeout" | "error"
    text: str
    values: list[int] | None = None


@dataclass
class ScanHit:
    baudrate: int
    parity: str
    stopbits: int
    unit: int
    response: str
    latency_ms: float | None = None
    address: int | None = None
    addr_label: str = ""


def _error_kind(e: ModbusError) -> str:
    if isinstance(e, ModbusTimeout):
        return "timeout"
    if isinstance(e, ModbusCrcError):
        return "crc"
    if isinstance(e, ModbusExceptionResponse):
        return "exception"
    if isinstance(e, ModbusWrongSlave):
        return "wrong_slave"
    return "invalid"


class ModbusWorker(QThread):
    state_changed = Signal(str, str)        # estado, mensaje
    frames = Signal(object)                 # list[FrameEvent]
    value = Signal(object)                  # PollValue
    cycle_done = Signal(float, object)      # timestamp, {key: valor}
    manual_result = Signal(object)          # ManualResult
    write_result = Signal(object)           # WriteResult
    stats = Signal(object)                  # dict (snapshot)
    scan_progress = Signal(int, int, str)
    scan_hit = Signal(object)               # ScanHit
    scan_note = Signal(str)
    scan_done = Signal(object)              # dict resumen
    scan_row = Signal(object)               # ScanRow (una por intento)
    explore_row = Signal(object)            # ExploreRow
    explore_progress = Signal(int, int)
    explore_done = Signal(object)           # dict resumen
    identify_result = Signal(object)        # dict {"objects": {...}} o {"error": str}
    listen_state = Signal(bool)             # modo solo escucha activo / inactivo
    message = Signal(str, str)              # nivel, texto

    def __init__(self, transport_factory: Callable[[SerialConfig | TcpConfig], Transport] = make_transport,
                 parent=None):
        super().__init__(parent)
        self._factory = transport_factory
        self._q: queue.Queue = queue.Queue()
        self._scan_cancel = threading.Event()
        self._quit = False

        self.diag = DiagStats()
        self._settings = ConnSettings()
        self._transport: Transport | None = None
        self._client: ModbusClient | None = None
        self._state = DISCONNECTED
        self._writes_enabled = False

        self._registers: list[RegisterDef] = []
        self._plan: list[ReadBlock] = []
        self._max_block = 1
        self._max_gap = 0
        self._polling = True
        self._cursor = 0
        self._next_cycle = 0.0
        self._cycle_start = 0.0
        self._cycle_values: dict[str, float | int | None] = {}
        self._next_reconnect = 0.0

        self._pending_frames: list[FrameEvent] = []
        self._listen_tr: Transport | None = None
        self._listen_restore = DISCONNECTED
        self._listen_buf = bytearray()
        self._listen_gap = 0.002
        self._listen_last = 0.0
        self._listen_frames = 0
        self._last_flush = 0.0
        self._last_stats_version = -1
        self._last_stats_emit = 0.0

    # ======================================================================== API (hilo GUI)
    def _send(self, *cmd) -> None:
        self._q.put(cmd)

    def connect_device(self, settings: ConnSettings) -> None:
        self._send("connect", replace(settings))

    def disconnect_device(self) -> None:
        self._send("disconnect")

    def update_settings(self, settings: ConnSettings) -> None:
        self._send("update", replace(settings))

    def set_registers(self, regs: list[RegisterDef]) -> None:
        self._send("registers", [replace(r) for r in regs])

    def set_read_options(self, max_block: int, max_gap: int) -> None:
        self._send("read_options", max_block, max_gap)

    def explore(self, params: ExploreParams) -> None:
        self._scan_cancel.clear()
        self._send("explore", params)

    def start_listening(self, config: SerialConfig | None = None, gap_ms: float | None = None) -> None:
        self._send("listen_start", config, gap_ms)

    def stop_listening(self) -> None:
        self._send("listen_stop")

    def identify(self, unit: int) -> None:
        self._send("identify", unit)

    def set_polling(self, enabled: bool) -> None:
        self._send("polling", enabled)

    def read_register_now(self, reg: RegisterDef) -> None:
        self._send("read_reg", replace(reg))

    def manual_read(self, unit: int, function: int, address: int, count: int) -> None:
        self._send("manual", unit, function, address, count)

    def set_writes_enabled(self, enabled: bool) -> None:
        self._send("writes", bool(enabled))

    def write(self, unit: int, function: int, address: int, values: list[int]) -> None:
        self._send("write", unit, function, address, list(values))

    def start_scan(self, params: ScanParams) -> None:
        self._scan_cancel.clear()
        self._send("scan", params)

    def cancel_scan(self) -> None:
        self._scan_cancel.set()   # inmediato, no pasa por la cola

    def reset_stats(self) -> None:
        self._send("reset_stats")

    def shutdown(self, wait_ms: int = 3000) -> None:
        self._scan_cancel.set()
        self._send("quit")
        self.wait(wait_ms)

    # ======================================================================== hilo worker
    def run(self) -> None:
        while not self._quit:
            try:
                cmd = self._q.get(timeout=self._idle_wait())
            except queue.Empty:
                cmd = None
            try:
                if cmd is not None:
                    self._handle(cmd)
                    while not self._quit:          # vaciar comandos pendientes
                        try:
                            self._handle(self._q.get_nowait())
                        except queue.Empty:
                            break
                if self._quit:
                    break
                if self._state == RECONNECTING and time.monotonic() >= self._next_reconnect:
                    self._try_open(reconnecting=True)
                elif self._state == CONNECTED and self._polling:
                    self._poll_step()
                elif self._state == LISTENING:
                    self._listen_step()
            except TransportError as e:
                if self._state == LISTENING:
                    self._listen_stop(error=str(e))
                else:
                    self._connection_lost(str(e))
            except Exception as e:  # nunca debe morir el hilo ni quedar en un estado intermedio
                self.message.emit("error", tr("Error interno: {e!r}").format(e=e))
                if self._state in (CONNECTING, SCANNING, LISTENING):
                    self._listen_tr = None
                    self._close_transport()
                    self._set_state(DISCONNECTED, tr("Error interno: {e}").format(e=e))
            self._flush()
        self._close_transport()
        self._flush(force=True)

    def _rebuild_plan(self) -> None:
        self._plan = build_plan(self._registers, self._settings.unit, self._max_block, self._max_gap)
        self._cursor = 0
        self._next_cycle = 0.0

    def _idle_wait(self) -> float:
        now = time.monotonic()
        if self._state == CONNECTED and self._polling and self._plan:
            if self._cursor > 0:
                return 0.0
            return max(0.0, min(0.05, self._next_cycle - now))
        if self._state == RECONNECTING:
            return max(0.0, min(0.1, self._next_reconnect - now))
        if self._state == LISTENING:
            return 0.0
        return 0.1

    def _handle(self, cmd: tuple) -> None:
        kind = cmd[0]
        if kind == "quit":
            self._quit = True
        elif kind == "listen_start":
            self._listen_start(cmd[1], cmd[2])
        elif kind == "listen_stop":
            self._listen_stop()
        elif kind == "connect":
            self._listen_stop()
            self._settings = cmd[1]
            self._rebuild_plan()     # el Slave ID por defecto puede haber cambiado
            self._try_open(reconnecting=False)
        elif kind == "disconnect":
            self._listen_stop()
            self._close_transport()
            self._set_state(DISCONNECTED, tr("Desconectado"))
        elif kind == "update":
            self._apply_settings(cmd[1])
        elif kind == "registers":
            self._registers = [r for r in cmd[1] if r.poll]
            self._rebuild_plan()
        elif kind == "read_options":
            self._max_block, self._max_gap = cmd[1], cmd[2]
            self._rebuild_plan()
        elif kind == "explore":
            self._explore(cmd[1])
        elif kind == "identify":
            self._identify(cmd[1])
        elif kind == "polling":
            self._polling = cmd[1]
            self._cursor = 0
            self._next_cycle = 0.0
        elif kind == "read_reg":
            if self._require_connected():
                self.value.emit(self._read_reg(cmd[1]))
        elif kind == "manual":
            self._manual(*cmd[1:])
        elif kind == "writes":
            self._writes_enabled = cmd[1]
            if self._client:
                self._client.writes_enabled = cmd[1]
        elif kind == "write":
            self._write(*cmd[1:])
        elif kind == "scan":
            self._scan(cmd[1])
        elif kind == "reset_stats":
            self.diag.reset()
            self._last_stats_version = -1

    # -- conexión ----------------------------------------------------------------------------
    def _set_state(self, state: str, msg: str = "") -> None:
        self._state = state
        self.state_changed.emit(state, msg)

    def _configure_client(self) -> None:
        c = self._client
        if c:
            c.timeout = self._settings.timeout_ms / 1000
            c.retries = self._settings.retries
            c.writes_enabled = self._writes_enabled

    def _try_open(self, reconnecting: bool) -> None:
        cfg = self._settings.transport_config()
        if not reconnecting:
            self._set_state(CONNECTING, tr("Abriendo {label}…").format(label=cfg.label()))
        self._close_transport()
        try:
            link = self._factory(cfg)
            link.open()
        except UnsupportedSettings as e:
            self._set_state(DISCONNECTED, str(e))
            self.message.emit("error", str(e))
            return
        except TransportError as e:
            if self._settings.auto_reconnect and reconnecting:
                self._next_reconnect = time.monotonic() + RECONNECT_INTERVAL
                self._set_state(RECONNECTING, tr("Esperando a {label}… ({e})").format(label=cfg.label(), e=e))
            else:
                self._set_state(DISCONNECTED, str(e))
                self.message.emit("error", str(e))
            return
        self._transport = link
        self._client = ModbusClient(link, on_frame=self._pending_frames.append, stats=self.diag)
        self._configure_client()
        self._cursor = 0
        self._next_cycle = 0.0
        self._set_state(CONNECTED, tr("Conectado a {describe} · Slave ID {unit}").format(describe=link.describe(), unit=self._settings.unit))
        if reconnecting:
            self.message.emit("info", tr("Reconectado a {label}").format(label=cfg.label()))

    def _connection_lost(self, reason: str) -> None:
        self._close_transport()
        if self._settings.auto_reconnect:
            self._next_reconnect = time.monotonic() + RECONNECT_INTERVAL
            self._set_state(RECONNECTING, tr("Conexión perdida: {reason}. Reintentando…").format(reason=reason))
        else:
            self._set_state(DISCONNECTED, tr("Conexión perdida: {reason}").format(reason=reason))
        self.message.emit("error", tr("Conexión perdida: {reason}").format(reason=reason))

    def _close_transport(self) -> None:
        if self._transport:
            try:
                self._transport.close()
            except Exception:
                pass
        self._transport = None
        self._client = None

    def _apply_settings(self, s: ConnSettings) -> None:
        old = self._settings
        self._settings = s
        self._configure_client()
        if s.poll_interval_ms != old.poll_interval_ms:
            self._next_cycle = min(self._next_cycle, time.monotonic() + s.poll_interval_ms / 1000)
        new_cfg, old_cfg = s.transport_config(), old.transport_config()
        if self._transport and self._state == CONNECTED and new_cfg != old_cfg:
            if type(new_cfg) is not type(old_cfg):
                self._try_open(reconnecting=False)   # cambio serie <-> TCP: nueva conexión
                return
            self._transport.reconfigure(new_cfg)     # TransportError -> reconexión
            self._set_state(CONNECTED, tr("Conectado a {describe} · Slave ID {unit}").format(describe=self._transport.describe(), unit=s.unit))
        elif self._state == CONNECTED and s.unit != old.unit:
            self._set_state(CONNECTED, tr("Conectado a {describe} · Slave ID {unit}").format(describe=self._transport.describe(), unit=s.unit))
        if s.unit != old.unit:
            self._rebuild_plan()

    def _require_connected(self) -> bool:
        if self._state == LISTENING:
            self.message.emit("warn", tr("En modo solo escucha no se transmite nada: detén la escucha primero"))
            return False
        if self._state != CONNECTED or not self._client:
            self.message.emit("warn", tr("No hay conexión abierta"))
            return False
        return True

    # -- sondeo ----------------------------------------------------------------------------
    def _read_reg(self, reg: RegisterDef) -> PollValue:
        return self._read_block(build_plan([reg], self._settings.unit)[0])[0]

    def _read_block(self, block: ReadBlock) -> list[PollValue]:
        """Lee un bloque y devuelve un PollValue por registro. Re-lanza TransportError."""
        now = time.time()
        try:
            data = self._client.read(block.unit, block.function, block.address, block.count)
        except TransportError:
            raise
        except ModbusError as e:
            kind = _error_kind(e)
            if kind == "timeout" and self.diag.consecutive_timeouts % 3 == 0:
                self._transport.check_alive()
            if len(block.members) > 1 and isinstance(e, ModbusExceptionResponse):
                raise
            return [PollValue(r.key, now, error=str(e), error_kind=kind) for r, _ in block.members]
        out = []
        for reg, off in block.members:
            regs = data[off:off + reg.count]
            pv = PollValue(reg.key, now, regs=regs)
            try:
                pv.value = reg.value(regs)
            except (ValueError, struct.error) as e:
                pv.regs, pv.error, pv.error_kind = None, tr("No se pudo decodificar: {e}").format(e=e), "invalid"
            out.append(pv)
        return out

    def _poll_step(self) -> None:
        if not self._plan:
            return
        now = time.monotonic()
        if self._cursor == 0:
            if now < self._next_cycle:
                return
            self._cycle_start = now
            self._cycle_values = {}
        if self._cursor >= len(self._plan):
            self._cursor = 0
            return
        block = self._plan[self._cursor]
        try:
            values = self._read_block(block)
        except ModbusExceptionResponse as e:
            # El equipo rechaza la lectura agrupada: se parte el bloque y se leen por separado.
            singles = [ReadBlock(block.unit, block.function, r.address, r.count, [(r, 0)])
                       for r, _ in block.members]
            self._plan[self._cursor:self._cursor + 1] = singles
            self.message.emit("info", tr("El equipo rechazó la lectura agrupada {address}–{count_1} ({code:02X}h): esos {len} registros se leerán por separado.").format(address=block.address, count_1=block.address + block.count - 1, code=e.code, len=len(singles)))
            return
        for pv in values:
            self.value.emit(pv)
            self._cycle_values[pv.key] = pv.value
        self._cursor += 1
        if self._cursor >= len(self._plan):
            self._cursor = 0
            self.cycle_done.emit(time.time(), dict(self._cycle_values))
            self._next_cycle = self._cycle_start + self._settings.poll_interval_ms / 1000
        if self._settings.inter_delay_ms:
            time.sleep(self._settings.inter_delay_ms / 1000)

    # -- lectura manual / escritura ---------------------------------------------------------
    def _manual(self, unit: int, function: int, address: int, count: int) -> None:
        if not self._require_connected():
            self.manual_result.emit(ManualResult(unit, function, address, count, error=tr("No hay conexión")))
            return
        res = ManualResult(unit, function, address, count)
        t0 = time.monotonic()
        try:
            res.regs = self._client.read(unit, function, address, count)
            res.latency_ms = (time.monotonic() - t0) * 1000
        except TransportError:
            raise
        except (ModbusError, ValueError) as e:
            res.error = str(e)
        self.manual_result.emit(res)

    def _write(self, unit: int, function: int, address: int, values: list[int]) -> None:
        if not self._writes_enabled:
            self.write_result.emit(WriteResult(False, tr("Escritura bloqueada: el interruptor está desactivado")))
            return
        if not self._require_connected():
            self.write_result.emit(WriteResult(False, tr("No hay conexión")))
            return
        try:
            if function in (5, 6) and len(values) != 1:
                raise ValueError(tr("La función {function:02d} escribe exactamente un valor").format(function=function))
            if function == 5:
                self._client.write_coil(unit, address, bool(values[0]))
            elif function == 6:
                self._client.write_register(unit, address, values[0])
            elif function == 15:
                self._client.write_coils(unit, address, [1 if v else 0 for v in values])
            elif function == 16:
                self._client.write_registers(unit, address, values)
            else:
                raise ValueError(tr("Función de escritura no soportada: {function}").format(function=function))
            self.write_result.emit(WriteResult(True, tr("Escrito {values} en {address} (función {function:02d})").format(values=values, address=address, function=function)))
        except TransportError:
            raise
        except (ModbusError, WriteBlockedError, ValueError) as e:
            self.write_result.emit(WriteResult(False, str(e)))

    # -- escáner ------------------------------------------------------------------------------
    def _scan(self, p: ScanParams) -> None:
        if self._state == LISTENING:
            self.scan_done.emit({"hits": [], "notes": [], "cancelled": False, "probes": 0,
                                 "error": tr("Detén el modo solo escucha antes de escanear")})
            return
        t_start = time.monotonic()
        was_connected = self._state == CONNECTED and self._transport is not None
        prev_state = self._state
        combos = p.combo_list()
        ids = list(range(p.id_from, p.id_to + 1))
        addrs = p.address_list()
        total = len(combos) * len(ids) * len(addrs)
        hits: list[ScanHit] = []
        notes: list[str] = []
        result = {"hits": hits, "notes": notes, "cancelled": False, "error": None, "probes": 0}
        if not total:
            result["error"] = tr("Nada que escanear: elige al menos una velocidad, paridad e ID")
            self.scan_done.emit(result)
            return

        own_transport = False
        cur = self._settings.transport_config()
        if was_connected and ((p.tcp is not None and cur == p.tcp) or
                              (p.tcp is None and isinstance(cur, SerialConfig) and cur.port == p.port)):
            link = self._transport
        elif p.tcp is not None:
            if was_connected:
                self._close_transport()
            try:
                link = self._factory(p.tcp)
                link.open()
            except TransportError as e:
                result["error"] = str(e)
                self._set_state(DISCONNECTED, str(e))
                self.scan_done.emit(result)
                return
            own_transport = True
        else:
            if was_connected:
                self._close_transport()
            link, err = None, None
            for b, par, sb in combos:      # la primera combinación que el puerto admita
                try:
                    link = self._factory(SerialConfig(p.port, b, par, sb))
                    link.open()
                    break
                except UnsupportedSettings as e:
                    err, link = e, None
                except TransportError as e:
                    err, link = e, None
                    break                  # el puerto no existe o está ocupado
            if link is None:
                result["error"] = str(err)
                self._set_state(DISCONNECTED, str(err))
                self.scan_done.emit(result)
                return
            own_transport = True
        self._set_state(SCANNING, tr("Escaneando {label}…").format(label=p.tcp.label() if p.tcp else p.port))
        scan_stats = DiagStats()
        client = ModbusClient(link, on_frame=self._pending_frames.append, stats=scan_stats)
        client.timeout = p.timeout_ms / 1000
        client.retries = 0

        done = 0
        stop = False
        try:
            for baud, par, sb in combos:
                if self._scan_cancel.is_set() or stop:
                    break
                try:
                    if p.tcp is None:
                        link.reconfigure(SerialConfig(p.port, baud, par, sb))
                except UnsupportedSettings as e:
                    for unit in ids:
                        for addr, addr_label in addrs:
                            done += 1
                            self.scan_row.emit(ScanRow(baud, par, sb, unit, addr, addr_label, "error",
                                                       tr("El adaptador no admite esta combinación")))
                    notes.append(str(e))
                    self.scan_note.emit(str(e))
                    continue
                time.sleep(0.02)
                link.discard_input()
                garbage = 0
                combo_hits = 0
                for unit in ids:
                    unit_hit = False
                    for addr, addr_label in addrs:
                        if self._scan_cancel.is_set():
                            break
                        label = (f"{baud} 8{par}{sb} · " if p.tcp is None else "TCP · ") + f"ID {unit}" + \
                            (f" · dir {addr}" if len(addrs) > 1 else "")
                        self.scan_progress.emit(done, total, label)
                        done += 1
                        t0 = time.monotonic()
                        status, text, hit_unit = "ok", "OK", unit
                        try:
                            vals = client.read(unit, p.function, addr, p.count)
                            text = "OK · " + " ".join(f"{v:04X}" for v in vals[:4]) + (" …" if len(vals) > 4 else "")
                        except ModbusExceptionResponse as e:
                            status, text = "exception", tr("Excepción {code:02X}h (el equipo responde)").format(code=e.code)
                        except ModbusWrongSlave as e:
                            status, text, hit_unit = "wrong_slave", tr("Respondió el esclavo {unit}").format(unit=e.unit), e.unit
                        except ModbusCrcError as e:
                            status, text = "crc", str(e)
                            garbage += 1
                        except ModbusInvalidResponse as e:
                            status, text = "noise", str(e)
                            garbage += 1
                        except ModbusTimeout:
                            status, text = "timeout", "Timeout"
                        except (ModbusError, ValueError) as e:
                            status, text = "error", str(e)
                        latency = (time.monotonic() - t0) * 1000
                        self.scan_row.emit(ScanRow(baud, par, sb, unit, addr, addr_label, status, text,
                                                   latency if status not in ("timeout",) else None,
                                                   hit_unit if status == "wrong_slave" else None))
                        if status in ("ok", "exception", "wrong_slave"):
                            hit = ScanHit(baud, par, sb, hit_unit,
                                          text if status != "ok" else "OK", latency, addr, addr_label)
                            hits.append(hit)
                            combo_hits += 1
                            unit_hit = True
                            self.scan_hit.emit(hit)
                        self._flush()
                    if unit_hit and p.stop_on_first:
                        stop = True
                        break
                    if self._scan_cancel.is_set():
                        break
                if garbage and not combo_hits and p.tcp is None:
                    note = (tr("{baud} 8{par}{sb}: {garbage} respuesta(s) ilegibles — hay actividad en el bus pero los parámetros no coinciden (paridad, bits de parada, velocidad) o A/B invertido").format(baud=baud, par=par, sb=sb, garbage=garbage))
                    notes.append(note)
                    self.scan_note.emit(note)
        except TransportError as e:
            result["error"] = str(e)
        except Exception as e:      # nunca dejar el escáner colgado en «Escaneando…»
            result["error"] = tr("Error interno del escáner: {e!r}").format(e=e)
        result["cancelled"] = self._scan_cancel.is_set()
        result["probes"] = done
        result["elapsed"] = time.monotonic() - t_start
        self.scan_progress.emit(done, total, "")          # texto vacío = terminado

        # restaurar el estado anterior
        if own_transport:
            try:
                link.close()
            except Exception:
                pass
        if was_connected:
            if own_transport:
                self._try_open(reconnecting=False)
            else:
                try:
                    link.reconfigure(self._settings.transport_config())
                    self._set_state(CONNECTED, tr("Conectado a {describe} · Slave ID {unit}").format(describe=link.describe(), unit=self._settings.unit))
                except TransportError as e:
                    self._connection_lost(str(e))
        elif prev_state == RECONNECTING:
            self._next_reconnect = time.monotonic()
            self._set_state(RECONNECTING, tr("Escaneo terminado; reintentando conexión…"))
        else:
            self._set_state(DISCONNECTED, tr("Escaneo terminado"))
        self._flush(force=True)
        self.scan_done.emit(result)

    # -- modo solo escucha -----------------------------------------------------------------------
    def _listen_start(self, cfg: SerialConfig | None, gap_ms: float | None) -> None:
        if self._state == LISTENING:
            return
        if isinstance(cfg, TcpConfig) or (self._settings.link == "tcp" and
                                          (cfg is None or self._state == CONNECTED)):
            self.message.emit("warn", tr("El modo solo escucha es para buses RS485 (RTU). En TCP el equipo solo habla cuando se le pregunta."))
            self.listen_state.emit(False)
            return
        if self._state == SCANNING:
            return
        self._listen_restore = self._state
        if self._state == CONNECTED and self._transport:
            link = self._transport
            if cfg and cfg != self._settings.transport_config():
                try:
                    link.reconfigure(cfg)
                except TransportError as e:
                    self.message.emit("error", str(e))
                    self.listen_state.emit(False)
                    return
        else:
            self._close_transport()
            cfg = cfg or self._settings.transport_config()
            try:
                link = self._factory(cfg)
                link.open()
            except TransportError as e:
                self._set_state(DISCONNECTED, str(e))
                self.message.emit("error", str(e))
                self.listen_state.emit(False)
                return
            self._listen_restore = DISCONNECTED
        link.listen_only = True
        self._listen_tr = link
        self._listen_gap = gap_ms / 1000 if gap_ms else max(3.5 * link.char_time, 0.0015)
        self._listen_buf = bytearray()
        self._listen_last = 0.0
        self._listen_t0 = datetime.now()
        self._listen_frames = 0
        link.discard_input()
        self._set_state(LISTENING, tr("Solo escucha en {describe} · separación {listen_gap_1000:.1f} ms · no se transmite nada").format(describe=link.describe(), listen_gap_1000=self._listen_gap * 1000))
        self.listen_state.emit(True)

    def _listen_step(self) -> None:
        link = self._listen_tr
        chunk = link.read_available(min(self._listen_gap, 0.05))
        now = time.monotonic()
        if chunk:
            if self._listen_buf and now - self._listen_last > self._listen_gap:
                self._listen_flush()
            if not self._listen_buf:
                self._listen_t0 = datetime.now()
            self._listen_buf += chunk
            self._listen_last = now
        elif self._listen_buf and now - self._listen_last > self._listen_gap:
            self._listen_flush()

    def _listen_flush(self) -> None:
        data = bytes(self._listen_buf)
        self._listen_buf.clear()
        for fr in split_frames(data):
            ok = len(fr) >= 4 and check_crc(fr)
            self._pending_frames.append(FrameEvent(
                self._listen_t0, "RX", fr, ok, "[escucha] " + describe_frame(fr),
                fr[0] if fr else None, not ok, "listen"))
            self._listen_frames += 1

    def _listen_stop(self, error: str | None = None) -> None:
        if self._state != LISTENING:
            return
        link = self._listen_tr
        if self._listen_buf:
            self._listen_flush()
        link.listen_only = False
        self._listen_tr = None
        n = self._listen_frames
        self.listen_state.emit(False)
        if error:
            self._close_transport()
            try:
                link.close()
            except Exception:
                pass
            self._set_state(DISCONNECTED, tr("Escucha interrumpida: {error}").format(error=error))
            self.message.emit("error", tr("Escucha interrumpida: {error}").format(error=error))
            return
        if self._listen_restore == CONNECTED and link is self._transport:
            try:
                link.reconfigure(self._settings.transport_config())
                self._set_state(CONNECTED, tr("Conectado a {describe} · Slave ID {unit}").format(describe=link.describe(), unit=self._settings.unit))
            except TransportError as e:
                self._connection_lost(str(e))
        else:
            try:
                link.close()
            except Exception:
                pass
            self._set_state(DISCONNECTED, tr("Escucha detenida"))
        self.message.emit("info", tr("Escucha detenida: {n} trama(s) capturada(s).").format(n=n))

    # -- explorador de direcciones -------------------------------------------------------------
    def _explore(self, p: ExploreParams) -> None:
        result = {"cancelled": False, "error": None, "ok": 0, "exceptions": 0, "timeouts": 0}
        if not self._require_connected():
            result["error"] = tr("No hay conexión")
            self.explore_done.emit(result)
            return
        starts = list(range(p.start, p.end + 1, p.block))
        consecutive_to = 0
        try:
            for i, addr in enumerate(starts):
                if self._scan_cancel.is_set() or self._quit:
                    result["cancelled"] = True
                    break
                count = min(p.block, p.end - addr + 1)
                self.explore_progress.emit(i, len(starts))
                try:
                    vals = self._client.read(p.unit, p.function, addr, count)
                    row = ExploreRow(addr, count, "ok", "OK", vals)
                    result["ok"] += 1
                    consecutive_to = 0
                except ModbusExceptionResponse as e:
                    row = ExploreRow(addr, count, "exception", tr("Excepción {code:02X}h").format(code=e.code))
                    result["exceptions"] += 1
                    consecutive_to = 0
                except ModbusTimeout:
                    row = ExploreRow(addr, count, "timeout", "Timeout")
                    result["timeouts"] += 1
                    consecutive_to += 1
                except (ModbusError, ValueError) as e:
                    row = ExploreRow(addr, count, "error", str(e))
                self.explore_row.emit(row)
                self._flush()
                if consecutive_to >= 5:
                    result["error"] = (tr("5 timeouts seguidos: el equipo no responde. Comprueba la conexión, el Slave ID y la función."))
                    break
                if self._settings.inter_delay_ms:
                    time.sleep(self._settings.inter_delay_ms / 1000)
        except TransportError as e:
            self._connection_lost(str(e))
            result["error"] = str(e)
        self.explore_progress.emit(len(starts), len(starts))
        self._flush(force=True)
        self.explore_done.emit(result)

    def _identify(self, unit: int) -> None:
        if not self._require_connected():
            self.identify_result.emit({"error": tr("No hay conexión")})
            return
        try:
            objs = self._client.read_device_identification(unit)
            self.identify_result.emit({"unit": unit, "objects": objs})
        except TransportError:
            raise
        except ModbusExceptionResponse as e:
            msg = (tr("El equipo no admite la identificación (FC 43/14).") if e.code == 1 else str(e))
            self.identify_result.emit({"unit": unit, "error": msg})
        except ModbusError as e:
            self.identify_result.emit({"unit": unit, "error": str(e)})

    # -- envío de lotes a la GUI -----------------------------------------------------------
    def _flush(self, force: bool = False) -> None:
        now = time.monotonic()
        if self._pending_frames and (force or now - self._last_flush > 0.1 or len(self._pending_frames) > 300):
            batch, self._pending_frames[:] = list(self._pending_frames), []
            self.frames.emit(batch)
            self._last_flush = now
        if self.diag.version != self._last_stats_version and (force or now - self._last_stats_emit > 0.3):
            self._last_stats_version = self.diag.version
            self._last_stats_emit = now
            snap = self.diag.snapshot()
            snap["timeout_s"] = self._settings.timeout_ms / 1000
            snap["link"] = self._settings.link
            self.stats.emit(snap)
