"""assets/icon.ico 를 다시 만든다:  python packaging/make_icon.py"""

import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from PIL import Image  # noqa: E402
from PySide6.QtCore import QBuffer, QIODevice  # noqa: E402
from PySide6.QtGui import QGuiApplication  # noqa: E402

import main  # noqa: E402

app = QGuiApplication([])
icon = main._make_icon()
images = []
for size in (256, 64, 48, 32, 16):
    buf = QBuffer()
    buf.open(QIODevice.WriteOnly)
    icon.pixmap(size, size).toImage().save(buf, "PNG")
    from io import BytesIO

    images.append(Image.open(BytesIO(bytes(buf.data()))).convert("RGBA"))
out = ROOT / "assets" / "icon.ico"
images[0].save(out, format="ICO", sizes=[im.size for im in images], append_images=images[1:])
print("wrote", out)
