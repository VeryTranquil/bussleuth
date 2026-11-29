"""Ventana principal: conecta la interfaz con el hilo de comunicaciones."""

from __future__ import annotations

import time
from pathlib import Path

import sys

from PySide6.QtGui import QActionGroup
from PySide6.QtCore import QLocale, QSettings, QStandardPaths, Qt, QTimer
from PySide6.QtWidgets import (QApplication, QComboBox, QFileDialog, QHBoxLayout, QInputDialog, QLabel,
                               QMainWindow, QMenu, QMessageBox, QStackedWidget, QTabWidget, QToolButton,
                               QVBoxLayout, QWidget)

from .. import APP_NAME, __version__
from .. import worker as W
from ..core.csvlog import CsvRecorder, export_history_csv
from ..core.history import History
from ..core.profiles import (TEMPLATES, DeviceProfile, ProfileStore, load_profile_file,
                             save_profile_file)
from ..core.registers import RegisterDef
from . import theme as T
from .charts_view import ChartsView
from .connection_panel import ConnectionPanel
from .df1_view import Df1Workspace
from .diagnostics_view import DiagnosticsView
from .frames_view import FramesView
from .icons import render_icon
from .live_view import LiveView
from .profile_dialog import ProfileDialog
from .shortcuts import ShortcutsDialog, add_shortcut
from .registers_view import RegistersView
from .scanner_view import ScannerView
THEME_ORDER = ("dark", "tokyo", "sakura", "ember", "vslight", "light")

from .widgets import Banner, SegmentedControl, StatusLed, button, label
from ..i18n import LANGUAGES, language, tr
from .. import branding
from .about import AboutDialog, copy_diagnostic_info, open_logs_folder, open_url


def data_dir() -> Path:
    base = QStandardPaths.writableLocation(QStandardPaths.AppDataLocation) or str(Path.home() / ".bussleuth")
    return Path(base)


class MainWindow(QMainWindow):
    def __init__(self, worker_factory=W.ModbusWorker):
        super().__init__()
        self.setWindowTitle(tr("{app_name} — Modbus RTU").format(app_name=APP_NAME))
        self.resize(1360, 860)
        self.setMinimumSize(1080, 680)
        self.history = History()
        self.setWindowTitle(tr("{app_name} — Modbus RTU").format(app_name=APP_NAME))
        self.recorder: CsvRecorder | None = None
        self._state = W.DISCONNECTED
        self.store = ProfileStore(data_dir() / "profiles")
        self.store.ensure_seeded(data_dir() / "registers.json")   # migra la lista de la v1
        self.profile: DeviceProfile | None = None

        self.worker = worker_factory()
        self._build_ui()
        self._wire()
        self._open_initial_profile()
        self.worker.start()
        self.worker.update_settings(self.conn.settings())
        self._apply_link(self.conn.is_tcp)
        self._initial_mode()

        geo = QSettings().value("ui/geometry")
        if geo is not None:
            self.restoreGeometry(geo)
        self.tabs.setCurrentIndex(int(QSettings().value("ui/tab", 0)))

    # ------------------------------------------------------------------ construcción
    def _build_ui(self) -> None:
        central = QWidget()
        root = QVBoxLayout(central)
        root.setContentsMargins(14, 12, 14, 8)
        root.setSpacing(10)

        # cabecera: qué se va a hacer (modo) + tema y ayuda
        head = QHBoxLayout()
        logo = QLabel(); logo.setPixmap(render_icon(64).scaled(34, 34, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        head.addWidget(logo)
        brand = QVBoxLayout(); brand.setSpacing(0)
        word = QHBoxLayout(); word.setSpacing(0)
        if APP_NAME == "BusSleuth":          # logotipo de dos tonos: «Bus» + «Sleuth» en el color del tema
            word.addWidget(label("Bus", "Brand")); word.addWidget(label("Sleuth", "BrandAccent"))
        else:
            word.addWidget(label(APP_NAME, "Brand"))
        word.addStretch(1)
        brand.addLayout(word)
        brand.addWidget(label(tr("Diagnóstico industrial · v{version}").format(version=__version__), "BrandSub"))
        head.addLayout(brand)
        head.addSpacing(28)
        self.mode_sel = SegmentedControl([
            ("rtu", tr("Modbus RTU"), tr("Leer equipos Modbus por RS485 con un adaptador USB (Alt+1)")),
            ("tcp", tr("Modbus TCP"), tr("Leer equipos Modbus por Ethernet o a través de una pasarela (Alt+2)")),
            ("df1", tr("DF1 · Beta"), tr("Analizar el tráfico DF1 de PLC Allen-Bradley: capturas de Wireshark o escucha serie. Solo lectura pasiva. Función en fase Beta (Alt+3)")),
        ])
        head.addWidget(self.mode_sel)
        head.addStretch(1)
        if branding.SUPPORT_URL:
            self.support_btn = button(tr("♥  Apoyar"), tooltip=tr("Apoyar el proyecto con una propina voluntaria"))
            self.support_btn.setObjectName("SupportButton")
            self.support_btn.clicked.connect(lambda: open_url(branding.SUPPORT_URL))
            head.addWidget(self.support_btn)
        self.theme_btn = button("", tooltip=tr("Tema e idioma · Ctrl+T cambia de tema"))
        self.theme_btn.setMenu(self._build_appearance_menu())
        self.help_btn = button(tr("Ayuda"), tooltip=tr("Atajos de teclado, registros de la app y «Acerca de» (F1)"))
        self.help_btn.setMenu(self._build_help_menu())
        head.addWidget(self.theme_btn)
        head.addWidget(self.help_btn)
        root.addLayout(head)

        self.banner = Banner()
        root.addWidget(self.banner)

        self.stack = QStackedWidget()
        root.addWidget(self.stack, 1)

        # ---------- espacio Modbus: barra propia + panel de conexión + pestañas
        mb_page = QWidget()
        mb = QVBoxLayout(mb_page)
        mb.setContentsMargins(0, 0, 0, 0)
        mb.setSpacing(10)
        bar = QHBoxLayout()
        bar.addWidget(label(tr("Perfil"), "Muted"))
        self.profile_combo = QComboBox()
        self.profile_combo.setMinimumWidth(250)
        self.profile_combo.setToolTip(tr("Perfil de dispositivo: lista de registros y forma de leer de cada equipo"))
        bar.addWidget(self.profile_combo)
        self.profile_btn = QToolButton()
        self.profile_btn.setText(tr("Perfiles") + " ▾")
        self.profile_btn.setPopupMode(QToolButton.InstantPopup)
        self.profile_btn.setCursor(Qt.PointingHandCursor)
        menu = QMenu(self)
        tmpl = menu.addMenu(tr("Nuevo desde plantilla"))
        for name in TEMPLATES:
            tmpl.addAction(tr(name), lambda n=name: self._new_profile(n))
        menu.addAction(tr("Duplicar perfil actual"), self._duplicate_profile)
        menu.addAction(tr("Propiedades…"), self._edit_profile)
        menu.addSeparator()
        menu.addAction(tr("Importar…"), self._import_profile)
        menu.addAction(tr("Exportar…"), self._export_profile)
        menu.addSeparator()
        menu.addAction(tr("Eliminar perfil actual"), self._delete_profile)
        self.profile_btn.setMenu(menu)
        bar.addWidget(self.profile_btn)
        bar.addStretch(1)
        self.poll_btn = button(tr("⏸  Pausar sondeo"), tooltip=tr("Detiene/reanuda la lectura periódica (Ctrl+P)"))
        self.poll_btn.setCheckable(True)
        self.readall_btn = button(tr("⟳  Leer todo ahora"), tooltip=tr("Lectura inmediata de todos los registros (F5)"))
        self.rec_btn = button(tr("●  Grabar CSV"), tooltip=tr("Graba cada ciclo de sondeo en un archivo CSV"))
        self.rec_btn.setCheckable(True)
        self.export_btn = button(tr("Exportar historial CSV…"), tooltip="Ctrl+E")
        for b in (self.poll_btn, self.readall_btn, self.rec_btn, self.export_btn):
            bar.addWidget(b)
        mb.addLayout(bar)

        body = QHBoxLayout()
        body.setSpacing(14)
        self.conn = ConnectionPanel()
        body.addWidget(self.conn)
        self.tabs = QTabWidget()
        self.tabs.setDocumentMode(True)
        self.live = LiveView()
        self.regs = RegistersView(lambda: self.conn.unit.value())
        self.charts = ChartsView(self.history)
        self.frames = FramesView()
        self.diag = DiagnosticsView()
        self.scanner = ScannerView(self.conn.settings, lambda: self.conn.unit.value())
        self.tabs.addTab(self.live, tr("En vivo"))
        self.tabs.addTab(self.regs, tr("Registros"))
        self.tabs.addTab(self.charts, tr("Gráficas"))
        self.tabs.addTab(self.frames, tr("Tramas"))
        self.tabs.addTab(self.diag, tr("Diagnóstico"))
        self.tabs.addTab(self.scanner, tr("Escáner"))
        body.addWidget(self.tabs, 1)
        mb.addLayout(body, 1)
        self.stack.addWidget(mb_page)

        # ---------- espacio DF1: totalmente independiente de Modbus
        self.df1 = Df1Workspace()
        self.stack.addWidget(self.df1)
        self.setCentralWidget(central)

        # barra de estado
        sb = self.statusBar()
        self.sb_led = StatusLed(T.FAINT, 8)
        self.sb_state = QLabel(tr("Desconectado"))
        self.sb_counts = QLabel("")
        self.sb_lat = QLabel("")
        self.sb_rec = QLabel("")
        T.set_tone(self.sb_rec, "error")
        sb.addWidget(self.sb_led)
        sb.addWidget(self.sb_state, 1)
        sb.addPermanentWidget(self.sb_rec)
        sb.addPermanentWidget(self.sb_counts)
        sb.addPermanentWidget(self.sb_lat)
        self.sb_df1 = QLabel("")
        sb.addWidget(self.sb_df1, 1)
        self.sb_df1.hide()

    def _wire(self) -> None:
        w = self.worker
        w.state_changed.connect(self._on_state)
        w.frames.connect(self.frames.add_frames)
        w.value.connect(self._on_value)
        w.cycle_done.connect(self._on_cycle)
        w.manual_result.connect(self.regs.show_manual_result)
        w.write_result.connect(self._on_write_result)
        w.stats.connect(self._on_stats)
        w.scan_progress.connect(self.scanner.port_scan.on_progress)
        w.scan_hit.connect(self.scanner.port_scan.on_hit)
        w.scan_row.connect(self.scanner.port_scan.on_row)
        w.listen_state.connect(self.frames.set_listening)
        self.frames.listen_toggled.connect(self._listen_toggled)
        w.scan_note.connect(self.scanner.port_scan.on_note)
        w.scan_done.connect(self._on_scan_done)
        w.explore_row.connect(self.scanner.explorer.on_row)
        w.explore_progress.connect(self.scanner.explorer.on_progress)
        w.explore_done.connect(self.scanner.explorer.on_done)
        w.identify_result.connect(self.diag.show_identification)
        w.message.connect(self.banner.show_message)
        self.df1.message.connect(self.banner.show_message)
        self.df1.status.connect(self.sb_df1.setText)
        self.df1._update_status()
        self.mode_sel.changed.connect(self._request_mode)

        self.conn.connect_requested.connect(self._connect)
        self.conn.disconnect_requested.connect(w.disconnect_device)
        self.conn.settings_changed.connect(self._settings_changed)
        self.conn.writes_toggled.connect(self._writes_toggled)

        self.regs.registers_changed.connect(self._registers_changed)
        self.regs.read_now.connect(self._read_now)
        self.regs.manual_read.connect(w.manual_read)
        self.regs.write_requested.connect(w.write)
        self.regs.addressing_changed.connect(self._addressing_changed)
        self.live.edit_requested.connect(self.regs.edit_key)

        self.scanner.port_scan.start_requested.connect(self._start_scan)
        self.scanner.port_scan.cancel_requested.connect(w.cancel_scan)
        self.scanner.port_scan.apply_requested.connect(self._apply_hit)
        self.scanner.explorer.start_requested.connect(w.explore)
        self.scanner.explorer.cancel_requested.connect(w.cancel_scan)
        self.scanner.explorer.add_requested.connect(self._add_explored)
        self.diag.reset_requested.connect(w.reset_stats)
        self.diag.identify_requested.connect(lambda: w.identify(self.conn.unit.value()))
        self.profile_combo.activated.connect(lambda i: self._switch_profile(self.profile_combo.itemText(i)))
        self.charts.export_requested.connect(self._export_history)

        T.theme_signals.changed.connect(self._theme_changed)
        self._theme_changed(T.current)
        self._install_shortcuts()
        self.poll_btn.toggled.connect(self._toggle_poll)
        self.readall_btn.clicked.connect(self._read_all)
        self.rec_btn.toggled.connect(self._toggle_record)
        self.export_btn.clicked.connect(self._export_history)
        self.live.set_interval(self.conn.interval.value())
        self._update_actions()

    # ------------------------------------------------------------------ perfiles
    def _open_initial_profile(self) -> None:
        names = self.store.names()
        wanted = QSettings().value("profile/current", "", str)
        name = wanted if wanted in names else names[0]
        self._refresh_profile_combo(name)
        self._switch_profile(name, force=True)

    def _refresh_profile_combo(self, select: str) -> None:
        self.profile_combo.blockSignals(True)
        self.profile_combo.clear()
        self.profile_combo.addItems(self.store.names())
        self.profile_combo.setCurrentText(select)
        self.profile_combo.blockSignals(False)

    def _switch_profile(self, name: str, force: bool = False) -> None:
        if not force and self.profile and name == self.profile.name:
            return
        try:
            p = self.store.load(name)
        except Exception as e:
            self.banner.show_message("error", tr("No se pudo abrir el perfil «{name}»: {e}").format(name=name, e=e))
            if self.profile:
                self._refresh_profile_combo(self.profile.name)
            return
        if self.recorder:
            self.rec_btn.setChecked(False)   # las columnas del CSV dependen del perfil
        self.profile = p
        self.profile_combo.blockSignals(True)
        self.profile_combo.setCurrentText(p.name)
        self.profile_combo.blockSignals(False)
        QSettings().setValue("profile/current", p.name)
        self.profile_combo.setToolTip(p.notes or p.name)
        self.worker.set_read_options(p.max_block, p.max_gap)
        scan = self.scanner.port_scan
        scan.set_probe(p.probe_function, p.probe_address, p.probe_count, p.offset_bases,
                       "both" if p.address_mode == "offset" else "literal")
        scan.set_unit_range(p.default_unit)
        scan.set_line(p.default_baudrate, p.default_parity, p.default_stopbits)
        if p.has_connection_defaults() and self.conn.is_tcp:
            if p.default_unit and self._state in (W.DISCONNECTED, W.RECONNECTING):
                self.conn.unit.setValue(p.default_unit)
                self.banner.show_message("info", tr("Perfil «{name}»: Unit ID ajustado a {default_unit}.").format(name=p.name, default_unit=p.default_unit))
        elif p.has_connection_defaults():
            if self._state in (W.DISCONNECTED, W.RECONNECTING):
                self.conn.apply_defaults(p.default_baudrate, p.default_parity, p.default_stopbits,
                                         p.default_unit)
                self.banner.show_message("info", tr("Perfil «{name}»: conexión ajustada a {connection_text}.").format(name=p.name, connection_text=p.connection_text()))
            else:
                self.banner.show_message("info", tr("Perfil «{name}» sugiere {connection_text}. Desconecta para aplicarlo.").format(name=p.name, connection_text=p.connection_text()), 9000)
        self.regs.set_addressing(p.address_mode, p.wire_address)
        self.regs.set_registers(p.registers)       # emite registers_changed
        self._update_profile_info()

    def _update_profile_info(self) -> None:
        p = self.profile
        read = (tr("lectura agrupada hasta {max_block} reg.").format(max_block=p.max_block) if p.max_block > 1 else tr("lectura registro a registro"))
        mode = (tr("direcciones tal cual") if p.address_mode == "literal" else
                "desplazamiento (" + " / ".join(f"{b}" for f, b in sorted(p.offset_bases.items(), reverse=True)
                                                if b) + ")")
        conn = tr(" · por defecto {connection_text}").format(connection_text=p.connection_text()) if p.has_connection_defaults() else ""
        self.regs.set_profile_info(tr("Perfil «{name}» · {len} registros · {read} · {mode}{conn}").format(name=p.name, len=len(p.registers), read=read, mode=mode, conn=conn))

    def _save_profile(self) -> None:
        try:
            self.store.save(self.profile)
        except OSError as e:
            self.banner.show_message("error", tr("No se pudo guardar el perfil: {e}").format(e=e))

    def _registers_changed(self, regs: list[RegisterDef]) -> None:
        if self.profile is None:
            return
        self.profile.registers = list(regs)
        self._send_registers()
        self._save_profile()
        self._update_profile_info()

    def _send_registers(self) -> None:
        """El worker recibe las direcciones ya traducidas a trama según el direccionamiento."""
        p = self.profile
        resolved, bad = p.resolved_registers()
        self.worker.set_registers(resolved)
        self.live.set_registers(p.registers, p.wire_address)
        self.charts.set_registers(p.registers)
        if bad:
            names = ", ".join(r.name for r, _ in bad[:4]) + ("…" if len(bad) > 4 else "")
            self.banner.show_message("warn", tr("{len} registro(s) no caben en el direccionamiento por desplazamiento y no se leerán: {names}").format(len=len(bad), names=names), 9000)

    def _addressing_changed(self, mode: str) -> None:
        p = self.profile
        if p.address_mode == mode:
            return
        p.address_mode = mode
        self._save_profile()
        self.regs.set_addressing(mode, p.wire_address)
        self._send_registers()
        self._update_profile_info()
        self.banner.show_message("info", tr("Direccionamiento: ") + (tr("tal cual (30000 → 30000)") if mode == "literal"
                                                                 else tr("desplazamiento (30000 → 0)")))

    def _listen_toggled(self, on: bool, gap_ms) -> None:
        if on:
            if self.conn.is_tcp or not self.conn.port.currentText().strip():
                self.frames.set_listening(False)
                self.banner.show_message("warn", tr("Selecciona un puerto en el panel lateral."))
                return
            self.worker.start_listening(self.conn.settings().serial, gap_ms)
        else:
            self.worker.stop_listening()

    def _add_profile(self, p: DeviceProfile) -> None:
        p.name = self.store.unique_name(p.name)
        self.store.save(p)
        self._refresh_profile_combo(p.name)
        self._switch_profile(p.name)
        self.banner.show_message("ok", tr("Perfil «{name}» creado.").format(name=p.name))

    def _new_profile(self, template: str) -> None:
        self._add_profile(TEMPLATES[template]())

    def _duplicate_profile(self) -> None:
        self._add_profile(self.profile.copy(tr("{name} (copia)").format(name=self.profile.name)))

    def _edit_profile(self) -> None:
        d = ProfileDialog(self.profile, self)
        if not d.exec() or not d.result_profile:
            return
        new = d.result_profile
        new.registers = self.regs.registers()
        try:
            self.store.rename(self.profile.name, new)
        except (ValueError, OSError) as e:
            QMessageBox.warning(self, tr("No se pudo guardar"), str(e))
            return
        self._refresh_profile_combo(new.name)
        self._switch_profile(new.name, force=True)

    def _import_profile(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, tr("Importar perfil o lista de registros"), "",
                                              tr("JSON (*.json)"))
        if not path:
            return
        try:
            p = load_profile_file(path)
        except Exception as e:
            QMessageBox.critical(self, tr("No se pudo importar"), f"{path}\n\n{e}")
            return
        self._add_profile(p)

    def _export_profile(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, tr("Exportar perfil"), f"{self.profile.name}.json",
                                              tr("JSON (*.json)"))
        if not path:
            return
        try:
            save_profile_file(path, self.profile)
        except OSError as e:
            QMessageBox.critical(self, tr("No se pudo exportar"), str(e))
            return
        self.banner.show_message("ok", tr("Perfil exportado a {path}").format(path=path))

    def _delete_profile(self) -> None:
        names = self.store.names()
        if len(names) <= 1:
            QMessageBox.information(self, tr("Eliminar perfil"), tr("No se puede eliminar el único perfil."))
            return
        name = self.profile.name
        if QMessageBox.question(self, tr("Eliminar perfil"),
                                tr("¿Eliminar el perfil «{name}» y su lista de registros?").format(name=name)) != QMessageBox.Yes:
            return
        self.store.delete(name)
        first = self.store.names()[0]
        self._refresh_profile_combo(first)
        self._switch_profile(first, force=True)

    def _add_explored(self, regs: list[RegisterDef]) -> None:
        self.regs.add_registers(regs)

    # ------------------------------------------------------------------ conexión
    def _connect(self, settings: W.ConnSettings) -> None:
        self.worker.set_registers(self.profile.resolved_registers()[0])
        self.worker.connect_device(settings)

    def _settings_changed(self, settings: W.ConnSettings) -> None:
        self.worker.update_settings(settings)
        self.live.set_interval(settings.poll_interval_ms)
        self._apply_link(settings.link == "tcp")

    def _apply_link(self, tcp: bool) -> None:
        self.scanner.port_scan.set_link(tcp)
        self.frames.set_link(tcp)

    # ------------------------------------------------------------------ modo de trabajo
    MODE_NAMES = {"rtu": tr("Modbus RTU"), "tcp": tr("Modbus TCP"), "df1": tr("DF1 · Allen-Bradley")}

    def _initial_mode(self) -> None:
        mode = QSettings().value("ui/mode", "", str)
        if mode not in self.MODE_NAMES:
            mode = "tcp" if self.conn.is_tcp else "rtu"
        self._mode = None
        self._set_mode(mode)

    def _request_mode(self, mode: str) -> None:
        """El usuario pide cambiar de modo: se confirma si hay algo en marcha."""
        busy_modbus = self._state != W.DISCONNECTED
        if self._mode in ("rtu", "tcp") and busy_modbus:
            what = tr("conexión Modbus") if self._state != W.SCANNING else tr("un escaneo Modbus")
            if QMessageBox.question(self, tr("Cambiar de modo"),
                                    tr("Hay {what} en curso. ¿Detenerla y pasar a {mode_names_mode}?").format(what=what, mode_names_mode=self.MODE_NAMES[mode]),
                                    QMessageBox.Yes | QMessageBox.No, QMessageBox.Yes) != QMessageBox.Yes:
                return
            self.worker.cancel_scan()
            self.worker.disconnect_device()
        if self._mode == "df1" and self.df1.is_listening:
            if QMessageBox.question(self, tr("Cambiar de modo"),
                                    tr("La escucha DF1 está en marcha. ¿Detenerla y pasar a {mode_names_mode}?").format(mode_names_mode=self.MODE_NAMES[mode]),
                                    QMessageBox.Yes | QMessageBox.No, QMessageBox.Yes) != QMessageBox.Yes:
                return
            self.df1.shutdown()
        self._set_mode(mode)

    def _set_mode(self, mode: str) -> None:
        if mode == self._mode:
            return
        if self._mode is not None:
            self.banner.hide()              # los avisos eran del modo anterior
        self._mode = mode
        self.mode_sel.set_current(mode)
        QSettings().setValue("ui/mode", mode)
        df1 = mode == "df1"
        self.stack.setCurrentIndex(1 if df1 else 0)
        if not df1:
            self.conn.set_link("tcp" if mode == "tcp" else "serial")
        for wdg in (self.sb_led, self.sb_state, self.sb_counts, self.sb_lat, self.sb_rec):
            wdg.setVisible(not df1)
        self.sb_df1.setVisible(df1)
        self.setWindowTitle(f"{APP_NAME} — {self.MODE_NAMES[mode]}")

    @property
    def mode(self) -> str:
        return self._mode

    # ------------------------------------------------------------------ tema y atajos
    def _build_appearance_menu(self) -> QMenu:
        menu = QMenu(self)
        self._menu_header(menu, tr("Tema"))
        self._theme_actions = QActionGroup(self)
        for key in THEME_ORDER:
            act = menu.addAction(T.THEMES[key]["label"])
            act.setCheckable(True)
            act.setData(key)
            act.triggered.connect(lambda _=False, k=key: self._set_theme(k))
            self._theme_actions.addAction(act)
        menu.addSeparator()
        self._menu_header(menu, tr("Idioma"))
        lang_group = QActionGroup(self)
        for code, name in LANGUAGES.items():
            act = menu.addAction(name)
            act.setCheckable(True)
            act.setChecked(code == language())
            act.triggered.connect(lambda _=False, c=code: self._set_language(c))
            lang_group.addAction(act)
        return menu

    @staticmethod
    def _menu_header(menu: QMenu, text: str) -> None:
        act = menu.addAction(text.upper())
        act.setEnabled(False)
        f = act.font(); f.setPointSizeF(f.pointSizeF() * 0.8); f.setBold(True); act.setFont(f)

    def _build_help_menu(self) -> QMenu:
        menu = QMenu(self)
        menu.addAction(tr("Atajos de teclado") + "\tF1", self._show_shortcuts)
        menu.addAction(tr("Probar sin hardware (puerto DEMO)"), self._start_demo)
        menu.addSeparator()
        menu.addAction(tr("Abrir carpeta de registros de la app"), open_logs_folder)
        menu.addAction(tr("Copiar información de diagnóstico"), self._copy_diag_info)
        if branding.REPO_URL:
            menu.addAction(tr("Buscar actualizaciones…"), lambda: open_url(branding.releases_url()))
            menu.addAction(tr("Informar de un problema…"), lambda: open_url(branding.issues_url()))
        if branding.SUPPORT_URL:
            menu.addAction(tr("♥  Apoyar el proyecto…"), lambda: open_url(branding.SUPPORT_URL))
        menu.addSeparator()
        menu.addAction(tr("Acerca de {app}").format(app=APP_NAME), lambda: AboutDialog(self).exec())
        return menu

    def _set_theme(self, name: str) -> None:
        T.apply_theme(QApplication.instance(), name)
        QSettings().setValue("ui/theme", name)

    def _toggle_theme(self) -> None:
        order = list(THEME_ORDER)
        i = order.index(T.current) if T.current in order else -1
        self._set_theme(order[(i + 1) % len(order)])
        self.banner.show_message("info", tr("Tema: {name}").format(name=T.THEMES[T.current]["label"]),
                                 ms=1800)

    def _theme_changed(self, name: str) -> None:
        self.theme_btn.setText("◐  " + T.THEMES[name]["label"])
        for act in self._theme_actions.actions():
            act.setChecked(act.data() == name)
        if hasattr(self, "_state_msg"):
            self._on_state(self._state, self._state_msg)   # LEDs con los colores del tema

    def _set_language(self, code: str) -> None:
        if code == language():
            return
        QSettings().setValue("ui/language", code)
        box = QMessageBox(self)
        box.setWindowTitle(LANGUAGES[code])
        box.setText(tr("El idioma se aplicará al reiniciar la aplicación.") +
                    ("\n\nThe language will change after restarting the application." if code == "en" else ""))
        restart = box.addButton(tr("Reiniciar ahora"), QMessageBox.AcceptRole)
        box.addButton(tr("Más tarde"), QMessageBox.RejectRole)
        box.exec()
        if box.clickedButton() is restart:
            from PySide6.QtCore import QProcess
            args = sys.argv[1:] if getattr(sys, "frozen", False) else sys.argv
            if self.close():
                import os
                os.environ["PYINSTALLER_RESET_ENVIRONMENT"] = "1"   # el .exe nuevo se extrae aparte
                QProcess.startDetached(sys.executable, args)
                QApplication.instance().quit()

    def _copy_diag_info(self) -> None:
        copy_diagnostic_info()
        self.banner.show_message("ok", tr("Información de diagnóstico copiada al portapapeles."), ms=2500)

    def _start_demo(self) -> None:
        if self._mode != "rtu":
            self._request_mode("rtu")
        if self._mode != "rtu" or self._state != W.DISCONNECTED:
            self.banner.show_message("warn", tr("Desconecta primero para usar el puerto DEMO."), ms=3000)
            return
        self.conn.select_demo()
        demo = next((n for n in self.store.names() if "SDM630" in n.upper()), None)
        if demo is None:
            tpl = next((t for t in TEMPLATES if "sdm630" in t.lower()), None)
            if tpl:
                self._new_profile(tpl)
                demo = self.profile_combo.currentText()
        if demo and demo != self.profile_combo.currentText():
            self._switch_profile(demo)
        self.conn.connect_btn.click()

    def _show_shortcuts(self) -> None:
        ShortcutsDialog(self).exec()

    def _install_shortcuts(self) -> None:
        modbus = lambda fn: (lambda: self._mode in ("rtu", "tcp") and fn())   # noqa: E731
        add_shortcut(self, ["Ctrl+Return", "Ctrl+Enter"], modbus(self._shortcut_connect))
        add_shortcut(self, "F5", modbus(lambda: self.readall_btn.isEnabled() and self._read_all()))
        add_shortcut(self, "Ctrl+P", modbus(self.poll_btn.toggle))
        for i, m in enumerate(("rtu", "tcp", "df1")):
            add_shortcut(self, f"Alt+{i + 1}", lambda m=m: self._request_mode(m))
        add_shortcut(self, "Ctrl+O", self._shortcut_open_capture)
        add_shortcut(self, "Ctrl+T", self._toggle_theme)
        add_shortcut(self, "F1", self._show_shortcuts)
        add_shortcut(self, "Ctrl+E", self._shortcut_export)
        add_shortcut(self, "Escape", self._shortcut_cancel)
        for i in range(self.tabs.count()):
            add_shortcut(self, f"Ctrl+{i + 1}", modbus(lambda i=i: self.tabs.setCurrentIndex(i)))
        add_shortcut(self, "Ctrl+N", modbus(self._shortcut_new_register))
        add_shortcut(self, "Ctrl+F", self._shortcut_find)
        add_shortcut(self, "Ctrl+L", modbus(lambda: self.tabs.currentWidget() is self.frames and self.frames.clear()))

    def _shortcut_connect(self) -> None:
        if self.conn.connect_btn.isEnabled():
            self.conn.connect_btn.click()

    def _shortcut_open_capture(self) -> None:
        if self._mode != "df1":
            self._request_mode("df1")
        if self._mode == "df1" and not self.df1.is_listening:
            self.df1._open()

    def _shortcut_export(self) -> None:
        if self._mode == "df1":
            self.df1.export_btn.click()
            return
        if self.tabs.currentWidget() is self.frames:
            self.frames.export_btn.click()
        else:
            self._export_history()

    def _shortcut_cancel(self) -> None:
        if self.scanner.port_scan._running or self.scanner.explorer._running:
            self.worker.cancel_scan()

    def _shortcut_new_register(self) -> None:
        self.tabs.setCurrentWidget(self.regs)
        self.regs.add_btn.click()

    def _shortcut_find(self) -> None:
        if self._mode == "df1":
            self.df1.search.setFocus()
            self.df1.search.selectAll()
            return
        self.tabs.setCurrentWidget(self.frames)
        self.frames.search.setFocus()
        self.frames.search.selectAll()

    def _on_state(self, state: str, msg: str) -> None:
        self._state = state
        self._state_msg = msg
        self.conn.set_state(state, msg)
        self.regs.set_connected(state == W.CONNECTED)
        self.scanner.explorer.set_connected(state == W.CONNECTED)
        self.diag.set_connected(state == W.CONNECTED)
        colors = {W.CONNECTED: T.OK, W.CONNECTING: T.WARN, W.RECONNECTING: T.WARN, W.SCANNING: T.BLUE,
                  W.LISTENING: T.WARN}
        self.sb_led.set_color(colors.get(state, T.FAINT), state in (W.RECONNECTING, W.SCANNING, W.LISTENING))
        self.sb_state.setText(msg or state)
        if state == W.DISCONNECTED:
            self.conn.force_writes_off()   # al desconectar, vuelve a solo lectura
        self._update_actions()

    def _writes_toggled(self, on: bool) -> None:
        self.worker.set_writes_enabled(on)
        self.regs.set_writes_enabled(on)
        if on:
            self.banner.show_message("warn", tr("Escrituras HABILITADAS. Se desactivarán al desconectar."), 6000)

    def _update_actions(self) -> None:
        connected = self._state == W.CONNECTED
        self.readall_btn.setEnabled(connected)
        self.scanner.port_scan.start_btn.setEnabled(self._state != W.SCANNING and not self.scanner.port_scan._running)

    # ------------------------------------------------------------------ datos
    def _on_value(self, pv: W.PollValue) -> None:
        self.live.update_value(pv)
        self.regs.update_value(pv)
        if pv.error is None and isinstance(pv.value, (int, float)):
            self.history.add(pv.key, pv.timestamp, pv.value)

    def _on_cycle(self, ts: float, values: dict) -> None:
        if self.recorder:
            try:
                self.recorder.write_cycle(ts, values)
                self.sb_rec.setText(tr("● REC {name} · {rows} filas").format(name=self.recorder.path.name, rows=self.recorder.rows))
            except OSError as e:
                self.banner.show_message("error", tr("Grabación CSV detenida: {e}").format(e=e))
                self.rec_btn.setChecked(False)

    def _on_stats(self, s: dict) -> None:
        self.diag.update_stats(s)
        self.conn.set_link_quality(s["consecutive_timeouts"])
        self.sb_counts.setText(tr("OK {s_ok}   ·   Timeout {s_timeouts}   ·   CRC {s_crc_errors}   ·   Exc {s_exceptions_total}").format(s_ok=s['ok'], s_timeouts=s['timeouts'], s_crc_errors=s['crc_errors'], s_exceptions_total=s['exceptions_total']))
        self.sb_lat.setText(tr("Latencia {s_lat_avg_1000:.0f} ms").format(s_lat_avg_1000=s['lat_avg'] * 1000) if s["lat_avg"] else "")

    def _on_write_result(self, res: W.WriteResult) -> None:
        self.regs.show_write_result(res)
        self.banner.show_message("ok" if res.ok else "error", res.message)

    def _toggle_poll(self, paused: bool) -> None:
        self.worker.set_polling(not paused)
        self.poll_btn.setText(tr("▶  Reanudar sondeo") if paused else tr("⏸  Pausar sondeo"))

    def _read_all(self) -> None:
        for r in self.profile.resolved_registers()[0]:
            if r.poll:
                self.worker.read_register_now(r)

    def _read_now(self, reg: RegisterDef) -> None:
        """Lectura inmediata: siempre con la dirección de trama según el direccionamiento."""
        try:
            self.worker.read_register_now(self.profile.resolve(reg))
        except ValueError as e:
            self.banner.show_message("warn", f"«{reg.name}»: {e}")

    # ------------------------------------------------------------------ escáner
    def _start_scan(self, params: W.ScanParams) -> None:
        self.worker.start_scan(params)
        self._update_actions()

    def _on_scan_done(self, res: dict) -> None:
        self.scanner.port_scan.on_done(res)
        if res["hits"] and not res.get("error"):
            h = ([x for x in res["hits"] if x.response == "OK"] or res["hits"])[0]
            line = tr("por TCP") if h.baudrate == 0 else f"{h.baudrate} 8{h.parity}{h.stopbits}"
            self.banner.show_message("ok", tr("Equipo encontrado {line}, Slave ID {unit}. Selecciona la fila y pulsa «Aplicar a la conexión».").format(line=line, unit=h.unit), 10000)
        self._update_actions()

    def _apply_hit(self, row: W.ScanRow) -> None:
        unit = row.responder or row.unit
        if row.baudrate == 0:          # escaneo TCP: solo cambia el Unit ID
            self.conn.unit.setValue(unit)
        else:
            self.conn.apply_serial(row.baudrate, row.parity, row.stopbits, unit)
        self.conn.save_settings()
        msg = (tr("Aplicado: Unit ID {unit}.").format(unit=unit) if row.baudrate == 0 else
               tr("Aplicado: {baudrate} 8{parity}{stopbits}, Slave ID {unit}.").format(baudrate=row.baudrate, parity=row.parity, stopbits=row.stopbits, unit=unit))
        mode = row.addr_label if row.addr_label in ("literal", "offset") else None
        if mode and row.status == "ok" and self.profile.address_mode != mode:
            self._addressing_changed(mode)
            msg += tr(" Direccionamiento del perfil: ") + (tr("tal cual.") if mode == "literal" else tr("desplazamiento."))
        self.banner.show_message("info", msg)

    # ------------------------------------------------------------------ CSV
    def _toggle_record(self, on: bool) -> None:
        if on:
            name = time.strftime("registro_%Y%m%d_%H%M%S.csv")
            path, _ = QFileDialog.getSaveFileName(self, tr("Grabar ciclos en CSV"), name, tr("CSV (*.csv)"))
            if not path:
                self.rec_btn.blockSignals(True); self.rec_btn.setChecked(False); self.rec_btn.blockSignals(False)
                return
            polled = [r for r in self.regs.registers() if r.poll]
            try:
                self.recorder = CsvRecorder(path, polled, QLocale.system().decimalPoint())
            except OSError as e:
                QMessageBox.critical(self, tr("No se pudo crear el archivo"), str(e))
                self.rec_btn.blockSignals(True); self.rec_btn.setChecked(False); self.rec_btn.blockSignals(False)
                return
            self.rec_btn.setText(tr("■  Detener grabación"))
            self.sb_rec.setText(f"● REC {Path(path).name}")
        else:
            if self.recorder:
                self.recorder.close()
                self.banner.show_message("ok", tr("Grabación guardada: {path} ({rows} filas)").format(path=self.recorder.path, rows=self.recorder.rows))
            self.recorder = None
            self.rec_btn.setText(tr("●  Grabar CSV"))
            self.sb_rec.setText("")

    def _export_history(self) -> None:
        if not len(self.history):
            QMessageBox.information(self, tr("Sin datos"), tr("Todavía no hay valores en el historial."))
            return
        name = time.strftime("historial_%Y%m%d_%H%M%S.csv")
        path, _ = QFileDialog.getSaveFileName(self, tr("Exportar historial"), name, tr("CSV (*.csv)"))
        if not path:
            return
        try:
            n = export_history_csv(path, self.regs.registers(), self.history,
                                   QLocale.system().decimalPoint())
        except OSError as e:
            QMessageBox.critical(self, tr("Error al exportar"), str(e))
            return
        self.banner.show_message("ok", tr("{n} valores exportados a {path}").format(n=n, path=path))

    # ------------------------------------------------------------------ cierre
    def closeEvent(self, e):
        self.conn.save_settings()
        s = QSettings()
        s.setValue("ui/geometry", self.saveGeometry())
        s.setValue("ui/tab", self.tabs.currentIndex())
        if self.recorder:
            self.recorder.close()
        self.df1.shutdown()
        self.worker.shutdown()
        super().closeEvent(e)
