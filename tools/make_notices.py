"""Genera THIRD_PARTY_NOTICES.txt con las licencias de los componentes que van dentro del .exe.

Ejecutar después de instalar requirements.txt (lee los textos de los paquetes instalados).
"""

from __future__ import annotations

import importlib.metadata as md
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

PYSERIAL_LICENSE = """Copyright (c) 2001-2020 Chris Liechti <cliechti@gmx.net>
All Rights Reserved.

Redistribution and use in source and binary forms, with or without
modification, are permitted provided that the following conditions are
met:

  * Redistributions of source code must retain the above copyright
    notice, this list of conditions and the following disclaimer.

  * Redistributions in binary form must reproduce the above
    copyright notice, this list of conditions and the following
    disclaimer in the documentation and/or other materials provided
    with the distribution.

  * Neither the name of the copyright holder nor the names of its
    contributors may be used to endorse or promote products derived
    from this software without specific prior written permission.

THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS
"AS IS" AND ANY EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT
LIMITED TO, THE IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS FOR
A PARTICULAR PURPOSE ARE DISCLAIMED. IN NO EVENT SHALL THE COPYRIGHT
HOLDER OR CONTRIBUTORS BE LIABLE FOR ANY DIRECT, INDIRECT, INCIDENTAL,
SPECIAL, EXEMPLARY, OR CONSEQUENTIAL DAMAGES (INCLUDING, BUT NOT
LIMITED TO, PROCUREMENT OF SUBSTITUTE GOODS OR SERVICES; LOSS OF USE,
DATA, OR PROFITS; OR BUSINESS INTERRUPTION) HOWEVER CAUSED AND ON ANY
THEORY OF LIABILITY, WHETHER IN CONTRACT, STRICT LIABILITY, OR TORT
(INCLUDING NEGLIGENCE OR OTHERWISE) ARISING IN ANY WAY OUT OF THE USE
OF THIS SOFTWARE, EVEN IF ADVISED OF THE POSSIBILITY OF SUCH DAMAGE.
"""

QT_NOTE = """Qt for Python (PySide6, Shiboken6) and the Qt 6 libraries are (c) The Qt Company Ltd.
and other contributors, used under the GNU Lesser General Public License v3.0 (LGPL-3.0).
Source code: https://code.qt.io/  ·  https://download.qt.io/official_releases/QtForPython/
The Qt libraries are bundled unmodified. Under the LGPL you may replace them with your own
compatible build: run the application from source (see README) with your own PySide6.
The full text of the LGPL-3.0 (and the GPL-3.0 it refers to) follows.
"""

PYINSTALLER_NOTE = """The executable was built with PyInstaller (https://pyinstaller.org). Its bootloader is
GPL-2.0-or-later with a special exception that allows distributing the resulting executable
under any license.
"""


def dist_file(dist: str, *names: str) -> str:
    try:
        files = md.distribution(dist).files or []
    except md.PackageNotFoundError:
        return ""
    for f in files:
        if f.name in names and "licenses" in str(f).lower() or f.name in names and f.parent.name.endswith(".dist-info"):
            return Path(f.locate()).read_text(encoding="utf-8", errors="replace")
    return ""


def version(dist: str) -> str:
    try:
        return md.version(dist)
    except md.PackageNotFoundError:
        return "?"


def section(title: str, body: str) -> str:
    return f"\n{'=' * 78}\n{title}\n{'=' * 78}\n\n{body.strip()}\n"


def main() -> None:
    parts = ["Third-party software notices for BusSleuth\n"
             "This application bundles the following open-source components.\n"]
    parts.append(section(f"PySide6 {version('PySide6_Essentials')} / Qt 6 — LGPL-3.0", QT_NOTE))
    lgpl = Path("/usr/share/common-licenses/LGPL-3")
    gpl = Path("/usr/share/common-licenses/GPL-3")
    if lgpl.exists():
        parts.append(section("GNU LESSER GENERAL PUBLIC LICENSE v3", lgpl.read_text()))
    if gpl.exists():
        parts.append(section("GNU GENERAL PUBLIC LICENSE v3", gpl.read_text()))
    parts.append(section(f"pyqtgraph {version('pyqtgraph')} — MIT", dist_file("pyqtgraph", "LICENSE.txt")))
    parts.append(section(f"NumPy {version('numpy')} — BSD-3-Clause (and bundled components)",
                         dist_file("numpy", "LICENSE.txt")))
    parts.append(section(f"pySerial {version('pyserial')} — BSD-3-Clause", PYSERIAL_LICENSE))
    parts.append(section("Python — PSF License Agreement",
                         "Python is (c) Python Software Foundation, used under the PSF License Agreement.\n"
                         "https://docs.python.org/3/license.html"))
    parts.append(section("PyInstaller — GPL-2.0-or-later with bootloader exception", PYINSTALLER_NOTE))
    out = ROOT / "THIRD_PARTY_NOTICES.txt"
    out.write_text("".join(parts), encoding="utf-8")
    print(out, out.stat().st_size, "bytes")


if __name__ == "__main__":
    main()
