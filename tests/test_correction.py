"""校正による座標・位相の変更を、既知ラグと独立な複素指数で確認する。

遅延推定自体はtest_delayで検査する。本書の既知タップ・遅延は、実際の
小さい逆設計を持つ結果容器へ明示注入し、補正の代数・原データ保持を分離する。
小配列の複素値許容差は事前に2e-14、秒軸は2e-17とする。実機精度ではない。
"""

import math
from dataclasses import FrozenInstanceError, replace
from fractions import Fraction

import numpy as np
import pytest
from matplotlib.backends.backend_agg import FigureCanvasAgg

from pyrir.analysis import frequency_response
from pyrir.calibration import AcquisitionContext, LoopbackTrial, summarize_loopback
from pyrir.config import IRWindowConfig, MeasurementConfig, SpectrumConfig
from pyrir.correction import (
    CorrectedFrequencyResponse,
    CorrectionError,
    CorrectionMemoryError,
    DelayCorrection,
    apply_delay_correction,
    correct_frequency_response,
)
from pyrir.delay import PeakDelayEstimate, estimate_peak_delay
from pyrir.excitation import generate_excitation
from pyrir.inverse import design_inverse, estimate_impulse_response
from pyrir.plotting import plot_frequency_response, plot_time_response
from pyrir.windowing import prepare_impulse_response

_COMPLEX_ABSOLUTE_TOLERANCE = 2e-14
_SECONDS_ABSOLUTE_TOLERANCE = 2e-17
_CONFIGURATION = (
    ("os", "synthetic-os"),
    ("driver", "synthetic-driver"),
    ("driver_version", "1"),
    ("audio_library", "synthetic-audio-api"),
    ("audio_library_version", "1"),
    ("host_api", "synthetic-host"),
    ("host_mode", "exclusive"),
    ("device", "one-synthetic-interface"),
    ("input_channel", "0"),
    ("output_channel", "0"),
    ("buffer", "128 frames"),
    ("lifecycle", "open/start/stop/close each trial"),
    ("clock", "declared common synthetic clock"),
    ("conversion", "none"),
)
_PATH = (
    ("input_mode", "line"),
    ("input_gain", "0 dB"),
    ("output_gain", "0 dB"),
    ("dsp", "none"),
)


@pytest.fixture(scope="module")
def base_estimate() -> PeakDelayEstimate:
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
    original = estimate_impulse_response(output, design)
    result = estimate_peak_delay(original)
    assert result.status == "success"
    return result


def _known_estimate(base: PeakDelayEstimate, lag: float) -> PeakDelayEstimate:
    """代数検査用の既知値。推定器や実測の精度をこの注入で保証しない。"""
    integer = round(lag)
    return replace(
        base,
        lag_samples=lag,
        delay_s=lag / base.source.sample_rate_hz,
        integer_lag_samples=integer,
        fractional_offset_samples=lag - integer,
    )


def _context(stream: str = "acoustic") -> AcquisitionContext:
    return AcquisitionContext(
        block_id="correction-block",
        stream_id=stream,
        configuration=_CONFIGURATION,
        path=_PATH,
        restart_verified=False,
    )


def _calibration(base: PeakDelayEstimate, lag: float = 12.25):
    trials = tuple(
        LoopbackTrial(
            trial_id=f"loop-trial-{index}",
            estimate=_known_estimate(base, lag),
            context=_context(f"loop-stream-{index}"),
            acquisition_status="valid",
        )
        for index in range(5)
    )
    return summarize_loopback(trials, calibration_id="synthetic-calibration", version=1)


def _known_view(base: PeakDelayEstimate, taps: dict[int, float], *, budget: int | None = None):
    """原IRと既知Dを持つ容器へ、ラグを明示した人工タップを置く。"""
    samples = np.zeros_like(base.source.samples)
    for lag, gain in taps.items():
        samples[lag + base.source.offset_samples] = gain
    samples.setflags(write=False)
    source = replace(base.source, samples=samples)
    view = prepare_impulse_response(
        source, IRWindowConfig(start_lag_samples=-8, stop_lag_samples=16)
    )
    if budget is not None:
        design = replace(
            source.design,
            inverse_config=replace(source.design.inverse_config, memory_budget_bytes=budget),
        )
        source = replace(source, design=design)
        view = replace(view, source=source)
    estimate = _known_estimate(replace(base, source=source), 5.0)
    return view, estimate


@pytest.mark.parametrize("calibration_lag", [-12.25, 0.0, 12.25])
def test_coordinate_correction_preserves_signed_fractional_difference_and_originals(
    base_estimate, calibration_lag
):
    view, estimate = _known_view(base_estimate, {5: 0.75})
    calibration = _calibration(base_estimate, calibration_lag)
    original_times = view.times_s.copy()
    original_samples = view.samples.copy()
    original_recording = estimate.source.recording.copy()
    correction = apply_delay_correction(view, estimate, calibration, _context())

    assert isinstance(correction, DelayCorrection)
    expected_times = np.array([(lag - calibration_lag) / 1024 for lag in range(-8, 16)])
    np.testing.assert_allclose(
        correction.times_s, expected_times, rtol=0, atol=_SECONDS_ABSOLUTE_TOLERANCE
    )
    assert correction.residual_delay_samples == 5.0 - calibration_lag
    assert correction.residual_delay_s == (5.0 - calibration_lag) / 1024
    assert correction.correction_samples == calibration_lag
    assert correction.correction_seconds == calibration_lag / 1024
    assert correction.samples is view.samples
    assert correction.view is view
    assert correction.estimate is estimate
    assert correction.calibration is calibration
    assert correction.calibration.provisional is True
    assert correction.compatibility.can_apply is True
    assert correction.estimated_workspace_bytes == 32 * view.samples.size
    assert not correction.times_s.flags.writeable
    assert not np.shares_memory(correction.times_s, view.times_s)
    np.testing.assert_array_equal(view.times_s, original_times)
    np.testing.assert_array_equal(view.samples, original_samples)
    np.testing.assert_array_equal(estimate.source.recording, original_recording)


@pytest.mark.parametrize("fft_length", [32, 33])
@pytest.mark.parametrize("calibration_lag", [-12.25, 0.0, 12.25])
def test_phase_sign_and_gain_match_known_impulse_on_cropped_original_axis(
    base_estimate, fft_length, calibration_lag
):
    view, estimate = _known_view(base_estimate, {5: -0.75})
    original = frequency_response(view, SpectrumConfig(fft_length=fft_length))
    original_values = original.values.copy()
    original_phase = original.phase_rad.copy()
    correction = apply_delay_correction(
        view, estimate, _calibration(base_estimate, calibration_lag), _context()
    )
    result = correct_frequency_response(original, correction)
    # 期待値は元の計算結果へ位相を掛けず、既知の絶対ラグから直接作る。
    expected = np.array(
        [
            -0.75
            * complex(
                math.cos(math.tau * frequency * (5 - calibration_lag) / 1024),
                -math.sin(math.tau * frequency * (5 - calibration_lag) / 1024),
            )
            for frequency in original.frequencies_hz
        ]
    )
    assert isinstance(result, CorrectedFrequencyResponse)
    np.testing.assert_allclose(result.values, expected, rtol=0, atol=_COMPLEX_ABSOLUTE_TOLERANCE)
    np.testing.assert_allclose(
        np.exp(1j * result.phase_rad), expected / 0.75, rtol=0, atol=_COMPLEX_ABSOLUTE_TOLERANCE
    )
    np.testing.assert_allclose(np.abs(result.values), 0.75, rtol=0, atol=3e-16)
    assert result.magnitude_db is original.magnitude_db
    assert result.frequencies_hz is original.frequencies_hz
    assert result.phase_defined is original.phase_defined
    assert result.passband_mask is original.passband_mask
    assert result.response is original
    assert result.correction is correction
    assert result.estimated_workspace_bytes == 128 * original.values.size
    assert not result.values.flags.writeable
    assert not result.phase_rad.flags.writeable
    np.testing.assert_array_equal(original.values, original_values)
    np.testing.assert_array_equal(original.phase_rad, original_phase)


@pytest.mark.parametrize("calibration_lag", [2**40 + 0.125, -(2**40 + 0.125)])
def test_large_integer_phase_uses_exact_grid_periodicity(base_estimate, calibration_lag):
    view, estimate = _known_view(base_estimate, {5: 0.75})
    original = frequency_response(view, SpectrumConfig(fft_length=33))
    correction = apply_delay_correction(
        view, estimate, _calibration(base_estimate, calibration_lag), _context()
    )
    result = correct_frequency_response(original, correction)
    # 巨大な角度を三角関数へ渡さず、Fractionの厳密な有理数で周期を除く独立解。
    residual = Fraction(5) - Fraction(calibration_lag)
    cycles = [Fraction(index, 33) * residual % 1 for index in range(original.values.size)]
    expected = np.array(
        [0.75 * complex(math.cos(math.tau * c), -math.sin(math.tau * c)) for c in cycles]
    )
    np.testing.assert_allclose(result.values, expected, rtol=0, atol=_COMPLEX_ABSOLUTE_TOLERANCE)


def test_zero_and_threshold_masks_remain_undefined_after_phase_correction(base_estimate):
    view, estimate = _known_view(base_estimate, {0: 1.0, 1: -1.0})
    original = frequency_response(view, SpectrumConfig(fft_length=32, phase_min_magnitude=0.5))
    assert original.values[0] == 0
    assert np.isneginf(original.magnitude_db[0])
    correction = apply_delay_correction(view, estimate, _calibration(base_estimate), _context())
    result = correct_frequency_response(original, correction)
    assert result.values[0] == 0
    assert np.isneginf(result.magnitude_db[0])
    assert np.all(np.isnan(result.phase_rad[~original.phase_defined]))
    assert np.all(np.isfinite(result.phase_rad[original.phase_defined]))
    np.testing.assert_array_equal(result.phase_defined, original.phase_defined)
    np.testing.assert_array_equal(result.magnitude_db, original.magnitude_db)
    figure = plot_frequency_response(result)
    plotted_phase = figure.axes[1].lines[0].get_ydata()
    np.testing.assert_array_equal(plotted_phase, result.phase_rad[result.passband_mask])
    assert np.any(np.isnan(plotted_phase))


def test_real_product_estimates_combine_to_known_integer_path_difference(base_estimate):
    """容器への値注入をせず、既知の二経路から全APIを通して差を確認する。"""
    design = base_estimate.source.design
    # 同じ実励振・全録音長を使う。後余白64標本の中へ整数遅延を配置する。
    loop_recording = np.pad(design.excitation, (13, 51))
    acoustic_recording = np.pad(0.75 * design.excitation, (37, 27))
    loop_source = estimate_impulse_response(loop_recording, design)
    acoustic_source = estimate_impulse_response(acoustic_recording, design)
    loop_estimate = estimate_peak_delay(loop_source)
    acoustic_estimate = estimate_peak_delay(acoustic_source)
    assert loop_estimate.status == acoustic_estimate.status == "success"
    # 同じ無雑音合成例を5つの模擬stream履歴へ置く。実機の5回取得ではない。
    trials = tuple(
        LoopbackTrial(
            trial_id=f"pipeline-loop-{index}",
            estimate=loop_estimate,
            context=_context(f"pipeline-loop-stream-{index}"),
            acquisition_status="valid",
        )
        for index in range(5)
    )
    calibration = summarize_loopback(trials, calibration_id="pipeline-calibration", version=1)
    view = prepare_impulse_response(acoustic_source)
    correction = apply_delay_correction(view, acoustic_estimate, calibration, _context())
    assert correction.residual_delay_samples == pytest.approx(24.0, rel=0, abs=1e-8)
    assert correction.residual_delay_s == pytest.approx(24 / 1024, rel=0, abs=1e-8 / 1024)
    assert correction.samples is view.samples
    np.testing.assert_array_equal(acoustic_source.recording, acoustic_recording)
    assert calibration.provisional is True


def test_context_mismatch_exposes_compatibility_and_keeps_original(base_estimate):
    view, estimate = _known_view(base_estimate, {5: 0.75})
    calibration = _calibration(base_estimate)
    with pytest.raises(CorrectionError) as error:
        apply_delay_correction(
            view, estimate, calibration, replace(_context(), block_id="different-block")
        )
    assert error.value.compatibility is not None
    assert error.value.compatibility.can_apply is False
    assert error.value.compatibility.reasons
    assert view.samples[13] == 0.75


def test_equal_but_distinct_original_source_is_rejected(base_estimate):
    view, estimate = _known_view(base_estimate, {5: 0.75})
    other = replace(estimate, source=replace(estimate.source))
    with pytest.raises(CorrectionError, match="same original"):
        apply_delay_correction(view, other, _calibration(base_estimate), _context())


def test_unsuccessful_estimate_does_not_become_successful_zero_correction(base_estimate):
    view, estimate = _known_view(base_estimate, {5: 0.75})
    failed = replace(estimate, status="flat_peak", lag_samples=None, delay_s=None)
    with pytest.raises(CorrectionError):
        apply_delay_correction(view, failed, _calibration(base_estimate), _context())


def test_phase_requires_same_view_and_cannot_be_applied_twice(base_estimate):
    view, estimate = _known_view(base_estimate, {5: 0.75})
    response = frequency_response(view, SpectrumConfig(fft_length=32))
    correction = apply_delay_correction(view, estimate, _calibration(base_estimate), _context())
    with pytest.raises(CorrectionError, match="same IRView"):
        correct_frequency_response(replace(response, view=replace(view)), correction)
    corrected = correct_frequency_response(response, correction)
    with pytest.raises(TypeError):
        correct_frequency_response(corrected, correction)
    with pytest.raises(TypeError):
        apply_delay_correction(correction, estimate, _calibration(base_estimate), _context())


def test_coordinate_budget_is_checked_at_exact_required_boundary(base_estimate):
    required = 32 * 24
    calibration = _calibration(base_estimate)
    for budget in (required - 1, required):
        view, estimate = _known_view(base_estimate, {5: 0.75}, budget=budget)
        if budget < required:
            with pytest.raises(CorrectionMemoryError) as error:
                apply_delay_correction(view, estimate, calibration, _context())
            assert error.value.estimated_workspace_bytes == required
            assert error.value.memory_budget_bytes == budget
        else:
            result = apply_delay_correction(view, estimate, calibration, _context())
            assert result.estimated_workspace_bytes == required


def test_frequency_budget_is_checked_before_phase_work(base_estimate):
    original_view, _ = _known_view(base_estimate, {5: 0.75})
    original_response = frequency_response(original_view, SpectrumConfig(fft_length=32))
    required = 128 * original_response.values.size
    calibration = _calibration(base_estimate)
    for budget in (required - 1, required):
        view, estimate = _known_view(base_estimate, {5: 0.75}, budget=budget)
        correction = apply_delay_correction(view, estimate, calibration, _context())
        response = replace(original_response, view=view)
        if budget < required:
            with pytest.raises(CorrectionMemoryError) as error:
                correct_frequency_response(response, correction)
            assert error.value.estimated_workspace_bytes == required
            assert error.value.memory_budget_bytes == budget
        else:
            result = correct_frequency_response(response, correction)
            assert result.estimated_workspace_bytes == required


def test_results_are_frozen_and_returning_to_original_does_not_accumulate_rounding(base_estimate):
    view, estimate = _known_view(base_estimate, {5: 0.75})
    response = frequency_response(view, SpectrumConfig(fft_length=32))
    correction = apply_delay_correction(view, estimate, _calibration(base_estimate), _context())
    corrected = correct_frequency_response(response, correction)
    with pytest.raises(FrozenInstanceError):
        correction.residual_delay_samples = 0
    with pytest.raises(FrozenInstanceError):
        corrected.values = np.array([0j])
    assert corrected.response is response
    assert correction.view is view
    np.testing.assert_array_equal(view.times_s, np.arange(-8, 16) / 1024)


def test_plot_wrappers_use_corrected_coordinates_and_show_provisional_status(base_estimate):
    view, estimate = _known_view(base_estimate, {5: 0.75})
    response = frequency_response(view, SpectrumConfig(fft_length=32))
    correction = apply_delay_correction(view, estimate, _calibration(base_estimate), _context())
    corrected = correct_frequency_response(response, correction)
    time_figure = plot_time_response(correction)
    frequency_figure = plot_frequency_response(corrected)
    np.testing.assert_array_equal(time_figure.axes[0].lines[0].get_xdata(), correction.times_s)
    np.testing.assert_array_equal(time_figure.axes[0].lines[0].get_ydata(), view.samples)
    band = response.passband_mask
    np.testing.assert_array_equal(
        frequency_figure.axes[1].lines[0].get_ydata(), corrected.phase_rad[band]
    )
    assert "provisional" in time_figure.axes[0].get_title().lower()
    assert "provisional" in frequency_figure.axes[0].get_title().lower()
    FigureCanvasAgg(time_figure).draw()
    FigureCanvasAgg(frequency_figure).draw()
