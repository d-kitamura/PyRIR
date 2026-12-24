"""結果の見出し。一覧を閉じても、表示中の測定と比較対象を選び直せる。"""

from html import escape
from pathlib import Path

from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QComboBox, QHBoxLayout, QLabel, QPushButton, QSizePolicy, QWidget

from .common import attach_help, show_help
from .history import HistoryPanel, series_style


class SessionHeader(QWidget):
    def __init__(self, history: HistoryPanel, results):
        super().__init__()
        self.history = history
        self.results = results
        self.list_button = QPushButton(QIcon("pyrir:list.svg"), "測定データ一覧")
        self.list_button.setAccessibleName("測定データ一覧")
        self.list_button.setCheckable(True)
        self.list_button.setChecked(True)
        self.list_button.setMaximumWidth(330)
        attach_help(self.list_button, "history")
        self.list_button.clicked.connect(self.set_open)

        self.compare = QPushButton(QIcon("pyrir:compare.svg"), "比較")
        self.compare.setAccessibleName("測定データの比較")
        self.compare.setObjectName("compareSessions")
        self.compare.setCheckable(True)
        attach_help(self.compare, "compare")
        self.compare.clicked.connect(self.set_comparison)
        self.target = QComboBox()
        self.target.setAccessibleName("表示の対象")
        self.target.setMinimumContentsLength(5)
        self.target.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self.target.setMaximumWidth(290)
        self.target.setToolTip("表や詳細を確認する測定を選びます。比較の順番は変わりません。")
        self.target.activated.connect(lambda i: history.focus_checked(self.target.itemData(i)))
        self.meta = QLabel()
        self.meta.setProperty("muted", True)
        self.meta.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.help_button = QPushButton("この画面の見方")
        self.help_button.setProperty("link", True)
        self.help_button.clicked.connect(lambda: show_help(self, self.results.current_topic()))
        box = QHBoxLayout(self)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(10)
        box.addWidget(self.list_button)
        box.addWidget(self.compare)
        box.addWidget(self.target)
        box.addWidget(self.meta, 1)
        box.addWidget(self.help_button)
        history.selection_changed.connect(self.update_selection)
        self.update_selection([], None)

    def set_open(self, opened):
        self.list_button.setChecked(opened)
        self.history.setVisible(opened and not self.isHidden())

    def set_comparison(self, enabled):
        self.results.leave_single()
        self.compare.setChecked(enabled)
        self.history.set_comparison(enabled)
        self.set_open(enabled or not self.history.current_entry())
        self.update_selection(self.history.checked_rows(), self.history.current_entry())
        if enabled:
            self.history.focus_list()

    def update_selection(self, rows, current):
        # ここでは索引の情報だけを読む。検査中・失敗時も一覧と同じ記号を保つ。
        name = Path(current["path"]).name if current else "測定データ一覧"
        brief = self.list_button.fontMetrics().elidedText(name, Qt.TextElideMode.ElideMiddle, 212)
        self.list_button.setText(brief.replace("&", "&&"))
        self.list_button.setToolTip(
            f"<qt>{escape(name)}<br>測定データ一覧を開閉　Ctrl+H で一覧へ</qt>"
        )
        comparing = self.history.comparison_active
        self.compare.setChecked(comparing)
        self.compare.setText("比較を終了" if comparing else "比較")
        self.target.setVisible(len(rows) > 1)
        with QSignalBlocker(self.target):
            self.target.clear()
            for i, row in enumerate(rows):
                label = series_style(i)[0]
                self.target.addItem(f"{label}　{Path(row['path']).name}", row["path"])
                if row is current:
                    self.target.setCurrentIndex(i)
        if current:
            count = current.get("repetitions", 1)
            repeat = f"{count}回平均　 ·　" if count > 1 else ""
            self.meta.setText(f"{repeat}{current['sample_rate_hz'] / 1000:g} kHz")
        else:
            self.meta.clear()
