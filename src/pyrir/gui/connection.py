"""接続ページ。音声プロセスへ渡す設定を組み立て、照会結果を表示する。"""

from __future__ import annotations

import math
import os
import sys
from typing import Literal

from PySide6.QtCore import QSignalBlocker, Qt, QTimer, Signal
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from pyrir.acquisition import AcquisitionConfig
from pyrir.audio_devices import AudioConfigurationError, AudioInventory, AudioSelection, _transport
from pyrir.config import MeasurementConfig

from ._layout import ColumnPage, QuantityEdit, card
from ._signal_flow import SignalFlow
from .common import attach_help, help_button
from .forms import FieldBox, add_field

_CLOCK_DECLARATION = "同一のオーディオインターフェースとドライバで、入力と出力が共通クロックを使用することを利用者が確認"
_SAME_ENTRY_DECLARATION = (
    "共通クロックで使用する入出力として、利用者が同じデバイス項目を選択（物理同期は未検証）"
)
_ASIO_PAIR_HINT = "ASIOでは、入力と出力に同じデバイス項目を選んでください。"
_COMMON_SAMPLE_RATES_HZ = (16000, 44100, 48000, 88200, 96000, 176400, 192000)


def _choices(prompt: str) -> QComboBox:
    box = QComboBox()
    box.setPlaceholderText(prompt)
    box.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
    box.setMinimumContentsLength(10)
    return box


def _text(value: str) -> QLabel:
    label = QLabel(value)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    return label


def _set_attention(widget: QWidget, needed: bool) -> None:
    if widget.property("attention") != needed:
        widget.setProperty("attention", needed)
        widget.style().unpolish(widget)
        widget.style().polish(widget)


class _Endpoint:
    """機器の列挙番号、物理端子のch、streamで開く総ch数は別の値。"""

    def __init__(self, name: str) -> None:
        self.device = _choices(f"{name}デバイスを選択")
        self.channel = _choices("選択")
        self.channel.setMinimumContentsLength(4)
        self.stream_channels = QSpinBox()
        # QSpinBoxではテーマの左右余白が内部の編集欄に反映されないため、
        # 数値欄と同じく左端に枠1＋余白10論理ピクセルを確保する。
        self.stream_channels.lineEdit().setTextMargins(11, 0, 0, 0)
        self.stream_channels.setSpecialValueText("自動")
        self.set_limits(0, asio=False)

    def set_limits(self, maximum: int, *, asio: bool) -> None:
        with QSignalBlocker(self.channel):
            self.channel.clear()
            # 共通APIで取得できるのは方向別の最大ch数。端子名を推測せず番号で示す。
            for number in range(1, maximum + 1):
                self.channel.addItem(str(number), number)
            self.channel.setCurrentIndex(-1)
        self.channel.setEnabled(maximum > 0)
        with QSignalBlocker(self.stream_channels):
            self.stream_channels.setRange(0, min(1, maximum) if asio else maximum)
            self.stream_channels.setValue(0)
        self.stream_channels.setEnabled(maximum > 0)


class ConnectionPage(ColumnPage):
    measurement_requested = Signal()
    refresh_requested = Signal()
    check_requested = Signal(bool)
    changed = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._inventory: AudioInventory | None = None
        # DLLはGUIの起動時に決め、列挙・接続テスト・録再を同じ条件で実行する。
        self.enable_asio = sys.platform == "win32" and os.getenv("PYRIR_GUI_DISABLE_ASIO") != "1"
        # メイン画面がページ切り替え時も残るタイトル行に配置する。
        self.refresh = QPushButton("デバイス情報を更新", self)
        self.refresh.hide()
        self.reset_button = QPushButton("設定をリセット")
        self.inventory_status = _text("「デバイス情報を更新」を押して、使える機器を調べます。")
        self.host = _choices("接続方式を選択")
        self.mode = _choices("共有または排他を選択")
        self.mode.addItem("WASAPI 共有", "shared")
        self.mode.addItem("WASAPI 排他", "exclusive")
        self.input = _Endpoint("入力")
        self.output = _Endpoint("出力")
        self.rate = QComboBox()
        self.rate.setEditable(True)
        self.rate.setLineEdit(QuantityEdit("", "Hz"))
        self.rate.lineEdit().setPlaceholderText("選択または手入力")
        # 候補は機器の対応表ではない。手入力を自動補完せず、Enterでも候補に追加しない。
        self.rate.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.rate.setCompleter(None)
        self.rate.addItems([str(hz) for hz in _COMMON_SAMPLE_RATES_HZ])
        self.clock_confirmed = QCheckBox("同じ機器とドライバを使い、入出力のクロックも共通です")
        self.blocksize = QLineEdit()
        self.latency = QComboBox()
        self.latency.setEditable(True)
        self._restore_stream_defaults()
        self.check = QPushButton("接続テスト")
        self.go_measure = QPushButton("測定へ進む")
        self.probe = QPushButton("入力と出力を同時に使えるか確認（無音）")
        self.test_summary = "未実施"
        self.check_status = _text("")
        self._build_layout()

        self.refresh.clicked.connect(lambda: self.refresh_requested.emit())
        self.reset_button.clicked.connect(self._reset_connection)
        self.host.currentIndexChanged.connect(self._host_changed)
        self.mode.currentIndexChanged.connect(self._route_changed)
        # 配線についての申告を変えても、機器へ照会した形式の結果は引き続き有効。
        self.clock_confirmed.toggled.connect(self._notify_changed)
        self.check.clicked.connect(lambda: self.check_requested.emit(False))
        self.go_measure.clicked.connect(lambda: self.measurement_requested.emit())
        self.probe.clicked.connect(lambda: self.check_requested.emit(True))
        for route in (self.input, self.output):
            route.device.currentIndexChanged.connect(
                lambda _index, route=route: self._device_changed(route)
            )
            route.channel.currentIndexChanged.connect(self._edited)
            route.stream_channels.valueChanged.connect(self._edited)
        self.rate.currentTextChanged.connect(self._edited)
        self.blocksize.textChanged.connect(self._edited)
        self.latency.currentTextChanged.connect(self._edited)
        self._reset_hosts()

    def _build_layout(self) -> None:
        settings, right = self.column(), self.column()
        frame, panel, heading = card("オーディオ設定")
        panel.setContentsMargins(22, 20, 22, 20)
        panel.setSpacing(16)
        settings.addWidget(frame)
        attach_help(self.refresh, "refresh")
        attach_help(self.reset_button, "reset")
        self.reset_button.setIcon(QIcon("pyrir:reset.svg"))
        self.reset_button.setProperty("link", True)
        heading.addStretch()
        heading.addWidget(self.reset_button)
        self.inventory_status.setProperty("muted", True)
        panel.addWidget(self.inventory_status)

        for field in (
            self.host,
            self.rate,
            self.mode,
            self.input.device,
            self.input.channel,
            self.input.stream_channels,
            self.output.device,
            self.output.channel,
            self.output.stream_channels,
            self.blocksize,
            self.latency,
        ):
            field.setMinimumHeight(41)
        first = QHBoxLayout()
        first.setSpacing(16)
        first.addWidget(
            FieldBox(
                "接続方式", self.host, "p12", accessible_name="オーディオ接続方式（ホストAPI）"
            ),
            1,
        )
        first.addWidget(
            FieldBox(
                "サンプルレート（手入力可）",
                self.rate,
                "p01",
                accessible_name="サンプルレート（Hz、手入力可）",
            ),
            1,
        )
        panel.addLayout(first)
        self.mode_field = FieldBox("WASAPIのモード", self.mode, "wasapi-mode")
        panel.addWidget(self.mode_field)
        for name, route, device_key, channel_key in (
            ("入力", self.input, "p13", "p14"),
            ("出力", self.output, "output-device", "output-channel"),
        ):
            row = QHBoxLayout()
            row.setSpacing(16)
            row.addWidget(FieldBox(name + "デバイス", route.device, device_key), 4)
            row.addWidget(
                FieldBox(
                    name + " ch", route.channel, channel_key, accessible_name=name + "チャンネル"
                ),
                1,
            )
            panel.addLayout(row)

        self.rate_defaults = _text("")
        self.rate_defaults.setProperty("muted", True)
        self.rate_defaults.setToolTip(
            "デバイス一覧で機器が報告した値です。入力した値が使えるかは「接続テスト」で確認します。"
        )
        panel.addWidget(self.rate_defaults)
        self.route_note = QLabel(
            '<p style="line-height:145%">マイクとスピーカーは同じ機器につなぎます。<br>'
            "ケーブルをつないだ端子の番号を選んでください。</p>"
        )
        self.route_note.setTextFormat(Qt.TextFormat.RichText)
        self.route_note.setWordWrap(True)
        self.route_note.setProperty("note", True)
        panel.addWidget(self.route_note)
        self.clock_panel = self._clock_panel()
        panel.addWidget(self.clock_panel)
        self.details_toggle = QCheckBox("ストリーム設定とデータ形式を表示")
        attach_help(self.details_toggle, "stream-settings")
        panel.addWidget(self.details_toggle)
        settings.addWidget(self._stream_options())
        settings.addStretch()
        right.addWidget(self._route_card())
        right.addWidget(self._check_card())
        right.addStretch()

    def _clock_panel(self) -> QFrame:
        frame = QFrame()
        frame.setObjectName("clockPanel")
        layout = QVBoxLayout(frame)
        layout.setContentsMargins(10, 8, 10, 8)
        layout.setSpacing(4)
        heading = QHBoxLayout()
        title = QLabel("共通クロックの確認")
        title.setBuddy(self.clock_confirmed)
        title.setObjectName("clockTitle")
        self.clock_confirmed.setAccessibleName("共通クロック：" + self.clock_confirmed.text())
        attach_help(self.clock_confirmed, "p40")
        heading.addWidget(title)
        heading.addWidget(help_button(self.clock_confirmed, "p40"))
        heading.addStretch()
        self.clock_status = _text("")
        heading.addWidget(self.clock_status)
        layout.addLayout(heading)
        layout.addWidget(self.clock_confirmed)
        return frame

    def _focus_clock(self) -> None:
        # 縦に並ぶ場合も、見出しとチェック欄を一緒に見せる。申告自体は利用者が行う。
        self.clock_confirmed.setFocus()
        self.ensureWidgetVisible(self.clock_panel, 0, 20)

    def _stream_options(self) -> QWidget:
        details, panel, _ = card("ストリーム設定とデータ形式")
        options = QFormLayout()
        panel.addLayout(options)
        options.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        add_field(options, "ドライバで開く入力チャンネル数", self.input.stream_channels, "p37")
        add_field(options, "ドライバで開く出力チャンネル数", self.output.stream_channels, "p38")
        options.addRow(
            _text(
                "通常は「自動」で使えます。例えば入力2を選ぶと、ASIOは入力2だけを、"
                "ほかの方式は入力1と2を開きます。どちらも録音するのは入力2だけです。"
            )
        )
        add_field(options, "要求ブロック長（フレーム、0で自動）", self.blocksize, "p43")
        add_field(options, "希望レイテンシ（high / low / 秒）", self.latency, "p44")
        options.addRow(
            _text(
                "音が途切れるときは、ブロック長を0（自動）、希望レイテンシをhighにします。"
                "無音の同時接続テストでは、ここでの設定にかかわらず0とhighを使います。"
            )
        )
        add_field(
            options, "機器のビット深度", _text("機器の設定画面で確認してください。"), "bit-depth"
        )
        options.addRow("PyRIRの入出力形式", QLabel("float32（32ビット浮動小数点）"))
        details.hide()
        self.details_toggle.toggled.connect(lambda shown: self._show_section(details, shown))
        return details

    def _route_card(self) -> QWidget:
        frame, panel, heading = card("信号の流れ")
        panel.setContentsMargins(22, 20, 22, 20)
        panel.setSpacing(16)
        self.format_label = _text("")
        self.format_label.setProperty("muted", True)
        heading.addStretch()
        heading.addWidget(self.format_label)
        self.flow = SignalFlow()
        panel.addWidget(self.flow)
        self.route_hint = _text("")
        self.route_hint.setProperty("muted", True)
        panel.addWidget(self.route_hint)
        return frame

    def _check_card(self) -> QWidget:
        frame, panel, heading = card("接続テスト")
        panel.setContentsMargins(22, 20, 22, 20)
        panel.setSpacing(14)
        attach_help(self.check, "check")
        attach_help(self.probe, "p41")
        attach_help(self.go_measure, "measurement-page")
        heading.addWidget(help_button(self.check, "check"))
        heading.addStretch()
        self.check_hint = _text("")
        panel.addWidget(self.check_hint)
        self.check.setMinimumHeight(44)
        self.go_measure.setMinimumHeight(44)
        self.go_measure.setProperty("primary", True)
        self.go_measure.setIcon(QIcon("pyrir:arrow.svg"))
        actions = QHBoxLayout()
        actions.addWidget(self.check, 1)
        actions.addWidget(self.go_measure, 1)
        panel.addLayout(actions)
        probe = QHBoxLayout()
        probe.addWidget(self.probe, 1)
        probe.addWidget(help_button(self.probe, "p41"))
        panel.addLayout(probe)
        reason = QHBoxLayout()
        self.probe_hint = _text("同時接続には共通クロックの確認が必要です。")
        self.probe_hint.setProperty("attention", True)
        self.jump_to_clock = QPushButton("確認欄へ移動")
        self.jump_to_clock.setProperty("link", True)
        self.jump_to_clock.setAccessibleName("共通クロックの確認欄へ移動")
        self.jump_to_clock.clicked.connect(self._focus_clock)
        attach_help(self.jump_to_clock, "p40")
        reason.addWidget(self.probe_hint, 1)
        reason.addWidget(self.jump_to_clock)
        panel.addLayout(reason)
        panel.addWidget(self.check_status)
        return frame

    def _update_diagram(self, pair: str) -> None:
        rate = self.sample_rate()
        parts = [self.mode.currentText() or self.host.currentText()]
        if rate is not None:
            parts.append(f"{rate / 1000:g} kHz")
        self.format_label.setText("　".join(filter(None, parts)))
        src = self.input.channel.currentData()
        dst = self.output.channel.currentData()
        name = "機器を選択"
        if pair == "same_entry":
            name = self._inventory.devices[self.input.device.currentData()].name
        elif pair == "invalid_asio_pair":
            name = "機器が異なります"
        elif pair == "separate_entries":
            name = f"入力 ID {self.input.device.currentData()}　出力 ID {self.output.device.currentData()}"
        self.flow.set_route(name, src, dst, mismatch=pair == "invalid_asio_pair")
        if pair == "invalid_asio_pair":
            hint = _ASIO_PAIR_HINT
        elif self.mode.isEnabledTo(self) and self.mode.currentData() is None:
            hint = "WASAPIのモードを「共有」または「排他」から選んでください。"
        elif not src or not dst:
            hint = "入力と出力を選ぶと、ここに端子の番号が表示されます。"
        elif pair == "separate_entries" and not self.clock_confirmed.isChecked():
            hint = "入力と出力のIDが異なります。機器の仕様で共通クロックか確かめてください。"
        else:
            hint = f"入力 ch {src} で録音し、出力 ch {dst} からスイープ音を流します。"
        self.route_hint.setText(hint)

    def sample_rate(self) -> float | None:
        try:
            rate = float(self.rate.currentText())
        except ValueError:
            return None
        return rate if math.isfinite(rate) and rate > 0 else None

    def route_summary(self, *, compact: bool = False) -> str:
        """右上に表示する接続。狭い画面では入出力のチャンネルとレートを優先する。"""
        if self._inventory is None or self.host.currentData() is None:
            return "入出力未選択"
        host = self._inventory.hostapis[self.host.currentData()].name
        if self.mode.currentData() is not None:
            host = self.mode.currentText()
        parts = [host]
        # 名前が同じ別の機器もある。現在の一覧でIDが一致する場合だけ機器名をまとめる。
        shared = self._device_pair() == "same_entry"
        if shared and not compact:
            index = self.input.device.currentData()
            parts.append(f"{self._inventory.devices[index].name} [ID {index}]")
        for name, route in (("入力", self.input), ("出力", self.output)):
            index = route.device.currentData()
            channel = route.channel.currentData()
            if index is None or channel is None:
                parts.append(f"{name}未選択")
            elif shared or compact:
                parts.append(f"{name} ch {channel}")
            else:
                device_name = self._inventory.devices[index].name
                parts.append(f"{name} {device_name} [ID {index}] ch {channel}")
        rate = self.sample_rate()
        if rate is not None:
            parts.append(f"{rate:g} Hz")
        # ドライバが返す名前に改行があっても、保存値を変えず見出しだけを1行にする。
        return " ".join("　".join(parts).splitlines())

    def _reset_hosts(self) -> None:
        with QSignalBlocker(self.host):
            self.host.clear()
            if self._inventory and self._inventory.devices:
                for host in self._inventory.hostapis:
                    if host.device_indices:
                        self.host.addItem(host.name, host.index)
            self.host.setCurrentIndex(-1)
        self.host.setEnabled(bool(self.host.count()))
        self._populate_devices()

    def _populate_devices(self) -> None:
        host_index = self.host.currentData()
        inventory = self._inventory
        host = inventory.hostapis[host_index] if inventory and host_index is not None else None
        wasapi = host is not None and "wasapi" in host.name.casefold()
        with QSignalBlocker(self.mode):
            self.mode.setCurrentIndex(-1)
            self.mode.setEnabled(wasapi)
            self.mode_field.setVisible(wasapi)
        for direction, route in (("input", self.input), ("output", self.output)):
            with QSignalBlocker(route.device):
                route.device.clear()
                if host and inventory:
                    for index in host.device_indices:
                        device = inventory.devices[index]
                        if getattr(device, f"max_{direction}_channels"):
                            # 一覧のIDを、隣で選ぶチャンネル番号と区別する。
                            route.device.addItem(f"ID {index}　{device.name}", index)
                route.device.setCurrentIndex(-1)
                route.device.setEnabled(bool(route.device.count()))
            route.set_limits(0, asio=False)
        self._reset_confirmation()

    def _reset_confirmation(self) -> None:
        with QSignalBlocker(self.clock_confirmed):
            self.clock_confirmed.setChecked(False)
        self._show_rate_defaults()
        self._forget_test()

    def _show_rate_defaults(self) -> None:
        # 列挙時の既定値は、指定値の可否や現在の動作レートを示さない。
        values = []
        for label, route in (("入力", self.input), ("出力", self.output)):
            index = route.device.currentData()
            if index is not None and self._inventory is not None:
                hz = self._inventory.devices[index].default_sample_rate_hz
                value = f"{int(hz) if hz.is_integer() else hz:,} Hz" if hz > 0 else "不明"
                values.append(f"{label} {value}")
        self.rate_defaults.setText("　".join(["既定のサンプルレート", *values]))
        self.rate_defaults.setVisible(bool(values))

    def _forget_test(self) -> None:
        self.test_summary = "未実施"
        self.check_status.setText("入力と出力は未確認です。")
        self._show_test("untested")

    def _show_section(self, section: QWidget, visible: bool) -> None:
        section.setVisible(visible)
        if visible and self.isVisible():
            # 展開後のレイアウトが確定してから、画面下に隠れた設定や結果まで移動する。
            def reveal():
                if section.isVisible():
                    self.ensureWidgetVisible(section, 0, 20)

            QTimer.singleShot(0, self, reveal)

    def _show_test(self, state: Literal["untested", "passed", "failed"]) -> None:
        self._test_passed = state == "passed"
        self._show_section(self.check_status, state != "untested")
        _set_attention(self.check_hint, state == "failed")
        if state == "failed":
            self.check_hint.setText("入力・出力の選択とサンプルレートを確認してください。")
        elif self._test_passed:
            self.check_hint.setText(self.test_summary)
        else:
            self.check_hint.setText(
                "入力と出力の設定を別々に確認します。録音や再生は始まりません。"
            )
        self._update_buttons()

    def _route_changed(self) -> None:
        self._reset_confirmation()
        self.changed.emit()

    def _edited(self) -> None:
        self._forget_test()
        self.changed.emit()

    def _notify_changed(self) -> None:
        self._update_buttons()
        self.changed.emit()

    def _host_changed(self) -> None:
        self._populate_devices()
        self.changed.emit()

    def _device_changed(self, route: _Endpoint) -> None:
        index = route.device.currentData()
        if index is not None and self._inventory is not None:
            device = self._inventory.devices[index]
            maximum = (
                device.max_input_channels if route is self.input else device.max_output_channels
            )
            route.set_limits(maximum, asio="asio" in device.host_api_name.casefold())
        else:
            route.set_limits(0, asio=False)
        self._route_changed()

    def _device_pair(self) -> str:
        """選択中の一覧・ホスト内のデバイス項目を比較する。物理クロックは照会できない。"""
        host = self.host.currentData()
        src = self.input.device.currentData()
        dst = self.output.device.currentData()
        if self._inventory is None or None in (host, src, dst):
            return "incomplete"
        if src == dst:
            return "same_entry"
        if "asio" in self._inventory.hostapis[host].name.casefold():
            return "invalid_asio_pair"
        return "separate_entries"

    def _clock_evidence(self, pair: str) -> str | None:
        if pair == "same_entry":
            # 共通クロックの組として明示選択された事実だけを記録する。集約・仮想
            # デバイスでもIDが一致し得るので物理同期を確認したとは記録しない。
            return _SAME_ENTRY_DECLARATION
        if pair == "separate_entries" and self.clock_confirmed.isChecked():
            return _CLOCK_DECLARATION
        return None

    def _update_buttons(self) -> None:
        pair = self._device_pair()
        self.clock_panel.setVisible(pair == "separate_entries")
        self.route_note.setVisible(pair != "separate_entries")
        self._update_diagram(pair)
        routes_selected = all(
            route.channel.currentData() is not None for route in (self.input, self.output)
        )
        has_mode = not self.mode.isEnabledTo(self) or self.mode.currentData() is not None
        complete = routes_selected and has_mode and pair != "invalid_asio_pair"
        self.check.setEnabled(complete)
        self.clock_confirmed.setEnabled(complete and pair == "separate_entries")
        can_probe = complete and self._clock_evidence(pair) is not None
        self.probe.setEnabled(can_probe)
        needs_clock = complete and not can_probe
        self.clock_status.setText(
            "確認済み" if self.clock_confirmed.isChecked() else "同時接続・測定に必要"
        )
        _set_attention(self.clock_panel, needs_clock)
        self.probe_hint.setVisible(needs_clock)
        self.jump_to_clock.setVisible(needs_clock)
        self.probe.setAccessibleDescription(
            self.probe_hint.text() if needs_clock else self.probe.toolTip()
        )
        # テストは任意。確認済みの設定を変えたら前回の成功を示す案内も消す。
        ready = can_probe and self._test_passed
        self.go_measure.setVisible(ready)
        self.go_measure.setEnabled(ready)
        if self.check.property("primary") != (not ready):
            self.check.setProperty("primary", not ready)
            self.check.setIcon(QIcon("pyrir:reset.svg" if ready else "pyrir:play.svg"))
            self.check.style().unpolish(self.check)
            self.check.style().polish(self.check)
        if pair == "invalid_asio_pair":
            self.check_status.setText(_ASIO_PAIR_HINT)

    def _restore_stream_defaults(self) -> None:
        # 起動時とリセット時で同じ既定を使い、まとめて変更する途中の状態は通知しない。
        defaults = AcquisitionConfig()
        with (
            QSignalBlocker(self.rate),
            QSignalBlocker(self.blocksize),
            QSignalBlocker(self.latency),
        ):
            self.rate.setCurrentIndex(self.rate.findText(f"{MeasurementConfig().sample_rate_hz:g}"))
            self.blocksize.setText(str(defaults.blocksize))
            self.latency.clear()
            self.latency.addItems(["high", "low"])
            self.latency.setCurrentText(str(defaults.latency))

    def _reset_connection(self) -> None:
        self._restore_stream_defaults()
        self._reset_hosts()
        if self.host.count():
            self.inventory_status.setText("設定をリセットしました。機器の一覧は残しています。")
        self.changed.emit()

    def set_inventory(self, inventory: AudioInventory) -> None:
        previous = self._inventory
        self._inventory = inventory
        if not inventory.devices:
            self._reset_hosts()
            self.inventory_status.setText(
                "機器が見つかりません。電源と接続を確認して「デバイス情報を更新」を押してください。"
            )
            if previous and previous.devices:
                self.changed.emit()
        elif previous and previous.catalog_fingerprint == inventory.catalog_fingerprint:
            self.inventory_status.setText(
                "機器の一覧に変更はありません。つなぎ直したり再起動したりした場合は、"
                "「設定をリセット」を押して選び直してください。"
            )
        else:
            self._reset_hosts()
            note = "機器の一覧が変わりました。" if previous else "機器の一覧を更新しました。"
            self.inventory_status.setText(note)
            self.changed.emit()

    def inventory_failed(self, message: str) -> None:
        had_inventory = self._inventory is not None
        self._inventory = None
        self._reset_hosts()
        self.inventory_status.setText(
            f"デバイス情報の取得に失敗しました。再度更新してください。\n{message}"
        )
        if had_inventory:
            self.changed.emit()

    def request_settings(self, *, require_clock: bool = True) -> dict:
        inventory = self._inventory
        if inventory is None or not inventory.devices:
            raise ValueError("デバイス情報を更新してください。")
        host, src, dst = (
            widget.currentData() for widget in (self.host, self.input.device, self.output.device)
        )
        if None in (host, src, dst):
            raise ValueError(
                "「接続」で接続方式（ホストAPI）と入力・出力デバイスを選んでください。"
            )
        input_channel = self.input.channel.currentData()
        output_channel = self.output.channel.currentData()
        if input_channel is None or output_channel is None:
            raise ValueError("接続した入力と出力のチャンネルを選択してください。")
        if self.mode.isEnabledTo(self) and self.mode.currentData() is None:
            raise ValueError("WASAPIの共有または排他を選択してください。")
        evidence = self._clock_evidence(self._device_pair())
        rate = self.sample_rate()
        if rate is None:
            raise ValueError("サンプルレートには0より大きい数をHzで入力してください（例 48000）。")
        try:
            blocksize = int(self.blocksize.text())
        except ValueError as exc:
            raise ValueError(
                "要求ブロック長には0以上の整数を入力してください。0で自動になります。"
            ) from exc
        try:
            latency_text = self.latency.currentText().strip()
            latency = latency_text if latency_text in ("high", "low") else float(latency_text)
        except ValueError as exc:
            raise ValueError(
                "希望レイテンシはhighかlowを選ぶか、秒数を入力してください（例 0.02）。"
            ) from exc
        selection = AudioSelection(
            host_api=host,
            input_device=src,
            output_device=dst,
            input_channel=input_channel,
            output_channel=output_channel,
            sample_rate_hz=rate,
            wasapi_mode=self.mode.currentData(),
            input_stream_channels=self.input.stream_channels.value() or None,
            output_stream_channels=self.output.stream_channels.value() or None,
            clock_evidence=evidence,
        )
        # 保存した一覧だけで検査できるASIO・端子・stream幅の条件はCLIと共用する。
        # GUIプロセスでPortAudioを初期化したり、機器を開いたりしない。
        try:
            _transport(inventory, selection)
        except AudioConfigurationError as exc:
            if "same device entry" in str(exc):
                raise AudioConfigurationError(_ASIO_PAIR_HINT) from exc
            if "stream channels" in str(exc):
                side = "入力" if str(exc).startswith("input") else "出力"
                number = input_channel if side == "入力" else output_channel
                raise AudioConfigurationError(
                    f"「ドライバで開く{side}チャンネル数」を「自動」か{number}以上にしてください。"
                ) from exc
            raise
        if require_clock and evidence is None:
            raise ValueError(
                "入力と出力が同じ機器・同じクロックで動くことを確かめ、"
                "「接続」の「共通クロック」にチェックを入れてください。"
            )
        try:
            acquisition = AcquisitionConfig(blocksize=blocksize, latency=latency)
        except ValueError as exc:
            raise ValueError(
                "要求ブロック長は0以上の整数、希望レイテンシはhigh、low、または正の秒数を指定してください。"
            ) from exc
        return {
            "inventory": inventory.to_dict(),
            "selection": selection.to_dict(),
            "acquisition": acquisition.to_dict(),
            "enable_asio": self.enable_asio,
        }

    def check_failed(self, message: str) -> None:
        self.test_summary = "失敗（接続画面を確認）"
        self.check_status.setText(f"接続確認に失敗しました。\n{message}")
        self._show_test("failed")

    def set_check_result(self, report: dict) -> None:
        translated = {
            "passed": "成功",
            "failed": "失敗",
            "not_requested": "未実施",
            "not_attempted": "未実施（入力または出力の設定を確認できませんでした）",
        }
        lines = []
        for title, key in (
            ("入力の設定", "individual_input"),
            ("出力の設定", "individual_output"),
            ("入出力の同時接続", "duplex_probe"),
        ):
            result = report[key]
            lines.append(f"{title}：{translated.get(result['status'], result['status'])}")
            for error in (result, result.get("error"), result.get("close_error")):
                if error and error.get("message"):
                    lines.append(str(error["message"]))
        probe = report["duplex_probe"]
        individual_ok = all(
            report[key]["status"] == "passed" for key in ("individual_input", "individual_output")
        )
        if not individual_ok:
            self.test_summary = "入力または出力の確認に失敗しました。詳細は「接続」に表示します。"
        elif probe["status"] == "not_requested":
            self.test_summary = "入力と出力を個別に確認済み。同時接続は未確認です。"
        elif probe["status"] == "passed":
            self.test_summary = "入力と出力に同時に接続できました。"
        else:
            self.test_summary = "同時接続のテストに失敗しました。「接続」を確認してください。"
        if probe["status"] == "passed":
            lines.append("音声ドライバの報告値（実測値ではありません）")
            for key, label, scale, unit in (
                ("reported_sample_rate_hz", "サンプルレート", 1, "Hz"),
                ("reported_input_latency_s", "入力レイテンシ", 1000, "ms"),
                ("reported_output_latency_s", "出力レイテンシ", 1000, "ms"),
            ):
                value = probe.get(key)
                if value is not None:
                    lines.append(f"{label}：{value * scale:g} {unit}")
        self.check_status.setText("\n".join(lines))
        passed = individual_ok and probe["status"] in ("passed", "not_requested")
        self._show_test("passed" if passed else "failed")

    def set_busy(self, busy: bool) -> None:
        self.setEnabled(not busy)
        # 一覧の更新はメイン画面のタイトル行に置く。
        self.refresh.setEnabled(not busy)
