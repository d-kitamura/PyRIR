"""監視中の画面移動、停止と解放待ち、測定への切替を実際のボタンで確かめる。"""

from types import SimpleNamespace

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest

from pyrir.gui.window import MainWindow
from tests.test_gui_workflow import QueuedJob
from tests.test_measurement import _install_capture
from tests.test_measurement import apparatus as apparatus


@pytest.fixture
def window(qapp, apparatus):
    signal, inventory, _ = apparatus
    win = MainWindow(QueuedJob())
    win.show()
    con = win.connection
    con.set_inventory(inventory)
    con.host.setCurrentIndex(0)
    for endpoint in (con.input, con.output):
        endpoint.device.setCurrentIndex(0)
        endpoint.channel.setCurrentIndex(0)
    config = signal.measurement_config
    con.rate.setEditText(str(config.sample_rate_hz))
    page = win.measurement
    for name, field in page.sweep.items():
        field.setText(str(getattr(config, name)))
    win.navigation.button(1).click()
    page.tabs.setCurrentIndex(1)
    qapp.processEvents()
    try:
        yield win
    finally:
        win.close()


def _report():
    return {
        "phase": "monitor",
        "frames": 102,
        "input": {
            "state": "finite",
            "peak_dbfs": 0,
            "rms_dbfs": -12,
            "max_peak_dbfs": 0,
            "clip_count": 3,
        },
        "output": {
            "state": "zero",
            "peak_dbfs": None,
            "rms_dbfs": None,
            "max_peak_dbfs": None,
            "clip_count": 0,
        },
    }


def test_monitor_displays_startup_until_first_data_and_preserves_timings(window, monkeypatch):
    panel = window.measurement.monitor
    jobs = window.runner
    # 時刻だけを進め、機器の確認中に数秒待っても次の段階を先取りしないことを確認。
    now = 0
    monkeypatch.setattr(panel, "_clock", SimpleNamespace(start=lambda: None, elapsed=lambda: now))
    panel.silent.click()
    assert panel.state.text() == "準備中　0秒経過" and "起動" in panel.status.text()
    assert "準備中" in window.notice.text() and "無音" in window.notice.text()
    now = 200
    jobs.progress.emit({"phase": "monitor_startup", "stage": "devices"})
    now = 5100
    panel._timer.timeout.emit()
    assert panel.state.text() == "準備中　5秒経過" and "確認" in panel.status.text()
    assert panel.input.peak.text() == "未取得" and panel.stop.isEnabled()
    for timestamp, stage in ((5200, "open"), (5220, "start"), (5250, "samples")):
        now = timestamp
        jobs.progress.emit({"phase": "monitor_startup", "stage": stage})
    assert "集計" in panel.status.text()
    now = 5350
    silent = _report()
    silent["input"] = silent["output"].copy()
    jobs.progress.emit(silent)
    assert panel.state.text() == "動作中" and "動作中" in window.notice.text()
    assert panel.input.peak.text() == "無音" and not panel.timing.isVisible()
    now = 8000
    jobs.progress.emit({"phase": "monitor_startup", "stage": "open"})
    jobs.progress.emit(_report())
    assert panel.state.text() == "動作中" and not panel._timer.isActive()
    panel.stop.click()
    jobs.succeeded.emit("monitor", _report())
    assert panel.timing.isVisible() and "5.35秒" in panel.timing.text()
    assert "機器の確認 5.00秒" in panel.timing.text() and "初回の集計 0.10秒" in panel.timing.text()
    panel.repeat.click()
    assert not panel.timing.text() and "音が出ます" in window.notice.text()
    jobs.progress.emit({"phase": "monitor_startup", "stage": "signal"})
    assert "測定信号を準備" in panel.status.text() and "音が出ます" in panel.status.text()
    jobs.failed.emit("monitor", "信号を作れません")
    assert panel.state.text() == "中断" and not panel.timing.isVisible()


def test_silent_monitor_needs_only_the_connection_and_keeps_measurements_separate(window):
    page = window.measurement
    jobs = window.runner
    panel = page.monitor
    assert not jobs.requests and panel.isVisible() and not page.actions.isVisible()
    page.source_mode.setCurrentIndex(1)
    page.name.clear()
    panel.repeat.click()
    assert "保存" in window.notice.text() and not jobs.requests
    panel.silent.click()
    assert jobs.requests == [("monitor", {**window.connection.request_settings(), "repeat": False})]
    jobs.progress.emit(_report())
    assert panel.output.peak.text() == "無音" and "3 標本" in panel.input.clipping.text()
    window.navigation.button(2).click()
    assert "無音" in window.notice.text() and window.stop.isEnabled()
    window.stop.click()
    assert jobs.control.cancel_requested and not window.stop.isEnabled()
    assert "保存" not in window.notice.text()
    jobs.progress.emit(_report())
    assert panel.input.peak.text() == "停止中"
    jobs.succeeded.emit("monitor", _report())
    assert window.pages.currentIndex() == 2 and not page.name.text()
    assert len(jobs.requests) == 1 and "録音レベル未確認" in page.preparation.level.text()
    assert "3 標本" in panel.input.clipping.text()
    window.connection.blocksize.setText("256")
    assert "未取得" in panel.input.clipping.text()


def test_repeat_waits_for_release_before_manual_measurement(window, monkeypatch, tmp_path):
    page = window.measurement
    jobs = window.runner
    panel = page.monitor
    captures = _install_capture(monkeypatch)
    page.directory.setText(str(tmp_path))
    page.name.setText("first")
    page.sweep["output_level_dbfs"].setText("-36")
    assert "-36" in page.monitor_signal.text()
    panel.repeat.click()
    kind, payload = jobs.requests[0]
    assert kind == "monitor" and payload["repeat"] is True
    assert payload["measurement"]["output_level_dbfs"] == -36
    assert "destination" not in payload and "inverse" not in payload
    assert panel.stop.isEnabled() and not window.connection.refresh.isEnabled()
    assert not page.measure.isEnabled() and not page.tabs.isTabEnabled(2)
    panel.stop.click()
    assert jobs.control.cancel_requested
    # 発音停止の要求を受け付けても、機器の解放通知を受けるまで操作を戻さない。
    for button in (panel.silent, panel.repeat, page.level, page.measure, page.calibrate):
        assert not button.isEnabled()
        button.click()
    jobs.succeeded.emit("monitor", _report())
    assert len(jobs.requests) == 1 and page.tabs.currentIndex() == 1
    assert page.name.text() == "first" and not list(tmp_path.iterdir())
    page.sweep["output_level_dbfs"].setText("-35")
    assert "未取得" in panel.input.maximum.text()
    page.tabs.setCurrentIndex(0)
    assert page.measure.isVisible()
    page.sweep_repetitions.setText("1")
    page.measure.click()
    assert jobs.requests[-1][0] == "measure" and not panel.repeat.isEnabled()
    assert jobs.complete()["status"] == "completed"
    assert jobs.complete()["document"]["status"] == "completed"
    assert len(captures) == 1 and (tmp_path / "first" / "session.json").is_file()
    assert "前回の録音" in page.preparation.level.text()


def test_escape_before_first_window_and_close_while_monitoring(window, qapp):
    panel = window.measurement.monitor
    jobs = window.runner
    window.activateWindow()
    qapp.processEvents()
    panel.repeat.click()
    QTest.keyClick(window, Qt.Key.Key_Escape)
    assert jobs.control.cancel_requested and not panel.stop.isEnabled()
    jobs.progress.emit({"phase": "monitor_startup", "stage": "devices"})
    jobs.progress.emit(_report())
    assert panel.state.text() == "終了処理中" and not panel._timer.isActive()
    jobs.failed.emit("monitor", "機器が応答しません")
    assert panel.state.text() == "中断" and not panel.timing.isVisible()
    assert "応答しません" in panel.status.text() and panel.input.peak.text() == "停止中"
    panel.silent.click()
    assert len(jobs.requests) == 2 and not jobs.control.cancel_requested
    window.close()
    assert window.isVisible() and jobs.control.cancel_requested
    jobs.succeeded.emit("monitor", _report())
    qapp.processEvents()
    assert not window.isVisible() and len(jobs.requests) == 2
