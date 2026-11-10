"""全長IRの離散絶対主ピーク近傍を、有限sinc補間で分数標本へ精密化する。

P1.4で定めた配列基準の指標。直接音・純粋な伝搬時間・SNRを認定する算法
ではない。元IR、探索条件、候補と不成立理由を保持し、未確定を0秒で返さない。
"""

import math
import sys
from dataclasses import dataclass, replace

import numpy as np
from scipy.optimize import brentq, minimize_scalar

from pyrir._sinc import FiniteSinc
from pyrir.arrays import _check_float_samples
from pyrir.config import DelayConfig, _finite_real, _integer
from pyrir.inverse import ImpulseResponse

METHOD_VERSION = "finite-sinc-main-peak-v1"
_TIE_RELATIVE_TOLERANCE = 64 * np.finfo(np.float64).eps
_POSITION_TOLERANCE = 1e-10
_REFINEMENT_LIMIT = 1e-5
_MAX_ITERATIONS = 100


@dataclass(frozen=True, slots=True)
class PeakCandidate:
    """局所的な離散絶対ピーク。比・距離は品質診断でありSNR合否ではない。"""

    lag_samples: int
    value: float
    relative_magnitude: float
    distance_from_selected_samples: int


@dataclass(frozen=True, slots=True)
class PeakDelayEstimate:
    """元IRと全推定条件を参照する結果。成功時以外は採用遅延をNoneにする。

    search_*は元IRと交差した連続ラグ範囲（両端を含む）。要求秒数はconfigに
    残す。空の交差ではstart>stopとなり、insufficient_search_intervalになる。
    integer_lag_samplesは未確定時にも診断として残し得る。delay_sの値だけで
    取得状態・音響的妥当性・校正適合性を判定しない。
    """

    source: ImpulseResponse
    config: DelayConfig
    status: str
    reason: str
    lag_samples: float | None
    delay_s: float | None
    integer_lag_samples: int | None
    fractional_offset_samples: float | None
    peak_value: float | None
    candidates: tuple[PeakCandidate, ...]
    grid_difference_samples: float | None
    search_start_lag_samples: float
    search_stop_lag_samples: float
    estimated_workspace_bytes: int
    tied_sample_count: int = 0
    method_version: str = METHOD_VERSION


class DelayMemoryError(MemoryError):
    """全係数による推定の作業領域見積もりが設定予算を超えた。"""

    def __init__(self, estimated_workspace_bytes: int, memory_budget_bytes: int) -> None:
        self.estimated_workspace_bytes = estimated_workspace_bytes
        self.memory_budget_bytes = memory_budget_bytes
        super().__init__(
            f"delay estimation requires an estimated {estimated_workspace_bytes} bytes, "
            f"exceeding memory_budget_bytes={memory_budget_bytes}"
        )


class _EstimationFailure(Exception):
    def __init__(self, status: str, reason: str) -> None:
        self.status = status
        self.reason = reason


def _candidates(
    values: np.ndarray, magnitudes: np.ndarray, first: int, offset: int, anchor: int
) -> tuple[PeakCandidate, ...]:
    """端の候補も含め最大8件を保持し、同率時は小さいラグから並べる。"""
    peaks = np.ones(magnitudes.size, dtype=np.bool_)
    peaks[1:] &= magnitudes[1:] >= magnitudes[:-1]
    peaks[:-1] &= magnitudes[:-1] >= magnitudes[1:]
    peaks &= magnitudes > 0
    indices = np.flatnonzero(peaks)
    order = np.lexsort((indices, -magnitudes[indices]))[:8]
    maximum = float(np.max(magnitudes))
    return tuple(
        PeakCandidate(
            lag_samples=int(first + index - offset),
            value=float(values[first + index]),
            relative_magnitude=float(magnitudes[index] / maximum),
            distance_from_selected_samples=int(first + index - anchor),
        )
        for index in indices[order]
    )


def _refine(interpolator: FiniteSinc, low: float, high: float, density: int) -> float:
    """1/density標本格子と両端を評価し、最大近傍の停留点を求める。"""
    integers = np.arange(math.ceil(low * density), math.floor(high * density) + 1)
    grid = np.unique(np.concatenate(([low], integers / density, [high])))
    absolute = np.array([abs(interpolator.value(float(point))) for point in grid])
    if not np.all(np.isfinite(absolute)):
        raise _EstimationFailure("numerical_failure", "nonfinite sinc interpolation")
    maximum = float(np.max(absolute))
    tied = np.flatnonzero(maximum - absolute <= _TIE_RELATIVE_TOLERANCE * maximum)
    if tied.size == 0 or maximum == 0:
        raise _EstimationFailure("numerical_failure", "no nonzero interpolation candidate")
    if np.any(np.diff(tied) > 1):
        raise _EstimationFailure("separated_equal_peaks", "separated equal interpolation maxima")
    if tied.size > 2:
        raise _EstimationFailure("flat_peak", "flat interpolation maximum at evaluation precision")
    best = int(tied[0])
    if best == 0 or tied[-1] == grid.size - 1:
        raise _EstimationFailure("interpolation_boundary", "interpolation maximum touches boundary")
    left, right = float(grid[best - 1]), float(grid[best + 1])
    result = minimize_scalar(
        lambda point: -abs(interpolator.value(float(point))),
        bounds=(left, right),
        method="bounded",
        options={"xatol": _POSITION_TOLERANCE, "maxiter": _MAX_ITERATIONS},
    )
    if not result.success or not math.isfinite(result.fun) or not math.isfinite(result.x):
        raise _EstimationFailure("optimizer_failed", "bounded local optimization did not converge")
    polarity = float(np.sign(interpolator.value(float(result.x))))
    if (
        polarity * interpolator.derivative(left) <= 0
        or polarity * interpolator.derivative(right) >= 0
    ):
        raise _EstimationFailure(
            "stationary_point_not_bracketed",
            "local derivative does not bracket an absolute maximum",
        )
    try:
        peak, root = brentq(
            interpolator.derivative,
            left,
            right,
            xtol=_POSITION_TOLERANCE,
            maxiter=_MAX_ITERATIONS,
            full_output=True,
            disp=False,
        )
    except (ValueError, RuntimeError) as exc:
        raise _EstimationFailure("stationary_point_not_converged", str(exc)) from exc
    if not root.converged or not math.isfinite(peak):
        raise _EstimationFailure(
            "stationary_point_not_converged", "stationary root did not converge"
        )
    if peak <= low or peak >= high:
        raise _EstimationFailure(
            "interpolation_boundary", "stationary point touches local boundary"
        )
    return float(peak)


def estimate_peak_delay(
    source: ImpulseResponse, config: DelayConfig | None = None
) -> PeakDelayEstimate:
    """指定範囲の主ピーク近傍を全長有限sincで補間し、未補正ラグを返す。

    探索はconfigの秒数を標本へ換算した閉区間と原IRの区間の交差。少なくとも
    3整数標本を必要とし、主候補群がその両端へ接する場合は採用しない。2標本の
    隣接同率は一つのローブ、3以上は平坦、離れた同率は曖昧とする。

    i0の近傍[-1,1]と実数の探索区間の交差を、1/32・1/64標本格子から精密化。
    解析導関数の停留点を求め、両推定位置の差が1e−5標本以下か確認する。
    推定ラグはi0+δ−Dで、前無音・API報告遅延は差し引かない。

    同次な最適化の作業列だけをmax(abs(z))で割り、最後に符号付きpeakを
    元の尺度へ戻す。これは元IRの正規化ではない。全係数を含み、スケール時に
    非零標本が0へ消える条件は数値失敗とする。数学的な不成立はstatusで、
    不正入力はTypeError/ValueError、資源不足はMemoryErrorで伝える。

    作業予算は96*Nsource+32*Nsearch byte。主要配列の確保前にP16と比較し、
    予算不足でも係数を打ち切らない。実RSS・実行時間を保証する見積もりではない。
    """
    if not isinstance(source, ImpulseResponse):
        raise TypeError("source must be an unprocessed ImpulseResponse")
    if config is None:
        config = DelayConfig()
    if not isinstance(config, DelayConfig):
        raise TypeError("config must be a DelayConfig")
    _check_float_samples(source.samples, "source.samples")
    rate = _finite_real("source.sample_rate_hz", source.sample_rate_hz)
    if rate <= 0:
        raise ValueError("source.sample_rate_hz must be positive")
    offset = _integer("source.offset_samples", source.offset_samples, minimum=0)
    size = source.samples.size
    if size > 2**53 or offset > 2**53 or size - 1 - offset > 2**53:
        raise ValueError("IR indices exceed exact float64 integer representation")
    requested_low = config.search_start_s * rate
    requested_high = config.search_stop_s * rate
    if not math.isfinite(requested_low) or not math.isfinite(requested_high):
        raise ValueError("search limits must remain finite in sample units")
    low = max(requested_low, float(-offset))
    high = min(requested_high, float(size - 1 - offset))
    first = max(0, math.ceil(low) + offset)
    last = min(size - 1, math.floor(high) + offset)
    count = max(0, last - first + 1)
    estimate = 96 * size + 32 * count
    budget = _integer(
        "memory_budget_bytes", source.design.inverse_config.memory_budget_bytes, minimum=1
    )
    if estimate > sys.maxsize:
        raise MemoryError("delay workspace exceeds platform array limits")
    if estimate > budget:
        raise DelayMemoryError(estimate, budget)
    base = PeakDelayEstimate(
        source=source,
        config=config,
        status="insufficient_search_interval",
        reason="search intersection must contain at least three integer samples",
        lag_samples=None,
        delay_s=None,
        integer_lag_samples=None,
        fractional_offset_samples=None,
        peak_value=None,
        candidates=(),
        grid_difference_samples=None,
        search_start_lag_samples=low,
        search_stop_lag_samples=high,
        estimated_workspace_bytes=estimate,
    )
    if low >= high or count < 3:
        return base
    magnitudes = np.abs(source.samples[first : last + 1]).astype(np.float64)
    maximum = float(np.max(magnitudes))
    if maximum == 0:
        return replace(base, status="zero_search_signal", reason="all selected samples are zero")
    # 相対差を直接計算して、微小振幅で閾値64eps*maximumが0になるのを避ける。
    tied = np.flatnonzero((maximum - magnitudes) / maximum <= _TIE_RELATIVE_TOLERANCE)
    anchor = first + int(tied[0])
    base = replace(
        base,
        integer_lag_samples=anchor - offset,
        tied_sample_count=int(tied.size),
        candidates=_candidates(source.samples, magnitudes, first, offset, anchor),
    )
    if np.any(np.diff(tied) > 1):
        return replace(
            base, status="separated_equal_peaks", reason="separated equal discrete peaks"
        )
    if tied.size > 2:
        return replace(base, status="flat_peak", reason="three or more adjacent equal peak samples")
    if tied[0] == 0 or tied[-1] == count - 1 or anchor == 0 or first + tied[-1] == size - 1:
        return replace(
            base, status="search_boundary", reason="discrete peak group touches boundary"
        )
    anchor_lag = anchor - offset
    local_low = max(-1.0, low - anchor_lag)
    local_high = min(1.0, high - anchor_lag)
    try:
        with np.errstate(over="raise", invalid="raise", divide="raise", under="ignore"):
            scale = float(np.max(np.abs(source.samples)))
            work = np.array(source.samples, dtype=np.float64, copy=True) / scale
            if np.any((source.samples != 0) & (work == 0)):
                raise _EstimationFailure(
                    "numerical_failure", "working scale underflows nonzero data"
                )
            interpolator = FiniteSinc(work, anchor)
            coarse = _refine(interpolator, local_low, local_high, 32)
            fine = _refine(interpolator, local_low, local_high, 64)
            difference = abs(fine - coarse)
            base = replace(base, grid_difference_samples=difference)
            if difference > _REFINEMENT_LIMIT:
                raise _EstimationFailure(
                    "refinement_failed", "grid refinement exceeds 1e-5 samples"
                )
            lag = anchor_lag + fine
            delay = lag / rate
            peak = interpolator.value(fine) * scale
            if not all(math.isfinite(value) for value in (lag, delay, peak)):
                raise _EstimationFailure("numerical_failure", "restored delay or peak is nonfinite")
            if abs((lag - anchor_lag) - fine) > _REFINEMENT_LIMIT:
                raise _EstimationFailure(
                    "numerical_failure", "lag cannot retain sub-sample precision"
                )
    except _EstimationFailure as exc:
        return replace(base, status=exc.status, reason=exc.reason)
    except (FloatingPointError, OverflowError) as exc:
        return replace(base, status="numerical_failure", reason=str(exc))
    return replace(
        base,
        status="success",
        reason="finite-sinc local peak resolved; no physical arrival or SNR certification",
        lag_samples=float(lag),
        delay_s=float(delay),
        fractional_offset_samples=fine,
        peak_value=float(peak),
    )
