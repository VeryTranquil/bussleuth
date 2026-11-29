"""Genera el recurso de versión de Windows del .exe (Propiedades → Detalles) a partir de modbusdiag."""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def read_meta() -> dict:
    init = (ROOT / "modbusdiag" / "__init__.py").read_text(encoding="utf-8")
    brand = (ROOT / "modbusdiag" / "branding.py").read_text(encoding="utf-8")
    get = lambda src, k: re.search(rf'^{k}\s*=\s*"([^"]*)"', src, re.M).group(1)   # noqa: E731
    return {"version": get(init, "__version__"), "name": get(brand, "APP_NAME"),
            "author": get(brand, "AUTHOR"), "license": get(brand, "LICENSE")}


def write(path: Path) -> Path:
    m = read_meta()
    nums = [int(x) for x in re.findall(r"\d+", m["version"])][:3] + [0]
    nums = (nums + [0, 0, 0, 0])[:4]
    tup = ", ".join(map(str, nums))
    company = m["author"] or m["name"]
    text = f"""VSVersionInfo(
  ffi=FixedFileInfo(filevers=({tup}), prodvers=({tup}), mask=0x3f, flags=0x0, OS=0x40004,
                    fileType=0x1, subtype=0x0, date=(0, 0)),
  kids=[
    StringFileInfo([StringTable('040904B0', [
      StringStruct('CompanyName', {company!r}),
      StringStruct('FileDescription', {m['name'] + ' - Modbus RTU/TCP and DF1 diagnostics'!r}),
      StringStruct('FileVersion', {m['version']!r}),
      StringStruct('InternalName', 'BusSleuth'),
      StringStruct('LegalCopyright', {('(c) ' + company + ' - ' + m['license'] + ' license')!r}),
      StringStruct('OriginalFilename', 'BusSleuth.exe'),
      StringStruct('ProductName', {m['name']!r}),
      StringStruct('ProductVersion', {m['version']!r})])]),
    VarFileInfo([VarStruct('Translation', [1033, 1200])])
  ]
)
"""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


if __name__ == "__main__":
    print(write(ROOT / "build" / "version_info.txt"))
    print(read_meta())
