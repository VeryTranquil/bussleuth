"""Genera assets/app.png y assets/app.ico (varios tamaños, nítido en la barra de tareas).

Uso: python tools/make_icon.py [neon|sunset|night]
"""

import io
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QBuffer, QIODevice  # noqa: E402
from PySide6.QtGui import QGuiApplication  # noqa: E402

from modbusdiag.ui.icons import DEFAULT_STYLE, render_icon  # noqa: E402

app = QGuiApplication([])
style = sys.argv[1] if len(sys.argv) > 1 else DEFAULT_STYLE
out = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "assets")
os.makedirs(out, exist_ok=True)
render_icon(256, style).save(os.path.join(out, "app.png"))

sizes = (16, 20, 24, 32, 40, 48, 64, 128, 256)
try:
    from PIL import Image
    frames = []
    for sz in sizes:      # cada tamaño se dibuja aparte (no se reescala): trazos nítidos
        buf = QBuffer(); buf.open(QIODevice.WriteOnly)
        render_icon(sz, style).save(buf, "PNG")
        frames.append(Image.open(io.BytesIO(bytes(buf.data()))).convert("RGBA"))
    frames[-1].save(os.path.join(out, "app.ico"), format="ICO", sizes=[(s, s) for s in sizes],
                    append_images=frames[:-1])
    print("assets/app.ico OK (", len(sizes), "tamaños )")
except ImportError:
    ok = render_icon(256, style).toImage().save(os.path.join(out, "app.ico"), "ICO")
    print("assets/app.ico", "OK (un tamaño; instala Pillow para varios)" if ok else "FALLÓ")
