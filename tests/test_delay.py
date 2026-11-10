"""主ピーク時刻を、連続帯域積分の独立な真値・既知系から検証する。

理想波形は帯域関数の解析積分で作り、製品sinc補間やFFT位相シフトから
期待値を作らない。P1.4の位置誤差1e-3、格子／記録長差1e-5、倍率・並進
不変性1e-8標本を実行前の基準とする。雑音例へ無雑音精度を要求しない。
"""

import math
from dataclasses import FrozenInstanceError, replace
from types import SimpleNamespace

import numpy as np
import pytest
from scipy.integrate import quad
from scipy.optimize import brentq

from pyrir import delay as delay_module
from pyrir.config import DelayConfig, MeasurementConfig
from pyrir.delay import DelayMemoryError, PeakDelayEstimate, estimate_peak_delay
from pyrir.excitation import generate_excitation
from pyrir.inverse import ImpulseResponse, design_inverse, estimate_impulse_response
from pyrir.windowing import prepare_impulse_response

_DELAY_ERROR_SAMPLES = 1e-3
_REFINEMENT_ERROR_SAMPLES = 1e-5
_INVARIANCE_ERROR_SAMPLES = 1e-8
_INTEGRAL_ERROR = 1e-11
_COMPACT_FS = 1024.0
_COMPACT_BAND = (32.0, 64.0, 400.0, 450.0)
_COMPACT_HALF_LENGTH = 2048


@pytest.fixture(scope="module")
def source() -> ImpulseResponse:
    """実際の小さい製品逆設計。人工波形試験ではその容器の使用を明記する。"""
    config = MeasurementConfig(
        sample_rate_hz=_COMPACT_FS,
        start_frequency_hz=32,
        passband_start_hz=64,
        passband_stop_hz=400,
        stop_frequency_hz=450,
        sweep_duration_s=256 / _COMPACT_FS,
        pre_silence_s=8 / _COMPACT_FS,
        post_silence_s=16 / _COMPACT_FS,
        fade_in_s=2 / _COMPACT_FS,
        fade_out_s=2 / _COMPACT_FS,
    )
    output = generate_excitation(config)
    design = design_inverse(output, config, recording_samples=output.size + 80)
    return estimate_impulse_response(output, design)


def _integral(low: float, high: float, time: np.ndarray) -> np.ndarray:
    """区間の複素指数積分。連続なsincの極限を使い、特異時刻も扱う。"""
    width = high - low
    return width * np.sinc(width * time) * np.exp(1j * math.pi * (low + high) * time)


def _cosine_integral(low: float, high: float, time: np.ndarray) -> np.ndarray:
    width = high - low
    shift = 1 / (2 * width)
    factor = np.exp(-1j * math.pi * low / width)
    return 0.5 * (
        factor * _integral(low, high, time + shift)
        + factor.conjugate() * _integral(low, high, time - shift)
    )


def _ideal_kernel(time, band=_COMPACT_BAND, sample_rate=_COMPACT_FS) -> np.ndarray:
    """2∫B(fsν)cos(2πνt)dνの閉形式。Bは正の帯域幅を持つ実偶非負関数。"""
    time = np.asarray(time, dtype=np.float64)
    low, start, stop, high = np.asarray(band) / sample_rate
    rising = (_integral(low, start, time) - _cosine_integral(low, start, time)) / 2
    plateau = _integral(start, stop, time)
    falling = (_integral(stop, high, time) + _cosine_integral(stop, high, time)) / 2
    return 2 * (rising + plateau + falling).real


def _quadrature(time: float, *, derivative=False, band=_COMPACT_BAND, fs=_COMPACT_FS) -> float:
    """閉形式と独立な区分的sin²/cos²帯域の重み付き求積。"""
    low, start, stop, high = np.asarray(band) / fs
    pieces = (
        (low, start, lambda f: math.sin(math.pi * (f - low) / (2 * (start - low))) ** 2),
        (start, stop, lambda f: 1.0),
        (stop, high, lambda f: math.cos(math.pi * (f - stop) / (2 * (high - stop))) ** 2),
    )
    result = 0.0
    for first, last, mask in pieces:
        if derivative:

            def function(f, mask=mask):
                return f * mask(f)

        else:
            function = mask
        integral, error = quad(
            function,
            first,
            last,
            weight="sin" if derivative else "cos",
            wvar=2 * math.pi * time,
            epsabs=1e-13,
            epsrel=1e-13,
        )
        assert error <= _INTEGRAL_ERROR
        result += integral
    return (-4 * math.pi if derivative else 2) * result


def _tail_bounds(half_length: int, band=_COMPACT_BAND, fs=_COMPACT_FS) -> tuple:
    """P1.4の独立導出: 純粋な理想核の有限sinc尾部とピーク位置の上界。"""
    low, start, stop, high = np.asarray(band) / fs
    constant = ((start - low) ** -2 + (high - stop) ** -2) / (2 * math.pi)
    distance = half_length - 0.5
    epsilon0 = 4 * constant / (3 * math.pi * distance**3)
    epsilon1 = 4 * constant / (3 * distance**3) + 2 * constant / (math.pi * distance**4)
    epsilon2 = (
        4 * math.pi * constant / (3 * distance**3)
        + 4 * constant / distance**4
        + 32 * constant / (5 * math.pi * distance**5)
    )
    value_lower = 2 * (stop - start) * math.cos(math.pi * high)
    curvature_lower = math.cos(math.pi * high) * (8 * math.pi**2 / 3) * (stop**3 - start**3)
    return epsilon0, epsilon1, epsilon2, value_lower, curvature_lower


def _artificial(source, samples, *, offset=None, measurement=None) -> ImpulseResponse:
    """有限列を容器へ注入。逆処理から得た値だと装わず、推定器だけを検査する。"""
    values = np.array(samples, dtype=np.float64, copy=True)
    values.flags.writeable = False
    design = source.design
    if offset is not None:
        design = replace(design, offset_samples=offset)
    if measurement is not None:
        design = replace(design, measurement_config=measurement)
    return replace(source, samples=values, design=design)


def _ideal_source(source, delay, gain=1.0, half_length=_COMPACT_HALF_LENGTH):
    center = round(delay)
    lags = np.arange(center - half_length, center + half_length + 1, dtype=np.float64)
    return _artificial(source, gain * _ideal_kernel(lags - delay), offset=half_length - center)


def _search(source, start=-32.0, stop=80.0) -> DelayConfig:
    return DelayConfig(
        search_start_s=start / source.sample_rate_hz, search_stop_s=stop / source.sample_rate_hz
    )


def _sparse(source, taps: dict[int, float], half_length=64):
    samples = np.zeros(2 * half_length + 1, dtype=np.float64)
    for lag, value in taps.items():
        samples[lag + half_length] = value
    return _artificial(source, samples, offset=half_length)


def _assert_success(result: PeakDelayEstimate) -> None:
    assert result.status == "success", result.reason
    assert result.lag_samples is not None
    assert result.delay_s is not None
    assert result.grid_difference_samples <= _REFINEMENT_ERROR_SAMPLES
    assert result.delay_s == result.lag_samples / result.source.sample_rate_hz
    assert result.method_version == "finite-sinc-main-peak-v1"
    assert result.lag_samples == result.integer_lag_samples + result.fractional_offset_samples


@pytest.mark.parametrize("time", [0.0, 0.5, 13.25, 100.75, 4999.5])
def test_independent_kernel_closed_form_matches_quadrature(time):
    assert float(_ideal_kernel(time)) == pytest.approx(
        _quadrature(time), rel=0, abs=_INTEGRAL_ERROR
    )


def test_compact_ideal_fixture_has_declared_tail_position_bound():
    epsilon0, epsilon1, epsilon2, value_lower, curvature = _tail_bounds(_COMPACT_HALF_LENGTH)
    assert epsilon0 < value_lower
    assert epsilon2 < curvature
    assert epsilon1 < curvature / 2
    assert epsilon1 / curvature <= _REFINEMENT_ERROR_SAMPLES


@pytest.mark.parametrize("delay", [-13.75, -0.5, 0.0, 13.0, 13.25, 13.5, 13.75])
@pytest.mark.parametrize("gain", [0.125, -0.75, 1.0, 2.0])
def test_analytic_fractional_peak_keeps_signed_gain_and_original_origin(source, delay, gain):
    artificial = _ideal_source(source, delay, gain)
    before = artificial.samples.copy()
    result = estimate_peak_delay(artificial, _search(artificial))
    _assert_success(result)
    assert result.lag_samples == pytest.approx(delay, rel=0, abs=_DELAY_ERROR_SAMPLES)
    assert np.sign(result.peak_value) == np.sign(gain)
    assert result.source is artificial
    np.testing.assert_array_equal(artificial.samples, before)
    if abs(delay % 1) == 0.5:
        assert result.tied_sample_count == 2


@pytest.mark.parametrize("gain", [1e-200, 0.125, -0.75, 2.0, 1e200])
def test_estimated_position_is_invariant_to_nonzero_scale(source, gain):
    reference = estimate_peak_delay(_ideal_source(source, 13.25), _search(source))
    scaled = estimate_peak_delay(_ideal_source(source, 13.25, gain), _search(source))
    _assert_success(reference)
    _assert_success(scaled)
    assert scaled.lag_samples == pytest.approx(
        reference.lag_samples, rel=0, abs=_INVARIANCE_ERROR_SAMPLES
    )
    assert scaled.peak_value == pytest.approx(reference.peak_value * gain, rel=1e-12, abs=0)


def test_integer_translation_and_record_length_refinement(source):
    original = estimate_peak_delay(_ideal_source(source, 13.25), _search(source))
    shifted = estimate_peak_delay(_ideal_source(source, 40.25), _search(source))
    extended = estimate_peak_delay(_ideal_source(source, 13.25, half_length=4096), _search(source))
    for result in (original, shifted, extended):
        _assert_success(result)
    assert shifted.lag_samples - original.lag_samples == pytest.approx(
        27.0, rel=0, abs=_INVARIANCE_ERROR_SAMPLES
    )
    assert extended.lag_samples == pytest.approx(
        original.lag_samples, rel=0, abs=_REFINEMENT_ERROR_SAMPLES
    )


@pytest.mark.parametrize("delay", [13.25, 13.5, 13.75])
def test_original_48khz_band_has_bounded_tail_and_correct_fractional_peak(source, delay):
    config = MeasurementConfig()
    band = (20.0, 25.0, 18000.0, 20000.0)
    half_length = 32768
    epsilon0, epsilon1, epsilon2, value_lower, curvature = _tail_bounds(half_length, band, 48000)
    assert epsilon0 < value_lower and epsilon2 < curvature and epsilon1 < curvature / 2
    assert epsilon1 / curvature <= _REFINEMENT_ERROR_SAMPLES
    center = round(delay)
    lags = np.arange(center - half_length, center + half_length + 1)
    values = _ideal_kernel(lags - delay, band, 48000)
    artificial = _artificial(source, values, offset=half_length - center, measurement=config)
    result = estimate_peak_delay(artificial, _search(artificial))
    _assert_success(result)
    assert result.lag_samples == pytest.approx(delay, rel=0, abs=_DELAY_ERROR_SAMPLES)


@pytest.mark.parametrize("gain, delay", [(0.5, 13), (-0.75, 37)])
def test_excitation_recording_inverse_pipeline_keeps_integer_delay_and_presilence(
    source, gain, delay
):
    # 既存の前無音8標本を含む実xを直接遅らせる。D・前無音の二重除去を検出する。
    recording = np.pad(gain * source.design.excitation, (delay, 0))
    estimated = estimate_impulse_response(recording, source.design)
    result = estimate_peak_delay(estimated, _search(estimated))
    _assert_success(result)
    assert result.lag_samples == pytest.approx(delay, rel=0, abs=_DELAY_ERROR_SAMPLES)
    np.testing.assert_array_equal(result.source.recording, recording)


@pytest.mark.parametrize(
    "taps, bracket", [({13: 1.0, 61: 1.4}, (60.5, 61.5)), ({13: 1.0, 14: 0.35}, (12.5, 14.5))]
)
def test_path_filter_peak_matches_independent_continuous_integral(source, taps, bracket):
    lags = np.arange(-2048, 2049, dtype=np.float64)
    values = sum(gain * _ideal_kernel(lags - lag) for lag, gain in taps.items())
    artificial = _artificial(source, values, offset=2048)
    result = estimate_peak_delay(artificial, _search(artificial))
    _assert_success(result)

    def derivative(time):
        return math.fsum(
            gain * _quadrature(time - lag, derivative=True) for lag, gain in taps.items()
        )

    reference = brentq(derivative, *bracket, xtol=1e-12)
    assert result.lag_samples == pytest.approx(reference, rel=0, abs=_DELAY_ERROR_SAMPLES)
    assert abs(result.lag_samples - 13.0) > 0.01
    if 61 in taps:
        assert result.lag_samples > 60.5
        assert any(candidate.lag_samples == 13 for candidate in result.candidates)


@pytest.mark.parametrize("seed", [0, 1, 2])
@pytest.mark.parametrize("noise_std_db", [-80.0, -40.0])
def test_small_noise_changes_peak_without_claiming_signal_detection(source, seed, noise_std_db):
    clean = _ideal_source(source, 13.25)
    rng = np.random.default_rng(seed)
    # dBは清浄IRの最大標本に対する雑音標準偏差。録音前SNRとは異なる。
    sigma = 10 ** (noise_std_db / 20) * np.max(np.abs(clean.samples))
    noisy = _artificial(clean, clean.samples + rng.normal(0, sigma, clean.samples.size))
    result = estimate_peak_delay(noisy, _search(noisy))
    _assert_success(result)
    # この限定例は主ローブの近傍に留まることだけを要求する。1e-3をSNR基準にしない。
    assert abs(result.lag_samples - 13.25) < 0.5
    assert result.lag_samples != 13.25
    assert result.source is noisy


@pytest.mark.parametrize(
    "taps, expected",
    [
        ({}, "zero_search_signal"),
        ({0: 1, 1: 1, 2: 1}, "flat_peak"),
        ({0: 1, 10: -1}, "separated_equal_peaks"),
        ({-32: 1}, "search_boundary"),
        ({32: 1}, "search_boundary"),
    ],
)
def test_undefined_cases_do_not_return_successful_zero(source, taps, expected):
    artificial = _sparse(source, taps)
    result = estimate_peak_delay(artificial, _search(artificial, -32, 32))
    assert result.status == expected
    assert result.reason
    assert result.lag_samples is None
    assert result.delay_s is None
    assert result.source is artificial


def test_adjacent_equal_samples_retain_half_sample_peak(source):
    artificial = _sparse(source, {0: -0.5, 1: -0.5})
    result = estimate_peak_delay(artificial, _search(artificial, -16, 16))
    _assert_success(result)
    assert result.lag_samples == pytest.approx(0.5, rel=0, abs=_INVARIANCE_ERROR_SAMPLES)
    assert result.tied_sample_count == 2


@pytest.mark.parametrize("start, stop", [(0.25, 0.75), (200.0, 250.0), (-250.0, -200.0)])
def test_no_usable_search_samples_is_explicit_failure(source, start, stop):
    artificial = _sparse(source, {0: 1})
    result = estimate_peak_delay(artificial, _search(artificial, start, stop))
    assert result.status == "insufficient_search_interval"
    assert result.lag_samples is None
    assert result.delay_s is None


def test_fractional_search_bounds_are_preserved_without_integer_rounding(source):
    artificial = _ideal_source(source, 13.25)
    settings = _search(artificial, 10.2, 15.7)
    result = estimate_peak_delay(artificial, settings)
    _assert_success(result)
    assert result.config is settings
    assert result.search_start_lag_samples == 10.2
    assert result.search_stop_lag_samples == 15.7
    assert result.lag_samples == pytest.approx(13.25, rel=0, abs=_DELAY_ERROR_SAMPLES)


@pytest.mark.parametrize("start, stop", [(13.1, 15.5), (10.5, 13.1)])
def test_fractional_range_does_not_adopt_peak_outside_requested_range(source, start, stop):
    artificial = _ideal_source(source, 13.25)
    result = estimate_peak_delay(artificial, _search(artificial, start, stop))
    assert result.status in {
        "search_boundary",
        "interpolation_boundary",
        "insufficient_search_interval",
    }
    assert result.lag_samples is None


def test_effective_range_is_recorded_when_requested_range_exceeds_ir(source):
    artificial = _sparse(source, {0: 1})
    result = estimate_peak_delay(artificial, _search(artificial, -1000, 1000))
    _assert_success(result)
    assert result.search_start_lag_samples == -64
    assert result.search_stop_lag_samples == 64
    assert result.config.search_start_s == -1000 / artificial.sample_rate_hz


@pytest.mark.parametrize("lag", [-64, 64])
def test_array_endpoint_peak_is_not_adopted(source, lag):
    artificial = _sparse(source, {lag: 1})
    result = estimate_peak_delay(artificial, _search(artificial, -1000, 1000))
    assert result.status == "search_boundary"
    assert result.lag_samples is None


@pytest.mark.parametrize("bad", [np.nan, np.inf, -np.inf])
def test_nonfinite_ir_is_rejected(source, bad):
    samples = source.samples.copy()
    samples[0] = bad
    artificial = replace(source, samples=samples)
    with pytest.raises(ValueError):
        estimate_peak_delay(artificial)


@pytest.mark.parametrize(
    "samples, error",
    [
        (np.array([], dtype=float), ValueError),
        (np.array([[0.0, 1.0]]), ValueError),
        (np.array([0, 1, 0]), TypeError),
    ],
)
def test_invalid_ir_array_is_rejected(source, samples, error):
    with pytest.raises(error):
        estimate_peak_delay(replace(source, samples=samples))


def test_only_original_ir_and_delay_config_are_accepted(source):
    with pytest.raises(TypeError):
        estimate_peak_delay(prepare_impulse_response(source))
    with pytest.raises(TypeError):
        estimate_peak_delay(source, {"search_start_s": 0})


def test_memory_limit_stops_without_mutating_source(source):
    design = replace(
        source.design, inverse_config=replace(source.design.inverse_config, memory_budget_bytes=1)
    )
    limited = replace(source, design=design)
    before = limited.samples.copy()
    with pytest.raises(DelayMemoryError) as failure:
        estimate_peak_delay(limited, _search(limited))
    assert failure.value.estimated_workspace_bytes > failure.value.memory_budget_bytes == 1
    np.testing.assert_array_equal(limited.samples, before)


def test_result_is_frozen_and_candidates_preserve_signed_diagnostics(source):
    artificial = _sparse(source, {0: -1, 12: 0.25})
    result = estimate_peak_delay(artificial, _search(artificial, -32, 32))
    _assert_success(result)
    with pytest.raises(FrozenInstanceError):
        result.lag_samples = 0
    assert isinstance(result.candidates, tuple)
    assert len(result.candidates) <= 8
    second = next(candidate for candidate in result.candidates if candidate.lag_samples == 12)
    assert second.value == 0.25
    assert second.relative_magnitude == 0.25
    assert second.distance_from_selected_samples == 12


def test_default_range_is_recorded_and_uses_the_unshifted_ir(source):
    result = estimate_peak_delay(source)
    _assert_success(result)
    assert result.config == DelayConfig()
    assert result.lag_samples == pytest.approx(0.0, rel=0, abs=_DELAY_ERROR_SAMPLES)


def test_all_ir_coefficients_contribute_even_outside_search_interval(source):
    artificial = _sparse(source, {0: 1.0, 1500: 0.5}, half_length=2048)
    result = estimate_peak_delay(artificial, _search(artificial, -16, 16))
    _assert_success(result)

    def derivative(time):
        # 2タップのsinc導関数を直接評価し、製品のparity式・全列求和を使わない。
        def sinc_derivative(value):
            if value == 0:
                return 0.0
            angle = math.pi * value
            return (angle * math.cos(angle) - math.sin(angle)) / (math.pi * value**2)

        return sinc_derivative(time) + 0.5 * sinc_derivative(time - 1500)

    reference = brentq(derivative, -0.05, 0.05, xtol=1e-12)
    assert result.lag_samples == pytest.approx(reference, rel=0, abs=_INVARIANCE_ERROR_SAMPLES)
    assert abs(result.lag_samples) > 1e-5  # 遠方係数を切り捨てた0標本とは区別できる。


@pytest.mark.parametrize(
    "epsilon_count, expected", [(32, "separated_equal_peaks"), (128, "success")]
)
def test_tie_rule_uses_fixed_roundoff_width_not_noise_threshold(source, epsilon_count, expected):
    artificial = _sparse(source, {0: 1.0, 10: 1.0 - epsilon_count * np.finfo(float).eps})
    result = estimate_peak_delay(artificial, _search(artificial, -32, 32))
    assert result.status == expected
    if expected == "success":
        _assert_success(result)
    else:
        assert result.lag_samples is None


@pytest.mark.parametrize("taps", [{0: 1e308, 20: 1e-308}, {0: 1.6e308, 1: 1.6e308}])
def test_unrepresentable_scaled_or_restored_values_are_not_silently_used(source, taps):
    artificial = _sparse(source, taps)
    result = estimate_peak_delay(artificial, _search(artificial, -32, 32))
    assert result.status == "numerical_failure"
    assert result.lag_samples is None
    assert result.delay_s is None


def test_failed_local_optimizer_preserves_a_failure_record(source, monkeypatch):
    artificial = _sparse(source, {0: 1})
    monkeypatch.setattr(
        delay_module,
        "minimize_scalar",
        lambda *args, **kwargs: SimpleNamespace(success=False, fun=-1.0, x=0.0),
    )
    result = estimate_peak_delay(artificial, _search(artificial, -16, 16))
    assert result.status == "optimizer_failed"
    assert result.integer_lag_samples == 0
    assert result.lag_samples is None
    assert result.candidates


def test_nonconvergent_stationary_point_preserves_a_failure_record(source, monkeypatch):
    artificial = _sparse(source, {0: 1})
    monkeypatch.setattr(
        delay_module,
        "brentq",
        lambda *args, **kwargs: (0.0, SimpleNamespace(converged=False)),
    )
    result = estimate_peak_delay(artificial, _search(artificial, -16, 16))
    assert result.status == "stationary_point_not_converged"
    assert result.lag_samples is None
    assert result.candidates
