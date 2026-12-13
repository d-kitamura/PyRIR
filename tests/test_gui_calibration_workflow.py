"""校正タブで分かる準備、出力の段階と中断を、実機を鳴らさず確認する。"""

import pytest

from pyrir.gui.window import MainWindow
from tests.test_gui_measurement import declare_setup
from tests.test_gui_workflow import QueuedJob
from tests.test_loopback import _install_capture
from tests.test_measurement import apparatus as apparatus


@pytest.fixture
def calibration_window(qapp):
    job = QueuedJob()
    window = MainWindow(job)
    window.resize(1080, 720)
    window.show()
    window.navigation.button(1).click()
    window.measurement.tabs.setCurrentIndex(1)
    qapp.processEvents()
    yield window, job
    if window._active:
        job.failed.emit(window._active, "試験を終了します。")
    window.close()


def _connect(window, apparatus):
    signal, inventory, _ = apparatus
    con = window.connection
    con.set_inventory(inventory)
    con.host.setCurrentIndex(0)
    for endpoint in (con.input, con.output):
        endpoint.device.setCurrentIndex(0)
        endpoint.channel.setCurrentIndex(endpoint.channel.findData(1))
    config = signal.measurement_config
    con.rate.setText(str(config.sample_rate_hz))
    for name, field in window.measurement.sweep.items():
        field.setText(str(getattr(config, name)))


def test_calibration_reports_missing_steps_before_output(
    qapp, calibration_window, apparatus, tmp_path
):
    window, job = calibration_window
    page = window.measurement
    feedback = page.calibration_feedback
    page.calibrate.click()
    qapp.processEvents()
    assert "開始できません" in feedback.state.text()
    assert "信号は出ていません" in feedback.message.text()
    assert "デバイス" in window.notice.text()
    assert not feedback.visibleRegion().isEmpty()
    _connect(window, apparatus)
    page.calibrate.click()
    assert "校正の保存先" in feedback.message.text()
    page.calibration_parent.setText(str(tmp_path))
    assert page.directory.text() == str(tmp_path)
    page.name.clear()
    assert "校正のセッション名" in feedback.message.text()
    page.calibration_name.setText("loopback")
    assert page.name.text() == "loopback"
    page.calibrate.click()
    assert "ドライバ名" in feedback.message.text()
    assert not job.requests

    declare_setup(page)
    page.repetitions.setText("0")
    page.calibrate.click()
    assert "校正の試行数" in feedback.message.text()
    assert not job.requests
    page.repetitions.setText("3")
    assert "3回" in feedback.message.text()
    page.calibrate.click()
    kind, payload = job.requests[-1]
    assert kind == "calibrate" and payload["destination"] == str(tmp_path / "loopback")
    assert payload["repetitions"] == 3 and payload["reference"] is None
    assert "準備中" in feedback.message.text()
    assert window.stop.isEnabled() and page.actions.isHidden()

    trial = {"trial": 1, "planned_trials": 3}
    job.progress.emit({"phase": "acquire", **trial})
    assert "準備中" in feedback.message.text() and "送っています" not in window.notice.text()
    for stage, expected in (
        ("pre", "無音"),
        ("sweep", "スイープ信号を送っています"),
        ("post", "送信済み"),
        ("done", "送信を終えました"),
    ):
        job.progress.emit({"phase": "calibration_output", "stage": stage, **trial})
        assert "1 / 3" in feedback.message.text()
        assert expected in feedback.message.text() and expected in window.notice.text()
    job.progress.emit({"phase": "analyze", **trial})
    assert "計算" in feedback.message.text()
    window.stop.click()
    job.progress.emit({"phase": "acquire", "trial": 2, "planned_trials": 3})
    assert "停止中" in feedback.message.text() and job.control.cancel_requested
    job.succeeded.emit("calibrate", {"status": "cancelled", "path": payload["destination"]})
    assert "中断" in feedback.message.text() and not page.ref_id.text()


def test_new_calibration_needs_no_previous_result(
    calibration_window, apparatus, monkeypatch, tmp_path
):
    window, job = calibration_window
    page = window.measurement
    _connect(window, apparatus)
    declare_setup(page)
    page.directory.setText(str(tmp_path))
    page.name.setText("calibration")
    assert page.calibration_parent.text() == str(tmp_path)
    assert page.calibration_name.text() == "calibration"
    assert not page.ref_bundle.text()
    page.calibrate.click()
    job.failed.emit("calibrate", "FileExistsError: destination already exists")
    feedback = page.calibration_feedback
    assert "失敗" in feedback.state.text() and "校正のセッション名" in feedback.message.text()
    assert page.calibration_name.text() == page.name.text() != "calibration"

    # 別タブの本測定の回数と無関係に、固有の試行数で校正して候補を記入する。
    page.sweep_repetitions.clear()
    captures = _install_capture(monkeypatch)
    page.calibrate.click()
    report = job.complete()
    assert report["status"] == "completed" and len(captures) == 5
    assert page.ref_bundle.text() == report["calibration_bundle_path"]
    assert page.ref_id.text() == report["calibration_record_id"]
    assert not page.use_reference.isChecked()
    assert "5回" in feedback.message.text()
    assert job.requests[-1][0] == "open"
    job.complete()
    assert window.pages.currentIndex() == 2
