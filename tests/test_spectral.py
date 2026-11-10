"""有限和・既知帯域値でFFT規約と逆FIR候補を独立に検証する。"""

import math
from dataclasses import replace

import numpy as np
import pytest
from scipy import fft

from pyrir import _spectral
from pyrir.config import MeasurementConfig


def _config() -> MeasurementConfig:
    return MeasurementConfig(
        sample_rate_hz=16,
        start_frequency_hz=1,
        passband_start_hz=2,
        passband_stop_hz=4,
        stop_frequency_hz=6,
        sweep_duration_s=0.5,
        pre_silence_s=0,
        post_silence_s=0,
        fade_in_s=0,
        fade_out_s=0,
    )


def _eight_point_sum(values: np.ndarray, *, inverse: bool = False) -> np.ndarray:
    """8乗根を明示したDFT。FFT・一般の複素指数関数を期待値に使わない。"""
    diagonal = math.sqrt(0.5)
    roots = [
        1 + 0j,
        diagonal - 1j * diagonal,
        -1j,
        -diagonal - 1j * diagonal,
        -1 + 0j,
        -diagonal + 1j * diagonal,
        1j,
        diagonal + 1j * diagonal,
    ]
    result = []
    for k in range(8):
        terms = [
            value * (roots[(-k * n) % 8] if inverse else roots[(k * n) % 8])
            for n, value in enumerate(values)
        ]
        value = complex(
            math.fsum(term.real for term in terms), math.fsum(term.imag for term in terms)
        )
        result.append(value / 8 if inverse else value)
    return np.array(result, dtype=np.complex128)


def test_eight_point_fft_and_ifft_against_explicit_roots() -> None:
    values = np.array([0.125, -0.75, 2.0, 0.0, -0.03, 0.7, -1.0, 0.25])
    expected_dft = _eight_point_sum(values)
    forward_error = np.max(np.abs(fft.fft(values) - expected_dft))
    assert forward_error / max(1.0, np.max(np.abs(expected_dft))) <= 1e-14
    expected_inverse = _eight_point_sum(expected_dft, inverse=True)
    inverse_error = np.max(np.abs(fft.ifft(expected_dft) - expected_inverse))
    assert inverse_error / max(1.0, np.max(np.abs(expected_inverse))) <= 1e-14
    np.testing.assert_allclose(expected_inverse.real, values, atol=1e-14, rtol=0)


def test_band_edges_transition_midpoints_and_evenness() -> None:
    frequencies = np.array([0, 1, 1.5, 2, 3, 4, 5, 6, 8], dtype=np.float64)
    expected = np.array([0, 0, 0.5, 1, 1, 1, 0.5, 0, 0])
    band = _spectral.target_band(frequencies, _config())
    np.testing.assert_allclose(band, expected, atol=2e-16, rtol=0)
    np.testing.assert_array_equal(_spectral.target_band(-frequencies, _config()), band)
    assert band.dtype == np.float64
    assert np.all((0 <= band) & (band <= 1))


def test_candidate_against_independent_dft_and_inverse_sum() -> None:
    x = np.array([0.0, 0.25, -0.5, 0.75, 0.1, -0.2, 0.4, 0.0])
    regularization = 0.03
    spectrum = _eight_point_sum(x)
    # fs=16, M=8の周波数は0,2,4,6,-8,-6,-4,-2 Hz。
    # Bはこの設定なら厳密に以下の0/1になり、製品の帯域関数は使わない。
    band = np.array([0, 1, 1, 0, 0, 0, 1, 1])
    inverse_spectrum = band * spectrum.conjugate() / (np.abs(spectrum) ** 2 + regularization)
    unshifted = _eight_point_sum(inverse_spectrum, inverse=True).real
    expected = np.array([unshifted[(index - 4) % 8] for index in range(8)])
    candidate = _spectral.design_candidate(x, _config(), regularization, 8)
    np.testing.assert_allclose(candidate.coefficients, expected, atol=1e-14, rtol=0)
    assert candidate.coefficients.shape == (8,)
    assert candidate.coefficients.dtype == np.float64
    assert candidate.coefficients.flags.owndata
    assert candidate.imaginary_residual_ratio <= 1e-14


def test_candidate_keeps_design_length_with_zero_padding() -> None:
    x = np.array([1.0, 0.5])
    result = _spectral.design_candidate(x, _config(), 1e-6, 32)
    assert result.coefficients.shape == (32,)
    assert np.all(np.isfinite(result.coefficients))
    assert result.imaginary_residual_ratio <= 1e-12
    # sum(q)=Q[0]=0。DCを後処理で消したのではなくB(0)=0による。
    assert abs(math.fsum(result.coefficients)) <= 1e-14


def test_dtft_at_design_bins_against_explicit_roots() -> None:
    x = np.array([0.3, -0.7, 0.0, 1.0, -0.25, 0.6, 0.0, 0.1])
    frequencies = np.arange(8, dtype=np.float64)
    expected = _eight_point_sum(x)
    actual = _spectral.direct_dtft(x, frequencies, 8)
    assert np.max(np.abs(actual - expected)) / max(1.0, np.max(np.abs(expected))) <= 1e-14


def test_dtft_nonbin_points_and_origin_with_explicit_two_taps(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # 複数ブロックに分割しても同じ有限和になることを、既知2タップで確認。
    monkeypatch.setattr(_spectral, "_DTFT_BLOCK_SIZE", 3)
    x = np.zeros(11)
    x[2] = 0.8
    x[9] = -0.2
    frequencies = np.array([0.0, 0.137, 1.319, 3.773, 4.0])
    expected = np.array(
        [
            0.8 - 0.2 * complex(math.cos(math.tau * f * 7 / 8), -math.sin(math.tau * f * 7 / 8))
            for f in frequencies
        ]
    )
    actual = _spectral.direct_dtft(x, frequencies, 8, origin_samples=2)
    np.testing.assert_allclose(actual, expected, atol=1e-14, rtol=0)


def test_candidate_rejects_nonfinite_arithmetic() -> None:
    with pytest.raises(ValueError, match="float64|finite"):
        _spectral.design_candidate(np.array([1e308, 1e308]), _config(), 0.1, 8)


@pytest.mark.parametrize("regularization", [0.0, -1.0, math.inf, math.nan])
def test_candidate_rejects_invalid_regularization(regularization: float) -> None:
    with pytest.raises(ValueError, match="regularization_lambda"):
        _spectral.design_candidate(np.array([1.0]), _config(), regularization, 8)


def test_candidate_rejects_imaginary_residual(monkeypatch: pytest.MonkeyPatch) -> None:
    def nonhermitian_inverse(*args: object, **kwargs: object) -> np.ndarray:
        return np.full(8, 1 + 0.01j)

    monkeypatch.setattr(_spectral.fft, "ifft", nonhermitian_inverse)
    with pytest.raises(ValueError, match="imaginary residual"):
        _spectral.design_candidate(np.array([1.0]), _config(), 0.1, 8)


def test_candidate_has_no_extra_sample_rate_scale() -> None:
    x = np.array([0.25, -0.5, 0.125, 0.75])
    first = _spectral.design_candidate(x, _config(), 0.001, 16)
    doubled = replace(
        _config(),
        sample_rate_hz=32,
        start_frequency_hz=2,
        passband_start_hz=4,
        passband_stop_hz=8,
        stop_frequency_hz=12,
    )
    second = _spectral.design_candidate(x, doubled, 0.001, 16)
    np.testing.assert_array_equal(first.coefficients, second.coefficients)
