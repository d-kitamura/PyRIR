"""共通の2列表示と、入力値から独立した単位表示。"""

from PySide6.QtCore import QEvent, Qt
from PySide6.QtWidgets import (
    QBoxLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)


class ColumnPage(QScrollArea):
    """幅が狭い場合は2列を縦に並べる。切り替えても編集内容やフォーカスは保持する。"""

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)
        self.setWidgetResizable(True)
        page = QWidget()
        self.columns = QBoxLayout(QBoxLayout.Direction.LeftToRight, page)
        self.columns.setContentsMargins(1, 10, 1, 4)
        self.columns.setSpacing(16)
        self.setWidget(page)

    def column(self) -> QVBoxLayout:
        column = QVBoxLayout()
        column.setSpacing(14)
        self.columns.addLayout(column, 1)
        return column

    def resizeEvent(self, event):
        # スクロールバーの有無で表示が往復しないよう、外枠の幅で判断する。
        if self.width() < 64 * self.fontMetrics().horizontalAdvance("測"):
            self.columns.setDirection(QBoxLayout.Direction.TopToBottom)
        else:
            self.columns.setDirection(QBoxLayout.Direction.LeftToRight)
        super().resizeEvent(event)


class QuantityEdit(QLineEdit):
    """単位は選択・コピーする数値に含めない。入力中も右端に表示する。"""

    def __init__(self, value: str, unit: str):
        super().__init__(value)
        self.unit = QLabel(unit, self)
        self.unit.setProperty("muted", True)
        self.unit.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self._reserve_space()

    def _reserve_space(self):
        self.unit.adjustSize()
        self.setTextMargins(0, 0, self.unit.width() + 8, 0)
        self.unit.move(
            self.width() - self.unit.width() - 12, (self.height() - self.unit.height()) // 2
        )

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._reserve_space()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.FontChange and hasattr(self, "unit"):
            self._reserve_space()


def card(title: str) -> tuple[QFrame, QVBoxLayout, QHBoxLayout]:
    frame = QFrame()
    frame.setProperty("card", True)
    frame.setAccessibleName(title)
    frame.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
    layout = QVBoxLayout(frame)
    layout.setContentsMargins(18, 14, 18, 16)
    layout.setSpacing(10)
    heading = QHBoxLayout()
    caption = QLabel(title)
    caption.setProperty("section", True)
    heading.addWidget(caption)
    layout.addLayout(heading)
    return frame, layout, heading
