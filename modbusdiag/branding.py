"""Datos de publicación de la aplicación: edítalos aquí y en ningún otro sitio.

Los enlaces vacíos ocultan los botones correspondientes («Apoyar el proyecto»,
«Buscar actualizaciones», «Código fuente»).
"""

APP_NAME = "BusSleuth"
APP_ID = "BusSleuth"                        # carpeta de ajustes / registros, id de Windows
LEGACY_APP_ID = "ModbusDiag"                 # nombre anterior: sus ajustes y perfiles se migran solos
AUTHOR = "David Felipe Garavito"                                  # p. ej. "Tu Nombre" (aparece en «Acerca de» y en el instalador)
LICENSE = "MIT"
REPO_URL = "https://github.com/VeryTranquil/bussleuth"                                # p. ej. "https://github.com/usuario/bussleuth"
SUPPORT_URL = ""                             # p. ej. "https://ko-fi.com/usuario" o "https://buymeacoffee.com/usuario"
AI_CREDIT = True                             # muestra «Desarrollado con ayuda de IA (Claude)» en «Acerca de»


def releases_url() -> str:
    return REPO_URL.rstrip("/") + "/releases" if REPO_URL else ""


def issues_url() -> str:
    return REPO_URL.rstrip("/") + "/issues" if REPO_URL else ""
