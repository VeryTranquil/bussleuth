"""Traducción de la interfaz (español por defecto, inglés opcional).

Los textos se escriben en español en el código y se envuelven con `tr()`. Las traducciones
están en `locales/<idioma>.json` (texto español → texto traducido). Los textos con datos
usan marcadores con nombre: tr("Conectado a {port}").format(port=…).

El idioma se fija al arrancar (antes de importar la interfaz) con `set_language()`;
cambiarlo requiere reiniciar la aplicación.
"""

from __future__ import annotations

import json
from pathlib import Path

LANGUAGES = {"es": "Español", "en": "English"}
LOCALES_DIR = Path(__file__).resolve().parent / "locales"

_lang = "es"
_table: dict[str, str] = {}


def set_language(lang: str) -> None:
    global _lang, _table
    _lang = lang if lang in LANGUAGES else "es"
    _table = {}
    if _lang != "es":
        try:
            _table = json.loads((LOCALES_DIR / f"{_lang}.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            _table = {}
        try:   # textos de las plantillas de perfiles (nombres de registros, notas…)
            extra = json.loads((LOCALES_DIR / f"templates_{_lang}.json").read_text(encoding="utf-8"))
            _table = {**extra, **_table}
        except (OSError, ValueError):
            pass


def language() -> str:
    return _lang


def tr(text: str) -> str:
    """Traduce un texto de la interfaz (si no hay traducción, se devuelve tal cual)."""
    return _table.get(text, text) if _table else text
