"""接続ページ。音声プロセスへ渡す設定を組み立て、照会結果を表示する。"""

from __future__ import annotations

import math
import os
import sys

from PySide6.QtCore import QSignalBlocker, Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFormLayout,
    QGroupBox,
    QLabel,
    QLineEdit,
    QPushButton,
    QSizePolicy,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from pyrir.acquisition import AcquisitionConfig
from pyrir.audio_devices import AudioConfigurationError, AudioInventory, AudioSelection, _transport
from pyrir.config import MeasurementConfig

from .common import attach_help
from .forms import add_field

_CLOCK_DECLARATION = "同一のオーディオインターフェースとドライバで、入力と出力が共通クロックを使用することを利用者が確認"
_SAME_ENTRY_DECLARATION = (
    "共通クロックで使用する入出力として、利用者が同じデバイス項目を選択（物理同期は未検証）"
)
_ASIO_PAIR_HINT = "ASIOでは、入力と出力に同じデバイス項目を選んでください。"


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


class _Endpoint:
    """機器の列挙番号、物理端子のch、streamで開く総ch数は別の値。"""

    def __init__(self, name: str) -> None:
        self.device = _choices(f"{name}デバイスを選択")
        self.channel = _choices("チャンネルを選択")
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


class ConnectionPage(QWidget):
    refresh_requested = Signal()
    check_requested = Signal(bool)
    changed = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._inventory: AudioInventory | None = None
        # DLLはGUIの起動時に決め、列挙・接続テスト・録再を同じ条件で実行する。
        self.enable_asio = sys.platform == "win32" and os.getenv("PYRIR_GUI_DISABLE_ASIO") != "1"
        self.refresh = QPushButton("デバイス情報を更新")
        self.refresh.setProperty("primary", True)
        self.reset_button = QPushButton("設定をリセット")
        self.inventory_status = _text("「デバイス情報を更新」を押して、使える機器を調べます。")
        self.host = _choices("接続方式を選択")
        self.mode = _choices("共有または排他を選択")
        self.mode.addItem("WASAPI 共有", "shared")
        self.mode.addItem("WASAPI 排他", "exclusive")
        self.input = _Endpoint("入力")
        self.output = _Endpoint("出力")
        self.rate = QLineEdit()
        self.clock_confirmed = QCheckBox("同じ機器とドライバを使い、入出力のクロックも共通です")
        self.blocksize = QLineEdit()
        self.latency = QComboBox()
        self.latency.setEditable(True)
        self._restore_stream_defaults()
        self.check = QPushButton("接続テスト")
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
        self.probe.clicked.connect(lambda: self.check_requested.emit(True))
        for route in (self.input, self.output):
            route.device.currentIndexChanged.connect(
                lambda _index, route=route: self._device_changed(route)
            )
            route.channel.currentIndexChanged.connect(self._edited)
            route.stream_channels.valueChanged.connect(self._edited)
        for field in (self.rate, self.blocksize):
            field.textChanged.connect(self._edited)
        self.latency.currentTextChanged.connect(self._edited)
        self._reset_hosts()

    def _build_layout(self) -> None:
        page = QVBoxLayout(self)
        routes = QGroupBox("入出力の組み合わせ")
        form = QFormLayout(routes)
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        attach_help(self.refresh, "refresh")
        attach_help(self.reset_button, "reset")
        for button in (self.refresh, self.reset_button, self.check, self.probe):
            button.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
        form.addRow(self.refresh, self.reset_button)
        form.addRow(self.inventory_status)
        add_field(form, "オーディオ接続方式（ホストAPI）", self.host, "p12")
        add_field(form, "WASAPIのモード", self.mode, "wasapi-mode")
        form.addRow(
            _text(
                "同じ機器の中から、マイクをつないだ入力とスピーカーにつながる出力を選びます。"
                "録音と再生には共通のクロックが必要です。"
            )
        )
        add_field(form, "入力デバイス", self.input.device, "p13")
        add_field(form, "入力チャンネル", self.input.channel, "p14")
        add_field(form, "出力デバイス", self.output.device, "output-device")
        add_field(form, "出力チャンネル", self.output.channel, "output-channel")
        add_field(form, "サンプルレート（Hz）", self.rate, "p01")
        self._routes_form = form
        self._clock_row = form.rowCount()
        add_field(form, "共通クロック", self.clock_confirmed, "p40")
        self.clock_confirmed.setAccessibleName("共通クロック：" + self.clock_confirmed.text())
        page.addWidget(routes)

        details_toggle = QCheckBox("ストリーム設定とデータ形式を表示")
        attach_help(details_toggle, "stream-settings")
        page.addWidget(details_toggle)
        details = QWidget()
        options = QFormLayout(details)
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
            _text("音が途切れるときは、ブロック長を0（自動）、希望レイテンシをhighにします。")
        )
        add_field(
            options, "機器のビット深度", _text("機器の設定画面で確認してください。"), "bit-depth"
        )
        options.addRow("PyRIRの入出力形式", QLabel("float32（32ビット浮動小数点）"))
        page.addWidget(details)
        details.hide()
        details_toggle.toggled.connect(details.setVisible)
        verify = QGroupBox("接続確認")
        checks = QVBoxLayout(verify)
        attach_help(self.check, "check")
        attach_help(self.probe, "p41")
        checks.addWidget(self.check)
        checks.addWidget(
            _text("選んだ設定が使えるか、入力と出力を別々に確認します。音は出ません。")
        )
        checks.addWidget(self.probe)
        checks.addWidget(
            _text(
                "入力と出力に同時に接続し、すぐに切断します。録音や再生は始まりません。"
                "この確認ではブロック長を0（自動）、希望レイテンシをhighに固定します。"
            )
        )
        checks.addWidget(self.check_status)
        page.addWidget(verify)
        page.addStretch()

    def sample_rate(self) -> float | None:
        try:
            rate = float(self.rate.text())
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
        self._update_buttons()

    def _reset_confirmation(self) -> None:
        with QSignalBlocker(self.clock_confirmed):
            self.clock_confirmed.setChecked(False)
        self._forget_test()

    def _forget_test(self) -> None:
        self.test_summary = "未実施"
        self.check_status.setText("入力と出力は未確認です。")

    def _route_changed(self) -> None:
        self._reset_confirmation()
        self._notify_changed()

    def _edited(self) -> None:
        self._forget_test()
        self._notify_changed()

    def _notify_changed(self) -> None:
        self._update_buttons()
        self.changed.emit()

    def _host_changed(self) -> None:
        self._populate_devices()
        self._edited()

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
        self._routes_form.setRowVisible(self._clock_row, pair == "separate_entries")
        routes_selected = all(
            route.channel.currentData() is not None for route in (self.input, self.output)
        )
        has_mode = not self.mode.isEnabledTo(self) or self.mode.currentData() is not None
        complete = routes_selected and has_mode and pair != "invalid_asio_pair"
        self.check.setEnabled(complete)
        self.clock_confirmed.setEnabled(complete and pair == "separate_entries")
        self.probe.setEnabled(complete and self._clock_evidence(pair) is not None)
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
            self.rate.setText(f"{MeasurementConfig().sample_rate_hz:g}")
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
        if any(
            report[key]["status"] != "passed" for key in ("individual_input", "individual_output")
        ):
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

    def set_busy(self, busy: bool) -> None:
        self.setEnabled(not busy)
