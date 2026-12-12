"""項目名・入力欄・個別ヘルプをキーボードと読み上げでも対応づける。"""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFormLayout, QHBoxLayout, QLabel, QPushButton, QWidget

from .common import attach_help, help_button


def add_field(
    form: QFormLayout,
    title: str,
    widget: QWidget,
    topic: str,
    action: QPushButton | None = None,
) -> None:
    label = QLabel(title)
    # 1行のラベルにも余白を持たせ、縦に広い入力欄と文字の中心を合わせる。
    label.setContentsMargins(0, 3, 0, 3)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    label.setBuddy(widget)
    widget.setAccessibleName(title)
    attach_help(widget, topic)
    row = QHBoxLayout()
    row.addWidget(widget, 1)
    if action is not None:
        attach_help(action, topic)
        row.addWidget(action)
    row.addWidget(help_button(widget, topic))
    form.addRow(label, row)
