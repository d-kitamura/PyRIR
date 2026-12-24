"""読込検査済みの音響測定・I/O遅延測定を表示する。図と数値表は同じ表示点を使う。"""

from html import escape
from pathlib import Path

from matplotlib import get_data_path
from PySide6.QtCore import QAbstractTableModel, QSignalBlocker, Qt, Signal
from PySide6.QtGui import (
    QFont,
    QFontDatabase,
    QFontMetricsF,
    QIcon,
    QTextBlockFormat,
    QTextCharFormat,
    QTextCursor,
)
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QSizePolicy,
    QTabBar,
    QTableView,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from ._comparison import ComparisonPanel
from ._decay_view import DecayView
from ._gate_panel import GatePanel
from ._phase import PhaseControl
from ._plot_area import PlotArea
from ._response_plot import plot_gate_comparison, set_response_axes
from ._result_messages import (
    OPERATION_LABELS,
    SETUP_LABELS,
    diagnostic_text,
    setup_text,
    state_text,
)
from ._result_views import ResultViews
from ._spectrogram import SpectrogramView
from ._zoom import plot_values
from .common import attach_help, help_topic
from .history import series_style

_PLOTS = {
    "raw": ("録音信号", "録音開始からの時間 [s]", "振幅 [FS]"),
    "ir": ("インパルス応答", "時間（I/O遅延を含む） [s]", "振幅（相対値）"),
    "magnitude": ("振幅応答", "周波数 [Hz]", "振幅 [dB re 1]"),
    "phase": ("位相応答", "周波数 [Hz]", "未補正の位相 [°]"),
    "phase_corrected": ("補正後の位相", "周波数 [Hz]", "暫定補正後の位相 [°]"),
}
_PHASES = ("phase", "phase_corrected")
_SPECTRA = ("magnitude", *_PHASES)
_NUMERIC_ALIGNMENT = Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter


def _correction_state(doc):
    """I/O遅延測定の結果の選択と、実際に補正が適用されたかどうかを区別する。"""
    if doc.get("delay_analysis"):
        if doc["delay_analysis"]["status"] == "applied":
            return "主ピークの時刻からI/O遅延を差し引きました（暫定）"
        return "I/O遅延測定の結果を選びましたが、I/O遅延を補正できませんでした。"
    if doc.get("calibration_selection"):
        return "I/O遅延測定の結果を選びましたが、補正結果の記録がありません。"
    if "calibration_selection" not in doc:
        return "I/O遅延の補正記録なし"
    return "I/O遅延の補正なし（I/O遅延測定の結果は未選択）"


def _delay(samples, seconds):
    if samples is None or seconds is None:
        return "未確定"
    return f"{samples:.6f} サンプル ／ {seconds * 1000:.6f} ms"


def _level(levels):
    if not levels:
        return "記録なし"
    if levels["state"] == "zero":
        return "無音（全ゼロ）　ピーク / RMS　−∞ / −∞ dBFS"
    if levels["state"] == "finite":
        return f"ピーク / RMS　{levels['peak_dbfs']:.3f} / {levels['rms_dbfs']:.3f} dBFS"
    return state_text(levels["state"])


def _message(item):
    if isinstance(item, str):
        return item
    return "　".join(
        str(item[key]) for key in ("bundle_path", "artifact_id", "code", "message") if item.get(key)
    ) or str(item)


def _recording_quality(report):
    doc = report["document"]
    lines = [
        f"録音の長さ　{doc['captured_samples']:,} 標本",
        f"録音信号　{_level(doc['levels']['input'])}",
        f"出力予定の信号　{_level(doc['levels']['output'])}",
    ]
    if doc.get("repetitions", 1) > 1:
        lines.insert(
            0, "録音の長さ、入力レベル、クリップ候補は、平均する前の全録音を調べた値です。"
        )
    if report["offset_samples"] is not None:
        lines.append(f"インパルス応答の0秒の位置　先頭から {report['offset_samples']:,} 標本後")
    quality = doc.get("quality_diagnostics")
    if quality:
        clip = quality["clipping"]
        if clip["state"] == "available":
            text = f"クリップ候補　{clip['count']} 標本"
            if clip["count"]:
                text += f"（先頭から {clip['first_index']:,} 標本後に初めて検出、最長で {clip['longest_run']:,} 標本連続）"
            lines.append(text)
        else:
            lines.append("クリップ候補　評価できません")
        for key, name in (("pre", "録音の最初の0.5秒"), ("tail", "録音の最後の0.5秒")):
            win = quality["windows"][key]
            if win["state"] == "available":
                lines.append(
                    f"{name}（{win['start_sample'] + 1:,} ～ {win['stop_sample']:,} 標本目）　"
                    + _level(win["levels"])
                )
            else:
                lines.append(
                    f"{name}　評価できません　" + "　".join(map(diagnostic_text, win["reasons"]))
                )
    else:
        lines.append("品質診断　記録なし")
    return lines


def _delay_details(doc):
    selected = doc.get("calibration_selection")
    delay = doc.get("delay_analysis")
    selection_text = "未選択" if "calibration_selection" in doc else "記録なし"
    lines = [
        "参照したI/O遅延測定・代表候補の記録ID　"
        + (selected["record_id"] if selected else selection_text)
    ]
    if delay:
        estimate = delay["estimate"]
        if estimate:
            lines.append(
                "主ピークの時刻（補正前）　" + _delay(estimate["lag_samples"], estimate["delay_s"])
            )
            lines.append(
                "主ピークを探した範囲　"
                f"{estimate['search_start_lag_samples']} ～ {estimate['search_stop_lag_samples']} サンプル"
            )
        reference = delay["reference"]
        lines.append(
            "測定したI/O遅延　"
            + _delay(
                delay.get("reference_delay_samples", reference["median_samples"]),
                delay.get("reference_delay_s", reference["delay_s"]),
            )
        )
        if delay.get("assessment"):
            a = delay["assessment"]
            lines.append(
                f"代表候補　{len(a['representative_trial_ids'])} / "
                f"{len(reference['included_trial_ids'])} 回の有効な測定（全体は{state_text(reference['status'])}）"
            )
        if delay["status"] == "applied":
            lines.append(
                "主ピークの時刻からI/O遅延を引いた値（暫定）　"
                + _delay(delay["residual_delay_samples"], delay["residual_delay_s"])
            )
            lines.append(
                "この差には、音が空気中を伝わる時間や、アンプ・スピーカー・マイクなどの遅れも含まれます。"
            )
        else:
            lines.append("I/O遅延を補正できませんでした。")
        if delay["compatibility"]:
            comp = delay["compatibility"]
            lines.extend(map(diagnostic_text, comp["reasons"] + comp["notices"]))
    return lines


def _calibration_details(doc):
    lines = [
        f"I/O遅延測定を試みた回数　{doc['attempted_trials']} 回（予定 {doc['planned_trials']} 回）",
        f"測定ブロックのID　{doc['block_id']}",
    ]
    calibration = doc["calibration"]
    diagnostics = []
    if doc["calibration_verified"]:
        diagnostics.extend(calibration["reasons"] + calibration["notices"])
        lines.extend(
            [
                f"全体の判定　{state_text(calibration['status'])}",
                "I/O遅延の中央値（有効な測定のみ）　"
                + _delay(calibration["median_samples"], calibration["delay_s"]),
                f"遅延の最大値と最小値の差　{calibration['range_samples']} サンプル"
                if calibration["range_samples"] is not None
                else "遅延の最大値と最小値の差　未確定",
                f"I/O遅延測定の記録ID　{doc['calibration_record_id']}",
            ]
        )
    bounded = doc.get("bounded")
    if doc["calibration_verified"] and bounded and bounded["assessment"]:
        assessment = bounded["assessment"]
        lines.append(f"追加測定と代表候補の判定　{state_text(assessment['status'])}")
        if assessment["representative_samples"] is not None:
            lines.append(
                f"代表候補 {len(assessment['representative_trial_ids'])} / {doc['attempted_trials']} 回　"
                + _delay(assessment["representative_samples"], assessment["representative_delay_s"])
            )
            lines.append(f"代表候補の記録ID　{bounded['assessment_record_id']}")
        diagnostics.extend(assessment["reasons"] + assessment["notices"])
    # 代表候補の判定にもI/O遅延測定時の注意が含まれるため、同じ説明は1度だけ示す。
    lines.extend(map(diagnostic_text, dict.fromkeys(diagnostics)))
    return lines


def _trial_details(doc):
    lines = []
    if doc["calibration_verified"]:
        lines.append(f"I/O遅延測定の保存先　{doc['result_bundle']['path']}")
    for attempt in doc["attempts"]:
        raw = attempt["raw_bundle"]
        lag = attempt["lag_samples"]
        lines.append(
            f"{attempt['trial_id']}　{state_text(attempt['acquisition_status'])}　"
            + (f"{lag:.6f} サンプル" if lag is not None else "遅延を求められませんでした")
            + (f"　録音信号 {raw['path']}" if raw else "　録音信号の保存なし")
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


def _plot_series(axes, kind, series, index, multiple):
    """重ねる全系列で固有の標本時刻・周波数を保つ。履歴と同じ記号・色を使う。"""
    x, y = series["x"], plot_values(kind, series)
    label, color = series_style(index)
    if kind in _PHASES or (kind == "raw" and None in y) or len(x) == 1:
        # 位相の折返しや欠測区間を線で結ばない。
        marker = ("x", ".", "+", "1")[index % 4] if multiple else "."
        axes.plot(x, y, marker, markersize=3, color=color, label=label)
    else:
        style = ("--", "-", "-.", ":")[index % 4] if multiple else "-"
        axes.plot(x, y, style, linewidth=1, color=color, label=label)


class _QuantityTabs(QTabBar):
    """解析タブを1段に集約。測定の詳細やスペクトログラムでも信号の種類を覚えておく。"""

    def __init__(self):
        super().__init__()
        self.setObjectName("quantityTabs")
        self.setAccessibleName("表示する信号や応答")
        self.setDrawBase(False)
        self.setExpanding(False)
        self.setUsesScrollButtons(True)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.kind = None
        for key, title in (
            ("decay", "残響時間"),
            ("ir", "インパルス応答"),
            ("magnitude", "振幅応答"),
            ("phase", "位相応答"),
            ("spectrogram", "スペクトログラム"),
            ("raw", "録音信号"),
            ("details", "測定の詳細"),
            ("conditions", "条件を比較"),
        ):
            self.setTabData(self.addTab(title), key)

    def findData(self, kind):
        return next(
            (
                i
                for i in range(self.count())
                if self.tabData(i) == kind and self.isTabEnabled(i) and self.isTabVisible(i)
            ),
            -1,
        )

    def currentData(self):
        return self.kind

    def select_available(self, available, preferred):
        enabled = set(available)
        if "ir" in available:
            enabled.add("decay")
        if enabled & {"ir", "raw"}:
            enabled.add("spectrogram")
        with QSignalBlocker(self):
            for i in range(self.count()):
                key = self.tabData(i)
                self.setTabEnabled(i, key in enabled or key in ("details", "conditions"))
            self.kind = preferred if preferred in available else None
            if self.kind:
                self.setCurrentIndex(self.findData(self.kind))
            self.setVisible(bool(available))

    def sync(self, key, multiple):
        with QSignalBlocker(self):
            self.setTabVisible(self.count() - 1, multiple)
            if (index := self.findData(key)) >= 0:
                self.setCurrentIndex(index)


class ResultsPage(QWidget):
    calibration_requested = Signal(dict)
    single_mode_changed = Signal(bool)
    expand_requested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._busy = False
        self.summary = QLabel()
        self.summary.setTextFormat(Qt.TextFormat.PlainText)
        self.summary.setWordWrap(True)
        self.summary.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.summary.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.plot_choice = _QuantityTabs()
        self.calibration_button = QPushButton("このI/O遅延測定の結果を測定画面で確認")
        attach_help(self.calibration_button, "review-calibration")
        self.calibration_button.clicked.connect(
            lambda: self.calibration_requested.emit(self._report)
        )
        self.phase = PhaseControl()
        self.phase.toggle.toggled.connect(lambda: self._draw(keep=True))
        self.phase.delays.changed.connect(self._delay_changed)
        self.graph = PlotArea("選択した信号や応答のグラフ", "plot")
        self.figure = self.graph.figure
        self.zoom = self.graph.zoom
        self.gate = GatePanel(self.zoom)
        self.gate.compare.toggled.connect(self._compare_changed)
        self.frequency_label = QLabel("周波数軸")
        self.frequency = QComboBox()
        self.frequency_label.setBuddy(self.frequency)
        self.frequency.setAccessibleName("振幅応答・位相応答の周波数軸")
        self.frequency.addItem("対数", "log")
        self.frequency.addItem("線形", "linear")
        self.frequency.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
        attach_help(self.frequency, "p60")
        self.frequency.currentIndexChanged.connect(lambda: self._draw(keep=True))
        self.graph.tools.insertWidget(0, self.frequency_label)
        self.graph.tools.insertWidget(1, self.frequency)
        self.graph.tools.insertSpacing(2, 6)
        self.gate.changed.connect(self._gate_changed)
        self.canvas = self.graph.canvas
        self.reset_zoom = self.graph.reset_zoom
        self.plot_note = self.graph.note
        self.zoom.changed.connect(self._show_table)
        self.points = _Points(self)
        self.table = QTableView()
        self.table.setAccessibleName("グラフと同じ点の数値表")
        self.table.setModel(self.points)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.table.horizontalHeader().setDefaultAlignment(_NUMERIC_ALIGNMENT)

        self.table_source = QComboBox()
        self.table_source.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self.table_source.setMinimumContentsLength(9)
        self.table_source.setAccessibleName("数値表に表示する測定")
        attach_help(self.table_source, "table-source")
        attach_help(self.table, "numeric-table")
        self.table_source.currentIndexChanged.connect(self._choose_table_source)
        self.details = QTextEdit()
        self.details.setReadOnly(True)
        self.details.setAcceptRichText(False)
        self.details.document().setDocumentMargin(12)
        self.details.setAccessibleName("測定の詳細")
        attach_help(self.details, "result-details")
        panel = QFrame()
        panel.setObjectName("resultPanel")
        self.tabs = ResultViews(panel)
        self.tabs.addTab(self.graph, "グラフ")
        self.spectrogram = SpectrogramView()
        self.spectrogram.setParent(self.tabs)
        self.spectrogram.hide()
        self.decay = DecayView()
        self.decay.setParent(self.tabs)
        self.decay.hide()
        self.tabs.addTab(self.table, "数値表")
        self.tabs.set_modes(self.graph, self.table)
        self.tabs.addTab(self.details, "測定の詳細")
        self.conditions = ComparisonPanel(self.tabs)
        self.conditions.hide()
        self._map_mode = False
        self.waiting_for_single = False
        self._changing_mode = False
        self.tabs.currentChanged.connect(self._select_view)
        self.comparison_note = QLabel()
        self.comparison_note.setTextFormat(Qt.TextFormat.PlainText)
        self.comparison_note.setWordWrap(True)
        self.comparison_note.setProperty("attention", True)
        views = QVBoxLayout(panel)
        views.setSpacing(4)
        views.setContentsMargins(8, 4, 8, 6)
        # 操作欄の行数が変わっても、親タブと子タブを押し下げない。
        tools = QHBoxLayout()
        self.view_title = QLabel()
        self.view_title.setProperty("section", True)
        tools.addWidget(self.view_title)
        tools.addSpacing(8)
        tools.addWidget(self.tabs.tabBar())
        self.map_source = QComboBox()
        self.map_source.setAccessibleName("スペクトログラムの信号")
        self.map_source.addItem("インパルス応答", "ir")
        self.map_source.addItem("録音信号", "raw")
        self.map_source.currentIndexChanged.connect(self._map_source_changed)
        attach_help(self.map_source, "p58")
        tools.addWidget(self.map_source)
        tools.addStretch()
        self.expand = QPushButton(QIcon("pyrir:expand.svg"), "大きく表示")
        self.expand.setProperty("compact", True)
        self.expand.clicked.connect(self.expand_requested)
        self.decay.expand_requested.connect(self.expand_requested)
        tools.addWidget(self.expand)
        views.addLayout(tools)
        self._expanded = False
        views.addWidget(self.calibration_button)
        self.options = QWidget()
        controls = QVBoxLayout(self.options)
        controls.setContentsMargins(0, 0, 0, 0)
        controls.setSpacing(4)
        controls.addWidget(self.table_source)
        controls.addWidget(self.gate)
        controls.addWidget(self.phase)
        controls.addWidget(self.comparison_note)
        views.addWidget(self.options)
        views.addWidget(self.tabs, 1)
        box = QVBoxLayout(self)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(10)
        box.addWidget(self.plot_choice)
        box.addWidget(panel, 1)
        box.addWidget(self.summary)
        self.panel = panel
        self.empty_space = QLabel(
            "「測定データ一覧」を開き、「フォルダを開く」で測定を保存した場所を選びます。\n\n"
            "名前を押すと1件を表示します。\nチェックを付けた測定は、同じグラフに重ねて表示します。"
        )
        self.empty_space.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_space.setWordWrap(True)
        self.empty_space.setProperty("muted", True)
        box.addWidget(self.empty_space, 1)
        self.plot_choice.currentChanged.connect(self._select_quantity)
        self.empty_space.setObjectName("emptyResults")
        self.clear()

    def set_busy(self, busy: bool):
        self._busy = busy
        self.calibration_button.setEnabled(not busy)

    def clear(self, *, loading=False):
        self.leave_single()
        self.waiting_for_single = False
        self._selected = []
        self._table_target = None
        self._report = {}
        self._plots = {}
        self._plotted = {}
        self.phase.reset()
        self.gate.select([], None)
        self._set_child_tabs(None)
        self.spectrogram.clear()
        self.decay.clear()
        self.zoom.clear()
        self.figure.clear()
        self.details.clear()
        self._update_conditions()
        self.table_source.clear()
        self.plot_choice.select_available(set(), None)
        self._show_table()
        self.calibration_button.hide()
        self.comparison_note.hide()
        self.panel.hide()
        self.empty_space.setVisible(not loading)
        self.summary.setText("録音信号とインパルス応答を確認しています…" if loading else "")
        self.summary.setVisible(loading)
        _set_path_hint(self.summary, "")

    def open_failed(self, path: str, message: str):
        self.clear()
        self.summary.show()
        short = _short_path(self.summary, path)
        self.summary.setText(
            f"保存データを確認できませんでした。　{short}\n{message.replace(path, short)}"
        )
        _set_path_hint(self.summary, f"{path}\n{message}")

    def _update_conditions(self):
        index = self.tabs.indexOf(self.conditions)
        if len(self._selected) > 1:
            self.conditions.show_many(self._selected)
            if index < 0:
                self.tabs.addTab(self.conditions, "条件を比較")
        elif index >= 0 and not self.single_mode:
            if self.tabs.currentWidget() is self.conditions:
                self.tabs.setCurrentIndex(0)
            self.tabs.removeTab(index)
            self.conditions.clear()

    def show_result(self, report: dict):
        self.show_results([(0, report)], report)

    def show_results(self, selected, current):
        """記号の順序と詳細の対象を独立に保つ。読込が済んだ系列だけを表示する。"""
        self.waiting_for_single = False
        self.summary.hide()
        self.summary.clear()
        _set_path_hint(self.summary, "")
        previous = self.plot_choice.currentData()
        # 同じ測定の選択を保ったまま系列を追加・削除した場合、表示していた軸を維持する。
        shared = bool({id(r) for _, r in self._selected} & {id(r) for _, r in selected})
        keep_phase = shared and self.phase.toggle.isChecked()
        self._selected = selected
        report = current or selected[-1][1]
        changed = self._report is not report
        self._report = report
        self._plots = report["plots"]
        self.phase.select(
            {series_style(i)[0]: r for i, r in selected if "ir" in r["plots"]},
            report if changed else None,
        )
        if not self._map_mode:
            self.gate.select(selected, report if changed else None)
        available = self._available_quantities()
        keep_view = shared or self.single_mode or self._changing_mode
        if keep_view and previous in available:
            preferred = previous
        elif all("ir" in r["plots"] for _, r in selected):
            preferred = "ir"
        else:
            preferred = "raw" if "raw" in available else "ir"
        self.plot_choice.select_available(available, preferred)
        self._configure_phase(available, keep_phase)
        self._show_overview(report)
        self._update_conditions()
        self.calibration_button.setVisible(
            report["kind"] == "calibrate" and report["document"]["calibration_verified"]
        )
        self._set_child_tabs(preferred if available else None)
        for view in (self.graph, self.table):
            view.setEnabled(bool(available))
        if not available:
            self.tabs.setCurrentWidget(self.details)
        elif not keep_view:
            self.tabs.setCurrentWidget(self.graph)
        self.panel.show()
        self.empty_space.hide()
        self._draw(keep=shared, follow_current=changed)

    def _spectrum(self, report):
        return self.phase.delays.spectrum(report, self.gate.spectrum(report))

    def _available_quantities(self):
        # 全長FFTがメモリ不足でも、短い区間なら表示できる場合がある。
        available = set().union(*(r["plots"] for _, r in self._selected))
        available.discard("phase_corrected")
        for _, report in self._selected:
            spectrum = self._spectrum(report)
            if spectrum is not None:
                available.update(spectrum["plots"])
            elif (item := self.gate.analysis.entries.get(id(report))) and item.pending:
                # 計算中にチェックを失わない。表示できる点は計算後に再評価する。
                if "phase_corrected" in report["plots"] or self.phase.delays.reference(report):
                    available.add("phase_corrected")
        return available

    def _configure_phase(self, available, keep_phase):
        reference = self._spectrum(self._report) or self._report
        self.phase.configure(
            self._report,
            available="phase_corrected" in available,
            issue=reference.get("phase_issue"),
            checked=keep_phase,
        )

    def _delay_changed(self):
        if self._selected:
            self._configure_phase(self._available_quantities(), True)
            self._show_overview(self._report)
            self._draw(keep=True)

    def _show_overview(self, report):
        doc = report["document"]
        loopback = report["kind"] == "calibrate"
        if loopback:
            calibration = doc["calibration"]
            state = "全試行の判定 " + (
                state_text(calibration["status"])
                if doc["calibration_verified"]
                else "I/O遅延測定結果の保存なし"
            )
        else:
            quality = doc.get("quality_diagnostics")
            state = f"録音の状態　{state_text(doc['acquisition_status'])}　"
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
            "今回読み込んだ測定信号　" + _message(w) for w in report.get("source_warnings", [])
        )
        reasons = [_message(reason) for reason in doc["reasons"]]
        if doc.get("failure"):
            reasons.append(doc["failure"]["message"])
        state += "　PyRIRの結果データ " + ("検査済み" if doc["result_bundle"] else "未保存")
        if warnings:
            state += f"　通知 {len(warnings)} 件（詳細）"
        if doc["bundle_warnings"]:
            state += f"　保存ファイルの通知 {len(doc['bundle_warnings'])} 件"
        if not doc["settings"]["wav"]:
            state += "　WAVの保存はオフ"
        elif loopback:
            state += "　WAVの保存はオン"
        if doc.get("raw_bundle") and not doc["result_bundle"]:
            state += "　録音信号は検査済み"
        if report["kind"] == "measure":
            state += "　測定時の記録　" + _correction_state(doc)

        repetitions = doc.get("repetitions", 1)
        if repetitions > 1:
            state += f"　{repetitions}回平均" if "ir" in self._plots else f"　計画 {repetitions}回"
        operation = OPERATION_LABELS[report["kind"]]
        name = Path(report["path"]).name
        index = next(i for i, r in self._selected if r is report)
        badge = series_style(index)[0] + "　" if len(self._selected) > 1 else ""
        # 通常の閲覧時は画面上部の2行を省き、状態や保存名は詳細の中で読めるようにする。
        overview = [f"{badge}{operation}　{state_text(doc['status'])}　{name}", state]
        self._show_details(report, overview, reasons + warnings)
        spectrum = self._spectrum(report)
        if reference := self.phase.delays.reference(report):
            _append_section(
                self.details,
                "位相表示で選んだI/O遅延（保存データは変更しません）",
                [
                    self.phase.value(report),
                    f"参照先　{reference.path}",
                    f"測定ブロックID　{reference.block_id}　記録ID　{reference.record_id}",
                ],
            )
        if spectrum is not None and "fft_length" in spectrum:
            lines = []
            method = "全長IRのFFT（矩形窓）"
            if "_crop" in spectrum:
                start, stop = spectrum["_crop"]
                alpha = spectrum["_taper_alpha"]
                method = "切り出し後のFFT"
                lines.append(f"切り出した範囲（I/O遅延を含む）　{start} 標本以上 {stop} 標本未満")
                lines.append(f"対称Tukey窓　α = {alpha:.9g}" if alpha else "矩形窓")
            lines.append(
                f"{method}　{spectrum['fft_length']} 点、周波数の刻み {spectrum['spacing_hz']:.9g} Hz"
            )
            lines.append(
                "位相の補正に使えるI/O遅延（暫定）　" + self.phase.reference
                if "phase_corrected" in spectrum["plots"]
                else "未補正の位相だけを表示します。"
                + (spectrum.get("phase_issue") or self.phase.reason)
            )
            _append_section(self.details, "周波数応答の計算", lines)
        elif spectrum is None and "ir" in report["plots"]:
            gate = self.gate.analysis.entries.get(id(report))
            message = gate.error if gate else self.gate.analysis.failures.get(id(report))
            _append_section(
                self.details, "周波数応答の計算", [message or "切り出し後のFFTを計算中…"]
            )
        elif report.get("spectrum_error"):
            _append_section(self.details, "周波数応答の計算", [report["spectrum_error"]])
        self.details.moveCursor(QTextCursor.MoveOperation.Start)

    def _show_details(self, report, overview, notices):
        doc = report["document"]
        self.details.clear()
        _append_section(self.details, "概要", overview)
        _append_section(self.details, "注意点", notices)
        folder = f"セッションフォルダ　{report['path']}"
        if report["kind"] == "calibrate":
            _append_section(self.details, "I/O遅延測定の結果", _calibration_details(doc))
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
            f"接続方式のID {route['host_api']} ／ 入力 ID {route['input_device']} ch {route['input_channel']} ／ 出力 ID {route['output_device']} ch {route['output_channel']}",
        ]
        if report["kind"] == "measure":
            acquisition.insert(1, f"スイープ回数　{doc.get('repetitions', 1)}回")
        _append_section(self.details, "測定条件", acquisition)
        setup = [
            f"{SETUP_LABELS.get(key, key)}　{setup_text(key, value)}"
            for key, value in (doc["setup"] or {}).items()
            if value
        ]
        _append_section(self.details, "機器の設定と配線の記録", setup)
        self.details.moveCursor(QTextCursor.MoveOperation.Start)

    def _set_child_tabs(self, kind):
        # 数値表や詳細はそのページを維持する。次の親にない子タブからは先頭の図へ戻る。
        waveform = kind in ("raw", "ir")
        with QSignalBlocker(self.tabs):
            self.tabs.sync(waveform)
            index = self.tabs.indexOf(self.spectrogram)
            if waveform and index < 0:
                self.tabs.insertTab(1, self.spectrogram, "スペクトログラム")
            elif not waveform and index >= 0:
                if self.tabs.currentWidget() is self.spectrogram:
                    self.tabs.setCurrentWidget(self.graph)
                self.tabs.removeTab(index)
            decay_index = self.tabs.indexOf(self.decay)
            if kind == "ir" and decay_index < 0:
                self.tabs.insertTab(2, self.decay, "残響時間")
            elif kind != "ir" and decay_index >= 0:
                if self.tabs.currentWidget() is self.decay:
                    self.tabs.setCurrentWidget(self.graph)
                self.tabs.removeTab(decay_index)

    @property
    def comparing(self):
        return self.gate.compare.isChecked()

    @property
    def single_mode(self):
        return self._map_mode or self.comparing

    def leave_single(self):
        if self._map_mode:
            self.tabs.setCurrentWidget(self.graph)
        self.gate.compare.setChecked(False)

    def _notify_single_mode(self):
        # 一覧がチェックを更新すると、show_resultsが同期的に呼ばれる。
        # 元の比較に含まれない測定に移っていても、選んだタブを維持する。
        self._changing_mode = True
        try:
            self.single_mode_changed.emit(self.single_mode)
        finally:
            self._changing_mode = False

    def _compare_changed(self, checked):
        previous = self._selected
        if checked:
            self.gate.analysis.keep_comparison(len(self._selected) > 1)
        self._notify_single_mode()
        if not checked:
            self.gate.analysis.keep_comparison(False)
        if previous is self._selected and self._selected:
            # もともと1件だけの場合は一覧の更新通知がない。
            self._draw(keep=True)

    def _gate_changed(self):
        # 裏でFFTが終わっても、ドラッグ中の縦線や入力途中の秒数はそのままにする。
        if self.comparing and not self.gate.toggle.isChecked():
            self.gate.compare.setChecked(False)
            return
        if not self._selected or self._map_mode:
            return
        previous = self.plot_choice.currentData()
        available = self._available_quantities()
        preferred = previous if previous in available else "ir"
        self.plot_choice.select_available(available, preferred)
        self._configure_phase(available, self.phase.toggle.isChecked())
        if previous != preferred or self._display_kind() in _SPECTRA:
            self._draw(keep=True)
        else:
            self._update_view_controls()
        if self.tabs.currentWidget() is self.details:
            self._show_overview(self._report)

    def current_topic(self):
        if not self._report:
            return "results-page"
        if self.tabs.currentWidget() is self.table:
            return "numeric-table"
        return help_topic(self.plot_choice) if self.plot_choice.currentData() else "result-details"

    def set_expanded(self, expanded):
        self._expanded = expanded
        self.plot_choice.setVisible(not expanded and bool(self.plot_choice.currentData()))
        self.decay.set_expanded(expanded)
        self.expand.setText("元に戻す" if expanded else "大きく表示")
        self.expand.setIcon(QIcon("pyrir:close.svg" if expanded else "pyrir:expand.svg"))

    def _map_source_changed(self):
        if self._map_mode:
            self.plot_choice.kind = self.map_source.currentData()
            self._draw()

    def _select_quantity(self, index):
        self.open_view(self.plot_choice.tabData(index))

    def open_view(self, key):
        """ヘルプから開くときも、表示できるタブだけに移る。"""
        if self.waiting_for_single:
            self.leave_single()
        if not self._selected or self.plot_choice.findData(key) < 0:
            return False
        if key in ("details", "conditions"):
            self.tabs.setCurrentWidget(self.details if key == "details" else self.conditions)
            return True

        # スペクトログラムはAの単独表示。比較の復帰で利用可能な量が変わる。
        if self.single_mode and not (key == "spectrogram" and self._map_mode):
            self.leave_single()
        if self.plot_choice.findData(key) < 0 or not self._selected:
            return False
        kind = key
        if key == "decay":
            kind = "ir"
        elif key == "spectrogram":
            kind = self.plot_choice.kind
            if kind not in ("raw", "ir"):
                kind = "ir" if self.plot_choice.findData("ir") >= 0 else "raw"
        if self.tabs.currentWidget() not in (self.graph, self.table):
            self.tabs.setCurrentWidget(self.graph)
        self.plot_choice.kind = kind
        self._draw()
        if key == "decay":
            self.tabs.setCurrentWidget(self.decay)
        if key == "spectrogram":
            self.tabs.setCurrentWidget(self.spectrogram)
        return True

    def _sync_navigation(self):
        view, bar = self.tabs.currentWidget(), self.plot_choice
        key = {
            self.decay: "decay",
            self.spectrogram: "spectrogram",
            self.details: "details",
            self.conditions: "conditions",
        }.get(view, bar.kind)
        bar.sync(key, self.tabs.indexOf(self.conditions) >= 0)
        self.tabs.sync(bar.kind in ("raw", "ir"))
        if self._expanded:
            bar.hide()
        self.map_source.setVisible(view is self.spectrogram)
        if view is self.spectrogram:
            with QSignalBlocker(self.map_source):
                for i in range(self.map_source.count()):
                    self.map_source.model().item(i).setEnabled(
                        bar.findData(self.map_source.itemData(i)) >= 0
                    )
                self.map_source.setCurrentIndex(self.map_source.findData(bar.kind))
        self.view_title.setText(
            _PLOTS[key][0] if key in _PLOTS else self.tabs.tabText(self.tabs.currentIndex())
        )
        is_decay = view is self.decay
        self.view_title.setVisible(not is_decay)
        self.expand.setVisible(not is_decay)
        if self.panel.property("decay") != is_decay:
            self.panel.setProperty("decay", is_decay)
            self.panel.style().unpolish(self.panel)
            self.panel.style().polish(self.panel)
            margin = 0 if is_decay else 14
            self.panel.layout().setContentsMargins(
                margin, 0 if is_decay else 10, margin, 0 if is_decay else 10
            )

    def _select_view(self):
        if self.tabs.currentWidget() is not self.graph:
            self.gate.compare.setChecked(False)
        single = self.tabs.currentWidget() is self.spectrogram
        if self._map_mode != single:
            self._map_mode = single
            self._notify_single_mode()
            if not single:
                # 単独表示中に一時的に外れた系列の手動範囲をここで復帰させる。
                self.gate.select(self._selected, self._report)
        self._update_view_controls()
        self.gate.draw_gate()
        if self.tabs.currentWidget() is self.details and self._report:
            self._show_overview(self._report)

    def _update_view_controls(self):
        self._sync_navigation()
        view = self.tabs.currentWidget()
        self.gate.show_for(self._display_kind(), graph=view is self.graph)
        spectrum = self._display_kind() in _SPECTRA and view is self.graph
        self.frequency_label.setVisible(spectrum)
        self.frequency.setVisible(spectrum)
        self.plot_note.single_line(spectrum)
        self.graph.gesture.single_line(spectrum)
        self.table_source.setVisible(view is self.table and len(self._plotted) > 1)
        self.options.setVisible(
            view in (self.graph, self.table)
            and any(
                not control.isHidden()
                for control in (self.table_source, self.gate, self.phase, self.comparison_note)
            )
        )
        self.decay.select(self._selected, self._report, view is self.decay)
        self.spectrogram.select(
            self._plotted.get("A"), self._display_kind(), view is self.spectrogram
        )

    def show_single_message(self, message):
        """単独表示の読込中や失敗時に、前の測定の図を残さず他のタブへ戻れるようにする。"""
        # 読込中にタブを切り替えても、直前のデータから図を作り直さない。
        self.waiting_for_single = True
        self.phase.reset()
        self._selected = []
        self._table_target = None
        self._report = {}
        self._plots = {}
        self._plotted = {}
        self.spectrogram.clear()
        self.decay.clear()
        if self.comparing:
            # エラーの場合にも「比較」を解除する操作を残す。
            self.figure.clear()
            self.zoom.clear()
            self._show_table()
            self.canvas.draw_idle()
            self.gate.warning.hide()
        else:
            self.gate.hide()
        self.summary.setText(message)
        self.summary.show()
        _set_path_hint(self.summary, "")
        self.comparison_note.hide()

    def _display_kind(self):
        kind = self.plot_choice.currentData()
        return "phase_corrected" if kind == "phase" and self.phase.toggle.isChecked() else kind

    def _choose_table_source(self):
        # 全長と切り出しでFFT結果のオブジェクトは異なる。計算待ちも元の測定を覚えておく。
        letter = self.table_source.currentData()
        self._table_target = next(
            (r for i, r in self._selected if series_style(i)[0] == letter), None
        )
        self._show_table()

    def _show_table(self):
        self.reset_zoom.setEnabled(self.zoom.active)
        kind = self._display_kind()
        report = self._plotted.get(self.table_source.currentData())
        warning = self.gate.warning.text() if kind in _SPECTRA else ""
        if report is None or not kind:
            pending = kind in _SPECTRA and self.gate.pending and not self.waiting_for_single
            self.plot_note.setText(warning or ("FFTを計算中…" if pending else ""))
            self.points.set_series("raw", {"x": [], "y": []})
            return
        series = self.zoom.series(report, kind)
        self.points.set_series(kind, series)
        # 横軸の表示範囲が変わるたびに、同じ表示点を表にも反映する。
        counts = [self.zoom.series(r, kind) for r in self._plotted.values()]
        prefix = f"{len(counts)}件　" if len(counts) > 1 else ""
        if self.comparing:
            counts.append(self.zoom.series(self._selected[0][1], kind))
            prefix = "A　切り出しあり・なし　"
        note = (
            prefix
            + f"全 {sum(s['count'] for s in counts):,} 点のうち {sum(len(s['x']) for s in counts):,} 点を表示。"
        )
        if kind in _SPECTRA:
            if self.gate.pending:
                note = "FFTを計算中…　" + note
            elif not self.comparing:
                note += " 切り出し後のFFT。" if self.gate.active else " 全長IRのFFT。"
            note += " 平坦帯域のみ表示。"
            if kind == "magnitude":
                if self.zoom.held_scale:
                    note = "縦軸を維持しています。「リセット」で全体を表示。　" + note
                note += " 表示下限 −120 dB re 1。"
            elif kind == "phase_corrected":
                note += " 音が伝わる時間は残ります。"
            else:
                note += " I/O遅延を含みます。"
        else:
            note += " 点が多い範囲では、区間ごとの最大値や最小値を表示します。"
        if kind == "ir":
            note += " I/O遅延を含む元の波形です。"
        elif kind == "raw" and any(
            r["document"].get("repetitions", 1) > 1 and "ir" in r["plots"]
            for r in self._plotted.values()
        ):
            note += " 複数回の測定は平均した1回分を表示します。"
        self.plot_note.setText(f"{warning}　{note}" if warning else note)

    def _draw(self, *, keep=False, follow_current=False):
        # チェックを外すと記号が詰まる。数値表は同じ測定を追い、名前の選択時はその測定に移る。
        if (
            not keep
            or follow_current
            or not any(r is self._table_target for _, r in self._selected)
        ):
            self._table_target = None
        kind = self._display_kind()
        self.figure.clear()
        if not kind:
            self._plotted = {}
            self.zoom.clear()
            self.phase.hide()
            self.comparison_note.hide()
            self._update_view_controls()
            self._show_table()
            return
        self._set_child_tabs(kind)
        labels = {series_style(i)[0]: r for i, r in self._selected}
        if self.comparing:
            # 一覧を経由せずに直接表示した場合も、A以外の測定を混ぜない。
            labels = {k: r for k, r in labels.items() if k == "A"}
        # グラフ、数値表、拡大表示には同じFFTの格子を渡す。波形と保存物は常に全長。
        self._plotted = {}
        skipped = []
        for key, original in labels.items():
            if kind in _PHASES:
                series_report = self._spectrum(original)
            elif kind == "magnitude":
                series_report = self.gate.spectrum(original)
            else:
                series_report = original
            if series_report is not None and kind in series_report["plots"]:
                self._plotted[key] = series_report
            elif kind not in original["plots"] or series_report is not None:
                skipped.append(key)
        warnings = [
            f"{key}　{r['spectrum_error']}"
            for key, r in labels.items()
            if r.get("spectrum_error") and not self.gate.active
        ]
        if skipped:
            warnings.append(f"{'・'.join(skipped)} は{_PLOTS[kind][0]}がないため表示できません。")
        # 同じ問題が多数の測定で起こっても、グラフを画面外まで押し出さない。
        note = "　".join(warnings)
        _set_path_hint(self.comparison_note, note)
        if len(note) > 140:
            note = f"{len(skipped)}件を表示から除外しました。" if skipped else ""
            note += "一部のグラフを表示できません。「測定の詳細」を確認してください。"
        self.comparison_note.setText(note)
        self.comparison_note.setVisible(bool(warnings))
        if kind in _PHASES and (self._plotted or (labels and self.gate.pending)):
            # 計算中も参照値は同じ。位相の操作欄を隠して図を上下させない。
            self.phase.show_mode(
                {key: self.phase.value(r) for key, r in labels.items()},
                multiple=len(labels) > 1,
            )
        else:
            self.phase.hide()

        # 時刻・周波数の異なる結果を同じ行に並べない。比較中も表は選んだ1件を示す。
        key = next((k for k in self._plotted if labels[k] is self._table_target), None)
        if key not in self._plotted:
            key = next((k for k in self._plotted if labels[k] is self._report), None)
        with QSignalBlocker(self.table_source):
            self.table_source.clear()
            for letter, r in self._plotted.items():
                self.table_source.addItem(f"{letter}　{Path(r['path']).name}", letter)
            self.table_source.setCurrentIndex(max(0, self.table_source.findData(key)))
        self._update_view_controls()
        axes = self.figure.subplots()
        scale = self.frequency.currentData()
        if kind in _SPECTRA:
            set_response_axes(axes, kind, scale, labels.values(), self.gate.analysis.entries)
        # 拡大時も、線と元データを同じ順番で扱う。Aの2曲線は別の測定として数えない。
        reports = []
        if self.comparing and "A" in self._plotted:
            reports = [labels["A"], self._plotted["A"]]
            plot_gate_comparison(axes, *reports, logarithmic=scale == "log")
        else:
            for i, _ in reversed(self._selected):
                r = self._plotted.get(series_style(i)[0])
                if r is None:
                    continue
                series = r["plots"][kind]
                if kind in _SPECTRA and scale == "linear":
                    from .results_data import frequency_series

                    series = frequency_series(r, kind, logarithmic=False)
                _plot_series(axes, kind, series, i, len(labels) > 1)
                reports.append(r)
        axes.set_xlabel(_PLOTS[kind][1])
        axes.set_ylabel(_PLOTS[kind][2])
        axes.grid(True, alpha=0.6, color="#c5d7e3")
        font = self.graph.plot_font()
        # 多数の凡例でプロットが隠れないよう、多数の場合は左の同色の記号を凡例とする。
        if reports and (self.comparing or 1 < len(labels) <= 8):
            axes.legend(
                prop=font,
                ncols=min(4, len(reports)),
                reverse=True,
                columnspacing=0.9,
                handletextpad=0.45,
                handlelength=2.2 if self.comparing else 1.6,
            ).set_in_layout(False)
        self.graph.style_axes(axes)
        if reports:
            self.zoom.bind(axes, kind, reports, keep=keep)
            self.gate.draw_gate()
        else:
            self.zoom.clear(keep_limits=keep and kind in _SPECTRA)
            axes.set_axis_off()
        self._show_table()
        self.canvas.draw_idle()
