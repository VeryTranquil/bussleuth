"""Simuladores de esclavos Modbus RTU para pruebas sin hardware.

* `SlaveSimulator`: esclavo genérico (01/02/03/04/05/06/15/16 y 43/14) con lectura en bloque.
* `ComApSimulator`: imita las reglas del ComAp InteliLite NT (un objeto por consulta,
  cantidad = longitud del objeto, solo función 03).
* `make_meter_simulator()`: medidor de energía con Float32 en input registers.
Se usan en los tests (LoopbackTransport) y en tools/simulator.py (puerto serie).
"""

from __future__ import annotations

import math
import random
import struct
import time

from .core.crc import append_crc, check_crc
from .core.pdu import pack_bits, unpack_bits
from .transport.base import Transport


class SlaveSimulator:
    """Esclavo Modbus genérico: 01/02/03/04/05/06/15/16 y 43/14.

    Tablas: {dirección: valor o función(t) -> valor}. Se admite cualquier lectura en bloque
    siempre que todas las direcciones existan (si no, excepción 02).
    """

    def __init__(self, slave_id: int = 1, holding=None, inputs=None, coils=None, discrete=None,
                 identification: dict[int, str] | None = None, seed: int | None = None):
        self.slave_id = slave_id
        self.rng = random.Random(seed)
        self.t0 = time.monotonic()
        self.holding = dict(holding or {})
        self.inputs = dict(inputs or {})
        self.coils = dict(coils or {})
        self.discrete = dict(discrete or {})
        self.identification = identification
        self.requests = 0
        # Fallos inyectables para pruebas de diagnóstico
        self.junk_prefix = b""      # bytes de ruido antes de cada respuesta
        self.swap_crc = False       # envía el CRC con sus dos bytes invertidos

    def _get(self, table: dict, addr: int) -> int:
        v = table[addr]
        return int(v(time.monotonic() - self.t0)) if callable(v) else int(v)

    def _exc(self, func: int, code: int) -> bytes:
        return append_crc(bytes((self.slave_id, func | 0x80, code)))

    def _ok(self, pdu: bytes) -> bytes:
        return append_crc(bytes((self.slave_id,)) + pdu)

    def read_registers(self, func: int, addr: int, count: int) -> list[int] | int:
        """Devuelve la lista de registros o un código de excepción."""
        table = self.holding if func == 3 else self.inputs
        if not 1 <= count <= 125:
            return 3
        if any(a not in table for a in range(addr, addr + count)):
            return 2
        return [self._get(table, a) & 0xFFFF for a in range(addr, addr + count)]

    def handle(self, adu: bytes) -> bytes | None:
        """Procesa una petición RTU; devuelve la respuesta o None si no debe contestar."""
        resp = self._handle(adu)
        if resp is None:
            return None
        if self.swap_crc:
            resp = resp[:-2] + bytes((resp[-1], resp[-2]))
        return self.junk_prefix + resp

    def _handle(self, adu: bytes) -> bytes | None:
        if len(adu) < 4 or not check_crc(adu) or adu[0] != self.slave_id:
            return None
        self.requests += 1
        func = adu[1]
        body = adu[2:-2]
        try:
            if func in (3, 4):
                addr, count = struct.unpack(">HH", body)
                regs = self.read_registers(func, addr, count)
                if isinstance(regs, int):
                    return self._exc(func, regs)
                return self._ok(struct.pack(f">BB{count}H", func, count * 2, *regs))
            if func in (1, 2):
                addr, count = struct.unpack(">HH", body)
                table = self.coils if func == 1 else self.discrete
                if not 1 <= count <= 2000:
                    return self._exc(func, 3)
                if any(a not in table for a in range(addr, addr + count)):
                    return self._exc(func, 2)
                data = pack_bits([self._get(table, a) for a in range(addr, addr + count)])
                return self._ok(bytes((func, len(data))) + data)
            if func == 5:
                addr, value = struct.unpack(">HH", body)
                if addr not in self.coils or value not in (0, 0xFF00):
                    return self._exc(func, 2 if addr not in self.coils else 3)
                self.coils[addr] = 1 if value else 0
                return append_crc(adu[:6])
            if func == 6:
                addr, value = struct.unpack(">HH", body)
                if not self._writable(addr):
                    return self._exc(func, 2)
                self._write(addr, value)
                return append_crc(adu[:6])
            if func == 15:
                addr, count, nbytes = struct.unpack(">HHB", body[:5])
                bits = unpack_bits(body[5:5 + nbytes], count)
                if any(a not in self.coils for a in range(addr, addr + count)):
                    return self._exc(func, 2)
                for i, b in enumerate(bits):
                    self.coils[addr + i] = b
                return append_crc(adu[:6])
            if func == 16:
                addr, count, nbytes = struct.unpack(">HHB", body[:5])
                values = struct.unpack(f">{count}H", body[5:5 + 2 * count])
                if any(not self._writable(a) for a in range(addr, addr + count)):
                    return self._exc(func, 2)
                for i, v in enumerate(values):
                    self._write(addr + i, v)
                return append_crc(adu[:6])
            if func == 0x2B and body[:1] == b"\x0e":
                if self.identification is None:
                    return self._exc(func, 1)
                code, first = body[1], body[2]
                ids = sorted(i for i in self.identification if i >= first and (code == 2 or i <= 2))
                pdu = bytes((0x2B, 0x0E, code, 0x02, 0x00, 0x00, len(ids)))
                for i in ids:
                    v = self.identification[i].encode("latin-1")
                    pdu += bytes((i, len(v))) + v
                return self._ok(pdu)
        except struct.error:
            return self._exc(func, 3)
        return self._exc(func, 1)

    def _writable(self, addr: int) -> bool:
        if getattr(self, "holding_readonly", False):
            return False
        return addr in self.holding and not callable(self.holding[addr])

    def _write(self, addr: int, value: int) -> None:
        self.holding[addr] = value


class ComApSimulator(SlaveSimulator):
    """Imita las reglas del ComAp: un objeto por consulta, cantidad = longitud del objeto."""

    def __init__(self, slave_id: int = 1, seed: int | None = None):
        super().__init__(slave_id, seed=seed)
        self.writable: dict[int, int] = {9000 + i: 0 for i in range(10)}
        self.starts = 37
        # objeto -> (n.º de registros, función que devuelve el valor entero crudo)
        self.objects = {
            8209: (1, lambda t: 1500 + int(8 * math.sin(t / 3)) + self.rng.randint(-2, 2)),   # RPM
            8210: (1, lambda t: 500 + int(2 * math.sin(t / 5))),                               # Hz ÷10
            8192: (1, lambda t: 230 + self.rng.randint(-1, 1)),
            8193: (1, lambda t: 231 + self.rng.randint(-1, 1)),
            8194: (1, lambda t: 229 + self.rng.randint(-1, 1)),
            9628: (1, lambda t: 400 + self.rng.randint(-1, 1)),
            9629: (1, lambda t: 399 + self.rng.randint(-1, 1)),
            9630: (1, lambda t: 401 + self.rng.randint(-1, 1)),
            8198: (1, lambda t: 120 + int(30 * math.sin(t / 10))),
            8199: (1, lambda t: 118 + int(30 * math.sin(t / 10 + 0.3))),
            8200: (1, lambda t: 121 + int(30 * math.sin(t / 10 + 0.6))),
            8213: (1, lambda t: 276 + self.rng.randint(-1, 1)),                                # V bat ÷10
            8227: (1, lambda t: 42 + self.rng.randint(-1, 1)),                                 # bar ÷10
            8228: (1, lambda t: 78 + int(t / 60) % 10),                                        # °C
            8229: (1, lambda t: max(0, 87 - int(t / 120))),                                    # %
            8235: (1, lambda t: 0b0000_0000_0001_0011 | ((int(t) % 2) << 7)),
            8239: (1, lambda t: 0b0000_0000_0000_0101),
            8330: (1, lambda t: 5),
            8206: (2, lambda t: 12345 + int(t / 3600)),                                        # I32 h
            8207: (1, lambda t: self.starts),
            8236: (1, lambda t: (-12) & 0xFFFF),                                               # I16 negativo
        }

    def read_registers(self, func: int, addr: int, count: int) -> list[int] | int:
        if func == 4:
            return 1   # el ComAp solo usa la función 03
        if addr in self.writable:
            return [self.writable[addr]] if count == 1 else 2
        obj = self.objects.get(addr)
        if obj is None or count != obj[0]:
            return 2
        n, fn = obj
        v = fn(time.monotonic() - self.t0) & ((1 << (16 * n)) - 1)
        return [(v >> (16 * (n - 1 - i))) & 0xFFFF for i in range(n)]

    def _handle(self, adu: bytes) -> bytes | None:
        if len(adu) >= 2 and adu[1] in (1, 2, 5, 15, 0x2B) and check_crc(adu) and adu[0] == self.slave_id:
            return self._exc(adu[1], 1)
        return super()._handle(adu)

    def _writable(self, addr: int) -> bool:
        return addr in self.writable

    def _write(self, addr: int, value: int) -> None:
        self.writable[addr] = value


def _f32_regs(value: float) -> tuple[int, int]:
    hi, lo = struct.unpack(">HH", struct.pack(">f", value))
    return hi, lo


def make_hg702_simulator(slave_id: int = 2, literal: bool = False, swapped_float: bool = False,
                         seed: int | None = None) -> SlaveSimulator:
    """Analizador de agua tipo HYDROGUARD HG-702.

    literal=False: el equipo usa direcciones con desplazamiento (30000 → 0).
    literal=True: el equipo usa las direcciones tal cual (30000 → 30000).
    swapped_float: Float32 con palabras intercambiadas (CDAB).
    """
    rng = random.Random(seed)
    b_in, b_hold, b_di = (30000, 40000, 10000) if literal else (0, 0, 0)
    floats = [0.85, 7.21, 715.0, 24.6, 1250.0, 0.32, 1.05, 0.20, 845.0]   # cloro, pH, redox…
    inputs: dict[int, object] = {}
    for i, base in enumerate(floats):
        def word(w, base=base):
            def f(t):
                hi, lo = _f32_regs(base * (1 + rng.uniform(-0.003, 0.003)))
                pair = (lo, hi) if swapped_float else (hi, lo)
                return pair[w]
            return f
        inputs[b_in + 2 * i], inputs[b_in + 2 * i + 1] = word(0), word(1)
    inputs[b_in + 18] = lambda t: 0b0000_0000_0000_1001 if int(t) % 20 < 10 else 0   # reactivo bajo + sin flujo
    inputs[b_in + 19] = 702
    holding = {b_hold: 1, b_hold + 1: 10}
    coils = {i: (1 if i in (0, 2) else 0) for i in range(6)}
    discrete = {b_di + a: (1 if a in (15, 20, 33) else 0) for a in range(15, 58)}
    sim = SlaveSimulator(slave_id, holding=holding, inputs=inputs, coils=coils, discrete=discrete, seed=seed)
    sim.holding_readonly = True
    return sim


def make_meter_simulator(slave_id: int = 1, seed: int | None = None, smooth: bool = False) -> SlaveSimulator:
    """Medidor de energía genérico (estilo Eastron SDM630): input registers Float32.

    smooth=True (modo DEMO): valores que oscilan suavemente con el tiempo, como una carga real,
    y energías que crecen; las dos palabras de cada Float32 salen siempre del mismo valor.
    """
    import math
    rng = random.Random(seed)
    values = {0: 230.0, 2: 231.0, 4: 229.5, 6: 12.0, 8: 11.5, 10: 12.4, 12: 2760.0, 14: 2650.0,
              16: 2840.0, 52: 8250.0, 62: 0.97, 70: 50.0, 72: 1234.5, 342: 1300.2}
    swing = {0: 0.01, 2: 0.01, 4: 0.01, 6: 0.25, 8: 0.25, 10: 0.25, 12: 0.25, 14: 0.25, 16: 0.25, 52: 0.25,
             62: 0.02, 70: 0.002}

    def demo_value(addr: int, base: float, t: float) -> float:
        if addr in (72, 342):                       # energía acumulada (kWh): siempre crece
            return base + t * 8.25 / 3600
        a = swing.get(addr, 0.0)
        phase = addr * 0.7
        load = math.sin(t / 9 + phase) * 0.7 + math.sin(t / 3.1 + phase * 2) * 0.3
        return base * (1 + a * load)

    inputs: dict[int, object] = {}
    for addr in range(0, 344, 2):
        base = values.get(addr, 0.0)
        noise = 0.002 * base

        if smooth:
            def word(i, addr=addr, base=base):
                return lambda t: _f32_regs(demo_value(addr, base, round(t, 1)))[i]
        else:
            def word(i, base=base, noise=noise):
                return lambda t: _f32_regs(base + rng.uniform(-noise, noise) if noise else base)[i]
        inputs[addr], inputs[addr + 1] = word(0), word(1)
    holding = {0x0012: 1, 0x001C: 2}          # p. ej. parámetros configurables
    coils = {i: 0 for i in range(8)}
    discrete = {i: (1 if i in (0, 3) else 0) for i in range(8)}
    ident = {0: "SimuMeter", 1: "SM-630", 2: "1.4.2", 4: "Medidor simulado", 5: "SM-630-MOD"}
    return SlaveSimulator(slave_id, holding=holding, inputs=inputs, coils=coils, discrete=discrete,
                          identification=ident, seed=seed)


class LoopbackTransport(Transport):
    """Transporte en memoria conectado a un simulador, con fallos inyectables."""

    kind = "serial"

    def __init__(self, sim: ComApSimulator | list[ComApSimulator] | None, *, echo: bool = False,
                 corrupt: float = 0.0, drop: float = 0.0, invert: bool = False,
                 delay: float = 0.0, seed: int = 0, baudrate: int = 19200,
                 config=None, device_line: tuple | None = None):
        self.sims = sim if isinstance(sim, list) else ([sim] if sim else [])
        self.echo = echo
        self.corrupt = corrupt
        self.drop = drop
        self.invert = invert
        self.delay = delay
        self.rng = random.Random(seed)
        self.baudrate = baudrate
        self._open = False
        self._rx = bytearray()
        self._ready_at = 0.0
        self.fail_next_write = False
        self.written: list[bytes] = []
        # config: SerialConfig del maestro; device_line: (baud, paridad) del esclavo.
        # Si no coinciden, el esclavo "oye" basura y no contesta (como en un bus real).
        self.config = config
        self.device_line = device_line

    def open(self):
        self._open = True

    def close(self):
        self._open = False

    @property
    def is_open(self):
        return self._open

    def write(self, data: bytes):
        from .core.errors import TransportError
        if self.listen_only:
            raise TransportError("Modo solo escucha: transmisión bloqueada")
        if self.fail_next_write:
            self.fail_next_write = False
            raise TransportError("Puerto desaparecido (simulado)")
        self.written.append(bytes(data))
        self._ready_at = time.monotonic() + self.delay
        if self.echo:
            self._rx += data
        if self.rng.random() < self.drop:
            return
        if self.device_line and self.config and \
                (self.config.baudrate, self.config.parity) != tuple(self.device_line):
            return
        for s in self.sims:
            resp = s.handle(bytes(data))
            if resp is None:
                continue
            resp = bytearray(resp)
            if self.invert:
                resp = bytearray(b if b in (0, 0xFF) else (0x00 if bin(b).count("1") < 4 else 0xFF)
                                 for b in resp) + b"\x00\x00"
            if self.corrupt and self.rng.random() < self.corrupt:
                i = self.rng.randrange(len(resp))
                resp[i] ^= 1 << self.rng.randrange(8)
            self._rx += resp

    def read(self, size: int, timeout: float) -> bytes:
        if not self._rx:
            time.sleep(timeout)
            return b""
        wait = self._ready_at - time.monotonic()
        if wait > 0:
            if wait > timeout:
                time.sleep(timeout)
                return b""
            time.sleep(wait)
        out = bytes(self._rx[:size])
        del self._rx[:size]
        return out

    def inject(self, data: bytes) -> None:
        """Bytes que «llegan» sin haberlos pedido (otro maestro, equipo que transmite solo…)."""
        self._rx += data
        self._ready_at = 0.0

    def discard_input(self):
        self._rx.clear()

    def describe(self):
        return f"loopback {self.config.short() if self.config else self.baudrate}"

    def reconfigure(self, config):
        self.config = config

    @property
    def char_time(self):
        return 11 / (self.config.baudrate if self.config else self.baudrate)


class ModbusTcpServer:
    """Servidor TCP de pruebas sobre un simulador (sockets reales, en un hilo).

    framing="mbap": Modbus TCP. framing="rtu": RTU encapsulado (pasarela transparente).
    """

    def __init__(self, sim: SlaveSimulator, host: str = "127.0.0.1", port: int = 0,
                 framing: str = "mbap", any_unit: bool = False):
        import socket
        import threading
        self.sim = sim
        self.framing = framing
        self.any_unit = any_unit          # muchos equipos TCP ignoran el Unit ID
        self._srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._srv.bind((host, port))
        self._srv.listen(4)
        self.host, self.port = self._srv.getsockname()
        self._stop = threading.Event()
        self._clients: list = []
        self._thread = threading.Thread(target=self._accept_loop, daemon=True)
        self._thread.start()

    def _accept_loop(self) -> None:
        import threading
        self._srv.settimeout(0.2)
        while not self._stop.is_set():
            try:
                conn, _ = self._srv.accept()
            except OSError:
                continue
            self._clients.append(conn)
            threading.Thread(target=self._serve, args=(conn,), daemon=True).start()

    def _answer_pdu(self, unit: int, pdu: bytes) -> bytes | None:
        if self.any_unit:
            unit = self.sim.slave_id
        resp = self.sim._handle(append_crc(bytes((unit,)) + pdu))
        return None if resp is None else resp[1:-2]

    def _serve(self, conn) -> None:
        conn.settimeout(0.2)
        buf = bytearray()
        while not self._stop.is_set():
            try:
                chunk = conn.recv(4096)
            except OSError:
                if self.framing == "rtu" and buf:
                    req, buf = bytes(buf), bytearray()
                    resp = self.sim.handle(req)
                    if resp:
                        conn.sendall(resp)
                continue
            if not chunk:
                break
            buf += chunk
            if self.framing == "rtu":
                continue          # se responde tras el silencio (timeout de recv)
            while len(buf) >= 7:
                length = buf[4] << 8 | buf[5]
                if len(buf) < 6 + length:
                    break
                adu, buf = bytes(buf[:6 + length]), buf[6 + length:]
                tid, unit, pdu = adu[:2], adu[6], adu[7:]
                resp = self._answer_pdu(unit, pdu)
                if resp is not None:
                    conn.sendall(tid + b"\x00\x00" + struct.pack(">H", len(resp) + 1) + bytes((unit,)) + resp)
        conn.close()

    def close(self) -> None:
        self._stop.set()
        for c in self._clients:
            try:
                c.close()
            except OSError:
                pass
        self._srv.close()
        self._thread.join(1)


class DemoTransport(LoopbackTransport):
    """Puerto «DEMO»: medidor de energía simulado para probar la app sin hardware."""

    def describe(self):
        from .i18n import tr
        return tr("DEMO · equipo simulado")


def make_demo_transport(config) -> DemoTransport:
    sims = [make_meter_simulator(1, smooth=True), make_hg702_simulator(2), ComApSimulator(5)]
    return DemoTransport(sims, delay=0.015, config=config)
