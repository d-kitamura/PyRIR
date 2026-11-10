"""診断図の座標・尺度・欠損表示と、明示した場合だけのファイル出力。

画素の一致を要求せず、Figureが持つ描画データを確認する。数値推定の
妥当性は別試験で扱い、ここでは描画が元データを変えないことを検証する。
"""

import os
import subprocess
import sys
from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest
from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.figure import Figure

from pyrir.analysis import FrequencyResponse, frequency_response
from pyrir.config import IRWindowConfig, MeasurementConfig
from pyrir.excitation import generate_excitation
from pyrir.inverse import ImpulseResponse, design_inverse, estimate_impulse_response
from pyrir.plotting import plot_frequency_response, plot_time_response
from pyrir.windowing import IRView, prepare_impulse_response


@pytest.fixture(scope="module")
def source() -> ImpulseResponse:
    config = MeasurementConfig(
        sample_rate_hz=1024,
        start_frequency_hz=32,
        passband_start_hz=64,
        passband_stop_hz=400,
        stop_frequency_hz=450,
        sweep_duration_s=256 / 1024,
        pre_silence_s=0,
        post_silence_s=0,
        fade_in_s=2 / 1024,
        fade_out_s=2 / 1024,
    )
    output = generate_excitation(config)
    design = design_inverse(output, config, recording_samples=output.size)
    return estimate_impulse_response(output, design)


@pytest.fixture
def view(source: ImpulseResponse) -> IRView:
    return prepare_impulse_response(
        source, IRWindowConfig(start_lag_samples=-8, stop_lag_samples=16)
    )


@pytest.fixture
def spectrum(view: IRView) -> FrequencyResponse:
    return frequency_response(view)


def test_time_plot_preserves_original_time_and_amplitude(source: ImpulseResponse) -> None:
    view = prepare_impulse_response(source)
    samples_before = view.samples.copy()
    times_before = view.times_s.copy()
    figure = plot_time_response(view)
    assert isinstance(figure, Figure)
    assert len(figure.axes) == 1
    axes = figure.axes[0]
    assert len(axes.lines) == 1
    np.testing.assert_array_equal(axes.lines[0].get_xdata(), view.times_s)
    np.testing.assert_array_equal(axes.lines[0].get_ydata(), view.samples)
    assert axes.lines[0].get_xdata()[0] < 0
    assert axes.get_xlabel() == "Time relative to analysis origin [s]"
    assert axes.get_ylabel() == "Relative IR coefficient"
    assert axes.get_title() == "Full unprocessed IR"
    np.testing.assert_array_equal(view.samples, samples_before)
    np.testing.assert_array_equal(view.times_s, times_before)


def test_derived_time_plot_keeps_crop_coordinates_and_labels_processing(view: IRView) -> None:
    figure = plot_time_response(view)
    axes = figure.axes[0]
    assert "Derived IR" in axes.get_title()
    assert "cropped/windowed" in axes.get_title()
    np.testing.assert_array_equal(axes.lines[0].get_xdata(), np.arange(-8, 16) / 1024)
    np.testing.assert_array_equal(axes.lines[0].get_ydata(), view.samples)


def test_frequency_plot_uses_passband_and_preserves_phase_gaps(
    spectrum: FrequencyResponse,
) -> None:
    # 描画専用の境界ケース。数値コアを再計算せず、受け取った欠損マスクが
    # Figureの線にそのまま伝わることだけを確認する。
    phase = spectrum.phase_rad.copy()
    defined = spectrum.phase_defined.copy()
    band_indices = np.flatnonzero(spectrum.passband_mask)
    assert band_indices.size >= 3
    missing = band_indices[1]
    defined[missing] = False
    phase[missing] = 1.25  # マスクfalseならこの有限値も線でつながない。
    input_spectrum = replace(spectrum, phase_rad=phase, phase_defined=defined)
    figure = plot_frequency_response(input_spectrum)
    magnitude_axes, phase_axes = figure.axes
    expected_frequency = spectrum.frequencies_hz[spectrum.passband_mask]
    np.testing.assert_array_equal(magnitude_axes.lines[0].get_xdata(), expected_frequency)
    np.testing.assert_array_equal(phase_axes.lines[0].get_xdata(), expected_frequency)
    plotted_phase = phase_axes.lines[0].get_ydata()
    assert np.isnan(plotted_phase[1])
    retained = defined[spectrum.passband_mask]
    np.testing.assert_array_equal(plotted_phase[retained], phase[spectrum.passband_mask][retained])
    assert magnitude_axes.get_xscale() == phase_axes.get_xscale() == "log"
    assert magnitude_axes.get_ylabel() == "Magnitude [dB re 1]"
    assert phase_axes.get_ylabel() == "Wrapped phase [rad]"
    assert phase_axes.get_xlabel() == "Frequency [Hz]"
    assert "dBFS" not in magnitude_axes.get_ylabel()
    assert "SPL" not in magnitude_axes.get_ylabel()
    assert phase[missing] == 1.25
    assert not defined[missing]


def test_display_floor_changes_only_plotted_magnitude(spectrum: FrequencyResponse) -> None:
    magnitude = spectrum.magnitude_db.copy()
    indices = np.flatnonzero(spectrum.passband_mask)
    magnitude[indices[:3]] = [-np.inf, -140.0, 6.0]
    magnitude.setflags(write=False)
    input_spectrum = replace(spectrum, magnitude_db=magnitude)
    original_complex = spectrum.values.copy()
    original_phase = spectrum.phase_rad.copy()
    figure = plot_frequency_response(input_spectrum, db_floor=-80)
    plotted = figure.axes[0].lines[0].get_ydata()
    np.testing.assert_array_equal(plotted[:3], [-80, -80, 6])
    assert "display floor -80 dB" in figure.axes[0].get_title()
    assert np.isneginf(input_spectrum.magnitude_db[indices[0]])
    assert input_spectrum.magnitude_db[indices[1]] == -140
    np.testing.assert_array_equal(spectrum.values, original_complex)
    np.testing.assert_array_equal(spectrum.phase_rad, original_phase)


def test_all_zero_response_has_finite_display_floor_and_no_phase(view: IRView) -> None:
    zero_view = replace(view, samples=np.zeros_like(view.samples))
    response = frequency_response(zero_view)
    assert np.all(np.isneginf(response.magnitude_db))
    figure = plot_frequency_response(response)
    magnitude_axes, phase_axes = figure.axes
    assert np.all(magnitude_axes.lines[0].get_ydata() == -120)
    assert np.all(np.isnan(phase_axes.lines[0].get_ydata()))
    assert np.all(np.isneginf(response.magnitude_db))


def test_empty_passband_is_explicit(spectrum: FrequencyResponse) -> None:
    empty = replace(spectrum, passband_mask=np.zeros_like(spectrum.passband_mask))
    with pytest.raises(ValueError, match="no FFT frequency samples lie in the passband"):
        plot_frequency_response(empty)


@pytest.mark.parametrize("invalid", [True, "-80", None, 1 + 0j])
def test_display_floor_rejects_non_real_values(
    spectrum: FrequencyResponse, invalid: object
) -> None:
    with pytest.raises(TypeError):
        plot_frequency_response(spectrum, db_floor=invalid)


@pytest.mark.parametrize("invalid", [np.inf, -np.inf, np.nan])
def test_display_floor_requires_finite_value(spectrum: FrequencyResponse, invalid: float) -> None:
    with pytest.raises(ValueError):
        plot_frequency_response(spectrum, db_floor=invalid)


def test_plot_input_types_are_explicit() -> None:
    with pytest.raises(TypeError):
        plot_time_response(np.zeros(2))
    with pytest.raises(TypeError):
        plot_frequency_response(np.zeros(2))


@pytest.mark.parametrize("plot", ["time", "frequency"])
def test_explicit_png_and_svg_export_without_automatic_files(
    view: IRView, spectrum: FrequencyResponse, tmp_path: Path, plot: str
) -> None:
    figure = plot_time_response(view) if plot == "time" else plot_frequency_response(spectrum)
    assert list(tmp_path.iterdir()) == []
    # 図の生成はGUI managerを作らない。テストが明示的にAggを接続して描画する。
    assert figure.canvas.manager is None
    FigureCanvasAgg(figure).draw()
    png = tmp_path / f"{plot}.png"
    svg = tmp_path / f"{plot}.svg"
    figure.savefig(png, dpi=100)
    figure.savefig(svg)
    assert png.read_bytes().startswith(b"\x89PNG\r\n\x1a\n")
    assert "<svg" in svg.read_text()
    assert figure.canvas.manager is None


def test_core_import_does_not_require_or_load_matplotlib(tmp_path: Path) -> None:
    code = """
import sys
import pyrir.analysis
import pyrir.windowing
assert not any(name == 'matplotlib' or name.startswith('matplotlib.') for name in sys.modules)
"""
    subprocess.run(
        [sys.executable, "-I", "-c", code], cwd=tmp_path, check=True, env=os.environ.copy()
    )


def test_missing_optional_dependency_has_installation_guidance(tmp_path: Path) -> None:
    code = """
import importlib.abc
import sys
class MissingMatplotlib(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path, target=None):
        if fullname == 'matplotlib':
            raise ModuleNotFoundError("simulated optional dependency absence", name='matplotlib')
sys.meta_path.insert(0, MissingMatplotlib())
try:
    import pyrir.plotting
except ImportError as error:
    assert 'pyrir[plot]' in str(error)
else:
    raise AssertionError('missing optional Matplotlib was not detected')
"""
    subprocess.run(
        [sys.executable, "-I", "-c", code], cwd=tmp_path, check=True, env=os.environ.copy()
    )
