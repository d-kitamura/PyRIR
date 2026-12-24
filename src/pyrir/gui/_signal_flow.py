"""RIRの入出力図。実際の配線や同期は判定せず、画面で選んだ端子だけを示す。"""

from pathlib import Path

from PySide6.QtCore import QRectF, QSize, Qt
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QWidget


class SignalFlow(QWidget):
    """機器名はドライバからの文字列なので、SVGへ埋め込まずにプレーンテキストで描く。"""

    def __init__(self) -> None:
        super().__init__()
        self._drawing = QSvgRenderer(str(Path(__file__).parent / "assets/signal-flow.svg"), self)
        self.setAccessibleName("RIR測定の信号の流れ")
        self.setMinimumHeight(114)
        self.set_route("機器を選択", None, None)

    def sizeHint(self) -> QSize:
        return QSize(510, 172)

    def set_route(
        self, name: str, input_ch: int | None, output_ch: int | None, *, mismatch: bool = False
    ) -> None:
        self._name = " ".join(name.splitlines())
        self._mismatch = mismatch
        self._input = f"IN {input_ch or '—'}"
        self._output = f"OUT {output_ch or '—'}"
        self.setAccessibleDescription(
            f"マイク → {self._input}　{self._name}　{self._output} → スピーカー"
        )
        self.update()

    def paintEvent(self, event):
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor("#eaf5fb"))
            painter.drawRoundedRect(self.rect(), 7, 7)
            # SVGの座標系の中でラベルと端子の位置を合わせる。
            scale = min(self.width() / 510, self.height() / 160)
            painter.translate((self.width() - scale * 510) / 2, (self.height() - scale * 160) / 2)
            painter.scale(scale, scale)
            self._drawing.render(painter, QRectF(0, 0, 510, 160))
            font = self.font()
            font.setBold(True)
            font.setPixelSize(15)
            painter.setFont(font)
            painter.setPen(QColor("#173a55"))
            name = painter.fontMetrics().elidedText(self._name, Qt.TextElideMode.ElideRight, 272)
            for x, width, label in ((0, 110, "マイク"), (119, 272, name), (398, 112, "スピーカー")):
                painter.drawText(QRectF(x, 122, width, 27), Qt.AlignmentFlag.AlignCenter, label)
            font.setPixelSize(14)
            painter.setFont(font)
            accent = QColor("#a7490b" if self._mismatch else "#09678a")
            arrow = QPen(accent, 2.4)
            arrow.setCapStyle(Qt.PenCapStyle.RoundCap)
            for left, right, label in ((88, 153, self._input), (357, 409, self._output)):
                painter.setPen(arrow)
                painter.drawLine(left, 73, right, 73)
                painter.drawLine(right - 7, 67, right, 73)
                painter.drawLine(right - 7, 79, right, 73)
                painter.setPen(accent)
                rect = QRectF((left + right) / 2 - 40, 43, 80, 22)
                painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, label)
