# -*- mode: python ; coding: utf-8 -*-
# Construir con:  pyinstaller BusSleuth.spec --noconfirm
# Resultado:      dist/BusSleuth/BusSleuth.exe  (carpeta "onedir", sin consola)
# Se usa carpeta y no un único .exe: el modo onefile se descomprime en %TEMP% en cada
# arranque y los antivirus lo interrumpen ("Failed to extract ... decompression").

import sys
sys.path.insert(0, SPECPATH)
from tools.version_info import write as write_version_info  # noqa: E402

block_cipher = None
VERSION_FILE = str(write_version_info(__import__("pathlib").Path(SPECPATH) / "build" / "version_info.txt"))

EXCLUDES = [
    "tkinter", "PyQt5", "PyQt6", "PySide2", "matplotlib", "IPython", "pytest",
    "pyqtgraph.opengl", "OpenGL", "pyqtgraph.examples", "pyqtgraph.jupyter",
    "PySide6.QtWebEngineCore", "PySide6.QtWebEngineWidgets", "PySide6.QtWebEngineQuick",
    "PySide6.Qt3DCore", "PySide6.Qt3DRender", "PySide6.QtQuick", "PySide6.QtQml",
    "PySide6.QtMultimedia", "PySide6.QtPdf", "PySide6.QtCharts", "PySide6.QtDataVisualization",
    "PySide6.QtBluetooth", "PySide6.QtNfc", "PySide6.QtPositioning", "PySide6.QtSensors",
    "PySide6.QtSql", "PySide6.QtTest", "PySide6.QtDesigner", "PySide6.QtHelp",
]

a = Analysis(
    ["run.py"],
    pathex=[],
    binaries=[],
    datas=[("assets/app.png", "assets"), ("modbusdiag/templates/*.json", "modbusdiag/templates"),
           ("modbusdiag/locales/*.json", "modbusdiag/locales"),
           ("LICENSE", "."), ("THIRD_PARTY_NOTICES.txt", ".")],
    hiddenimports=["serial.tools.list_ports_windows", "serial.tools.list_ports_posix"],
    hookspath=[],
    runtime_hooks=[],
    excludes=EXCLUDES,
    cipher=block_cipher,
    noarchive=False,
)
pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="BusSleuth",
    debug=False,
    strip=False,
    upx=False,          # UPX dispara falsos positivos de antivirus con frecuencia
    console=False,
    icon="assets/app.ico",
    version=VERSION_FILE,
)
coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=False,
    upx=False,
    name="BusSleuth",
)
