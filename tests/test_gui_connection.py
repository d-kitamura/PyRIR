"""合成したPortAudioの機器一覧から接続GUIの操作を検証する。"""

from dataclasses import replace

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QCheckBox

from pyrir import audio_devices as audio
from pyrir.gui.connection import ConnectionPage
from pyrir.gui.window import MainWindow
from tests.test_audio_devices import backend as backend
from tests.test_audio_devices import inventory as inventory


@pytest.fixture
def page(qapp):
    widget = ConnectionPage()
    yield widget
    widget.close()
    widget.deleteLater()


def _choose(box, data):
    index = box.findData(data)
    assert index >= 0
    box.setCurrentIndex(index)


def _wasapi(page, inventory):
    page.set_inventory(inventory)
    _choose(page.host, 1)
    _choose(page.input.device, 2)
    _choose(page.output.device, 3)
    _choose(page.input.channel, 2)
    _choose(page.output.channel, 1)
    _choose(page.mode, "shared")


def test_route_diagram_tracks_live_settings_and_reflows(qapp, page, inventory):
    assert page.mode_field.isHidden()
    _wasapi(page, inventory)
    page.clock_confirmed.click()
    page.rate.setEditText("44100")
    assert not page.mode_field.isHidden()
    assert "WASAPI 共有" in page.format_label.text() and "44.1 kHz" in page.format_label.text()
    assert page.flow._drawing.isValid()
    assert (
        "IN 2" in page.flow.accessibleDescription() and "OUT 1" in page.flow.accessibleDescription()
    )
    before = page.request_settings()
    em = page.fontMetrics().horizontalAdvance("測")
    page.resize(96 * em, 720)
    page.show()
    qapp.processEvents()
    assert page.flow.mapTo(page, page.flow.rect().topLeft()).x() > page.width() // 2
    # 説明が折り返される幅で詳細を展開しても、上の入力欄を途中で切らない。
    page.resize(70 * em, 610)
    page.details_toggle.click()
    qapp.processEvents()
    assert page.mode_field.rect().contains(page.mode.geometry())
    assert page.input.stream_channels.isVisible()
    page.resize(50 * em, 610)
    qapp.processEvents()
    assert (
        page.flow.mapTo(page, page.flow.rect().topLeft()).y()
        > page.host.mapTo(page, page.host.rect().bottomLeft()).y()
    )
    assert page.horizontalScrollBar().maximum() == 0
    assert page.request_settings() == before
    _choose(page.host, 0)
    assert page.mode_field.isHidden() and "WASAPI" not in page.format_label.text()
    for route in (page.input, page.output):
        _choose(route.device, 0)
        _choose(route.channel, 3)
    assert inventory.devices[0].name in page.flow.accessibleDescription()
    assert (
        "IN 3" in page.flow.accessibleDescription() and "OUT 3" in page.flow.accessibleDescription()
    )
    page.reset_button.click()
    assert (
        "IN —" in page.flow.accessibleDescription() and "OUT —" in page.flow.accessibleDescription()
    )


def test_connection_result_and_next_step_follow_settings_and_clock(qapp, inventory):
    window = MainWindow()
    page = window.connection
    try:
        _wasapi(page, inventory)
        window.resize(1280, 610)
        window.show()
        qapp.processEvents()
        assert page.go_measure.isHidden() and page.check_status.isHidden()
        assert all("テスト結果" not in box.text() for box in page.findChildren(QCheckBox))
        assert page.probe_hint.isVisible() and "共通クロック" in page.probe_hint.text()
        selection = audio.AudioSelection(**page.request_settings(require_clock=False)["selection"])
        report = audio.check_audio_configuration(inventory, selection)
        page.set_check_result(report.to_dict())
        assert page.go_measure.isHidden() and page.probe_hint.isVisible()
        qapp.processEvents()
        assert page.check_status.isVisible() and "同時接続：未実施" in page.check_status.text()
        last_line = page.check_status.mapTo(page.viewport(), page.check_status.rect().bottomLeft())
        assert page.viewport().rect().contains(last_line)
        page.clock_confirmed.click()
        assert not page.go_measure.isHidden()
        assert page.probe_hint.isHidden() and page.probe.isEnabled()
        assert page.check_status.isVisible()
        assert window.pages.currentWidget() is page
        page.go_measure.click()
        assert window.pages.currentWidget() is window.measurement
        assert window._active is None
        window.navigation.button(0).click()
        page.check_failed("応答なし")
        assert page.go_measure.isHidden()
        assert not page.check_status.isHidden() and "応答なし" in page.check_status.text()
        page.set_check_result(report.to_dict())
        assert not page.go_measure.isHidden()
        _choose(page.input.channel, 1)
        assert page.go_measure.isHidden()
        assert page.check_status.isHidden() and page.test_summary == "未実施"
    finally:
        window.close()
        window.deleteLater()


def test_clock_shortcut_reveals_the_unchecked_box_on_a_narrow_screen(qapp, page, inventory):
    _wasapi(page, inventory)
    page.resize(50 * page.fontMetrics().horizontalAdvance("測"), 460)
    page.show()
    page.activateWindow()
    qapp.processEvents()
    page.verticalScrollBar().setValue(page.verticalScrollBar().maximum())
    assert page.clock_panel.property("attention") and page.jump_to_clock.isVisible()
    assert "同時接続" in page.clock_status.text()
    viewport = page.viewport()
    panel = page.clock_panel
    assert not viewport.rect().contains(panel.mapTo(viewport, panel.rect().topLeft()))
    page.jump_to_clock.click()
    qapp.processEvents()
    assert page.clock_confirmed.hasFocus() and not page.clock_confirmed.isChecked()
    assert not page.probe.isEnabled()
    assert viewport.rect().contains(panel.mapTo(viewport, panel.rect().topLeft()))
    QTest.keyClick(page.clock_confirmed, Qt.Key.Key_Space)
    assert not page.clock_panel.property("attention") and page.clock_status.text() == "確認済み"
    assert page.jump_to_clock.isHidden() and page.probe.isEnabled()
    _choose(page.mode, "exclusive")
    assert page.clock_panel.property("attention") and not page.clock_confirmed.isChecked()
    assert page.jump_to_clock.isVisible() and not page.probe.isEnabled()
    page.reset_button.click()
    assert page.clock_panel.isHidden() and page.jump_to_clock.isHidden()


def test_reset_restores_connection_defaults_and_preserves_host_inventory(page, inventory):
    assert page.reset_button.text() == "設定をリセット" and page.check.text() == "接続テスト"
    # 一覧を取得する前に編集したレートもリセットできる。
    page.rate.setEditText("96000")
    page.reset_button.click()
    assert page.rate.currentText() == "48000" and page.host.count() == 0

    _wasapi(page, inventory)
    page.rate.setEditText("44100")
    page.input.stream_channels.setValue(2)
    page.output.stream_channels.setValue(2)
    page.blocksize.setText("960")
    page.latency.setCurrentText("0.02")
    changes = []
    page.changed.connect(lambda: changes.append(True))
    page.reset_button.click()

    assert changes == [True]
    assert page.host.currentData() is None and page.mode.currentData() is None
    # メニューには名前を表示し、実際の照合には元のホストIDを使う。
    assert [(page.host.itemText(i), page.host.itemData(i)) for i in range(page.host.count())] == [
        (host.name, host.index) for host in inventory.hostapis if host.device_indices
    ]
    assert page.rate.currentText() == "48000" and page.blocksize.text() == "0"
    assert page.latency.currentText() == "high"
    for endpoint in (page.input, page.output):
        assert endpoint.device.currentData() is None and endpoint.channel.currentData() is None
        assert endpoint.stream_channels.value() == 0
    assert not page.check.isEnabled() and not page.probe.isEnabled()
    assert "未確認" in page.check_status.text()


def test_reported_rate_defaults_track_devices_without_changing_the_requested_rate(page, inventory):
    devices = list(inventory.devices)
    devices[2] = replace(devices[2], default_sample_rate_hz=44100)
    devices[3] = replace(devices[3], default_sample_rate_hz=0)
    page.set_inventory(replace(inventory, devices=tuple(devices)))
    assert page.rate_defaults.isHidden()
    _choose(page.host, 1)
    _choose(page.input.device, 2)
    assert "入力 44,100 Hz" in page.rate_defaults.text() and "出力" not in page.rate_defaults.text()
    _choose(page.output.device, 3)
    assert "出力 不明" in page.rate_defaults.text()
    assert page.sample_rate() == 48000
    page.rate.setEditText("45000")
    _choose(page.host, 0)
    assert page.rate_defaults.isHidden()
    for route in (page.input, page.output):
        _choose(route.device, 0)
        _choose(route.channel, 1)
    assert page.rate_defaults.text().count("48,000 Hz") == 2
    assert page.request_settings()["selection"]["sample_rate_hz"] == 45000
    page.reset_button.click()
    assert page.rate_defaults.isHidden()


def test_distinct_mme_ids_keep_format_check_separate_from_clock_confirmation(page, backend):
    # 同一ブランドの入出力でも、別IDならクロックは自動で判定できない。
    backend.hostapis[1]["name"] = "MME"
    inventory = audio.discover_audio_devices()
    page.set_inventory(inventory)
    _choose(page.host, 1)
    for route, index in ((page.input, 2), (page.output, 3)):
        _choose(route.device, index)
        _choose(route.channel, 1)
    assert page.check.isEnabled() and not page.probe.isEnabled()
    assert not page.probe_hint.isHidden()
    with pytest.raises(ValueError, match="共通クロック"):
        page.request_settings()
    page.rate.setEditText("45000")
    selection = audio.AudioSelection(**page.request_settings(require_clock=False)["selection"])
    backend.input_failure = True
    page.set_check_result(audio.check_audio_configuration(inventory, selection).to_dict())
    assert backend.input_calls[-1]["samplerate"] == backend.output_calls[-1]["samplerate"] == 45000
    assert not page.check_status.isHidden() and "入力の設定：失敗" in page.check_status.text()
    assert "出力の設定：成功" in page.check_status.text()
    assert not backend.stream_calls
    page.rate.setEditText("48000")
    assert page.check_status.isHidden() and not page.probe.isEnabled()
    page.clock_confirmed.click()
    assert page.probe.isEnabled() and page.probe_hint.isHidden()
    page.clock_confirmed.click()
    assert not page.probe.isEnabled() and not page.probe_hint.isHidden()


def test_channel_choices_follow_each_device_and_require_explicit_selection(page, inventory):
    # 入出力のch数が異なる機器と、出力が1chだけの機器を切り替える。
    devices = list(inventory.devices)
    devices[1] = replace(devices[1], max_output_channels=1)
    page.set_inventory(replace(inventory, devices=tuple(devices)))
    _choose(page.host, 0)
    for route, label, count in (
        (page.input, "入力チャンネル", 8),
        (page.output, "出力チャンネル", 4),
    ):
        combo = route.channel
        assert not combo.isEnabled() and combo.count() == 0
        _choose(route.device, 0)
        assert combo.isEnabled() and not combo.isEditable() and combo.lineEdit() is None
        assert combo.accessibleName() == label
        assert combo.placeholderText() and combo.currentIndex() == -1
        assert [combo.itemData(i) for i in range(combo.count())] == list(range(1, count + 1))
        assert [combo.itemText(i) for i in range(combo.count())] == [
            str(i) for i in range(1, count + 1)
        ]
        QTest.keyClick(combo, Qt.Key.Key_Down)
        assert combo.currentData() == 1
        _choose(combo, count)
    assert page.check.isEnabled()
    # 同じデバイス項目を選べば二重の申告は不要。IDは物理クロックの実測値ではない。
    assert page.probe.isEnabled() and not page.clock_confirmed.isVisibleTo(page)
    assert "同じデバイス項目を選択" in page.request_settings()["selection"]["clock_evidence"]
    _choose(page.output.device, 1)
    assert page.input.channel.currentData() == 8
    assert page.output.channel.count() == 1 and page.output.channel.itemData(0) == 1
    assert page.output.channel.currentIndex() == -1 and not page.check.isEnabled()
    page.reset_button.click()
    for route in (page.input, page.output):
        assert route.channel.count() == 0 and not route.channel.isEnabled()


def test_explicit_selection_and_separate_check_requests(page, inventory):
    refreshes = []
    checks = []
    page.refresh_requested.connect(lambda: refreshes.append(True))
    page.check_requested.connect(checks.append)
    assert page.route_summary() == "入出力未選択"
    with pytest.raises(ValueError, match="デバイス情報を更新"):
        page.request_settings()
    page.refresh.click()
    assert refreshes == [True]
    page.set_inventory(inventory)
    assert page.host.currentIndex() == -1
    _choose(page.host, 1)
    assert page.input.device.currentIndex() == page.output.device.currentIndex() == -1
    _choose(page.input.device, 2)
    _choose(page.output.device, 3)
    assert page.input.device.currentText() == f"ID 2　{inventory.devices[2].name}"
    assert page.output.device.currentText() == f"ID 3　{inventory.devices[3].name}"
    with pytest.raises(ValueError, match="チャンネル"):
        page.request_settings()
    assert page.input.device.findData(3) == page.output.device.findData(2) == -1
    _choose(page.input.channel, 1)
    _choose(page.output.channel, 2)
    with pytest.raises(ValueError, match="共有または排他"):
        page.request_settings()
    _choose(page.mode, "exclusive")
    page.check.click()
    page.probe.click()
    assert checks == [False]
    assert page.request_settings(require_clock=False)["selection"]["clock_evidence"] is None
    with pytest.raises(ValueError, match="共通クロック"):
        page.request_settings()
    page.clock_confirmed.setChecked(True)
    page.probe.click()
    assert checks == [False, True]
    page.input.stream_channels.setValue(2)
    page.blocksize.setText("960")
    page.latency.setCurrentText("0.02")
    request = page.request_settings()
    assert audio.AudioInventory.from_dict(request["inventory"]) == inventory
    assert request["selection"] == {
        "host_api": 1,
        "wasapi_mode": "exclusive",
        "input_device": 2,
        "output_device": 3,
        "input_channel": 1,
        "output_channel": 2,
        "sample_rate_hz": 48000,
        "input_stream_channels": 2,
        "output_stream_channels": None,
        "clock_evidence": "同一のオーディオインターフェースとドライバで、入力と出力が共通クロックを使用することを利用者が確認",
    }
    assert request["acquisition"]["blocksize"] == 960
    assert request["acquisition"]["latency"] == 0.02
    assert "排他" in page.route_summary()
    assert "Synthetic interface output [ID 3] ch 2" in page.route_summary()


def test_refresh_reconnect_and_reported_values(page, inventory):
    _wasapi(page, inventory)
    page.clock_confirmed.setChecked(True)
    selection = audio.AudioSelection(**page.request_settings()["selection"])
    report = audio.check_audio_configuration(inventory, selection, probe_duplex=True)
    page.set_check_result(report.to_dict())
    assert not page.check_status.isHidden()
    assert "入出力の同時接続：成功" in page.check_status.text()
    assert "ドライバの報告値（実測値ではありません）" in page.check_status.text()
    assert "入力レイテンシ：20 ms" in page.check_status.text()
    assert "同時に接続できました" in page.test_summary
    changes = []
    page.changed.connect(lambda: changes.append("changed"))
    new_time = replace(inventory, collected_at="2026-01-01T00:00:00Z")
    page.set_inventory(new_time)
    assert changes == []
    assert page.request_settings()["inventory"]["collected_at"] == new_time.collected_at
    assert "入出力の同時接続：成功" in page.check_status.text()
    page.set_busy(True)
    assert not page.refresh.isEnabled() and not page.reset_button.isEnabled()
    page.set_busy(False)
    page.reset_button.click()
    assert changes == ["changed"]
    assert page.host.currentIndex() == -1 and not page.clock_confirmed.isChecked()
    with pytest.raises(ValueError, match="ホストAPI"):
        page.request_settings()
    assert "未確認" in page.check_status.text()


def test_format_check_survives_confirmation_and_mode_change_resets_it(page, inventory):
    _wasapi(page, inventory)
    selection = audio.AudioSelection(**page.request_settings(require_clock=False)["selection"])
    assert selection.clock_evidence is None and not page.probe.isEnabled()
    report = audio.check_audio_configuration(inventory, selection)
    page.set_check_result(report.to_dict())
    before = page.check_status.text()
    assert "入力の設定：成功" in before and "出力の設定：成功" in before
    assert "入出力の同時接続：未実施" in before and "同時接続は未確認" in page.test_summary
    page.clock_confirmed.click()
    assert page.probe.isEnabled() and page.check_status.text() == before
    _choose(page.mode, "exclusive")
    assert not page.clock_confirmed.isChecked() and not page.probe.isEnabled()
    assert page.request_settings(require_clock=False)["selection"]["clock_evidence"] is None
    assert "未確認" in page.check_status.text()


def test_catalog_change_and_failure_cannot_keep_old_routes(page, inventory):
    _wasapi(page, inventory)
    page.clock_confirmed.setChecked(True)
    devices = (replace(inventory.devices[0], name="Changed"), *inventory.devices[1:])
    new_inventory = replace(inventory, devices=devices)
    changes = []
    page.changed.connect(lambda: changes.append("changed"))
    page.set_inventory(new_inventory)
    assert changes == ["changed"]
    assert "一覧が変わりました" in page.inventory_status.text()
    assert not page.clock_confirmed.isChecked() and not page.check.isEnabled()
    with pytest.raises(ValueError, match="ホストAPI"):
        page.request_settings()
    page.inventory_failed("列挙例外")
    assert "列挙例外" in page.inventory_status.text()
    assert not page.host.count() and page.refresh.isEnabled()
    assert changes == ["changed", "changed"]
    empty = replace(inventory, devices=(), hostapis=(), asio_available=False)
    page.set_inventory(empty)
    assert "機器が見つかりません" in page.inventory_status.text()
    assert not page.check.isEnabled()
    with pytest.raises(ValueError, match="デバイス情報を更新"):
        page.request_settings()
    _wasapi(page, inventory)
    assert page.check.isEnabled()


def test_asio_must_use_one_device_entry_even_when_names_match(page, inventory):
    page.set_inventory(inventory)
    _choose(page.host, 0)
    _choose(page.input.device, 0)
    _choose(page.output.device, 1)
    _choose(page.input.channel, 5)
    _choose(page.output.channel, 2)
    assert (
        not page.clock_confirmed.isVisibleTo(page)
        and not page.check.isEnabled()
        and not page.probe.isEnabled()
    )
    assert "同じデバイス項目" in page.check_status.text()
    with pytest.raises(audio.AudioConfigurationError, match="ASIO.*同じデバイス項目"):
        page.request_settings()
    _choose(page.output.device, 0)
    assert not page.clock_confirmed.isChecked()
    assert page.output.channel.currentData() is None
    _choose(page.output.channel, 2)
    assert page.input.stream_channels.maximum() == page.output.stream_channels.maximum() == 1
    assert page.request_settings(require_clock=False)["selection"]["output_channel"] == 2


def test_same_named_endpoints_require_confirmation_after_switching_hosts(page, inventory):
    # 同一機器がWASAPIに同じ名前の録音・再生端点として現れる構成を模擬する。
    devices = tuple(
        replace(d, name="同じ表示名") if d.index in (2, 3) else d for d in inventory.devices
    )
    named_inventory = replace(inventory, devices=devices)
    page.set_inventory(inventory)
    _choose(page.host, 2)
    for endpoint in (page.input, page.output):
        _choose(endpoint.device, 4)
        _choose(endpoint.channel, 1)
    assert not page.clock_confirmed.isVisibleTo(page) and page.probe.isEnabled()
    selection = audio.AudioSelection(**page.request_settings()["selection"])
    report = audio.check_audio_configuration(inventory, selection, probe_duplex=True)
    assert report.selection.clock_evidence and "物理同期は未検証" in report.selection.clock_evidence
    assert report.duplex_probe.status == "passed"
    assert report.physical_clock_verified is False

    page.set_inventory(named_inventory)
    _choose(page.host, 1)
    _choose(page.input.device, 2)
    _choose(page.output.device, 3)
    _choose(page.mode, "shared")
    _choose(page.input.channel, 1)
    _choose(page.output.channel, 1)
    assert "入力 同じ表示名 [ID 2] ch 1" in page.route_summary()
    assert "出力 同じ表示名 [ID 3] ch 1" in page.route_summary()
    assert page.clock_confirmed.isVisibleTo(page)
    assert page.check.isEnabled() and not page.probe.isEnabled()
    assert page.request_settings(require_clock=False)["selection"]["clock_evidence"] is None


def test_header_fits_one_line_and_keeps_full_route_when_resized(qapp, inventory):
    window = MainWindow()
    window.resize(1080, 780)
    window.show()
    qapp.processEvents()
    width = window.width()
    page = window.connection
    header = window.route
    # 画面幅を超える長さ・改行・記号を含む機器名も、設定そのものは変えない。
    name = "Universal Audio Volt\n<USB>" + " interface" * 15
    devices = (replace(inventory.devices[0], name=name), *inventory.devices[1:])
    page.set_inventory(replace(inventory, devices=devices))
    _choose(page.host, 0)
    for endpoint, channel in ((page.input, 1), (page.output, 3)):
        _choose(endpoint.device, 0)
        _choose(endpoint.channel, channel)
    qapp.processEvents()
    full = page.route_summary()
    assert full.count("Universal Audio Volt <USB>") == 1 and full.count("[ID 0]") == 1
    assert name == page.request_settings()["inventory"]["devices"][0]["name"]
    assert window.width() == width and not header.wordWrap()
    assert header.accessibleDescription() == full and "&lt;USB&gt;" in header.toolTip()
    assert header.text() != full and "ASIO" in header.text()
    assert "入力 ch 1" in header.text() and "出力 ch 3" in header.text()
    assert header.text().endswith("48000 Hz")
    assert header.fontMetrics().horizontalAdvance(header.text()) <= header.contentsRect().width()

    # 同じ設定のまま表示幅を広げると、機器名とIDも復帰する。
    window.resize(width + header.fontMetrics().horizontalAdvance(full), window.height())
    qapp.processEvents()
    assert header.text() == full and len(header.text().splitlines()) == 1
    window.resize(width, window.height())
    qapp.processEvents()
    assert header.text() == page.route_summary(compact=True)
    page.reset_button.click()
    assert header.text() == header.accessibleDescription() == "入出力未選択"
    window.close()
    window.deleteLater()


def test_invalid_settings_and_individual_driver_error(page, inventory, backend):
    _wasapi(page, inventory)
    page.clock_confirmed.setChecked(True)
    page.rate.setEditText("nan")
    assert page.sample_rate() is None
    with pytest.raises(ValueError, match="サンプルレート"):
        page.request_settings()
    page.rate.setEditText("48000")
    page.input.stream_channels.setValue(1)
    with pytest.raises(audio.AudioConfigurationError, match="入力チャンネル数.*2以上"):
        page.request_settings()
    page.input.stream_channels.setValue(0)
    _choose(page.output.channel, 2)
    page.output.stream_channels.setValue(1)
    with pytest.raises(audio.AudioConfigurationError, match="出力チャンネル数.*2以上"):
        page.request_settings()
    page.output.stream_channels.setValue(0)
    page.blocksize.setText("a")
    with pytest.raises(ValueError, match="要求ブロック長.*整数"):
        page.request_settings()
    page.blocksize.setText("0")
    page.latency.setCurrentText("a")
    with pytest.raises(ValueError, match="希望レイテンシ.*秒数"):
        page.request_settings()
    page.latency.setCurrentText("high")
    backend.input_failure = True
    selection = audio.AudioSelection(**page.request_settings()["selection"])
    result = audio.check_audio_configuration(inventory, selection, probe_duplex=True)
    page.set_check_result(result.to_dict())
    assert "入力の設定：失敗" in page.check_status.text()
    assert "unsupported input sample rate" in page.check_status.text()
    assert "入出力の同時接続：未実施" in page.check_status.text()
    page.check_failed("ドライバの初期化エラー")
    assert "ドライバの初期化エラー" in page.check_status.text()
    assert "出力の設定：成功" not in page.check_status.text()
