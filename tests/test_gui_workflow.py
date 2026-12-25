"""実際の画面の入力から正本を作成して開く。音声デバイスのみ測定用の模擬系を使用する。"""

import json
import os
import subprocess
import sys

from PySide6.QtCore import QEventLoop, QObject, QTimer, Signal
from PySide6.QtWidgets import QMessageBox

from pyrir.acquisition import AcquisitionControl
from pyrir.gui import worker
from pyrir.gui.window import MainWindow
from tests.test_measurement import _capture_delayed, _install_capture
from tests.test_measurement import apparatus as apparatus
from tests.test_measurement import saved_calibration as saved_calibration


class QueuedJob(QObject):
    """子プロセスへ渡るのと同じJSONを保存し、試験が選ぶ時点で完了を通知する。"""

    progress = Signal(dict)
    succeeded = Signal(str, dict)
    failed = Signal(str, str)

    def __init__(self):
        super().__init__()
        self.requests = []
        self.control = AcquisitionControl()

    def start(self, kind, payload):
        self.requests.append((kind, json.loads(json.dumps(payload, allow_nan=False))))
        self.control = AcquisitionControl()

    def complete(self):
        kind, payload = self.requests[-1]
        report = worker.run_job(kind, payload, self.control, self.progress.emit)
        self.succeeded.emit(kind, report)
        return report

    def cancel(self):
        self.control.cancel()


def wait_for_display(window):
    """GUIに完了通知を配送しつつ、選択中の波形と周波数応答がそろうまで待つ。"""
    if window.display.pending:
        loop = QEventLoop()
        timer = QTimer()
        timer.setSingleShot(True)
        timer.timeout.connect(loop.quit)
        window.display.finished.connect(loop.quit)
        timer.start(10_000)
        loop.exec()
        window.display.finished.disconnect(loop.quit)
    assert not window.display.pending


def test_gui_routes_level_measure_offline_result_and_spectrum(
    qapp, apparatus, monkeypatch, tmp_path
):
    excitation, inventory, _ = apparatus
    captures = _install_capture(monkeypatch)
    monkeypatch.setattr(worker, "discover_audio_devices", lambda **kwargs: inventory)
    jobs = QueuedJob()
    window = MainWindow(jobs)
    window.show()
    assert window.pages.currentIndex() == 0 and jobs.requests == []
    page = window.measurement
    window.navigation.button(1).click()
    page.measure.click()
    assert not jobs.requests and "デバイス" in window.notice.text()

    con = window.connection
    con.refresh.click()
    jobs.complete()
    con.host.setCurrentIndex(0)
    for endpoint in (con.input, con.output):
        endpoint.device.setCurrentIndex(0)
        endpoint.channel.setCurrentIndex(endpoint.channel.findData(1))
    config = excitation.measurement_config
    con.rate.setEditText(str(config.sample_rate_hz))
    assert not con.clock_confirmed.isVisibleTo(con) and con.probe.isEnabled()
    for name, field in page.sweep.items():
        field.setText(str(getattr(config, name)))
    page.directory.setText(str(tmp_path))
    page.name.setText("level")
    page.level.click()
    assert jobs.requests[-1][0] == "level_check" and window.stop.isEnabled()
    assert not con.refresh.isEnabled()
    jobs.complete()
    assert jobs.requests[-1][0] == "open"
    jobs.complete()
    wait_for_display(window)
    assert "dBFS" in page.level_report.text() and window.pages.currentIndex() == 1
    assert not window.stop.isEnabled() and con.refresh.isEnabled()
    assert page.name.text() != "level"

    page.name.setText("measurement")
    # この模擬録音は測定信号1回分を返す。反復は複数回対応の模擬機器で別途検査する。
    page.sweep_repetitions.setText("1")
    page.measure.click()
    measured = jobs.complete()
    assert measured["status"] == "completed" and measured["response_computed"]
    assert window.pages.currentIndex() == 2
    opened = jobs.complete()
    assert opened["plots"]["ir"]["x"][0] < 0
    assert opened["plots"]["raw"]["count"] == excitation.samples.size
    wait_for_display(window)
    assert window.history.table.rowCount() == 2
    assert window.display.current["document"]["session_id"] == measured["session_id"]
    assert {"magnitude", "phase"} <= set(window.display.current["plots"])
    assert [kind for kind, _ in jobs.requests] == [
        "inventory",
        "level_check",
        "open",
        "measure",
        "open",
    ]
    assert len(captures) == 2
    window_plots = window.display.current["plots"]
    window.close()

    offline_jobs = QueuedJob()
    offline = MainWindow(offline_jobs)
    offline.navigation.button(2).click()
    offline.open_session(opened["path"])
    assert offline_jobs.complete()["document"]["session_id"] == measured["session_id"]
    wait_for_display(offline)
    assert offline.display.current["plots"] == window_plots
    assert [kind for kind, _ in offline_jobs.requests] == ["open"]
    offline.close()


def test_stop_on_other_page_and_wait_for_save_before_closing(qapp, monkeypatch):
    jobs = QueuedJob()
    window = MainWindow(jobs)
    window.show()
    window._start("measure", {})
    window.navigation.button(2).click()
    jobs.progress.emit({"phase": "acquire", "trial": 1, "planned_trials": 5})
    assert "1 / 5" in window.notice.text()
    window.stop.click()
    assert jobs.control.cancel_requested and not window.stop.isEnabled()
    jobs.progress.emit({"phase": "quality_diagnostics"})
    assert "停止中" in window.notice.text()
    monkeypatch.setattr(QMessageBox, "question", lambda *a: QMessageBox.StandardButton.Yes)
    window.close()
    assert window.isVisible()
    jobs.succeeded.emit("measure", {"status": "cancelled"})
    qapp.processEvents()
    assert not window.isVisible() and len(jobs.requests) == 1


def test_open_and_apply_calibration_with_old_clock_statement(
    qapp, monkeypatch, tmp_path, apparatus, saved_calibration
):
    source, inventory, previous = apparatus
    calibration, _, setup = saved_calibration
    captures = _capture_delayed(monkeypatch, 8)
    jobs = QueuedJob()
    window = MainWindow(jobs)
    con = window.connection
    page = window.measurement
    con.set_inventory(inventory)
    con.host.setCurrentIndex(0)
    for route in (con.input, con.output):
        route.device.setCurrentIndex(0)
        route.channel.setCurrentIndex(0)
    con.rate.setEditText(str(source.measurement_config.sample_rate_hz))
    assert not con.clock_confirmed.isVisibleTo(con) and con.probe.isEnabled()
    current = con.request_settings()["selection"]
    assert current["clock_evidence"] != previous.clock_evidence
    for name, field in page.sweep.items():
        field.setText(str(getattr(source.measurement_config, name)))
    for key, value in setup.to_dict().items():
        page.setup_fields[key].setText(value)
    page.directory.setText(str(tmp_path))
    window.open_session(str(calibration.path))
    jobs.complete()
    window.results.calibration_button.click()
    assert page.tabs.tabText(page.tabs.currentIndex()) == "I/O遅延の測定"
    assert page.actions.isHidden()
    assert (
        page.reference_clock.text() == previous.clock_evidence and page.reference_clock.isReadOnly()
    )
    assert not page.use_reference.isChecked()
    page.use_reference.setChecked(True)
    page.search_start.setText("-0.01")
    page.search_stop.setText("0.04")
    page.tabs.setCurrentIndex(0)
    assert not page.actions.isHidden()
    page.sweep_repetitions.setText("1")
    page.measure.click()
    assert jobs.requests[-1][1]["selection"] == {
        **current,
        "clock_evidence": previous.clock_evidence,
    }
    report = jobs.complete()
    assert report["status"] == "completed" and report["delay_analysis"]["status"] == "applied"
    opened = jobs.complete()
    wait_for_display(window)
    assert opened["document"]["settings"]["selection"]["clock_evidence"] == previous.clock_evidence
    assert len(captures) == 1 and con.request_settings()["selection"] == current
    page.use_reference.setChecked(False)
    page.measure.click()
    assert jobs.requests[-1][1]["selection"] == current
    jobs.complete()
    assert jobs.complete()["document"]["settings"]["selection"] == current
    wait_for_display(window)
    window.close()


def test_cli_help_and_missing_gui_extra_do_not_load_audio(tmp_path):
    # コアのみを入れた環境を新しいPythonで再現し、音声バックエンド非依存を検査する。
    code = """import sys
from pyrir.cli import main
assert 'PySide6' not in sys.modules and 'sounddevice' not in sys.modules
sys.modules['PySide6'] = None
assert main(['gui']) == 2
assert 'sounddevice' not in sys.modules
"""
    env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
    result = subprocess.run(
        [sys.executable, "-c", code], cwd=tmp_path, capture_output=True, encoding="utf-8", env=env
    )
    assert result.returncode == 0, result.stderr
    assert "requirements-gui.lock" in result.stderr


def test_connection_status_tracks_check_and_settings_without_starting_audio(qapp, apparatus):
    _, inventory, _ = apparatus
    jobs = QueuedJob()
    window = MainWindow(jobs)
    con = window.connection
    prep = window.measurement.preparation
    assert "デバイス情報を更新" in prep.connection.text()
    con.set_inventory(inventory)
    con.host.setCurrentIndex(0)
    for route in (con.input, con.output):
        route.device.setCurrentIndex(0)
        route.channel.setCurrentIndex(0)
    assert "選択済み" in prep.connection.text()
    assert "未実施" in prep.test.text() and not jobs.requests
    con.probe.click()
    jobs.succeeded.emit(
        "check",
        {
            "individual_input": {"status": "passed"},
            "individual_output": {"status": "passed"},
            "duplex_probe": {"status": "passed"},
        },
    )
    assert "同時に接続できました" in prep.test.text()
    con.check.click()
    jobs.failed.emit("check", "機器が応答しません")
    assert "失敗" in prep.test.text()
    con.blocksize.setText("-1")
    assert "未実施" in prep.test.text() and "ブロック長" in prep.connection.text()
    con.reset_button.click()
    assert "選択済み" not in prep.connection.text()
    assert [kind for kind, _ in jobs.requests] == ["check", "check"]
    window.close()


def test_main_window_shows_field_tip_and_opens_operation_help(qapp):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    from pyrir.gui.common import help_topic
    from pyrir.gui.guide import GuideDialog, guide_topics

    jobs = QueuedJob()
    window = MainWindow(jobs)
    window.show()
    window.activateWindow()
    try:
        refresh = window.connection.refresh
        refresh.setFocus()
        qapp.processEvents()
        assert guide_topics()["refresh"].summary[0] in window.field_tip.text()
        QTest.keyClick(refresh, Qt.Key.Key_F1)
        qapp.processEvents()
        dialog = window.findChild(GuideDialog)
        assert dialog and "デバイス情報を更新" in dialog.body.toPlainText()
        assert "JSON" not in dialog.body.toPlainText()
        QTest.keyClick(dialog, Qt.Key.Key_Escape)
        qapp.processEvents()
        window.navigation.button(1).click()
        page = window.measurement
        post = page.sweep["post_silence_s"]
        post.setFocus()
        qapp.processEvents()
        tip = guide_topics()["p07"].summary[0]
        assert tip in window.field_tip.text() and tip in post.toolTip()
        assert help_topic(page.level) == "level-check"
        assert help_topic(page.measure) == "measure"
        assert help_topic(window.history.choose_button) == "open-result"
        assert help_topic(window.history.table) == "history"
        assert not jobs.requests
    finally:
        window.close()


def test_search_can_find_settings_and_actions_by_their_screen_names(qapp):
    from PySide6.QtWidgets import QPushButton, QWidget

    from pyrir.gui.guide import guide_topics, search_topics

    window = MainWindow(QueuedJob())
    topics = guide_topics()
    try:
        for field in window.findChildren(QWidget):
            key = field.property("pyrirHelp")
            if not key or field.property("helpButton"):
                continue
            label = field.accessibleName()
            if not label and isinstance(field, QPushButton):
                label = field.text()
            if label:
                matches = search_topics(label, topics)
                assert matches and matches[0] is topics[key], label
    finally:
        window.close()


def test_connection_check_fills_only_the_confirmed_asio_name(qapp, monkeypatch):
    from pyrir import audio_devices as audio
    from tests.test_audio_devices import _Backend
    from tests.test_gui_connection import _choose

    # 画面から要求を組み立て、実際の接続テストの戻り値を測定画面まで渡す。
    backend = _Backend()
    monkeypatch.setattr(audio, "_load_sounddevice", lambda **kwargs: backend)
    jobs = QueuedJob()
    window = MainWindow(jobs)
    try:
        connection = window.connection
        connection.set_inventory(audio.discover_audio_devices())
        _choose(connection.host, 0)
        for route in (connection.input, connection.output):
            _choose(route.device, 0)
            _choose(route.channel, 1)
        driver = window.measurement.setup_fields["driver"]
        assert not driver.text()
        connection.check.click()
        assert jobs.complete()["status"] == "passed"
        assert driver.text() == "Synthetic ASIO"
        connection.check.click()
        jobs.failed.emit("check", "応答がありません")
        assert not driver.text()
        connection.probe.click()
        assert jobs.complete()["duplex_probe"]["status"] == "passed"
        assert driver.text() == "Synthetic ASIO"
        _choose(connection.output.channel, 2)
        assert not driver.text()
        driver.setText("手入力した名前")
        connection.check.click()
        jobs.complete()
        assert driver.text() == "手入力した名前"
    finally:
        window.close()
