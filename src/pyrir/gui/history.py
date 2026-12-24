"""開閉できる測定データ一覧。選んだ波形だけを別スレッドで読み込む。"""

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
    QPushButton,
    QStyledItemDelegate,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ._result_messages import OPERATION_LABELS, state_text
from .common import attach_help, help_button
from .history_data import history_entry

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


def _comparable(row: dict) -> bool:
    return not row["issue"] and (row["has_raw"] or row["has_ir"])


def _describe(row: dict) -> tuple[str, str]:
    """2行目は短い要約にとどめ、日時や警告の詳細はツールチップと読み上げに使う。"""
    if row["issue"]:
        return "開けません", row["issue"]
    try:
        # 索引はUTC。閲覧しているPCの時刻で表示する。
        local = datetime.fromisoformat(row["created_at"]).astimezone()
        date = local.strftime("%Y-%m-%d %H:%M:%S")
        short = local.strftime("%m/%d")
    except (OSError, ValueError, OverflowError):
        date = short = row["created_at"]
    kind = OPERATION_LABELS[row["kind"]]
    status = state_text(row["status"])
    repeat = row.get("repetitions", 1)
    note = f"{repeat}回平均" if repeat > 1 and row["has_ir"] else ""
    ir = "IRあり" if row["has_ir"] else "IRなし"
    warnings = f"通知あり {row['warning_count']} 件" if row["warning_count"] else "通知なし"
    detail = f"{date}　{kind}　{status}\n{row['sample_rate_hz']:g} Hz　{ir}　{note}　{warnings}"
    tag = note or ("IR" if row["has_ir"] else kind)
    if row["status"] != "completed":
        tag = status
    if row["warning_count"]:
        tag += "・通知"
    # 通知と平均回数を優先し、短い日付の途中で省略符号が入るのを避ける。
    return (tag if len(tag) > 4 else f"{tag} {short}"), detail


class _CheckColumn(QStyledItemDelegate):
    """一覧の幅が狭くても、左端の列全体をチェックの操作領域にする。"""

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
    """チェックの順序と数値表・詳細の対象を保持する。"""

    scan_requested = Signal(str)
    details_requested = Signal()
    selection_changed = Signal(list, object)
    delays_changed = Signal(list)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("measurementList")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setAccessibleName("測定データ一覧")
        attach_help(self, "history")
        self._directory = ""
        self._rows: list[dict] = []
        self._selected: list[int] = []
        self._single = False
        self._compare_names = False
        self._comparison: tuple[list[int], int | None] | None = None
        self._current: int | None = None
        self._busy = False
        self._notice = ""
        self._icons: dict[int, QIcon] = {}
        self._setup_controls()
        self._setup_table()
        self.set_busy(False)

    def _setup_controls(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 12, 10, 12)
        layout.setSpacing(8)
        title = QLabel("測定データ一覧")
        title.setObjectName("preparationTitle")
        guide = help_button(self, "history")
        # 高コントラストでOS標準のボタン幅に戻っても、見出しを1行で読めるようにする。
        guide.setMaximumWidth(max(28, 2 * self.fontMetrics().height()))
        self.refresh_button = QPushButton("更新")
        self.refresh_button.setAccessibleName("開いているフォルダを更新")
        attach_help(self.refresh_button, "history-refresh")
        bar = QHBoxLayout()
        bar.setSpacing(2)
        bar.addWidget(title)
        bar.addWidget(guide)
        bar.addStretch()
        bar.addWidget(self.refresh_button)
        layout.addLayout(bar)
        self.choose_button = QPushButton("フォルダを開く")
        self.choose_button.setProperty("primary", True)
        attach_help(self.choose_button, "open-result")
        layout.addWidget(self.choose_button)
        self.compare_hint = QLabel(
            "名前を押して比較に追加します。チェックを外すと比較から外れます。"
        )
        self.compare_hint.setWordWrap(True)
        self.compare_hint.setProperty("muted", True)
        self.compare_hint.hide()
        layout.addWidget(self.compare_hint)
        self.message = QLabel()
        self.message.setTextFormat(Qt.TextFormat.PlainText)
        self.message.setWordWrap(True)
        self.message.setProperty("attention", True)
        self.message.hide()
        layout.addWidget(self.message)

        self.choose_button.clicked.connect(self._choose)
        self.refresh_button.clicked.connect(lambda: self._scan(self._directory))

    def _setup_table(self) -> None:
        self.table = QTableWidget(0, 2)
        self.table.setAccessibleName("測定データ一覧")
        self.table.setAccessibleDescription("新しい順。スペースでチェック、Enterで名前を選択")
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
        self.layout().addWidget(self.table, 1)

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

    def focus_list(self) -> None:
        """Ctrl+Hで一覧に移る。開けるデータがなければフォルダの選択に移る。"""
        row = self.table.currentRow()
        if row < 0 or self._rows[row]["issue"]:
            row = next((i for i, entry in enumerate(self._rows) if not entry["issue"]), -1)
        if row < 0:
            self.choose_button.setFocus()
            return
        self.table.setFocus()
        self.table.setCurrentCell(row, 1)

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
        self.table.setEnabled(not busy)
        self.choose_button.setEnabled(not busy)
        self.refresh_button.setEnabled(not busy and bool(self._directory))

    def scan_failed(self, message: str) -> None:
        self.set_busy(False)
        self._message("一覧を取得できません。フォルダを確認してください。", message)

    def _message(self, message: str, detail: str = "") -> None:
        self.message.setText(message)
        self.message.setVisible(bool(message))
        self.message.setToolTip("<qt>" + escape(detail or message) + "</qt>")
        self.message.setAccessibleDescription(detail or message)

    def add_result(self, report: dict) -> None:
        """測定直後の新しい結果を、同じ場所の一覧に追加して開く。"""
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
        self.set_single(False)
        same = self._directory and Path(self._directory) == Path(report["path"])
        focus = report.get("focus_path")
        if not same or focus:
            self._compare_names = False
            self.compare_hint.hide()
        previous = self.checked_rows()
        current = self.current_entry()
        self._directory = report["path"]
        self._notice = report.get("notice", "")
        self._rows = report["entries"]
        self.delays_changed.emit(
            [
                row
                for row in self._rows
                if row["kind"] == "calibrate" and row["status"] == "completed" and not row["issue"]
            ]
        )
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
        elif not self._rows:
            self._select([], None)
            self._message(self._notice or "このフォルダに測定データはありません。")
        elif same:

            def key(row):
                return Path(row["path"]), row["session_id"], row["kind"]

            lookup = {key(row): i for i, row in enumerate(self._rows) if not row["issue"]}
            indices = [lookup[key(row)] for row in previous if key(row) in lookup]
            self._select(indices, lookup.get(key(current)) if current else None)
        else:
            first = next((i for i, r in enumerate(self._rows) if _comparable(r)), None)
            self._select([first] if first is not None else [], first)

    def _populate(self) -> None:
        with QSignalBlocker(self.table):
            self.table.setRowCount(0)
            self.table.setRowCount(len(self._rows))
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

    def checked_rows(self) -> list[dict]:
        return [self._rows[i] for i in self._selected]

    def focus_checked(self, path: str) -> None:
        """範囲を調整する測定と一覧の強調をそろえ、比較順は保つ。"""
        for row in self._selected:
            if Path(self._rows[row]["path"]) == Path(path):
                if row != self._current:
                    self._select(self._selected, row)
                return

    def set_single(self, enabled: bool) -> None:
        """スペクトログラムと全長との比較ではAだけを選び、元のチェック順で復元する。"""
        if enabled == self._single:
            return
        self._single = enabled
        self.compare_hint.setVisible(self._compare_names and not enabled)
        if enabled and len(self._selected) > 1:
            self._comparison = (self._selected.copy(), self._current)
            first = self._selected[0]
            self._select([first], first)
        elif not enabled and self._comparison is not None:
            indices, current = self._comparison
            self._comparison = None
            self._select(indices, current)

    def current_entry(self) -> dict | None:
        return self._rows[self._current] if self._current is not None else None

    def _keyboard(self, key: Qt.Key) -> None:
        row = self.table.currentRow()
        if row < 0:
            return
        if key == Qt.Key.Key_Space:
            if _comparable(self._rows[row]):
                item = self.table.item(row, 0)
                item.setCheckState(_UNCHECKED if item.checkState() == _CHECKED else _CHECKED)
        else:
            self._click(row, 1)

    @property
    def comparison_active(self) -> bool:
        return self._compare_names or len(self._selected) > 1 or self._comparison is not None

    def set_comparison(self, enabled: bool) -> None:
        """比較ボタンで開いたときは、名前を押しても既存の系列を消さない。"""
        self._compare_names = enabled
        self.compare_hint.setVisible(enabled and not self._single)
        if not enabled and self._current is not None and len(self._selected) > 1:
            self._select([self._current], self._current)

    def _click(self, row: int, column: int) -> None:
        entry = self._rows[row]
        # I/O遅延測定など波形のない行は、チェック欄に相当する部分も含めて詳細を開く。
        if not entry["issue"] and (column == 1 or not _comparable(entry)):
            if self._single and not _comparable(entry):
                self.details_requested.emit()
            if (
                self._compare_names
                and not self._single
                and _comparable(entry)
                and row not in self._selected
            ):
                self.table.item(row, 0).setCheckState(_CHECKED)
                return
            self._select(self._selected if row in self._selected else [row], row)

    def _toggle(self, item: QTableWidgetItem) -> None:
        if item.column() != 0:
            return
        row = item.row()
        entry = self._rows[row]
        if not _comparable(entry):
            return
        if self._single:
            # 単独表示ではチェックをラジオボタンと同じ動作にする。
            if row in self._selected:
                with QSignalBlocker(self.table):
                    item.setCheckState(_CHECKED)
            else:
                self._select([row], row)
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
            else:
                self.table.setCurrentCell(current, 1)
        self.selection_changed.emit(self.checked_rows(), self.current_entry())
