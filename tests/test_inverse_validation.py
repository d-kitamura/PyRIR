"""逆FIR評価を、短い有限列のスカラー和と固定した受入条件で検証する。"""

import math
from dataclasses import replace

import numpy as np
import pytest

from pyrir._inverse_validation import (
    DirectEvaluation,
    ErrorMetrics,
    GridEvaluation,
    PairEvaluation,
    _direct_frequencies,
    evaluate_pair,
)
from pyrir.config import MeasurementConfig


def _config() -> MeasurementConfig:
    return MeasurementConfig(
        sample_rate_hz=64,
        start_frequency_hz=4,
        passband_start_hz=8,
        passband_stop_hz=20,
        stop_frequency_hz=26,
        sweep_duration_s=0.25,
        pre_silence_s=0,
        post_silence_s=0,
        fade_in_s=0,
        fade_out_s=0,
    )


def _scalar_response(values: np.ndarray, frequency: float, fs: float, offset: int = 0) -> complex:
    """FFTも製品の直接DTFTも使わず、短い有限和をfsumで評価する。"""
    angles = [2 * math.pi * frequency * (n - offset) / fs for n in range(len(values))]
    return complex(
        math.fsum(
            float(value) * math.cos(angle) for value, angle in zip(values, angles, strict=True)
        ),
        -math.fsum(
            float(value) * math.sin(angle) for value, angle in zip(values, angles, strict=True)
        ),
    )


def _scalar_band(frequency: float) -> float:
    # 製品のsin²/cos²とは異なる余弦形。境界の数値はこの例の定義値。
    if frequency <= 4 or frequency >= 26:
        return 0.0
    if frequency < 8:
        return (1 - math.cos(math.pi * (frequency - 4) / 4)) / 2
    if frequency <= 20:
        return 1.0
    return (1 + math.cos(math.pi * (frequency - 20) / 6)) / 2


def _oracle_rows(
    x: np.ndarray, small: np.ndarray, large: np.ndarray, frequencies: list[float]
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    rows_small, rows_large, convergence = [], [], []
    for frequency in frequencies:
        spectrum = _scalar_response(x, frequency, 64)
        responses = [
            spectrum * _scalar_response(q, frequency, 64, len(q) // 2) for q in (small, large)
        ]
        band = _scalar_band(frequency)
        power = spectrum.real**2 + spectrum.imag**2
        regularized = band * power / (power + 0.01)
        for rows, response in zip((rows_small, rows_large), responses, strict=True):
            rows.append(
                [abs(response - band), abs(regularized - band), abs(response - regularized)]
            )
        convergence.append(abs(responses[0] - responses[1]))
    return np.array(rows_small), np.array(rows_large), np.array(convergence)


def test_all_grid_and_direct_metrics_match_independent_finite_sums() -> None:
    x = np.array([0.7, -0.1, 0.04])
    small = np.array([0.01, -0.03, 0.0, 0.2, 0.9, -0.1, 0.0, 0.02])
    large = np.zeros(16)
    large[[1, 7, 8, 12, 15]] = [0.03, -0.2, 0.8, 0.04, -0.01]
    actual = evaluate_pair(x, small, large, _config(), 0.01)

    # スカラー和の小配列に対する事前算術予算。受入閾値とは別である。
    tolerance = 2e-13
    for grid in (actual.coarse, actual.fine):
        frequencies = [64 * k / grid.grid_length for k in range(grid.grid_length // 2 + 1)]
        expected_small, expected_large, convergence = _oracle_rows(x, small, large, frequencies)
        np.testing.assert_allclose(
            grid.small.as_tuple(), expected_small.max(axis=0), rtol=0, atol=tolerance
        )
        np.testing.assert_allclose(
            grid.large.as_tuple(), expected_large.max(axis=0), rtol=0, atol=tolerance
        )
        assert abs(grid.convergence_difference - convergence.max()) <= tolerance

    expected_small, expected_large, convergence = _oracle_rows(
        x, small, large, list(actual.direct.frequencies_hz)
    )
    np.testing.assert_allclose(
        [row.as_tuple() for row in actual.direct.small], expected_small, rtol=0, atol=tolerance
    )
    np.testing.assert_allclose(
        [row.as_tuple() for row in actual.direct.large], expected_large, rtol=0, atol=tolerance
    )
    np.testing.assert_allclose(
        actual.direct.convergence_differences, convergence, rtol=0, atol=tolerance
    )
    for before, after, difference in (
        (actual.coarse.small, actual.fine.small, actual.small_refinement),
        (actual.coarse.large, actual.fine.large, actual.large_refinement),
    ):
        np.testing.assert_array_equal(
            difference.as_tuple(), np.abs(np.array(before.as_tuple()) - after.as_tuple())
        )
    assert not actual.passed


def test_shifted_unit_impulses_have_identical_dephased_response() -> None:
    x = np.array([1.0])
    small, large = np.zeros(8), np.zeros(16)
    small[4], large[8] = 1.0, 1.0
    actual = evaluate_pair(x, small, large, _config(), 0.01)
    assert actual.coarse.convergence_difference < 2e-15
    assert actual.fine.convergence_difference < 2e-15
    assert actual.direct.convergence_difference == 0
    # DC/帯域外でK=1,B=0。そこでの差を欠落させず、最大総誤差は1。
    assert abs(actual.coarse.small.total_complex_error - 1) < 2e-15
    assert abs(actual.fine.large.total_complex_error - 1) < 2e-15


def test_default_direct_frequencies_are_fixed_and_edges_retained() -> None:
    expected = [20, 25, 18000, 20000, 20.137, 24.891, 25.117, 997.123, 17999.731, 19997.113]
    np.testing.assert_array_equal(_direct_frequencies(MeasurementConfig(), 2**24), expected)
    # 同じ帯域なら、サンプルレートだけの変更で検証点を変えない。
    changed = MeasurementConfig(sample_rate_hz=96000)
    np.testing.assert_array_equal(_direct_frequencies(changed, 2**25), expected)


def test_other_band_bin_coincidences_shift_using_coarse_grid() -> None:
    config = replace(
        _config(),
        sample_rate_hz=2048,
        start_frequency_hz=20,
        passband_start_hz=120,
        passband_stop_hz=800,
        stop_frequency_hz=900,
    )
    actual = _direct_frequencies(config, 2048)  # 1Hz間隔、移動量0.137Hz。
    expected = [20, 120, 800, 900, 23.137, 117.137, 803.137, 897.137, 126.8, 371.6, 793.2]
    np.testing.assert_allclose(actual, expected, rtol=0, atol=2e-13)
    assert np.all(actual[4:] != np.round(actual[4:]))


def _accepted_report() -> PairEvaluation:
    metrics = ErrorMetrics(1e-6, 1e-8, 1e-6)
    zero = ErrorMetrics(0, 0, 0)
    return PairEvaluation(
        GridEvaluation(64, metrics, metrics, 1e-6),
        GridEvaluation(128, metrics, metrics, 1e-6),
        DirectEvaluation((4.0, 8.0), (metrics, metrics), (metrics, metrics), (1e-6, 1e-6)),
        zero,
        zero,
    )


@pytest.mark.parametrize(
    "field,values,label",
    [
        ("total_complex_error", (1e-4, math.nextafter(1e-4, math.inf)), "total_complex_error"),
        ("regularization_bias", (1e-5, math.nextafter(1e-5, math.inf)), "regularization_bias"),
        ("finite_fir_error", (8e-5, math.nextafter(8e-5, math.inf)), "finite_fir_error"),
    ],
)
def test_each_direct_metric_has_its_own_inclusive_limit(
    field: str, values: tuple[float, float], label: str
) -> None:
    report = _accepted_report()
    for value, should_pass in zip(values, (True, False), strict=True):
        changed = replace(report.direct.large[1], **{field: value})
        direct = replace(report.direct, large=(report.direct.large[0], changed))
        result = replace(report, direct=direct)
        assert result.passed is should_pass
        if not should_pass:
            assert any(f"direct large {label}" in reason for reason in result.failure_reasons)


@pytest.mark.parametrize("location", ["coarse", "fine", "direct"])
def test_convergence_is_required_on_both_grids_and_direct_points(location: str) -> None:
    report = _accepted_report()
    value = math.nextafter(1e-5, math.inf)
    if location == "direct":
        changed = replace(report.direct, convergence_differences=(0.0, value))
    else:
        changed = replace(getattr(report, location), convergence_difference=value)
    result = replace(report, **{location: changed})
    assert not result.passed
    assert any(f"{location} convergence_difference" in reason for reason in result.failure_reasons)


@pytest.mark.parametrize("location", ["small_refinement", "large_refinement"])
def test_grid_refinement_checks_each_metric_for_both_candidates(location: str) -> None:
    report = _accepted_report()
    for index in range(3):
        values = [0.0, 0.0, 0.0]
        values[index] = math.nextafter(1e-6, math.inf)
        result = replace(report, **{location: ErrorMetrics(*values)})
        assert not result.passed
        assert any("grid_refinement" in reason for reason in result.failure_reasons)


@pytest.mark.parametrize("location", ["small_refinement", "large_refinement"])
def test_bias_refinement_failure_does_not_mean_absolute_bias_failure(location: str) -> None:
    report = _accepted_report()
    changed = ErrorMetrics(0.0, 2e-6, 0.0)
    result = replace(report, **{location: changed})
    assert not result.passed
    assert any("grid_refinement regularization_bias" in reason for reason in result.failure_reasons)
    assert not result.regularization_bias_failed


@pytest.mark.parametrize("location", ["coarse", "fine", "direct"])
@pytest.mark.parametrize("candidate", ["small", "large"])
def test_absolute_bias_failure_is_typed_and_checks_all_evaluations(
    location: str, candidate: str
) -> None:
    report = _accepted_report()
    for value, expected in (
        (1e-5, False),
        (math.nextafter(1e-5, math.inf), True),
        (math.nan, True),
        (math.inf, True),
    ):
        block = getattr(report, location)
        if location == "direct":
            points = getattr(block, candidate)
            changed = (points[0], replace(points[1], regularization_bias=value))
        else:
            changed = replace(getattr(block, candidate), regularization_bias=value)
        block = replace(block, **{candidate: changed})
        result = replace(report, **{location: block})
        assert result.regularization_bias_failed is expected


def test_nonfinite_metric_is_not_mistaken_for_a_pass() -> None:
    report = _accepted_report()
    bad = replace(report.fine.small, total_complex_error=math.nan)
    result = replace(report, fine=replace(report.fine, small=bad))
    assert not result.passed
    assert "nan" in result.failure_reasons[0]


def test_nonfinite_later_direct_point_is_not_hidden_by_maximum() -> None:
    report = _accepted_report()
    bad = replace(report.direct.small[1], total_complex_error=math.nan)
    direct = replace(report.direct, small=(report.direct.small[0], bad))
    result = replace(report, direct=direct)
    assert not result.passed
    direct = replace(report.direct, convergence_differences=(0.0, math.nan))
    assert not replace(report, direct=direct).passed


def test_nonfinite_spectral_computation_is_rejected() -> None:
    x = np.array([math.nan])
    with pytest.raises(ValueError, match="nonfinite"):
        evaluate_pair(x, np.ones(8), np.ones(16), _config(), 0.01)
