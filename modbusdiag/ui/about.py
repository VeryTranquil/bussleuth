"""«Acerca de», información de diagnóstico y utilidades del menú de ayuda."""

from __future__ import annotations

import platform
import sys
from pathlib import Path

from PySide6.QtCore import QStandardPaths, Qt, QUrl
from PySide6.QtGui import QDesktopServices, QGuiApplication
from PySide6.QtWidgets import (QDialog, QDialogButtonBox, QHBoxLayout, QLabel, QTabWidget, QTextBrowser,
                               QVBoxLayout, QWidget)

from .. import __version__, branding
from ..i18n import language, tr
from . import theme as T
from .icons import app_icon
from .widgets import button, label

THIRD_PARTY = [
    ("Qt for Python (PySide6)", "LGPL-3.0", "https://www.qt.io/qt-for-python"),
    ("Qt 6", "LGPL-3.0", "https://www.qt.io/licensing/open-source-lgpl-obligations"),
    ("pyqtgraph", "MIT", "https://www.pyqtgraph.org"),
    ("NumPy", "BSD-3-Clause", "https://numpy.org"),
    ("pySerial", "BSD-3-Clause", "https://github.com/pyserial/pyserial"),
    ("Python", "PSF License", "https://www.python.org"),
    ("PyInstaller (bootloader)", "GPL-2.0 with bootloader exception", "https://pyinstaller.org"),
]


def log_dir() -> Path:
    return Path(QStandardPaths.writableLocation(QStandardPaths.AppDataLocation) or Path.home())


def open_logs_folder() -> None:
    d = log_dir()
    d.mkdir(parents=True, exist_ok=True)
    QDesktopServices.openUrl(QUrl.fromLocalFile(str(d)))


def open_url(url: str) -> None:
    if url:
        QDesktopServices.openUrl(QUrl(url))


def diagnostic_info() -> str:
    """Texto para pegar en un reporte de fallo (sin datos personales)."""
    try:
        from PySide6 import __version__ as pyside
    except Exception:
        pyside = "?"
    try:
        import serial
        pyserial = serial.__version__
    except Exception:
        pyserial = "?"
    try:
        import pyqtgraph
        pg = pyqtgraph.__version__
    except Exception:
        pg = "?"
    frozen = "exe" if getattr(sys, "frozen", False) else "python"
    return "\n".join([
        f"{branding.APP_NAME} {__version__} ({frozen})",
        f"OS: {platform.platform()}",
        f"Python: {platform.python_version()} · PySide6 {pyside} · pyserial {pyserial} · pyqtgraph {pg}",
        f"UI: {language()} · theme {T.current}",
    ])


def copy_diagnostic_info() -> str:
    text = diagnostic_info()
    QGuiApplication.clipboard().setText(text)
    return text


class AboutDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle(tr("Acerca de {app}").format(app=branding.APP_NAME))
        self.setMinimumSize(620, 520)
        lay = QVBoxLayout(self)
        lay.setSpacing(12)

        head = QHBoxLayout()
        icon = QLabel()
        icon.setPixmap(app_icon().pixmap(64, 64))
        head.addWidget(icon, 0, Qt.AlignTop)
        info = QVBoxLayout(); info.setSpacing(2)
        info.addWidget(label(branding.APP_NAME, "H1"))
        info.addWidget(label(tr("Versión {version}").format(version=__version__), "Muted"))
        info.addWidget(label(tr("Diagnóstico de Modbus RTU y TCP y análisis pasivo de DF1 para técnicos de "
                                "campo."), wrap=True))
        head.addLayout(info, 1)
        lay.addLayout(head)

        tabs = QTabWidget()
        tabs.addTab(self._browser(self._about_html()), tr("Información"))
        tabs.addTab(self._browser(self._licenses_html()), tr("Licencias"))
        lay.addWidget(tabs, 1)

        row = QHBoxLayout()
        if branding.SUPPORT_URL:
            sup = button(tr("♥  Apoyar el proyecto"), "primary",
                         tooltip=tr("Si la app te ahorra tiempo, puedes invitar a un café. Es totalmente voluntario."))
            sup.clicked.connect(lambda: open_url(branding.SUPPORT_URL))
            row.addWidget(sup)
        if branding.REPO_URL:
            src = button(tr("Código fuente"))
            src.clicked.connect(lambda: open_url(branding.REPO_URL))
            row.addWidget(src)
        copy = button(tr("Copiar información de diagnóstico"))
        copy.clicked.connect(lambda: (copy_diagnostic_info(), copy.setText(tr("✔ Copiado"))))
        row.addWidget(copy)
        row.addStretch(1)
        bb = QDialogButtonBox(QDialogButtonBox.Close)
        bb.rejected.connect(self.reject)
        row.addWidget(bb)
        lay.addLayout(row)

    @staticmethod
    def _browser(html: str) -> QWidget:
        b = QTextBrowser()
        b.setOpenExternalLinks(True)
        b.setHtml(html)
        return b

    @staticmethod
    def _about_html() -> str:
        author = branding.AUTHOR or branding.APP_NAME
        parts = [
            f"<p>© {author}. " + tr("Software libre bajo licencia {license}.").format(license=branding.LICENSE) + "</p>",
            "<p>" + tr("La aplicación no envía datos a ningún sitio: sin telemetría, sin cuentas y sin conexión "
                       "a internet. Los ajustes y perfiles se guardan solo en este equipo.") + "</p>",
            "<p><b>" + tr("Aviso") + ":</b> " + tr(
                "Herramienta de diagnóstico que se ofrece «tal cual», sin garantía de ningún tipo. Las escrituras "
                "pueden cambiar la configuración de equipos reales o actuar sobre procesos: úsalas bajo tu "
                "responsabilidad. El analizador DF1 está en fase Beta.") + "</p>",
            "<p>" + tr("Modbus es una marca de Schneider Electric / Modbus Organization. ComAp, InteliLite, "
                       "Allen-Bradley, SLC, MicroLogix, RSLinx, Eastron, Lantronix y HYDROGUARD son marcas de sus "
                       "respectivos dueños. Esta aplicación no está afiliada a ninguno de ellos.") + "</p>",
        ]
        if branding.AI_CREDIT:
            parts.append("<p>" + tr("Desarrollado con ayuda de IA (Claude, de Anthropic).") + "</p>")
        if branding.REPO_URL:
            parts.append(f'<p><a href="{branding.issues_url()}">' + tr("Informar de un problema") + "</a></p>")
        return "".join(parts)

    @staticmethod
    def _licenses_html() -> str:
        rows = "".join(f'<tr><td><a href="{url}">{name}</a></td><td>&nbsp;&nbsp;{lic}</td></tr>'
                       for name, lic, url in THIRD_PARTY)
        return ("<p>" + tr("Esta aplicación incluye los siguientes componentes de código abierto:") + "</p>"
                f"<table cellspacing='4'>{rows}</table>"
                "<p>" + tr("Qt y PySide6 se distribuyen bajo LGPL-3.0: puedes sustituir esas bibliotecas por otra "
                           "versión compatible. El texto completo de las licencias está en el archivo "
                           "THIRD_PARTY_NOTICES.txt que acompaña a la aplicación.") + "</p>")
