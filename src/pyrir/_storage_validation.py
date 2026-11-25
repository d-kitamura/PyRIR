"""保存値の分野上の整合を検査する。解析の再実行や保存値の修復はしない。

型・添字・非有限の分類は厳密に検査する。軽量な式の丸め許容値は、試験に
先立ち次のように固定する（εはfloat64機械精度）。点ごとの式は64ε×演算
尺度、ノルム・和は256ε×(1+ceil(log2 N))×尺度、位相は64επ、dBは
128ε×max(1,|dB|)。零付近には最小subnormalの8倍だけを加える。
物理精度・逆設計の受入基準をファイル整合性の許容値へ流用しない。
"""

from __future__ import annotations

import math
from collections.abc import Callable, Iterator, Mapping

import numpy as np

from pyrir._inverse_validation import _direct_frequencies
from pyrir._storage_models import AnalysisRun, OperationFailure, Recording, StoredExcitation
from pyrir.analysis import FrequencyResponse
from pyrir.calibration import (
    LEGACY_PATH_POLICY,
    LoopbackCalibration,
    LoopbackTrial,
    check_calibration_compatibility,
    summarize_loopback,
)
from pyrir.calibration_policy import (
    BoundedCalibrationAssessment,
    check_bounded_compatibility,
    validate_bounded_assessment,
)
from pyrir.correction import CorrectedFrequencyResponse, DelayCorrection
from pyrir.delay import METHOD_VERSION, PeakDelayEstimate
from pyrir.inverse import DesignAttempt, ImpulseResponse, InverseDesign
from pyrir.windowing import IRView

_EPS = np.finfo(np.float64).eps
_SUBNORMAL_ALLOWANCE = 8 * float(np.nextafter(0.0, 1.0))
_CHUNK = 8192
_DELAY_STATUSES = frozenset(
    (
        "success",
        "insufficient_search_interval",
        "zero_search_signal",
        "separated_equal_peaks",
        "flat_peak",
        "search_boundary",
        "numerical_failure",
        "interpolation_boundary",
        "optimizer_failed",
        "stationary_point_not_bracketed",
        "stationary_point_not_converged",
        "refinement_failed",
    )
)


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise ValueError(message)


def _integer(value: object, name: str, minimum: int = 0) -> int:
    _require(isinstance(value, int) and not isinstance(value, bool), f"{name}: expected integer")
    _require(value >= minimum, f"{name}: expected >= {minimum}, got {value}")
    return value


def _finite(value: object, name: str, *, minimum: float | None = None) -> float:
    _require(
        isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value),
        f"{name}: expected finite real number",
    )
    if minimum is not None:
        _require(value >= minimum, f"{name}: expected >= {minimum}, got {value}")
    return float(value)


def _slices(size: int) -> Iterator[slice]:
    for start in range(0, size, _CHUNK):
        yield slice(start, min(start + _CHUNK, size))


def _array(
    value: object,
    name: str,
    dtype: str = "f8",
    *,
    size: int | None = None,
    finite: bool = True,
    empty: bool = False,
) -> np.ndarray:
    _require(isinstance(value, np.ndarray), f"{name}: expected NumPy array")
    _require(value.ndim == 1, f"{name}: expected one-dimensional array")
    expected = np.dtype(dtype)
    _require(
        value.dtype.kind == expected.kind and value.dtype.itemsize == expected.itemsize,
        f"{name}: expected {expected}, got {value.dtype}",
    )
    _require(empty or value.size > 0, f"{name}: array must not be empty")
    if size is not None:
        _require(value.size == size, f"{name}: expected length {size}, got {value.size}")
    if finite:
        for section in _slices(value.size):
            _require(np.all(np.isfinite(value[section])), f"{name}: nonfinite samples")
    return value


def _close(actual, expected, name: str, *, scale=None, multiplier: float = 64) -> None:
    """零を含む式は演算前の尺度を渡し、桁落ちを絶対1の許容差で隠さない。"""
    actual = np.asarray(actual)
    expected = np.asarray(expected)
    _require(np.all(np.isfinite(actual)), f"{name}: nonfinite value")
    _require(np.all(np.isfinite(expected)), f"{name}: expected expression is nonfinite")
    magnitude = np.maximum(np.abs(actual), np.abs(expected))
    if scale is not None:
        magnitude = np.maximum(magnitude, scale)
    with np.errstate(over="ignore", invalid="ignore"):
        error = np.abs(actual - expected)
        allowance = multiplier * _EPS * magnitude + _SUBNORMAL_ALLOWANCE
    _require(np.all(error <= allowance), f"{name}: inconsistent with stored parent values")


def _same_bits(actual: np.ndarray, expected: np.ndarray, name: str) -> None:
    """励振・取得列の昇格関係では負の零も含めビットで比較する。"""
    _require(actual.shape == expected.shape, f"{name}: sample counts differ")
    # 生録音側がfloat32でも、取得列のfloat64を縮退させて一致を捏造しない。
    dtype = np.result_type(actual.dtype, expected.dtype).newbyteorder("<")
    for section in _slices(actual.size):
        left = np.asarray(actual[section], dtype=dtype).tobytes()
        right = np.asarray(expected[section], dtype=dtype).tobytes()
        _require(left == right, f"{name}: samples differ after exact dtype promotion")


def _norms(chunks: Callable[[], Iterator[np.ndarray]]) -> tuple[float, float]:
    peak = max((float(np.max(np.abs(x))) for x in chunks() if x.size), default=0.0)
    if peak == 0:
        return 0.0, 0.0
    norm1 = math.fsum(float(np.sum(np.abs(x))) for x in chunks())
    norm2 = peak * math.sqrt(math.fsum(float(np.sum((x / peak) ** 2)) for x in chunks()))
    return norm1, norm2


def _check_norms(actual1, actual2, chunks, size: int, name: str) -> None:
    expected1, expected2 = _norms(chunks)
    multiplier = 256 * (1 + math.ceil(math.log2(max(1, size))))
    _finite(actual1, f"{name}_l1_norm", minimum=0)
    _finite(actual2, f"{name}_l2_norm", minimum=0)
    _close(actual1, expected1, f"{name}_l1_norm", multiplier=multiplier)
    _close(actual2, expected2, f"{name}_l2_norm", multiplier=multiplier)


def _workspace(actual: int, expected: int, budget: int, name: str = "estimated_workspace_bytes"):
    _integer(actual, name, 1)
    _require(actual == expected, f"{name}: expected {expected}, got {actual}")
    _require(actual <= budget, f"{name}: exceeds stored memory budget {budget}")


def _excitation(obj: StoredExcitation) -> None:
    _require(obj.source in ("provided", "recovered_from_design"), "source: unsupported origin")
    counts = obj.measurement_config.sample_counts()
    _require(obj.sample_counts == counts, "sample_counts: does not match measurement_config")
    _array(obj.samples, "samples", "f4", size=counts.total_samples)


def _recording(obj: Recording) -> None:
    _require(_finite(obj.sample_rate_hz, "sample_rate_hz") > 0, "sample_rate_hz: not positive")
    acquisition = obj.acquisition
    status, completion = acquisition["status"], acquisition["completion"]
    _require(status in ("valid", "invalid", "unknown"), "acquisition.status: unsupported state")
    _require(
        completion in ("complete", "partial", "not_started", "unknown"),
        "acquisition.completion: unsupported state",
    )
    expected = acquisition["expected_samples"]
    if expected is not None:
        _integer(expected, "acquisition.expected_samples")
    if obj.samples is None:
        _require(
            completion == "not_started" and status != "valid" and acquisition["reasons"],
            "samples: missing samples require not_started, a reason, and non-valid status",
        )
        _require(obj.acquired_samples is None, "acquired_samples: samples missing")
    else:
        dtype = "f4" if obj.samples.dtype.itemsize == 4 else "f8"
        _array(obj.samples, "samples", dtype, finite=False, empty=True)
        usable = obj.samples.size > 0 and all(
            np.all(np.isfinite(obj.samples[section])) for section in _slices(obj.samples.size)
        )
        _require(completion != "not_started", "samples: not_started cannot have sample array")
        if status == "valid":
            _require(
                completion == "complete" and usable,
                "acquisition: valid requires complete, nonempty, finite samples",
            )
        if not usable:
            _require(
                status == "invalid" or completion == "partial",
                "samples: empty/nonfinite evidence requires invalid or partial acquisition",
            )
        if completion == "complete" and expected is not None:
            _require(obj.samples.size == expected, "samples: complete acquisition length mismatch")
        if completion == "partial" and expected is not None:
            _require(obj.samples.size < expected, "samples: partial acquisition length mismatch")
        if obj.acquired_samples is not None:
            acquired = obj.acquired_samples
            _array(
                acquired,
                "acquired_samples",
                "f4" if acquired.dtype.itemsize == 4 else "f8",
                size=obj.samples.size,
                finite=False,
                empty=True,
            )
            _same_bits(obj.samples, acquired, "acquired_samples")
    if obj.excitation is not None:
        _require(
            obj.sample_rate_hz == obj.excitation.measurement_config.sample_rate_hz,
            "sample_rate_hz: differs from excitation",
        )


def _metric(value: float, name: str, *, success: bool) -> None:
    # 失敗試行のNaN/+infは診断証拠として許す。負の誤差や-infは許さない。
    if success:
        _finite(value, name, minimum=0)
    else:
        _require(math.isnan(value) or value >= 0, f"{name}: negative error metric")


def _attempt(
    attempt: DesignAttempt, *, config=None, success: bool = False, diagnostic: bool = False
) -> None:
    length = _integer(attempt.fft_length, "attempt.fft_length", 2)
    _require(
        length & (length - 1) == 0 and length <= 2**23,
        "attempt.fft_length: unsupported design length",
    )
    _integer(attempt.estimated_workspace_bytes, "attempt.estimated_workspace_bytes", 1)
    for name in ("small_imaginary_residual_ratio", "large_imaginary_residual_ratio"):
        value = getattr(attempt, name)
        if diagnostic:
            _metric(value, f"attempt.{name}", success=False)
        else:
            _finite(value, f"attempt.{name}", minimum=0)
            _require(value <= 1e-12, f"attempt.{name}: exceeds design acceptance limit")
    evaluation = attempt.evaluation
    for name, grid, factor in (("coarse", evaluation.coarse, 8), ("fine", evaluation.fine, 16)):
        _require(grid.grid_length == factor * length, f"attempt.{name}.grid_length: inconsistent")
        _metric(
            grid.convergence_difference, f"attempt.{name}.convergence_difference", success=success
        )
        for side in ("small", "large"):
            for metric in getattr(grid, side).as_tuple():
                _metric(metric, f"attempt.{name}.{side}", success=success)
    direct = evaluation.direct
    count = len(direct.frequencies_hz)
    _require(
        count > 0
        and len(direct.small) == count
        and len(direct.large) == count
        and len(direct.convergence_differences) == count,
        "attempt.direct: evaluation lengths differ",
    )
    for frequency in direct.frequencies_hz:
        _require(
            _finite(frequency, "attempt.direct.frequencies_hz") > 0,
            "attempt.direct.frequencies_hz: not positive",
        )
    if config is not None:
        points = _direct_frequencies(config, 8 * length)
        _require(count == points.size, "attempt.direct.frequencies_hz: wrong count")
        _close(direct.frequencies_hz, points, "attempt.direct.frequencies_hz")
    for metrics in (*direct.small, *direct.large):
        for metric in metrics.as_tuple():
            _metric(metric, "attempt.direct.error", success=success)
    for metric in direct.convergence_differences:
        _metric(metric, "attempt.direct.convergence_differences", success=success)
    for side in ("small", "large"):
        actual = getattr(evaluation, side + "_refinement").as_tuple()
        coarse = getattr(evaluation.coarse, side).as_tuple()
        fine = getattr(evaluation.fine, side).as_tuple()
        for value, left, right in zip(actual, coarse, fine, strict=True):
            _metric(value, f"attempt.{side}_refinement", success=success)
            if math.isfinite(left) and math.isfinite(right):
                _close(
                    value,
                    abs(left - right),
                    f"attempt.{side}_refinement",
                    scale=max(abs(left), abs(right)),
                )
            else:
                _require(not math.isfinite(value), f"attempt.{side}_refinement: expected nonfinite")
    if success:
        _require(evaluation.passed, "attempt.evaluation: accepted design has failed metrics")


def _inverse(obj: InverseDesign) -> None:
    size = obj.measurement_config.sample_counts().total_samples
    x = _array(obj.excitation, "excitation", size=size)
    length = _integer(obj.fft_length, "fft_length", 2)
    _require(length & (length - 1) == 0, "fft_length: must be a power of two")
    _require(obj.offset_samples == length // 2, "offset_samples: expected M/2")
    q = _array(obj.coefficients, "coefficients", size=length)
    kernel = _array(obj.effective_kernel, "effective_kernel", size=size + length - 1)
    _integer(obj.kernel_fft_length, "kernel_fft_length", kernel.size)
    _require(
        64 * obj.kernel_fft_length + 32 * (size + length + kernel.size)
        <= obj.inverse_config.memory_budget_bytes,
        "kernel_fft_length: kernel convolution exceeds stored memory budget",
    )
    planned = _integer(obj.planned_recording_samples, "planned_recording_samples", 1)
    for section in _slices(size):
        with np.errstate(over="ignore", under="ignore"):
            restored = x[section].astype(np.float32).astype(np.float64)
        _same_bits(x[section], restored, "excitation")
    energy = math.fsum(float(np.dot(x[section], x[section])) for section in _slices(size))
    _require(
        _finite(obj.excitation_energy, "excitation_energy") > 0,
        "excitation_energy: must be positive",
    )
    _close(
        obj.excitation_energy,
        energy,
        "excitation_energy",
        multiplier=256 * (1 + math.ceil(math.log2(size))),
    )
    _require(
        _finite(obj.regularization_lambda, "regularization_lambda") > 0,
        "regularization_lambda: must be positive",
    )
    _close(
        obj.regularization_lambda,
        obj.inverse_config.regularization_alpha * energy,
        "regularization_lambda",
        multiplier=256 * (1 + math.ceil(math.log2(size))),
    )
    _require(1 <= len(obj.attempts) <= 4, "attempts: expected 1 to 4 attempts")
    first_length = 1 << (2 * size).bit_length()
    for index, attempt in enumerate(obj.attempts):
        _require(
            attempt.fft_length == first_length * 2**index, "attempt.fft_length: wrong sequence"
        )
        final = index == len(obj.attempts) - 1
        _attempt(attempt, config=obj.measurement_config, success=final)
        _require(final or not attempt.evaluation.passed, "attempts: passed attempt before final")
        _require(
            final or not attempt.evaluation.regularization_bias_failed,
            "attempts: regularization-bias failure must stop design",
        )
        expected = 64 * (16 * attempt.fft_length) + 64 * (size + planned + 2 * attempt.fft_length)
        _workspace(
            attempt.estimated_workspace_bytes,
            expected,
            obj.inverse_config.memory_budget_bytes,
            "attempt.estimated_workspace_bytes",
        )
    _require(obj.attempts[-1].fft_length == length, "fft_length: differs from accepted attempt")
    _check_norms(
        obj.coefficient_l1_norm,
        obj.coefficient_l2_norm,
        lambda: (q[s] for s in _slices(q.size)),
        q.size,
        "coefficient",
    )
    tail = kernel[length:]
    _check_norms(
        obj.kernel_tail_l1_norm,
        obj.kernel_tail_l2_norm,
        lambda: (tail[s] for s in _slices(tail.size)),
        tail.size,
        "kernel_tail",
    )


def _ir(obj: ImpulseResponse) -> None:
    recording = _array(obj.recording, "recording")
    samples = _array(obj.samples, "samples", size=recording.size + obj.design.fft_length - 1)
    length = _integer(obj.fft_length, "fft_length", samples.size)
    expected = 64 * length + 32 * (recording.size + obj.design.fft_length + samples.size)
    _workspace(
        obj.estimated_workspace_bytes, expected, obj.design.inverse_config.memory_budget_bytes
    )


def _window_weights(size: int, alpha: float, section: slice) -> np.ndarray:
    # SciPyと同じ対称Tukey式を区間ごとに評価し、全長検査用配列を確保しない。
    positions = np.arange(section.start, section.stop, dtype=np.float64)
    result = np.ones(positions.size, dtype=np.float64)
    if alpha == 0:
        return result
    if alpha * (size - 1) <= 2:
        result[(positions == 0) | (positions == size - 1)] = 0
        return result
    if alpha == 1:
        return 0.5 - 0.5 * np.cos(2 * np.pi * positions / (size - 1))
    width = math.floor(alpha * (size - 1) / 2)
    left = positions <= width
    right = positions >= size - width - 1
    result[left] = 0.5 * (1 + np.cos(np.pi * (-1 + 2 * positions[left] / alpha / (size - 1))))
    result[right] = 0.5 * (
        1 + np.cos(np.pi * (-2 / alpha + 1 + 2 * positions[right] / alpha / (size - 1)))
    )
    return result


def _view(obj: IRView) -> None:
    source = obj.source
    first = (
        -source.offset_samples
        if obj.config.start_lag_samples is None
        else obj.config.start_lag_samples
    )
    stop = (
        source.samples.size - source.offset_samples
        if obj.config.stop_lag_samples is None
        else obj.config.stop_lag_samples
    )
    _require(
        obj.first_lag_samples == first and obj.stop_lag_samples == stop,
        "lag interval: differs from window config",
    )
    start_index, stop_index = first + source.offset_samples, stop + source.offset_samples
    _require(
        0 <= start_index < stop_index <= source.samples.size, "lag interval: outside source IR"
    )
    _require(
        obj.source_start_index == start_index and obj.source_stop_index == stop_index,
        "source indices: differ from lag interval and offset",
    )
    size = stop - first
    _require(obj.config.taper_alpha == 0 or size >= 3, "window: positive alpha requires 3 samples")
    _require(
        first >= -(2**53) and stop - 1 <= 2**53 and size <= 2**53,
        "lag interval: exceeds exact float64 integer range",
    )
    _array(obj.samples, "samples", size=size)
    _array(obj.window_weights, "window_weights", size=size)
    _array(obj.times_s, "times_s", size=size)
    for section in _slices(size):
        weights = obj.window_weights[section]
        _require(np.all((weights >= 0) & (weights <= 1)), "window_weights: outside [0,1]")
        # 窓の余弦式は端で相殺するため、演算前の尺度1を使う。
        _close(
            weights,
            _window_weights(size, obj.config.taper_alpha, section),
            "window_weights",
            scale=1.0,
        )
        original = source.samples[start_index + section.start : start_index + section.stop]
        _close(obj.samples[section], original * weights, "samples")
        times = (
            np.arange(section.start, section.stop, dtype=np.float64) + first
        ) / obj.sample_rate_hz
        _close(obj.times_s[section], times, "times_s")

    def differences():
        for section in _slices(source.samples.size):
            values = source.samples[section].copy()
            left, right = max(section.start, start_index), min(section.stop, stop_index)
            if left < right:
                values[left - section.start : right - section.start] -= obj.samples[
                    left - start_index : right - start_index
                ]
            yield values

    _check_norms(
        obj.modification_l1_norm,
        obj.modification_l2_norm,
        differences,
        source.samples.size,
        "modification",
    )
    _workspace(
        obj.estimated_workspace_bytes,
        64 * source.samples.size + 64 * size,
        source.design.inverse_config.memory_budget_bytes,
    )


def _phase(values: np.ndarray, phase: np.ndarray, defined: np.ndarray, name: str) -> None:
    _require(np.all(np.isnan(phase[~defined])), f"{name}: undefined phase must be NaN")
    actual = phase[defined]
    _require(
        np.all(np.isfinite(actual)) and np.all(np.abs(actual) <= math.pi),
        f"{name}: defined phase must be finite wrapped radians",
    )
    expected = np.angle(values[defined])
    difference = np.abs(actual - expected)
    circular = np.minimum(difference, np.abs(2 * math.pi - difference))
    _require(np.all(circular <= 64 * _EPS * math.pi), f"{name}: differs from complex response")


def _spectrum(obj: FrequencyResponse) -> None:
    length = _integer(obj.fft_length, "fft_length", obj.view.samples.size)
    if obj.config.fft_length is not None:
        _require(obj.config.fft_length == length, "fft_length: differs from explicit config")
    size = length // 2 + 1
    for name, dtype, finite in (
        ("frequencies_hz", "f8", True),
        ("values", "c16", True),
        ("magnitude_db", "f8", False),
        ("phase_rad", "f8", False),
        ("phase_defined", "b1", True),
        ("passband_mask", "b1", True),
    ):
        _array(getattr(obj, name), name, dtype, size=size, finite=finite)
    measurement = obj.view.source.design.measurement_config
    # 実数列のrFFTのDCと、偶数長のNyquistは厳密な実数。FFTは再実行しない。
    _require(obj.values[0].imag == 0, "values: DC of real IR must have zero imaginary part")
    if length % 2 == 0:
        _require(
            obj.values[-1].imag == 0,
            "values: Nyquist of real IR must have zero imaginary part",
        )
    for section in _slices(size):
        frequencies = obj.frequencies_hz[section]
        expected = (
            np.arange(section.start, section.stop, dtype=np.float64)
            * (1.0 / length)
            * obj.view.sample_rate_hz
        )
        _close(frequencies, expected, "frequencies_hz")
        magnitude = np.abs(obj.values[section])
        _require(np.all(np.isfinite(magnitude)), "values: magnitude overflow")
        db = obj.magnitude_db[section]
        nonzero = magnitude > 0
        _require(np.all(np.isneginf(db[~nonzero])), "magnitude_db: exact zero must map to -inf")
        expected_db = 20 * np.log10(magnitude[nonzero])
        _close(
            db[nonzero],
            expected_db,
            "magnitude_db",
            scale=np.maximum(1, np.abs(expected_db)),
            multiplier=128,
        )
        defined = obj.phase_defined[section]
        threshold = obj.config.phase_min_magnitude
        _require(
            not np.any(defined & ~nonzero),
            "phase_defined: exact zero magnitude cannot have defined phase",
        )
        mismatch = defined != (magnitude > threshold)
        # 閾値の丸め幅内だけは保存maskを採用し、NaN分類はそのmaskと厳密照合。
        if np.any(mismatch):
            _close(magnitude[mismatch], threshold, "phase_defined threshold")
        _phase(obj.values[section], obj.phase_rad[section], defined, "phase_rad")
        expected_mask = (frequencies >= measurement.passband_start_hz) & (
            frequencies <= measurement.passband_stop_hz
        )
        _require(
            np.array_equal(obj.passband_mask[section], expected_mask), "passband_mask: inconsistent"
        )
    _workspace(
        obj.estimated_workspace_bytes,
        96 * length + 32 * obj.view.samples.size,
        obj.view.source.design.inverse_config.memory_budget_bytes,
    )


def _delay(obj: PeakDelayEstimate) -> None:
    _require(obj.method_version == METHOD_VERSION, "method_version: unsupported peak method")
    _require(obj.status in _DELAY_STATUSES, f"status: unsupported delay state {obj.status}")
    _require(isinstance(obj.reason, str) and bool(obj.reason), "reason: expected nonempty text")
    source = obj.source
    low = max(obj.config.search_start_s * source.sample_rate_hz, -source.offset_samples)
    high = min(
        obj.config.search_stop_s * source.sample_rate_hz,
        source.samples.size - 1 - source.offset_samples,
    )
    _close(obj.search_start_lag_samples, low, "search_start_lag_samples")
    _close(obj.search_stop_lag_samples, high, "search_stop_lag_samples")
    first = max(0, math.ceil(low) + source.offset_samples)
    last = min(source.samples.size - 1, math.floor(high) + source.offset_samples)
    count = max(0, last - first + 1)
    _workspace(
        obj.estimated_workspace_bytes,
        96 * source.samples.size + 32 * count,
        source.design.inverse_config.memory_budget_bytes,
    )
    too_short = low >= high or count < 3
    _require(
        (obj.status == "insufficient_search_interval") == too_short,
        "status: inconsistent search intersection",
    )
    empty_diagnostic = obj.status in ("insufficient_search_interval", "zero_search_signal")
    if empty_diagnostic:
        _require(
            obj.integer_lag_samples is None and not obj.candidates and obj.tied_sample_count == 0,
            "delay diagnostics: empty state cannot have anchor/candidates",
        )
        _require(
            obj.grid_difference_samples is None, "grid_difference_samples: interpolation not run"
        )
        if obj.status == "zero_search_signal":
            _require(
                all(
                    np.all(source.samples[first + section.start : first + section.stop] == 0)
                    for section in _slices(count)
                ),
                "zero_search_signal: source is nonzero",
            )
    else:
        anchor = _integer(obj.integer_lag_samples, "integer_lag_samples", -source.offset_samples)
        _require(
            first <= anchor + source.offset_samples <= last, "integer_lag_samples: outside search"
        )
        _integer(obj.tied_sample_count, "tied_sample_count", 1)
        _require(obj.tied_sample_count <= count, "tied_sample_count: exceeds search length")
        _require(1 <= len(obj.candidates) <= 8, "candidates: expected 1 to 8 candidates")
        candidate_lags = [candidate.lag_samples for candidate in obj.candidates]
        _require(len(set(candidate_lags)) == len(candidate_lags), "candidates: duplicate lag")
        maximum = max(abs(candidate.value) for candidate in obj.candidates)
        _require(maximum > 0, "candidates: zero maximum")
        _close(
            abs(source.samples[anchor + source.offset_samples]),
            maximum,
            "candidate anchor magnitude",
        )
        for candidate in obj.candidates:
            index = candidate.lag_samples + source.offset_samples
            _require(first <= index <= last, "candidate.lag_samples: outside search")
            _require(
                candidate.value == source.samples[index], "candidate.value: differs from source"
            )
            _require(candidate.value != 0, "candidate.value: zero is not a peak candidate")
            _require(
                candidate.distance_from_selected_samples == candidate.lag_samples - anchor,
                "candidate.distance_from_selected_samples: inconsistent",
            )
            _close(
                candidate.relative_magnitude,
                abs(candidate.value) / maximum,
                "candidate.relative_magnitude",
            )
        expected_order = sorted(
            obj.candidates, key=lambda candidate: (-abs(candidate.value), candidate.lag_samples)
        )
        _require(list(obj.candidates) == expected_order, "candidates: wrong magnitude/lag order")
        if obj.status == "success":
            _require(1 <= obj.tied_sample_count <= 2, "tied_sample_count: success requires 1 or 2")
    if obj.grid_difference_samples is not None:
        _finite(obj.grid_difference_samples, "grid_difference_samples", minimum=0)
        _require(
            obj.status in ("success", "refinement_failed", "numerical_failure"),
            "grid_difference_samples: state has no completed refinement comparison",
        )
    if obj.status == "success":
        for name in ("lag_samples", "delay_s", "fractional_offset_samples", "peak_value"):
            _finite(getattr(obj, name), name)
        _require(
            obj.grid_difference_samples is not None and obj.grid_difference_samples <= 1e-5,
            "grid_difference_samples: success violates stored refinement criterion",
        )
        fraction = obj.fractional_offset_samples
        _require(
            max(-1.0, low - anchor) < fraction < min(1.0, high - anchor),
            "fractional_offset_samples: outside local interpolation interval",
        )
        _close(obj.lag_samples, anchor + fraction, "lag_samples", scale=abs(anchor) + abs(fraction))
        _close(obj.delay_s, obj.lag_samples / source.sample_rate_hz, "delay_s")
    else:
        _require(
            all(
                getattr(obj, name) is None
                for name in ("lag_samples", "delay_s", "fractional_offset_samples", "peak_value")
            ),
            "failed delay: accepted lag/delay/fraction/peak must be null",
        )
    if obj.status == "refinement_failed":
        _require(
            obj.grid_difference_samples is not None and obj.grid_difference_samples > 1e-5,
            "refinement_failed: missing failed difference",
        )


def _trial(obj: LoopbackTrial) -> None:
    _require(
        obj.acquisition_status in ("valid", "invalid", "unknown"),
        "acquisition_status: unsupported state",
    )
    _require(isinstance(obj.trial_id, str) and bool(obj.trial_id.strip()), "trial_id: empty")


def _calibration(obj: LoopbackCalibration) -> None:
    # 保存された推定値だけを集計する。波形から遅延を再推定しない。
    expected = summarize_loopback(
        obj.trials,
        calibration_id=obj.calibration_id,
        version=obj.version,
        config=obj.config,
        path_policy_version=obj.path_policy_version,
    )
    for name in (
        "included_trial_ids",
        "exclusions",
        "reference_trial_id",
        "context",
        "analysis_signature",
        "status",
        "reasons",
        "notices",
    ):
        _require(
            getattr(obj, name) == getattr(expected, name), f"{name}: differs from retained trials"
        )
    for name in (
        "sample_rate_hz",
        "median_samples",
        "delay_s",
        "minimum_samples",
        "maximum_samples",
        "range_samples",
        "mad_samples",
        "sample_std_samples",
    ):
        actual, calculated = getattr(obj, name), getattr(expected, name)
        if calculated is None:
            _require(actual is None, f"{name}: must be null for calibration state")
        else:
            _finite(actual, name)
            _close(
                actual,
                calculated,
                name,
                multiplier=256 * (1 + math.ceil(math.log2(max(1, len(obj.trials))))),
            )


def _correction(obj: DelayCorrection) -> None:
    _require(
        obj.view.source is obj.estimate.source, "source: view and estimate must share original IR"
    )
    _require(
        obj.path_policy_version != LEGACY_PATH_POLICY
        or obj.calibration.path_policy_version == LEGACY_PATH_POLICY,
        "path_policy_version: legacy correction cannot reference a gain-independent calibration",
    )
    if obj.assessment is None:
        expected = check_calibration_compatibility(
            obj.calibration, obj.estimate, obj.context, path_policy_version=obj.path_policy_version
        )
        median = _finite(obj.calibration.median_samples, "calibration.median_samples")
        delay = _finite(obj.calibration.delay_s, "calibration.delay_s")
    else:
        _require(
            obj.assessment.calibration is obj.calibration,
            "assessment: correction and assessment must share original calibration",
        )
        expected = check_bounded_compatibility(
            obj.assessment, obj.estimate, obj.context, path_policy_version=obj.path_policy_version
        )
        median = _finite(obj.assessment.representative_samples, "assessment.representative_samples")
        delay = _finite(obj.assessment.representative_delay_s, "assessment.representative_delay_s")
    _require(
        obj.compatibility == expected and expected.can_apply,
        "compatibility: inconsistent or correction cannot apply",
    )
    _require(obj.estimate.status == "success", "estimate: correction requires success")
    residual = obj.estimate.lag_samples - median
    _close(
        obj.residual_delay_samples,
        residual,
        "residual_delay_samples",
        scale=abs(obj.estimate.lag_samples) + abs(median),
    )
    _close(
        obj.residual_delay_s,
        residual / obj.view.sample_rate_hz,
        "residual_delay_s",
        scale=(abs(obj.estimate.lag_samples) + abs(median)) / obj.view.sample_rate_hz,
    )
    _array(obj.times_s, "times_s", size=obj.view.samples.size)
    for section in _slices(obj.times_s.size):
        times = obj.view.times_s[section]
        _close(obj.times_s[section], times - delay, "times_s", scale=np.abs(times) + abs(delay))
    _workspace(
        obj.estimated_workspace_bytes,
        32 * obj.view.samples.size,
        obj.view.source.design.inverse_config.memory_budget_bytes,
    )


def _corrected_spectrum(obj: CorrectedFrequencyResponse) -> None:
    response, correction = obj.response, obj.correction
    _require(
        response.view is correction.view, "view: response and correction must share original view"
    )
    size = response.values.size
    _array(obj.values, "values", "c16", size=size)
    _array(obj.phase_rad, "phase_rad", size=size, finite=False)
    shift = (
        _finite(correction.calibration.median_samples, "calibration.median_samples")
        if correction.assessment is None
        else _finite(
            correction.assessment.representative_samples, "assessment.representative_samples"
        )
    )
    integer = math.floor(shift)
    fraction = shift - integer
    remainder = integer % response.fft_length
    _require(
        (response.fft_length // 2) * remainder <= np.iinfo(np.int64).max,
        "phase correction: integer modular product overflow",
    )
    for section in _slices(size):
        indices = np.arange(section.start, section.stop, dtype=np.int64)
        cycles = ((indices * remainder) % response.fft_length).astype(
            np.float64
        ) / response.fft_length
        cycles += (indices / response.fft_length) * fraction
        expected = response.values[section] * np.exp(2j * np.pi * cycles)
        _close(obj.values[section], expected, "values", scale=np.abs(response.values[section]))
        _phase(
            obj.values[section],
            obj.phase_rad[section],
            response.phase_defined[section],
            "phase_rad",
        )
    _workspace(
        obj.estimated_workspace_bytes,
        128 * size,
        response.view.source.design.inverse_config.memory_budget_bytes,
    )


def _failure(obj: OperationFailure) -> None:
    for name in ("operation", "error_type"):
        _require(
            isinstance(getattr(obj, name), str) and bool(getattr(obj, name)), f"{name}: empty text"
        )
    # MemoryError等には標準の空メッセージもある。架空の説明を補わない。
    _require(isinstance(obj.message, str), "message: expected text")
    diagnostics = obj.diagnostics
    for attempt in diagnostics.get("attempts", ()):
        _attempt(attempt, diagnostic=True)
    for name in (
        "required_bytes",
        "budget_bytes",
        "estimated_workspace_bytes",
        "memory_budget_bytes",
    ):
        if name in diagnostics:
            _integer(diagnostics[name], f"diagnostics.{name}", 1)
    if "estimated_workspace_bytes" in diagnostics and "memory_budget_bytes" in diagnostics:
        _require(
            diagnostics["estimated_workspace_bytes"] > diagnostics["memory_budget_bytes"],
            "diagnostics: memory error does not exceed budget",
        )


def _analysis_run(obj: AnalysisRun) -> None:
    # 復元時と保存前で同じ容器規約を検査する。数値処理は再実行しない。
    AnalysisRun(
        operation=obj.operation,
        inputs=obj.inputs,
        outputs=obj.outputs,
        failure=obj.failure,
        settings=obj.settings,
        comparisons=obj.comparisons,
        method_version=obj.method_version,
    )


_VALIDATORS = {
    StoredExcitation: _excitation,
    Recording: _recording,
    InverseDesign: _inverse,
    ImpulseResponse: _ir,
    IRView: _view,
    FrequencyResponse: _spectrum,
    PeakDelayEstimate: _delay,
    LoopbackTrial: _trial,
    LoopbackCalibration: _calibration,
    BoundedCalibrationAssessment: validate_bounded_assessment,
    DelayCorrection: _correction,
    CorrectedFrequencyResponse: _corrected_spectrum,
    OperationFailure: _failure,
    AnalysisRun: _analysis_run,
}


def validate_objects(objects: Mapping[str, object]) -> None:
    """codecが構造・親参照を復元した全recordを検査し、違反IDを添えて拒否する。"""
    calibrations: dict[tuple[str, int], str] = {}
    for identifier, obj in objects.items():
        try:
            validator = _VALIDATORS.get(type(obj))
            _require(validator is not None, f"unsupported record type {type(obj).__name__}")
            if isinstance(obj, LoopbackCalibration):
                key = (obj.calibration_id, obj.version)
                _require(
                    key not in calibrations,
                    f"calibration ID/version duplicates record {calibrations.get(key)}",
                )
                calibrations[key] = identifier
            validator(obj)
        except (ValueError, TypeError, KeyError, AttributeError, OverflowError) as exc:
            raise ValueError(f"record {identifier} ({type(obj).__name__}): {exc}") from exc
