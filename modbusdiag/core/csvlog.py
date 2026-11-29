"""Exportación y grabación continua en CSV.

Para que Excel abra el archivo directamente, el separador decimal sigue la configuración
regional: con coma decimal (es-ES) se usa ';' como separador de campos; con punto, ','.
"""

from __future__ import annotations

import csv
from datetime import datetime
from pathlib import Path

from .registers import RegisterDef
from ..i18n import tr


def csv_format(decimal: str) -> tuple[str, str]:
    """(separador de campos, separador decimal) según el separador decimal regional."""
    return (";", ",") if decimal == "," else (",", ".")


def _num(reg: RegisterDef, value, decimal: str) -> str:
    text = reg.format_value(value)
    return text.replace(".", decimal) if decimal != "." and not reg.is_bits else text


class CsvRecorder:
    """Graba una fila por ciclo de sondeo."""

    def __init__(self, path: str | Path, registers: list[RegisterDef], decimal: str = "."):
        delimiter, self.decimal = csv_format(decimal)
        self.path = Path(path)
        self.registers = list(registers)
        self._f = self.path.open("w", newline="", encoding="utf-8-sig")
        self._w = csv.writer(self._f, delimiter=delimiter)
        self._w.writerow([tr("Fecha y hora")] + [
            f"{r.name} [{r.unit}]" if r.unit else r.name for r in self.registers])
        self.rows = 0

    def write_cycle(self, timestamp: float, values: dict[str, float | int | None]) -> None:
        row = [datetime.fromtimestamp(timestamp).isoformat(sep=" ", timespec="milliseconds")]
        for r in self.registers:
            v = values.get(r.key)
            row.append("" if v is None else _num(r, v, self.decimal))
        self._w.writerow(row)
        self.rows += 1
        if self.rows % 10 == 0:
            self._f.flush()

    def close(self) -> None:
        try:
            self._f.close()
        except Exception:
            pass


def export_history_csv(path: str | Path, registers: list[RegisterDef], history, decimal: str = ".") -> int:
    """Exporta el historial en formato largo: fecha, registro, dirección, valor, unidad."""
    delimiter, decimal = csv_format(decimal)
    n = 0
    with Path(path).open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f, delimiter=delimiter)
        w.writerow([tr("Fecha y hora"), tr("Registro"), tr("Dirección"), tr("Valor"), tr("Unidad")])
        rows = []
        for r in registers:
            ts, vs = history.series(r.key)
            rows.extend((t, r, v) for t, v in zip(ts, vs))
        rows.sort(key=lambda x: x[0])
        for t, r, v in rows:
            w.writerow([datetime.fromtimestamp(t).isoformat(sep=" ", timespec="milliseconds"),
                        r.name, r.address, _num(r, v, decimal), r.unit])
            n += 1
    return n


def export_rows_csv(path: str | Path, header: list[str], rows: list[list], decimal: str = ".") -> None:
    delimiter, _ = csv_format(decimal)
    with Path(path).open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f, delimiter=delimiter)
        w.writerow(header)
        w.writerows(rows)
