"""履歴の先読みと、表示中の線・数値表・マウス位置の対応を実際のQtイベントで確認する。"""

import json
from unittest.mock import Mock

import numpy as np
import pytest
from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg
from matplotlib.figure import Figure
from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QMouseEvent, QWheelEvent

from pyrir.gui import results_data
from pyrir.gui._plot_area import PlotArea
from pyrir.gui._zoom import PlotZoom
from pyrir.gui.results_data import read_display, read_result, read_spectrum, visible_series
from pyrir.storage import StorageError
from tests.test_acquisition import setup as setup
from tests.test_gui_results import page as page
from tests.test_measurement import _capture_delayed, _run
from tests.test_measurement import apparatus as apparatus
from tests.test_measurement import saved_calibration as saved_calibration
from tests.test_measurement_repetitions import _audio_inputs


@pytest.fixture
def measurement(monkeypatch, tmp_path, apparatus, saved_calibration):
    _, selected, setup = saved_calibration
    _capture_delayed(monkeypatch, 8)
    return _run(
        tmp_path / "中央",
        apparatus,
        setup=setup.to_dict(),
        calibration_selection=selected,
        wav=False,
    )


def test_display_reads_once_and_restores_samples_omitted_from_the_overview(
    measurement, monkeypatch, tmp_path, apparatus
):
    path = measurement.path
    monkeypatch.setattr(results_data, "_DISPLAY_BINS", 4096)
    full = {**read_result(path)["plots"], **read_spectrum(path)["plots"]}
    monkeypatch.setattr(results_data, "_DISPLAY_BINS", 8)
    expected = read_spectrum(path)
    inspect = Mock(wraps=results_data._inspect_measurement_session)
    fft = Mock(wraps=results_data.frequency_response)
    monkeypatch.setattr(results_data, "_inspect_measurement_session", inspect)
    monkeypatch.setattr(results_data, "frequency_response", fft)
    report = read_display(path)
    for kind, series in expected["plots"].items():
        assert report["plots"][kind] == series
    for key in ("phase_issue", "fft_length", "spacing_hz"):
        assert report[key] == expected[key]
    for array in report["_zoom"].values():
        assert not array.flags.writeable
    for kind in ("raw", "ir", "magnitude", "phase", "phase_corrected"):
        # 省いた点が分かるように、元の格子上の連続10標本を取り出す。
        overview = report["plots"][kind]
        x, y = full[kind]["x"], full[kind]["y"]
        assert len(overview["x"]) < overview["count"] == len(x)
        limits = (x[119], x[128])
        zoomed = visible_series(report, kind, limits)
        assert set(zoomed["x"]) - set(overview["x"])
        pairs = dict(zip(zoomed["x"], zoomed["y"], strict=True))
        assert [pairs[point] for point in x[119:129]] == y[119:129]
        assert visible_series(report, kind, (x[0], x[-1])) is overview
        assert not visible_series(report, kind, (x[-1] + 1, x[-1] + 2))["x"]
    hz = full["phase"]["x"]
    limits = (hz[100], hz[300])
    assert (
        visible_series(report, "phase", limits)["x"]
        == visible_series(report, "phase_corrected", limits)["x"]
    )
    spacing = hz[101] - hz[100]
    gap = (hz[100] + spacing / 4, hz[101] - spacing / 4)
    assert visible_series(report, "phase", gap)["x"] == []
    assert visible_series(report, "magnitude", gap)["x"] == hz[100:102]
    inspect.assert_called_once_with(path)
    fft.assert_called_once()

    # 同じ周波数格子は共有しても、個々の測定値は混ぜない。
    _capture_delayed(monkeypatch, 6)
    other = read_display(_run(tmp_path / "右", apparatus, wav=False).path)
    assert report["_zoom"]["frequency"] is other["_zoom"]["frequency"]
    assert not np.array_equal(report["_zoom"]["ir"], other["_zoom"]["ir"])


@pytest.mark.parametrize("error", [MemoryError(), ValueError("帯域")])
def test_fft_failure_preserves_waveforms_but_invalid_session_never_appears(
    measurement, monkeypatch, tmp_path, apparatus, error
):
    fft = Mock(side_effect=error)
    monkeypatch.setattr(results_data, "frequency_response", fft)
    report = read_display(measurement.path)
    assert report["spectrum_error"]
    assert set(report["_zoom"]) == set(report["plots"]) == {"raw", "ir"}
    level = read_display(_run(tmp_path / "レベル", apparatus, mode="level_check", wav=False).path)
    assert set(level["_zoom"]) == set(level["plots"]) == {"raw"}
    assert "spectrum_error" not in level

    index = measurement.path / "session.json"
    doc = json.loads(index.read_bytes())
    doc["delay_analysis"]["reference"]["median_samples"] += 1
    index.write_text(json.dumps(doc), encoding="utf-8")
    with pytest.raises(StorageError):
        read_display(measurement.path)
    fft.assert_called_once()


def test_repetitions_show_only_the_average_and_identify_both_files(tmp_path, setup, apparatus):
    inputs = _audio_inputs(setup, apparatus)
    x = inputs[0].samples
    periods = np.stack([x, x * 0.5, x * 0.25])
    backend = setup[0]
    backend.blocks = [periods.size]
    backend.input_mutations[0] = lambda data: data.__setitem__((slice(None), 0), periods.ravel())
    run = _run(tmp_path / "反復", inputs, repetitions=3)
    report = read_display(run.path)
    expected = periods.mean(axis=0, dtype=np.float64)
    assert set(report["plots"]) == {"raw", "ir", "magnitude", "phase"}
    assert report["plots"]["raw"]["count"] == x.size
    np.testing.assert_array_equal(report["_zoom"]["raw"], expected)
    files = {
        item["kind"]: run.path / item["path"]
        for item in report["files"]
        if item["path"].endswith(".npy")
    }
    np.testing.assert_array_equal(np.load(files["録音信号（平均前）"]), periods.ravel())
    np.testing.assert_array_equal(np.load(files["録音信号（3回の平均）"]), expected)
    wav = {item["kind"] for item in report["files"] if item["path"].endswith(".wav")}
    assert {"録音信号（平均前）", "録音信号（3回の平均）"} <= wav


@pytest.fixture
def canvas(qapp):
    canvas = FigureCanvasQTAgg(Figure(figsize=(6, 4), layout="constrained"))
    canvas.show()
    qapp.processEvents()
    yield canvas
    canvas.close()
    canvas.deleteLater()
    qapp.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def _position(canvas, xy):
    # Qtは左上が原点の論理ピクセル。Matplotlibの左下基準・物理ピクセルから戻す。
    ratio = canvas.device_pixel_ratio
    return QPointF(xy[0] / ratio, (canvas.figure.bbox.height - xy[1]) / ratio)


def _mouse(qapp, canvas, action, xy, button=Qt.MouseButton.LeftButton):
    position = _position(canvas, xy)
    empty = Qt.MouseButton.NoButton
    event = QMouseEvent(
        action,
        position,
        position,
        empty if action == QEvent.Type.MouseMove else button,
        empty if action == QEvent.Type.MouseButtonRelease else button,
        Qt.KeyboardModifier.NoModifier,
    )
    qapp.sendEvent(canvas, event)
    qapp.processEvents()


def _wheel(qapp, canvas, xy, *, ctrl=False, steps=1):
    position = _position(canvas, xy)
    wheel = QWheelEvent(
        position,
        position,
        QPoint(),
        QPoint(0, steps * 120),
        Qt.MouseButton.NoButton,
        Qt.KeyboardModifier.ControlModifier if ctrl else Qt.KeyboardModifier.NoModifier,
        Qt.ScrollPhase.ScrollUpdate,
        False,
    )
    qapp.sendEvent(canvas, wheel)
    qapp.processEvents()


@pytest.mark.parametrize("kind", ["ir", "magnitude", "phase"])
def test_zoom_holds_cursor_updates_all_series_and_resets(
    monkeypatch, qapp, canvas, measurement, kind
):
    monkeypatch.setattr(results_data, "_DISPLAY_BINS", 8)
    reports = [read_display(measurement.path) for _ in range(3)]
    axes = canvas.figure.subplots()
    if kind != "ir":
        axes.set_xscale("log")
    if kind == "phase":
        axes.set_yticks([-180, -90, 0, 90, 180])
        axes.set_ylim(-185, 185)
    for report, style in zip(reports, ("-", "--", ":"), strict=True):
        series = report["plots"][kind]
        axes.plot(series["x"], series["y"], style)
    styles = [(line.get_color(), line.get_linestyle()) for line in axes.lines]
    zoom = PlotZoom(canvas)
    zoom.bind(axes, kind, reports)
    canvas.draw()
    home = (axes.get_xlim(), axes.get_ylim())
    anchor = axes.transAxes.transform((0.62, 0.31))
    centre = axes.transData.inverted().transform(anchor)
    _wheel(qapp, canvas, (0, 0))
    assert not zoom.active
    _wheel(qapp, canvas, anchor)
    assert zoom.active
    assert axes.get_ylim() == home[1]
    np.testing.assert_allclose(axes.transData.transform(centre), anchor, atol=1e-5, rtol=0)

    def x_span():
        left, right = axes.get_xlim()
        return right - left if kind == "ir" else np.log(right / left)

    span = x_span()
    for _ in range(3):
        _wheel(qapp, canvas, anchor, ctrl=True, steps=2)
    assert x_span() < span
    assert x_span() / span == pytest.approx(np.ptp(axes.get_ylim()) / np.ptp(home[1]))
    np.testing.assert_allclose(axes.transData.transform(centre), anchor, atol=1e-5, rtol=0)
    for report, line in zip(reports, axes.lines, strict=True):
        visible = zoom.series(report, kind)
        assert visible["x"] != report["plots"][kind]["x"]
        np.testing.assert_array_equal(line.get_xdata(), visible["x"])
        np.testing.assert_array_equal(line.get_ydata(), visible["y"])
    assert styles == [(line.get_color(), line.get_linestyle()) for line in axes.lines]

    _wheel(qapp, canvas, anchor, ctrl=True, steps=-6)
    assert x_span() == pytest.approx(span)
    zoom.reset()
    qapp.processEvents()
    assert not zoom.active and (axes.get_xlim(), axes.get_ylim()) == home
    for report, line in zip(reports, axes.lines, strict=True):
        np.testing.assert_array_equal(line.get_xdata(), report["plots"][kind]["x"])


def test_zoom_preserves_zero_amplitude_and_undefined_phase_in_the_table(qapp, canvas):
    x = [1, 2, 3, 4]
    plots = {
        "magnitude": {"x": x, "y": [None, -160.0, -100.0, 0.0], "count": 4},
        "phase": {"x": x, "y": [None, -60.0, 90.0, 20.0], "count": 4},
        "phase_corrected": {"x": x, "y": [None, -45.0, 120.0, 30.0], "count": 4},
    }
    report = {"plots": plots}
    zoom = PlotZoom(canvas)
    phase_limits = None
    for kind, series in plots.items():
        canvas.figure.clear()
        axes = canvas.figure.subplots()
        axes.set_xscale("log")
        (line,) = axes.plot(series["x"], series["y"], ".")
        zoom.bind(axes, kind, [report], keep=True)
        canvas.draw()
        if kind == "phase_corrected":
            assert axes.get_xlim() == phase_limits
        else:
            assert not zoom.active
            _wheel(qapp, canvas, axes.transAxes.transform((0.4, 0.3)))
            phase_limits = axes.get_xlim()
        assert zoom.series(report, kind)["y"][0] is None
        if kind == "magnitude":
            assert line.get_ydata()[:2] == [-120, -120]
            assert zoom.series(report, kind)["y"][1] == -160
        else:
            assert line.get_ydata()[0] is None


@pytest.mark.parametrize("kind", ["raw", "ir", "magnitude", "phase", "phase_corrected"])
def test_left_drag_pans_without_rescaling_and_updates_all_lines_and_table(
    qapp, canvas, measurement, monkeypatch, kind
):
    monkeypatch.setattr(results_data, "_DISPLAY_BINS", 8)
    reports = [read_display(measurement.path) for _ in range(2)]
    axes = canvas.figure.subplots()
    if kind not in ("raw", "ir"):
        axes.set_xscale("log")
    for report in reports:
        points = report["plots"][kind]
        axes.plot(points["x"], points["y"], "." if kind.startswith("phase") else "-")
    zoom = PlotZoom(canvas)
    zoom.bind(axes, kind, reports)
    canvas.draw()
    home = axes.get_xlim(), axes.get_ylim()
    start = axes.transAxes.transform((0.43, 0.62))
    end = axes.transAxes.transform((0.66, 0.33))
    if kind != "raw":
        _wheel(qapp, canvas, start, ctrl=True, steps=3)
    original = [zoom.series(report, kind) for report in reports]
    centre = axes.transData.inverted().transform(start)
    left, right = axes.get_xlim()
    vertical = axes.get_ylim()
    changed = Mock()
    zoom.changed.connect(changed)
    _mouse(qapp, canvas, QEvent.Type.MouseMove, start, Qt.MouseButton.NoButton)
    assert canvas.cursor().shape() == Qt.CursorShape.OpenHandCursor
    _mouse(qapp, canvas, QEvent.Type.MouseButtonPress, start)
    assert canvas.cursor().shape() == Qt.CursorShape.ClosedHandCursor
    _mouse(qapp, canvas, QEvent.Type.MouseMove, (start + end) / 2)
    _mouse(qapp, canvas, QEvent.Type.MouseMove, end)
    assert changed.call_count == 2
    assert zoom.active
    np.testing.assert_allclose(axes.transData.transform(centre), end, atol=1e-4, rtol=0)
    new_left, new_right = axes.get_xlim()
    if kind in ("raw", "ir"):
        assert new_right - new_left == pytest.approx(right - left)
    else:
        assert new_right / new_left == pytest.approx(right / left)
    assert np.ptp(axes.get_ylim()) == pytest.approx(np.ptp(vertical))
    for prev, report, line in zip(original, reports, axes.lines, strict=True):
        moved = zoom.series(report, kind)
        assert moved["x"] != prev["x"]
        assert moved == visible_series(report, kind, axes.get_xlim())
        np.testing.assert_array_equal(line.get_xdata(), moved["x"])
        np.testing.assert_array_equal(line.get_ydata(), moved["y"])
    _mouse(qapp, canvas, QEvent.Type.MouseButtonRelease, end)
    assert changed.call_count == 2
    assert canvas.cursor().shape() == Qt.CursorShape.OpenHandCursor
    _mouse(qapp, canvas, QEvent.Type.MouseMove, start, Qt.MouseButton.NoButton)
    assert axes.get_xlim() == (new_left, new_right)
    zoom.reset()
    assert not zoom.active and (axes.get_xlim(), axes.get_ylim()) == home
    for report in reports:
        assert zoom.series(report, kind) is report["plots"][kind]


def test_spectrogram_uses_logarithmic_y_and_ignores_colorbar(qapp, canvas):
    zoom = PlotZoom(canvas)

    def bind(seconds, keep):
        canvas.figure.clear()
        axes = canvas.figure.subplots()
        axes.set_yscale("log")
        mesh = axes.pcolormesh(
            np.linspace(0, seconds, 11), np.geomspace(20, 20000, 5), np.ones((4, 10))
        )
        bar = canvas.figure.colorbar(mesh, ax=axes)
        home = axes.get_xlim(), axes.get_ylim()
        zoom.bind(axes, "spectrogram", [], keep=keep)
        canvas.draw()
        return axes, bar.ax, home

    axes, bar, home = bind(10, False)
    start = axes.transAxes.transform((0.38, 0.7))
    target = axes.transAxes.transform((0.61, 0.56))
    anchor = axes.transData.inverted().transform(start)
    palette = bar.transAxes.transform((0.5, 0.5))
    changed = Mock()
    zoom.changed.connect(changed)
    _wheel(qapp, canvas, palette, ctrl=True)
    _mouse(qapp, canvas, QEvent.Type.MouseButtonPress, palette)
    _mouse(qapp, canvas, QEvent.Type.MouseMove, start)
    _mouse(qapp, canvas, QEvent.Type.MouseButtonRelease, start)
    assert not zoom.active
    changed.assert_not_called()
    _wheel(qapp, canvas, start)
    assert axes.get_ylim() == home[1]
    before = np.ptp(axes.get_xlim())
    _wheel(qapp, canvas, start, ctrl=True, steps=6)
    assert np.ptp(axes.get_xlim()) / before == pytest.approx(
        np.ptp(np.log(axes.get_ylim())) / np.ptp(np.log(home[1]))
    )
    np.testing.assert_allclose(axes.transData.transform(anchor), start, atol=1e-5, rtol=0)
    # 途中の移動イベントが省かれた場合もボタンを離した位置まで動く。
    hz = axes.get_ylim()
    _mouse(qapp, canvas, QEvent.Type.MouseButtonPress, start)
    _mouse(qapp, canvas, QEvent.Type.MouseButtonRelease, target)
    assert changed.call_count == 3
    np.testing.assert_allclose(axes.transData.transform(anchor), target, atol=1e-5, rtol=0)
    np.testing.assert_allclose(np.log(axes.get_ylim()), np.log(hz) + 0.14 * np.ptp(np.log(hz)))
    assert min(axes.get_ylim()) > 0
    moved = axes.get_xlim(), axes.get_ylim()
    other, _, other_home = bind(15, True)
    assert zoom.active and (other.get_xlim(), other.get_ylim()) == moved
    zoom.reset()
    assert not zoom.active and (other.get_xlim(), other.get_ylim()) == other_home
    assert changed.call_count == 4


def test_click_wrong_button_interruption_and_outside_release_do_not_latch_drag(qapp, canvas):
    axes = canvas.figure.subplots()
    zoom = PlotZoom(canvas)
    zoom.bind(axes, "spectrogram", [])
    canvas.draw()
    start = axes.transAxes.transform((0.35, 0.75))
    end = axes.transAxes.transform((0.7, 0.5))
    _mouse(qapp, canvas, QEvent.Type.MouseButtonPress, start)
    _mouse(qapp, canvas, QEvent.Type.MouseButtonRelease, start)
    # 高DPIの再描画で、同じ位置の軸座標がわずかに変わってもクリックのまま。
    _mouse(qapp, canvas, QEvent.Type.MouseButtonPress, start)
    _mouse(qapp, canvas, QEvent.Type.MouseButtonRelease, start + [1e-10, -1e-10])
    assert not zoom.active
    _mouse(qapp, canvas, QEvent.Type.MouseButtonPress, start, Qt.MouseButton.RightButton)
    _mouse(qapp, canvas, QEvent.Type.MouseMove, end, Qt.MouseButton.RightButton)
    _mouse(qapp, canvas, QEvent.Type.MouseButtonRelease, end, Qt.MouseButton.RightButton)
    assert not zoom.active
    _mouse(qapp, canvas, QEvent.Type.MouseButtonPress, start)
    _mouse(qapp, canvas, QEvent.Type.MouseMove, end, Qt.MouseButton.NoButton)
    assert not zoom.active and canvas.cursor().shape() == Qt.CursorShape.OpenHandCursor
    _mouse(qapp, canvas, QEvent.Type.MouseButtonPress, start)
    _mouse(qapp, canvas, QEvent.Type.MouseMove, end)
    assert zoom.active
    _mouse(qapp, canvas, QEvent.Type.MouseMove, start)
    assert not zoom.active
    _mouse(qapp, canvas, QEvent.Type.MouseButtonRelease, (0, 0))
    assert zoom.active and canvas.cursor().shape() == Qt.CursorShape.ArrowCursor
    after = axes.get_xlim(), axes.get_ylim()
    _mouse(qapp, canvas, QEvent.Type.MouseMove, start, Qt.MouseButton.NoButton)
    assert (axes.get_xlim(), axes.get_ylim()) == after
    _mouse(qapp, canvas, QEvent.Type.MouseButtonPress, start)
    zoom.clear()
    _mouse(qapp, canvas, QEvent.Type.MouseButtonRelease, end)
    assert not zoom.active and canvas.cursor().shape() == Qt.CursorShape.ArrowCursor


def test_drag_tracks_resized_axes_and_rejects_unrepresentable_log_scale(qapp, canvas):
    axes = canvas.figure.subplots()
    axes.set_yscale("log")
    axes.set_ylim(20, 20000)
    zoom = PlotZoom(canvas)
    zoom.bind(axes, "spectrogram", [])
    canvas.draw()
    start = axes.transAxes.transform((0.5, 0.6))
    anchor = axes.transData.inverted().transform(start)
    _mouse(qapp, canvas, QEvent.Type.MouseButtonPress, start)
    # 軸の外へ大きく動かして周波数を表せなくなる場合、横軸だけを動かさない。
    _mouse(qapp, canvas, QEvent.Type.MouseMove, start + [50, 100 * axes.bbox.height])
    assert not zoom.active
    # 注記が折り返すなどして軸の位置や高さが変わっても掴んだ点に追従する。
    canvas.resize(510, 360)
    qapp.processEvents()
    end = axes.transAxes.transform((0.55, 0.3))
    _mouse(qapp, canvas, QEvent.Type.MouseButtonRelease, end)
    np.testing.assert_allclose(axes.transData.transform(anchor), end, atol=1e-5, rtol=0)


@pytest.fixture
def area(qapp):
    view = PlotArea("グラフ", "plot")
    view.resize(900, 480)
    view.show()
    qapp.processEvents()
    yield view
    view.close()
    view.deleteLater()
    qapp.sendPostedEvents(None, QEvent.Type.DeferredDelete)


@pytest.mark.parametrize("kind", ["ir", "magnitude", "spectrogram", "decay"])
def test_toolbar_zoom_tracks_wheel_and_preserves_the_visible_centre(qapp, area, kind):
    assert not area.zoom_in.isEnabled() and not area.zoom_out.isEnabled()
    axes = area.figure.subplots()
    if kind == "magnitude":
        axes.set_xscale("log")
    if kind == "spectrogram":
        axes.set_yscale("log")
    axes.set_xlim(1, 10000)
    axes.set_ylim(20, 20000)
    area.zoom.bind(axes, kind, [])
    area.canvas.draw()
    assert area.zoom_in.isEnabled() and not area.zoom_out.isEnabled()
    assert area.zoom_scale.text() == "×1"
    home = axes.get_xlim(), axes.get_ylim()
    area.zoom_in.click()
    assert area.zoom_scale.text() == "×2"
    expected = (10, 1000) if kind == "magnitude" else (2500.75, 7500.25)
    np.testing.assert_allclose(axes.get_xlim(), expected)
    assert axes.get_ylim() == home[1]
    area.zoom_out.click()
    assert not area.zoom.active and (axes.get_xlim(), axes.get_ylim()) == home
    # ホイールの操作点が中央からずれていても、次のボタン操作では現在の中央を保つ。
    _wheel(qapp, area.canvas, axes.transAxes.transform((0.24, 0.65)), ctrl=True)
    assert area.zoom_scale.text() == "×1.25"
    centre = axes.transData.inverted().transform(axes.transAxes.transform((0.5, 0.5)))
    vertical = axes.get_ylim()
    area.zoom_in.click()
    assert area.zoom_scale.text() == "×2.5" and axes.get_ylim() == vertical
    np.testing.assert_allclose(
        axes.transData.transform(centre), axes.transAxes.transform((0.5, 0.5))
    )
    area.zoom_out.click()
    area.zoom_out.click()
    assert area.zoom_scale.text() == "×1" and not area.zoom_out.isEnabled()
    assert axes.get_ylim() == vertical and area.reset_zoom.isEnabled()
    area.reset_zoom.click()
    assert (axes.get_xlim(), axes.get_ylim()) == home
    area.zoom.clear()
    assert not area.zoom_in.isEnabled() and area.zoom_scale.text() == "—"


def test_toolbar_zoom_respects_waveform_pan_and_gate_drag(qapp, area):
    axes = area.figure.subplots()
    area.zoom.bind(axes, "ir", [])
    area.zoom.set_gate(0.2, 0.6, bounds=(0, 1), step=0.01)
    area.canvas.draw()
    for x in (0.4, 0.6):
        point = axes.transData.transform((x, 0.5))
        _mouse(qapp, area.canvas, QEvent.Type.MouseButtonPress, point)
        area.zoom_in.click()
        assert not area.zoom.active
        _mouse(qapp, area.canvas, QEvent.Type.MouseButtonRelease, point)
    area.zoom_in.click()
    assert area.zoom.active and area.zoom_scale.text() == "×2"


def test_toolbar_zoom_redraws_spectrum_and_table_from_the_same_points(
    page, measurement, monkeypatch
):
    monkeypatch.setattr(results_data, "_DISPLAY_BINS", 8)
    report = read_display(measurement.path)
    page.show_result(report)
    assert page.open_view("magnitude")
    page.graph.zoom_in.click()
    axes = page.figure.axes[0]
    expected = visible_series(report, "magnitude", axes.get_xlim())
    assert expected["x"] != report["plots"]["magnitude"]["x"]
    assert page.points.series == expected
    np.testing.assert_array_equal(axes.lines[0].get_xdata(), expected["x"])
    page.graph.zoom_out.click()
    assert page.points.series == report["plots"]["magnitude"]
