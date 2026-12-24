"""項目名・入力欄・個別ヘルプをキーボードと読み上げでも対応づける。"""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFormLayout, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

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


class FieldBox(QWidget):
    """ラベルと「?」を入力欄の上に置く。2列でも端子や保存先に幅を使える。"""

    def __init__(
        self,
        title: str,
        widget: QWidget,
        topic: str,
        action: QPushButton | None = None,
        *,
        accessible_name: str | None = None,
    ) -> None:
        super().__init__()
        self.widget = widget
        self.action = action
        self.label = QLabel(title)
        self.label.setTextFormat(Qt.TextFormat.PlainText)
        self.label.setBuddy(widget)
        font = self.label.font()
        font.setBold(True)
        self.label.setFont(font)
        widget.setAccessibleName(accessible_name or title)
        attach_help(widget, topic)
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(3)
        # Tab では入力欄、参照ボタン、ヘルプの順。見出しは後から上に挿入する。
        row = QHBoxLayout()
        row.setSpacing(6)
        row.addWidget(widget, 1)
        if action is not None:
            attach_help(action, topic)
            row.addWidget(action)
        column.addLayout(row)

        self.help_button = help_button(widget, topic)
        heading = QHBoxLayout()
        heading.setSpacing(5)
        heading.addWidget(self.label)
        heading.addWidget(self.help_button)
        heading.addStretch()
        column.insertLayout(0, heading)
