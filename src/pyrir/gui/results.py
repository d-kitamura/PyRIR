"""読込検査済みの測定・校正を表示する。図と数値表は同じ表示点を使う。"""

from dataclasses import dataclass
from html import escape
from pathlib import Path

from matplotlib import get_data_path
from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg
from matplotlib.figure import Figure
from matplotlib.font_manager import FontProperties
from matplotlib.ticker import NullFormatter, StrMethodFormatter
from PySide6.QtCore import QAbstractTableModel, QSignalBlocker, QSize, Qt, Signal
from PySide6.QtGui import (
    QFont,
    QFontDatabase,
    QFontMetricsF,
    QTextBlockFormat,
    QTextCharFormat,
    QTextCursor,
)
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QScrollArea,
    QTableView,
    QTabWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from ._comparison import ComparisonPanel
from ._phase import PhaseControl, phase_reference
from .common import attach_help, plot_font_path

_PLOTS = {
    "raw": ("原録音", "録音開始からの時間 [s]", "録音入力 [FS]"),
    "ir": ("全長インパルス応答", "未補正ラグ [s]", "相対IR係数"),
    "magnitude": ("振幅応答", "周波数 [Hz]", "振幅 [dB re 1]"),
    "phase": ("位相応答", "周波数 [Hz]", "未補正の位相 [°]"),
    "phase_corrected": ("補正後の位相", "周波数 [Hz]", "暫定補正後の位相 [°]"),
}
_PHASES = ("phase", "phase_corrected")
_SPECTRA = ("magnitude", *_PHASES)
_OPERATIONS = {"measure": "音響測定", "level_check": "単発レベル確認", "calibrate": "I/O遅延の校正"}
_KEPT_LABEL = "A（比較用）"
_CURRENT_LABEL = "B（表示中）"
_NUMERIC_ALIGNMENT = Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
_STATES = {
    "completed": "完了",
    "cancelled": "中断",
    "failed": "失敗",
    "running": "途中状態",
    "valid": "有効",
    "invalid": "無効",
    "unknown": "不明",
    "empty": "0標本",
    "nonfinite": "非有限標本あり",
    "missing": "未取得",
    "stable_provisional": "暫定安定",
    "unstable": "不安定",
    "insufficient_count": "回数不足",
    "additional_trials_required": "追加の試行が必要",
    "representative_candidate": "代表候補あり",
    "rejected": "代表候補なし",
}


def _state(value):
    return "記録なし" if value is None else _STATES.get(value, value)


def _correction_state(doc):
    """校正を選んだだけでは、保存結果に補正が適用されたとは限らない。"""
    if doc.get("delay_analysis"):
        if doc["delay_analysis"]["status"] == "applied":
            return "主ピークの時間にI/O遅延の暫定補正を適用済み"
        return "校正を選択・I/O遅延の補正は不成立"
    if doc.get("calibration_selection"):
        return "校正を選択・補正結果なし"
    if "calibration_selection" not in doc:
        return "I/O遅延の補正記録なし"
    return "I/O遅延の補正なし（校正未選択）"


def _delay(samples, seconds):
    if samples is None or seconds is None:
        return "未確定"
    return f"{samples:.6f} 標本 ／ {seconds * 1000:.6f} ms"


def _level(levels):
    if not levels:
        return "記録なし"
    if levels["state"] == "zero":
        return "−∞ dBFS（全ゼロ）"
    if levels["state"] == "finite":
        return f"peak {levels['peak_dbfs']:.3f} dBFS ／ RMS {levels['rms_dbfs']:.3f} dBFS"
    return _state(levels["state"])


def _message(item):
    if isinstance(item, str):
        return item
    return "　".join(
        str(item[key]) for key in ("bundle_path", "artifact_id", "code", "message") if item.get(key)
    ) or str(item)


def _recording_quality(report):
    doc = report["document"]
    lines = [
        f"原録音　{doc['captured_samples']} 標本",
        f"録音入力　{_level(doc['levels']['input'])}",
        f"計画出力　{_level(doc['levels']['output'])}",
    ]
    if report["offset_samples"] is not None:
        lines.append(f"全長IRのラグ0　配列添字 {report['offset_samples']}（0始まり）")
    quality = doc.get("quality_diagnostics")
    if quality:
        clip = quality["clipping"]
        if clip["state"] == "available":
            text = f"クリップ候補　{clip['count']} 標本"
            if clip["count"]:
                text += f"（最初の添字 {clip['first_index']}、最長連続 {clip['longest_run']} 標本）"
            lines.append(text)
        else:
            lines.append("クリップ候補　評価できません")
        for key, name in (("pre", "先頭の無音区間"), ("tail", "末尾の無音区間")):
            win = quality["windows"][key]
            if win["state"] == "available":
                lines.append(
                    f"{name} [{win['start_sample']}, {win['stop_sample']}) 標本　"
                    + _level(win["levels"])
                )
            else:
                lines.append(f"{name}　評価できません　" + ", ".join(win["reasons"]))
    else:
        lines.append("品質診断　記録なし")
    return lines


def _delay_details(doc):
    selected = doc.get("calibration_selection")
    delay = doc.get("delay_analysis")
    selection_text = "未選択" if "calibration_selection" in doc else "記録なし"
    lines = ["I/O遅延参照　" + (selected["record_id"] if selected else selection_text)]
    if delay:
        estimate = delay["estimate"]
        if estimate:
            lines.append(
                "指定範囲の主ピーク　" + _delay(estimate["lag_samples"], estimate["delay_s"])
            )
            lines.append(
                "主ピーク探索範囲　"
                f"{estimate['search_start_lag_samples']} ～ {estimate['search_stop_lag_samples']} 標本"
            )
        reference = delay["reference"]
        lines.append(
            "I/O遅延参照値　"
            + _delay(
                delay.get("reference_delay_samples", reference["median_samples"]),
                delay.get("reference_delay_s", reference["delay_s"]),
            )
        )
        if delay.get("assessment"):
            a = delay["assessment"]
            lines.append(
                f"代表候補　{len(a['representative_trial_ids'])} / "
                f"{len(reference['included_trial_ids'])} 有効試行（全体は{_state(reference['status'])}）"
            )
        if delay["status"] == "applied":
            lines.append(
                "総主ピーク − I/O参照（暫定）　"
                + _delay(delay["residual_delay_samples"], delay["residual_delay_s"])
            )
            lines.append("この差には音響伝搬とアンプ・スピーカー・マイク等の遅延が含まれます。")
        else:
            lines.append("I/O遅延補正を適用できません")
        if delay["compatibility"]:
            comp = delay["compatibility"]
            lines.extend(comp["reasons"] + comp["notices"])
    return lines


def _calibration_details(doc):
    lines = [
        f"取得を試みた回数　{doc['attempted_trials']} / {doc['planned_trials']}",
        f"継続確認用ブロックID　{doc['block_id']}",
    ]
    calibration = doc["calibration"]
    if doc["calibration_verified"]:
        lines.extend(
            [
                f"全体の判定　{_state(calibration['status'])}",
                "全有効試行の中央値　"
                + _delay(calibration["median_samples"], calibration["delay_s"]),
                f"全有効試行の範囲　{calibration['range_samples']} 標本"
                if calibration["range_samples"] is not None
                else "全有効試行の範囲　未確定",
                f"校正record ID　{doc['calibration_record_id']}",
                *calibration["reasons"],
                *calibration["notices"],
            ]
        )
    bounded = doc.get("bounded")
    if doc["calibration_verified"] and bounded and bounded["assessment"]:
        assessment = bounded["assessment"]
        lines.append(f"上限付き判定　{_state(assessment['status'])}")
        if assessment["representative_samples"] is not None:
            lines.append(
                f"代表候補 {len(assessment['representative_trial_ids'])} / {doc['attempted_trials']} 回　"
                + _delay(assessment["representative_samples"], assessment["representative_delay_s"])
            )
            lines.append(f"代表候補record ID　{bounded['assessment_record_id']}")
        lines.extend(assessment["reasons"] + assessment["notices"])
    return lines


def _trial_details(doc):
    lines = []
    if doc["calibration_verified"]:
        lines.append(f"校正の保存先　{doc['result_bundle']['path']}")
    for attempt in doc["attempts"]:
        raw = attempt["raw_bundle"]
        lag = attempt["lag_samples"]
        lines.append(
            f"{attempt['trial_id']}　{_state(attempt['acquisition_status'])}　"
            + (f"{lag:.6f} 標本" if lag is not None else "遅延未確定")
            + (f"　原録音 {raw['path']}" if raw else "　原録音の保存なし")
        )
        if attempt["failure"]:
            lines.append(attempt["failure"]["message"])
    return lines


def _append_section(view: QTextEdit, title: str, lines: list[str]) -> None:
    """ファイル名・機器のメモ・診断文はHTMLとして解釈せず、文字列のまま挿入する。"""
    if not lines:
        return
    document = view.document()
    cursor = QTextCursor(document)
    cursor.movePosition(QTextCursor.MoveOperation.End)
    heading = QTextBlockFormat()
    heading.setHeadingLevel(2)
    heading.setBottomMargin(5)
    if document.isEmpty():
        cursor.setBlockFormat(heading)
    else:
        heading.setTopMargin(14)
        cursor.insertBlock(heading)
    # 色はOSのハイコントラストへの切替に追随させ、太さと余白で見出しを区別する。
    bold = QTextCharFormat()
    bold.setFontWeight(QFont.Weight.Bold)
    cursor.insertText(title, bold)
    body = QTextBlockFormat()
    body.setLeftMargin(8)
    body.setBottomMargin(3)
    cursor.insertBlock(body, QTextCharFormat())
    cursor.insertText("\n".join(lines))


def _numeric_font_family() -> str:
    """Matplotlibに同梱された等幅書体を、現在のQtアプリケーションへ一度だけ登録する。"""
    app = QApplication.instance()
    family = app.property("pyrirNumericFontFamily")
    if family is None:
        path = Path(get_data_path()) / "fonts" / "ttf" / "DejaVuSansMono.ttf"
        font_id = QFontDatabase.addApplicationFont(str(path))
        if font_id < 0:
            raise RuntimeError("Matplotlibの数値表用フォントを読み込めません。")
        family = QFontDatabase.applicationFontFamilies(font_id)[0]
        app.setProperty("pyrirNumericFontFamily", family)
    return family


class _Points(QAbstractTableModel):
    """選択中の表示点だけを、読み上げ・キーボードで参照できる表にする。"""

    def __init__(self, parent):
        super().__init__(parent)
        self.kind = "raw"
        self.series = {"x": [], "y": []}
        # 桁ごとに字幅が異なる書体では、数値セルだけ等幅書体で表示する。
        gui_font = parent.font()
        metrics = QFontMetricsF(gui_font)
        self._numeric_font = None
        if len({metrics.horizontalAdvance(digit) for digit in "0123456789"}) > 1:
            self._numeric_font = QFont(_numeric_font_family())
            self._numeric_font.setPointSizeF(gui_font.pointSizeF())

    def set_series(self, kind, series):
        # 同じ周波数で補正前後を読み比べるときは、選択行とスクロール位置を保つ。
        if (
            kind in _PHASES
            and self.kind in _PHASES
            and kind != self.kind
            and self.series["x"] == series["x"]
        ):
            self.kind, self.series = kind, series
            self.headerDataChanged.emit(Qt.Orientation.Horizontal, 1, 1)
            self.dataChanged.emit(self.index(0, 1), self.index(self.rowCount() - 1, 1))
            return
        self.beginResetModel()
        self.kind = kind
        self.series = series
        self.endResetModel()

    def rowCount(self, parent=None):
        return 0 if parent is not None and parent.isValid() else len(self.series["x"])

    def columnCount(self, parent=None):
        return 0 if parent is not None and parent.isValid() else 2

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        if role == Qt.ItemDataRole.TextAlignmentRole:
            return _NUMERIC_ALIGNMENT
        if role not in (Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.FontRole):
            return None
        value = self.series["x" if index.column() == 0 else "y"][index.row()]
        if role == Qt.ItemDataRole.FontRole:
            return self._numeric_font if value is not None else None
        if value is None:
            return "−∞" if self.kind == "magnitude" else "未定義"
        return f"{value:.12g}"

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if role == Qt.ItemDataRole.DisplayRole and orientation == Qt.Orientation.Horizontal:
            return _PLOTS[self.kind][section + 1]
        return super().headerData(section, orientation, role)


@dataclass(frozen=True)
class _Comparison:
    """Aの検査済みの記録と表示点。数値配列の正本はGUIへ持ち込まない。"""

    report: dict
    description: str
    plots: dict

    @property
    def session_id(self):
        return self.report["document"]["session_id"]

    @property
    def path(self):
        return self.report["path"]


def _check_origin(result: dict, spectrum: dict, *, side: str = ""):
    """フォルダーを選んだ後とFFTの前で、測定・校正がすり替わっていないか確かめる。"""
    doc = result.get("document", {})
    if spectrum["path"] != result.get("path") or any(
        spectrum.get(key) != doc.get(key)
        for key in ("session_id", "result_bundle", "delay_analysis")
    ):
        source = f"表示中の{side}" if side else "表示中のセッション"
        raise ValueError(f"{source}と周波数応答の取得元が異なります。")


def _span(kind, series):
    unit = "Hz" if kind in _SPECTRA else "秒"
    x = series["x"]
    return f"{x[0]:.6g} ～ {x[-1]:.6g} {unit}"


def _short_path(label: QLabel, path: str) -> str:
    """長い英数字の連続で画面の最小幅が広がらないよう、概要だけ中間を省略する。"""
    metrics = label.fontMetrics()
    return metrics.elidedText(
        path, Qt.TextElideMode.ElideMiddle, 36 * metrics.horizontalAdvance("0")
    )


def _set_path_hint(label: QLabel, text: str) -> None:
    # ツールチップはQtが自動的にHTMLを判別する。保存名に含まれる記号も文字として扱う。
    label.setToolTip("<qt>" + escape(text).replace("\n", "<br>") + "</qt>" if text else "")
    label.setAccessibleDescription(text)


def _plot_series(axes, kind, series, *, kept=False):
    """別の録音の格子へ合わせず、各セッションの表示点を固有の座標で描く。"""
    x, y = series["x"], series["y"]
    if kind == "magnitude":
        # 解析値の−∞も含め、グラフにだけ下限を適用する。
        y = [max(value, -120) if value is not None else -120 for value in y]
    color = "#ac4913" if kept else "#08648f"
    label = _KEPT_LABEL if kept else _CURRENT_LABEL
    if kind in _PHASES or (kind == "raw" and None in y) or len(x) == 1:
        # wrapped位相の折返しや非有限録音の欠測区間を線で結ばない。
        axes.plot(x, y, "x" if kept else ".", markersize=3, color=color, label=label)
    else:
        axes.plot(x, y, "--" if kept else "-", linewidth=1, color=color, label=label)


class _PlotCanvas(FigureCanvasQTAgg):
    """図の直前の描画寸法に依存せず、軸と注記に必要な高さを確保する。"""

    def sizeHint(self) -> QSize:
        # Qtはこの高さに注記の折り返し分を加えてスクロール範囲を決める。
        # Matplotlibの既定値は直前の図の大きさなので、表示を縮めても図が縮まらない。
        return self.minimumSize()


class ResultsPage(QWidget):
    open_requested = Signal(str)
    spectrum_requested = Signal(str)
    pair_spectrum_requested = Signal(dict)
    calibration_requested = Signal(dict)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._report = {}
        self._plots = {}
        self._comparison: _Comparison | None = None
        self._table_reference: dict | None = None
        self.history_button = QPushButton("測定履歴")
        self.history_button.setProperty("primary", True)
        attach_help(self.history_button, "history")
        self.history_button.setToolTip("Ctrl+H　" + self.history_button.toolTip())
        self.open_button = QPushButton("セッションフォルダーを開く")
        attach_help(self.open_button, "open-result")
        self.open_button.clicked.connect(self._choose)
        self.keep_button = QPushButton("比較用に残す")
        attach_help(self.keep_button, "compare")
        self.keep_button.clicked.connect(self._keep)
        self.clear_button = QPushButton("比較を解除")
        attach_help(self.clear_button, "compare")
        self.clear_button.clicked.connect(self._clear)
        actions = QHBoxLayout()
        actions.addWidget(self.history_button)
        actions.addWidget(self.open_button)
        actions.addWidget(self.keep_button)
        actions.addWidget(self.clear_button)
        actions.addStretch()
        self.comparison_note = QLabel()
        self.comparison_note.setTextFormat(Qt.TextFormat.PlainText)
        self.comparison_note.setWordWrap(True)
        self.comparison_note.setProperty("muted", True)
        self.summary = QLabel(
            "「測定履歴」で以前の測定を探したり、2件を選んで比べたりできます。\n"
            "1件だけ見るときは、session.json があるフォルダーを直接開けます。音は出ません。"
        )
        self.summary.setTextFormat(Qt.TextFormat.PlainText)
        self.summary.setWordWrap(True)
        self.summary.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.plot_choice = QComboBox()
        self.plot_choice.setAccessibleName("表示する測定量")
        attach_help(self.plot_choice, "plot")
        self.spectrum_button = QPushButton("全長IRの振幅・位相を表示")
        attach_help(self.spectrum_button, "spectrum")
        self.spectrum_button.clicked.connect(self._request_spectrum)
        self.calibration_button = QPushButton("この校正を測定画面で確認")
        attach_help(self.calibration_button, "P21")
        self.calibration_button.clicked.connect(
            lambda: self.calibration_requested.emit(self._report)
        )
        choices = QHBoxLayout()
        choices.addWidget(self.plot_choice)
        choices.addWidget(self.spectrum_button)
        choices.addWidget(self.calibration_button)
        choices.addStretch()
        self.phase = PhaseControl()
        self.phase.toggle.toggled.connect(lambda: self._draw(keep_table=True))

        self.figure = Figure(figsize=(6, 3), layout="constrained")
        self.canvas = _PlotCanvas(self.figure)
        self.canvas.setMinimumHeight(220)
        self.canvas.setAccessibleName("選択した測定量のグラフ")
        # グラフとその注記だけを一緒にスクロールする。文字を拡大した場合にも
        # 下端の軸までたどれ、長い注記で数値表や詳細の表示領域を狭めずに済む。
        self.plot_note = QLabel()
        self.plot_note.setWordWrap(True)
        plot = QWidget()
        plot_layout = QVBoxLayout(plot)
        plot_layout.setContentsMargins(0, 0, 0, 0)
        plot_layout.addWidget(self.canvas, 1)
        plot_layout.addWidget(self.plot_note)
        graph = QScrollArea()
        graph.setFrameShape(QFrame.Shape.NoFrame)
        graph.setWidgetResizable(True)
        graph.setWidget(plot)
        self.points = _Points(self)
        self.table = QTableView()
        self.table.setAccessibleName("グラフと同じ点の数値表")
        self.table.setModel(self.points)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.table.horizontalHeader().setDefaultAlignment(_NUMERIC_ALIGNMENT)
        # 2つの表の同じ行が同じ時刻・周波数とは限らないので、横に並べず切り替える。
        self.table_source = QComboBox()
        attach_help(self.table_source, "compare")
        self.table_source.setAccessibleName("数値表に表示するセッション")
        self.table_source.addItem(_KEPT_LABEL, "A")
        self.table_source.addItem(_CURRENT_LABEL, "B")
        self.table_source.currentIndexChanged.connect(self._show_table)
        # 表の行数を確保するため、比較対象の切替を測定量の隣に置く。
        choices.insertWidget(1, self.table_source)
        self.details = QTextEdit()
        self.details.setReadOnly(True)
        self.details.setAcceptRichText(False)
        self.details.document().setDocumentMargin(12)
        self.details.setAccessibleName("取得・品質・保存の詳細")
        self.tabs = QTabWidget()
        self.tabs.addTab(graph, "グラフ")
        self.tabs.addTab(self.table, "数値表")
        self.tabs.addTab(self.details, "取得・品質・保存の詳細")
        self.conditions = ComparisonPanel(self.tabs)
        self.conditions.hide()
        self.tabs.currentChanged.connect(self._update_table_selector)
        box = QVBoxLayout(self)
        box.addLayout(actions)
        box.addWidget(self.comparison_note)
        box.addWidget(self.summary)
        box.addLayout(choices)
        box.addWidget(self.phase)
        box.addWidget(self.tabs, 1)
        self.empty_space = QWidget()
        box.addWidget(self.empty_space, 1)
        self.plot_choice.currentIndexChanged.connect(self._draw)
        self._refresh_choices()

    def _choose(self):
        path = QFileDialog.getExistingDirectory(self, "session.json のあるフォルダーを選択")
        if path:
            self.open_requested.emit(path)

    def set_busy(self, busy: bool):
        self.history_button.setEnabled(not busy)
        self.calibration_button.setEnabled(not busy)
        self.open_button.setEnabled(not busy)
        self.spectrum_button.setEnabled(not busy)
        self.keep_button.setEnabled(not busy)
        self.clear_button.setEnabled(not busy)

    @property
    def reference_report(self) -> dict | None:
        return self._comparison.report if self._comparison else None

    def _keep(self):
        if not self._plots or self._comparison is not None:
            return
        # この結果を開いている間に明示計算した振幅・位相も保持する。
        # 次の読込みでは _plots ごと交換するので、別の測定結果が混入しない。
        self._comparison = _Comparison(self._report, self._description, self._plots)
        self._draw()

    def _clear(self):
        self._comparison = None
        self._update_conditions()
        self._update_spectrum_button()
        self._draw()

    def _has_pair(self):
        return (
            self._comparison is not None
            and bool(self._plots)
            and self._comparison.session_id != self._report["document"]["session_id"]
        )

    def _update_conditions(self):
        index = self.tabs.indexOf(self.conditions)
        if self._has_pair():
            self.conditions.show_pair(self._comparison.report, self._report)
            if index < 0:
                self.tabs.addTab(self.conditions, "条件を比較")
        elif index >= 0:
            if self.tabs.currentWidget() is self.conditions:
                self.tabs.setCurrentIndex(0)
            self.tabs.removeTab(index)
            self.conditions.clear()

    def _pending_spectra(self):
        # 波形を重ねただけではFFTを行わない。両者に全長IRがあれば1操作で比べられる。
        if not self._has_pair() or "ir" not in self._comparison.plots or "ir" not in self._plots:
            return {}
        paths = {}
        if "magnitude" not in self._comparison.plots:
            paths["A"] = self._comparison.path
        if "magnitude" not in self._plots:
            paths["B"] = self._report["path"]
        return paths

    def _update_spectrum_button(self):
        pending = self._pending_spectra()
        self.spectrum_button.setText(
            "A・Bの振幅と位相を比較" if pending else "全長IRの振幅・位相を表示"
        )
        self.spectrum_button.setVisible(
            bool(pending) or ("ir" in self._plots and "magnitude" not in self._plots)
        )

    def _request_spectrum(self):
        if pending := self._pending_spectra():
            self.pair_spectrum_requested.emit(pending)
        else:
            self.spectrum_requested.emit(self._report["path"])

    def _comparison_series(self, kind):
        """同じ測定量を持つ別セッションだけを重ね、表示できない場合も理由を示す。"""
        kept = self._comparison
        self.keep_button.setVisible(bool(self._plots) and kept is None)
        self.clear_button.setVisible(kept is not None)
        self.comparison_note.setVisible(bool(self._plots) or kept is not None)
        if kept is None:
            self.comparison_note.setText(
                "この結果と比べるには「比較用に残す」を押して、次の結果を開きます。"
            )
            _set_path_hint(self.comparison_note, "")
            return None
        paths = f"{_KEPT_LABEL}　{kept.path}"
        prefix = f"{_KEPT_LABEL}　{kept.description}"
        other = None
        if kind is None:
            message = "比較するにはグラフのある結果を開いてください。"
        elif self._report["document"]["session_id"] == kept.session_id:
            message = "「測定履歴」またはフォルダーから別のセッションを開いてください。"
        elif kind not in kept.plots:
            message = f"Aに{_PLOTS[kind][0]}がないため、今の結果だけを表示しています。"
            if kind == "phase_corrected" and "phase" in kept.plots:
                message = (
                    "Aに補正後の位相がないため、Bだけを表示します。未補正なら両方を比較できます。"
                )
            elif kind in _SPECTRA and "ir" in kept.plots:
                message += "「A・Bの振幅と位相を比較」を押してください。"
        else:
            other = kept.plots[kind]
            prefix += "　" + _span(kind, other)
            paths += f"\n{_CURRENT_LABEL}　{self._report['path']}"
            message = f"{_CURRENT_LABEL}　{self._description}　{_span(kind, self._plots[kind])}"
        _set_path_hint(self.comparison_note, paths)
        self.comparison_note.setText(prefix + "\n" + message)
        return other

    def _update_table_selector(self):
        self.table_source.setVisible(
            self.tabs.currentWidget() is self.table and self._table_reference is not None
        )

    def _display_kind(self):
        # AとB、図と表で同じ基準を使う。未補正へ戻すときは元の表示点を選び直す。
        kind = self.plot_choice.currentData()
        if kind == "phase" and self.phase.toggle.isChecked() and "phase_corrected" in self._plots:
            return "phase_corrected"
        return kind

    def _show_table(self):
        kind = self._display_kind()
        if kind is None:
            self.points.set_series("raw", {"x": [], "y": []})
            return
        if self.table_source.currentData() == "A" and self._table_reference is not None:
            self.points.set_series(kind, self._table_reference)
        else:
            self.points.set_series(kind, self._plots[kind])

    def open_failed(self, path: str, message: str):
        self.phase.reset()
        self._report = {}
        self._plots = {}
        self._update_conditions()
        self._refresh_choices()
        self.details.clear()
        short = _short_path(self.summary, path)
        self.summary.setText(f"読込検査に失敗しました　{short}\n{message.replace(path, short)}")
        _set_path_hint(self.summary, f"{path}\n{message}")

    def _describe(self, report: dict):
        doc = report["document"]
        config = doc["settings"]["measurement"]
        name = _short_path(self.comparison_note, Path(report["path"]).name)
        warnings = doc["warnings"] or doc["bundle_warnings"] or report.get("source_warnings")
        return (
            f"{name}（{config['sample_rate_hz']:g} Hz、{_state(doc['status'])}"
            + ("、通知あり" if warnings else "")
            + "）"
        )

    def show_pair(self, first: dict, second: dict):
        # 両方の検査が完了してから、直前の比較を置き換える。Aだけの画面を挟まない。
        self._comparison = _Comparison(first, self._describe(first), dict(first["plots"]))
        self.show_result(second)

    def show_result(self, report: dict, *, keep_reference: bool = True):
        if not keep_reference:
            self._comparison = None
        self.phase.reset()
        self._report = report
        self._plots = dict(report["plots"])
        doc = report["document"]
        loopback = report["kind"] == "calibrate"
        if loopback:
            calibration = doc["calibration"]
            state = "全試行の判定 " + (
                _state(calibration["status"]) if doc["calibration_verified"] else "校正正本なし"
            )
        else:
            quality = doc.get("quality_diagnostics")
            state = f"録音 {_state(doc['acquisition_status'])}　"
            if quality and quality["clipping"]["state"] == "available":
                state += f"クリップ候補 {quality['clipping']['count']} 標本"
            else:
                state += "クリップ候補は評価できません" if quality else "品質診断の記録なし"
            state += "　全長IR " + ("保存済み" if "ir" in self._plots else "保存なし")
        warnings = list(
            dict.fromkeys(_message(w) for w in doc["warnings"] + doc["bundle_warnings"])
        )
        # 励振元bundleの通知は、この取得の直前に読み込んだ時点のもの。
        # 取得済みセッションの読戻しで後から発生した通知とは出所を区別する。
        warnings.extend(
            "今回読み込んだ保存励振　" + _message(w) for w in report.get("source_warnings", [])
        )
        reasons = [_message(reason) for reason in doc["reasons"]]
        if doc.get("failure"):
            reasons.append(doc["failure"]["message"])
        state += "　結果正本 " + ("検査済み" if doc["result_bundle"] else "未保存")
        if warnings:
            state += f"　通知 {len(warnings)} 件（詳細）"
        if doc["bundle_warnings"]:
            state += f"　交換用ファイルの通知 {len(doc['bundle_warnings'])} 件"
        if not doc["settings"]["wav"]:
            state += "　WAV 出力OFF"
        elif loopback:
            state += "　WAV 出力設定ON"
        if doc.get("raw_bundle") and not doc["result_bundle"]:
            state += "　原録音は検査済み"
        if report["kind"] == "measure":
            state += "　" + _correction_state(doc)
        self._summary_state = state
        self._description = self._describe(report)
        _set_path_hint(self.summary, report["path"])
        self._show_details(report, reasons + warnings)
        self._update_conditions()
        # 単発レベル確認と音響測定なら、最初から両方見える原録音を選ぶ。
        common_ir = "ir" in self._plots and (not self._has_pair() or "ir" in self._comparison.plots)
        self._refresh_choices("ir" if common_ir else "raw")
        self.tabs.setCurrentIndex(0 if self._plots else 2)

    def _show_summary(self, *, comparing: bool) -> None:
        if not self._report:
            return
        operation = _OPERATIONS[self._report["kind"]]
        if comparing:
            # Bの名前と完了状態はすぐ上の比較欄にあるため、ここでは重ねない。
            self.summary.setText(f"Bの{operation}　{self._summary_state}")
        else:
            status = _state(self._report["document"]["status"])
            path = _short_path(self.summary, self._report["path"])
            self.summary.setText(f"{operation}　{status}　{path}\n{self._summary_state}")

    def _show_details(self, report, notices):
        doc = report["document"]
        self.details.clear()
        _append_section(self.details, "注意点", notices)
        folder = f"セッションフォルダー　{report['path']}"
        if report["kind"] == "calibrate":
            _append_section(self.details, "校正の判定", _calibration_details(doc))
            _append_section(self.details, "各試行と保存ファイル", [folder, *_trial_details(doc)])
        else:
            _append_section(self.details, "録音品質", _recording_quality(report))
            _append_section(self.details, "I/O遅延と補正", _delay_details(doc))
            files = [f"{f['kind']}　{f['status']}　{f['path']}" for f in report["files"]]
            _append_section(self.details, "保存ファイル", [folder, *files])
        config = doc["settings"]["measurement"]
        route = doc["settings"]["selection"]
        acquisition = [
            f"サンプルレート　{config['sample_rate_hz']:g} Hz",
            f"対数サインスイープ　{config['start_frequency_hz']:g} ～ {config['stop_frequency_hz']:g} Hz",
            f"再生前の無音 {config['pre_silence_s']:g} 秒 ／ スイープ {config['sweep_duration_s']:g} 秒 ／ 再生後の録音 {config['post_silence_s']:g} 秒",
            f"ホストAPI番号 {route['host_api']} ／ 入力デバイス {route['input_device']} ch {route['input_channel']} ／ 出力デバイス {route['output_device']} ch {route['output_channel']}",
        ]
        _append_section(self.details, "測定条件", acquisition)
        setup = [f"{key}　{value}" for key, value in (doc["setup"] or {}).items() if value]
        _append_section(self.details, "機器と接続の記録", setup)
        self.details.moveCursor(QTextCursor.MoveOperation.Start)

    def show_pair_spectra(self, reports: dict):
        # Aの更新後にBの不一致が判明して片側だけ変わることを避ける。
        if not self._has_pair() or reports.keys() != self._pending_spectra().keys():
            raise ValueError("比較する測定が変わりました。")
        if "A" in reports:
            _check_origin(self._comparison.report, reports["A"], side="A")
        if "B" in reports:
            _check_origin(self._report, reports["B"], side="B")
        if "A" in reports:
            self._comparison.plots.update(reports["A"]["plots"])
        if "B" in reports:
            self._add_spectrum(reports["B"])
        self._refresh_choices("magnitude")
        self.tabs.setCurrentIndex(0)

    def show_spectrum(self, report: dict):
        _check_origin(self._report, report)
        self._add_spectrum(report)
        self._refresh_choices("magnitude")
        self.tabs.setCurrentIndex(0)

    def _add_spectrum(self, report: dict):
        self.phase.configure(
            self._report["document"],
            available="phase_corrected" in report["plots"],
            issue=report.get("phase_issue"),
        )
        # 再計算で補正ができなかった場合は、比較用に残した系列にも前回分を混ぜない。
        self._plots.pop("phase_corrected", None)
        self._plots.update(report["plots"])
        lines = [
            f"全長・矩形のFFT　{report['fft_length']} 点、格子間隔 {report['spacing_hz']:.9g} Hz"
        ]
        if self.phase.toggle.isEnabled():
            lines.append("位相表示の暫定参照値　" + self.phase.reference)
        else:
            lines.append("位相は未補正のみ。 " + self.phase.reason)
        _append_section(
            self.details,
            "周波数応答の計算",
            lines,
        )

    def _refresh_choices(self, preferred=None):
        self.plot_choice.blockSignals(True)
        self.plot_choice.clear()
        for key in _PLOTS:
            if key != "phase_corrected" and key in self._plots:
                self.plot_choice.addItem(_PLOTS[key][0], key)
        if preferred in self._plots:
            self.plot_choice.setCurrentIndex(self.plot_choice.findData(preferred))
        self.plot_choice.blockSignals(False)
        self.plot_choice.setVisible(bool(self._plots))
        self._update_spectrum_button()
        self.tabs.setVisible(bool(self._report))
        self.empty_space.setVisible(not self._report)
        self.calibration_button.setVisible(
            self._report.get("kind") == "calibrate"
            and self._report["document"]["calibration_verified"]
        )
        for i in (0, 1):
            self.tabs.setTabEnabled(i, bool(self._plots))
        self._draw()

    def _draw(self, *, keep_table=False):
        self.figure.clear()
        kind = self._display_kind()
        other = self._comparison_series(kind)
        if kind in _PHASES:
            self.phase.show_mode(
                phase_reference(self._comparison.report["document"]) if other is not None else None
            )
        else:
            self.phase.hide()
        self._show_summary(comparing=other is not None)
        self._table_reference = other
        self._update_table_selector()
        # 比較の案内と選択肢はA→Bの順。測定量を変えた直後は現在のBを表示する。
        if not keep_table or other is None:
            with QSignalBlocker(self.table_source):
                self.table_source.setCurrentIndex(self.table_source.findData("B"))
        self._show_table()
        if kind is None:
            self.plot_note.clear()
            self.canvas.draw_idle()
            return
        series = self._plots[kind]
        note = f"表示点 {len(series['x']):,} ／ 全 {series['count']:,} 点。"
        if other is not None:
            note = f"表示点　A {len(other['x']):,} ／ 全 {other['count']:,} 点、"
            note += f"B {len(series['x']):,} ／ 全 {series['count']:,} 点。"
            note += " 時間やレベルは合わせていません。詳細はBの記録です。"
        if any(len(data["x"]) < data["count"] for data in (series, other) if data):
            note += " 点が多い場合は、区間ごとの最大・最小などを表示します。"
        axes = self.figure.subplots()
        if kind in _SPECTRA:
            axes.set_xscale("log")
            # 周波数は科学表記ではなく通常の数字で表示する。
            axes.xaxis.set_major_formatter(StrMethodFormatter("{x:g}"))
            axes.xaxis.set_minor_formatter(NullFormatter())
            note += " 全長IRから計算し、評価帯域だけを表示します。"
        if kind in _PHASES:
            # 表示範囲を固定し、切替時の自動拡大を位相変化と取り違えないようにする。
            axes.set_yticks([-180, -90, 0, 90, 180])
            axes.set_ylim(-185, 185)
            if kind == "phase":
                note += " 全長IRの0秒が基準です。I/O遅延を含みます。"
            else:
                note += " I/O遅延だけを除き、音の伝わる時間は残します。"
        if kind == "magnitude":
            note += " グラフだけ下限を −120 dB re 1 にしています。"
        if kind == "ir":
            note += " I/O遅延を含む元の波形です。"
        _plot_series(axes, kind, series)
        if other is not None:
            _plot_series(axes, kind, other, kept=True)
        axes.set_xlabel(_PLOTS[kind][1])
        axes.set_ylabel(_PLOTS[kind][2])
        axes.grid(True, alpha=0.6, color="#c5d7e3")
        font = FontProperties(
            fname=str(plot_font_path()), size=max(10, self.font().pointSizeF() - 1)
        )
        if other is not None:
            # 同じ波形が重なっても破線Aが見える描画順を保ち、凡例だけA→Bに並べる。
            axes.legend(prop=font, ncols=2, reverse=True)
        for label in (
            axes.xaxis.label,
            axes.yaxis.label,
            axes.xaxis.get_offset_text(),
            axes.yaxis.get_offset_text(),
            *axes.get_xticklabels(),
            *axes.get_yticklabels(),
        ):
            label.set_fontproperties(font)
        self.plot_note.setText(note)
        self.canvas.draw_idle()
