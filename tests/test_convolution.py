"""FFT畳み込みを独立な有限和と照合し、全長・尺度・失敗経路を検査する。"""

import math
from dataclasses import FrozenInstanceError

import numpy as np
import pytest
from scipy.fft import next_fast_len

from pyrir import convolution
from pyrir.convolution import ConvolutionMemoryError, linear_convolution


def _direct_sum(signal: np.ndarray, kernel: np.ndarray) -> np.ndarray:
    """各出力標本の有限積和。FFTや製品の畳み込みを期待値に使わない。"""
    return np.array(
        [
            math.fsum(
                float(signal[k]) * float(kernel[index - k])
                for k in range(max(0, index - len(kernel) + 1), min(index + 1, len(signal)))
            )
            for index in range(len(signal) + len(kernel) - 1)
        ],
        dtype=np.float64,
    )


@pytest.mark.parametrize("lengths", [(1, 1), (7, 5), (31, 19), (97, 13), (4096, 3)])
def test_fft_convolution_matches_independent_finite_sum(lengths: tuple[int, int]) -> None:
    rng = np.random.default_rng(417)
    signal = rng.standard_normal(lengths[0])
    kernel = rng.standard_normal(lengths[1])
    expected = _direct_sum(signal, kernel)
    result = linear_convolution(signal, kernel)
    scale = np.linalg.norm(signal) * np.linalg.norm(kernel)
    error = float(np.max(np.abs(result.samples - expected))) / scale
    assert error <= 1e-10
    assert result.samples.shape == (sum(lengths) - 1,)
    assert result.fft_length == next_fast_len(sum(lengths) - 1, real=True)
    assert result.fft_length >= result.samples.size
    assert result.estimated_workspace_bytes == (
        64 * result.fft_length + 32 * (sum(lengths) + result.samples.size)
    )


@pytest.mark.parametrize("gain", [0.125, -0.75, 2.0])
def test_signed_gain_and_integer_delay_preserve_scale_and_full_length(gain: float) -> None:
    signal = np.array([0.25, -1.0, 2.0, 0.5])
    kernel = np.zeros(14)
    kernel[13] = gain
    expected = np.concatenate((np.zeros(13), gain * signal))
    result = linear_convolution(signal, kernel)
    np.testing.assert_allclose(result.samples, expected, rtol=0, atol=1e-14)


@pytest.mark.parametrize("dtype", [np.float32, np.float64, ">f4", ">f8"])
def test_output_owns_native_readonly_memory_without_changing_inputs(dtype: object) -> None:
    signal = np.array([0.5, 8, -2, 9, 1.5, 10], dtype=dtype)[::2]
    signal.flags.writeable = False
    kernel = np.array([1.0, -0.5], dtype=dtype)
    before = kernel.copy()
    result = linear_convolution(signal, kernel)
    assert result.samples.dtype == np.dtype(np.float64)
    assert result.samples.dtype.isnative and result.samples.flags.c_contiguous
    assert result.samples.flags.owndata and not result.samples.flags.writeable
    assert not np.shares_memory(result.samples, signal)
    assert not np.shares_memory(result.samples, kernel)
    np.testing.assert_array_equal(signal, [0.5, -2.0, 1.5])
    np.testing.assert_array_equal(kernel, before)
    np.testing.assert_allclose(result.samples, [0.5, -2.25, 2.5, -0.75], atol=1e-14)
    with pytest.raises(FrozenInstanceError):
        result.fft_length = 1
    with pytest.raises(ValueError):
        result.samples[0] = 0


@pytest.mark.parametrize("zero_signal", [True, False])
def test_zero_input_gives_exact_zero_without_fft(
    zero_signal: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    def forbid_fft(*args: object, **kwargs: object) -> None:
        raise AssertionError("FFT must not run for a zero product")

    monkeypatch.setattr(convolution, "rfft", forbid_fft)
    signal = np.zeros(7) if zero_signal else np.full(7, 1e308)
    kernel = np.full(3, 1e308) if zero_signal else np.zeros(3)
    result = linear_convolution(signal, kernel)
    np.testing.assert_array_equal(result.samples, np.zeros(9))
    assert result.fft_length >= 9


def test_budget_is_checked_before_copies_or_fft(monkeypatch: pytest.MonkeyPatch) -> None:
    def forbid_work(*args: object, **kwargs: object) -> None:
        raise AssertionError("float64 copies and FFT must follow the budget check")

    monkeypatch.setattr(convolution, "to_analysis_samples", forbid_work)
    monkeypatch.setattr(convolution, "rfft", forbid_work)
    with pytest.raises(ConvolutionMemoryError) as failure:
        linear_convolution(np.zeros(3), np.zeros(2), memory_budget_bytes=543)
    assert failure.value.estimated_workspace_bytes == 544
    assert failure.value.memory_budget_bytes == 543


def test_exact_budget_is_accepted() -> None:
    result = linear_convolution(
        np.array([1.0, 0.0, 0.0]), np.array([1.0, 2.0]), memory_budget_bytes=544
    )
    np.testing.assert_allclose(result.samples, [1, 2, 0, 0], rtol=0, atol=1e-14)


@pytest.mark.parametrize("budget", [True, 1024.0, "1024", np.inf])
def test_noninteger_budget_rejected(budget: object) -> None:
    with pytest.raises(TypeError, match="memory_budget_bytes"):
        linear_convolution(np.ones(1), np.ones(1), memory_budget_bytes=budget)


@pytest.mark.parametrize("budget", [0, -1])
def test_nonpositive_budget_rejected(budget: int) -> None:
    with pytest.raises(ValueError, match="memory_budget_bytes"):
        linear_convolution(np.ones(1), np.ones(1), memory_budget_bytes=budget)


@pytest.mark.parametrize("side", ["signal", "kernel"])
@pytest.mark.parametrize(
    "bad,exception",
    [
        ([1.0], TypeError),
        (np.array([1], dtype=np.int16), TypeError),
        (np.array([[1.0]]), ValueError),
        (np.array([], dtype=float), ValueError),
        (np.array([np.nan]), ValueError),
        (np.array([np.inf]), ValueError),
    ],
)
def test_array_contract_is_enforced(side: str, bad: object, exception: type[Exception]) -> None:
    inputs = {"signal": np.ones(1), "kernel": np.ones(1)}
    inputs[side] = bad
    with pytest.raises(exception, match=side):
        linear_convolution(**inputs)


@pytest.mark.parametrize("limit", [31, 39])
def test_platform_byte_limit_is_checked_before_copy(
    limit: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    def forbid_copy(*args: object, **kwargs: object) -> None:
        raise AssertionError("array copy attempted beyond platform limits")

    monkeypatch.setattr(convolution, "_MAX_ARRAY_BYTES", limit)
    monkeypatch.setattr(convolution, "to_analysis_samples", forbid_copy)
    with pytest.raises(MemoryError, match="platform array byte limit"):
        linear_convolution(np.ones(3), np.ones(2))


def test_allocator_failure_propagates_without_retry(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = []

    def refuse_fft(values: np.ndarray, *, n: int) -> None:
        calls.append(n)
        raise MemoryError("simulated FFT allocation failure")

    monkeypatch.setattr(convolution, "rfft", refuse_fft)
    with pytest.raises(MemoryError, match="simulated FFT allocation failure"):
        linear_convolution(np.ones(3), np.ones(2))
    assert calls == [4]


@pytest.mark.parametrize(
    "signal,kernel",
    [(np.array([1e308, 1e308]), np.ones(2)), (np.array([1e200]), np.array([1e200]))],
    ids=["fft-overflow", "spectral-product-overflow"],
)
def test_nonfinite_intermediates_are_rejected(signal: np.ndarray, kernel: np.ndarray) -> None:
    with pytest.raises(ValueError, match="convolution"):
        linear_convolution(signal, kernel)


def test_nonfinite_inverse_fft_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(convolution, "irfft", lambda values, *, n: np.full(n, np.nan))
    with pytest.raises(ValueError, match="inverse FFT"):
        linear_convolution(np.ones(3), np.ones(2))
