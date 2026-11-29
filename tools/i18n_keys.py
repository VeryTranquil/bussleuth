"""Extrae los textos traducibles (llamadas tr("…")) y comprueba las traducciones.

    python tools/i18n_keys.py            # informe: claves sin traducir / sobrantes / marcadores
    python tools/i18n_keys.py --missing  # solo las claves que faltan (JSON)
"""

import ast
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PKG = ROOT / "modbusdiag"


def keys() -> dict[str, str]:
    """{texto: "archivo:línea"} de todas las llamadas tr() con un literal."""
    out = {}
    for p in sorted(PKG.rglob("*.py")):
        tree = ast.parse(p.read_text(encoding="utf-8"))
        for n in ast.walk(tree):
            if (isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id == "tr" and n.args
                    and isinstance(n.args[0], ast.Constant) and isinstance(n.args[0].value, str)):
                out.setdefault(n.args[0].value, f"{p.relative_to(ROOT)}:{n.lineno}")
    return out


def placeholders(s: str) -> set[str]:
    return set(re.findall(r"(?<!\{)\{([a-zA-Z_][\w]*)(?:[!:][^{}]*)?\}(?!\})", s))


def check(lang: str = "en") -> list[str]:
    table = json.loads((PKG / "locales" / f"{lang}.json").read_text(encoding="utf-8"))
    ks = keys()
    problems = []
    for k, where in ks.items():
        if k not in table:
            problems.append(f"falta: {where}: {k!r}")
        elif placeholders(k) != placeholders(table[k]):
            problems.append(f"marcadores distintos: {where}: {k!r} -> {table[k]!r}")
    return problems


if __name__ == "__main__":
    if "--missing" in sys.argv:
        path = PKG / "locales" / "en.json"
        table = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        print(json.dumps([k for k in keys() if k not in table], ensure_ascii=False, indent=0))
    else:
        probs = check()
        print("\n".join(probs) or "Traducciones completas")
        sys.exit(1 if probs else 0)
