"""Variables vigiladas en modo DF1: el usuario elige direcciones (N7:0, F8:1, T4:0.ACC,
B3:0/5…) y su valor actual se obtiene del tráfico capturado (lecturas y escrituras).

El analizador es pasivo: una variable solo se actualiza cuando el SCADA la lee o la escribe.
"""

from __future__ import annotations

import json
import math
import re
import struct
from dataclasses import dataclass, field

from .pccc import ELEMENT_SIZE, FILE_TYPE_NAMES, TypedAddress
from ..i18n import tr

DEFAULT_FILE = {"O": 0, "I": 1, "S": 2, "B": 3, "T": 4, "C": 5, "R": 6, "N": 7, "F": 8}
WORD_FILES = ("N", "B", "S", "O", "I", "A")      # una palabra de 16 bits por elemento
STRUCT_FILES = ("T", "C", "R")                    # 3 palabras: control, PRE/LEN, ACC/POS
SUB_WORDS = {"T": {"PRE": 1, "ACC": 2}, "C": {"PRE": 1, "ACC": 2}, "R": {"LEN": 1, "POS": 2}}
SUB_BITS = {"T": {"EN": 15, "TT": 14, "DN": 13},
            "C": {"CU": 15, "CD": 14, "DN": 13, "OV": 12, "UN": 11},
            "R": {"EN": 15, "EU": 14, "DN": 13, "EM": 12, "ER": 11, "UL": 10, "IN": 9, "FD": 8}}

_ADDR_RE = re.compile(
    r"^(?P<t>ST|O|I|S|B|T|C|R|N|F|A|L)(?P<f>\d+)?(?::(?P<e>\d+))?"
    r"(?:\.(?P<s>[A-Z]+|\d+))?(?:/(?P<b>\d+))?$")


@dataclass
class ParsedAddress:
    ftype: str
    file: int
    element: int
    word: int | None = None     # palabra dentro del elemento (T/C/R: 0 control, 1 PRE, 2 ACC)
    bit: int | None = None

    def text(self) -> str:
        base = f"{self.ftype}:{self.element}" if self.ftype in ("O", "I") else f"{self.ftype}{self.file}:{self.element}"
        if self.ftype in STRUCT_FILES:
            if self.bit is not None and self.word in (0, None):
                names = {v: k for k, v in SUB_BITS[self.ftype].items()}
                return base + (f".{names[self.bit]}" if self.bit in names else f"/{self.bit}")
            if self.word:
                names = {v: k for k, v in SUB_WORDS[self.ftype].items()}
                return base + f".{names.get(self.word, self.word)}"
            return base
        return base + (f"/{self.bit}" if self.bit is not None else "")

    def describe(self) -> str:
        kind = FILE_TYPE_NAMES.get(self.ftype, self.ftype)
        what = "bit" if self.bit is not None else ("palabra" if self.word else "elemento")
        return tr("Archivo {ftype}{file} ({kind}) · {what}").format(ftype=self.ftype, file=self.file, kind=kind, what=what)


def parse_address(text: str) -> ParsedAddress:
    """«N7:0», «F8:1», «T4:0.ACC», «T4:0.DN», «B3:0/5», «B3/17», «I:1/3», «L10:2»…"""
    t = text.strip().upper().replace(" ", "")
    m = _ADDR_RE.match(t)
    if not m:
        raise ValueError(tr("Dirección no válida. Ejemplos: N7:0, F8:1, T4:0.ACC, B3:0/5, B3/17"))
    ftype = m["t"]
    file_no = int(m["f"]) if m["f"] is not None else DEFAULT_FILE.get(ftype)
    if file_no is None:
        raise ValueError(tr("Falta el número de archivo (p. ej. {ftype}9:0)").format(ftype=ftype))
    bit = int(m["b"]) if m["b"] is not None else None
    if m["e"] is None:
        # B3/17: número de bit absoluto dentro del archivo
        if bit is None or ftype not in WORD_FILES:
            raise ValueError(tr("Falta el elemento (p. ej. N7:0). La forma B3/17 solo vale para bits."))
        return ParsedAddress(ftype, file_no, bit // 16, bit=bit % 16)
    elem = int(m["e"])
    word = None
    sub = m["s"]
    if sub is not None:
        if ftype not in STRUCT_FILES:
            raise ValueError(tr("«.{sub}» solo vale para temporizadores, contadores y control (T, C, R)").format(sub=sub))
        if sub.isdigit():
            word = int(sub)
            if word > 2:
                raise ValueError(tr("Los elementos T/C/R tienen 3 palabras (.0 a .2)"))
        elif sub in SUB_WORDS[ftype]:
            word = SUB_WORDS[ftype][sub]
        elif sub in SUB_BITS[ftype]:
            word, bit = 0, SUB_BITS[ftype][sub]
        else:
            valid = ", ".join(list(SUB_WORDS[ftype]) + list(SUB_BITS[ftype]))
            raise ValueError(tr("Subelemento «.{sub}» no válido para {ftype}. Válidos: {valid}").format(sub=sub, ftype=ftype, valid=valid))
    if bit is not None and not 0 <= bit <= 15:
        raise ValueError(tr("El número de bit va de 0 a 15 dentro de una palabra"))
    if bit is not None and ftype in ("F", "L", "ST"):
        raise ValueError(tr("No se pueden direccionar bits de este tipo de archivo"))
    return ParsedAddress(ftype, file_no, elem, word, bit)


@dataclass
class WatchVar:
    address: str
    name: str = ""
    unit: str = ""
    divisor: float = 1.0
    decimals: int | None = None

    def parsed(self) -> ParsedAddress:
        return parse_address(self.address)

    @property
    def label(self) -> str:
        return self.name or self.address

    def to_dict(self) -> dict:
        d = {"address": self.address, "name": self.name, "unit": self.unit, "divisor": self.divisor}
        if self.decimals is not None:
            d["decimals"] = self.decimals
        return d

    @classmethod
    def from_dict(cls, d: dict) -> "WatchVar":
        v = cls(str(d["address"]), str(d.get("name", "")), str(d.get("unit", "")),
                float(d.get("divisor", 1.0)) or 1.0, d.get("decimals"))
        v.parsed()          # valida
        return v


def vars_to_json(vars_: list[WatchVar]) -> str:
    return json.dumps({"format": "modbusdiag-df1-watch", "version": 1,
                       "variables": [v.to_dict() for v in vars_]}, indent=2, ensure_ascii=False)


def vars_from_json(text: str) -> list[WatchVar]:
    data = json.loads(text)
    items = data["variables"] if isinstance(data, dict) else data
    out = []
    for i, d in enumerate(items, 1):
        try:
            out.append(WatchVar.from_dict(d))
        except (KeyError, ValueError, TypeError) as e:
            raise ValueError(tr("Variable n.º {i} no válida: {e}").format(i=i, e=e)) from e
    return out


# -- observaciones del tráfico ---------------------------------------------------------------
@dataclass
class Observation:
    """Datos de un archivo vistos en el tráfico (lectura confirmada o escritura confirmada)."""
    ts: float
    addr: TypedAddress
    data: bytes
    source: str                 # «lectura» | «escritura»
    mask: bytes = b""           # escritura enmascarada


def _slots(addr: TypedAddress, data: bytes):
    """Genera (elemento, palabra|None, bytes) de los datos de una lectura/escritura."""
    t = addr.ftype
    if t in STRUCT_FILES:
        start_word = addr.sub or 0
        if start_word == 0 and len(data) % 6 == 0:
            for i in range(len(data) // 6):
                for w in range(3):
                    yield addr.element + i, w, data[i * 6 + 2 * w:i * 6 + 2 * w + 2]
        else:
            for i in range(len(data) // 2):
                k = start_word + i
                yield addr.element + k // 3, k % 3, data[2 * i:2 * i + 2]
        return
    size = ELEMENT_SIZE.get(t, 2)
    for i in range(len(data) // size):
        yield addr.element + i, None, data[i * size:(i + 1) * size]


def _raw_value(p: ParsedAddress, word_bytes: bytes):
    t = p.ftype
    if t == "F":
        return struct.unpack("<f", word_bytes)[0]
    if t == "L":
        return struct.unpack("<i", word_bytes)[0]
    if t == "ST":
        n = struct.unpack_from("<H", word_bytes)[0]
        raw = word_bytes[2:84]
        sw = bytes(b for i in range(0, len(raw) - 1, 2) for b in (raw[i + 1], raw[i]))
        return sw[:n].decode("latin-1", "replace")
    u = struct.unpack("<H", word_bytes[:2])[0]
    if p.bit is not None:
        return (u >> p.bit) & 1
    if t in ("B", "S", "O", "I") or (t in STRUCT_FILES and p.word == 0):
        return u                                    # palabra de bits
    return u - 0x10000 if u & 0x8000 else u         # entero con signo


@dataclass
class WatchState:
    var: WatchVar
    value: object = None            # valor crudo (int, float, str, dict para T/C/R completos)
    ts: float | None = None
    source: str = ""
    count: int = 0
    vmin: float | None = None
    vmax: float | None = None
    error: str = ""
    history: list = field(default_factory=list)     # [(ts, valor escalado)] numérico

    @property
    def scaled(self):
        v = self.value
        if isinstance(v, (int, float)) and not isinstance(v, bool) and self.var.divisor != 1:
            return v / self.var.divisor
        return v

    def text(self) -> str:
        v = self.scaled
        p = self.var.parsed()
        if v is None:
            return "—"
        if isinstance(v, dict):         # elemento T/C/R completo
            names = {"T": ("PRE", "ACC"), "C": ("PRE", "ACC"), "R": ("LEN", "POS")}[p.ftype]
            return f"{names[1]} {v['w2']}  /  {names[0]} {v['w1']}"
        if p.bit is not None:
            return "ON" if v else "OFF"
        if isinstance(v, str):
            return v
        if p.ftype in ("B", "S", "O", "I") or (p.ftype in STRUCT_FILES and p.word == 0):
            bits = f"{int(v):016b}"
            return " ".join(bits[i:i + 4] for i in range(0, 16, 4))
        if isinstance(v, float) and (math.isnan(v) or math.isinf(v)):
            return str(v)
        d = self.var.decimals
        if d is None:
            if p.ftype == "F":
                d = 3
            elif self.var.divisor > 1:
                d = max(0, math.ceil(round(math.log10(self.var.divisor), 6)))
            else:
                d = 0
        return f"{v:.{d}f}" if d else str(round(v) if isinstance(v, float) else v)

    def flags(self) -> str:
        """Bits de estado de un elemento T/C/R completo (EN TT DN…)."""
        p = self.var.parsed()
        if isinstance(self.value, dict):
            ctrl = self.value["w0"]
            names = SUB_BITS[p.ftype]
            on = [n for n, b in names.items() if ctrl >> b & 1 and n in ("EN", "TT", "DN", "CU", "CD", "OV", "UN")]
            return " ".join(on) or "—"
        return ""


def evaluate(vars_: list[WatchVar], observations: list[Observation], history: int = 600) -> list[WatchState]:
    """Calcula el último valor de cada variable recorriendo las observaciones en orden."""
    states = []
    index: dict[tuple, list[tuple[WatchState, ParsedAddress]]] = {}
    for v in vars_:
        st = WatchState(v)
        try:
            p = v.parsed()
        except ValueError as e:
            st.error = str(e)
            states.append(st)
            continue
        states.append(st)
        index.setdefault((p.ftype, p.file), []).append((st, p))
    if not index:
        return states
    for ob in sorted(observations, key=lambda o: o.ts):
        targets = index.get((ob.addr.ftype, ob.addr.file))
        if not targets:
            continue
        mask = int.from_bytes(ob.mask[:2], "little") if ob.mask else None
        whole: dict[int, dict] = {}
        for elem, word, chunk in _slots(ob.addr, ob.data):
            for st, p in targets:
                if p.element != elem:
                    continue
                if p.ftype in STRUCT_FILES:
                    if p.word is None and p.bit is None:          # elemento completo
                        d = whole.setdefault(elem, {})
                        if word is not None and len(chunk) == 2:
                            u = struct.unpack("<H", chunk)[0]
                            d[f"w{word}"] = u if word == 0 else (u - 0x10000 if u & 0x8000 else u)
                        if len(d) == 3:
                            _set(st, dict(d), ob, history)
                        continue
                    if word != (p.word or 0):
                        continue
                if mask is not None:
                    if p.bit is not None and not mask >> p.bit & 1:
                        continue
                    if p.bit is None and mask != 0xFFFF:
                        continue                                  # palabra parcialmente escrita
                try:
                    _set(st, _raw_value(p, chunk), ob, history)
                except struct.error:
                    pass
    return states


def _set(st: WatchState, value, ob: Observation, history: int) -> None:
    st.value, st.ts, st.source = value, ob.ts, ob.source
    st.count += 1
    sv = st.scaled
    if isinstance(sv, (int, float)) and not isinstance(sv, bool):
        st.vmin = sv if st.vmin is None else min(st.vmin, sv)
        st.vmax = sv if st.vmax is None else max(st.vmax, sv)
        st.history.append((ob.ts, float(sv)))
        if len(st.history) > history:
            del st.history[:-history]


def seen_addresses(observations: list[Observation], limit: int = 400) -> list[tuple[str, int]]:
    """Direcciones (por elemento) que aparecen en el tráfico, con cuántas veces se vieron."""
    counts: dict[tuple, int] = {}
    for ob in observations:
        a = ob.addr
        if a.ftype.startswith("?"):
            continue
        keys = set()                    # cada elemento cuenta una vez por lectura/escritura
        for elem, word, _chunk in _slots(a, ob.data):
            if a.ftype in STRUCT_FILES:
                keys.add((a.ftype, a.file, elem, word if (a.sub or 0) else None))
            else:
                keys.add((a.ftype, a.file, elem, None))
        for key in keys:
            counts[key] = counts.get(key, 0) + 1
    out = []
    for (t, f, e, w), n in sorted(counts.items(), key=lambda kv: (kv[0][0], kv[0][1], kv[0][2], kv[0][3] or 0)):
        p = ParsedAddress(t, f, e, w)
        out.append((p.text(), n))
        if len(out) >= limit:
            break
    return out
