"""接続ページ。音声プロセスへ渡す設定を組み立て、照会結果を表示する。"""

from __future__ import annotations

import math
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
from pyrir.audio_devices import AudioInventory, AudioSelection, _transport
from pyrir.config import MeasurementConfig

from .common import attach_help
from .forms import add_field

_CLOCK_DECLARATION = "同一のオーディオインターフェースとドライバで、入力と出力が共通クロックを使用することを利用者が確認"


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
        self.asio = QCheckBox("WindowsでASIOを有効にして列挙する")
        self.asio.setEnabled(sys.platform == "win32")
        self.refresh = QPushButton("デバイス情報を更新")
        self.refresh.setProperty("primary", True)
        self.reselect = QPushButton("入出力を選び直す")
        self.inventory_status = _text("デバイス一覧は未取得です。")
        self.host = _choices("ホストAPIを選択")
        self.mode = _choices("共有・排他を選択")
        self.mode.addItem("WASAPI 共有", "shared")
        self.mode.addItem("WASAPI 排他", "exclusive")
        self.input = _Endpoint("入力")
        self.output = _Endpoint("出力")
        self.rate = QLineEdit(f"{MeasurementConfig().sample_rate_hz:g}")
        self.clock_confirmed = QCheckBox("入力と出力に同じオーディオインターフェースを使用する")
        self.clock_confirmed.setToolTip(
            "選んだ入出力が同じドライバとサンプルクロックを使うことを確認してください。"
            "入出力の形式を照会するだけならチェックは不要です。"
        )
        self.blocksize = QLineEdit(str(AcquisitionConfig().blocksize))
        self.latency = QComboBox()
        self.latency.setEditable(True)
        self.latency.addItems(["high", "low"])
        self.check = QPushButton("入出力の形式を照会")
        self.probe = QPushButton("全二重ストリームの開閉を確認（無音）")
        self.check_status = _text("形式・開閉とも未確認")
        self._build_layout()

        self.refresh.clicked.connect(lambda: self.refresh_requested.emit())
        self.reselect.clicked.connect(self._reselect)
        self.asio.toggled.connect(self._asio_changed)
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
        attach_help(self.asio, "p39")
        attach_help(self.refresh, "p42")
        attach_help(self.reselect, "p13")
        form.addRow(self.asio)
        for button in (self.refresh, self.reselect, self.check, self.probe):
            button.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
        form.addRow(self.refresh, self.reselect)
        form.addRow(self.inventory_status)
        add_field(form, "ホストAPI", self.host, "p12")
        add_field(form, "WASAPIのモード", self.mode, "p12")
        for name, route in (("入力", self.input), ("出力", self.output)):
            add_field(form, f"{name}デバイス", route.device, "p13")
            add_field(form, f"{name}チャンネル", route.channel, "p14")
        add_field(form, "サンプルレート（Hz）", self.rate, "p01")
        add_field(form, "共通クロック", self.clock_confirmed, "p40")
        self.clock_confirmed.setAccessibleName("共通クロック：" + self.clock_confirmed.text())
        page.addWidget(routes)

        details_toggle = QCheckBox("ストリーム設定とデータ形式を表示")
        page.addWidget(details_toggle)
        details = QWidget()
        options = QFormLayout(details)
        options.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        add_field(options, "入力ストリームの総ch数", self.input.stream_channels, "p37")
        add_field(options, "出力ストリームの総ch数", self.output.stream_channels, "p38")
        add_field(options, "要求ブロック長（フレーム、0で自動）", self.blocksize, "p43")
        add_field(options, "希望レイテンシ（high / low / 秒）", self.latency, "p44")
        add_field(options, "機器のビット深度", _text("共通APIでは取得不可"), "bit-depth")
        options.addRow("PyRIRの入出力形式", QLabel("float32"))
        page.addWidget(details)
        details.hide()
        details_toggle.toggled.connect(details.setVisible)
        verify = QGroupBox("接続確認")
        checks = QVBoxLayout(verify)
        attach_help(self.check, "p12")
        attach_help(self.probe, "p41")
        checks.addWidget(self.check)
        checks.addWidget(self.probe)
        checks.addWidget(_text("開閉確認にはブロック長0（自動）・希望レイテンシhighを使います。"))
        checks.addWidget(self.check_status)
        page.addWidget(verify)
        page.addStretch()

    def enable_asio(self) -> bool:
        return self.asio.isChecked()

    def sample_rate(self) -> float | None:
        try:
            rate = float(self.rate.text())
        except ValueError:
            return None
        return rate if math.isfinite(rate) and rate > 0 else None

    def route_summary(self) -> str:
        if self._inventory is None or self.host.currentData() is None:
            return "入出力未選択"
        host = self._inventory.hostapis[self.host.currentData()].name
        if self.mode.currentData() is not None:
            host = self.mode.currentText()
        parts = [host]
        for name, route in (("入力", self.input), ("出力", self.output)):
            index = route.device.currentData()
            channel = route.channel.currentData()
            if index is None or channel is None:
                parts.append(f"{name}未選択")
            else:
                device_name = self._inventory.devices[index].name
                parts.append(f"{name} {device_name} [ID {index}] ch {channel}")
        rate = self.sample_rate()
        if rate is not None:
            parts.append(f"{rate:g} Hz")
        return " ／ ".join(parts)

    def _reset_hosts(self) -> None:
        with QSignalBlocker(self.host):
            self.host.clear()
            if self._inventory and self._inventory.devices:
                for host in self._inventory.hostapis:
                    if host.device_indices:
                        self.host.addItem(f"{host.index}  {host.name}", host.index)
            self.host.setCurrentIndex(-1)
        self.host.setEnabled(bool(self.host.count()))
        self.reselect.setEnabled(bool(self.host.count()))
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
                            route.device.addItem(f"{index}  {device.name}", index)
                route.device.setCurrentIndex(-1)
                route.device.setEnabled(bool(route.device.count()))
            route.set_limits(0, asio=False)
        self._reset_confirmation()
        self._update_buttons()

    def _reset_confirmation(self) -> None:
        with QSignalBlocker(self.clock_confirmed):
            self.clock_confirmed.setChecked(False)
        self.check_status.setText("形式・開閉とも未確認")

    def _route_changed(self) -> None:
        self._reset_confirmation()
        self._notify_changed()

    def _edited(self) -> None:
        self.check_status.setText("形式・開閉とも未確認")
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

    def _update_buttons(self) -> None:
        routes_selected = all(
            route.channel.currentData() is not None for route in (self.input, self.output)
        )
        has_mode = not self.mode.isEnabledTo(self) or self.mode.currentData() is not None
        complete = routes_selected and has_mode
        self.check.setEnabled(complete)
        self.clock_confirmed.setEnabled(complete)
        self.probe.setEnabled(complete and self.clock_confirmed.isChecked())

    def _asio_changed(self) -> None:
        self._inventory = None
        self._reset_hosts()
        self.inventory_status.setText(
            "ASIOの有効化要求を変更しました。デバイス情報を更新してください。"
        )
        self.changed.emit()

    def _reselect(self) -> None:
        # 同型機の抜き差しをfingerprintから判断できないため利用者も明示解除できる。
        self._reset_hosts()
        self.inventory_status.setText(
            "選択を解除しました。接続中の入出力と共通クロックを確認してください。"
        )
        self.changed.emit()

    def set_inventory(self, inventory: AudioInventory) -> None:
        previous = self._inventory
        self._inventory = inventory
        if not inventory.devices:
            self._reset_hosts()
            self.inventory_status.setText(
                "機器が見つかりません。接続後にデバイス情報を更新してください。"
            )
            if previous and previous.devices:
                self.changed.emit()
        elif previous and previous.catalog_fingerprint == inventory.catalog_fingerprint:
            self.inventory_status.setText(
                "一覧の記述は同じです。抜き差しや再起動があれば「入出力を選び直す」を押してください。"
            )
        else:
            self._reset_hosts()
            note = "一覧が変わりました。" if previous else "一覧を取得しました。"
            self.inventory_status.setText(note + "ホストAPI、入力と出力を選択してください。")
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
            raise ValueError("ホストAPI、入力デバイス、出力デバイスを選択してください。")
        input_channel = self.input.channel.currentData()
        output_channel = self.output.channel.currentData()
        if input_channel is None or output_channel is None:
            raise ValueError("接続した入力と出力のチャンネルを選択してください。")
        if self.mode.isEnabledTo(self) and self.mode.currentData() is None:
            raise ValueError("WASAPIの共有または排他を選択してください。")
        evidence = _CLOCK_DECLARATION if self.clock_confirmed.isChecked() else None
        if require_clock and not evidence:
            raise ValueError(
                "「接続」で同じ機器の入出力を選び、「共通クロック」にチェックしてください。"
            )
        rate = self.sample_rate()
        if rate is None:
            raise ValueError("サンプルレートには正の有限値（Hz）を入力してください。")
        try:
            blocksize = int(self.blocksize.text())
            latency_text = self.latency.currentText().strip()
            latency = latency_text if latency_text in ("high", "low") else float(latency_text)
        except ValueError as exc:
            raise ValueError("要求ブロック長と希望レイテンシの入力値を確認してください。") from exc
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
        _transport(inventory, selection)
        acquisition = AcquisitionConfig(blocksize=blocksize, latency=latency)
        return {
            "inventory": inventory.to_dict(),
            "selection": selection.to_dict(),
            "acquisition": acquisition.to_dict(),
            "enable_asio": self.enable_asio(),
        }

    def check_failed(self, message: str) -> None:
        self.check_status.setText(f"接続確認に失敗しました。\n{message}")

    def set_check_result(self, report: dict) -> None:
        translated = {
            "passed": "成功",
            "failed": "失敗",
            "not_requested": "未実施",
            "not_attempted": "形式照会に失敗したため未実施",
        }
        lines = []
        for title, key in (
            ("入力形式", "individual_input"),
            ("出力形式", "individual_output"),
            ("全二重の開閉", "duplex_probe"),
        ):
            result = report[key]
            lines.append(f"{title}：{translated.get(result['status'], result['status'])}")
            for error in (result, result.get("error"), result.get("close_error")):
                if error and error.get("message"):
                    lines.append(str(error["message"]))
        probe = report["duplex_probe"]
        if probe["status"] == "passed":
            for key, label, scale, unit in (
                ("reported_sample_rate_hz", "レート", 1, "Hz"),
                ("reported_input_latency_s", "入力レイテンシ", 1000, "ms"),
                ("reported_output_latency_s", "出力レイテンシ", 1000, "ms"),
            ):
                value = probe.get(key)
                if value is not None:
                    lines.append(f"API報告の{label}：{value * scale:g} {unit}")
        self.check_status.setText("\n".join(lines))

    def set_busy(self, busy: bool) -> None:
        self.setEnabled(not busy)
