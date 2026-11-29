"""Temas: Dark Modern, Tokyo Night, Sakura (rosado), Ember (naranja), Light Modern y Solarized Light.

El tema se puede cambiar en caliente: los colores de la interfaz no se fijan en cada
widget, sino mediante «tonos» (propiedad `tone`) y objectNames que resuelve la hoja de
estilos del tema activo. Los widgets que pintan a mano leen los colores de este módulo
en cada repintado, y los que necesitan algo más escuchan `theme_signals.changed`.
"""

from __future__ import annotations

import sys
from pathlib import Path

from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QColor, QFont, QPalette
from PySide6.QtWidgets import QApplication, QWidget

THEMES = {
    "dark": {
        "label": "Dark Modern",
        "BG": "#1F1F1F", "SURFACE": "#181818", "SURFACE_2": "#313131", "SURFACE_3": "#3C3C3C",
        "BORDER": "#2B2B2B", "BORDER_STRONG": "#3C3C3C", "ALT_ROW": "#1C1C1C", "HEADER": "#202020",
        "TEXT": "#CCCCCC", "MUTED": "#9D9D9D", "FAINT": "#6E7681",
        "ACCENT": "#0078D4", "ACCENT_HOVER": "#026EC1", "ACCENT_TEXT": "#FFFFFF", "ACCENT_DIM": "#04395E",
        "BLUE": "#4DAAFC", "OK": "#2EA043", "WARN": "#CCA700", "ERROR": "#F85149",
        "ERROR_DIM": "#3F1D1D", "DANGER_TEXT": "#FFB4AB", "KNOB": "#FFFFFF",
        "CHART": ["#4DAAFC", "#3FB950", "#D29922", "#F778BA", "#A371F7", "#56D4DD", "#FF7B72", "#E3B341"],
    },
    "tokyo": {
        "label": "Tokyo Night",
        "BG": "#1A1B26", "SURFACE": "#16161E", "SURFACE_2": "#1F2335", "SURFACE_3": "#292E42",
        "BORDER": "#232433", "BORDER_STRONG": "#3B4261", "ALT_ROW": "#1C1D2A", "HEADER": "#16161E",
        "TEXT": "#C0CAF5", "MUTED": "#9AA5CE", "FAINT": "#565F89",
        "ACCENT": "#7AA2F7", "ACCENT_HOVER": "#8DB0FF", "ACCENT_TEXT": "#16161E", "ACCENT_DIM": "#2E3C64",
        "BLUE": "#7DCFFF", "OK": "#9ECE6A", "WARN": "#E0AF68", "ERROR": "#F7768E",
        "ERROR_DIM": "#3B2030", "DANGER_TEXT": "#FFB3C1", "KNOB": "#C0CAF5",
        "CHART": ["#7AA2F7", "#9ECE6A", "#E0AF68", "#BB9AF7", "#7DCFFF", "#FF9E64", "#F7768E", "#73DACA"],
    },
    "sakura": {
        "label": "Sakura",
        "BG": "#1E1A24", "SURFACE": "#19151E", "SURFACE_2": "#2A2231", "SURFACE_3": "#362B3E",
        "BORDER": "#2E2535", "BORDER_STRONG": "#45384F", "ALT_ROW": "#211C27", "HEADER": "#19151E",
        "TEXT": "#F2E4EE", "MUTED": "#C3AEBD", "FAINT": "#7F6D7C",
        "ACCENT": "#FF79C6", "ACCENT_HOVER": "#FF92D0", "ACCENT_TEXT": "#1E1A24", "ACCENT_DIM": "#5A2A4A",
        "BLUE": "#89DDFF", "OK": "#7EE0A6", "WARN": "#FFCB6B", "ERROR": "#FF5555",
        "ERROR_DIM": "#45202A", "DANGER_TEXT": "#FFB4B4", "KNOB": "#FFFFFF",
        "CHART": ["#FF79C6", "#89DDFF", "#FFCB6B", "#7EE0A6", "#BD93F9", "#FFB86C", "#FF5555", "#F1FA8C"],
    },
    "ember": {
        "label": "Ember",
        "BG": "#1F1B17", "SURFACE": "#191612", "SURFACE_2": "#2A241E", "SURFACE_3": "#362E26",
        "BORDER": "#2E2720", "BORDER_STRONG": "#4A3E32", "ALT_ROW": "#221D18", "HEADER": "#191612",
        "TEXT": "#F3E6D8", "MUTED": "#C4B19C", "FAINT": "#857261",
        "ACCENT": "#FF8C3A", "ACCENT_HOVER": "#FF9D55", "ACCENT_TEXT": "#1F1B17", "ACCENT_DIM": "#5C3418",
        "BLUE": "#6CB6FF", "OK": "#8FD16A", "WARN": "#F2C94C", "ERROR": "#FF5C57",
        "ERROR_DIM": "#45201C", "DANGER_TEXT": "#FFB3AD", "KNOB": "#FFFFFF",
        "CHART": ["#FF8C3A", "#6CB6FF", "#8FD16A", "#F2C94C", "#D38CFF", "#4FD1C5", "#FF5C57", "#FFB07A"],
    },
    "vslight": {
        "label": "Light Modern",
        "BG": "#F8F8F8", "SURFACE": "#FFFFFF", "SURFACE_2": "#F3F3F3", "SURFACE_3": "#E5E5E5",
        "BORDER": "#E5E5E5", "BORDER_STRONG": "#CECECE", "ALT_ROW": "#FAFAFA", "HEADER": "#F8F8F8",
        "TEXT": "#3B3B3B", "MUTED": "#616161", "FAINT": "#8B8B8B",
        "ACCENT": "#005FB8", "ACCENT_HOVER": "#0258A8", "ACCENT_TEXT": "#FFFFFF", "ACCENT_DIM": "#CCE3F7",
        "BLUE": "#005FB8", "OK": "#2E7D32", "WARN": "#9A6700", "ERROR": "#C72E0F",
        "ERROR_DIM": "#FBE3DE", "DANGER_TEXT": "#A1260D", "KNOB": "#FFFFFF",
        "CHART": ["#005FB8", "#C2410C", "#2E7D32", "#B5179E", "#6E40C9", "#0E7C86", "#9A6700", "#C72E0F"],
    },
    "light": {
        "label": "Solarized Light",
        "BG": "#EEE8D5", "SURFACE": "#FDF6E3", "SURFACE_2": "#F5EEDA", "SURFACE_3": "#E6DFCA",
        "BORDER": "#DDD6C1", "BORDER_STRONG": "#C9C1A8", "ALT_ROW": "#F7F0DD", "HEADER": "#EEE8D5",
        "TEXT": "#073642", "MUTED": "#586E75", "FAINT": "#839496",
        "ACCENT": "#268BD2", "ACCENT_HOVER": "#1F77B4", "ACCENT_TEXT": "#FDF6E3", "ACCENT_DIM": "#D3E5EC",
        "BLUE": "#268BD2", "OK": "#859900", "WARN": "#B58900", "ERROR": "#DC322F",
        "ERROR_DIM": "#F6DCD3", "DANGER_TEXT": "#B3241F", "KNOB": "#FDF6E3",
        "CHART": ["#268BD2", "#CB4B16", "#859900", "#D33682", "#6C71C4", "#2AA198", "#B58900", "#DC322F"],
    },
}

# Valores del tema activo (se reasignan en set_theme). Los módulos que pintan a mano los
# leen como T.ACCENT, T.SURFACE… en cada repintado.
current = "dark"
BG = SURFACE = SURFACE_2 = SURFACE_3 = BORDER = BORDER_STRONG = ALT_ROW = HEADER = ""
TEXT = MUTED = FAINT = ACCENT = ACCENT_HOVER = ACCENT_TEXT = ACCENT_DIM = ""
BLUE = OK = WARN = ERROR = ERROR_DIM = DANGER_TEXT = KNOB = ""
CHART_COLORS: list[str] = []
LEVEL_COLORS: dict[str, str] = {}
TONES = ("text", "muted", "faint", "accent", "info", "ok", "warn", "error")

MONO = "Consolas" if sys.platform == "win32" else "DejaVu Sans Mono"


class _ThemeSignals(QObject):
    changed = Signal(str)


theme_signals = _ThemeSignals()


def set_theme(name: str) -> None:
    """Actualiza los colores del módulo (sin tocar la aplicación)."""
    global current, CHART_COLORS, LEVEL_COLORS
    if name not in THEMES:
        name = "dark"
    current = name
    g = globals()
    for k, v in THEMES[name].items():
        if k not in ("label", "CHART"):
            g[k] = v
    CHART_COLORS = list(THEMES[name]["CHART"])
    LEVEL_COLORS = {"ok": OK, "info": BLUE, "warn": WARN, "error": ERROR}


def tone_color(tone: str) -> str:
    return {"text": TEXT, "muted": MUTED, "faint": FAINT, "accent": ACCENT, "info": BLUE,
            "ok": OK, "warn": WARN, "error": ERROR}.get(tone, TEXT)


set_theme("dark")


def _arrow_image() -> str:
    """Flecha de los combos como PNG (los QSS no admiten SVG en línea), una por tema."""
    from PySide6.QtCore import QPointF, QStandardPaths, Qt
    from PySide6.QtGui import QPainter, QPixmap, QPolygonF
    base = Path(QStandardPaths.writableLocation(QStandardPaths.TempLocation) or ".") / "bussleuth"
    base.mkdir(parents=True, exist_ok=True)
    path = base / f"arrow_down_{current}.png"
    pm = QPixmap(20, 12)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    p.setPen(Qt.NoPen)
    p.setBrush(QColor(MUTED))
    p.drawPolygon(QPolygonF([QPointF(2, 2), QPointF(18, 2), QPointF(10, 11)]))
    p.end()
    pm.save(str(path))
    return path.as_posix()


def build_qss() -> str:
    arrow = _arrow_image()
    tones = "\n".join(f'QLabel[tone="{t}"] {{ color: {tone_color(t)}; }}' for t in TONES)
    levels = "\n".join(
        f'#Banner[level="{lv}"], #HintCard[level="{lv}"] {{ border: 1px solid {c}; border-left: 4px solid {c}; }}'
        for lv, c in LEVEL_COLORS.items())
    return f"""
* {{ outline: 0; }}
QWidget {{ background: {BG}; color: {TEXT}; selection-background-color: {ACCENT_DIM};
          selection-color: {TEXT}; }}
QLabel, QCheckBox, QRadioButton {{ background: transparent; }}
QWidget[transparent="true"] {{ background: transparent; }}
QMainWindow::separator {{ background: {BORDER}; width: 1px; }}
QToolTip {{ background: {SURFACE}; color: {TEXT}; border: 1px solid {BORDER_STRONG}; padding: 6px;
           border-radius: 6px; }}

/* Paneles */
#Sidebar, #Card, #Panel {{ background: {SURFACE}; border: 1px solid {BORDER}; border-radius: 10px; }}
#Sidebar QLineEdit, #Sidebar QSpinBox, #Sidebar QComboBox, #Panel QLineEdit, #Panel QSpinBox,
#Panel QComboBox, #Panel QDoubleSpinBox {{ background: {SURFACE_2}; }}
#SectionTitle {{ color: {MUTED}; font-size: 8pt; font-weight: 600; letter-spacing: 1px; }}
#Muted {{ color: {MUTED}; }}
#Faint {{ color: {FAINT}; }}
#H1 {{ font-size: 13pt; font-weight: 600; }}
#Brand, #BrandAccent {{ font-size: 15pt; font-weight: 800; color: {TEXT}; letter-spacing: -0.3px; }}
#BrandAccent {{ color: {ACCENT}; }}
#BrandSub {{ color: {MUTED}; font-size: 8pt; }}
#CardTitle {{ color: {MUTED}; font-weight: 600; }}
#CardUnit {{ color: {MUTED}; font-size: 11pt; }}
#CardMeta {{ color: {FAINT}; font-size: 8pt; }}
{tones}
QLabel[bold="true"] {{ font-weight: 600; }}

/* Avisos y pistas */
#Banner {{ background: {SURFACE}; border-radius: 8px; }}
#HintCard {{ background: {SURFACE}; border-radius: 8px; }}
{levels}

/* Interruptor de escritura */
#WriteBox {{ background: {SURFACE_2}; border: 1px solid {BORDER_STRONG}; border-radius: 8px; }}
#WriteBox[armed="true"] {{ background: {ERROR_DIM}; border: 1px solid {ERROR}; }}

/* Entradas */
QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox, QPlainTextEdit, QTextEdit {{
    background: {SURFACE_2}; border: 1px solid {BORDER_STRONG}; border-radius: 6px; padding: 5px 8px;
    min-height: 18px; }}
QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus, QComboBox:focus, QPlainTextEdit:focus {{
    border-color: {ACCENT}; }}
QLineEdit:disabled, QSpinBox:disabled, QComboBox:disabled, QDoubleSpinBox:disabled {{
    color: {FAINT}; background: {SURFACE}; }}
QComboBox::drop-down {{ border: none; width: 22px; }}
QComboBox::down-arrow {{ image: url("{arrow}"); width: 10px; height: 6px; margin-right: 8px; }}
QComboBox::down-arrow:disabled {{ image: none; }}
QComboBox QAbstractItemView {{ background: {SURFACE}; border: 1px solid {BORDER_STRONG};
    selection-background-color: {ACCENT_DIM}; padding: 4px; }}
QSpinBox::up-button, QSpinBox::down-button, QDoubleSpinBox::up-button, QDoubleSpinBox::down-button {{
    width: 0; border: none; }}

/* Botones */
QPushButton, QToolButton {{ background: {SURFACE_3}; border: 1px solid {BORDER_STRONG}; border-radius: 6px;
    padding: 6px 12px; color: {TEXT}; }}
QPushButton:hover, QToolButton:hover {{ border-color: {MUTED}; }}
QPushButton:pressed, QToolButton:pressed {{ background: {SURFACE_2}; }}
QPushButton:disabled, QToolButton:disabled {{ color: {FAINT}; border-color: {BORDER}; }}
QPushButton:checked, QToolButton:checked {{ background: {ACCENT_DIM}; border-color: {ACCENT}; }}
QPushButton[kind="primary"] {{ background: {ACCENT}; color: {ACCENT_TEXT}; border: none; font-weight: 600;
    padding: 8px 14px; }}
QPushButton[kind="primary"]:hover {{ background: {ACCENT_HOVER}; }}
QPushButton[kind="primary"]:disabled {{ background: {SURFACE_3}; color: {FAINT}; }}
QPushButton[kind="danger"] {{ background: {ERROR_DIM}; border: 1px solid {ERROR}; color: {DANGER_TEXT};
    font-weight: 600; }}
QPushButton[kind="danger"]:hover {{ border-width: 2px; }}
QPushButton[kind="danger"]:disabled {{ background: {SURFACE}; border-color: {BORDER}; color: {FAINT}; }}
QPushButton#BannerClose {{ background: transparent; border: none; font-size: 14pt; color: {MUTED}; }}
QToolButton {{ padding: 5px 8px; }}
QToolButton::menu-indicator {{ image: none; }}

/* Selector de modo (control segmentado) */
#Segmented {{ background: {SURFACE}; border: 1px solid {BORDER_STRONG}; border-radius: 8px; }}
QPushButton#Segment {{ background: transparent; border: none; border-radius: 6px; padding: 6px 14px;
    color: {MUTED}; font-weight: 600; }}
QPushButton#Segment:hover {{ color: {TEXT}; background: {SURFACE_2}; }}
QPushButton#Segment:checked {{ background: {ACCENT}; color: {ACCENT_TEXT}; }}

/* Pestañas */
QTabWidget::pane {{ border: none; top: -1px; }}
QTabBar {{ background: transparent; }}
QTabBar::tab {{ background: transparent; color: {MUTED}; padding: 9px 16px; border: none;
    border-bottom: 2px solid transparent; margin-right: 2px; font-weight: 500; }}
QTabBar::tab:hover {{ color: {TEXT}; }}
QTabBar::tab:selected {{ color: {TEXT}; border-bottom: 2px solid {ACCENT}; }}

/* Tablas */
QTableView, QTableWidget, QListWidget, QTreeView {{ background: {SURFACE}; alternate-background-color: {ALT_ROW};
    border: 1px solid {BORDER}; border-radius: 8px; gridline-color: {SURFACE_3}; }}
QTableView::item, QListWidget::item {{ padding: 3px 6px; }}
QTableView::item:selected, QListWidget::item:selected {{ background: {ACCENT_DIM}; color: {TEXT}; }}
QHeaderView {{ background: transparent; }}
QHeaderView::section {{ background: {HEADER}; color: {MUTED}; border: none;
    border-bottom: 1px solid {BORDER}; border-right: 1px solid {BORDER}; padding: 6px 8px;
    font-weight: 600; }}
QTableCornerButton::section {{ background: {HEADER}; border: none; }}

/* Varios */
QCheckBox {{ spacing: 8px; }}
QCheckBox::indicator {{ width: 16px; height: 16px; border-radius: 4px; border: 1px solid {FAINT};
    background: {SURFACE_2}; }}
QCheckBox::indicator:checked {{ background: {ACCENT}; border-color: {ACCENT}; image: none; }}
QCheckBox::indicator:hover {{ border-color: {ACCENT}; }}
QProgressBar {{ background: {SURFACE_2}; border: none; border-radius: 5px; height: 10px;
    text-align: center; color: transparent; }}
QProgressBar::chunk {{ background: {ACCENT}; border-radius: 5px; }}
QScrollBar:vertical {{ background: transparent; width: 10px; margin: 2px; }}
QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 2px; }}
QScrollBar::handle {{ background: {SURFACE_3}; border-radius: 4px; min-height: 30px; min-width: 30px; }}
QScrollBar::handle:hover {{ background: {FAINT}; }}
QScrollBar::add-line, QScrollBar::sub-line, QScrollBar::add-page, QScrollBar::sub-page {{
    background: none; border: none; height: 0; width: 0; }}
QScrollArea {{ border: none; background: transparent; }}
QSplitter::handle {{ background: {BG}; }}
QStatusBar {{ background: {SURFACE}; border-top: 1px solid {BORDER}; color: {MUTED}; }}
QStatusBar QLabel {{ color: {MUTED}; padding: 0 6px; }}
QMenu {{ background: {SURFACE}; border: 1px solid {BORDER_STRONG}; padding: 4px; border-radius: 6px; }}
QMenu::item {{ padding: 6px 18px; border-radius: 4px; }}
QMenu::item:selected {{ background: {ACCENT_DIM}; }}
QMenu::separator {{ height: 1px; background: {BORDER}; margin: 4px 8px; }}
QMessageBox, QDialog {{ background: {SURFACE}; }}
QGroupBox {{ border: 1px solid {BORDER}; border-radius: 8px; margin-top: 14px; padding: 10px 8px 8px 8px;
    background: transparent; }}
QGroupBox::title {{ subcontrol-origin: margin; left: 10px; padding: 0 4px; color: {MUTED}; }}
"""


def apply_theme(app: QApplication, name: str | None = None) -> None:
    """Aplica (o vuelve a aplicar) un tema a toda la aplicación, en caliente."""
    set_theme(name or current)
    app.setStyle("Fusion")
    pal = QPalette()
    roles = {
        QPalette.Window: BG, QPalette.WindowText: TEXT, QPalette.Base: SURFACE_2,
        QPalette.AlternateBase: ALT_ROW, QPalette.ToolTipBase: SURFACE, QPalette.ToolTipText: TEXT,
        QPalette.Text: TEXT, QPalette.Button: SURFACE_3, QPalette.ButtonText: TEXT,
        QPalette.Highlight: ACCENT_DIM, QPalette.HighlightedText: TEXT, QPalette.Link: ACCENT,
        QPalette.PlaceholderText: FAINT, QPalette.BrightText: ERROR,
    }
    for role, color in roles.items():
        pal.setColor(role, QColor(color))
    for role in (QPalette.Text, QPalette.WindowText, QPalette.ButtonText):
        pal.setColor(QPalette.Disabled, role, QColor(FAINT))
    app.setPalette(pal)
    if not getattr(app, "_modbusdiag_font", False):
        app.setFont(QFont("Segoe UI" if sys.platform == "win32" else app.font().family(), 10))
        app._modbusdiag_font = True
    app.setStyleSheet(build_qss())
    for w in app.allWidgets():      # widgets que pintan a mano
        w.update()
    theme_signals.changed.emit(current)


def set_tone(widget: QWidget, tone: str | None = None, bold: bool | None = None) -> None:
    """Color semántico de una etiqueta (lo resuelve el tema activo)."""
    widget.setProperty("tone", tone or "")
    if bold is not None:
        widget.setProperty("bold", "true" if bold else "false")
    st = widget.style()
    st.unpolish(widget)
    st.polish(widget)


def set_prop(widget: QWidget, name: str, value: str) -> None:
    widget.setProperty(name, value)
    st = widget.style()
    st.unpolish(widget)
    st.polish(widget)


def mono_font(size: int = 10) -> QFont:
    f = QFont(MONO, size)
    f.setStyleHint(QFont.Monospace)
    return f
