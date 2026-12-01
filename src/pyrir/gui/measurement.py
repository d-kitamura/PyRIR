"""励振、保存先と任意の事前校正を選ぶ。音声機器と数値配列はワーカーが扱う。"""

from __future__ import annotations

from dataclasses import asdict
from datetime import datetime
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

from pyrir.config import CalibrationConfig, DelayConfig, InverseConfig, MeasurementConfig
from pyrir.gui.common import attach_help
from pyrir.gui.forms import add_field
from pyrir.loopback import LoopbackSetup

# 時間はコアと同じ秒で入力し、標本数の丸め・帯域等の制約はMeasurementConfigに任せる。
_SWEEP = (
    ("output_level_dbfs", "公称出力レベル (peak dBFS)", "p05"),
    ("start_frequency_hz", "スイープ開始 (Hz)", "p02"),
    ("stop_frequency_hz", "スイープ終了 (Hz)", "p03"),
    ("sweep_duration_s", "スイープ時間 (s)", "p04"),
    ("pre_silence_s", "前無音 (s)", "p06"),
    ("post_silence_s", "後無音 (s)", "p07"),
    ("fade_in_s", "フェードイン (s)", "p08"),
    ("fade_out_s", "フェードアウト (s)", "p09"),
    ("passband_start_hz", "平坦帯域の下端 (Hz)", "p10"),
    ("passband_stop_hz", "平坦帯域の上端 (Hz)", "p11"),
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
        return (int if integer else float)(entry.text())
    except ValueError as error:
        raise ValueError(
            f"{entry.accessibleName()}の値「{entry.text()}」を確認してください。"
        ) from error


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
        main = self._tab("励振・測定")
        details = self._tab("詳細設定")
        calibration = self._tab("I/O遅延")
        self._build_sweep(main, details)
        self._build_source(details)
        self._build_setup(calibration)
        self._build_reference(calibration)
        self._build_save(main, details)
        self._build_actions(main, layout)
        for tab in (main, details, calibration):
            tab.addStretch()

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
        basic = _form("励振条件", main)
        self.method = QComboBox()
        self.method.addItems(["対数サインスイープ", "M系列信号（今後対応予定）"])
        self.method.model().item(1).setEnabled(False)
        add_field(basic, "励振方式", self.method, "excitation-method")
        basic.addRow(_text("M系列信号（MLS）は今後対応予定です。"))
        advanced = _form("スイープの詳細", details)
        config = MeasurementConfig()
        for i, (key, title, topic) in enumerate(_SWEEP):
            entry = QLineEdit(str(getattr(config, key)))
            add_field(basic if i < 6 else advanced, title, entry, topic)
            self.sweep[key] = entry
            entry.textChanged.connect(self._sweep_changed)
        self.duration = _text("")
        basic.addRow("合計録再時間", self.duration)
        inverse_form = _form("逆フィルタの設計", details)
        inverse = InverseConfig()
        self.alpha = QLineEdit(str(inverse.regularization_alpha))
        self.memory = QLineEdit(str(inverse.memory_budget_bytes))
        add_field(inverse_form, "正則化係数 α", self.alpha, "p15")
        add_field(inverse_form, "作業メモリ予算 (byte)", self.memory, "p16")

    def _build_source(self, details):
        form = _form("励振の取得元", details)
        self.source_mode = QComboBox()
        self.source_mode.addItems(["画面の設定から生成", "保存済みの励振を指定"])
        add_field(form, "励振の取得元", self.source_mode, "p48")
        self.source_bundle = _folder(form, "励振のbundleフォルダー", "p48", self)
        self.source_id = QLineEdit()
        add_field(form, "励振のrecord ID", self.source_id, "p48")
        self.inspect = QPushButton("保存済み励振の条件を確認（無音）")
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
        add_field(run, "主ピーク探索の下限 (s)", self.search_start, "p19")
        add_field(run, "主ピーク探索の上限 (s)", self.search_stop, "p20")
        self.calibrate = QPushButton("事前校正を開始（音が出ます）")
        self.calibrate.clicked.connect(lambda: self.start_requested.emit("calibrate"))
        run.addRow(self.calibrate)
        self.calibration_status = _text("I/O遅延の参照は未選択です。")
        run.addRow(self.calibration_status)

        reference = _form("音響測定で参照する校正", calibration)
        self.ref_bundle = _folder(reference, "校正結果のbundleフォルダー", "p21", self)
        self.ref_id = QLineEdit()
        add_field(reference, "校正・代表候補のrecord ID", self.ref_id, "p21")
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
        self.directory = _folder(form, "保存先の親フォルダー", "p29", self)
        self.name = QLineEdit(_session_name())
        add_field(form, "新規セッション名", self.name, "p29")
        self.path_label = _text("")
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
        levels = _form("直近の入力・出力レベル", main)
        self.level_report = _text("レベル確認は未実施です。")
        levels.addRow(self.level_report)
        self.actions = QWidget()
        controls = QVBoxLayout(self.actions)
        controls.setContentsMargins(0, 0, 0, 0)
        self.reference_state = _text("")
        controls.addWidget(self.path_label)
        controls.addWidget(self.reference_state)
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
        attach_help(self.level, "p51")
        attach_help(self.measure, "p51")

    def _update_path(self):
        if self.directory.text() and self.name.text():
            path = Path(self.directory.text()).expanduser() / self.name.text()
            self.path_label.setText(f"今回の保存先　{path.absolute()}")
        else:
            self.path_label.setText("開始前に保存先を指定してください。")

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
        self.reference_state.setText(
            "I/O遅延の参照あり（測定時に適合性を検査）"
            if self.use_reference.isChecked()
            else "I/O遅延の参照なし"
        )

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
            self.source_summary.setText("励振のbundleフォルダーとrecord IDを指定してください。")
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
            "再生前に保存済み励振の条件を確認してください。" if stored else ""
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
            f"保存された励振標本のpeak {peak_label} dBFS。"
        )
        self._sweep_changed()

    def _config(self, rate: float) -> MeasurementConfig:
        if self.source_mode.currentIndex() == 1:
            if self._reviewed is None:
                raise ValueError("詳細設定から保存済み励振の条件を確認してください。")
            config = MeasurementConfig(**self._reviewed["measurement"])
            if config.sample_rate_hz != rate:
                raise ValueError(
                    f"保存励振は{config.sample_rate_hz:g} Hz、接続設定は{rate:g} Hzです。"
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
            raise

    def _sweep_changed(self):
        if self._rate is None:
            self.duration.setText("接続でサンプルレートを確認してください。")
        else:
            try:
                config = self._config(self._rate)
                total = config.sample_counts().total_samples / self._rate
                source = f"保存済み・{config.output_level_dbfs:g} dBFS・" if self._reviewed else ""
                self.duration.setText(f"{source}{total:g} 秒／回（解析・保存時間は別）")
            except (ValueError, OverflowError) as exc:
                self.duration.setText(str(exc))
        if hasattr(self, "level_report"):
            self.level_report.setText("現在の条件でのレベルは未確認です。")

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
        info = f"実施{attempts}回　全体判定 {status}"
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
            info += "　測定済み・参照未選択"
        self.calibration_status.setText(info)

    def invalidate_connection(self):
        self._clear_reference_clock()
        self.ref_bundle.clear()
        self.ref_id.clear()
        self.block.clear()
        self.setup_fields["connection_id"].clear()
        self.calibration_status.setText("接続条件を変更しました。I/O遅延は未選択です。")
        self.level_report.setText("現在の接続でのレベルは未確認です。")

    def parameters(self, kind: str, sample_rate_hz: float) -> dict:
        if kind not in ("level_check", "measure", "calibrate"):
            raise ValueError("不明な録再操作です。")
        parent = Path(_required(self.directory)).expanduser().absolute()
        name = _required(self.name)
        if Path(name).name != name or name in (".", ".."):
            raise ValueError("新規セッション名は親フォルダー内の1つの名前を指定してください。")
        destination = parent / name
        # 既存パス・親の存在・同時作成の検査は、ワーカーで保存先を予約するときに行う。
        # ネットワークドライブの応答待ちでGUIのイベントループを止めない。
        config = self._config(sample_rate_hz)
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
            delay = asdict(
                DelayConfig(
                    search_start_s=_number(self.search_start),
                    search_stop_s=_number(self.search_stop),
                )
            )
        if kind != "level_check":
            inverse = asdict(
                InverseConfig(
                    regularization_alpha=_number(self.alpha),
                    memory_budget_bytes=_number(self.memory, integer=True),
                )
            )
        bounded = kind == "calibrate" and self.bounded.isChecked()
        repetitions = (
            5
            if bounded or kind != "calibrate"
            else CalibrationConfig(repetitions=_number(self.repetitions, integer=True)).repetitions
        )
        source = None
        if self._reviewed is not None:
            source = {
                key: self._reviewed[key]
                for key in ("bundle", "record_id", "bundle_id", "sample_sha256")
            }
        self._capture_requested = True
        return {
            "destination": str(destination),
            "measurement": asdict(config),
            "setup": setup or None,
            "wav": self.wav.isChecked(),
            "ir_wav_format": self.wav_mode.currentData() if kind == "measure" else "full",
            "bounded": bounded,
            "reference": reference,
            "excitation_source": source,
            "inverse": inverse,
            "delay": delay,
            "repetitions": repetitions,
        }

    def set_busy(self, busy: bool):
        self.tabs.setEnabled(not busy)
        self.actions.setEnabled(not busy)
        if not busy and self._capture_requested:
            # 部分保存の有無を画面側で推測せず、再実行には毎回新しい名前を提示する。
            self.name.setText(_session_name())
            self._capture_requested = False
