"""未加工IRを保持した、整数ラグによる切出し・対称窓・時間座標。

元の配列添字iのラグはi−Dであり、切出し後もこの原点を引き継ぐ。
窓を掛けた派生IRへ、元の逆設計の精度判定をそのまま適用しない。
"""

import math
import sys
from dataclasses import dataclass

import numpy as np
from scipy.signal import windows

from pyrir.arrays import Float64Array, _check_float_samples
from pyrir.config import IRWindowConfig, _finite_real, _integer
from pyrir.inverse import ImpulseResponse, _norms


@dataclass(frozen=True, slots=True)
class IRView:
    """原IRと処理条件を保持する派生列。配列は独立した読取専用float64。

    samples[m]は元のラグfirst_lag_samples+mに対応する。times_sも同じ
    原点による秒で、主ピークへ原点を移す操作や遅延補正を含まない。
    modification_l1_norm/l2_normは元IRと、同じ添字へ戻した派生IRとの差。
    窓を掛ける前後のエネルギーの差や、測定誤差そのものではない。
    """

    source: ImpulseResponse
    config: IRWindowConfig
    samples: Float64Array
    window_weights: Float64Array
    times_s: Float64Array
    first_lag_samples: int
    stop_lag_samples: int
    source_start_index: int
    source_stop_index: int
    modification_l1_norm: float
    modification_l2_norm: float
    estimated_workspace_bytes: int

    @property
    def sample_rate_hz(self) -> float:
        return self.source.sample_rate_hz

    @property
    def is_modified(self) -> bool:
        """切出し・テーパーの指定を示す。零列で数値が不変でも処理は区別する。"""
        return (
            self.source_start_index != 0
            or self.source_stop_index != self.source.samples.size
            or self.config.taper_alpha != 0
        )


class WindowingMemoryError(MemoryError):
    """派生IR・窓・時間座標・差の作業領域見積もりが予算を超えた。"""

    def __init__(self, estimated_workspace_bytes: int, memory_budget_bytes: int) -> None:
        self.estimated_workspace_bytes = estimated_workspace_bytes
        self.memory_budget_bytes = memory_budget_bytes
        super().__init__(
            f"IR windowing requires an estimated {estimated_workspace_bytes} bytes, "
            f"exceeding memory_budget_bytes={memory_budget_bytes}"
        )


def prepare_impulse_response(
    source: ImpulseResponse, config: IRWindowConfig | None = None
) -> IRView:
    """元IRの整数ラグ区間[a,b)をコピーし、指定した対称Tukey窓を掛ける。

    既定は全長・窓なし（alpha=0）。範囲外の指定は拒否し、端へ丸めたり
    ゼロ埋めしたりしない。alpha>0には3標本以上を要求する。alpha=1は
    対称Hann窓であり、窓の平均・peak・RMSによる振幅補正は加えない。

    元の添字へ戻し、切出し外を0とした派生IRとの差をeとすると、理論上
    どの周波数でもabs(H_source-H_view)<=norm1(e)となる。差のL1/L2を
    記録するが、元の逆設計の合格を窓処理後にも引き継ぐものではない。

    資源予算は元のInverseConfigを使い、64*Nsource+64*Nselected byteを
    コピー・窓・時間列の確保前に確認する。実RSSやOS空き容量の保証ではない。
    型不適合はTypeError、範囲・非有限演算はValueError、予算超過は
    WindowingMemoryError、実際の確保失敗はMemoryErrorを伝える。
    """
    if not isinstance(source, ImpulseResponse):
        raise TypeError("source must be an ImpulseResponse")
    if config is None:
        config = IRWindowConfig()
    if not isinstance(config, IRWindowConfig):
        raise TypeError("config must be an IRWindowConfig")
    _check_float_samples(source.samples, "source.samples")
    sample_rate_hz = _finite_real("source.sample_rate_hz", source.sample_rate_hz)
    if sample_rate_hz <= 0:
        raise ValueError("source.sample_rate_hz must be positive")
    offset = _integer("source.offset_samples", source.offset_samples, minimum=0)
    budget = _integer(
        "memory_budget_bytes", source.design.inverse_config.memory_budget_bytes, minimum=1
    )
    lower_lag = -offset
    upper_lag = source.samples.size - offset
    first_lag = lower_lag if config.start_lag_samples is None else config.start_lag_samples
    stop_lag = upper_lag if config.stop_lag_samples is None else config.stop_lag_samples
    if first_lag < lower_lag or stop_lag > upper_lag or first_lag >= stop_lag:
        raise ValueError("requested lag interval must be nonempty and lie within the source IR")
    selected_samples = stop_lag - first_lag
    if config.taper_alpha > 0 and selected_samples < 3:
        raise ValueError("positive taper_alpha requires at least 3 selected samples")
    # 秒への換算前のラグ整数が、float64化によって丸められない範囲に限定する。
    if first_lag < -(2**53) or stop_lag - 1 > 2**53 or selected_samples > 2**53:
        raise ValueError("selected lag indices exceed exact float64 integer representation")
    if not all(math.isfinite(lag / sample_rate_hz) for lag in (first_lag, stop_lag - 1)):
        raise ValueError("selected time coordinates cannot be represented as finite float64")

    start_index = first_lag + offset
    stop_index = stop_lag + offset
    samples, weights, estimate = _windowed_samples(
        source.samples, start_index, stop_index, config.taper_alpha, budget
    )
    times_s = np.arange(selected_samples, dtype=np.float64)
    try:
        with np.errstate(over="raise", invalid="raise", divide="raise", under="ignore"):
            times_s += first_lag
            times_s /= sample_rate_hz
            if start_index == 0 and stop_index == source.samples.size and config.taper_alpha == 0:
                # 恒等処理では、不要な全長の差配列を確保せず厳密な0を記録する。
                difference_l1, difference_l2 = 0.0, 0.0
            else:
                difference = np.array(source.samples, dtype=np.float64, copy=True)
                difference[start_index:stop_index] -= samples
                difference_l1, difference_l2 = _norms(difference)
    except FloatingPointError as exc:
        raise ValueError("IR windowing cannot be evaluated with finite float64 arithmetic") from exc
    if not np.all(np.isfinite(samples)) or not np.all(np.isfinite(times_s)):
        raise ValueError("IR windowing must produce finite samples and time coordinates")
    for array in (samples, weights, times_s):
        array.flags.writeable = False
    return IRView(
        source=source,
        config=config,
        samples=samples,
        window_weights=weights,
        times_s=times_s,
        first_lag_samples=first_lag,
        stop_lag_samples=stop_lag,
        source_start_index=start_index,
        source_stop_index=stop_index,
        modification_l1_norm=difference_l1,
        modification_l2_norm=difference_l2,
        estimated_workspace_bytes=estimate,
    )


def _windowed_samples(
    source: Float64Array, start_index: int, stop_index: int, taper_alpha: float, budget: int
) -> tuple[Float64Array, Float64Array, int]:
    """検査済みの添字で切り出す。表示用にも同じ予算と離散Tukey窓を適用する。"""
    selected_samples = stop_index - start_index
    estimate = 64 * source.size + 64 * selected_samples
    if estimate > sys.maxsize:
        raise MemoryError("IR windowing workspace exceeds platform array byte limits")
    if estimate > budget:
        raise WindowingMemoryError(estimate, budget)

    samples = np.array(source[start_index:stop_index], dtype=np.float64, copy=True)
    if 0 < taper_alpha * (selected_samples - 1) <= 2:
        # 端から1標本以内の半余弦区間には、端点以外のテーパー標本がない。
        # この場合の厳密な離散窓を使う。極小alphaをSciPy 1.17の一般式へ
        # 渡すと、右端で1/alphaの差の桁落ち・overflowが起き得る。
        weights = np.ones(selected_samples, dtype=np.float64)
        weights[0] = weights[-1] = 0.0
    else:
        weights = np.array(
            windows.tukey(selected_samples, alpha=taper_alpha, sym=True),
            dtype=np.float64,
            copy=True,
        )
    if not np.all(np.isfinite(weights)) or np.any(weights < 0) or np.any(weights > 1):
        raise ValueError("IR window weights must be finite and lie within [0, 1]")
    with np.errstate(under="ignore"):
        samples *= weights
    return samples, weights, estimate
