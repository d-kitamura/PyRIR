"""残響解析の途中経過と判定。時刻は帯域共通の解析開始を0秒とする。"""

from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray

# 公称値。0 は追加の帯域フィルタをかけない広帯域。
OCTAVES = (125, 250, 500, 1000, 2000, 4000)
DEFAULT_BANDS = (*OCTAVES, 0)
WIDTHS_DB = (20, 30, 60)


@dataclass(frozen=True, slots=True)
class NoiseWindow:
    """変動時の局所推定区間 [start_s, stop_s) と、推定値に対する観測範囲 [dB]。"""

    start_s: float
    stop_s: float
    lower_db: float
    upper_db: float

    @property
    def check_bounds_db(self) -> tuple[float, float]:
        """観測された変動幅をカバーし、少なくとも推定値の上下1 dBを調べる。"""
        return min(-1.0, self.lower_db), max(1.0, self.upper_db)


@dataclass(frozen=True, slots=True)
class NoiseDiagnostic:
    """交点を採用できないときの表示専用情報。補正や回帰には使わない。"""

    candidate_s: float | None = None
    noise_power: float | None = None
    interval_s: tuple[float, float] | None = None
    point_indices: tuple[int, ...] = ()
    detail: str = ""
    # 低域で再推定も不成立だった場合だけ、最初の判定と分けて記録する。
    retry_detail: str = ""
    retry_interval_s: tuple[float, float] | None = None


@dataclass(frozen=True, slots=True, eq=False)
class NoiseEstimate:
    """二乗IRの局所平均と後期減衰の直線。積分後のEDCの直線とは別。"""

    times_s: NDArray[np.float64]
    levels_db: NDArray[np.float64]
    noise_power: float | None = None
    intersection_s: float | None = None
    slope_db_s: float | None = None
    intercept_db: float | None = None
    iterations: int = 0
    reason: str = ""
    warnings: tuple[str, ...] = ()
    window: NoiseWindow | None = None
    diagnostic: NoiseDiagnostic | None = None
    # 低域の後期を再推定したときのみ、その回帰に使った最初の区間の左端。
    late_start_s: float | None = None
    # 交点から離れた場所で、雑音より強い音がまとまって続いたときの超過分。
    delayed_energy: float = 0.0


@dataclass(frozen=True, slots=True)
class DecayFit:
    """T20・T30・T60の一つ。回帰標本は [start, stop)、時間は60 dB換算。"""

    width_db: int
    time_s: float | None = None
    start: int | None = None
    stop: int | None = None
    slope_db_s: float | None = None
    intercept_db: float | None = None
    r_squared: float | None = None
    residual_rms_db: float | None = None
    tail_fraction: float | None = None
    reason: str = ""
    warnings: tuple[str, ...] = ()
    # 採用した時間を基準にした試算の変化（絶対値、%）。試算不成立は None。
    noise_change_pct: float | None = None
    # 全長の無補正積分との差は参考値。採否には補正した終端の感度を使う。
    tail_change_pct: float | None = None
    endpoint_change_pct: float | None = None
    post_energy_pct: float | None = None
    # 交点後のエネルギーを仮定し直して再回帰した時間差。エネルギー比とは異なる。
    post_change_pct: float | None = None


@dataclass(frozen=True, slots=True, eq=False)
class DecayCurve:
    """開始エネルギーを0 dBとした等間隔の全評価点。補完区間には延ばさない。"""

    levels_db: NDArray[np.float64]
    fits: tuple[DecayFit, ...]
    corrected: bool
    tail_energy: float | None = None
    margin_db: float | None = None


@dataclass(frozen=True, slots=True, eq=False)
class BandDecay:
    """band_hz は公称中心周波数。0 は追加の帯域フィルタを用いない広帯域。"""

    band_hz: int
    estimate: NoiseEstimate | None
    curve: DecayCurve


@dataclass(frozen=True, slots=True, eq=False)
class ReverberationResult:
    """未補正ラグの整数標本で観測範囲を記録。終端標本は含まない。"""

    rate_hz: float
    start_lag_samples: int
    stop_lag_samples: int
    bands: tuple[BandDecay, ...]
    # 二乗の桁あふれを避けるために割った振幅。雑音パワーと補完量もこの尺度。
    reference_amplitude: float = 1.0
    warnings: tuple[str, ...] = ()
