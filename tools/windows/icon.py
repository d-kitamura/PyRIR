"""アプリ内と同じ波形マークを、エクスプローラー用の複数サイズのアイコンにする。"""

import sys

from PIL import ImageQt
from PySide6.QtWidgets import QApplication

from pyrir.gui.common import brand_icon

if __name__ == "__main__":
    app = QApplication([])
    image = ImageQt.fromqimage(brand_icon().pixmap(160, 160).toImage())
    sizes = [(side, side) for side in (16, 24, 32, 48, 64, 96, 128, 160)]
    image.save(sys.argv[1], format="ICO", sizes=sizes)
