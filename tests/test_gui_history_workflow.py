"""保存した模擬測定を、一覧・2件比較・単独表示まで通して検査する。"""

import shutil

import pytest
from PySide6.QtWidgets import QFileDialog

from pyrir.gui.window import MainWindow
from tests.test_gui_workflow import QueuedJob
from tests.test_measurement import _capture_delayed, _run
from tests.test_measurement import apparatus as apparatus
from tests.test_measurement import saved_calibration as saved_calibration


@pytest.fixture
def sessions(tmp_path, apparatus, saved_calibration, monkeypatch):
    _, selected, setup = saved_calibration
    for name, delay in (("測定01", 8), ("測定02", 6)):
        _capture_delayed(monkeypatch, delay)
        result = _run(
            tmp_path / name,
            apparatus,
            setup=setup.to_dict(),
            calibration_selection=selected,
            wav=False,
        )
        assert result.status == "completed"
    return tmp_path


@pytest.fixture
def window(qapp, sessions, monkeypatch):
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *_: str(sessions))
    win = MainWindow(QueuedJob())
    win.show()
    yield win
    win.close()


def _select(history, name):
    for row in range(history.table.rowCount()):
        if history.table.item(row, 0).text() == name:
            history.table.setCurrentCell(row, 0)
            return
    pytest.fail(f"{name} が履歴にありません。")


def _request_pair(window):
    history = window.history
    window.results.history_button.click()
    history.choose_button.click()
    assert window.runner.requests[-1][0] == "history"
    assert not history.choose_button.isEnabled()
    window.runner.complete()
    assert history.table.rowCount() == 3
    _select(history, "測定01")
    history.pin_button.click()
    _select(history, "測定02")
    history.compare_button.click()
    assert window.runner.requests[-1][0] == "compare"
    assert not history.isVisible() and not window.results.history_button.isEnabled()


def test_open_both_then_compute_and_switch_back_to_a_single_result(window, sessions):
    before = {p: p.read_bytes() for p in sessions.rglob("*") if p.is_file()}
    jobs, page, history = window.runner, window.results, window.history
    progress = []
    jobs.progress.connect(progress.append)
    assert not jobs.requests and page.tabs.indexOf(page.conditions) < 0
    _request_pair(window)
    reports = jobs.complete()
    assert [event["phase"] for event in progress] == ["compare_A", "compare_B"]
    assert page.reference_report == reports["A"]
    assert page.tabs.indexOf(page.conditions) >= 0
    assert page.plot_choice.findData("phase") < 0
    page.tabs.setCurrentWidget(page.conditions)
    assert page.conditions.isVisible() and page.conditions.table.rowCount() > 0
    page.spectrum_button.click()
    assert [kind for kind, _ in jobs.requests] == ["history", "compare", "compare_spectrum"]
    spectra = jobs.complete()
    assert page.tabs.currentIndex() == 0 and page.spectrum_button.isHidden()
    page.plot_choice.setCurrentIndex(page.plot_choice.findData("phase"))
    page.phase.toggle.click()
    assert len(page.figure.axes[0].lines) == 2
    for key in ("A", "B"):
        page.table_source.setCurrentIndex(page.table_source.findData(key))
        assert page.points.series == spectra[key]["plots"]["phase_corrected"]

    page.history_button.click()
    history.tabs.setCurrentIndex(0)
    assert history.table.rowCount() == 2
    _select(history, "測定02")
    assert history.compare_button.isEnabled() and history.open_button.text() == "1件だけ開く"
    history.open_button.click()
    jobs.complete()
    assert page.reference_report is None and page.tabs.indexOf(page.conditions) < 0
    assert page.plot_choice.findData("phase") < 0
    assert {p: p.read_bytes() for p in sessions.rglob("*") if p.is_file()} == before


def test_stale_history_entry_does_not_replace_the_previous_result(window, sessions):
    page, jobs = window.results, window.runner
    window.open_session(str(sessions / "測定01"))
    jobs.complete()
    page.keep_button.click()
    previous = page.reference_report
    _request_pair(window)
    # 一覧取得の後に、同名の別セッションに置き換わった。Aだけを表示してはいけない。
    (sessions / "測定02").rename(sessions / "退避")
    (sessions / "測定01").rename(sessions / "測定02")
    (sessions / "退避").rename(sessions / "測定01")
    with pytest.raises(ValueError, match="Aを読み込めません") as error:
        jobs.complete()
    assert "履歴を更新" in str(error.value)
    jobs.failed.emit("compare", str(error.value))
    assert page.reference_report is previous and page.tabs.indexOf(page.conditions) < 0
    assert page.history_button.isEnabled()


def test_changed_spectrum_source_keeps_both_original_waveforms(window, sessions):
    jobs, page = window.runner, window.results
    _request_pair(window)
    jobs.complete()
    page.spectrum_button.click()
    # FFTの直前にBだけが入れ替わった。次の操作でも両方を計算対象とする。
    (sessions / "測定02").rename(sessions / "退避")
    shutil.copytree(sessions / "測定01", sessions / "測定02")
    jobs.complete()
    assert "表示中のBと周波数応答の取得元が異なります" in window.notice.text()
    assert page.plot_choice.findData("phase") < 0
    assert len(page.figure.axes[0].lines) == 2
    page.spectrum_button.click()
    assert set(jobs.requests[-1][1]) == {"A", "B"}
    jobs.failed.emit("compare_spectrum", "検査失敗")


def test_manual_pair_reuses_a_then_clears_conditions(window, sessions):
    jobs, page = window.runner, window.results
    window.open_session(str(sessions / "測定01"))
    jobs.complete()
    page.spectrum_button.click()
    jobs.complete()
    page.keep_button.click()
    window.open_session(str(sessions / "測定02"))
    jobs.complete()
    page.spectrum_button.click()
    assert jobs.requests[-1] == ("compare_spectrum", {"B": str(sessions / "測定02")})
    jobs.complete()
    assert len(page.figure.axes[0].lines) == 2
    page.tabs.setCurrentWidget(page.conditions)
    page.clear_button.click()
    assert page.tabs.currentIndex() == 0 and page.tabs.indexOf(page.conditions) < 0
    assert page.reference_report is None and len(page.figure.axes[0].lines) == 1
