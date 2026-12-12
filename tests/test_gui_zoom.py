"""履歴の先読みと、表示中の線・数値表・マウス位置の対応を実際のQtイベントで確認する。"""

import json
from unittest.mock import Mock

import numpy as np
import pytest
from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg
from matplotlib.figure import Figure
from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QWheelEvent

from pyrir.gui import results_data
from pyrir.gui._zoom import PlotZoom
from pyrir.gui.results_data import read_display, read_result, read_spectrum, visible_series
from pyrir.storage import StorageError
from tests.test_acquisition import setup as setup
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


def _wheel(qapp, canvas, xy, *, ctrl=False, steps=1):
    # Qtは左上が原点の論理ピクセル。Matplotlibの左下基準・物理ピクセルから戻す。
    ratio = canvas.device_pixel_ratio
    position = QPointF(xy[0] / ratio, (canvas.figure.bbox.height - xy[1]) / ratio)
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
