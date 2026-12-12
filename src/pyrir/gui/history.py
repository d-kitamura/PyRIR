"""今回開いた結果と、選んだ保存先の一覧。波形の読込みは選択後に別途依頼する。"""

import unicodedata
from datetime import datetime
from html import escape
from pathlib import Path

from PySide6.QtCore import QSignalBlocker, Qt, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QFileDialog,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QStackedWidget,
    QTabBar,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from .common import attach_help, help_button, show_help
from .history_data import history_entry

_KINDS = {"measure": "音響測定", "level_check": "レベル確認", "calibrate": "I/O遅延の校正"}
_STATES = {"completed": "完了", "cancelled": "中断", "failed": "失敗", "running": "途中状態"}
_COLUMNS = ("フォルダー名", "作成日時", "種類", "実行", "通知", "全長IR", "標本周波数")


def _cells(row: dict) -> tuple[str, ...]:
    name = Path(row["path"]).name
    if row["issue"]:
        return name, "—", "—", "読込不可", "—", "—", "—"
    # 索引の作成日時はUTC。測定したPCと閲覧中のPCの時差もあり得る。
    try:
        local = datetime.fromisoformat(row["created_at"]).astimezone()
        created = local.strftime("%Y-%m-%d %H:%M:%S")
    except (OSError, ValueError, OverflowError):
        # OSで現地時刻へ変換できない古い日付などは、索引どおりのUTC表記を残す。
        created = row["created_at"]
    return (
        name,
        created,
        _KINDS[row["kind"]],
        _STATES[row["status"]],
        f"{row['warning_count']} 件",
        "あり" if row["has_ir"] else "—",
        f"{row['sample_rate_hz']:g} Hz",
    )


def _search_key(text: str) -> str:
    return unicodedata.normalize("NFKC", text).casefold().replace("/", "-")


def _path_field(title: str) -> QLineEdit:
    # 長いパスでも画面幅を広げず、選択・コピーして確認できるようにする。
    field = QLineEdit()
    field.setAccessibleName(title)
    field.setReadOnly(True)
    return field


class HistoryDialog(QDialog):
    """履歴には一覧用の情報だけを保持し、ファイルや設定を書き換えない。"""

    scan_requested = Signal(str)
    open_requested = Signal(dict)
    compare_requested = Signal(dict, dict)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("PyRIR　測定履歴")
        self.setAccessibleName("測定履歴")
        self.resize(940, 540)
        attach_help(self, "history")
        self._recent: dict[Path, dict] = {}
        self._saved: list[dict] = []
        self._rows: list[dict] = []
        self._pinned: dict | None = None
        self._busy = False
        self._directory = ""
        self._notice = ""

        layout = QVBoxLayout(self)
        self.tabs = QTabBar()
        self.tabs.setAccessibleName("測定履歴の表示範囲")
        self.tabs.addTab("今回開いた結果")
        self.tabs.addTab("保存先から探す")
        self.tabs.setExpanding(False)
        self.tabs.setDrawBase(False)
        self.choose_button = QPushButton("保存先を選ぶ")
        self.refresh_button = QPushButton("更新")
        self.refresh_button.setAccessibleName("選んだ保存先の一覧を更新")
        bar = QHBoxLayout()
        bar.addWidget(self.tabs)
        bar.addStretch()
        bar.addWidget(self.choose_button)
        bar.addWidget(self.refresh_button)
        bar.addWidget(help_button(self, "history"))
        layout.addLayout(bar)

        self.hint = QLabel()
        self.hint.setTextFormat(Qt.TextFormat.PlainText)
        self.hint.setProperty("muted", True)
        self.hint.setWordWrap(True)
        layout.addWidget(self.hint)
        self.search = QLineEdit()
        self.search.setPlaceholderText("フォルダー名、日付、種類、状態などで絞り込み  (Ctrl+F)")
        self.search.setClearButtonEnabled(True)
        self.search.setAccessibleName("履歴を検索")
        label = QLabel("検索")
        label.setBuddy(self.search)
        self.count = QLabel()
        search = QHBoxLayout()
        search.addWidget(label)
        search.addWidget(self.search, 1)
        search.addWidget(self.count)
        layout.addLayout(search)

        self.table = QTableWidget(0, len(_COLUMNS))
        self.table.setAccessibleName("測定履歴　作成日時の新しい順")
        self.table.setHorizontalHeaderLabels(_COLUMNS)
        self.table.horizontalHeaderItem(1).setToolTip("閲覧中のPCの時刻で表示します。")
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setTabKeyNavigation(False)
        self.table.setWordWrap(False)
        self.table.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        self.table.setShowGrid(False)
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(self.fontMetrics().height() + 18)
        header = self.table.horizontalHeader()
        header.setMinimumSectionSize(self.fontMetrics().horizontalAdvance(_COLUMNS[0]) + 20)
        header.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.empty = QLabel()
        self.empty.setTextFormat(Qt.TextFormat.PlainText)
        self.empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty.setWordWrap(True)
        self.view = QStackedWidget()
        self.view.addWidget(self.table)
        self.view.addWidget(self.empty)
        layout.addWidget(self.view, 1)

        self.pin = _path_field("比較用に指定したAの場所")
        self.clear_button = QPushButton("Aを解除")
        self.reference_label = QLabel("比較用 A")
        self.path = _path_field("選択した結果の場所")
        self.path_label = QLabel()
        places = QGridLayout()
        places.setColumnStretch(1, 1)
        places.addWidget(self.reference_label, 0, 0)
        places.addWidget(self.pin, 0, 1)
        places.addWidget(self.clear_button, 0, 2)
        places.addWidget(self.path_label, 1, 0)
        places.addWidget(self.path, 1, 1, 1, 2)
        layout.addLayout(places)
        self.message = QLabel()
        self.message.setTextFormat(Qt.TextFormat.PlainText)
        self.message.setWordWrap(True)
        self.message.setProperty("muted", True)
        layout.addWidget(self.message)
        self.pin_button = QPushButton("Aに指定")
        self.compare_button = QPushButton("Aと比較")
        self.open_button = QPushButton("開く")
        close = QPushButton("閉じる")
        actions = QHBoxLayout()
        actions.addWidget(self.pin_button)
        actions.addWidget(self.compare_button)
        actions.addStretch()
        actions.addWidget(close)
        actions.addWidget(self.open_button)
        layout.addLayout(actions)
        # 検索欄のEnterは一覧への移動。意図せずフォルダー選択や比較を始めない。
        for button in self.findChildren(QPushButton):
            button.setAutoDefault(False)
        self.tabs.currentChanged.connect(self._reload)
        self.choose_button.clicked.connect(self._choose)
        self.refresh_button.clicked.connect(lambda: self._scan(self._directory))
        self.search.textChanged.connect(self._reload)
        self.search.returnPressed.connect(self.table.setFocus)
        self.table.currentCellChanged.connect(self._selection_changed)
        self.table.itemActivated.connect(self._open)
        self.pin_button.clicked.connect(self._pin)
        self.clear_button.clicked.connect(self._clear)
        self.open_button.clicked.connect(self._open)
        self.compare_button.clicked.connect(self._compare)
        close.clicked.connect(self.reject)
        QShortcut(QKeySequence.StandardKey.Find, self).activated.connect(self._focus_search)
        QShortcut(QKeySequence("F1"), self).activated.connect(lambda: show_help(self, "history"))
        self._reload()

    def _focus_search(self) -> None:
        self.search.setFocus()
        self.search.selectAll()

    def _choose(self) -> None:
        folder = QFileDialog.getExistingDirectory(
            self, "測定フォルダーが並ぶ保存先を選択", self._directory
        )
        if folder:
            self._scan(folder)

    def _scan(self, path: str) -> None:
        if self._busy or not path:
            return
        if self._directory != path:
            self.search.clear()
        self._directory = path
        self._saved = []
        self._notice = "保存先を確認しています。"
        self.tabs.setCurrentIndex(1)
        self.set_busy(True)
        self._reload()
        self.scan_requested.emit(path)

    def set_busy(self, busy: bool) -> None:
        # 閉じる操作は残す。閉じた後に一覧が届いても自動で表示し直さない。
        self._busy = busy
        for widget in (self.tabs, self.search, self.table, self.choose_button):
            widget.setEnabled(not busy)
        self._selection_changed()

    def add_result(self, report: dict) -> None:
        row = history_entry(report["path"], report["document"])
        self._recent[Path(row["path"])] = row
        if self.tabs.currentIndex() == 0:
            self._reload()

    def set_reference(self, report: dict | None) -> None:
        """開くたびに結果画面のAを初期値にする。選択中は元のグラフを変更しない。"""
        self._pinned = history_entry(report["path"], report["document"]) if report else None
        self._selection_changed()

    def show_history(self, report: dict) -> None:
        self._directory = report["path"]
        self._saved = report["entries"]
        self._notice = report["notice"]
        with QSignalBlocker(self.tabs):
            self.tabs.setCurrentIndex(1)
        self.set_busy(False)
        self._reload()

    def scan_failed(self, message: str) -> None:
        self._saved = []
        self._notice = "一覧を取得できません。保存先を確認して「更新」を押してください。"
        # 絶対パスを含む長い技術情報でウィンドウが画面からはみ出さないようにする。
        detail = self.fontMetrics().elidedText(
            " ".join(message.split()), Qt.TextElideMode.ElideMiddle, self.width() // 2
        )
        self._notice += "\n" + detail
        self.set_busy(False)
        self._reload()
        self.empty.setToolTip("<qt>" + escape(message) + "</qt>")
        self.empty.setAccessibleDescription(message)

    def _reload(self) -> None:
        saved = self.tabs.currentIndex() == 1
        if saved:
            entries = self._saved
            tip = "保存時の記録です。ファイルは開くときに検査します。"
        else:
            entries = sorted(
                self._recent.values(), key=lambda r: r["created_at"].removesuffix("Z"), reverse=True
            )
            tip = "アプリを閉じるまで、今回開いた結果を作成日時の新しい順に表示します。"
        self.hint.setText(tip + ("　" + self._notice if saved and entries and self._notice else ""))
        terms = _search_key(self.search.text()).split()
        self._rows = []
        with QSignalBlocker(self.table):
            self.table.setRowCount(0)
            for entry in entries:
                cells = _cells(entry)
                warnings = "通知あり" if entry["warning_count"] else ""
                content = _search_key(
                    " ".join((*cells, warnings, entry["path"], entry["session_id"]))
                )
                if not all(term in content for term in terms):
                    continue
                index = len(self._rows)
                self._rows.append(entry)
                self.table.insertRow(index)
                for column, value in enumerate(cells):
                    item = QTableWidgetItem(value)
                    if column == 0:
                        item.setToolTip("<qt>" + escape(entry["path"]) + "</qt>")
                    self.table.setItem(index, column, item)
            if self._rows:
                self.table.setCurrentCell(0, 0)
        self.count.setText(f"{len(self._rows):,} / {len(entries):,} 件")
        self.empty.setToolTip("")
        self.empty.setAccessibleDescription("")
        self.view.setCurrentWidget(self.table if self._rows else self.empty)
        if entries:
            self.empty.setText("検索に一致する結果がありません。キーワードを変えてください。")
        elif saved and self._directory:
            self.empty.setText(self._notice or "この保存先には測定結果がありません。")
        else:
            self.empty.setText("「保存先を選ぶ」で、測定フォルダーが並ぶ場所を選んでください。")
        self._selection_changed()

    def _current(self) -> dict | None:
        index = self.table.currentRow()
        return self._rows[index] if index >= 0 else None

    def _selection_changed(self) -> None:
        row = self._current()
        a = self._pinned
        saved = self.tabs.currentIndex() == 1
        self.refresh_button.setEnabled(not self._busy and saved and bool(self._directory))
        self.path.setText(row["path"] if row else self._directory if saved else "")
        self.path_label.setText("選択中" if row else "保存先")
        self.path_label.setVisible(bool(self.path.text()))
        self.path.setVisible(bool(self.path.text()))
        self.clear_button.setVisible(a is not None)
        self.clear_button.setEnabled(not self._busy)
        self.pin.setVisible(a is not None)
        self.reference_label.setVisible(a is not None)
        self.pin.setText(a["path"] if a else "")
        self.open_button.setText("1件だけ開く" if a else "開く")
        readable = bool(row and not row["issue"])
        comparable = readable and (row["has_raw"] or row["has_ir"])
        same = bool(
            row
            and a
            and (row["session_id"] == a["session_id"] or Path(row["path"]) == Path(a["path"]))
        )
        self.open_button.setEnabled(not self._busy and readable)
        self.pin_button.setEnabled(not self._busy and comparable and not same)
        self.compare_button.setEnabled(not self._busy and comparable and bool(a) and not same)
        # Aと別の波形を選んだ時だけ「Aと比較」を主操作として示す。
        compare = self.compare_button.isEnabled()
        for button, primary in ((self.compare_button, compare), (self.open_button, not compare)):
            if button.property("primary") != primary:
                button.setProperty("primary", primary)
                button.style().unpolish(button)
                button.style().polish(button)
                button.update()
        if row and row["issue"]:
            text = row["issue"]
        elif row and not comparable:
            text = "比較できるのは波形のある結果です。この結果は単独で開けます。"
        elif compare:
            text = "「Aと比較」で、選択中の結果をBとして重ねます。"
        elif a:
            text = "別の結果を選び、「Aと比較」を押してください。"
        else:
            text = "2件を比べるには、最初の結果を選び「Aに指定」を押します。"
        self.message.setText(text)
        self.message.setVisible(row is not None)

    def _pin(self) -> None:
        self._pinned = self._current()
        self._selection_changed()

    def _clear(self) -> None:
        self._pinned = None
        self._selection_changed()

    def _open(self) -> None:
        if self.open_button.isEnabled():
            row = self._current()
            self.accept()
            self.open_requested.emit(row)

    def _compare(self) -> None:
        if self.compare_button.isEnabled():
            a, b = self._pinned, self._current()
            self.accept()
            self.compare_requested.emit(a, b)
