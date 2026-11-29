"""Perfiles de dispositivo: lista de registros + forma de leer cada equipo/marca.

Cada perfil se guarda como un JSON en la carpeta de perfiles del usuario. Las plantillas
incluidas son solo un punto de partida: el mapa de registros real está en el manual del
fabricante de cada equipo.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field, replace
from pathlib import Path

from .registers import FILE_FORMAT_VERSION, RegisterDef, parse_register_list, write_json_atomic
from ..i18n import tr

TEMPLATES_DIR = Path(__file__).resolve().parent.parent / "templates"
DEFAULT_BASES = {1: 0, 2: 10000, 3: 40000, 4: 30000}
ADDRESS_MODES = {
    "literal": tr("Tal cual (la dirección del perfil va en la trama)"),
    "offset": tr("Desplazamiento (se resta la base: 30000 → 0)"),
}


@dataclass
class DeviceProfile:
    name: str
    registers: list[RegisterDef] = field(default_factory=list)
    manufacturer: str = ""
    notes: str = ""
    max_block: int = 1          # registros por consulta al agrupar; 1 = cada registro por separado
    max_gap: int = 0            # hueco máximo (en registros) que se lee de más para unir bloques
    probe_function: int = 3     # consulta que usa el escáner para detectar el equipo
    probe_address: int = 0
    probe_count: int = 1
    address_mode: str = "literal"           # literal | offset
    offset_bases: dict[int, int] = field(default_factory=lambda: dict(DEFAULT_BASES))
    # Conexión sugerida (None = no cambiar lo que haya en el panel)
    default_baudrate: int | None = None
    default_parity: str | None = None
    default_stopbits: int | None = None
    default_unit: int | None = None

    def __post_init__(self):
        self.name = self.name.strip() or tr("Sin nombre")
        self.max_block = max(1, min(125, int(self.max_block)))
        self.max_gap = max(0, min(100, int(self.max_gap)))
        if self.address_mode not in ADDRESS_MODES:
            raise ValueError(tr("Modo de direccionamiento desconocido: {address_mode}").format(address_mode=self.address_mode))
        bases = dict(DEFAULT_BASES)
        bases.update({int(k): int(v) for k, v in (self.offset_bases or {}).items()})
        self.offset_bases = bases

    # -- direccionamiento ------------------------------------------------------------------
    def wire_address(self, function: int, address: int) -> int:
        """Dirección que viaja en la trama para una dirección del perfil."""
        if self.address_mode == "literal":
            return address
        wire = address - self.offset_bases.get(function, 0)
        if not 0 <= wire <= 0xFFFF:
            raise ValueError(tr("La dirección {address} es menor que la base {get} de la función {function:02d}").format(address=address, get=self.offset_bases.get(function, 0), function=function))
        return wire

    def resolve(self, reg: RegisterDef) -> RegisterDef:
        """Copia del registro con la dirección real de la trama (misma clave)."""
        wire = self.wire_address(reg.function, reg.address)
        return reg if wire == reg.address else replace(reg, address=wire)

    def resolved_registers(self) -> tuple[list[RegisterDef], list[tuple[RegisterDef, str]]]:
        ok, bad = [], []
        for r in self.registers:
            try:
                ok.append(self.resolve(r))
            except ValueError as e:
                bad.append((r, str(e)))
        return ok, bad

    def has_connection_defaults(self) -> bool:
        return any(v is not None for v in (self.default_baudrate, self.default_parity,
                                            self.default_stopbits, self.default_unit))

    def connection_text(self) -> str:
        parts = []
        if self.default_baudrate:
            parts.append(f"{self.default_baudrate} 8{self.default_parity or '?'}{self.default_stopbits or '?'}")
        if self.default_unit:
            parts.append(tr("Slave ID {default_unit}").format(default_unit=self.default_unit))
        return ", ".join(parts)

    def to_dict(self) -> dict:
        return {
            "format": "modbusdiag-profile", "version": FILE_FORMAT_VERSION,
            "name": self.name, "manufacturer": self.manufacturer, "notes": self.notes,
            "read": {"max_block": self.max_block, "max_gap": self.max_gap},
            "probe": {"function": self.probe_function, "address": self.probe_address,
                      "count": self.probe_count},
            "addressing": {"mode": self.address_mode,
                           "bases": {str(k): v for k, v in sorted(self.offset_bases.items())}},
            "connection": {k: v for k, v in (("baudrate", self.default_baudrate),
                                             ("parity", self.default_parity),
                                             ("stopbits", self.default_stopbits),
                                             ("unit", self.default_unit)) if v is not None},
            "registers": [r.to_dict() for r in self.registers],
        }

    @classmethod
    def from_dict(cls, d: dict, fallback_name: str = "Importado") -> "DeviceProfile":
        if isinstance(d, list) or d.get("format") == "modbusdiag-registers" or "name" not in d:
            items = d if isinstance(d, list) else d.get("registers", [])
            return cls(fallback_name, parse_register_list(items))   # lista de registros suelta
        read = d.get("read", {})
        probe = d.get("probe", {})
        addressing = d.get("addressing", {})
        conn = d.get("connection", {})

        def opt_int(v):
            return None if v in (None, "") else int(v)
        return cls(
            name=str(d["name"]), registers=parse_register_list(d.get("registers", [])),
            manufacturer=str(d.get("manufacturer", "")), notes=str(d.get("notes", "")),
            max_block=int(read.get("max_block", 1)), max_gap=int(read.get("max_gap", 0)),
            probe_function=int(probe.get("function", 3)), probe_address=int(probe.get("address", 0)),
            probe_count=int(probe.get("count", 1)),
            address_mode=str(addressing.get("mode", "literal")),
            offset_bases={int(k): int(v) for k, v in (addressing.get("bases") or {}).items()},
            default_baudrate=opt_int(conn.get("baudrate")),
            default_parity=conn.get("parity") or None,
            default_stopbits=opt_int(conn.get("stopbits")),
            default_unit=opt_int(conn.get("unit")),
        )

    def copy(self, name: str | None = None) -> "DeviceProfile":
        p = DeviceProfile.from_dict(self.to_dict())
        if name:
            p.name = name
        return p


# -- plantillas (archivos JSON en modbusdiag/templates) -------------------------------------
def _template_files() -> dict[str, tuple[Path, dict]]:
    out = {}
    for f in sorted(TEMPLATES_DIR.glob("*.json")):
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        out[data.get("template_id", f.stem)] = (f, data)
    return out


def load_template(template_id: str) -> DeviceProfile:
    path, data = _template_files()[template_id]
    return DeviceProfile.from_dict(_translate_template(data), fallback_name=path.stem)


def _translate_template(data: dict) -> dict:
    """Plantilla en el idioma de la interfaz (los perfiles ya guardados no se tocan)."""
    import copy
    d = copy.deepcopy(data)
    for k in ("name", "notes"):
        if isinstance(d.get(k), str):
            d[k] = tr(d[k])
    for r in d.get("registers", []):
        for k in ("name", "description"):
            if isinstance(r.get(k), str):
                r[k] = tr(r[k])
        bn = r.get("bit_names")
        if isinstance(bn, dict):
            r["bit_names"] = {b: tr(v) for b, v in bn.items()}
        elif isinstance(bn, list):
            r["bit_names"] = [tr(v) for v in bn]
    return d


def template_generic() -> DeviceProfile:
    return load_template("generic")


def template_comap() -> DeviceProfile:
    return load_template("comap")


def template_sdm630() -> DeviceProfile:
    return load_template("sdm630")


def template_hg702() -> DeviceProfile:
    return load_template("hg702")


TEMPLATES = {
    "Genérico (vacío)": template_generic,
    "ComAp InteliLite NT (MRS 16)": template_comap,
    "HYDROGUARD HG-702 (analizador de agua)": template_hg702,
    "Eastron SDM630 (medidor de energía)": template_sdm630,
}


# -- almacenamiento ------------------------------------------------------------------------
def _safe_filename(name: str) -> str:
    s = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip(" .")
    return (s or "perfil")[:80]


def load_profile_file(path: str | Path) -> DeviceProfile:
    path = Path(path)
    data = json.loads(path.read_text(encoding="utf-8"))
    return DeviceProfile.from_dict(data, fallback_name=path.stem)


def save_profile_file(path: str | Path, profile: DeviceProfile) -> None:
    write_json_atomic(path, profile.to_dict())


class ProfileStore:
    def __init__(self, directory: str | Path):
        self.dir = Path(directory)
        self.dir.mkdir(parents=True, exist_ok=True)

    def _files(self) -> dict[str, Path]:
        out: dict[str, Path] = {}
        for f in sorted(self.dir.glob("*.json")):
            try:
                data = json.loads(f.read_text(encoding="utf-8"))
                name = str(data.get("name") or f.stem) if isinstance(data, dict) else f.stem
            except (OSError, ValueError):
                continue
            out.setdefault(name, f)
        return out

    def names(self) -> list[str]:
        return sorted(self._files(), key=str.casefold)

    def exists(self, name: str) -> bool:
        return name in self._files()

    def load(self, name: str) -> DeviceProfile:
        path = self._files().get(name)
        if path is None:
            raise KeyError(name)
        p = load_profile_file(path)
        p.name = name
        return p

    def save(self, profile: DeviceProfile) -> Path:
        path = self._files().get(profile.name) or self._unique_path(profile.name)
        save_profile_file(path, profile)
        return path

    def _unique_path(self, name: str) -> Path:
        base = _safe_filename(name)
        path = self.dir / f"{base}.json"
        i = 2
        while path.exists():
            path = self.dir / f"{base} ({i}).json"
            i += 1
        return path

    def delete(self, name: str) -> None:
        path = self._files().get(name)
        if path:
            path.unlink()

    def rename(self, old: str, profile: DeviceProfile) -> None:
        """Guarda `profile` (con nombre nuevo) y borra el archivo del nombre antiguo."""
        if old != profile.name and self.exists(profile.name):
            raise ValueError(tr("Ya existe un perfil llamado «{name}»").format(name=profile.name))
        old_path = self._files().get(old)
        new_path = self._unique_path(profile.name) if old != profile.name else old_path
        save_profile_file(new_path, profile)
        if old_path and old_path != new_path:
            old_path.unlink()

    def unique_name(self, base: str) -> str:
        names = set(self.names())
        if base not in names:
            return base
        i = 2
        while f"{base} ({i})" in names:
            i += 1
        return f"{base} ({i})"

    def ensure_seeded(self, legacy_registers: Path | None = None) -> None:
        """Crea los perfiles de las plantillas marcadas como iniciales que aún no existan.

        Cada plantilla se crea una sola vez: si el usuario la borra, no vuelve a aparecer.
        En el primer arranque migra la lista de registros de la v1 al perfil del ComAp.
        """
        record = self.dir / "seeded.txt"
        try:
            seeded = set(record.read_text(encoding="utf-8").split())
        except OSError:
            seeded = set()
        first_run = not self.names()
        if not first_run and not seeded:
            seeded = {"generic", "comap"}      # perfiles creados por la v2
        names = set(self.names())
        for tid, (path, data) in _template_files().items():
            if not data.get("seed") or tid in seeded:
                continue
            p = DeviceProfile.from_dict(data, fallback_name=path.stem)
            if tid == "comap" and legacy_registers and legacy_registers.exists():
                try:
                    p.registers = load_profile_file(legacy_registers).registers
                except (OSError, ValueError, KeyError):
                    pass
            if p.name not in names:
                self.save(p)
            seeded.add(tid)
        record.write_text("\n".join(sorted(seeded)) + "\n", encoding="utf-8")
