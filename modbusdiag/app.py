"""Punto de entrada de la aplicación."""

from __future__ import annotations

import logging
import os
import sys
import traceback
from pathlib import Path
from .i18n import tr

os.environ.setdefault("PYQTGRAPH_QT_LIB", "PySide6")

from PySide6.QtCore import QStandardPaths  # noqa: E402
from PySide6.QtWidgets import QApplication, QMessageBox  # noqa: E402

from . import APP_NAME, __version__, branding  # noqa: E402


def _setup_logging() -> Path:
    base = Path(QStandardPaths.writableLocation(QStandardPaths.AppDataLocation) or Path.home())
    base.mkdir(parents=True, exist_ok=True)
    log = base / "bussleuth.log"
    logging.basicConfig(filename=log, level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s", encoding="utf-8")
    return log


def _migrate_legacy_data() -> None:
    """Primera ejecución tras el cambio de nombre: copia ajustes y perfiles de «Modbus Diag»."""
    import shutil
    from PySide6.QtCore import QSettings
    new = QSettings()
    if new.value("migration/legacy_done", False, bool):
        return
    try:
        old = QSettings(branding.LEGACY_APP_ID, branding.LEGACY_APP_ID)
        if not new.allKeys():
            for key in old.allKeys():
                new.setValue(key, old.value(key))
        new_dir = Path(QStandardPaths.writableLocation(QStandardPaths.AppDataLocation))
        old_dir = new_dir.parent.parent / branding.LEGACY_APP_ID / branding.LEGACY_APP_ID
        if old_dir.is_dir() and old_dir != new_dir:
            for item in old_dir.iterdir():
                target = new_dir / item.name
                if item.name.endswith(".log") or target.exists():
                    continue
                new_dir.mkdir(parents=True, exist_ok=True)
                (shutil.copytree if item.is_dir() else shutil.copy2)(item, target)
    except Exception:       # la migración nunca debe impedir que la app arranque
        pass
    new.setValue("migration/legacy_done", True)


def _install_qt_translations(app: QApplication) -> None:
    """Botones estándar de Qt en el idioma de la app («Sí», «No», «Cerrar»…)."""
    from PySide6.QtCore import QLibraryInfo, QLocale, QTranslator
    from .i18n import language
    if language() != "es":
        return
    path = QLibraryInfo.path(QLibraryInfo.TranslationsPath)
    app._translators = []
    for name in ("qtbase", "qt"):
        link = QTranslator(app)
        if link.load(QLocale(QLocale.Spanish), name, "_", path):
            app.installTranslator(link)
            app._translators.append(link)


def main() -> int:
    if sys.platform == "win32":
        try:  # icono propio en la barra de tareas
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(f"{branding.APP_ID}.{__version__}")
        except Exception:
            pass
    QApplication.setOrganizationName(branding.APP_ID)
    QApplication.setApplicationName(branding.APP_ID)
    app = QApplication(sys.argv)
    _migrate_legacy_data()
    log_path = _setup_logging()
    from PySide6.QtCore import QSettings
    from .i18n import set_language
    set_language(QSettings().value("ui/language", "es", str))
    logging.info("Inicio %s %s", APP_NAME, __version__)

    from .ui.icons import app_icon
    from .ui.main_window import MainWindow
    from .ui.theme import apply_theme

    apply_theme(app, QSettings().value("ui/theme", "dark", str))
    _install_qt_translations(app)
    app.setWindowIcon(app_icon())

    def excepthook(etype, value, tb):
        text = "".join(traceback.format_exception(etype, value, tb))
        logging.error("Excepción no controlada:\n%s", text)
        QMessageBox.critical(None, tr("Error inesperado"),
                             tr("{value}\n\nLa aplicación sigue en marcha. Detalles en:\n{log_path}").format(value=value, log_path=log_path))

    sys.excepthook = excepthook
    win = MainWindow()
    win.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
