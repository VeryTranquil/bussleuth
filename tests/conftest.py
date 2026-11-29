"""Una única QApplication (offscreen) para toda la sesión de pruebas."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication  # noqa: E402

QApplication.setOrganizationName("ModbusDiagPytest")
QApplication.setApplicationName("ModbusDiagPytest")
_app = QApplication.instance() or QApplication([])
