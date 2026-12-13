"""全長と切り出しを同じ尺度で見比べ、一時的な単独表示から元の選択へ戻る。"""

from types import SimpleNamespace

import numpy as np
import pytest
from PySide6.QtCore import QPoint
from PySide6.QtWidgets import QFileDialog, QLabel, QPushButton

from pyrir.gui import _gate_analysis
from pyrir.gui.results_data import read_display
from tests.test_acquisition import setup as setup
from tests.test_gui_gate_workflow import _input, _wait
from tests.test_gui_history_workflow import _checked_names, _click, _scan
from tests.test_gui_history_workflow import sessions as sessions
from tests.test_gui_history_workflow import window as window
from tests.test_gui_results import page as page
from tests.test_gui_workflow import wait_for_display
from tests.test_gui_zoom import _wheel
from tests.test_gui_zoom import measurement as measurement
from tests.test_measurement import apparatus as apparatus
from tests.test_measurement import saved_calibration as saved_calibration


def _frame(qapp, page):
    # Qtの配置と、目盛・凡例を配置した後の描画領域を別々に検査する。
    for _ in range(4):
        qapp.processEvents()
    page.canvas.draw()
    axes = page.figure.axes[0]
    return (
        page.canvas.mapTo(page, QPoint()),
        page.canvas.size(),
        page.gate.toggle.mapTo(page, QPoint()),
        axes.get_xlim(),
        axes.get_ylim(),
        tuple(round(x, 2) for x in axes.bbox.bounds),
    )


@pytest.mark.parametrize("width", [460, 900])
def test_switch_and_overlay_do_not_move_the_graph(qapp, page, measurement, width):
    full = read_display(measurement.path)
    page.resize(width, 720)
    page.show_result(full)
    page.show()
    gate = page.gate
    assert not page.frequency.isVisible()
    page.plot_choice.setCurrentIndex(2)
    initial = _frame(qapp, page)
    assert not gate.compare.isVisible()
    assert page.frequency.isVisible() and page.frequency.currentData() == "log"
    gate.toggle.click()
    _wait(gate)
    cropped = gate.current.result
    assert gate.compare.isVisible() and not gate.compare.isChecked()
    assert not any("FFTの範囲" in w.text() for w in gate.findChildren(QLabel))
    assert not any(w.text() == "範囲を調整" for w in gate.findChildren(QPushButton))
    assert _frame(qapp, page) == initial
    gate.compare.click()
    assert _frame(qapp, page) == initial
    axes = page.figure.axes[0]
    assert [t.get_text() for t in axes.get_legend().texts] == ["切り出しあり", "切り出しなし"]
    assert len({line.get_color() for line in axes.lines}) == 2
    assert len({line.get_linestyle() for line in axes.lines}) == 2
    assert full["fft_length"] != cropped["fft_length"]
    for line, report in zip(axes.lines, (full, cropped), strict=True):
        series = report["plots"]["magnitude"]
        np.testing.assert_array_equal(line.get_xdata(), series["x"])
        np.testing.assert_allclose(line.get_ydata(), np.maximum(series["y"], -120))
    gate.toggle.click()
    assert not page.comparing and not gate.compare.isVisible()
    assert _frame(qapp, page) == initial
    assert page.figure.axes[0].get_legend() is None
    assert page.points.series is full["plots"]["magnitude"]


def test_scale_and_zoom_use_both_fft_grids_and_follow_phase(qapp, page, measurement):
    full = read_display(measurement.path)
    page.resize(900, 720)
    page.show_result(full)
    page.show()
    page.plot_choice.setCurrentIndex(2)
    page.gate.toggle.click()
    _wait(page.gate)
    cropped = page.gate.current.result
    page.gate.compare.click()
    page.frequency.setCurrentIndex(1)
    _frame(qapp, page)
    axes = page.figure.axes[0]
    assert axes.get_xscale() == "linear"
    _wheel(qapp, page.canvas, axes.transAxes.transform((0.5, 0.5)), steps=3, ctrl=True)
    assert page.zoom.active
    zoomed = _frame(qapp, page)
    for line, report in zip(axes.lines, (full, cropped), strict=True):
        xs = page.zoom.series(report, "magnitude")["x"]
        np.testing.assert_array_equal(line.get_xdata(), xs)
    page.gate.compare.click()
    assert len(page.figure.axes[0].lines) == 1
    assert _frame(qapp, page) == zoomed
    for _ in range(2):
        page.gate.toggle.click()
        assert _frame(qapp, page) == zoomed
    page.reset_zoom.click()
    page.plot_choice.setCurrentIndex(3)
    assert not page.gate.compare.isVisible()
    assert page.frequency.currentData() == "linear"
    assert page.spectrogram.controls.frequency.currentData() == "log"
    page.phase.toggle.click()
    axes = page.figure.axes[0]
    assert axes.get_xscale() == "linear"
    assert page.points.series is page.zoom.series(cropped, "phase_corrected")
    np.testing.assert_array_equal(axes.lines[0].get_xdata(), page.points.series["x"])
    page.frequency.setCurrentIndex(0)
    assert page.figure.axes[0].get_xscale() == "log" and page.phase.toggle.isChecked()
    page.plot_choice.setCurrentIndex(2)
    assert page.figure.axes[0].get_xscale() == "log"


def test_only_a_is_checked_and_previous_order_and_manual_ranges_return(
    window, sessions, monkeypatch
):
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *_: str(sessions / "測定01"))
    _scan(window)
    wait_for_display(window)
    history, page = window.history, window.results
    for name in ("測定03", "測定02"):
        _click(history, name)
    wait_for_display(window)
    previous, current = history.checked_rows(), history.current_entry()
    gate = page.gate
    gate.toggle.click()
    _wait(gate)
    _input(gate.start, "-0.02")
    _wait(gate)
    manual = gate.current
    assert current == previous[2] and manual.limits[0] == -20
    entries = gate.analysis.entries.copy()
    for exit_by in ("比較", "切り出し", "位相", "数値表", "測定"):
        page.tabs.setCurrentWidget(page.graph)
        page.plot_choice.setCurrentIndex(2)
        gate.toggle.setChecked(True)
        gate.compare.click()
        assert _checked_names(history) == ["測定01"]
        assert history.current_entry() == previous[0]
        assert window.display.current is gate.current.source
        assert page._plotted == {"A": gate.current.result}
        assert len(page.figure.axes[0].lines) == 2
        _click(history, "測定03", 1)
        assert _checked_names(history) == ["測定03"]
        assert gate.current is entries[id(window.display.current)]
        assert len(page.figure.axes[0].lines) == 2
        if exit_by == "比較":
            gate.compare.click()
        elif exit_by == "切り出し":
            gate.toggle.click()
        elif exit_by == "位相":
            page.plot_choice.setCurrentIndex(3)
        elif exit_by == "数値表":
            page.tabs.setCurrentWidget(page.table)
        else:
            window.navigation.button(1).click()
        assert not page.single_mode
        assert history.checked_rows() == previous and history.current_entry() == current
        assert gate.analysis.entries == entries and gate.current is manual
        assert manual.limits[0] == -20
        assert len(page.figure.axes[0].lines) == 3


def test_comparison_cannot_leave_a_stale_line_during_calculation(page, measurement, monkeypatch):
    jobs = []
    pool = SimpleNamespace(start=jobs.append)
    monkeypatch.setattr(_gate_analysis, "QThreadPool", SimpleNamespace(globalInstance=lambda: pool))
    full = read_display(measurement.path)
    page.show_result(full)
    page.plot_choice.setCurrentIndex(2)
    page.gate.toggle.click()
    page.gate.compare.click()
    assert page.comparing and not page.figure.axes[0].lines
    page.gate.toggle.click()
    jobs.pop().run()
    assert not page.comparing and len(page.figure.axes[0].lines) == 1
    assert page.points.series is full["plots"]["magnitude"]
    page.gate.toggle.click()
    assert len(page.figure.axes[0].lines) == 1 and not jobs


def test_first_crop_retains_vertical_scale_until_user_resets(page, measurement, monkeypatch):
    from pyrir.gui import results_data

    crop = results_data.cropped_spectrum

    def deeper_valley(*args):
        result = crop(*args)
        result["plots"]["magnitude"]["y"][0] = -100.0
        return result

    monkeypatch.setattr(results_data, "cropped_spectrum", deeper_valley)
    page.show_result(read_display(measurement.path))
    page.plot_choice.setCurrentIndex(2)
    initial = page.figure.axes[0].get_ylim()
    assert initial[0] > -100
    page.gate.toggle.click()
    _wait(page.gate)
    page.gate.compare.click()
    assert page.figure.axes[0].get_ylim() == initial
    assert page.reset_zoom.isEnabled() and "縦軸を維持" in page.plot_note.toolTip()
    page.reset_zoom.click()
    common = page.figure.axes[0].get_ylim()
    assert common[0] < -100 and not page.zoom.active
    page.gate.toggle.click()
    assert page.figure.axes[0].get_ylim() == common


def test_another_measurement_while_comparing_can_be_left_at_any_time(window, sessions, monkeypatch):
    from pyrir.gui import results_data

    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *_: str(sessions / "測定01"))
    _scan(window)
    wait_for_display(window)
    history, page = window.history, window.results
    _click(history, "測定02")
    wait_for_display(window)
    page.plot_choice.setCurrentIndex(2)
    page.gate.toggle.click()
    _wait(page.gate)
    entries = page.gate.analysis.entries.copy()
    original = history.checked_rows()
    read = results_data.read_display

    def without_spectrum(path):
        report = read(path)
        del report["plots"]["magnitude"]
        return report

    for mode in ("読込後", "読込中", "振幅なし"):
        page.gate.compare.click()
        if mode == "振幅なし":
            monkeypatch.setattr(results_data, "read_display", without_spectrum)
        _click(history, "測定03")
        assert page.waiting_for_single and not page.figure.axes and not page.points.rowCount()
        if mode != "読込中":
            wait_for_display(window)
            _wait(page.gate)
            assert _checked_names(history) == ["測定03"]
            if mode == "振幅なし":
                assert not page.figure.axes and "全長" in page.summary.text()
            else:
                assert len(page.figure.axes[0].lines) == 2
        page.gate.compare.click()
        wait_for_display(window)
        _wait(page.gate)
        assert not page.waiting_for_single and page.plot_choice.currentData() == "magnitude"
        assert entries == page.gate.analysis.entries
        assert history.checked_rows() == original and len(page.figure.axes[0].lines) == 2
