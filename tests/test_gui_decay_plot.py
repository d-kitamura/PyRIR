"""残響の回帰標本、非同期に届く測定の区別と、表示の拡大・移動を確認する。"""

import numpy as np
import pytest
from PySide6.QtCore import QEvent

from pyrir._decay_models import BandDecay, DecayCurve, DecayFit, NoiseEstimate, ReverberationResult
from pyrir.gui._decay_plot import DecayPlot
from pyrir.gui._plot_area import PlotArea
from pyrir.gui.history import series_style
from tests.test_gui_zoom import _mouse, _wheel


@pytest.fixture
def area(qapp):
    view = PlotArea("残響時間", "plot")
    view.resize(740, 460)
    view.show()
    qapp.processEvents()
    yield view
    view.close()
    view.deleteLater()
    qapp.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def _example(rate=48000, corrected=True, *, band_hz=1000):
    # 1秒で60 dBの直線。末尾に向かって変動する区間平均とは別の量。
    levels = -60 * np.arange(rate) / rate
    levels[rate // 2] = -70
    times = (np.arange(20) + 0.5) / 10
    powers = np.maximum(-60 * times, -60) - 11
    estimate = NoiseEstimate(
        times, powers, 10 ** (-7.1), 1, -60, -11, reason="" if corrected else "雑音が不安定です。"
    )
    fits = (
        DecayFit(20, 1, round(5 * rate / 60), round(25 * rate / 60) + 1, -60, 0),
        DecayFit(30, 1, round(5 * rate / 60), round(35 * rate / 60) + 1, -60, 0),
        DecayFit(60, reason="減衰幅が足りません。"),
    )
    band = BandDecay(band_hz, estimate, DecayCurve(levels, fits, corrected))
    return ReverberationResult(rate, 480, 480 + 2 * rate, (band,))


def _labels(axes):
    return [item.get_text() for item in axes.legend_.get_texts()]


def test_selected_regression_matches_original_samples_and_never_extrapolates(area):
    plot = DecayPlot(area)
    series = [(0, _example(44100)), (1, _example()), (2, _example(corrected=False))]
    plot.draw(series, 1, 1000, 30, diagnostics=False, keep=False)
    area.canvas.draw()
    axes = area.figure.axes[0]
    assert _labels(axes) == ["A", "B", "B T30 回帰", "B 交点", "C 未補正"]
    first, second, fit, crossing, uncorrected = axes.lines
    assert first.get_color() == series_style(0)[1]
    assert second.get_color() == series_style(1)[1]
    assert uncorrected.get_linestyle() == ":"
    assert first.get_xdata()[-1] == 44099 / 44100
    assert len(second.get_xdata()) < 2200
    assert min(second.get_ydata()) == -70
    assert crossing.get_xdata() == [1, 1]
    expected = np.array([5, 35]) / 60
    np.testing.assert_allclose(fit.get_xdata(), expected)
    np.testing.assert_allclose(fit.get_ydata(), [-5, -35])
    assert set(fit.get_xdata()).issubset(second.get_xdata())

    # 計算できないT60にT30を代入しない。未補正のときは仮の交点も残さない。
    plot.draw(series, 0, 1000, 60, diagnostics=False, keep=True)
    assert _labels(area.figure.axes[0]) == ["A", "A 交点", "B", "C 未補正"]
    plot.draw(series, 2, 1000, 30, diagnostics=False, keep=True)
    assert _labels(area.figure.axes[0]) == ["A", "B", "C 未補正"]


def test_zoom_pan_reset_and_change_of_quantity(qapp, monkeypatch, area):
    from pyrir.gui import results_data

    monkeypatch.setattr(results_data, "_DISPLAY_BINS", 16)
    plot = DecayPlot(area)
    series = [(0, _example()), (1, _example(16000))]
    plot.draw(series, 0, 1000, 20, diagnostics=False, keep=False)
    area.canvas.draw()
    axes = area.figure.axes[0]
    home = axes.get_xlim(), axes.get_ylim()
    point = axes.transAxes.transform((0.35, 0.55))
    _wheel(qapp, area.canvas, point, steps=6)
    assert area.reset_zoom.isEnabled() and axes.get_ylim() == home[1]
    assert axes.lines[0].get_xdata()[0] > 0
    assert axes.lines[1].get_xdata()[0] == pytest.approx(5 / 60)
    before = np.ptp(axes.get_xlim())
    _wheel(qapp, area.canvas, point, ctrl=True)
    assert np.ptp(axes.get_xlim()) / before == pytest.approx(
        np.ptp(axes.get_ylim()) / np.ptp(home[1])
    )
    target = axes.transAxes.transform((0.65, 0.48))
    previous = axes.lines[0].get_xdata().copy()
    _mouse(qapp, area.canvas, QEvent.Type.MouseButtonPress, point)
    _mouse(qapp, area.canvas, QEvent.Type.MouseButtonRelease, target)
    assert not np.array_equal(previous, axes.lines[0].get_xdata())
    limits = axes.get_xlim(), axes.get_ylim()
    plot.draw(series, 1, 1000, 30, diagnostics=False, keep=True)
    axes = area.figure.axes[0]
    assert (axes.get_xlim(), axes.get_ylim()) == limits
    area.reset_zoom.click()
    np.testing.assert_allclose((axes.get_xlim(), axes.get_ylim()), home, atol=1e-12, rtol=0)
    assert axes.lines[0].get_xdata()[0] == 0
    _wheel(qapp, area.canvas, point)
    plot.draw(series, 1, 1000, 30, diagnostics=True, keep=True)
    area.canvas.draw()
    axes = area.figure.axes[0]
    assert not area.zoom.active and not area.reset_zoom.isEnabled()
    assert "区間" in axes.get_ylabel()
    points, noise, late, crossing = axes.lines
    assert points.get_color() == series_style(1)[1]
    assert max(points.get_ydata()) == 0
    assert set(noise.get_ydata()) == {-57}
    assert late.get_xdata()[-1] == crossing.get_xdata()[0] == 1
    assert late.get_ydata()[-1] == pytest.approx(-57)
    _wheel(qapp, area.canvas, axes.transAxes.transform((0.6, 0.6)), steps=8)
    assert points.get_xdata()[0] > 0
    area.reset_zoom.click()
    assert points.get_xdata()[0] == pytest.approx(0.05)


def test_empty_missing_focus_and_unusable_band_clear_previous_lines(area):
    plot = DecayPlot(area)
    series = [(0, _example()), (1, _example(corrected=False))]
    plot.draw(series, 1, 1000, 30, diagnostics=True, keep=False)
    assert _labels(area.figure.axes[0])[-1] == "雑音（仮）"
    for selected, diagnostics, band in ((2, True, 1000), (0, False, 125)):
        plot.draw(series, selected, band, 30, diagnostics=diagnostics, keep=True)
        area.canvas.draw()
        axes = area.figure.axes[0]
        assert axes.texts and not axes.lines
        assert not area.zoom.active
    plot.draw([], 0, 1000, 30, diagnostics=False, keep=True)
    assert not area.figure.axes


def test_narrow_canvas_keeps_axis_titles_and_limits_legend_size(qapp, area):
    area.resize(460, 270)
    qapp.processEvents()
    plot = DecayPlot(area)
    series = [(i, _example(corrected=i < 6)) for i in range(8)]
    for diagnostics in (False, True):
        plot.draw(series, 0, 1000, 30, diagnostics=diagnostics, keep=False)
        area.canvas.draw()
        axes = area.figure.axes[0]
        assert len(_labels(axes)) <= 4
        if not diagnostics:
            assert "未補正" in _labels(axes)
            assert len(axes.lines) == 10
        for artist in (axes.xaxis.label, axes.yaxis.label, axes.legend_):
            box = artist.get_window_extent()
            assert area.figure.bbox.contains(box.x0, box.y0)
            assert area.figure.bbox.contains(box.x1, box.y1)
