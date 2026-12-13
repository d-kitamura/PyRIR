"""線形と対数の横軸で、振幅・位相のグラフと表の表示点を照合する。"""

import numpy as np
import pytest

from pyrir.gui import results_data
from pyrir.gui._zoom import PlotZoom, plot_values
from pyrir.gui.results_data import cropped_spectrum, frequency_series, read_display, visible_series
from tests.test_gui_zoom import _wheel
from tests.test_gui_zoom import canvas as canvas
from tests.test_gui_zoom import measurement as measurement
from tests.test_measurement import apparatus as apparatus
from tests.test_measurement import saved_calibration as saved_calibration


def test_linear_extrema_are_selected_in_equal_hz_intervals(monkeypatch):
    # 1〜17 Hzを4分割すると境界は1、5、9、13、17 Hzとなる。
    monkeypatch.setattr(results_data, "_DISPLAY_BINS", 4)
    hz = np.arange(1, 18, dtype=float)
    phase = hz.copy()
    corrected = hz.copy()
    phase[5] = np.nan
    corrected[6] = -90
    detail = {
        "frequency": hz,
        "magnitude": hz,
        "phase": np.deg2rad(phase),
        "phase_corrected": np.deg2rad(corrected),
    }
    plots = {
        name: {"x": [1, 17], "y": [1, 17], "count": 17}
        for name in ("magnitude", "phase", "phase_corrected")
    }
    report = {"plots": plots, "_zoom": detail}
    linear = frequency_series(report, "magnitude", logarithmic=False)
    assert linear["x"] == linear["y"] == [1, 4, 5, 8, 9, 12, 13, 16, 17]
    assert frequency_series(report, "magnitude") is plots["magnitude"]
    assert frequency_series(report, "magnitude", logarithmic=False) is linear
    # 6 Hzで未定義、7 Hzで補正後の最小値をとる。両方の点を共通に残す。
    before = frequency_series(report, "phase", logarithmic=False)
    after = frequency_series(report, "phase_corrected", logarithmic=False)
    assert before["x"] == after["x"]
    assert before["y"][before["x"].index(6)] is None
    assert after["y"][after["x"].index(7)] == -90


@pytest.mark.parametrize("kind", ["magnitude", "phase", "phase_corrected"])
def test_scale_switch_keeps_zoom_and_uses_each_fft_grid(
    qapp, canvas, measurement, monkeypatch, kind
):
    monkeypatch.setattr(results_data, "_DISPLAY_BINS", 4)
    full = read_display(measurement.path)
    linear = frequency_series(full, kind, logarithmic=False)
    cropped = cropped_spectrum(full, -20, 108, 8)
    assert linear["count"] != frequency_series(cropped, kind, logarithmic=False)["count"]
    monkeypatch.setattr(results_data, "frequency_response", pytest.fail)
    monkeypatch.setattr(results_data, "_frequency_response_arrays", pytest.fail)
    reports = [full, cropped]
    zoom = PlotZoom(canvas)

    def draw(scale):
        canvas.figure.clear()
        axes = canvas.figure.subplots()
        axes.set_xscale(scale)
        for report in reports:
            series = frequency_series(report, kind, logarithmic=scale == "log")
            axes.plot(series["x"], plot_values(kind, series))
        axes.set_xlim(60 if scale == "log" else 0, 420)
        axes.set_ylim((-120, 0) if kind == "magnitude" else (-185, 185))
        zoom.bind(axes, kind, reports, keep=True)
        canvas.draw()
        return axes

    def check_points(axes):
        for line, report in zip(axes.lines, reports, strict=True):
            series = zoom.series(report, kind)
            np.testing.assert_array_equal(line.get_xdata(), series["x"])
            np.testing.assert_array_equal(line.get_ydata(), plot_values(kind, series))
            # 全長と切り出しではFFT長が異なる。どちらも自身の格子の値だけを使う。
            detail = report["_zoom"]
            idx = np.searchsorted(detail["frequency"], series["x"])
            np.testing.assert_array_equal(detail["frequency"][idx], series["x"])
            y = detail[kind][idx]
            np.testing.assert_array_equal(y if kind == "magnitude" else np.rad2deg(y), series["y"])
            assert series == visible_series(
                report, kind, axes.get_xlim(), logarithmic=axes.get_xscale() == "log"
            )

    axes = draw("linear")
    assert zoom.series(full, kind) is linear
    check_points(axes)
    _wheel(qapp, canvas, axes.transAxes.transform((0.5, 0.5)), steps=2, ctrl=True)
    limits = axes.get_xlim(), axes.get_ylim()
    assert limits[0][0] > 0
    check_points(axes)
    for scale in ("log", "linear"):
        axes = draw(scale)
        assert (axes.get_xlim(), axes.get_ylim()) == limits
        check_points(axes)
    zoom.reset()
    assert zoom.series(full, kind) is linear
    check_points(axes)
    # 線形のまま0 Hzを跨いで縮小した場合、対数軸では横軸だけを全域へ戻す。
    _wheel(qapp, canvas, axes.transAxes.transform((0.5, 0.5)), steps=-1, ctrl=True)
    vertical = axes.get_ylim()
    assert axes.get_xlim()[0] < 0
    axes = draw("log")
    assert axes.get_xlim() == (60, 420) and axes.get_ylim() == vertical
    check_points(axes)
    zoom.reset()
    assert zoom.series(full, kind) is full["plots"][kind]
