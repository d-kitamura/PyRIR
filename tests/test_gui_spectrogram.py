"""保存済みの測定を使い、子タブの出し分け、設定変更と表示中のデータを照合する。"""

from time import monotonic
from types import SimpleNamespace

import numpy as np
import pytest
from PySide6.QtCore import QEvent
from PySide6.QtTest import QTest

from pyrir.gui import _spectrogram
from pyrir.gui.results_data import read_display
from tests.test_acquisition import setup as setup
from tests.test_gui_results import page as page
from tests.test_gui_zoom import _mouse, _wheel
from tests.test_gui_zoom import measurement as measurement
from tests.test_measurement import apparatus as apparatus
from tests.test_measurement import saved_calibration as saved_calibration


def _wait(view):
    deadline = monotonic() + 10
    while view.pending:
        assert monotonic() < deadline, view.note.text()
        QTest.qWait(10)
    view.canvas.draw()
    assert view._mesh is not None, view.note.text()


def _names(tabs):
    return [tabs.tabText(i) for i in range(tabs.count())]


def test_child_tabs_and_axes_follow_the_selected_quantity(qapp, page, measurement):
    report = read_display(measurement.path)
    page.resize(860, 650)
    page.show_result(report)
    page.show()
    qapp.processEvents()
    view = page.spectrogram
    detail = ["数値表", "測定の詳細"]
    assert page.tabs.currentWidget() is page.graph
    assert not view.pending and view._overview is None and not view.controls.isVisible()
    for kind, origin, unit in (("ir", report["offset_samples"], "dB re 1"), ("raw", 0, "dBFS")):
        page.plot_choice.setCurrentIndex(page.plot_choice.findData(kind))
        ir_only = ["残響時間"] if kind == "ir" else []
        assert _names(page.tabs) == ["時間波形", "スペクトログラム", *ir_only, *detail]
        page.tabs.setCurrentIndex(1)
        _wait(view)
        axes = view._axes
        assert axes.get_yscale() == "log" and axes.get_xscale() == "linear"
        assert axes.get_ylabel() == "周波数 [Hz]" and "[s]" in axes.get_xlabel()
        assert ("I/O遅延を含む" in axes.get_xlabel()) == (kind == "ir")
        assert view.figure.axes[1].get_ylabel() == f"振幅 [{unit}]"
        assert view._mesh.get_cmap().name == "viridis"
        floor, ceiling = view._mesh.get_clim()
        peak = view._overview.amplitude_db.max()
        assert view.auto_color.isChecked()
        assert floor == ceiling - 80
        assert ceiling - 5 < min(peak, 0) <= ceiling + 1e-9
        assert view.controls.isVisible() and not page.table_source.isVisible()
        assert axes.get_xlim()[0] == pytest.approx((-0.5 - origin) / 1024)
        assert view._samples is report["_zoom"][kind]
    for kind in ("magnitude", "phase"):
        page.plot_choice.setCurrentIndex(page.plot_choice.findData(kind))
        assert _names(page.tabs) == ["グラフ", *detail]
        assert page.tabs.currentWidget() is page.graph and not view.controls.isVisible()
    page.tabs.setCurrentWidget(page.table)
    for index in (5, 1, 2, 3, 5):
        page.plot_choice.setCurrentIndex(index)
        assert page.tabs.currentWidget() is page.table
    assert not view.pending and view._overview is None


def test_zoom_pan_change_window_and_reset(qapp, page, measurement):
    report = read_display(measurement.path)
    page.resize(860, 650)
    page.show_result(report)
    page.show()
    view = page.spectrogram
    page.tabs.setCurrentWidget(view)
    _wait(view)
    axes = view._axes
    controls = view.controls
    assert controls.options() == dict(fft_size=128, hop_divisor=4, window="hann")
    assert [controls.window_function.itemText(i) for i in range(4)] == [
        "矩形窓",
        "ハン窓",
        "ハミング窓",
        "ブラックマン窓",
    ]
    start = axes.transAxes.transform((0.5, 0.5))
    original = axes.get_xlim(), axes.get_ylim()
    _wheel(qapp, view.canvas, start)
    assert np.ptp(axes.get_xlim()) < np.ptp(original[0])
    assert axes.get_ylim() == original[1]
    _wheel(qapp, view.canvas, start, ctrl=True, steps=2)
    assert np.ptp(axes.get_ylim()) < np.ptp(original[1])
    anchor = axes.transData.inverted().transform(start)
    finish = start + (22, 17)
    _mouse(qapp, view.canvas, QEvent.Type.MouseButtonPress, start)
    _mouse(qapp, view.canvas, QEvent.Type.MouseMove, finish)
    _mouse(qapp, view.canvas, QEvent.Type.MouseButtonRelease, finish)
    _wait(view)
    np.testing.assert_allclose(axes.transData.transform(anchor), finish, atol=1)
    limits = axes.get_xlim(), axes.get_ylim()
    controls.fft.setCurrentIndex(3)
    controls.shift.setCurrentIndex(2)
    controls.window_function.setCurrentIndex(3)
    _wait(view)
    assert controls.options() == dict(fft_size=256, hop_divisor=8, window="blackman")
    assert "32 標本" in view.note.text()
    np.testing.assert_allclose([axes.get_xlim(), axes.get_ylim()], limits)
    view.reset_zoom.click()
    _wait(view)
    assert axes.get_xlim() == original[0]
    assert axes.get_ylim() == (2, 512)
    assert not view.reset_zoom.isEnabled()


def test_source_and_controls_only_finish_the_latest_request(monkeypatch, page, measurement):
    # プールに明示的に順番を作り、計算中に別の測定・窓を選んだ場合を再現する。
    jobs = []
    pool = SimpleNamespace(start=jobs.append)
    monkeypatch.setattr(_spectrogram, "QThreadPool", SimpleNamespace(globalInstance=lambda: pool))
    first = read_display(measurement.path)
    second = read_display(measurement.path)
    for report, rate in ((first, 48000), (second, 16000)):
        report["document"]["settings"]["measurement"]["sample_rate_hz"] = rate
    page.show_results([(0, first), (1, second)], second)
    page.plot_choice.setCurrentIndex(page.plot_choice.findData("raw"))
    view = page.spectrogram
    controls = view.controls
    assert not jobs
    page.tabs.setCurrentWidget(view)
    assert page.table_source.isHidden()
    assert jobs[0].samples is first["_zoom"]["raw"]
    assert [controls.fft.itemData(i) for i in range(4)] == [1024, 2048, 4096, 8192]
    assert controls.fft.currentData() == 4096
    assert [controls.shift.itemText(i) for i in range(3)] == ["1/2", "1/4", "1/8"]
    controls.fft.setCurrentIndex(1)
    page.show_result(second)
    assert len(jobs) == 1
    initial_range = view.color_floor.text(), view.color_ceiling.text()
    fields = (view.color_floor, view.color_ceiling, view.auto_color)
    jobs.pop().run()
    assert view._mesh is None and len(jobs) == 1
    assert not any(field.isEnabled() for field in fields)
    assert (view.color_floor.text(), view.color_ceiling.text()) == initial_range
    assert jobs[0].samples is second["_zoom"]["raw"]
    assert jobs[0].options["fft_size"] == 1024
    jobs.pop().run()
    assert view._overview.window_size == 1024
    assert all(field.isEnabled() for field in fields)
    controls.window_function.setCurrentIndex(2)
    page.clear()
    jobs.pop().run()
    assert not view.pending and view._mesh is None and not view.figure.axes
    assert not any(field.isEnabled() for field in fields)
    assert (view.color_floor.text(), view.color_ceiling.text()) == initial_range
    assert not jobs


def test_zoom_recovers_frames_and_frequency_bins_after_grouping(qapp, page, measurement):
    report = read_display(measurement.path)
    report["document"]["settings"]["measurement"]["sample_rate_hz"] = 16000
    signal = np.zeros(512 * 1250, dtype=float)
    signal[len(signal) // 2] = 1
    report["_zoom"]["raw"] = signal
    page.show_result(report)
    page.plot_choice.setCurrentIndex(page.plot_choice.findData("raw"))
    page.resize(820, 620)
    page.show()
    view = page.spectrogram
    page.tabs.setCurrentWidget(view)
    _wait(view)
    axes = view._axes
    rows, columns = view._mesh.get_array().shape
    assert rows <= 384 and columns <= 1200
    assert view._overview.frames_per_column == 2
    assert np.max(view._mesh.get_array()) == pytest.approx(20 * np.log10(2 / 1024))
    _wheel(qapp, view.canvas, axes.transData.transform((20, 2000)), steps=8, ctrl=True)
    _wait(view)
    # 同じ内部の格子に戻ることを、時刻の間隔と周波数間隔から確認する。
    coords = view._mesh.get_coordinates()
    np.testing.assert_allclose(np.diff(coords[0, :, 0]), 512 / 16000)
    assert 2 < len(coords) < 384
    np.testing.assert_allclose(np.diff(coords[:, 0, 1]), 16000 / 2048)
    view.reset_zoom.click()
    assert view._mesh.get_array().shape == (rows, columns)


def test_switch_frequency_scale_keeps_time_and_reuses_transform(qapp, page, measurement):
    report = read_display(measurement.path)
    report["_zoom"]["raw"] = np.full(1024, 0.25)
    page.show_result(report)
    page.plot_choice.setCurrentIndex(page.plot_choice.findData("raw"))
    page.resize(850, 620)
    page.show()
    view = page.spectrogram
    page.tabs.setCurrentWidget(view)
    _wait(view)
    scale = view.controls.frequency
    assert scale.currentText() == "対数"
    axes = view._axes
    data = view._overview
    low, high = axes.get_ylim()
    _wheel(qapp, view.canvas, axes.transAxes.transform((0.5, 0.5)), ctrl=True, steps=2)
    _wait(view)
    time = axes.get_xlim()
    assert axes.get_ylim()[0] > low > 0
    scale.setCurrentText("線形")
    assert not view.pending and view._overview is data
    assert axes.get_yscale() == "linear" and axes.get_xlim() == time
    assert axes.get_ylim() == (0, high)
    coords = view._mesh.get_coordinates()
    assert coords[0, 0, 1] == 0
    assert view._mesh.get_array()[0, 3] == pytest.approx(20 * np.log10(0.25))
    _wheel(qapp, view.canvas, axes.transAxes.transform((0.5, 0.5)), ctrl=True)
    _wait(view)
    assert axes.get_ylim() == pytest.approx((0.1 * high, 0.9 * high))
    time = axes.get_xlim()
    scale.setCurrentText("対数")
    assert axes.get_xlim() == time and axes.get_yscale() == "log"
    assert axes.get_ylim() == (low, high)
    assert view._mesh.get_coordinates()[0, 0, 1] == low
    view.reset_zoom.click()
    assert not view.zoom.active and axes.get_ylim() == (low, high)
    scale.setCurrentText("線形")
    assert not view.zoom.active and axes.get_ylim() == (0, high)
    page.map_source.setCurrentIndex(page.map_source.findData("ir"))
    _wait(view)
    assert view._axes.get_yscale() == "linear" and scale.currentText() == "線形"


def test_missing_or_invalid_samples_do_not_show_the_previous_map(page, measurement):
    report = read_display(measurement.path)
    view = page.spectrogram
    view.select(report, "raw", True)
    _wait(view)
    view.select({**report, "_zoom": {}}, "raw", True)
    assert not view.pending and view._mesh is None
    assert (
        "波形がありません" in view.note.text()
        and "「測定データ一覧」から開き直して" in view.note.text()
    )
    view.select({**report, "_zoom": {"raw": np.array([np.nan])}}, "raw", True)
    deadline = monotonic() + 10
    while view.pending:
        assert monotonic() < deadline
        QTest.qWait(10)
    assert not view.figure.axes and "計算できません" in view.note.text()


def test_waiting_for_a_new_selection_never_redraws_the_previous_signal(page, measurement):
    report = read_display(measurement.path)
    changes = []
    page.single_mode_changed.connect(changes.append)
    page.show_result(report)
    view = page.spectrogram
    page.tabs.setCurrentWidget(view)
    _wait(view)
    page.show_single_message("測定を読み込んでいます…")
    for kind in ("raw", "ir"):
        page.plot_choice.setCurrentIndex(page.plot_choice.findData(kind))
        assert view._report is None and not view.pending
        assert not view.figure.axes
    page.clear()
    assert changes == [True, False]
