"""励振、保存先と任意のI/O遅延測定を選ぶ。音声機器と数値配列はワーカーが扱う。"""

from __future__ import annotations

import math
import sys
from dataclasses import asdict
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from uuid import uuid4

from PySide6.QtCore import QSignalBlocker, Qt, QTimer, Signal
from PySide6.QtGui import QIcon
from PySide6.QtSvgWidgets import QSvgWidget
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFormLayout,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSizePolicy,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from pyrir.config import (
    CalibrationConfig,
    DelayConfig,
    InverseConfig,
    MeasurementConfig,
    _parse_sweep_repetitions,
)
from pyrir.gui._layout import ColumnPage, QuantityEdit, card
from pyrir.gui._result_messages import AUTO_CONNECTION_PREFIX, SETUP_LABELS, state_text
from pyrir.gui.common import attach_help, help_button
from pyrir.gui.forms import FieldBox, add_field
from pyrir.gui.guide import LOOPBACK_DIAGRAM
from pyrir.gui.monitor import MonitorPanel
from pyrir.gui.overview import MeasurementOverview
from pyrir.gui.preparation import CalibrationFeedback, PreparationPanel
from pyrir.loopback import LoopbackSetup

# 時間はコアと同じ秒で入力し、標本数の丸め・帯域等の制約はMeasurementConfigに任せる。
_SWEEP = (
    ("output_level_dbfs", "測定信号の出力レベル（peak dBFS）", "p05"),
    ("start_frequency_hz", "スイープ開始周波数（Hz）", "p02"),
    ("stop_frequency_hz", "スイープ終了周波数（Hz）", "p03"),
    ("sweep_duration_s", "スイープ時間（秒）", "p04"),
    ("pre_silence_s", "再生前の無音時間（秒）", "p06"),
    ("post_silence_s", "再生後の録音時間（秒）", "p07"),
    ("fade_in_s", "フェードイン（秒）", "p08"),
    ("fade_out_s", "フェードアウト（秒）", "p09"),
    ("passband_start_hz", "平坦帯域の下端（Hz）", "p10"),
    ("passband_stop_hz", "平坦帯域の上端（Hz）", "p11"),
)
# 薄い文字の記入例は申告として保存しない。どの欄も空欄で測定できる。
_SETUP = (
    ("driver", "driver-name", "Yamaha Steinberg USB Driver"),
    ("driver_version", "driver-version", "2.1.6（ドライバの設定画面で確認）"),
    ("driver_buffer", "driver-buffer", "Standard、256サンプル"),
    ("input_mode", "input-mode", "入力1・LINE（ライン入力）"),
    ("dsp", "dsp-settings", "EQとコンプレッサーはオフ"),
    ("connection_id", "p50", "12月14日・起動1（自分で付ける名前）"),
    ("input_gain", "input-gain", "入力1のつまみは10時"),
    ("output_gain", "output-gain", "アンプの音量は−20 dB"),
)
_USE_REFERENCE = "同じ接続のまま、この結果を次のRIR測定に使う"


# 画面で新しく作る測定の初期値。CLI、API、保存済みの測定信号の設定は変えない。
_DEFAULT_SIGNAL = MeasurementConfig(sweep_duration_s=5)
_DEFAULT_SWEEPS = 5


def _text(message: str) -> QLabel:
    label = QLabel(message)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    return label


def _help_note(message: str, topic: str) -> QWidget:
    """入力欄のない説明にも、右端にその手順を開くボタンを置く。"""
    note = QWidget()
    row = QHBoxLayout(note)
    row.setContentsMargins(0, 0, 0, 0)
    lines = QVBoxLayout()
    for line in message.splitlines():
        lines.addWidget(_text(line))
    row.addLayout(lines, 1)
    row.addWidget(help_button(note, topic))
    return note


def _form(title: str, layout: QVBoxLayout) -> QFormLayout:
    panel = QGroupBox(title)
    form = QFormLayout(panel)
    form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
    form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
    layout.addWidget(panel)
    return form


def _folder_picker(title: str, parent: QWidget) -> tuple[QLineEdit, QPushButton]:
    entry = QLineEdit()
    browse = QPushButton("選択…")
    browse.setAccessibleName(f"{title}を選択")

    def choose():
        path = QFileDialog.getExistingDirectory(parent, title, entry.text())
        if path:
            entry.setText(path)

    browse.clicked.connect(choose)
    return entry, browse


def _folder(form: QFormLayout, title: str, topic: str, parent: QWidget) -> QLineEdit:
    entry, browse = _folder_picker(title, parent)
    add_field(form, title, entry, topic, browse)
    return entry


def _share_text(original: QLineEdit, other: QLineEdit) -> None:
    """両タブで次の保存先を編集できる。入力中の欄へ書き戻すと選択やUndoが失われる。"""

    def copy_to(target: QLineEdit, text: str):
        if target.text() != text:
            target.setText(text)

    other.setText(original.text())
    original.textChanged.connect(lambda text: copy_to(other, text))
    other.textChanged.connect(lambda text: copy_to(original, text))


def _reveal_on_expand(toggle: QCheckBox, page: ColumnPage, target: QWidget) -> None:
    """クリックで開く内容が画面外でも先頭を見せる。ヘルプからの移動は妨げない。"""

    def reveal(checked: bool):
        if checked:
            QTimer.singleShot(0, page, lambda: page.ensureWidgetVisible(target, 0, 70))

    toggle.clicked.connect(reveal)


def _number(entry: QLineEdit, *, integer: bool = False) -> float | int:
    try:
        if integer:
            return int(entry.text())
        value = float(entry.text())
        if not math.isfinite(value):
            raise ValueError
        return value
    except ValueError as error:
        # 貼り付けた長い文字列を通知欄で繰り返すと、ウィンドウが画面外へ広がる。
        expected = "整数" if integer else "数値"
        raise ValueError(f"「{entry.accessibleName()}」に{expected}を入力してください。") from error


def _memory_bytes(text: str) -> int:
    """画面のGiBを整数byteへ切り下げ、入力された上限を超えないようにする。"""
    try:
        gib = Decimal(text)
        # 極端な指数を巨大な整数に展開しない。1 byte = 約9.31×10^-10 GiB。
        if not gib.is_finite() or gib <= 0 or not -10 <= gib.adjusted() <= 9:
            raise ValueError
        numerator, denominator = gib.as_integer_ratio()
        budget = numerator * 2**30 // denominator
        if not 1 <= budget <= sys.maxsize:
            raise ValueError
        return budget
    except (InvalidOperation, ValueError) as error:
        raise ValueError(
            "「使用メモリの上限」に0より大きい数値を入力してください（4 GiBなら 4）。"
        ) from error


def _required(entry: QLineEdit) -> str:
    if not entry.text().strip():
        raise ValueError(f"「{entry.accessibleName()}」を指定してください。")
    return entry.text()


def _session_name() -> str:
    return f"pyrir-{datetime.now():%Y%m%d-%H%M%S}-{uuid4().hex[:6]}"


def _trial_records(report: dict) -> str:
    """各回の遅延時間は測定時に記録されたサンプルレートから求める。"""
    rate = report.get("settings", {}).get("selection", {}).get("sample_rate_hz")
    included = set((report.get("calibration") or {}).get("included_trial_ids", ()))
    lines = []
    for index, trial in enumerate(report.get("attempts", ()), 1):
        lag = trial.get("lag_samples")
        if lag is None:
            value = "算出不可"
        else:
            value = f"{lag:.6f} サンプル"
            if rate:
                value = f"{lag * 1000 / rate:.6f} ms　／　" + value
        label = "中央値の対象" if trial["trial_id"] in included else "対象外"
        lines.append(f"{index}回目　{label}　{value}")
    return "\n".join(lines)


class MeasurementPage(QWidget):
    """実行ボタンで初めてリクエストを渡す。表示・ページ切替・設定変更では音を出さない。"""

    phase_requested = Signal()
    review_requested = Signal(str)
    start_requested = Signal(str)
    inspect_excitation_requested = Signal(dict)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._rate: float | None = _DEFAULT_SIGNAL.sample_rate_hz
        self._signal: MeasurementConfig | None = None
        self._connection_issue = ""
        self._cycle_seconds: float | None = None
        self._sweep_issue = ""
        self._reviewed: dict | None = None
        self._generated_fields: dict[str, str] | None = None
        self._capture_requested = False
        self._connection_id = AUTO_CONNECTION_PREFIX + uuid4().hex
        self.sweep: dict[str, QLineEdit] = {}
        self.setup_fields: dict[str, QLineEdit] = {}

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        self.tabs = QTabWidget()
        # QTabWidgetの既定の最小サイズは最も長いタブに引きずられる。
        # 狭い表示では本文をスクロールし、録再操作の位置はウィンドウ内に保つ。
        self.tabs.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)
        layout.addWidget(self.tabs, 1)
        main = self._tab("測定条件")
        monitor = self._tab("レベルモニター")
        self._monitor_index = self.tabs.indexOf(monitor)
        self._calibration_tab = self._tab("I/O遅延の測定")
        self.monitor = MonitorPanel()
        self.monitor_signal = self.monitor.signal_description
        monitor_column = monitor.column()
        monitor_column.addWidget(self.monitor)
        monitor_column.addStretch()

        # 表示を折り畳んでも編集値は保ち、同じ値で検査・実行する。
        settings, summary = main.column(), main.column()
        self.details = QWidget()
        details = QVBoxLayout(self.details)
        details.setContentsMargins(0, 0, 0, 0)
        self.show_details = QCheckBox("詳細設定を表示")
        attach_help(self.show_details, "advanced")
        self._build_sweep(settings, summary, details)
        self._build_source(details)
        settings.addWidget(self.details)
        self.details.hide()
        self.show_details.toggled.connect(self.details.setVisible)
        self._build_save(summary, details)

        wiring, delay = self._calibration_tab.column(), self._calibration_tab.column()
        self._build_calibration_start(wiring)
        self._build_setup(wiring)
        self._build_reference(delay)
        _reveal_on_expand(self.show_details, main, self.sweep["fade_in_s"])
        for toggle, target in (
            (self.record_toggle, self.setup_fields["driver"]),
            (self.search_toggle, self.search_start),
            (self.trials_toggle, self.trial_summary),
            (self.reference_toggle, self.ref_bundle),
        ):
            _reveal_on_expand(toggle, self._calibration_tab, target)
        self.directory.textChanged.connect(self._update_path)
        self.name.textChanged.connect(self._update_path)
        self._build_actions(summary, layout)
        for column in (settings, summary, wiring, delay):
            column.addStretch()
        self.tabs.currentChanged.connect(lambda index: self.actions.setVisible(index == 0))

        for field in (
            self.sweep_repetitions,
            self.memory,
            self.alpha,
            self.search_start,
            self.search_stop,
            self.repetitions,
            *self.setup_fields.values(),
        ):
            field.textChanged.connect(self._update_issue)
        self._update_source()
        self._update_path()
        self._update_wav()

    def _tab(self, title: str) -> ColumnPage:
        scroll = ColumnPage()
        self.tabs.addTab(scroll, title)
        return scroll

    def _build_sweep(self, main, summary, details):
        signal, panel, heading = card("測定信号")
        main.addWidget(signal)
        heading.addWidget(help_button(signal, "conditions"))
        heading.addStretch()
        self.reset_sweep = QPushButton(QIcon("pyrir:reset.svg"), "初期値に戻す")
        self.reset_sweep.setProperty("link", True)
        self.reset_sweep.setToolTip(
            "スイープと回数を初期値に戻します。保存先や測定のメモは変わりません。"
        )
        self.reset_sweep.clicked.connect(self._reset_sweep)
        heading.addWidget(self.reset_sweep)
        basic = QGridLayout()
        basic.setColumnStretch(0, 1)
        basic.setColumnStretch(1, 1)
        basic.setHorizontalSpacing(16)
        basic.setVerticalSpacing(9)
        panel.addLayout(basic)
        self.method = QComboBox()
        self.method.setMinimumHeight(41)
        self.method.addItems(["対数サインスイープ", "M系列信号（今後対応予定）"])
        self.method.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self.method.model().item(1).setEnabled(False)
        basic.addWidget(FieldBox("測定に使う信号", self.method, "excitation-method"), 0, 0)
        advanced = _form("スイープの詳細", details)
        visible = {
            "output_level_dbfs": (0, 1, "出力レベル", "dBFS"),
            "start_frequency_hz": (1, 0, "開始周波数", "Hz"),
            "stop_frequency_hz": (1, 1, "終了周波数", "Hz"),
            "sweep_duration_s": (2, 0, "スイープ時間", "秒"),
            "pre_silence_s": (3, 0, "再生前の無音", "秒"),
            "post_silence_s": (3, 1, "再生後の録音", "秒"),
        }
        for key, title, topic in _SWEEP:
            value = str(getattr(_DEFAULT_SIGNAL, key)).removesuffix(".0")
            if key in visible:
                row, column, label, unit = visible[key]
                entry = QuantityEdit(value, unit)
                entry.setMinimumHeight(41)
                basic.addWidget(FieldBox(label, entry, topic, accessible_name=title), row, column)
            else:
                entry = QLineEdit(value)
                add_field(advanced, title, entry, topic)
            entry.setMinimumWidth(entry.fontMetrics().horizontalAdvance("000000.00") + 20)
            self.sweep[key] = entry
            entry.textChanged.connect(self._sweep_changed)
        self.sweep_repetitions = QuantityEdit(str(_DEFAULT_SWEEPS), "回")
        self.sweep_repetitions.setMinimumHeight(41)
        self.sweep_repetitions.setPlaceholderText("1以上の整数")
        basic.addWidget(FieldBox("スイープ回数", self.sweep_repetitions, "p57"), 2, 1)
        panel.addWidget(self.show_details)

        time_panel, timing, timing_heading = card("合計録音時間")
        summary.addWidget(time_panel)
        self.total = QLabel()
        font = self.total.font()
        font.setPointSizeF(font.pointSizeF() * 1.6)
        font.setBold(True)
        self.total.setFont(font)
        timing_heading.addStretch()
        timing_heading.addWidget(self.total)
        self.duration = _text("")
        self.duration.setProperty("muted", True)
        timing.addWidget(self.duration)
        self.overview = MeasurementOverview()
        timing.addWidget(self.overview)
        inverse_form = _form("逆フィルタの設計", details)
        inverse = InverseConfig()
        self.alpha = QLineEdit(str(inverse.regularization_alpha))
        self.memory = QLineEdit(f"{inverse.memory_budget_bytes / 2**30:g}")
        add_field(inverse_form, "正則化係数 α", self.alpha, "p15")
        add_field(inverse_form, "使用メモリの上限（GiB）", self.memory, "p16")

    def _reset_sweep(self):
        # 保存信号を読み込んでいる間は、その値を画面の初期値で上書きしない。
        if self.source_mode.currentIndex() != 0:
            return
        for key, entry in self.sweep.items():
            with QSignalBlocker(entry):
                entry.setText(str(getattr(_DEFAULT_SIGNAL, key)).removesuffix(".0"))
        self.sweep_repetitions.setText(str(_DEFAULT_SWEEPS))
        self._sweep_changed()

    def _build_source(self, details):
        form = _form("測定信号の再利用", details)
        self.source_mode = QComboBox()
        self.source_mode.addItems(["画面の設定から生成", "保存済みの測定信号を使う"])
        add_field(form, "測定信号の選び方", self.source_mode, "p48")
        self.source_bundle = _folder(form, "保存済みの測定信号フォルダ", "signal-folder", self)
        self.source_id = QLineEdit()
        add_field(form, "信号の記録ID", self.source_id, "signal-id")
        self.inspect = QPushButton("保存済みの測定信号を確認（無音）")
        attach_help(self.inspect, "inspect-excitation")
        self.inspect.clicked.connect(self._inspect)
        form.addRow(self.inspect)
        self.source_summary = _text("")
        form.addRow(self.source_summary)
        notes = _form("機器・配置のメモ", details)
        self.placement = QLineEdit()
        self.placement.setPlaceholderText("例　マイクの型番や向き、スピーカーとの距離、室温")
        add_field(notes, "音響配置メモ（任意）", self.placement, "p52")
        notes.addRow(
            _text(
                "このメモは「レベル確認」で保存します。"
                "RIR測定では、I/O遅延測定の結果を使わないときに保存します。"
            )
        )
        self.source_mode.currentIndexChanged.connect(self._update_source)
        self.source_bundle.textChanged.connect(self._update_source)
        self.source_id.textChanged.connect(self._update_source)

    def _build_calibration_start(self, calibration):
        first = _form("１　ループバック接続と保存先設定", calibration)
        first.addRow(
            _help_note(
                "同じ機器のライン出力とライン入力をケーブル1本でつなぎます。",
                "loopback",
            )
        )
        self.loopback_diagram = QSvgWidget()
        self._diagram_svg = LOOPBACK_DIAGRAM.read_text(encoding="utf-8")
        self._channels = None
        self.set_channels(None, None)
        self.loopback_diagram.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.loopback_diagram.setFixedHeight(144)
        first.addRow(self.loopback_diagram)
        safety = _text(
            "配線前にスピーカーを消音し、出力音量と入力ゲインを下げてください。"
            "ダイレクトモニターとファンタム電源（+48 V）を切り、入力を LINE にします。"
        )
        safety.setProperty("attention", True)
        first.addRow(safety)
        self.calibration_parent, browse = _folder_picker("I/O遅延測定の保存先", self)
        self.calibration_name = QLineEdit()
        first.addRow(
            FieldBox("I/O遅延測定の保存先", self.calibration_parent, "calibration-parent", browse)
        )
        first.addRow(FieldBox("セッション名", self.calibration_name, "calibration-name"))
        _share_text(self.directory, self.calibration_parent)
        _share_text(self.name, self.calibration_name)

    def set_channels(self, in_ch: int | None, out_ch: int | None) -> None:
        """図に使うのは画面の1始まりの番号。端子が未選択のときは番号を空ける。"""
        if self._channels == (in_ch, out_ch):
            return
        self._channels = in_ch, out_ch
        input_name = f"LINE IN {in_ch}" if in_ch else "LINE IN"
        output_name = f"LINE OUT {out_ch}" if out_ch else "LINE OUT"
        svg = (
            self._diagram_svg.replace("LINE OUT 1", output_name)
            .replace("LINE IN 1", input_name)
            .replace("ライン出力1", output_name)
            .replace("ライン入力1", input_name)
        )
        self.loopback_diagram.load(svg.encode("utf-8"))
        self.loopback_diagram.renderer().setAspectRatioMode(Qt.AspectRatioMode.KeepAspectRatio)
        self.loopback_diagram.setAccessibleName(
            f"同じ機器の{output_name}から{input_name}へケーブルを1本つなぎます。"
        )

    def _build_setup(self, calibration):
        setup = _form("２　機器の設定の記録", calibration)
        self.record_toggle = QCheckBox("記録欄を表示（任意）")
        attach_help(self.record_toggle, "p49")
        row = QHBoxLayout()
        row.addWidget(self.record_toggle)
        row.addStretch()
        row.addWidget(help_button(self.record_toggle, "p49"))
        setup.addRow(row)
        self._auto_driver: str | None = None
        for key, topic, example in _SETUP:
            editor = QLineEdit()
            editor.setPlaceholderText(f"例　{example}")
            add_field(setup, SETUP_LABELS[key], editor, topic)
            self.setup_fields[key] = editor
        self.setup_fields["driver"].textChanged.connect(self._keep_driver_edit)

        def show_fields(visible):
            # 表示のみ切り替える。入力したメモは閉じても保存・照合の対象。
            for index in range(1, setup.rowCount()):
                setup.setRowVisible(index, visible)

        self.record_toggle.toggled.connect(show_fields)
        show_fields(False)

    def _keep_driver_edit(self, text: str) -> None:
        if self._auto_driver != text:
            self._auto_driver = None

    def set_connection_check(self, report: dict | None) -> None:
        """手入力を優先し、接続テストで確認できたASIOの表示名だけを自動入力する。"""
        driver = self.setup_fields["driver"]
        if driver.text().strip() and self._auto_driver is None:
            return
        if report and report.get("status") == "passed":
            source = report["inventory"]["devices"][report["selection"]["input_device"]]
            if "asio" in source["host_api_name"].casefold():
                self._auto_driver = source["name"]
                driver.setText(self._auto_driver)
                return
        if self._auto_driver is not None:
            driver.clear()

    def _build_reference(self, calibration):
        run = _form("３　I/O遅延測定の実施", calibration)
        self.calibration_signal = _text("")
        run.addRow(self.calibration_signal)
        self.repetitions = QLineEdit(str(CalibrationConfig().repetitions))
        add_field(run, "I/O遅延測定の試行数", self.repetitions, "p17")
        self.bounded = QCheckBox("遅れがばらついたら5回追加（最大10回）")
        extra = QHBoxLayout()
        attach_help(self.bounded, "p55")
        extra.addWidget(self.bounded, 1)
        extra.addWidget(help_button(self.bounded, "p55"))
        run.addRow(extra)
        self._regular_repetitions = self.repetitions.text()
        self.bounded.toggled.connect(self._set_bounded)
        delay = DelayConfig()
        self.search_start = QLineEdit(str(delay.search_start_s))
        self.search_stop = QLineEdit(str(delay.search_stop_s))
        self.search_toggle = QCheckBox("主ピークの探索範囲を表示")
        run.addRow(self.search_toggle)
        self.search_fields = QWidget()
        search = QFormLayout(self.search_fields)
        search.setContentsMargins(0, 0, 0, 0)
        search.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        add_field(search, "主ピーク探索の下限（秒）", self.search_start, "p19")
        add_field(search, "主ピーク探索の上限（秒）", self.search_stop, "p20")
        run.addRow(self.search_fields)
        self.search_fields.hide()
        self.search_toggle.toggled.connect(self.search_fields.setVisible)
        attach_help(self.search_toggle, "p19")
        self.calibrate = QPushButton("I/O遅延測定を開始（測定信号を出力）")
        self.calibrate.setProperty("primary", True)
        attach_help(self.calibrate, "calibrate")
        self.calibrate.clicked.connect(lambda: self.start_requested.emit("calibrate"))
        self.calibration_feedback = CalibrationFeedback()
        run.addRow(self.calibration_feedback)
        run.addRow(self.calibrate)

        reference = _form("４　I/O遅延測定の結果とRIR測定への反映", calibration)
        self.delay_history = QComboBox()
        self.delay_history.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self.delay_history.setAccessibleName("測定データ一覧から選択")
        self.delay_history.setPlaceholderText("測定データ一覧から選択…")
        self.delay_history.activated.connect(self._request_review)
        self._reviewed_session: tuple[str, str] | None = None
        attach_help(self.delay_history, "history")
        self.delay_history.hide()
        reference.addRow(self.delay_history)
        self.calibration_status = _text("—")
        self.calibration_spread = _text("—")
        self.calibration_median = _text("—")
        reference.addRow("I/O遅延測定の結果", self.calibration_status)
        reference.addRow("I/O遅延の中央値", self.calibration_median)
        reference.addRow("遅延の最大値と最小値の差", self.calibration_spread)
        self.calibration_note = _text("")
        reference.addRow(self.calibration_note)
        self.calibration_note.hide()
        self.trials_toggle = QCheckBox("各回の記録を表示")
        attach_help(self.trials_toggle, "calibrate")
        self.trials_toggle.hide()
        self.reference_toggle = QCheckBox("測定結果のフォルダとIDを表示")
        attach_help(self.reference_toggle, "calibration-folder")
        disclosure = QHBoxLayout()
        disclosure.addWidget(self.trials_toggle)
        disclosure.addWidget(self.reference_toggle)
        disclosure.addStretch()
        reference.addRow(disclosure)
        self.trial_summary = _text("")
        reference.addRow(self.trial_summary)
        self.trial_summary.hide()
        self.trials_toggle.toggled.connect(self.trial_summary.setVisible)
        self.reference_fields = QWidget()
        identifiers = QFormLayout(self.reference_fields)
        identifiers.setContentsMargins(0, 0, 0, 0)
        identifiers.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        reference.addRow(self.reference_fields)
        self.reference_fields.hide()
        self.reference_toggle.toggled.connect(self.reference_fields.setVisible)
        self.ref_bundle = _folder(
            identifiers, "I/O遅延測定結果のフォルダ", "calibration-folder", self
        )
        self.ref_bundle.setPlaceholderText("測定が終わると自動で入ります")
        self.ref_id = QLineEdit()
        self.ref_id.setPlaceholderText("測定結果から自動で入ります")
        add_field(identifiers, "測定結果のID", self.ref_id, "calibration-id")
        self.block = QLineEdit()
        self.block.setPlaceholderText("測定結果から自動で入ります")
        add_field(identifiers, "測定ブロックID", self.block, "p53")
        self.reference_clock = QLineEdit()
        # 旧版とCLIでは空白も含めて記録文をそのまま照合する。長い保存文を
        # QLineEditの既定（32,767文字）で切り詰めて別の条件にしない。
        self.reference_clock.setMaxLength(2**31 - 1)
        self.reference_clock.setPlaceholderText(
            "以前の結果を手動で指定するときは、保存した文をそのまま入力"
        )
        clock_row = identifiers.rowCount()
        add_field(
            identifiers, "測定時のクロックの記録（任意）", self.reference_clock, "calibration-clock"
        )
        identifiers.setRowVisible(clock_row, False)
        self.use_reference = QCheckBox(_USE_REFERENCE)
        apply = QHBoxLayout()
        attach_help(self.use_reference, "p21")
        self.use_reference.setAccessibleName("RIR測定への反映")
        apply.addWidget(self.use_reference, 1)
        apply.addWidget(help_button(self.use_reference, "p21"))
        reference.addRow(apply)
        reference.addRow(
            _text("RIRの測定前にループバック接続をマイクとスピーカーの接続に戻して下さい。")
        )
        next_actions = QHBoxLayout()
        self.saved_phase = QPushButton("保存済みの位相を補正")
        self.saved_phase.setProperty("link", True)
        attach_help(self.saved_phase, "phase-delay")
        self.saved_phase.clicked.connect(self.phase_requested)
        next_actions.addWidget(self.saved_phase)
        next_actions.addStretch()
        self.back_to_setup = QPushButton("測定条件へ")
        self.back_to_setup.clicked.connect(lambda: self.tabs.setCurrentIndex(0))
        next_actions.addWidget(self.back_to_setup)
        reference.addRow(next_actions)

        def reference_changed():
            self._clear_reference_clock()
            self._show_verdict("未確認" if self.ref_bundle.text().strip() else "—")
            identifiers.setRowVisible(
                clock_row, bool(self.ref_bundle.text().strip() and self.ref_id.text().strip())
            )

        for field in (self.ref_bundle, self.ref_id, self.block):
            field.textChanged.connect(reference_changed)
        self.reference_clock.textChanged.connect(self._clear_selection)
        self.use_reference.toggled.connect(self._update_wav)

    def _set_bounded(self, bounded: bool):
        if bounded:
            self._regular_repetitions = self.repetitions.text()
        self.repetitions.setText("5" if bounded else self._regular_repetitions)
        self.repetitions.setDisabled(bounded)
        self._update_calibration_plan()

    def _build_save(self, main, details):
        save, layout, _ = card("保存先")
        main.addWidget(save)
        self.directory, browse = _folder_picker("保存先の親フォルダ", self)
        self.name = QLineEdit(_session_name())
        for field in (self.directory, browse, self.name):
            field.setMinimumHeight(41)
        fields = QHBoxLayout()
        fields.setSpacing(14)
        fields.addWidget(
            FieldBox(
                "親フォルダ", self.directory, "p29", browse, accessible_name="保存先の親フォルダ"
            ),
            1,
        )
        fields.addWidget(
            FieldBox("セッション名", self.name, "session-name", accessible_name="新規セッション名"),
            1,
        )
        layout.addLayout(fields)
        self.preparation = PreparationPanel()
        self.path_label = self.preparation.path
        layout.addWidget(self.path_label)
        wav = _form("他のソフトで使うWAVファイル", details)
        self.wav = QCheckBox("float32 WAVも保存する")
        self.wav.setChecked(True)
        add_field(wav, "WAVの保存", self.wav, "p30")
        self.wav_mode = QComboBox()
        self.wav_mode.addItem("全長IR", "full")
        self.wav_mode.addItem("① 計算による遅れを除去（0秒から保存）", "lag_zero")
        self.wav_mode.addItem("② 計算による遅れとI/O遅延を除去（未対応）")
        self.wav_mode.model().item(2).setEnabled(False)
        self.wav_mode.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        add_field(wav, "IRのWAV形式", self.wav_mode, "p33")
        self.wav_description = _text("")
        wav.addRow(self.wav_description)
        self.wav.toggled.connect(self._update_wav)
        self.wav_mode.currentIndexChanged.connect(self._update_wav)

    def _build_actions(self, main, layout):
        self.previous, levels, _ = card("前回の録音（レベル確認・本測定）")
        self.level_report = _text("")
        levels.addWidget(self.level_report)
        main.addWidget(self.previous)
        # スクロールする測定条件と区別し、確認事項と実行ボタンを同じ固定領域に置く。
        self.actions = QWidget()
        self.actions.setObjectName("measurementActions")
        controls = QHBoxLayout(self.actions)
        controls.setContentsMargins(12, 8, 12, 10)
        controls.setSpacing(8)
        self.reference_state = self.preparation.reference
        controls.addWidget(self.preparation, 1)
        self.reference_state.clicked.connect(
            lambda: self.tabs.setCurrentWidget(self._calibration_tab)
        )
        self.use_reference.toggled.connect(self._update_reference_state)
        self._update_reference_state()
        self.level = QPushButton(QIcon("pyrir:meter.svg"), "レベル確認")
        self.measure = QPushButton(QIcon("pyrir:play.svg"), "測定開始")
        for button in (self.level, self.measure):
            button.setMinimumSize(130, 44)
        self.measure.setProperty("primary", True)
        self.level.setAccessibleName("レベル確認（音が出ます）")
        self.measure.setAccessibleName("測定開始（音が出ます）")
        self.measure.clicked.connect(lambda: self.start_requested.emit("measure"))
        self.level.clicked.connect(lambda: self.start_requested.emit("level_check"))
        controls.addWidget(self.level)
        controls.addWidget(self.measure)
        layout.addWidget(self.actions)
        attach_help(self.level, "level-check")
        attach_help(self.measure, "measure")

    def _destination(self, *, calibration: bool = False) -> Path:
        # 編集中の画面の項目名で案内する。両画面の内容は _share_text で同期済み。
        directory = self.calibration_parent if calibration else self.directory
        session = self.calibration_name if calibration else self.name
        try:
            parent = Path(_required(directory)).expanduser().absolute()
        except (RuntimeError, OSError) as error:
            raise ValueError("保存先の親フォルダを確認してください。") from error
        name = _required(session)
        if Path(name).name != name or name in (".", ".."):
            raise ValueError(
                f"「{session.accessibleName()}」には、新しく作るフォルダの名前だけを入力してください。"
            )
        return parent / name

    def _update_path(self):
        try:
            path = self._destination()
        except ValueError as error:
            self.path_label.setText(str(error))
        else:
            self.path_label.setText(str(path))
        self._update_calibration_plan()

    def _update_issue(self):
        # 実行前と同じ値の検査だけを使う。保存先の予約・機器の照会・録再はしない。
        issue = self._sweep_issue
        count = None
        if not issue:
            try:
                count = _parse_sweep_repetitions(self.sweep_repetitions.text())
                self._analysis_settings("measure")
            except (ValueError, TypeError, OverflowError) as error:
                issue = str(error)
        self._update_duration(count)
        self._update_calibration_plan()
        self.preparation.issue.setText(issue)
        self.preparation.issue.setVisible(bool(issue))

    def _trial_count(self) -> int:
        if self.bounded.isChecked():
            return 5
        try:
            return CalibrationConfig(
                repetitions=_number(self.repetitions, integer=True)
            ).repetitions
        except ValueError as error:
            raise ValueError("I/O遅延測定の試行数は1以上の整数にしてください。") from error

    def set_connection_status(self, problem: str, test: str):
        self.preparation.set_connection(problem, test)
        self._connection_issue = problem
        self._update_calibration_plan()

    def _update_calibration_plan(self):
        # 本測定の反復数や参照用IDはI/O遅延測定の入力に含めない。ファイルの存在や機器は開始後に調べる。
        signal = self._signal
        if signal is None:
            self.calibration_signal.setText(
                "「接続」と「測定条件」で測定信号の設定を確認してください。"
            )
        else:
            kind = "保存済みの信号" if self._reviewed else "スイープ"
            self.calibration_signal.setText(
                f"1回 {self._cycle_seconds:g} 秒　・　設定 {signal.output_level_dbfs:g} dBFS　・　{kind} {signal.sweep_duration_s:g} 秒"
            )
        if self._connection_issue:
            self.calibration_feedback.plan("「接続」画面　" + self._connection_issue)
            return
        try:
            self._destination(calibration=True)
            if signal is None:
                raise ValueError(
                    self._sweep_issue or "「接続」でサンプルレートを確認してください。"
                )
            self._analysis_settings("calibrate")
            count = self._trial_count()
        except (ValueError, TypeError, OverflowError) as error:
            self.calibration_feedback.plan(str(error))
            return
        attempts = "まず5回、必要な場合はさらに5回" if self.bounded.isChecked() else f"{count}回"
        self.calibration_feedback.plan(
            "", f"{attempts}測ります。配線と音量を確認してから開始してください。"
        )

    def _update_wav(self):
        self.wav_mode.setEnabled(self.wav.isChecked())
        reason = "②はI/O遅延を測定済みでも現在は選べません。"
        if not self.use_reference.isChecked():
            reason += " このオプション選択はI/O遅延の事前測定が必要です。"
        self.wav_description.setText(
            "WAVの設定にかかわらず、PyRIRにはインパルス応答（IR）の全長を保存します。"
            "①のWAVでは0秒より前の部分を省きます。機器の遅れは残ります。" + reason
        )

    def _update_reference_state(self):
        self.preparation.set_reference(self.use_reference.isChecked())
        self._update_issue()

    def _clear_selection(self):
        self.use_reference.setChecked(False)
        self.use_reference.setText(
            "接続とクロックを確認し、この結果を次のRIR測定に使う"
            if self.reference_clock.text().strip()
            else _USE_REFERENCE
        )

    def _clear_reference_clock(self):
        self._clear_selection()
        self.reference_clock.clear()
        self.reference_clock.setReadOnly(False)

    def _inspect(self):
        self._update_source()
        if not self.source_bundle.text().strip() or not self.source_id.text().strip():
            self.source_summary.setText(
                "測定信号のフォルダを選び、「信号の記録ID」を入力してください。"
            )
            return
        self.inspect_excitation_requested.emit(
            {"bundle": self.source_bundle.text(), "record_id": self.source_id.text()}
        )

    def _update_source(self):
        self._reviewed = None
        stored = self.source_mode.currentIndex() == 1
        self.reset_sweep.setDisabled(stored)
        self.source_bundle.setEnabled(stored)
        self.source_id.setEnabled(stored)
        self.inspect.setEnabled(stored)
        # 保存済み励振の選択中に生成用の値を見せると、実際の出力レベルを誤認する。
        # 生成用の入力（編集中の文字列も含む）は別に保ち、切替時に戻す。
        if stored and self._generated_fields is None:
            self._generated_fields = {k: entry.text() for k, entry in self.sweep.items()}
        if stored or self._generated_fields is not None:
            for key, entry in self.sweep.items():
                with QSignalBlocker(entry):
                    entry.setText("" if stored else self._generated_fields[key])
                entry.setReadOnly(stored)
        if not stored:
            self._generated_fields = None
        self.source_summary.setText(
            "フォルダと記録IDを指定し、「保存済みの測定信号を確認（無音）」を押してください。"
            if stored
            else ""
        )
        self._sweep_changed()

    def set_excitation(self, report: dict):
        """画面側でも照会した出所を照合する。実行時の完全な読込・照合はワーカーが担当する。"""
        if (
            self.source_mode.currentIndex() != 1
            or report["record_id"] != self.source_id.text()
            or Path(report["bundle"]).absolute() != Path(self.source_bundle.text()).absolute()
        ):
            return
        config = MeasurementConfig(**report["measurement"])
        self._reviewed = report.copy()
        for key, entry in self.sweep.items():
            with QSignalBlocker(entry):
                entry.setText(str(getattr(config, key)))
        peak = report["output_peak_dbfs"]
        peak_label = "無音（全ゼロ）" if peak is None else f"{peak:.2f} dBFS"
        self.source_summary.setText(
            f"確認済み　サンプルレート {config.sample_rate_hz:g} Hz　"
            f"スイープ {config.start_frequency_hz:g}～{config.stop_frequency_hz:g} Hz、{config.sweep_duration_s:g} 秒\n"
            f"出力レベルの設定 {config.output_level_dbfs:g} dBFS　保存した信号のピーク {peak_label}"
        )
        self._sweep_changed()

    def _config(self, rate: float) -> MeasurementConfig:
        if self.source_mode.currentIndex() == 1:
            if self._reviewed is None:
                raise ValueError(
                    "「測定条件」で「詳細設定を表示」にチェックを入れ、「保存済みの測定信号を確認（無音）」を押してください。"
                )
            config = MeasurementConfig(**self._reviewed["measurement"])
            if config.sample_rate_hz != rate:
                raise ValueError(
                    f"接続設定は {rate:g} Hz です。「接続」でサンプルレートを"
                    f"保存した信号と同じ {config.sample_rate_hz:g} Hz にしてください。"
                )
            return config
        values = {key: _number(entry) for key, entry in self.sweep.items()}
        try:
            return MeasurementConfig(sample_rate_hz=rate, **values)
        except ValueError as error:
            problem = str(error)
            if "frequencies must satisfy" in problem:
                # 平坦帯域は通常は隠れているので、設定欄の開き方も知らせる。
                start = values["start_frequency_hz"]
                stop = values["stop_frequency_hz"]
                if not 0 < start < stop < rate / 2:
                    raise ValueError(
                        f"「測定条件」でスイープの範囲を 0 Hz より上、{rate / 2:g} Hz 未満にしてください。"
                        "終了周波数は開始周波数より高くし、「詳細設定を表示」で平坦帯域も確認してください。"
                    ) from error
                raise ValueError(
                    f"「測定条件」で「詳細設定を表示」にチェックを入れ、平坦帯域の下端を {start:g} Hz より高く、"
                    f"上端を {stop:g} Hz より低くしてください。下端は上端より低くします。"
                ) from error
            if problem.startswith(("sweep_samples", "sweep_duration_s must be nonnegative")):
                raise ValueError(
                    "「スイープ時間」が短すぎます。2標本以上になるように延ばしてください。"
                ) from error
            if problem.startswith("fade lengths"):
                raise ValueError(
                    "「測定条件」で「詳細設定を表示」にチェックを入れ、フェードインとフェードアウトを確認してください。"
                    "それぞれ0秒にするか、2標本以上になるように延ばしてください。"
                ) from error
            if problem.startswith("combined fade lengths"):
                raise ValueError(
                    "「測定条件」で「詳細設定を表示」にチェックを入れ、フェードインとフェードアウトの合計をスイープ時間以内にしてください。"
                ) from error
            for key, entry in self.sweep.items():
                if problem.startswith(key):
                    if "nonnegative" in problem:
                        message = "0秒以上にしてください。"
                    elif "0 dBFS" in problem:
                        message = "0 dBFS以下にしてください。"
                    else:
                        message = "設定できる範囲を超えています。"
                    raise ValueError(f"「{entry.accessibleName()}」は{message}") from error
            raise ValueError("スイープ時間と前後の録音時間を確認してください。") from error

    def _update_duration(self, count: int | None):
        # 回数だけの変更では、図を描き直し、直前のレベル確認とモニターの記録は保つ。
        self.overview.set_config(self._signal, count)
        seconds = self._cycle_seconds
        self.preparation.set_sweep_plan(count, seconds)
        self.total.setText(f"{count * seconds:g} 秒" if count and seconds is not None else "—")
        if self._rate is None:
            self.duration.setText("「接続」でサンプルレートを確認してください。")
            return
        if seconds is None or count is None:
            self.duration.setText("計算できません。下の案内を確認してください。")
            return
        source = ""
        if self._reviewed:
            source = f"保存済みの信号（設定 {self._reviewed['measurement']['output_level_dbfs']:g} dBFS）　"
        total = f"{seconds:g} 秒"
        if count > 1:
            total += f" × {count}回 ＝ {seconds * count:g} 秒"
        self.duration.setText(f"{source}{total}" + ("（平均）" if count > 1 else ""))
        self.duration.setToolTip("解析と保存にかかる時間を除いた、録音だけの長さです。")

    def _sweep_changed(self):
        config = None
        self._cycle_seconds = None
        self.monitor.reset()
        self.monitor_signal.setText(
            "繰り返し再生するには「接続」と「測定条件」を確認してください。"
        )
        self._sweep_issue = ""
        if self._rate is not None:
            try:
                config = self._config(self._rate)
                total = config.sample_counts().total_samples / self._rate
                self._cycle_seconds = total
                if self._reviewed:
                    peak = self._reviewed["output_peak_dbfs"]
                    level = "無音" if peak is None else f"ピーク {peak:.2f} dBFS"
                    signal = f"保存済みの測定信号　{level}"
                else:
                    signal = f"対数サインスイープ　設定 {config.output_level_dbfs:g} dBFS"
                self.monitor_signal.setText(
                    f"反復する信号　{signal}　前後の無音を含めて {total:g} 秒／回"
                )
            except (ValueError, OverflowError) as exc:
                self._sweep_issue = str(exc)
        self._signal = config
        self._update_issue()
        self.clear_level()

    def clear_level(self):
        self.previous.hide()
        self.preparation.clear_level()
        self.level_report.setText("現在の条件での録音レベルは未確認です。")

    def set_sample_rate(self, rate: float | None):
        if self._rate != rate:
            self._rate = rate
            self._sweep_changed()

    def set_level(self, report: dict):
        def level_text(value):
            state = (value or {}).get("state")
            if state == "zero":
                return "無音（全ゼロ）　ピーク / RMS　−∞ / −∞ dBFS"
            if state == "finite":
                return f"ピーク / RMS　{value['peak_dbfs']:.2f} / {value['rms_dbfs']:.2f} dBFS"
            return {
                "nonfinite": "無効な値を含むため計算できません",
                "empty": "データなし（0標本）",
            }.get(state, "未取得")

        self.previous.show()
        self.preparation.set_level(report)
        levels = report["levels"]
        count = ((report.get("quality_diagnostics") or {}).get("clipping") or {}).get("count")
        status = {"valid": "有効", "invalid": "無効"}.get(
            report.get("acquisition_status"), "未取得"
        )
        self.level_report.setText(
            f"出力予定の信号　{level_text(levels.get('output'))}\n録音信号　{level_text(levels.get('input'))}"
            f"\n入力のクリップ候補　{str(count) + ' 標本' if count is not None else '未評価'}"
            f"　録音の状態　{status}"
        )

    def _show_verdict(self, verdict: str, spread: float | None = None, note: str = ""):
        self._reviewed_session = None
        self.delay_history.setCurrentIndex(-1)
        self.trials_toggle.setChecked(False)
        self.trials_toggle.hide()
        self.trial_summary.clear()
        self.calibration_status.setText(verdict)
        self.calibration_median.setText("—")
        self.calibration_spread.setText("—" if spread is None else f"{spread:.6g} サンプル")
        self.calibration_note.setText(note)
        self.calibration_note.setVisible(bool(note))

    def set_delay_history(self, rows: list[dict]) -> None:
        """一覧には完了したI/O遅延測定の索引が届く。選択するまで実データは開かない。"""
        self.delay_history.clear()
        for row in rows:
            path = row["path"]
            self.delay_history.addItem(Path(path).name, path)
            self.delay_history.setItemData(
                self.delay_history.count() - 1, row["session_id"], Qt.ItemDataRole.UserRole + 1
            )
            self.delay_history.setItemData(
                self.delay_history.count() - 1, path, Qt.ItemDataRole.ToolTipRole
            )
        self.delay_history.setVisible(bool(rows))
        self._sync_delay_history()

    def _sync_delay_history(self) -> None:
        index = -1
        if self._reviewed_session:
            path, block = self._reviewed_session
            candidate = self.delay_history.findData(path)
            if (
                candidate >= 0
                and self.delay_history.itemData(candidate, Qt.ItemDataRole.UserRole + 1) == block
            ):
                index = candidate
        self.delay_history.setCurrentIndex(index)

    def _request_review(self, index: int) -> None:
        # 読込に失敗した場合も、欄に表示する値と履歴の選択を一致させておく。
        path = self.delay_history.itemData(index)
        self._sync_delay_history()
        if path:
            self.review_requested.emit(path)

    def clear_calibration(self):
        self._clear_reference_clock()
        self.ref_bundle.clear()
        self.ref_id.clear()
        self.block.clear()
        self._show_verdict("—")

    def _reference_key(self) -> tuple[str, str, str, str]:
        return (
            self.ref_bundle.text(),
            self.ref_id.text(),
            self.block.text(),
            self.reference_clock.text(),
        )

    def set_calibration(self, report: dict, *, just_measured: bool = False):
        previous = self._reference_key() if self.use_reference.isChecked() else None
        self.clear_calibration()
        self._update_calibration_plan()
        if report.get("status") in ("cancelled", "failed"):
            self._show_verdict(
                state_text(report["status"]), note="詳しくは「結果」を確認してください。"
            )
            return

        calibration = report.get("calibration") or {}
        bounded = report.get("bounded") or {}
        assessment = bounded.get("assessment") or {}
        status = calibration.get("status", "未算出")
        note = ""
        identifier = None
        if status in ("stable_provisional", "insufficient_count"):
            identifier = report.get("calibration_record_id")
            if status == "insufficient_count":
                note = "有効な測定が5回未満のため、遅延は参考値です。"
        elif assessment.get("status") == "representative_candidate":
            identifier = bounded.get("assessment_record_id")
            count = len(assessment["representative_trial_ids"])
            note = f"代表候補（{count}/{report['attempted_trials']}回）を選べます。"
            if assessment.get("representative_delay_s") is not None:
                note += (
                    f"代表候補の遅延は {assessment['representative_delay_s'] * 1000:.6f} ms です。"
                )
        if identifier and report.get("calibration_bundle_path") and report.get("block_id"):
            self.ref_bundle.setText(str(report["calibration_bundle_path"]))
            self.ref_id.setText(identifier)
            self.block.setText(report["block_id"])
            statement = report.get("settings", {}).get("selection", {}).get("clock_evidence")
            if isinstance(statement, str) and statement.strip():
                self.reference_clock.setText(statement)
                self.reference_clock.setReadOnly(True)
            # 参照欄の変更は選択を解除するので、全項目を入れた後に切り替える。
            # 「測定画面で確認」で同じ結果を見直しても、利用者の選択は変えない。
            # 記録IDは別のフォルダでも同じ値になるので、参照先とクロックも照合する。
            if report.get("status") == "completed":
                self.use_reference.setChecked(
                    status == "stable_provisional"
                    if just_measured
                    else previous == self._reference_key()
                )
        else:
            note = "この結果はRIR測定に使えません。詳しくは「結果」を確認してください。"
        self._show_verdict(state_text(status), calibration.get("range_samples"), note)
        if report.get("calibration_bundle_path") and report.get("block_id"):
            self._reviewed_session = (
                str(Path(report["calibration_bundle_path"]).parent),
                report["block_id"],
            )
            self._sync_delay_history()
        if calibration.get("delay_s") is not None:
            self.calibration_median.setText(f"{calibration['delay_s'] * 1000:.6f} ms")
        if records := _trial_records(report):
            self.trial_summary.setText(records)
            self.trials_toggle.show()

    def reveal_calibration_feedback(self):
        # スクロールで開始ボタンだけが見えていた場合も、直上の案内を表示する。
        self._calibration_tab.ensureWidgetVisible(self.calibration_feedback, 0, 55)

    def review_calibration(self, report: dict, *, just_measured: bool = False) -> None:
        """新しい結果と、一覧で明示的に選んだ結果を同じ場所に表示する。"""
        self.set_calibration(report, just_measured=just_measured)
        self.tabs.setCurrentWidget(self._calibration_tab)
        # 結果とクロック欄の表示でレイアウトが変わった後に手順4の先頭を見せる。
        QTimer.singleShot(0, self, self._reveal_verdict)

    def _reveal_verdict(self):
        bar = self._calibration_tab.verticalScrollBar()
        panel = self.calibration_status.parentWidget()
        bar.setValue(panel.y())

    def invalidate_connection(self):
        self._connection_id = AUTO_CONNECTION_PREFIX + uuid4().hex
        self.set_connection_check(None)
        self.monitor.reset()
        self.clear_calibration()
        self.setup_fields["connection_id"].clear()
        self.clear_level()

    def _analysis_settings(self, kind: str) -> dict:
        reference = None
        if kind == "measure" and self.use_reference.isChecked():
            reference = {
                "bundle": _required(self.ref_bundle),
                "record_id": _required(self.ref_id),
                "continue_block_id": _required(self.block),
            }
            statement = self.reference_clock.text()
            if statement.strip():
                reference["clock_evidence"] = statement
        setup = {
            key: entry.text() for key, entry in self.setup_fields.items() if entry.text().strip()
        }
        if kind != "calibrate" and reference is None and self.placement.text().strip():
            setup["placement"] = self.placement.text()
        delay = inverse = None
        if kind == "calibrate" or reference is not None:
            # 保存形式と実際の機器・設定の照合を保つ。未入力は推測せず、
            # 名前のない接続はアプリの再起動や接続条件の変更をまたいで参照しない。
            setup.setdefault("connection_id", self._connection_id)
            for key in ("driver", "driver_version", "driver_buffer", "input_mode", "dsp"):
                setup.setdefault(key, "未記録")
            setup = LoopbackSetup.from_dict(setup).to_dict()
            start = _number(self.search_start)
            stop = _number(self.search_stop)
            try:
                delay = asdict(DelayConfig(search_start_s=start, search_stop_s=stop))
            except ValueError as error:
                raise ValueError("主ピーク探索の下限は上限より小さくしてください。") from error
        if kind != "level_check":
            alpha = _number(self.alpha)
            memory = _memory_bytes(self.memory.text())
            try:
                inverse = asdict(
                    InverseConfig(regularization_alpha=alpha, memory_budget_bytes=memory)
                )
            except ValueError as error:
                raise ValueError("正則化係数 α は0より大きな値にしてください。") from error
        return {"setup": setup or None, "reference": reference, "inverse": inverse, "delay": delay}

    def excitation_parameters(self, sample_rate_hz: float) -> dict:
        """反復再生と録再のどちらも、画面で確認した同じ条件と標本を使う。"""
        config = self._config(sample_rate_hz)
        source = None
        if self._reviewed is not None:
            source = {
                key: self._reviewed[key]
                for key in ("bundle", "record_id", "bundle_id", "sample_sha256")
            }
        return {"measurement": asdict(config), "excitation_source": source}

    def parameters(self, kind: str, sample_rate_hz: float) -> dict:
        if kind not in ("level_check", "measure", "calibrate"):
            raise ValueError("録音・再生の操作を確認してください。")
        # 既存パス・親の存在・同時作成の検査は、ワーカーで保存先を予約するときに行う。
        # ネットワークドライブの応答待ちでGUIのイベントループを止めない。
        destination = self._destination(calibration=kind == "calibrate")
        excitation = self.excitation_parameters(sample_rate_hz)
        settings = self._analysis_settings(kind)
        bounded = kind == "calibrate" and self.bounded.isChecked()
        # 本測定は同じ録音内の反復、I/O遅延測定は独立した試行。レベル確認は常に単発。
        if kind == "measure":
            settings["repetitions"] = _parse_sweep_repetitions(self.sweep_repetitions.text())
        elif kind == "calibrate":
            settings["repetitions"] = self._trial_count()
        self._capture_requested = True
        return {
            "destination": str(destination),
            **excitation,
            **settings,
            "wav": self.wav.isChecked(),
            "ir_wav_format": self.wav_mode.currentData() if kind == "measure" else "full",
            "bounded": bounded,
        }

    def set_busy(self, busy: bool, *, monitoring: bool = False):
        # モニター内の停止だけは、音声プロセスの起動中も押せるようにする。
        self.tabs.setEnabled(not busy or monitoring)
        for index in range(self.tabs.count()):
            self.tabs.setTabEnabled(index, not monitoring or index == self._monitor_index)
        self.actions.setEnabled(not busy)
        if not busy and self._capture_requested:
            # 部分保存の有無を画面側で推測せず、再実行には毎回新しい名前を提示する。
            self.name.setText(_session_name())
            self._capture_requested = False
