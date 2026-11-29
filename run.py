"""Lanzador (también es el script de entrada para PyInstaller)."""

from modbusdiag.app import main

if __name__ == "__main__":
    raise SystemExit(main())
