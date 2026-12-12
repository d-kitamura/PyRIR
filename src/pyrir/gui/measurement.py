"""励振、保存先と任意の事前校正を選ぶ。音声機器と数値配列はワーカーが扱う。"""

from __future__ import annotations

import math
import sys
from dataclasses import asdict
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from uuid import uuid4

from PySide6.QtCore import QSignalBlocker, Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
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
from pyrir.gui.common import attach_help
from pyrir.gui.forms import add_field
from pyrir.gui.monitor import MonitorPanel
from pyrir.gui.overview import MeasurementOverview
from pyrir.gui.preparation import PreparationPanel
from pyrir.loopback import LoopbackSetup

# 時間はコアと同じ秒で入力し、標本数の丸め・帯域等の制約はMeasurementConfigに任せる。
_SWEEP = (
    ("output_level_dbfs", "測定信号の出力レベル（peak dBFS）", "p05"),
    ("start_frequency_hz", "スイープ開始（Hz）", "p02"),
    ("stop_frequency_hz", "スイープ終了（Hz）", "p03"),
    ("sweep_duration_s", "スイープ時間（秒）", "p04"),
    ("pre_silence_s", "再生前の無音時間（秒）", "p06"),
    ("post_silence_s", "再生後の録音時間（秒）", "p07"),
    ("fade_in_s", "フェードイン（秒）", "p08"),
    ("fade_out_s", "フェードアウト（秒）", "p09"),
    ("passband_start_hz", "平坦帯域の下端（Hz）", "p10"),
    ("passband_stop_hz", "平坦帯域の上端（Hz）", "p11"),
)
_SETUP = (
    ("driver", "ドライバ名"),
    ("driver_version", "ドライバ版"),
    ("driver_buffer", "ドライバのモード・バッファ"),
    ("input_mode", "入力モード"),
    ("dsp", "DSPの設定"),
    ("connection_id", "機器の接続・起動識別子"),
    ("input_gain", "入力ゲインのメモ（任意）"),
    ("output_gain", "出力ゲインのメモ（任意）"),
)


def _text(message: str) -> QLabel:
    label = QLabel(message)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    return label


def _form(title: str, layout: QVBoxLayout) -> QFormLayout:
    panel = QGroupBox(title)
    form = QFormLayout(panel)
    form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
    form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
    layout.addWidget(panel)
    return form


def _folder(form: QFormLayout, title: str, topic: str, parent: QWidget) -> QLineEdit:
    entry = QLineEdit()
    browse = QPushButton("選択…")
    browse.setAccessibleName(f"{title}を選択")

    def choose():
        path = QFileDialog.getExistingDirectory(parent, title, entry.text())
        if path:
            entry.setText(path)

    browse.clicked.connect(choose)
    add_field(form, title, entry, topic, browse)
    return entry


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
        raise ValueError("使用メモリの上限をGiBで入力してください（例：4）。") from error


def _required(entry: QLineEdit) -> str:
    if not entry.text().strip():
        raise ValueError(f"「{entry.accessibleName()}」を指定してください。")
    return entry.text()


def _session_name() -> str:
    return f"pyrir-{datetime.now():%Y%m%d-%H%M%S}-{uuid4().hex[:6]}"


class MeasurementPage(QWidget):
    """実行ボタンで初めてリクエストを渡す。表示・ページ切替・設定変更では音を出さない。"""

    start_requested = Signal(str)
    inspect_excitation_requested = Signal(dict)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._rate: float | None = MeasurementConfig().sample_rate_hz
        self._cycle_seconds: float | None = None
        self._sweep_issue = ""
        self._reviewed: dict | None = None
        self._generated_fields: dict[str, str] | None = None
        self._capture_requested = False
        self.sweep: dict[str, QLineEdit] = {}
        self.setup_fields: dict[str, QLineEdit] = {}

        layout = QVBoxLayout(self)
        self.tabs = QTabWidget()
        # QTabWidgetの既定の最小サイズは最も長いタブに引きずられる。
        # 狭い表示では本文をスクロールし、録再操作の位置はウィンドウ内に保つ。
        self.tabs.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)
        layout.addWidget(self.tabs, 1)
        main = self._tab("測定条件")
        details = self._tab("詳細設定")
        calibration = self._tab("I/O遅延")
        monitor = self._tab("レベルモニター")
        self._monitor_index = self.tabs.count() - 1
        self.monitor_signal = _text("")
        monitor.addWidget(self.monitor_signal)
        self.monitor = MonitorPanel()
        monitor.addWidget(self.monitor)
        self._build_sweep(main, details)
        self._build_source(details)
        self._build_setup(calibration)
        self._build_reference(calibration)
        self._build_save(main, details)
        self._build_actions(main, layout)
        # 連続表示と、録音を保存する単発確認・本測定の操作を分ける。
        self.tabs.currentChanged.connect(
            lambda index: self.actions.setVisible(index != self._monitor_index)
        )
        for tab in (main, details, calibration, monitor):
            tab.addStretch()

        for field in (
            self.sweep_repetitions,
            self.memory,
            self.alpha,
            self.search_start,
            self.search_stop,
            *self.setup_fields.values(),
        ):
            field.textChanged.connect(self._update_issue)
        self._update_source()
        self._update_path()
        self._update_wav()

    def _tab(self, title: str) -> QVBoxLayout:
        page = QWidget()
        # 長い校正欄だけが縦にスクロールする。保存先・実行ボタンは同じ位置に残る。
        scroll = QScrollArea()
        scroll.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)
        scroll.setWidgetResizable(True)
        scroll.setWidget(page)
        self.tabs.addTab(scroll, title)
        return QVBoxLayout(page)

    def _build_sweep(self, main, details):
        basic = _form("測定信号", main)
        self.method = QComboBox()
        self.method.addItems(["対数サインスイープ", "M系列信号（今後対応予定）"])
        self.method.model().item(1).setEnabled(False)
        add_field(basic, "測定に使う信号（励振方式）", self.method, "excitation-method")
        basic.addRow(
            _text(
                "初めて音を出すときは、アンプやスピーカーの音量を下げてからレベルを確認してください。"
            )
        )
        advanced = _form("スイープの詳細", details)
        config = MeasurementConfig()
        for i, (key, title, topic) in enumerate(_SWEEP):
            entry = QLineEdit(str(getattr(config, key)))
            entry.setMinimumWidth(entry.fontMetrics().horizontalAdvance("000000.00") + 20)
            add_field(basic if i < 6 else advanced, title, entry, topic)
            self.sweep[key] = entry
            entry.textChanged.connect(self._sweep_changed)
        self.sweep_repetitions = QLineEdit("1")
        self.sweep_repetitions.setPlaceholderText("1以上の整数。2回以上で録音を平均")
        add_field(basic, "本測定のスイープ回数", self.sweep_repetitions, "p57")
        self.duration = _text("")
        basic.addRow("本測定の録音時間", self.duration)
        self.overview = MeasurementOverview()
        basic.addRow(self.overview)
        inverse_form = _form("逆フィルタの設計", details)
        inverse = InverseConfig()
        self.alpha = QLineEdit(str(inverse.regularization_alpha))
        self.memory = QLineEdit(f"{inverse.memory_budget_bytes / 2**30:g}")
        add_field(inverse_form, "正則化係数 α", self.alpha, "p15")
        add_field(inverse_form, "使用メモリの上限（GiB）", self.memory, "p16")

    def _build_source(self, details):
        form = _form("測定信号の選び方", details)
        self.source_mode = QComboBox()
        self.source_mode.addItems(["画面の設定から生成", "保存済みの測定信号を使う"])
        add_field(form, "測定信号の選び方", self.source_mode, "p48")
        self.source_bundle = _folder(form, "保存済みの測定信号フォルダ", "p48", self)
        self.source_id = QLineEdit()
        add_field(form, "信号の記録ID", self.source_id, "p48")
        self.inspect = QPushButton("保存済みの測定信号を確認（無音）")
        attach_help(self.inspect, "inspect-excitation")
        self.inspect.clicked.connect(self._inspect)
        form.addRow(self.inspect)
        self.source_summary = _text("")
        form.addRow(self.source_summary)
        notes = _form("機器・配置のメモ", details)
        self.placement = QLineEdit()
        self.placement.setPlaceholderText("例：マイク型番、スピーカーとの距離・向き、室温")
        add_field(notes, "音響配置メモ（任意）", self.placement, "p52")
        notes.addRow(_text("このメモはレベル確認とI/O遅延を参照しない音響測定に保存されます。"))
        self.source_mode.currentIndexChanged.connect(self._update_source)
        self.source_bundle.textChanged.connect(self._update_source)
        self.source_id.textChanged.connect(self._update_source)

    def _build_setup(self, calibration):
        setup = _form("機器と経路の記録", calibration)
        setup.addRow(
            _text(
                "事前校正または参照を使うときは、ドライバ名から接続・起動識別子までの6項目を記入します。"
            )
        )
        for key, title in _SETUP:
            editor = QLineEdit()
            add_field(setup, title, editor, "p50" if key == "connection_id" else "p49")
            self.setup_fields[key] = editor

    def _build_reference(self, calibration):
        run = _form("電気ループバックによる事前測定", calibration)
        run.addRow(
            _text(
                "同一機器の出力を適切な入力へ戻し、スピーカーへの出力と入力の送り返しを止めてください。校正対象はI/Oの時間遅延です。"
            )
        )
        self.repetitions = QLineEdit(str(CalibrationConfig().repetitions))
        add_field(run, "校正の試行数", self.repetitions, "p17")
        self.bounded = QCheckBox("必要時に固定5回を追加（初回5回、最大10回）")
        add_field(run, "上限付きの取得", self.bounded, "p55")
        self._regular_repetitions = self.repetitions.text()
        self.bounded.toggled.connect(self._set_bounded)
        delay = DelayConfig()
        self.search_start = QLineEdit(str(delay.search_start_s))
        self.search_stop = QLineEdit(str(delay.search_stop_s))
        add_field(run, "主ピーク探索の下限（秒）", self.search_start, "p19")
        add_field(run, "主ピーク探索の上限（秒）", self.search_stop, "p20")
        self.calibrate = QPushButton("事前校正を開始（音が出ます）")
        attach_help(self.calibrate, "calibrate")
        self.calibrate.clicked.connect(lambda: self.start_requested.emit("calibrate"))
        run.addRow(self.calibrate)
        self.calibration_status = _text("校正結果はまだ読み込んでいません。")
        run.addRow(self.calibration_status)

        reference = _form("音響測定で参照する校正", calibration)
        self.ref_bundle = _folder(reference, "校正結果のフォルダ", "p21", self)
        self.ref_id = QLineEdit()
        add_field(reference, "校正・代表候補の記録ID", self.ref_id, "p21")
        self.block = QLineEdit()
        add_field(reference, "継続する測定ブロックのID", self.block, "p53")
        self.reference_clock = QLineEdit()
        # 旧版とCLIでは空白も含めて記録文をそのまま照合する。長い保存文を
        # QLineEditの既定（32,767文字）で切り詰めて別の条件にしない。
        self.reference_clock.setMaxLength(2**31 - 1)
        self.reference_clock.setPlaceholderText(
            "旧校正を手動で指定する場合は、保存した申告文を入力"
        )
        clock_row = reference.rowCount()
        add_field(reference, "校正時のクロック申告（任意）", self.reference_clock, "p40")
        reference.setRowVisible(clock_row, False)
        self.use_reference = QCheckBox("同じ接続・起動状態を確認し、この校正を参照する")
        add_field(reference, "測定時の参照", self.use_reference, "p21")

        def reference_changed():
            self._clear_reference_clock()
            reference.setRowVisible(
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

    def _build_save(self, main, details):
        form = _form("保存先", main)
        self.directory = _folder(form, "保存先の親フォルダ", "p29", self)
        self.name = QLineEdit(_session_name())
        add_field(form, "新規セッション名", self.name, "p29")
        self.preparation = PreparationPanel()
        self.path_label = self.preparation.path
        self.directory.textChanged.connect(self._update_path)
        self.name.textChanged.connect(self._update_path)
        wav = _form("交換用WAV", details)
        self.wav = QCheckBox("float32 WAVも保存する")
        self.wav.setChecked(True)
        add_field(wav, "WAVの保存", self.wav, "p30")
        self.wav_mode = QComboBox()
        self.wav_mode.addItem("全長IR", "full")
        self.wav_mode.addItem("① インパルス応答の計算で発生する遅延を除去", "lag_zero")
        self.wav_mode.addItem("② 計算遅延と事前計測したI/O遅延を除去（未対応）")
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
        levels = _form("直近の録音（単発レベル確認・測定）", main)
        self.level_report = _text("レベル確認は未実施です。")
        levels.addRow(self.level_report)
        # スクロールする測定条件と区別し、確認事項と実行ボタンを同じ固定領域に置く。
        self.actions = QWidget()
        self.actions.setObjectName("measurementActions")
        controls = QVBoxLayout(self.actions)
        controls.setContentsMargins(12, 8, 12, 10)
        controls.setSpacing(8)
        self.reference_state = self.preparation.reference
        controls.addWidget(self.preparation)
        self.use_reference.toggled.connect(self._update_reference_state)
        self._update_reference_state()
        capture_buttons = QHBoxLayout()
        self.level = QPushButton("レベル確認（音が出ます）")
        self.measure = QPushButton("測定開始（音が出ます）")
        self.measure.setProperty("primary", True)
        self.measure.clicked.connect(lambda: self.start_requested.emit("measure"))
        self.level.clicked.connect(lambda: self.start_requested.emit("level_check"))
        capture_buttons.addWidget(self.level)
        capture_buttons.addWidget(self.measure)
        controls.addLayout(capture_buttons)
        layout.addWidget(self.actions)
        attach_help(self.level, "level-check")
        attach_help(self.measure, "measure")

    def _destination(self) -> Path:
        try:
            parent = Path(_required(self.directory)).expanduser().absolute()
        except (RuntimeError, OSError) as error:
            raise ValueError("保存先の親フォルダを確認してください。") from error
        name = _required(self.name)
        if Path(name).name != name or name in (".", ".."):
            raise ValueError("新規セッション名は親フォルダ内の1つの名前を指定してください。")
        return parent / name

    def _update_path(self):
        try:
            path = self._destination()
        except ValueError as error:
            self.path_label.setText(str(error))
        else:
            self.path_label.setText(str(path))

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
        self.preparation.issue.setText(issue)
        self.preparation.issue.setVisible(bool(issue))

    def _update_wav(self):
        self.wav_mode.setEnabled(self.wav.isChecked())
        reason = "②は分数遅延のWAV書出しに未対応です。"
        if not self.use_reference.isChecked():
            reason += " このオプション選択はI/O遅延の事前測定が必要です。"
        self.wav_description.setText(
            "全長NPY正本を保持します。①を選択しても、入出力システムのループバック遅延は残ります。 "
            + reason
        )

    def _update_reference_state(self):
        self.preparation.set_reference(self.use_reference.isChecked())
        self._update_issue()

    def _clear_selection(self):
        self.use_reference.setChecked(False)
        self.use_reference.setText(
            "接続・起動状態と上記の申告が今回も同じことを確認し、この校正を参照する"
            if self.reference_clock.text().strip()
            else "同じ接続・起動状態を確認し、この校正を参照する"
        )

    def _clear_reference_clock(self):
        self._clear_selection()
        self.reference_clock.clear()
        self.reference_clock.setReadOnly(False)

    def _inspect(self):
        self._update_source()
        if not self.source_bundle.text().strip() or not self.source_id.text().strip():
            self.source_summary.setText(
                "保存済みの測定信号フォルダと信号の記録IDを指定してください。"
            )
            return
        self.inspect_excitation_requested.emit(
            {"bundle": self.source_bundle.text(), "record_id": self.source_id.text()}
        )

    def _update_source(self):
        self._reviewed = None
        stored = self.source_mode.currentIndex() == 1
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
            "フォルダと信号の記録IDを入力し、再生前に条件を確認してください。" if stored else ""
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
        peak_label = "−∞（全ゼロ）" if peak is None else f"{peak:.2f}"
        self.source_summary.setText(
            f"確認済み　{config.sample_rate_hz:g} Hz・{config.output_level_dbfs:g} dBFS・"
            f"{config.start_frequency_hz:g}–{config.stop_frequency_hz:g} Hz・{config.sweep_duration_s:g} 秒。 "
            f"保存した信号のピーク {peak_label} dBFS。"
        )
        self._sweep_changed()

    def _config(self, rate: float) -> MeasurementConfig:
        if self.source_mode.currentIndex() == 1:
            if self._reviewed is None:
                raise ValueError(
                    "「詳細設定」で保存済みの測定信号（保存済み励振）を確認してください。"
                )
            config = MeasurementConfig(**self._reviewed["measurement"])
            if config.sample_rate_hz != rate:
                raise ValueError(
                    f"保存した信号は{config.sample_rate_hz:g} Hz、接続設定は{rate:g} Hzです。"
                )
            return config
        values = {key: _number(entry) for key, entry in self.sweep.items()}
        try:
            return MeasurementConfig(sample_rate_hz=rate, **values)
        except ValueError as error:
            if "frequencies must satisfy" in str(error):
                bounds = " < ".join(
                    f"{values[k]:g}"
                    for k in (
                        "start_frequency_hz",
                        "passband_start_hz",
                        "passband_stop_hz",
                        "stop_frequency_hz",
                    )
                )
                raise ValueError(
                    f"帯域は 0 < スイープ開始 < 平坦帯域下端 < 平坦帯域上端 < スイープ終了 "
                    f"< サンプルレートの半分 (Hz) の順に設定してください。入力は 0 < {bounds} < {rate / 2:g} です。"
                ) from error
            for key, entry in self.sweep.items():
                if str(error).startswith(key):
                    if "nonnegative" in str(error):
                        message = "0以上の値を入力してください。"
                    elif "0 dBFS" in str(error):
                        message = "0 dBFS以下にしてください。"
                    else:
                        message = "入力した値が大きすぎるか、小さすぎます。"
                    raise ValueError(f"「{entry.accessibleName()}」は{message}") from error
            raise ValueError(
                "スイープとフェードの長さを確認してください。フェードは両端の合計をスイープ時間以内にし、各端を0または2標本以上に設定します。"
            ) from error

    def _update_duration(self, count: int | None):
        # 回数だけの変更では、1周期の図、直前のレベル確認、モニターの記録を保つ。
        seconds = self._cycle_seconds
        self.preparation.set_sweep_plan(count, seconds)
        if self._rate is None:
            self.duration.setText("接続でサンプルレートを確認してください。")
            return
        if seconds is None or count is None:
            self.duration.setText("計算できません。下の「測定の準備」を確認してください。")
            return
        source = ""
        if self._reviewed:
            source = f"保存済み・{self._reviewed['measurement']['output_level_dbfs']:g} dBFS・"
        total = f"{seconds:g} 秒"
        if count > 1:
            total += f" × {count}回 ＝ {seconds * count:g} 秒"
        self.duration.setText(f"{source}{total}（解析・保存時間は別）")

    def _sweep_changed(self):
        config = None
        self._cycle_seconds = None
        self.monitor.reset()
        self.monitor_signal.setText("反復するには「接続」と測定信号の設定を確認してください。")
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
        self.overview.set_config(config)
        self._update_issue()
        self.clear_level()

    def clear_level(self):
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
                return "peak / RMS　−∞ / −∞ dBFS（全ゼロ）"
            if state == "finite":
                return f"peak / RMS　{value['peak_dbfs']:.2f} / {value['rms_dbfs']:.2f} dBFS"
            return {"nonfinite": "非有限の標本あり", "empty": "0標本"}.get(state, "未取得")

        self.preparation.set_level(report)
        levels = report["levels"]
        count = ((report.get("quality_diagnostics") or {}).get("clipping") or {}).get("count")
        self.level_report.setText(
            f"計画出力　{level_text(levels.get('output'))}\n録音入力　{level_text(levels.get('input'))}"
            f"\n入力のクリップ候補　{str(count) + ' 標本' if count is not None else '未評価'}"
            f"　取得状態　{report.get('acquisition_status') or '未取得'}"
        )

    def set_calibration(self, report: dict):
        self._clear_reference_clock()
        self.ref_bundle.clear()
        self.ref_id.clear()
        self.block.clear()
        calibration = report.get("calibration") or {}
        bounded = report.get("bounded") or {}
        assessment = bounded.get("assessment") or {}
        status = calibration.get("status", "未算出")
        attempts = report.get("attempted_trials", 0)
        label = {
            "stable_provisional": "安定（暫定）",
            "unstable": "ばらつきが大きい",
            "insufficient_count": "試行数が不足",
        }.get(status)
        verdict = f"{label}（{status}）" if label else status
        info = f"読み込んだ校正　実施{attempts}回　全体判定 {verdict}"
        spread = calibration.get("range_samples")
        if spread is not None:
            info += f"　全体の範囲 {spread:.6g} 標本"
        identifier = None
        if status in ("stable_provisional", "insufficient_count"):
            identifier = report.get("calibration_record_id")
            if status == "insufficient_count":
                info += "（試行数不足の暫定参照）"
        elif assessment.get("status") == "representative_candidate":
            identifier = bounded.get("assessment_record_id")
            info += f"　代表候補 {len(assessment['representative_trial_ids'])}/{attempts}回"
        if identifier and report.get("calibration_bundle_path"):
            self.ref_bundle.setText(str(report["calibration_bundle_path"]))
            self.ref_id.setText(identifier)
            self.block.setText(report["block_id"])
            statement = report.get("settings", {}).get("selection", {}).get("clock_evidence")
            if isinstance(statement, str) and statement.strip():
                self.reference_clock.setText(statement)
                self.reference_clock.setReadOnly(True)
            info += "　参照できる校正候補があります。"
        self.calibration_status.setText(info)

    def invalidate_connection(self):
        self.monitor.reset()
        if self.ref_bundle.text() or self.ref_id.text() or self.block.text():
            self.calibration_status.setText("接続条件が変わったため、以前の校正候補を外しました。")
        self._clear_reference_clock()
        self.ref_bundle.clear()
        self.ref_id.clear()
        self.block.clear()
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
            for key, title in _SETUP[:6]:
                if key not in setup:
                    raise ValueError(f"I/O遅延の校正・参照には「{title}」が必要です。")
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
            raise ValueError("不明な録再操作です。")
        # 既存パス・親の存在・同時作成の検査は、ワーカーで保存先を予約するときに行う。
        # ネットワークドライブの応答待ちでGUIのイベントループを止めない。
        destination = self._destination()
        excitation = self.excitation_parameters(sample_rate_hz)
        settings = self._analysis_settings(kind)
        bounded = kind == "calibrate" and self.bounded.isChecked()
        # 本測定は同じ録音内の反復、校正は独立した試行。レベル確認は常に単発。
        if kind == "measure":
            settings["repetitions"] = _parse_sweep_repetitions(self.sweep_repetitions.text())
        elif kind == "calibrate":
            count = 5 if bounded else _number(self.repetitions, integer=True)
            try:
                settings["repetitions"] = CalibrationConfig(repetitions=count).repetitions
            except ValueError as error:
                raise ValueError("校正の試行数は1以上の整数にしてください。") from error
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
