"""Definición de registros, decodificación de tipos y persistencia JSON."""

from __future__ import annotations

import json
import math
import re
import struct
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from ..i18n import tr

BIT_TYPES = ("Bit", "Bits")
REGISTER_TYPES = ("U16", "I16", "Binary16", "U32", "I32", "F32", "U64", "I64", "F64", "ASCII")
DATA_TYPES = REGISTER_TYPES + BIT_TYPES
TYPE_REGISTERS = {"U16": 1, "I16": 1, "Binary16": 1, "U32": 2, "I32": 2, "F32": 2,
                  "U64": 4, "I64": 4, "F64": 4, "Bit": 1}
NUMERIC_TYPES = ("U16", "I16", "U32", "I32", "F32", "U64", "I64", "F64")
_STRUCT = {"U16": ">H", "I16": ">h", "Binary16": ">H", "U32": ">I", "I32": ">i", "F32": ">f",
           "U64": ">Q", "I64": ">q", "F64": ">d"}

# A = byte más significativo. El nombre indica cómo llegan los bytes en los registros.
BYTE_ORDERS = {
    "ABCD": tr("ABCD · big-endian (estándar)"),
    "CDAB": tr("CDAB · palabras intercambiadas («swapped float»)"),
    "BADC": tr("BADC · bytes invertidos"),
    "DCBA": tr("DCBA · little-endian"),
}
FILE_FORMAT_VERSION = 2


def ordered_bytes(regs: list[int], order: str = "ABCD") -> bytes:
    """Bytes del valor de más a menos significativo, deshaciendo el orden del equipo."""
    words = list(regs)
    if order in ("CDAB", "DCBA"):
        words.reverse()
    data = b"".join(struct.pack(">H", w & 0xFFFF) for w in words)
    if order in ("BADC", "DCBA"):
        data = bytes(b for i in range(0, len(data), 2) for b in (data[i + 1], data[i]))
    return data


def decode(dtype: str, regs: list[int], order: str = "ABCD") -> int | float | str:
    if dtype == "Bit":
        return 1 if regs and regs[0] else 0
    if dtype == "Bits":   # bit i del entero = dirección inicial + i
        return sum(1 << i for i, b in enumerate(regs) if b)
    if dtype == "ASCII":
        text = ordered_bytes(regs, order).split(b"\x00")[0].decode("latin-1")
        return "".join(ch if ch.isprintable() else "·" for ch in text).strip()
    n = TYPE_REGISTERS[dtype]
    if len(regs) != n:
        raise ValueError(tr("{dtype} necesita {n} registro(s), llegaron {len}").format(dtype=dtype, n=n, len=len(regs)))
    return struct.unpack(_STRUCT[dtype], ordered_bytes(regs, order))[0]


def regs_to_uint(regs: list[int], order: str = "ABCD") -> int:
    return int.from_bytes(ordered_bytes(regs, order), "big")


def format_hex(regs: list[int], order: str = "ABCD") -> str:
    return "0x" + f"{regs_to_uint(regs, order):0{4 * len(regs)}X}"


def format_bin(regs: list[int], order: str = "ABCD") -> str:
    bits = f"{regs_to_uint(regs, order):0{16 * len(regs)}b}"
    return " ".join(bits[i:i + 4] for i in range(0, len(bits), 4))


def auto_decimals(divisor: float) -> int:
    if divisor <= 1:
        return 0
    return min(6, max(0, math.ceil(round(math.log10(divisor), 6))))


# -- notación de referencias Modbus (40001, 30001...) -----------------------------------
_REF_PREFIX = {1: "0", 2: "1", 4: "3", 3: "4"}
_PREFIX_FUNC = {v: k for k, v in _REF_PREFIX.items()}


def modbus_reference(function: int, address: int) -> str:
    """Referencia clásica de 6 dígitos (base 1): función 03, dirección 0 → 400001."""
    return f"{_REF_PREFIX[function]}{address + 1:05d}"


def parse_reference(text: str) -> tuple[int, int]:
    """'40001', '400001', '4x0001', '3:00010' → (función, dirección base 0)."""
    digits = re.sub(r"[^0-9]", "", text)
    if len(digits) not in (5, 6) or digits[0] not in _PREFIX_FUNC:
        raise ValueError(tr("Referencia no válida: usa 0xxxx, 1xxxx, 3xxxx o 4xxxx (5 o 6 dígitos)"))
    n = int(digits[1:])
    if not 1 <= n <= 65536:
        raise ValueError(tr("El número de la referencia debe estar entre 1 y 65536"))
    return _PREFIX_FUNC[digits[0]], n - 1


@dataclass
class RegisterDef:
    name: str
    address: int
    dtype: str = "U16"
    divisor: float = 1.0
    unit: str = ""
    function: int = 3
    byte_order: str = "ABCD"
    poll: bool = True
    chart: bool = False
    decimals: int | None = None     # None = automático según divisor
    description: str = ""
    offset: float = 0.0             # valor = crudo ÷ divisor + offset
    length: int = 8                 # solo ASCII: n.º de registros
    slave: int | None = None        # None = el Slave ID de la conexión
    read_only: bool = False         # el panel de escritura se niega a escribir aquí
    bit_names: dict[int, str] = field(default_factory=dict)   # Binary16/Bits: nombre de cada bit
    key: str = field(default_factory=lambda: uuid.uuid4().hex[:12], compare=False)

    def __post_init__(self):
        if self.dtype not in DATA_TYPES:
            raise ValueError(tr("Tipo desconocido: {dtype}").format(dtype=self.dtype))
        if self.function not in (1, 2, 3, 4):
            raise ValueError(tr("La función de lectura debe ser 01, 02, 03 o 04"))
        if self.function in (1, 2) and self.dtype not in BIT_TYPES:
            raise ValueError(tr("Las funciones 01/02 leen bits: el tipo debe ser «Bit» o «Bits»"))
        if self.function in (3, 4) and self.dtype in BIT_TYPES:
            raise ValueError(tr("Los tipos «Bit»/«Bits» son para las funciones 01/02 (para bits de un registro usa Binary16)"))
        if self.dtype == "Bits" and not 1 <= int(self.length) <= 2000:
            raise ValueError(tr("Un bloque de bits debe tener entre 1 y 2000 bits"))
        self.bit_names = {int(k): str(v) for k, v in (self.bit_names or {}).items() if str(v).strip()}
        if self.byte_order not in BYTE_ORDERS:
            raise ValueError(tr("Orden de bytes desconocido: {byte_order}").format(byte_order=self.byte_order))
        if not self.divisor:
            raise ValueError(tr("El divisor de escala no puede ser 0"))
        if self.dtype == "ASCII" and not 1 <= int(self.length) <= 125:
            raise ValueError(tr("La longitud ASCII debe estar entre 1 y 125 registros"))
        if self.slave is not None and not 1 <= int(self.slave) <= 247:
            raise ValueError(tr("El Slave ID del registro debe estar entre 1 y 247"))
        self.address = int(self.address)
        if not 0 <= self.address <= 0xFFFF or self.address + self.count > 0x10000:
            raise ValueError(tr("Dirección fuera de rango: {address}").format(address=self.address))
        self.divisor = float(self.divisor)
        self.offset = float(self.offset)
        self.length = int(self.length)

    @property
    def count(self) -> int:
        return self.length if self.dtype in ("ASCII", "Bits") else TYPE_REGISTERS[self.dtype]

    @property
    def is_bits(self) -> bool:
        return self.dtype == "Binary16"

    @property
    def is_bit(self) -> bool:
        return self.dtype == "Bit"

    @property
    def is_bit_block(self) -> bool:
        return self.dtype == "Bits"

    @property
    def is_text(self) -> bool:
        return self.dtype == "ASCII"

    @property
    def is_numeric(self) -> bool:
        return self.dtype in NUMERIC_TYPES or self.is_bit

    @property
    def reference(self) -> str:
        return modbus_reference(self.function, self.address)

    def value(self, regs: list[int]) -> int | float | str:
        raw = decode(self.dtype, regs, self.byte_order)
        if self.dtype not in NUMERIC_TYPES or (self.divisor == 1 and self.offset == 0):
            return raw
        return raw / self.divisor + self.offset

    def active_bits(self, value: int) -> list[int]:
        n = 16 if self.is_bits else self.count
        return [i for i in range(n) if int(value) >> i & 1]

    def bit_label(self, i: int) -> str:
        """Nombre del bit i; en bloques de bits, por defecto su dirección."""
        if i in self.bit_names:
            return self.bit_names[i]
        return str(self.address + i) if self.is_bit_block else f"bit {i}"

    def alarm_text(self, value: int) -> str:
        """Bits activos con nombre, p. ej. «Reactivo bajo, Sin flujo»."""
        on = self.active_bits(value)
        if not on:
            return tr("ninguno activo")
        return ", ".join(self.bit_label(i) for i in on)

    def format_value(self, value, with_unit: bool = False) -> str:
        if value is None:
            return "—"
        if isinstance(value, str):
            text = value
        elif self.is_bit_block:
            text = "".join("1" if int(value) >> i & 1 else "0" for i in range(self.count))
            text = " ".join(text[i:i + 8] for i in range(0, len(text), 8))
        elif self.is_bits:
            text = f"{int(value):016b}"
            text = " ".join(text[i:i + 4] for i in range(0, 16, 4))
        elif self.is_bit:
            text = str(int(value))
        elif isinstance(value, float) and (math.isnan(value) or math.isinf(value)):
            text = str(value)
        else:
            d = self.decimals if self.decimals is not None else auto_decimals(self.divisor)
            if self.dtype in ("F32", "F64") and self.decimals is None:
                d = 3
            if d:
                text = f"{value:.{d}f}"
            else:
                text = f"{round(value):d}" if isinstance(value, float) else str(value)
        return f"{text} {self.unit}".rstrip() if with_unit and self.unit else text

    def scale_text(self) -> str:
        if self.dtype not in NUMERIC_TYPES:
            return "—"
        if self.divisor == 1:
            text = "÷1"
        elif self.divisor < 1:
            text = f"×{1 / self.divisor:g}"
        else:
            text = f"÷{self.divisor:g}"
        if self.offset:
            text += f" {self.offset:+g}"
        return text

    def type_text(self) -> str:
        t = f"{self.dtype}[{self.length}]" if self.is_text or self.is_bit_block else self.dtype
        if self.count > 1 or self.is_text:
            if self.byte_order != "ABCD":
                t += f" · {self.byte_order}"
        elif self.byte_order in ("BADC", "DCBA"):
            t += tr(" · bytes inv.")
        return t

    def to_dict(self) -> dict:
        d = {
            "name": self.name, "address": self.address, "type": self.dtype,
            "function": self.function, "divisor": self.divisor, "offset": self.offset,
            "unit": self.unit, "byte_order": self.byte_order, "poll": self.poll,
            "chart": self.chart, "decimals": self.decimals, "description": self.description,
        }
        if self.is_text or self.is_bit_block:
            d["length"] = self.length
        if self.slave is not None:
            d["slave"] = self.slave
        if self.read_only:
            d["read_only"] = True
        if self.bit_names:
            d["bit_names"] = {str(k): v for k, v in sorted(self.bit_names.items())}
        return d

    @classmethod
    def from_dict(cls, d: dict) -> "RegisterDef":
        order = d.get("byte_order")
        if order is None:   # formato v1
            order = "CDAB" if d.get("word_order") == "little" else "ABCD"
        slave = d.get("slave")
        return cls(
            name=str(d["name"]), address=int(d["address"]), dtype=str(d.get("type", "U16")),
            divisor=float(d.get("divisor", 1.0)), unit=str(d.get("unit", "")),
            function=int(d.get("function", 3)), byte_order=str(order),
            poll=bool(d.get("poll", True)), chart=bool(d.get("chart", False)),
            decimals=d.get("decimals"), description=str(d.get("description", "")),
            offset=float(d.get("offset", 0.0)), length=int(d.get("length", 8)),
            slave=None if slave in (None, "", 0) else int(slave),
            read_only=bool(d.get("read_only", False)),
            bit_names={int(k): str(v) for k, v in (d.get("bit_names") or {}).items()},
        )


def comap_registers() -> list[RegisterDef]:
    """Registros iniciales para ComAp InteliLite NT MRS 16 (escalas estimadas: verificar)."""
    R = RegisterDef
    return [
        R("RPM", 8209, "U16", 1, "RPM", chart=True),
        R("Frecuencia gen", 8210, "U16", 10, "Hz", chart=True),
        R("V gen L1-N", 8192, "U16", 1, "V", chart=True),
        R("V gen L2-N", 8193, "U16", 1, "V"),
        R("V gen L3-N", 8194, "U16", 1, "V"),
        R("V gen L1-L2", 9628, "U16", 1, "V"),
        R("V gen L2-L3", 9629, "U16", 1, "V"),
        R("V gen L3-L1", 9630, "U16", 1, "V"),
        R("Corriente L1", 8198, "U16", 1, "A", chart=True),
        R("Corriente L2", 8199, "U16", 1, "A"),
        R("Corriente L3", 8200, "U16", 1, "A"),
        R("Voltaje batería", 8213, "I16", 10, "V", chart=True),
        R("Presión aceite", 8227, "I16", 10, "bar"),
        R("Temp motor", 8228, "I16", 1, "°C", chart=True),
        R("Nivel combustible", 8229, "I16", 1, "%"),
        R("Entradas binarias", 8235, "Binary16"),
        R("Salidas binarias", 8239, "Binary16"),
        R("Estado motor", 8330, "U16"),
        R("Horas de marcha", 8206, "I32", 1, "h"),
        R("N.º arranques", 8207, "U16"),
    ]


# Compatibilidad con versiones anteriores
default_registers = comap_registers


def save_registers(path: str | Path, regs: list[RegisterDef]) -> None:
    data = {"format": "modbusdiag-registers", "version": FILE_FORMAT_VERSION,
            "registers": [r.to_dict() for r in regs]}
    write_json_atomic(path, data)


def parse_register_list(items) -> list[RegisterDef]:
    if not isinstance(items, list):
        raise ValueError(tr("Formato de lista de registros no válido"))
    regs = []
    for i, item in enumerate(items, 1):
        try:
            regs.append(RegisterDef.from_dict(item))
        except (KeyError, ValueError, TypeError) as e:
            raise ValueError(tr("Registro n.º {i} no válido: {e}").format(i=i, e=e)) from e
    return regs


def load_registers(path: str | Path) -> list[RegisterDef]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    return parse_register_list(data["registers"] if isinstance(data, dict) else data)


def write_json_atomic(path: str | Path, data) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)  # escritura atómica: no se corrompe el archivo si se corta
