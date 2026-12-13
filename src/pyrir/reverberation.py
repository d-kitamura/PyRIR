"""全長IRから1経路の残響エネルギー減衰曲線と残響時間を求める。

根拠と前提は docs/research/p7-4-reverberation.md。主ピークは探索の目印であり、
直接音の同定や室全体の代表値・規格適合を保証しない。録音・FFTの表示設定は変えない。
"""

import math
from collections.abc import Mapping
from dataclasses import replace

import numpy as np
from scipy.signal import butter, sosfilt

from pyrir._decay_fit import _first_below, fit_decay
from pyrir._decay_models import (
    DEFAULT_BANDS,
    OCTAVES,
    WIDTHS_DB,
    BandDecay,
    DecayCurve,
    DecayFit,
    NoiseDiagnostic,
    NoiseEstimate,
    NoiseWindow,
    ReverberationResult,
)
from pyrir._decay_noise import estimate_noise
from pyrir.arrays import Float64Array
from pyrir.config import DelayConfig, MeasurementConfig, _integer
from pyrir.fundamental import FundamentalGate, propose_gate

__all__ = [
    "DEFAULT_BANDS",
    "BandDecay",
    "DecayCurve",
    "DecayFit",
    "NoiseDiagnostic",
    "NoiseEstimate",
    "NoiseWindow",
    "ReverberationResult",
    "analyze_reverberation",
]


def _onset(
    samples: np.ndarray, offset: int, gate: FundamentalGate, guard: int
) -> tuple[int, tuple[str, ...]]:
    """基本波の探索範囲で主ピークの−20 dBを初めて超える標本の1 ms前。"""
    peak = offset + gate.peak_lag_samples
    if not gate.peak_found or samples[peak] == 0:
        raise ValueError("主ピークが見つからず、残響の開始位置を決められません。")
    first = offset + gate.start_lag_samples
    segment = np.abs(samples[first : peak + 1])
    crossing = first + int(np.argmax(segment > 0.1 * float(segment[-1])))
    start = max(first, crossing - guard)
    warnings = [gate.warning] if gate.warning else []
    if crossing - guard < first:
        warnings.append("探索範囲の先頭に音があります。開始位置を確認してください。")
    elif np.any(segment[: start - first] > 0.05 * float(segment[-1])):
        warnings.append(
            "開始位置より前にも信号があります。早い到来を見落としていないか確認してください。"
        )
    return start, tuple(warnings)


def _unavailable(band_hz: int, reason: str) -> BandDecay:
    levels = np.empty(0, dtype=np.float64)
    levels.flags.writeable = False
    fits = tuple(DecayFit(width, reason=reason) for width in WIDTHS_DB)
    return BandDecay(band_hz, None, DecayCurve(levels, fits, corrected=False))


def _check_broadband(curve: DecayCurve, config: MeasurementConfig) -> DecayCurve:
    """広帯域の先頭20 dBが測定系の鋭いピークだけで落ちるときは回帰を採用しない。"""
    if not curve.corrected:
        return curve
    first = _first_below(curve.levels_db, 5)
    last = _first_below(curve.levels_db, 25)
    if first is None or last is None:
        return curve
    # 3種類ともこの急落を含む。逆処理の実効カーネルだけでもその後の裾に
    # 長い傾きが現れた。開始感度の1 msと、幅BでBT=16となるTの1/3を下限にする。
    bandwidth = config.passband_stop_hz - config.passband_start_hz
    if (last - first) / config.sample_rate_hz >= max(0.001, 16 / (3 * bandwidth)):
        return curve
    reason = "最初の20 dBが急に下がり、測定系の応答と部屋の響きを区別できません。"
    return replace(curve, fits=tuple(DecayFit(w, reason=reason) for w in WIDTHS_DB))


def _analyze_band(
    band_hz: int,
    config: MeasurementConfig,
    data: Float64Array,
    start: int,
    guard: int,
) -> BandDecay:
    """dataは同じ終端のまま開始感度を調べられるよう、最大1 ms長く取った区間。"""
    rate = config.sample_rate_hz
    center = bandwidth = sos = None
    if band_hz:
        center = 1_000 * 10 ** (0.3 * (OCTAVES.index(band_hz) - 3))
        low, high = center * 10 ** (-0.15), center * 10**0.15
        if low < config.passband_start_hz or high > config.passband_stop_hz:
            return _unavailable(band_hz, "帯域の一部が測定時の評価帯域から外れます。")
        bandwidth = high - low
        # 低域原型3次→帯域通過6次。往復処理では到来前にも響き、振幅特性も変わる。
        sos = butter(3, [low, high], btype="bandpass", fs=rate, output="sos")

    def evaluate(first: int, *, check_noise: bool) -> tuple[NoiseEstimate, DecayCurve]:
        # 立ち上がりが変わるたびにゼロ初期状態から濾波する。二乗した後に帯域分割しない。
        wave = data[first:]
        filtered = wave if sos is None else sosfilt(sos, wave)
        power = np.square(filtered)
        estimate = estimate_noise(power, rate, center, bandwidth)
        curve = fit_decay(power, rate, bandwidth, estimate, check_noise=check_noise)
        if not band_hz:
            curve = _check_broadband(curve, config)
        return estimate, curve

    estimate, curve = evaluate(start, check_noise=True)
    if not any(fit.time_s is not None for fit in curve.fits):
        return BandDecay(band_hz, estimate, curve)

    # 先頭付近の強い到来やフィルタ過渡が、時間と採否に及ぼす影響を測定ごとに確認。
    fits = list(curve.fits)
    note = "開始位置を1 ms変えると、残響時間や算出の可否が変わります。"
    for trial_start in (start - guard, start + guard):
        if trial_start < 0 or trial_start >= data.size:
            continue
        _, trial = evaluate(trial_start, check_noise=False)
        for index, other in enumerate(trial.fits):
            fit = fits[index]
            if fit.time_s is None or note in fit.warnings:
                continue
            if other.time_s is None or abs(other.time_s / fit.time_s - 1) > 0.05:
                fits[index] = replace(fit, warnings=(*fit.warnings, note))
    return BandDecay(band_hz, estimate, replace(curve, fits=tuple(fits)))


def analyze_reverberation(
    samples: np.ndarray,
    offset_samples: int,
    config: MeasurementConfig,
    *,
    peak_lag_samples: float | None = None,
    search: DelayConfig | Mapping[str, float] | None = None,
    bands: tuple[int, ...] = DEFAULT_BANDS,
    memory_budget_bytes: int = 4 * 1024**3,
) -> ReverberationResult:
    """未補正の全長IR（実数1次元）と測定時の条件から残響時間を推定する。

    offset_samplesは逆フィルタの既知オフセットD。既定は1オクターブ6帯域と
    広帯域（0）。各区間の回帰が成立しなければtime_sはNoneでreasonに理由を返す。
    間引き・窓掛け・I/O遅延補正済みの配列は渡さない。反復数で録音長を延ばさない。
    """
    if not isinstance(config, MeasurementConfig):
        raise TypeError("config must be a MeasurementConfig")
    bands = tuple(_integer("band_hz", band, minimum=0) for band in bands)
    if not bands or not set(bands) <= set(DEFAULT_BANDS) or len(set(bands)) != len(bands):
        raise ValueError(
            "公称125 Hz～4 kHzの1オクターブ帯域と広帯域（0）から重複なく選んでください。"
        )
    budget = _integer("memory_budget_bytes", memory_budget_bytes, minimum=1)
    offset = _integer("offset_samples", offset_samples, minimum=0)
    rate = config.sample_rate_hz
    gate = propose_gate(samples, offset, config, peak_lag_samples=peak_lag_samples, search=search)
    # 遅延した励振最終標本が録音の末尾に届くまで。FFT用の救済範囲や
    # 逆フィルタと録音の重なりが減っていく末尾の標本を雑音推定に使わない。
    post = config.sample_counts().post_silence_samples
    stop = min(samples.size, offset + post + 1)
    if post == 0 or offset + gate.peak_lag_samples >= stop - 1:
        raise ValueError("主ピーク後の録音が足りません。再生後の録音時間を延ばしてください。")
    guard = max(1, math.floor(0.001 * rate + 0.5))
    start, warnings = _onset(samples, offset, gate, guard)
    first = max(offset + gate.start_lag_samples, start - guard)
    # 保存する各帯域の曲線に加え、作業中の濾波・二乗・累積和・回帰・感度検査を見積もる。
    if (stop - first) * 8 * (3 * len(bands) + 24) > budget:
        raise MemoryError("残響時間の計算に必要な配列がメモリ予算を超えます。")
    # 帯域フィルタを通すと無音の埋め草にも過渡応答が残る。先に連続した末尾の
    # 完全なゼロ（1 ms以上）を除外し、残った区間だけで雑音を確認できるか判定する。
    if stop - first >= guard and not samples[stop - guard : stop].any():
        stop -= int(np.argmax(samples[first:stop][::-1] != 0))
        warnings += ("末尾にゼロが続くため、その手前までを解析しました。",)
    data = np.array(samples[first:stop], dtype=np.float64, copy=True)
    reference = max(abs(float(data.min())), abs(float(data.max())))
    data /= reference
    results = tuple(_analyze_band(band, config, data, start - first, guard) for band in bands)
    return ReverberationResult(
        rate_hz=rate,
        start_lag_samples=start - offset,
        stop_lag_samples=stop - offset,
        bands=results,
        reference_amplitude=reference,
        warnings=warnings,
    )
