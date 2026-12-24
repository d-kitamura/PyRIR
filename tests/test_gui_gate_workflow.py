"""波形上の操作から非同期の振幅・位相、数値表、全長への復帰まで確認する。"""

from time import monotonic
from types import SimpleNamespace

import numpy as np
from matplotlib.backend_bases import MouseEvent
from PySide6.QtCore import QEvent, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QFileDialog

from pyrir.gui import _gate_analysis, results_data
from pyrir.gui.results_data import read_display
from tests.test_acquisition import setup as setup
from tests.test_gui_history_workflow import _click, _scan
from tests.test_gui_history_workflow import sessions as sessions
from tests.test_gui_history_workflow import window as window
from tests.test_gui_results import page as page
from tests.test_gui_workflow import wait_for_display
from tests.test_gui_zoom import _mouse
from tests.test_gui_zoom import measurement as measurement
from tests.test_measurement import apparatus as apparatus
from tests.test_measurement import saved_calibration as saved_calibration


def _wait(panel):
    deadline = monotonic() + 10
    while any(item.pending for item in panel.analysis.entries.values()):
        assert monotonic() < deadline, panel.warning.text()
        QTest.qWait(10)


def _input(field, value, key=Qt.Key.Key_Return):
    field.setFocus()
    field.selectAll()
    QTest.keyClicks(field, value)
    QTest.keyClick(field, key)


def test_range_edit_applies_to_both_spectra_and_table_and_preserves_full_ir(
    qapp, page, measurement
):
    source = read_display(measurement.path)
    original = source["_zoom"]["ir"].copy()
    page.resize(900, 680)
    page.show_result(source)
    page.show()
    page.activateWindow()
    qapp.processEvents()
    panel = page.gate
    assert panel.toggle.isVisible() and not panel.toggle.isChecked()
    assert not panel.fields.isVisible() and not panel.analysis.entries
    page.plot_choice.setCurrentIndex(2)
    assert page.points.series is source["plots"]["magnitude"]
    panel.toggle.click()
    _wait(panel)
    gate = panel.current
    assert gate.result is not None and gate.limits == gate.suggested
    assert gate.limits[0] < 8 < gate.limits[1]
    assert page.points.series is gate.result["plots"]["magnitude"]
    assert panel.compare.isVisible()
    page.tabs.setCurrentWidget(page.table)
    page.plot_choice.setCurrentIndex(page.plot_choice.findData("ir"))
    page.tabs.setCurrentWidget(page.graph)
    assert page.plot_choice.currentData() == "ir" and page.tabs.currentWidget() is page.graph
    assert page.points.series is source["plots"]["ir"]
    assert panel.fields.isVisible() and not panel.target.isVisible()
    _input(panel.start, "-0.0195")
    _input(panel.stop, "0.043", Qt.Key.Key_Tab)
    _wait(panel)
    assert gate.limits == (-20, 44) and gate.result["fft_length"] == 64
    assert page.zoom._gate.seconds == (-20 / 1024, 44 / 1024)
    for invalid in ("nan", "1e300", "0.043", "-500"):
        _input(panel.start, invalid)
        assert panel.warning.isVisible() and gate.limits == (-20, 44)
        assert round(float(panel.start.text()) * gate.rate) == -20
    page.plot_choice.setCurrentIndex(3)
    assert page.points.series is gate.result["plots"]["phase"]
    assert page.phase.toggle.isEnabled()
    page.phase.toggle.click()
    page.tabs.setCurrentWidget(page.table)
    assert page.points.series is gate.result["plots"]["phase_corrected"]
    page.tabs.setCurrentWidget(page.details)
    assert "切り出し後のFFT　64 点" in page.details.toPlainText()
    assert "−20" in page.details.toPlainText().replace("-", "−")
    panel.toggle.click()
    assert "全長IRのFFT（矩形窓）" in page.details.toPlainText()
    assert page.points.series is source["plots"]["phase_corrected"]
    panel.toggle.click()
    assert page.points.series is gate.result["plots"]["phase_corrected"]
    page.plot_choice.setCurrentIndex(page.plot_choice.findData("ir"))
    page.tabs.setCurrentWidget(page.graph)
    panel.reset.click()
    _wait(panel)
    assert gate.limits == gate.suggested and not panel.warning.isVisible()
    panel.toggle.click()
    assert page.zoom._gate is None and not panel.fields.isVisible()
    page.plot_choice.setCurrentIndex(page.plot_choice.findData("raw"))
    assert not panel.isVisible()
    np.testing.assert_array_equal(source["_zoom"]["ir"], original)


def test_drag_changes_only_the_edited_edge_and_reuses_the_zoomed_time_range(
    page, measurement, qapp
):
    report = read_display(measurement.path)
    page.show_result(report)
    page.resize(900, 650)
    page.show()
    panel = page.gate
    panel.toggle.click()
    _wait(panel)
    gate = panel.current
    panel.enlarge.click()
    qapp.processEvents()
    page.canvas.draw()
    axes = page.figure.axes[0]
    limits = axes.get_xlim(), axes.get_ylim()
    left, right = gate.limits
    assert page.zoom.active
    assert limits[0][0] < left / gate.rate < right / gate.rate < limits[0][1]
    pos = axes.get_xaxis_transform().transform
    begin = pos((left / gate.rate, 0.5))
    end = pos(((left + 5) / gate.rate, 0.5))
    _mouse(qapp, page.canvas, QEvent.Type.MouseButtonPress, begin)
    _mouse(qapp, page.canvas, QEvent.Type.MouseMove, end)
    assert round(float(panel.start.text()) * gate.rate) == left + 5
    assert gate.result["_crop"] == (left, right)
    _mouse(qapp, page.canvas, QEvent.Type.MouseButtonRelease, end)
    _wait(panel)
    assert gate.result["_crop"] == (left + 5, right)
    assert limits == (axes.get_xlim(), axes.get_ylim())
    page.reset_zoom.click()
    assert not page.zoom.active and gate.limits == (left + 5, right)


def test_compare_uses_independent_windows_and_preserves_manual_choice_on_map(
    window, sessions, monkeypatch
):
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *_: str(sessions / "測定01"))
    _scan(window)
    wait_for_display(window)
    _click(window.history, "測定02")
    wait_for_display(window)
    page = window.results
    panel = page.gate
    panel.toggle.click()
    _wait(panel)
    assert panel.target.count() == 2 and panel.target.isVisible()
    panel.target.setCurrentIndex(0)
    _input(panel.start, "-0.02")
    _wait(panel)
    first = panel.current
    assert first.limits[0] == -20
    assert window.history.current_entry() == window.history.checked_rows()[0]
    panel.target.setCurrentIndex(1)
    second = panel.current
    assert second.limits == second.suggested and first is not second
    page.tabs.setCurrentWidget(page.spectrogram)
    assert not panel.isVisible() and len(window.history.checked_rows()) == 1
    page.plot_choice.setCurrentIndex(2)
    _wait(panel)
    assert len(window.history.checked_rows()) == 2
    assert page._plotted["A"] is first.result and page._plotted["B"] is second.result
    assert first.result["_crop"][0] == -20
    page.tabs.setCurrentWidget(page.table)
    for i, entry in enumerate((first, second)):
        page.table_source.setCurrentIndex(i)
        assert page.points.series is entry.result["plots"]["magnitude"]
    page.table_source.setCurrentIndex(0)
    panel.toggle.click()
    assert page.table_source.currentData() == "A"
    panel.toggle.click()
    _wait(panel)
    assert page.points.series is first.result["plots"]["magnitude"]


def test_pending_or_failed_crops_never_display_a_previous_fft(page, measurement, monkeypatch):
    report = read_display(measurement.path)
    jobs = []
    pool = SimpleNamespace(start=jobs.append)
    monkeypatch.setattr(_gate_analysis, "QThreadPool", SimpleNamespace(globalInstance=lambda: pool))
    page.show_result(report)
    panel = page.gate
    panel.toggle.click()
    _input(panel.start, "-0.02")
    page.plot_choice.setCurrentIndex(2)
    assert not page._plotted and page.points.rowCount() == 0 and len(jobs) == 1
    jobs.pop().run()
    assert not page._plotted and panel.current.pending and len(jobs) == 1
    jobs.pop().run()
    assert page._plotted["A"]["_crop"][0] == -20
    page.plot_choice.setCurrentIndex(page.plot_choice.findData("ir"))
    page.tabs.setCurrentWidget(page.graph)
    _input(panel.start, "-0.03")
    page.plot_choice.setCurrentIndex(2)
    with monkeypatch.context() as patch:

        def fail(*_):
            raise ValueError("範囲を広げてください。")

        patch.setattr(results_data, "cropped_spectrum", fail)
        jobs.pop().run()
    assert "範囲を広げて" in panel.warning.text()
    assert not page._plotted and not page.figure.axes[0].lines and page.points.rowCount() == 0
    page.plot_choice.setCurrentIndex(page.plot_choice.findData("ir"))
    page.tabs.setCurrentWidget(page.graph)
    panel.reset.click()
    panel.toggle.click()
    page.plot_choice.setCurrentIndex(2)
    jobs.pop().run()
    assert page.points.series is report["plots"]["magnitude"]
    panel.toggle.click()
    assert page.points.series is panel.current.result["plots"]["magnitude"]
    assert not jobs


def test_zoomed_band_survives_the_first_gate_fft_and_return_to_full_length(page, measurement):
    page.show_result(read_display(measurement.path))
    page.plot_choice.setCurrentIndex(2)
    page.canvas.draw()
    axes = page.figure.axes[0]
    x, y = axes.transAxes.transform((0.5, 0.5))
    wheel = MouseEvent("scroll_event", page.canvas, x, y, step=3, key="control")
    page.canvas.callbacks.process("scroll_event", wheel)
    assert page.zoom.active
    limits = axes.get_xlim(), axes.get_ylim()
    for cropped in (True, False):
        page.gate.toggle.click()
        _wait(page.gate)
        axes = page.figure.axes[0]
        assert (axes.get_xlim(), axes.get_ylim()) == limits
        assert ("_crop" in page._plotted["A"]) == cropped
        np.testing.assert_array_equal(axes.lines[0].get_xdata(), page.points.series["x"])
    page.reset_zoom.click()
    assert not page.zoom.active


def test_phase_switch_waits_for_gate_and_keeps_the_calibration_choice(
    page, measurement, monkeypatch
):
    report = read_display(measurement.path)
    jobs = []
    pool = SimpleNamespace(start=jobs.append)
    monkeypatch.setattr(_gate_analysis, "QThreadPool", SimpleNamespace(globalInstance=lambda: pool))
    page.show_result(report)
    page.plot_choice.setCurrentIndex(3)
    page.phase.toggle.click()
    panel = page.gate
    panel.toggle.click()
    page._draw()
    assert panel.current.pending and not page._plotted and page.points.rowCount() == 0
    assert page.phase.toggle.isChecked() and not page.phase.isHidden()
    jobs.pop().run()
    assert page.points.series is panel.current.result["plots"]["phase_corrected"]
    assert not page.phase.isHidden()


def test_gate_proposal_failure_allows_recovery_to_full_length(page, measurement, monkeypatch):
    report = read_display(measurement.path)
    page.show_result(report)
    page.plot_choice.setCurrentIndex(2)
    panel = page.gate

    def fail(*args, **kwargs):
        raise ValueError("測定条件を確認してください。")

    monkeypatch.setattr("pyrir.fundamental.propose_gate", fail)
    panel.toggle.click()
    assert "測定条件" in panel.warning.text() and not page._plotted
    assert panel.fields.isHidden()
    panel.toggle.click()
    assert page.points.series is report["plots"]["magnitude"]


def test_failed_full_fft_can_still_use_a_shorter_range(page, measurement, monkeypatch):
    with monkeypatch.context() as patch:

        def fail(*args):
            raise MemoryError

        patch.setattr(results_data, "frequency_response", fail)
        report = read_display(measurement.path)
    page.show_result(report)
    assert page.plot_choice.findData("magnitude") == -1
    panel = page.gate
    panel.toggle.click()
    _wait(panel)
    page.plot_choice.setCurrentIndex(2)
    assert page.points.series is panel.current.result["plots"]["magnitude"]
    panel.toggle.click()
    assert page.plot_choice.currentData() == "ir" and page.plot_choice.findData("phase") == -1
    assert page.points.series is report["plots"]["ir"]
