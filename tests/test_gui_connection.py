"""合成したPortAudioの機器一覧から接続GUIの操作を検証する。"""

from dataclasses import replace

import pytest

from pyrir import audio_devices as audio
from pyrir.gui.connection import ConnectionPage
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
    page.input.channel.setValue(2)
    page.output.channel.setValue(1)
    _choose(page.mode, "shared")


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
    with pytest.raises(ValueError, match="チャンネル"):
        page.request_settings()
    assert page.input.device.findData(3) == page.output.device.findData(2) == -1
    page.input.channel.setValue(1)
    page.output.channel.setValue(2)
    with pytest.raises(ValueError, match="共有または排他"):
        page.request_settings()
    _choose(page.mode, "exclusive")
    page.check.click()
    page.probe.click()
    assert checks == [False]
    assert page.request_settings(require_clock=False)["selection"]["clock_evidence"] is None
    with pytest.raises(ValueError, match="共通クロック"):
        page.request_settings()
    page.clock.setText("同じ機器")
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
        "clock_evidence": "同じ機器",
    }
    assert request["acquisition"]["blocksize"] == 960
    assert request["acquisition"]["latency"] == 0.02
    assert "排他" in page.route_summary()
    assert "Synthetic interface output [ID 3] ch 2" in page.route_summary()


def test_refresh_reconnect_and_reported_values(page, inventory):
    _wasapi(page, inventory)
    page.clock.setText("1台の機器")
    selection = audio.AudioSelection(**page.request_settings()["selection"])
    report = audio.check_audio_configuration(inventory, selection, probe_duplex=True)
    page.set_check_result(report.to_dict())
    assert "全二重の開閉：成功" in page.check_status.text()
    assert "API報告の入力レイテンシ：20 ms" in page.check_status.text()
    changes = []
    page.changed.connect(lambda: changes.append("changed"))
    new_time = replace(inventory, collected_at="2026-01-01T00:00:00Z")
    page.set_inventory(new_time)
    assert changes == []
    assert page.request_settings()["inventory"]["collected_at"] == new_time.collected_at
    assert "全二重の開閉：成功" in page.check_status.text()
    page.set_busy(True)
    assert not page.refresh.isEnabled() and not page.reselect.isEnabled()
    page.set_busy(False)
    page.reselect.click()
    assert changes == ["changed"]
    assert page.host.currentIndex() == -1 and not page.clock.text()
    with pytest.raises(ValueError, match="ホストAPI"):
        page.request_settings()
    assert "未確認" in page.check_status.text()


def test_catalog_change_and_failure_cannot_keep_old_routes(page, inventory):
    _wasapi(page, inventory)
    page.clock.setText("同じ機器")
    devices = (replace(inventory.devices[0], name="Changed"), *inventory.devices[1:])
    new_inventory = replace(inventory, devices=devices)
    changes = []
    page.changed.connect(lambda: changes.append("changed"))
    page.set_inventory(new_inventory)
    assert changes == ["changed"]
    assert "一覧が変わりました" in page.inventory_status.text()
    assert not page.clock.text() and not page.check.isEnabled()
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
    page.input.channel.setValue(5)
    page.output.channel.setValue(2)
    page.clock.setText("同じ機器")
    with pytest.raises(audio.AudioConfigurationError, match="same device entry"):
        page.request_settings()
    _choose(page.output.device, 0)
    assert not page.clock.text()
    assert page.output.channel.value() == 0
    page.output.channel.setValue(2)
    assert page.input.stream_channels.maximum() == page.output.stream_channels.maximum() == 1
    assert page.request_settings(require_clock=False)["selection"]["output_channel"] == 2


def test_invalid_settings_and_individual_driver_error(page, inventory, backend):
    _wasapi(page, inventory)
    page.clock.setText("同じ機器")
    page.rate.setText("nan")
    assert page.sample_rate() is None
    with pytest.raises(ValueError, match="サンプルレート"):
        page.request_settings()
    page.rate.setText("48000")
    page.input.stream_channels.setValue(1)
    with pytest.raises(audio.AudioConfigurationError, match="stream channels"):
        page.request_settings()
    page.input.stream_channels.setValue(0)
    backend.input_failure = True
    selection = audio.AudioSelection(**page.request_settings()["selection"])
    result = audio.check_audio_configuration(inventory, selection, probe_duplex=True)
    page.set_check_result(result.to_dict())
    assert "入力形式：失敗" in page.check_status.text()
    assert "unsupported input sample rate" in page.check_status.text()
    assert "未実施" in page.check_status.text()
    page.check_failed("ドライバの初期化エラー")
    assert "ドライバの初期化エラー" in page.check_status.text()
    assert "出力形式：成功" not in page.check_status.text()
