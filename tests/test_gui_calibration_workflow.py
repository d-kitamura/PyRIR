"""準備からI/O遅延の測定・RIRへの適用までを、実機を鳴らさず確認する。"""

from time import monotonic, sleep

import numpy as np
import pytest
from PySide6.QtWidgets import QApplication

from pyrir.gui.window import MainWindow
from tests.test_gui_workflow import QueuedJob, wait_for_display
from tests.test_loopback import _install_capture
from tests.test_loopback_bounded import _captures
from tests.test_measurement import _capture_delayed
from tests.test_measurement import apparatus as apparatus


@pytest.fixture
def calibration_window(qapp):
    job = QueuedJob()
    window = MainWindow(job)
    window.resize(1080, 720)
    window.show()
    window.navigation.button(1).click()
    window.measurement.tabs.setCurrentIndex(2)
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
    con.rate.setEditText(str(config.sample_rate_hz))
    for name, field in window.measurement.sweep.items():
        field.setText(str(getattr(config, name)))


def _assert_unselected(phase):
    assert not phase.toggle.isEnabled() and not phase.toggle.isChecked()
    assert "I/O遅延が「未選択」" in phase.note.text()
    assert "補正に使うI/O遅延" in phase.note.text()
    assert "測り直して" not in phase.note.text()


def _wait_for_reference(phase, path):
    deadline = monotonic() + 10
    while phase.delays.pending is not None:
        assert monotonic() < deadline, phase.feedback.text()
        sleep(0.01)
        QApplication.processEvents()
    assert phase.toggle.isEnabled() and phase.source.currentData() == path, phase.feedback.text()


def _select_reference(phase, path):
    source = phase.source
    assert source.isEnabled() and source.currentIndex() == 0
    assert source.itemText(0) == "測定時の設定"
    index = source.findData(path)
    assert 0 < index < source.count() - 1
    source.setCurrentIndex(index)
    source.activated.emit(index)
    _wait_for_reference(phase, path)
    assert phase.toggle.isChecked()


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
    assert "I/O遅延測定の保存先" in feedback.message.text()
    page.calibration_parent.setText(str(tmp_path))
    assert page.directory.text() == str(tmp_path)
    page.name.clear()
    assert "セッション名" in feedback.message.text()
    page.calibration_name.setText("loopback")
    assert page.name.text() == "loopback"
    page.repetitions.setText("0")
    page.calibrate.click()
    assert "I/O遅延測定の試行数" in feedback.message.text()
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
    assert "中断" in page.calibration_status.text() and not page.ref_id.text()


def test_blank_notes_allow_delay_measurement_then_automatic_rir_selection(
    qapp, calibration_window, apparatus, monkeypatch, tmp_path
):
    window, job = calibration_window
    page = window.measurement
    _connect(window, apparatus)
    assert not page.record_toggle.isChecked()
    assert all(not field.text() for field in page.setup_fields.values())
    page.directory.setText(str(tmp_path))
    page.name.setText("calibration")
    assert page.calibration_parent.text() == str(tmp_path)
    assert page.calibration_name.text() == "calibration"
    assert not page.ref_bundle.text()
    page.calibrate.click()
    job.failed.emit("calibrate", "FileExistsError: destination already exists")
    feedback = page.calibration_feedback
    assert "失敗" in feedback.state.text() and "セッション名" in feedback.message.text()
    assert page.calibration_name.text() == page.name.text() != "calibration"

    # RIRのスイープ回数が空欄でも、I/O遅延測定は固有の試行数で実施する。
    page.sweep_repetitions.clear()
    captures = _install_capture(monkeypatch)
    page.calibrate.click()
    report = job.complete()
    assert report["status"] == "completed" and len(captures) == 5
    assert page.ref_bundle.text() == report["calibration_bundle_path"]
    assert page.ref_id.text() == report["calibration_record_id"]
    assert page.use_reference.isChecked()
    assert "安定" not in feedback.message.text() and "サンプル" not in feedback.message.text()
    assert job.requests[-1][0] == "open"
    saved = job.complete()
    qapp.processEvents()
    assert window.pages.currentWidget() is page and page.tabs.currentIndex() == 2
    assert page.calibration_status.text() == "安定"
    assert page.calibration_median.text() == f"{report['calibration']['delay_s'] * 1000:.6f} ms"
    assert page.calibration_spread.text() == "0 サンプル"
    assert page.trials_toggle.isVisible() and not page.trial_summary.isVisible()
    page.trials_toggle.click()
    assert page.trial_summary.isVisible()
    assert len(page.trial_summary.text().splitlines()) == 5
    assert page.trial_summary.text().count("中央値の対象") == 5
    assert page.trial_summary.text().count(page.calibration_median.text()) == 5
    page.trials_toggle.click()
    for field in (page.calibration_status, page.calibration_spread):
        assert not field.visibleRegion().isEmpty()
    assert window.history.table.rowCount() == 1
    setup = saved["document"]["setup"]
    assert setup["connection_id"].startswith("未記録・自動識別 ")
    assert all(not field.text() for field in page.setup_fields.values())

    # 結果の自動読込後も、手順4に触れずにRIRへ引き継げる。
    assert page.use_reference.isChecked() and "参照する" in page.reference_state.text()
    acoustic = _capture_delayed(monkeypatch, 8)
    page.tabs.setCurrentIndex(0)
    page.sweep_repetitions.setText("1")
    page.measure.click()
    assert job.requests[-1][1]["setup"] == setup
    measured = job.complete()
    assert measured["delay_analysis"]["status"] == "applied"
    assert measured["calibration_selection"]["record_id"] == report["calibration_record_id"]
    job.complete()
    wait_for_display(window)
    assert window.pages.currentIndex() == 2 and len(acoustic) == 1

    results = window.results
    results.plot_choice.setCurrentIndex(results.plot_choice.findData("phase"))
    assert results.phase.toggle.isEnabled() and not results.phase.toggle.isChecked()
    results.phase.toggle.click()
    assert results.phase.state.text() == "暫定補正"

    # 反映を外したRIRは未選択として保存し、表示用の遅延も自動では選ばない。
    window.navigation.button(1).click()
    page.tabs.setCurrentIndex(2)
    page.use_reference.click()
    page.tabs.setCurrentIndex(0)
    assert not page.use_reference.isChecked() and "参照しない" in page.reference_state.text()
    page.measure.click()
    assert job.requests[-1][1]["reference"] is None
    job.complete()
    unselected = job.complete()["document"]
    assert unselected["calibration_selection"] is None and not unselected["delay_analysis"]
    wait_for_display(window)
    results.plot_choice.setCurrentIndex(results.plot_choice.findData("phase"))
    _assert_unselected(results.phase)
    assert len(acoustic) == 2

    # 選択が変わった後に同じ結果を読み直しても、古い自動IDを使い回さない。
    window.navigation.button(1).click()
    page.invalidate_connection()
    page.review_calibration(report)
    assert not page.use_reference.isChecked()
    page.use_reference.setChecked(True)
    page.tabs.setCurrentIndex(0)
    page.measure.click()
    with pytest.raises(ValueError, match="connection_id"):
        job.complete()
    assert len(acoustic) == 2


def test_phase_reference_for_saved_rir_is_independent_of_next_measurement(
    calibration_window, apparatus, monkeypatch, tmp_path
):
    window, job = calibration_window
    page, results = window.measurement, window.results
    _connect(window, apparatus)
    page.directory.setText(str(tmp_path))
    page.sweep_repetitions.setText("1")
    _install_capture(monkeypatch)
    page.calibrate.click()
    delay = job.complete()
    job.complete()
    assert page.use_reference.isChecked() and "次のRIR測定" in page.use_reference.text()

    # 選択中の結果を確認するだけでは、自動で入ったチェックは外れない。
    window.navigation.button(2).click()
    window.results.calibration_button.click()
    assert page.use_reference.isChecked()

    # 手順4の一覧では、読み込みに成功してから選択が切り替わる。
    # 同じ結果の再確認は、次回のRIR測定用に選んだ設定を保つ。
    index = page.delay_history.findData(delay["path"])
    assert index >= 0 and page.delay_history.currentIndex() == index
    page.delay_history.activated.emit(index)
    assert job.requests[-1] == ("open", {"path": delay["path"]})
    job.complete()
    assert page.use_reference.isChecked() and page.delay_history.currentIndex() == index
    assert page.ref_id.text() == delay["calibration_record_id"]
    assert window.pages.currentWidget() is page and page.tabs.currentIndex() == 2

    # 先に参照を外して録音し、あとで履歴のI/O遅延を選び直す。
    page.use_reference.click()
    page.tabs.setCurrentIndex(0)
    _capture_delayed(monkeypatch, 8)
    page.measure.click()
    previous = job.complete()
    job.complete()
    wait_for_display(window)
    window.open_session(delay["path"])
    job.complete()
    results.calibration_button.click()
    assert not page.use_reference.isChecked()
    assert page.reference_clock.text() and "次のRIR測定" in page.use_reference.text()
    page.use_reference.click()
    assert "次のRIR測定" in page.reference_state.text()

    # 手順4をオンにしても保存済みRIRは未選択のまま。表示用に一覧から選ぶ。
    window.navigation.button(2).click()
    window.open_session(previous["path"])
    assert job.complete()["document"]["calibration_selection"] is None
    wait_for_display(window)
    results.plot_choice.setCurrentIndex(results.plot_choice.findData("phase"))
    _assert_unselected(results.phase)
    _select_reference(results.phase, delay["path"])
    assert page.use_reference.isChecked()

    window.navigation.button(1).click()
    page.tabs.setCurrentIndex(0)
    page.measure.click()
    new = job.complete()
    assert new["calibration_selection"]["record_id"] == delay["calibration_record_id"]
    assert new["delay_analysis"]["status"] == "applied"
    job.complete()
    wait_for_display(window)
    results.plot_choice.setCurrentIndex(results.plot_choice.findData("phase"))
    assert results.phase.source.currentIndex() == 0
    assert results.phase.toggle.isEnabled() and not results.phase.toggle.isChecked()
    results.phase.toggle.click()
    assert results.phase.state.text() == "暫定補正"

    # 同じアプリで先のRIRに戻ると、表示用の選択はそのRIRに限って復元される。
    window.open_session(previous["path"])
    assert job.complete()["document"]["calibration_selection"] is None
    wait_for_display(window)
    results.plot_choice.setCurrentIndex(results.plot_choice.findData("phase"))
    _wait_for_reference(results.phase, delay["path"])
    source = results.phase.source
    source.setCurrentIndex(0)
    source.activated.emit(0)
    _assert_unselected(results.phase)
    assert page.use_reference.isChecked()


def test_later_delay_corrects_earlier_rir_without_writing_either_session(
    calibration_window, apparatus, monkeypatch, tmp_path
):
    window, job = calibration_window
    page, results = window.measurement, window.results
    _connect(window, apparatus)
    page.directory.setText(str(tmp_path))
    page.sweep_repetitions.setText("1")
    page.tabs.setCurrentIndex(0)
    acoustic = _capture_delayed(monkeypatch, 8)
    page.measure.click()
    rir = job.complete()
    job.complete()
    wait_for_display(window)
    assert rir["calibration_selection"] is None

    # RIRの保存後に別のスイープ時間でI/O遅延を測り、次のRIRには反映しない設定にする。
    window.navigation.button(1).click()
    page.tabs.setCurrentIndex(2)
    page.sweep["sweep_duration_s"].setText("0.5")
    _captures(monkeypatch, (2,) * 5)
    page.calibrate.click()
    delay = job.complete()
    assert delay["status"] == "completed", delay["reasons"]
    loopback = job.complete()["document"]
    assert loopback["settings"]["measurement"]["sweep_duration_s"] == 0.5
    assert page.use_reference.isChecked()
    assert delay["calibration"]["delay_s"] == pytest.approx(2 / 1024)
    page.use_reference.click()

    def snapshot():
        return {file: file.read_bytes() for file in tmp_path.rglob("*") if file.is_file()}

    saved = snapshot()
    page.saved_phase.click()
    assert window.pages.currentWidget() is results and window.history.isVisible()
    window.history.refresh_button.click()
    entries = job.complete()["entries"]
    row = next(i for i, entry in enumerate(entries) if entry["path"] == rir["path"])
    window.history.table.cellClicked.emit(row, 1)
    wait_for_display(window)
    assert results.plot_choice.currentData() == "phase"
    _assert_unselected(results.phase)
    # 履歴の読込失敗で閲覧中のRIRが消えたり、測定用の設定が変わったりしない。
    current = window.display.current
    window.navigation.button(1).click()
    page.delay_history.activated.emit(page.delay_history.findData(delay["path"]))
    job.failed.emit("open", "読み込み失敗")
    assert not page.use_reference.isChecked()
    assert window.display.current is current
    page.saved_phase.click()
    assert results.plot_choice.currentData() == "phase" and results.phase.isVisible()
    _select_reference(results.phase, delay["path"])
    series = results._plotted["A"]["_zoom"]
    expected = series["phase"] + 2 * np.pi * series["frequency"] * delay["calibration"]["delay_s"]
    np.testing.assert_allclose(
        np.exp(1j * series["phase_corrected"]), np.exp(1j * expected), rtol=0, atol=1e-12
    )
    assert len(acoustic) == 1 and not page.use_reference.isChecked()
    assert window.display.current["document"]["calibration_selection"] is None
    assert snapshot() == saved
