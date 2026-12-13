"""上昇する対数スイープの基本波応答を調べるための切り出し候補。

保存済みの全長IRは変更しない。区間の単位は未補正のラグ標本、終端は含めない。
推定の前提と限界は docs/research/p7-3-fundamental.md を参照。
"""

import math
import sys
from collections.abc import Mapping
from dataclasses import dataclass

import numpy as np

from pyrir.arrays import _check_float_samples
from pyrir.config import DelayConfig, MeasurementConfig, _finite_real, _integer


@dataclass(frozen=True, slots=True)
class FundamentalGate:
    """主ピークは切り出しの目印。直接音の到来や各次数の分離を保証しない。"""

    start_lag_samples: int
    stop_lag_samples: int
    peak_lag_samples: int
    second_harmonic_lag_samples: float
    warning: str
    peak_found: bool = True


def _peak_lag(
    samples: np.ndarray,
    offset: int,
    rate: float,
    peak: float | None,
    search: DelayConfig | None,
) -> tuple[int, str]:
    # I/O補正後の残差や音響測定と異なる校正時のピークは使わない。
    if peak is not None:
        lag = _finite_real("peak_lag_samples", peak)
        if not -offset <= lag <= samples.size - 1 - offset:
            raise ValueError("保存された主ピークがインパルス応答の範囲外です。")
        return round(lag), ""

    # 明示指定がないとき、負のラグ側に先行する強い高調波を基準にしない。
    if search is None:
        search = DelayConfig(search_start_s=0)
    low = search.search_start_s * rate
    high = search.search_stop_s * rate
    if not math.isfinite(low) or not math.isfinite(high):
        raise ValueError("主ピークの探索範囲を標本数に換算できません。")
    first = max(0, offset + math.ceil(low))
    last = min(samples.size - 1, offset + math.floor(high))
    if first <= last:
        segment = np.abs(samples[first : last + 1])
        index = int(np.argmax(segment))
        if segment[index] > 0:
            return first + index - offset, ""
    return 0, "主ピークが見つからないため、0秒を目印にしました。"


def propose_gate(
    samples: np.ndarray,
    offset_samples: int,
    config: MeasurementConfig | Mapping[str, float],
    *,
    peak_lag_samples: float | None = None,
    search: DelayConfig | Mapping[str, float] | None = None,
) -> FundamentalGate:
    """保存した主ピーク、なければ指定範囲の絶対最大値を使い、2標本以上を選ぶ。

    configとsearchにはセッションの測定条件と探索条件も渡せる。基準は常に
    配列添字から逆処理の既知オフセットDを引いた時刻。ピークへ整列しない。
    """
    _check_float_samples(samples, "samples")
    offset = _integer("offset_samples", offset_samples, minimum=0)
    if offset >= samples.size or samples.size < 2:
        raise ValueError("0秒を含む2標本以上のインパルス応答が必要です。")
    if isinstance(config, Mapping):
        config = MeasurementConfig(**config)
    if isinstance(search, Mapping):
        search = DelayConfig(**search)
    if not isinstance(config, MeasurementConfig):
        raise TypeError("config must provide the measurement settings")
    if search is not None and not isinstance(search, DelayConfig):
        raise TypeError("search must provide the peak search settings")

    peak, warning = _peak_lag(samples, offset, config.sample_rate_hz, peak_lag_samples, search)
    # 編集できるFFT窓は目印を仮置きできるが、残響解析では到来の代用にしない。
    peak_found = not warning
    counts = config.sample_counts()
    # Farina (2000) p.6 の Δt₂ = T ln(2) / ln(f₂/f₁) を標本単位で評価する。
    # Tには励振生成と同じ整数化後の有音長を使い、前後無音や反復数は含めない。
    span = (config.stop_frequency_hz - config.start_frequency_hz) / config.start_frequency_hz
    log_ratio = math.log1p(span)
    if not math.isfinite(log_ratio) or log_ratio <= 0:
        raise ValueError("スイープの周波数比を計算できません。")
    separation = counts.sweep_samples * math.log(2) / log_ratio

    # 第2高調波と基本波の予測中心から等距離を開始点とする。
    # 1オクターブ以下では両者の共通帯域がないため、先行幅を有音長の半分に制限。
    half_gap = max(1, round(min(separation, counts.sweep_samples) / 2))
    if span <= 1:
        warning += "スイープが1オクターブ以下のため、高調波の分離は確認できません。"
    elif separation <= 2:
        warning += "主ピークと第2高調波の予測間隔が短いため、範囲を確認してください。"
    start = max(-offset, peak - half_gap)

    # 励振の最終標本が録音内に残る最大の整数遅延は後無音の標本数。
    # 主ピークの遅れは既にこの期間を消費しているので、終端に足さない。
    last = counts.post_silence_samples
    if last <= peak:
        last = peak + half_gap
        warning += "再生後の録音が短いため、主ピークより後の範囲を確認してください。"
    stop = min(samples.size - offset, last + 1)
    return FundamentalGate(start, stop, peak, peak - separation, warning, peak_found)


def taper_alpha(
    start_lag: int, stop_lag: int, sample_rate_hz: float, peak_lag_samples: int
) -> float:
    """両端で最大10 msずつ減衰させる対称Tukey窓の比率を返す。"""
    start = _integer("start_lag", start_lag, minimum=-sys.maxsize)
    stop = _integer("stop_lag", stop_lag, minimum=-sys.maxsize)
    peak = _integer("peak_lag_samples", peak_lag_samples, minimum=-sys.maxsize)
    rate = _finite_real("sample_rate_hz", sample_rate_hz)
    if rate <= 0 or stop - start < 2:
        raise ValueError("正のサンプルレートと2標本以上の範囲が必要です。")

    # 対称窓の長さNにはN−1区間がある。中央の少なくとも半分は重み1にする。
    # 手動で端をピークへ寄せても、選択内の主ピークそのものは弱めない。
    intervals = stop - start - 1
    edge = min(round(0.010 * rate), intervals // 4)
    if start <= peak < stop:
        edge = min(edge, peak - start, stop - 1 - peak)
    return 2 * edge / intervals
