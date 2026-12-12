"""結果の左に常設する測定履歴。波形はチェックした分だけ画面の外で読み込む。"""

import unicodedata
from datetime import datetime
from html import escape
from pathlib import Path

from PySide6.QtCore import QEvent, QSignalBlocker, QSize, Qt, Signal
from PySide6.QtGui import QColor, QIcon, QKeySequence, QPainter, QPixmap, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QSizePolicy,
    QStackedWidget,
    QStyledItemDelegate,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from .common import attach_help, help_button
from .history_data import history_entry

_KINDS = {"measure": "音響測定", "level_check": "レベル確認", "calibrate": "I/O遅延の校正"}
_STATES = {"completed": "完了", "cancelled": "中断", "failed": "失敗", "running": "途中状態"}
_COLORS = ("#08648f", "#ac4913", "#187358", "#854ba5", "#ac3065", "#796300", "#3551af", "#4a5a69")
_CHECKED = Qt.CheckState.Checked
_UNCHECKED = Qt.CheckState.Unchecked


def series_style(index: int) -> tuple[str, str]:
    """チェック順の0始まり。色を再利用しても、記号はA…Z、AA…と区別する。"""
    if index < 0:
        raise ValueError("系列の順番は0以上で指定してください。")
    label = ""
    n = index + 1
    while n:
        n, digit = divmod(n - 1, 26)
        label = chr(65 + digit) + label
    return label, _COLORS[index % len(_COLORS)]


def _search_key(text: str) -> str:
    return unicodedata.normalize("NFKC", text).casefold().replace("/", "-")


def _comparable(row: dict) -> bool:
    return not row["issue"] and (row["has_raw"] or row["has_ir"])


def _describe(row: dict) -> tuple[str, str]:
    """2行目に短い要約を出し、日時や警告の詳細は検索と読み上げにも使う。"""
    if row["issue"]:
        return "読込不可", row["issue"]
    try:
        # 索引はUTC。閲覧しているPCの時刻で表示する。
        local = datetime.fromisoformat(row["created_at"]).astimezone()
        date = local.strftime("%Y-%m-%d %H:%M:%S")
        short = local.strftime("%m/%d")
    except (OSError, ValueError, OverflowError):
        date = short = row["created_at"]
    kind = _KINDS[row["kind"]]
    status = _STATES[row["status"]]
    repeat = row.get("repetitions", 1)
    note = f"{repeat}回平均" if repeat > 1 and row["has_ir"] else ""
    ir = "IRあり" if row["has_ir"] else "IRなし"
    warnings = f"通知あり {row['warning_count']} 件" if row["warning_count"] else "通知なし"
    detail = f"{date}　{kind}　{status}\n{row['sample_rate_hz']:g} Hz　{ir}　{note}　{warnings}"
    tag = note or ("IR" if row["has_ir"] else kind)
    if row["kind"] == "calibrate":
        tag = "校正"
    if row["status"] != "completed":
        tag = status
    if row["warning_count"]:
        tag += "・通知"
    return f"{tag}  {short}", detail


class _CheckColumn(QStyledItemDelegate):
    """狭い履歴でも、左端の列全体をチェックの操作領域にする。"""

    def editorEvent(self, event, model, option, index):
        if (
            event.type() == QEvent.Type.MouseButtonRelease
            and event.button() == Qt.MouseButton.LeftButton
            and index.flags() & Qt.ItemFlag.ItemIsUserCheckable
        ):
            role = Qt.ItemDataRole.CheckStateRole
            state = _UNCHECKED if Qt.CheckState(index.data(role)) == _CHECKED else _CHECKED
            return model.setData(index, state, role)
        return super().editorEvent(event, model, option, index)


class HistoryPanel(QWidget):
    """チェックの順序と数値表・詳細の対象を保持する。検索は表示行だけを絞る。"""

    scan_requested = Signal(str)
    selection_changed = Signal(list, object)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setAccessibleName("測定履歴")
        attach_help(self, "history")
        self._directory = ""
        self._rows: list[dict] = []
        self._terms: list[str] = []
        self._selected: list[int] = []
        self._current: int | None = None
        self._busy = False
        self._notice = ""
        self._icons: dict[int, QIcon] = {}
        self._setup_controls()
        self._setup_table()
        self._filter()
        self.set_busy(False)

    def _setup_controls(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 12, 4, 12)
        layout.setSpacing(8)
        title = QLabel("測定履歴")
        title.setObjectName("preparationTitle")
        self.refresh_button = QPushButton("更新")
        self.refresh_button.setAccessibleName("開いているフォルダを更新")
        bar = QHBoxLayout()
        bar.setSpacing(1)
        bar.addWidget(title)
        bar.addWidget(help_button(self, "history"))
        bar.addStretch()
        bar.addWidget(self.refresh_button)
        layout.addLayout(bar)
        self.choose_button = QPushButton("フォルダを開く")
        self.choose_button.setProperty("primary", True)
        attach_help(self.choose_button, "open-result")
        layout.addWidget(self.choose_button)
        self.path = QLabel()
        self.path.setTextFormat(Qt.TextFormat.PlainText)
        self.path.setProperty("muted", True)
        self.path.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.path.hide()
        layout.addWidget(self.path)
        self.search = QLineEdit()
        self.search.setPlaceholderText("検索  (Ctrl+F)")
        self.search.setClearButtonEnabled(True)
        self.search.setAccessibleName("履歴を検索")
        layout.addWidget(self.search)
        self.hint = QLabel(
            '<p style="line-height:130%">チェックで重ねて表示。<br>未選択の名前で単独表示。</p>'
        )
        self.hint.setWordWrap(True)
        self.hint.setProperty("muted", True)
        layout.addWidget(self.hint)
        self.count = QLabel()
        self.count.setWordWrap(True)
        self.count.setText("選択 0件")
        self.clear_button = QPushButton("全解除")
        self.clear_button.setAccessibleName("履歴のチェックをすべて外す")
        actions = QHBoxLayout()
        actions.addWidget(self.count, 1)
        actions.addWidget(self.clear_button)
        layout.addLayout(actions)
        self.message = QLabel()
        self.message.setTextFormat(Qt.TextFormat.PlainText)
        self.message.setWordWrap(True)
        self.message.setProperty("attention", True)
        self.message.hide()
        layout.addWidget(self.message)

        self.choose_button.clicked.connect(self._choose)
        self.refresh_button.clicked.connect(lambda: self._scan(self._directory))
        self.clear_button.clicked.connect(lambda: self._select([], None))
        self.search.textChanged.connect(self._filter)
        self.search.returnPressed.connect(self._focus_table)
        QShortcut(QKeySequence.StandardKey.Find, self).activated.connect(self.focus_search)

    def _setup_table(self) -> None:
        self.table = QTableWidget(0, 2)
        self.table.setAccessibleName("測定履歴　新しい順。スペースでチェック、Enterで名前を選択")
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setTabKeyNavigation(False)
        self.table.setWordWrap(False)
        self.table.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        self.table.setShowGrid(False)
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(2 * self.fontMetrics().height() + 18)
        header = self.table.horizontalHeader()
        header.hide()
        header.setMinimumSectionSize(20)
        self.table.setColumnWidth(0, 28)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.table.setItemDelegateForColumn(0, _CheckColumn(self.table))
        self._badge_size = max(24, self.fontMetrics().horizontalAdvance("AA") + 6)
        self.table.setIconSize(QSize(self._badge_size, self._badge_size))
        self.table.cellClicked.connect(self._click)
        self.table.itemChanged.connect(self._toggle)
        for key in (Qt.Key.Key_Enter, Qt.Key.Key_Return, Qt.Key.Key_Space):
            shortcut = QShortcut(QKeySequence(key), self.table)
            shortcut.setContext(Qt.ShortcutContext.WidgetShortcut)
            shortcut.activated.connect(lambda key=key: self._keyboard(key))
        self.empty = QLabel()
        self.empty.setTextFormat(Qt.TextFormat.PlainText)
        self.empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty.setWordWrap(True)
        self.view = QStackedWidget()
        self.view.addWidget(self.table)
        self.view.addWidget(self.empty)
        self.layout().addWidget(self.view, 1)

    def _badge(self, index: int) -> QIcon:
        if index not in self._icons:
            text, color = series_style(index)
            side, ratio = self._badge_size, self.devicePixelRatioF()
            pixmap = QPixmap(round(side * ratio), round(side * ratio))
            pixmap.setDevicePixelRatio(ratio)
            pixmap.fill(Qt.GlobalColor.transparent)
            with QPainter(pixmap) as painter:
                painter.setRenderHint(QPainter.RenderHint.Antialiasing)
                painter.setPen(Qt.GlobalColor.white)
                painter.setBrush(QColor(color))
                painter.drawRoundedRect(1, 1, side - 2, side - 2, 5, 5)
                font = self.font()
                font.setBold(True)
                font.setPixelSize(round(side * (0.35 if len(text) > 2 else 0.55)))
                painter.setFont(font)
                painter.drawText(0, 0, side, side, Qt.AlignmentFlag.AlignCenter, text)
            icon = QIcon(pixmap)
            icon.addPixmap(pixmap, QIcon.Mode.Selected)
            self._icons[index] = icon
        return self._icons[index]

    def focus_search(self) -> None:
        self.search.setFocus()
        self.search.selectAll()

    def _focus_table(self) -> None:
        if self.view.currentWidget() is self.table:
            self.table.setFocus()
            if self.table.currentRow() < 0 or self.table.isRowHidden(self.table.currentRow()):
                for i in range(self.table.rowCount()):
                    if not self.table.isRowHidden(i):
                        self.table.setCurrentCell(i, 1)
                        break

    def _choose(self) -> None:
        folder = QFileDialog.getExistingDirectory(
            self, "測定を保存したフォルダを選択", self._directory
        )
        if folder:
            self._scan(folder)

    def _scan(self, path: str) -> None:
        if not self._busy and path:
            self.set_busy(True)
            self._message("一覧を確認しています。")
            self.scan_requested.emit(path)

    def set_busy(self, busy: bool) -> None:
        self._busy = busy
        for widget in (self.search, self.table, self.choose_button):
            widget.setEnabled(not busy)
        self.refresh_button.setEnabled(not busy and bool(self._directory))
        self.clear_button.setEnabled(not busy and bool(self._selected))

    def scan_failed(self, message: str) -> None:
        self.set_busy(False)
        self._message("一覧を取得できません。フォルダを確認してください。", message)

    def _message(self, message: str, detail: str = "") -> None:
        self.message.setText(message)
        self.message.setVisible(bool(message))
        self.message.setToolTip("<qt>" + escape(detail or message) + "</qt>")
        self.message.setAccessibleDescription(detail or message)

    def add_result(self, report: dict) -> None:
        """測定直後の新しい結果を、同じ場所の履歴に追加して開く。"""
        entry = history_entry(report["path"], report["document"])
        parent = Path(entry["path"]).parent
        rows = [entry]
        notice = ""
        if Path(self._directory) == parent:
            rows.extend(row for row in self._rows if Path(row["path"]) != Path(entry["path"]))
            notice = self._notice
        rows.sort(key=lambda r: r["created_at"].removesuffix("Z"), reverse=True)
        self.show_history(
            {"path": str(parent), "entries": rows, "focus_path": entry["path"], "notice": notice}
        )

    def show_history(self, report: dict) -> None:
        """更新時は同じパス・同じ識別子のチェックだけを復元する。"""
        same = self._directory and Path(self._directory) == Path(report["path"])
        focus = report.get("focus_path")
        previous = self.checked_rows()
        current = self.current_entry()
        if not same or focus:
            self.search.clear()
        self._directory = report["path"]
        self._notice = report.get("notice", "")
        self.path.setToolTip("<qt>" + escape(self._directory) + "</qt>")
        self.path.setAccessibleDescription(self._directory)
        self.path.show()
        self._update_path()
        self._rows = report["entries"]
        self._selected, self._current = [], None
        self._populate()
        self.set_busy(False)
        if focus:
            i = next((i for i, r in enumerate(self._rows) if Path(r["path"]) == Path(focus)), None)
            if i is not None and not self._rows[i]["issue"]:
                self._select([i], i)
            else:
                self._select([], None)
                self._message("指定した測定を開けません。")
        elif same:

            def key(row):
                return Path(row["path"]), row["session_id"], row["kind"]

            lookup = {key(row): i for i, row in enumerate(self._rows) if not row["issue"]}
            indices = [lookup[key(row)] for row in previous if key(row) in lookup]
            self._select(indices, lookup.get(key(current)) if current else None)
        else:
            first = next((i for i, r in enumerate(self._rows) if _comparable(r)), None)
            self._select([first] if first is not None else [], first)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._update_path()

    def _update_path(self) -> None:
        self.path.setText(
            self.path.fontMetrics().elidedText(
                self._directory,
                Qt.TextElideMode.ElideLeft,
                self.layout().contentsRect().width(),
            )
        )

    def _populate(self) -> None:
        with QSignalBlocker(self.table):
            self.table.setRowCount(0)
            self.table.setRowCount(len(self._rows))
            self._terms = []
            for i, row in enumerate(self._rows):
                name = Path(row["path"]).name
                short, detail = _describe(row)
                tooltip = (
                    "<qt>" + escape(row["path"] + "\n" + detail).replace("\n", "<br>") + "</qt>"
                )
                check = QTableWidgetItem()
                label = QTableWidgetItem(f"{name}\n{short}")
                for item in (check, label):
                    # QTableWidgetItemの既定値にはチェック可も含まれる。波形のある行の左列だけに許可。
                    item.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
                    item.setToolTip(tooltip)
                    item.setData(Qt.ItemDataRole.AccessibleTextRole, name + "　" + detail)
                    if row["issue"]:
                        item.setFlags(Qt.ItemFlag.NoItemFlags)
                if _comparable(row):
                    check.setFlags(check.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                    check.setCheckState(_UNCHECKED)
                self.table.setItem(i, 0, check)
                self.table.setItem(i, 1, label)
                self._terms.append(
                    _search_key(" ".join([name, detail, row["path"], row["session_id"]]))
                )
        self._filter()

    def _filter(self) -> None:
        terms = _search_key(self.search.text()).split()
        found = 0
        for i, text in enumerate(self._terms):
            hidden = not all(term in text for term in terms)
            self.table.setRowHidden(i, hidden)
            found += int(not hidden)
        self.view.setCurrentWidget(self.table if found else self.empty)
        if self._rows:
            self.empty.setText("検索に一致する結果がありません。")
        elif self._directory:
            self.empty.setText("このフォルダに測定結果はありません。")
        else:
            self.empty.setText("「フォルダを開く」で\n測定を保存した場所を\n選んでください。")

    def checked_rows(self) -> list[dict]:
        return [self._rows[i] for i in self._selected]

    def current_entry(self) -> dict | None:
        return self._rows[self._current] if self._current is not None else None

    def _keyboard(self, key: Qt.Key) -> None:
        row = self.table.currentRow()
        if row < 0 or self.table.isRowHidden(row):
            return
        if key == Qt.Key.Key_Space:
            if _comparable(self._rows[row]):
                item = self.table.item(row, 0)
                item.setCheckState(_UNCHECKED if item.checkState() == _CHECKED else _CHECKED)
        else:
            self._click(row, 1)

    def _click(self, row: int, column: int) -> None:
        entry = self._rows[row]
        # 校正など波形のない行は、チェック欄に相当する部分も含めて詳細を開く。
        if not entry["issue"] and (column == 1 or not _comparable(entry)):
            self._select(self._selected if row in self._selected else [row], row)

    def _toggle(self, item: QTableWidgetItem) -> None:
        if item.column() != 0:
            return
        row = item.row()
        entry = self._rows[row]
        if not _comparable(entry):
            return
        indices = [i for i in self._selected if i != row and _comparable(self._rows[i])]
        if item.checkState() == _CHECKED:
            if any(self._rows[i]["session_id"] == entry["session_id"] for i in indices):
                with QSignalBlocker(self.table):
                    item.setCheckState(_UNCHECKED)
                    if self._current is not None:
                        self.table.setCurrentCell(self._current, 1)
                self._message("同じ測定が既に選択されています。")
                return
            self._select(indices + [row], row)
        else:
            self._select(indices, self._current if row != self._current else None)

    def _select(self, indices: list[int], current: int | None) -> None:
        previous = {row: i for i, row in enumerate(self._selected)}
        selected = {row: i for i, row in enumerate(indices)}
        if current is None and indices:
            current = indices[-1]
        self._selected = indices
        self._current = current
        self._message(self._notice)
        with QSignalBlocker(self.table):
            for row in previous.keys() | selected.keys():
                if previous.get(row) == selected.get(row):
                    continue
                if _comparable(self._rows[row]):
                    checked = row in selected
                    self.table.item(row, 0).setCheckState(_CHECKED if checked else _UNCHECKED)
                    self.table.item(row, 1).setIcon(
                        self._badge(selected[row]) if checked else QIcon()
                    )
            if current is None:
                self.table.clearSelection()
            elif not self.table.isRowHidden(current):
                self.table.setCurrentCell(current, 1)
        if current is not None and len(indices) > 1:
            self.count.setText(f"{len(indices)}件　詳細 {series_style(selected[current])[0]}")
        else:
            self.count.setText(f"選択 {len(indices)}件")
        self.clear_button.setEnabled(not self._busy and bool(indices))
        self.selection_changed.emit(self.checked_rows(), self.current_entry())
