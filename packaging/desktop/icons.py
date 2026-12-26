"""Export the project's SVG at the sizes required by Windows and macOS."""
from pathlib import Path
import sys

from PIL import Image
from PySide6.QtCore import Qt
from PySide6.QtGui import QImage, QPainter
from PySide6.QtSvg import QSvgRenderer

output = Path(sys.argv[1])
icons = output / "SADM.iconset"
icons.mkdir(parents=True, exist_ok=True)
logo = QSvgRenderer(str(Path(__file__).resolve().parents[2] / "sadm_client/assets/logo.svg"))
if not logo.isValid():
    raise ValueError("Invalid logo")
for size in (16, 32, 128, 256, 512):
    for scale, suffix in ((1, ""), (2, "@2x")):
        image = QImage(size * scale, size * scale, QImage.Format_ARGB32)
        image.fill(Qt.transparent)
        with QPainter(image) as painter:
            logo.render(painter)
        path = icons / f"icon_{size}x{size}{suffix}.png"
        if not image.save(str(path)):
            raise OSError(path)
with Image.open(icons / "icon_256x256.png") as original:
    original.save(output / "SADM.ico", format="ICO", bitmap_format="bmp",
                  sizes=[(n, n) for n in (16, 24, 32, 48, 64, 128, 256)])
