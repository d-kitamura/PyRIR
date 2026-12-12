"""読込検査を通った2件の記録から、設定と録音結果の表示上の違いを示す。"""

from dataclasses import dataclass
from html import escape

from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ._phase import phase_reference
from .common import attach_help, help_button

_RUN = {"completed": "完了", "cancelled": "中断", "failed": "失敗", "running": "途中状態"}
_SETUP = {
    "placement": "音響配置メモ",
    "routing": "機器の配線メモ",
    "driver": "ドライバ名",
    "driver_version": "ドライバ版",
    "driver_buffer": "バッファのメモ",
    "input_mode": "入力モード",
    "input_gain": "入力ゲインのメモ",
    "output_gain": "出力ゲインのメモ",
    "dsp": "DSPの設定",
    "connection_id": "接続・起動識別子",
}


@dataclass(frozen=True)
class _Missing:
    """未取得や評価不能の理由が同じでも、測定値の一致には数えない。"""

    reason: str = "記録なし"


def _level(levels: dict | None, key: str) -> str | _Missing:
    if not levels:
        return _Missing()
    if levels["state"] == "zero":
        return "−∞ dBFS（全ゼロ）"
    if levels["state"] == "finite":
        return f"{levels[key]:.3f} dBFS"
    return _Missing(
        {"missing": "未取得", "empty": "0標本", "nonfinite": "非有限標本あり"}[levels["state"]]
    )


def _delay(doc: dict) -> str | _Missing:
    # 保存された補正の成立と、今の位相グラフで補正を表示中かどうかは別。
    if doc["mode"] == "level_check":
        return "対象外"
    if "calibration_selection" not in doc:
        return _Missing()
    if not doc["calibration_selection"]:
        return "校正未選択"
    if not doc.get("delay_analysis"):
        return _Missing("校正を選択・補正結果なし")
    reference = phase_reference(doc)
    return f"暫定補正　{reference}" if reference else "補正不成立"


def _fields(report: dict) -> dict[str, str | _Missing]:
    doc = report["document"]
    settings = doc["settings"]
    sweep = settings["measurement"]
    route = settings["selection"]
    block = settings["acquisition"]["blocksize"]
    latency = settings["acquisition"]["latency"]
    levels = doc["levels"]["input"]
    quality = doc.get("quality_diagnostics")
    clipping = _Missing()
    if quality:
        clip = quality["clipping"]
        clipping = f"{clip['count']} 標本" if clip["state"] == "available" else _Missing("評価不可")

    # 設定は末尾の .0 だけを省き、桁を丸めた結果で異なる設定を同じに見せない。
    values = {key: str(value).removesuffix(".0") for key, value in sweep.items()}
    fields = {
        "種類": "音響測定" if report["kind"] == "measure" else "単発レベル確認",
        "実行状態": _RUN[doc["status"]],
        "録音": {"valid": "有効", "invalid": "無効"}.get(doc["acquisition_status"], _Missing()),
        "全長IR": "保存済み" if doc["response_record_id"] else "保存なし",
        "サンプルレート": f"{values['sample_rate_hz']} Hz",
        "出力レベルの設定": f"{values['output_level_dbfs']} dBFS",
        "録音のピーク": _level(levels, "peak_dbfs"),
        "録音のRMS": _level(levels, "rms_dbfs"),
        "クリップ候補": clipping,
        "録音品質の通知": f"{len(quality['warnings'])} 件" if quality else _Missing(),
        "I/O遅延（保存時）": _delay(doc),
        "録音の標本数": f"{doc['captured_samples']:,} 標本",
        "スイープ範囲": f"{values['start_frequency_hz']} ～ {values['stop_frequency_hz']} Hz",
        "評価帯域": f"{values['passband_start_hz']} ～ {values['passband_stop_hz']} Hz",
        "スイープ時間": f"{values['sweep_duration_s']} 秒",
        "再生前の無音": f"{values['pre_silence_s']} 秒",
        "再生後の録音": f"{values['post_silence_s']} 秒",
        "フェードイン": f"{values['fade_in_s']} 秒",
        "フェードアウト": f"{values['fade_out_s']} 秒",
        "ホストAPI番号": str(route["host_api"]),
        "入力": f"ID {route['input_device']}　ch {route['input_channel']}",
        "出力": f"ID {route['output_device']}　ch {route['output_channel']}",
        "要求ブロック長": f"{block} フレーム" if block else "自動",
        "希望レイテンシ": latency if isinstance(latency, str) else f"{latency} 秒",
        "開く入力ch数": str(route["input_stream_channels"] or "自動"),
        "開く出力ch数": str(route["output_stream_channels"] or "自動"),
    }
    if inverse := settings["inverse"]:
        fields["正則化係数 α"] = str(inverse["regularization_alpha"])
    if route["wasapi_mode"]:
        fields["WASAPIモード"] = {"exclusive": "排他", "shared": "共有"}[route["wasapi_mode"]]
    if selected := doc.get("calibration_selection"):
        # 記録IDは別の保存先で重複し得るので、参照元のIDと対にする。
        fields["校正の参照元"] = f"{selected['source_bundle_id']} ／ {selected['record_id']}"
    setup = doc["setup"] or {}
    for key, label in _SETUP.items():
        if setup.get(key):
            fields[label] = setup[key]
    return fields


class ComparisonPanel(QWidget):
    """親画面のグラフを変更せず、AとBの記録をキーボードでも見比べられる表。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        attach_help(self, "compare-conditions")
        self.summary = QLabel()
        self.summary.setWordWrap(True)
        self.filter = QCheckBox("違い・不明のみ")
        self.filter.toggled.connect(self._filter_rows)
        header = QHBoxLayout()
        header.addWidget(self.summary, 1)
        header.addWidget(self.filter)
        header.addWidget(help_button(self, "compare-conditions"))

        self.table = QTableWidget(0, 4)
        self.table.setAccessibleName("測定条件と録音結果の比較")
        self.table.setHorizontalHeaderLabels(["項目", "A（比較用）", "B（表示中）", "表示値"])
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.table.setTabKeyNavigation(False)
        self.table.setAlternatingRowColors(True)
        self.table.setWordWrap(False)
        self.table.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        self.table.verticalHeader().hide()
        columns = self.table.horizontalHeader()
        columns.setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        for column in (0, 3):
            columns.setSectionResizeMode(column, QHeaderView.ResizeMode.ResizeToContents)

        # 長い保存先や機器のメモで列幅を広げず、選択セルの全文をコピーできるようにする。
        self.value = QLineEdit()
        self.value.setReadOnly(True)
        self.value.setAccessibleName("選択したセルの全文")
        self.table.currentItemChanged.connect(self._show_value)
        footer = QHBoxLayout()
        footer.addWidget(QLabel("選択した値"))
        footer.addWidget(self.value, 1)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 4, 0, 0)
        layout.addLayout(header)
        layout.addWidget(self.table, 1)
        layout.addLayout(footer)

    def _show_value(self, item: QTableWidgetItem | None) -> None:
        text = item.text() if item else ""
        self.value.setMaxLength(max(1, 2 * len(text)))  # Qtの文字数はUTF-16の符号単位
        self.value.setText(text)
        self.value.setCursorPosition(0)

    def clear(self) -> None:
        self.table.setRowCount(0)
        self.value.clear()
        self.summary.clear()
        with QSignalBlocker(self.filter):
            self.filter.setChecked(False)

    def show_pair(self, first_report: dict, second_report: dict) -> None:
        self.clear()
        first, second = _fields(first_report), _fields(second_report)
        # 同じ機器番号でも再接続後に指す機器が変わり得る。比較は表示した値に限る。
        different = unknown = 0
        self._add("保存先", first_report["path"], second_report["path"], "—")
        for label in first | second:
            a, b = first.get(label, _Missing()), second.get(label, _Missing())
            if isinstance(a, _Missing) or isinstance(b, _Missing):
                status = "不明"
                unknown += 1
            elif a != b:
                status = "異なる"
                different += 1
            else:
                status = "同じ"
            self._add(label, a, b, status)
        self.summary.setText(f"表示値が異なる項目 {different} 件　不明 {unknown} 件")
        self.filter.setEnabled(bool(different or unknown))
        self.table.setCurrentCell(0, 1)
        self.table.scrollToTop()

    def _add(self, label: str, a: str | _Missing, b: str | _Missing, status: str) -> None:
        row = self.table.rowCount()
        self.table.insertRow(row)
        for column, value in enumerate((label, a, b, status)):
            text = value.reason if isinstance(value, _Missing) else value
            item = QTableWidgetItem(text)
            item.setToolTip(f"<qt>{escape(text)}</qt>")
            if column == 3:
                item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                if status == "異なる":
                    font = item.font()
                    font.setBold(True)
                    item.setFont(font)
            self.table.setItem(row, column, item)

    def _filter_rows(self, checked: bool) -> None:
        # 保存先はA/Bの識別用。条件を絞っても両方の場所を確認できるよう残す。
        for row in range(self.table.rowCount()):
            self.table.setRowHidden(row, checked and self.table.item(row, 3).text() == "同じ")
        if self.table.isRowHidden(self.table.currentRow()):
            self.table.setCurrentCell(0, 1)
        self.table.scrollToTop()
