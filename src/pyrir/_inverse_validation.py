"""有限逆FIRの独立評価グリッド・直接DTFTによる受入判定。

docs/numerical-acceptance.md §1–2の固定基準を評価する内部モジュール。
設計時の周波数ビン上の一致だけで合格にせず、有限係数列を再変換する。
有限個の評価点での確認であり、連続全域の最大誤差の証明ではない。
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray
from scipy import fft

from pyrir._spectral import direct_dtft, target_band
from pyrir.config import MeasurementConfig

_METRIC_LIMITS = (1e-4, 1e-5, 8e-5)
_CONVERGENCE_LIMIT = 1e-5
_REFINEMENT_LIMIT = 1e-6
_BLOCK_SIZE = 65_536


@dataclass(frozen=True, slots=True)
class ErrorMetrics:
    """単位ゲイン尺度に対する絶対誤差。小さな真値で除算しない。"""

    total_complex_error: float
    regularization_bias: float
    finite_fir_error: float

    def as_tuple(self) -> tuple[float, float, float]:
        return self.total_complex_error, self.regularization_bias, self.finite_fir_error


@dataclass(frozen=True, slots=True)
class GridEvaluation:
    """0からNyquistまでを含む共通グリッド上の最大誤差。"""

    grid_length: int
    small: ErrorMetrics
    large: ErrorMetrics
    convergence_difference: float


@dataclass(frozen=True, slots=True)
class DirectEvaluation:
    """事前に選んだ直接DTFT点と、その順序に対応する各点の誤差。"""

    frequencies_hz: tuple[float, ...]
    small: tuple[ErrorMetrics, ...]
    large: tuple[ErrorMetrics, ...]
    convergence_differences: tuple[float, ...]

    @property
    def small_maximum(self) -> ErrorMetrics:
        return _maximum_metrics(self.small)

    @property
    def large_maximum(self) -> ErrorMetrics:
        return _maximum_metrics(self.large)

    @property
    def convergence_difference(self) -> float:
        if not all(math.isfinite(value) for value in self.convergence_differences):
            return math.nan
        return max(self.convergence_differences)


@dataclass(frozen=True, slots=True)
class PairEvaluation:
    """Mと2Mの二候補を同じ波形・帯域・λで評価した記録。"""

    coarse: GridEvaluation
    fine: GridEvaluation
    direct: DirectEvaluation
    small_refinement: ErrorMetrics
    large_refinement: ErrorMetrics

    @property
    def regularization_bias_failed(self) -> bool:
        """Mの延長では直らない絶対偏りを判定し、格子細分化の差とは区別する。"""
        metrics = (
            self.coarse.small,
            self.coarse.large,
            self.fine.small,
            self.fine.large,
            self.direct.small_maximum,
            self.direct.large_maximum,
        )
        return any(
            not math.isfinite(item.regularization_bias)
            or item.regularization_bias > _METRIC_LIMITS[1]
            for item in metrics
        )

    @property
    def failure_reasons(self) -> tuple[str, ...]:
        """どの事前条件を満たさなかったかを、成功値へ置き換えず返す。"""
        failures = []
        evaluations = (
            ("coarse small", self.coarse.small),
            ("coarse large", self.coarse.large),
            ("fine small", self.fine.small),
            ("fine large", self.fine.large),
            ("direct small", self.direct.small_maximum),
            ("direct large", self.direct.large_maximum),
        )
        metric_names = ("total_complex_error", "regularization_bias", "finite_fir_error")
        for location, metrics in evaluations:
            for name, value, limit in zip(
                metric_names, metrics.as_tuple(), _METRIC_LIMITS, strict=True
            ):
                if not math.isfinite(value) or value > limit:
                    failures.append(f"{location} {name}={value:.8g} exceeds {limit:.8g}")
        for location, value in (
            ("coarse", self.coarse.convergence_difference),
            ("fine", self.fine.convergence_difference),
            ("direct", self.direct.convergence_difference),
        ):
            if not math.isfinite(value) or value > _CONVERGENCE_LIMIT:
                failures.append(
                    f"{location} convergence_difference={value:.8g} "
                    f"exceeds {_CONVERGENCE_LIMIT:.8g}"
                )
        for location, metrics in (
            ("small", self.small_refinement),
            ("large", self.large_refinement),
        ):
            for name, value in zip(metric_names, metrics.as_tuple(), strict=True):
                if not math.isfinite(value) or value > _REFINEMENT_LIMIT:
                    failures.append(
                        f"{location} grid_refinement {name}={value:.8g} "
                        f"exceeds {_REFINEMENT_LIMIT:.8g}"
                    )
        return tuple(failures)

    @property
    def passed(self) -> bool:
        return not self.failure_reasons


def _maximum_metrics(metrics: tuple[ErrorMetrics, ...]) -> ErrorMetrics:
    # NaNが二番目以降にあってもPythonのmaxの比較順で隠されないようにする。
    return ErrorMetrics(
        *(
            max(values) if all(math.isfinite(value) for value in values) else math.nan
            for values in zip(*(item.as_tuple() for item in metrics), strict=True)
        )
    )


def _refinement(coarse: ErrorMetrics, fine: ErrorMetrics) -> ErrorMetrics:
    return ErrorMetrics(
        *(abs(a - b) for a, b in zip(coarse.as_tuple(), fine.as_tuple(), strict=True))
    )


def _direct_frequencies(config: MeasurementConfig, coarse_grid_length: int) -> NDArray[np.float64]:
    """結果を見る前に固定する評価点。帯域端は必ず含め、移動しない。"""
    lower = config.start_frequency_hz
    pass_start = config.passband_start_hz
    pass_stop = config.passband_stop_hz
    upper = config.stop_frequency_hz
    points = [lower, pass_start, pass_stop, upper]
    if points == [20.0, 25.0, 18_000.0, 20_000.0]:
        return np.array(points + [20.137, 24.891, 25.117, 997.123, 17999.731, 19997.113])

    bin_hz = config.sample_rate_hz / coarse_grid_length
    if not math.isfinite(bin_hz) or bin_hz <= 0:
        raise ValueError("direct evaluation grid spacing cannot be represented")
    shift_hz = 0.137 * bin_hz
    for start, stop, fractions in (
        (lower, pass_start, (0.03, 0.97)),
        (pass_stop, upper, (0.03, 0.97)),
        (pass_start, pass_stop, (0.01, 0.37, 0.99)),
    ):
        for fraction in fractions:
            frequency = start + fraction * (stop - start)
            bin_index = frequency / bin_hz
            # float64で表せるビンとの一致を丸め幅内で検出する。
            tolerance = 8 * np.finfo(np.float64).eps * max(1.0, abs(bin_index))
            if abs(bin_index - round(bin_index)) <= tolerance:
                shifted = frequency + shift_hz
                if shifted >= stop:
                    shifted = frequency - shift_hz
                if shifted == frequency:
                    raise ValueError("off-grid evaluation frequency shift cannot be represented")
                frequency = shifted
            if not start < frequency < stop:
                raise ValueError("off-grid evaluation point cannot be placed within its band")
            points.append(frequency)
    return np.asarray(points, dtype=np.float64)


def _dephase_roots(grid_length: int, offset: int) -> NDArray[np.complex128]:
    """大きなωDを作らず、整数周期の短い根の表で既知Dを除く。"""
    period = grid_length // offset
    roots = np.exp(2j * math.pi * np.arange(period, dtype=np.float64) / period)
    # 四分円の値は正確に設定し、sin(π)等の残差をDC/Nyquistへ持ち込まない。
    roots[0], roots[period // 4] = 1.0, 1j
    roots[period // 2], roots[3 * period // 4] = -1.0, -1j
    return roots


def _errors(
    response: NDArray[np.complex128], band: NDArray[np.float64], target: NDArray[np.float64]
) -> tuple[NDArray[np.float64], NDArray[np.float64], NDArray[np.float64]]:
    return np.abs(response - band), np.abs(target - band), np.abs(response - target)


def _evaluate_grid(
    x: NDArray[np.float64],
    q_small: NDArray[np.float64],
    q_large: NDArray[np.float64],
    config: MeasurementConfig,
    regularization_lambda: float,
    grid_length: int,
) -> GridEvaluation:
    """有限配列をGへゼロ延長して再FFTし、ブロックごとに最大値を集計する。"""
    spectrum = fft.rfft(x, n=grid_length)
    small = fft.rfft(q_small, n=grid_length)
    small *= spectrum
    large = fft.rfft(q_large, n=grid_length)
    large *= spectrum
    small_roots = _dephase_roots(grid_length, q_small.size // 2)
    large_roots = _dephase_roots(grid_length, q_large.size // 2)
    small_maximum = np.zeros(3, dtype=np.float64)
    large_maximum = np.zeros(3, dtype=np.float64)
    convergence = 0.0
    for start in range(0, spectrum.size, _BLOCK_SIZE):
        stop = min(start + _BLOCK_SIZE, spectrum.size)
        indices = np.arange(start, stop)
        frequencies = (indices / grid_length) * config.sample_rate_hz
        band = target_band(frequencies, config)
        power = np.abs(spectrum[start:stop]) ** 2
        target = band * (power / (power + regularization_lambda))
        small_block, large_block = small[start:stop], large[start:stop]
        small_block *= small_roots[indices % small_roots.size]
        large_block *= large_roots[indices % large_roots.size]
        for values in (power, target, small_block, large_block):
            if not np.all(np.isfinite(values)):
                raise ValueError("inverse validation produced nonfinite spectral values")
        for maxima, response in ((small_maximum, small_block), (large_maximum, large_block)):
            for index, errors in enumerate(_errors(response, band, target)):
                maxima[index] = max(maxima[index], float(np.max(errors)))
        convergence = max(convergence, float(np.max(np.abs(small_block - large_block))))
    return GridEvaluation(
        grid_length,
        ErrorMetrics(*map(float, small_maximum)),
        ErrorMetrics(*map(float, large_maximum)),
        convergence,
    )


def _evaluate_direct(
    x: NDArray[np.float64],
    q_small: NDArray[np.float64],
    q_large: NDArray[np.float64],
    config: MeasurementConfig,
    regularization_lambda: float,
    frequencies: NDArray[np.float64],
) -> DirectEvaluation:
    """有限和を使い、FFTビン間の補間を独立評価の代わりにしない。"""
    spectrum = direct_dtft(x, frequencies, config.sample_rate_hz)
    small = spectrum * direct_dtft(
        q_small, frequencies, config.sample_rate_hz, origin_samples=q_small.size // 2
    )
    large = spectrum * direct_dtft(
        q_large, frequencies, config.sample_rate_hz, origin_samples=q_large.size // 2
    )
    band = target_band(frequencies, config)
    power = np.abs(spectrum) ** 2
    target = band * (power / (power + regularization_lambda))
    for values in (power, target, small, large):
        if not np.all(np.isfinite(values)):
            raise ValueError("direct inverse validation produced nonfinite spectral values")
    return DirectEvaluation(
        tuple(map(float, frequencies)),
        tuple(
            ErrorMetrics(*map(float, row))
            for row in zip(*_errors(small, band, target), strict=True)
        ),
        tuple(
            ErrorMetrics(*map(float, row))
            for row in zip(*_errors(large, band, target), strict=True)
        ),
        tuple(map(float, np.abs(small - large))),
    )


def evaluate_pair(
    x: NDArray[np.float64],
    q_small: NDArray[np.float64],
    q_large: NDArray[np.float64],
    config: MeasurementConfig,
    regularization_lambda: float,
) -> PairEvaluation:
    """M/2M、8M/16M、直接点をすべて評価する。資源の事前検査は呼出し側。"""
    size = q_small.size
    if size < 2 or size & (size - 1) or q_large.size != 2 * size or x.size > size:
        raise ValueError("inverse validation requires power-of-two M, 2M, and len(x) <= M")
    if not math.isfinite(regularization_lambda) or regularization_lambda <= 0:
        raise ValueError("regularization_lambda must be finite and positive")
    frequencies = _direct_frequencies(config, 8 * size)
    try:
        with np.errstate(over="raise", invalid="raise", divide="raise", under="ignore"):
            coarse = _evaluate_grid(x, q_small, q_large, config, regularization_lambda, 8 * size)
            fine = _evaluate_grid(x, q_small, q_large, config, regularization_lambda, 16 * size)
            direct = _evaluate_direct(
                x, q_small, q_large, config, regularization_lambda, frequencies
            )
    except FloatingPointError as exc:
        raise ValueError("inverse validation exceeds the float64 arithmetic range") from exc
    return PairEvaluation(
        coarse,
        fine,
        direct,
        _refinement(coarse.small, fine.small),
        _refinement(coarse.large, fine.large),
    )
