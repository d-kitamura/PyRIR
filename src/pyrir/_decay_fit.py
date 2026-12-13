"""雑音と有限長を補正したシュレーダー積分、減衰曲線の回帰と成立条件。

docs/research/p7-4-reverberation.md §5.3–5.4。帯域ごとの解析開始候補を標本0とする。
後期の二乗IRに当てた直線は補完用。残響時間は積分後のdB値から別に推定する。
"""

import math
from dataclasses import replace

import numpy as np

from pyrir._decay_models import WIDTHS_DB, DecayCurve, DecayFit, NoiseEstimate
from pyrir.arrays import Float64Array

# ちょうど−35 dB等の標本が累積和の丸めだけで次の標本に移るのを避ける。
# 時間差も後期傾きでdBに換算して比較する。1標本分の猶予は設けない。
_ROUNDOFF_DB = 1e-10
_HEADROOM_DB = 10.0


def _integrate(
    power: Float64Array, rate_hz: float, noise_power: float, tail_energy: float
) -> Float64Array:
    """含める最後の標本から逆向きに積算する。powerは既に二乗済み。"""
    # 差の負値を0に丸めると、純粋な正規雑音でも約48%のパワーが残る。
    energy = np.subtract(power, noise_power, dtype=np.float64)
    np.cumsum(energy[::-1], out=energy[::-1])
    energy /= rate_hz
    energy += tail_energy
    return energy


def _levels(energy: Float64Array) -> Float64Array:
    """積分結果の作業領域を先頭基準のdB列に変換する。欠落点を飛び越えない。"""
    invalid = (energy <= 0) | ~np.isfinite(energy)
    if invalid.any():
        energy = energy[: int(invalid.argmax())]
    if energy.size:
        np.log10(energy, out=energy)
        energy -= energy[0]
        energy *= 10.0
    energy.flags.writeable = False
    return energy


def _first_below(levels: Float64Array, depth_db: int) -> int | None:
    # 減算後のEDCは単調とは限らないので、二分探索や最近傍の点を使わない。
    reached = levels <= -depth_db + _ROUNDOFF_DB
    return int(reached.argmax()) if reached.any() else None


def _fit_interval(
    levels: Float64Array,
    width_db: int,
    rate_hz: float,
    bandwidth_hz: float | None,
    margin_db: float,
    intersection_s: float,
    late_slope_db_s: float,
) -> DecayFit:
    """−5 dBから指定した下端まで、両端の標本を含めて回帰する。"""
    depth = 5 + width_db
    first = _first_below(levels, 5)
    last = _first_below(levels, depth)
    if first is None or last is None:
        return DecayFit(width_db, reason=f"評価できる範囲では−{depth} dBまで下がりません。")
    count = last - first + 1
    if count < 3:
        return DecayFit(width_db, reason="急激に下がり、傾きを求める標本が足りません。")

    # 下端を大きく飛び越えた場合も、実際の標本に対して補完項が10%以下か確認。
    # 局所パワーが雑音より10 dB以上高いことも要求する。二段減衰では両者が異なる。
    tail_gap_db = margin_db + float(levels[last])
    local_gap_db = late_slope_db_s * (last / rate_hz - intersection_s)
    if min(margin_db - depth, tail_gap_db, local_gap_db) < _HEADROOM_DB - _ROUNDOFF_DB:
        return DecayFit(
            width_db, reason=f"−{depth} dB付近では雑音や末尾の補完の影響が大きすぎます。"
        )

    # 等間隔の全標本を使う。標本番号を中心化し、同じ原点で残差を求める。
    x = np.arange(count, dtype=np.float64) - (count - 1) / 2
    y = levels[first : last + 1]
    mean = float(y.mean())
    centered = y - mean
    gradient = float(np.sum(x * centered) / np.sum(x * x))
    slope_db_s = gradient * rate_hz
    if not math.isfinite(slope_db_s) or slope_db_s >= 0:
        return DecayFit(width_db, reason="この区間では右下がりの直線が得られません。")
    time_s = -60.0 / slope_db_s
    if bandwidth_hz is not None and bandwidth_hz * time_s <= 16.0:
        return DecayFit(width_db, reason="響きが短く、この帯域のフィルタの響きと区別できません。")

    residual = centered - gradient * x
    error = float(np.sum(residual * residual))
    r_squared = 1.0 - error / float(np.sum(centered * centered))
    return DecayFit(
        width_db=width_db,
        time_s=time_s,
        start=first,
        stop=last + 1,
        slope_db_s=slope_db_s,
        intercept_db=mean - gradient * (first + last) / 2,
        r_squared=r_squared,
        residual_rms_db=math.sqrt(error / count),
        tail_fraction=10.0 ** (-tail_gap_db / 10),
        warnings=("減衰曲線が回帰直線から離れています。",) if r_squared < 0.99 else (),
    )


def _corrected(
    power: Float64Array,
    rate_hz: float,
    bandwidth_hz: float | None,
    estimate: NoiseEstimate,
    noise_shift_db: float,
) -> DecayCurve | None:
    """後期直線を固定し、想定した雑音水準との交点から補正と回帰をやり直す。"""
    slope = estimate.slope_db_s
    noise = estimate.noise_power
    crossing = estimate.intersection_s
    if slope is None or slope >= 0 or noise is None or noise <= 0 or crossing is None:
        return None
    noise *= 10.0 ** (noise_shift_db / 10)
    crossing += noise_shift_db / slope
    if not 0 < crossing < power.size / rate_hz:
        return None
    cutoff = math.floor(crossing * rate_hz + 0.5)
    if cutoff < 1:
        return None

    # K=cutoffは除外する先頭。丸め前の交点での信号パワーは雑音パワーに等しい。
    # Kでの予測値から無限等比和を計算し、標本和と同様に秒の単位にそろえる。
    power_at_cutoff = noise * 10.0 ** (slope * (cutoff / rate_hz - crossing) / 10)
    one_minus_ratio = -math.expm1(math.log(10) * slope / (10 * rate_hz))
    tail = power_at_cutoff / (rate_hz * one_minus_ratio)
    if not math.isfinite(tail) or tail <= 0:
        return None
    energy = _integrate(power[:cutoff], rate_hz, noise, tail)
    if not math.isfinite(energy[0]) or energy[0] <= 0:
        return None
    margin = 10 * (math.log10(energy[0]) - math.log10(tail))
    levels = _levels(energy)
    fits = tuple(
        _fit_interval(levels, width, rate_hz, bandwidth_hz, margin, crossing, slope)
        for width in WIDTHS_DB
    )
    return DecayCurve(levels, fits, corrected=True, tail_energy=tail, margin_db=margin)


def fit_decay(
    power: Float64Array,
    rate_hz: float,
    bandwidth_hz: float | None,
    estimate: NoiseEstimate,
    *,
    check_noise: bool = True,
) -> DecayCurve:
    """解析区間の二乗IRに対し、T20・T30・60 dB幅の回帰を個別に判定する。"""
    curve = None if estimate.reason else _corrected(power, rate_hz, bandwidth_hz, estimate, 0)
    if curve is None:
        # 無補正の有限積分は雑音だけでも最後に急落する。診断用に表示し、回帰しない。
        reason = estimate.reason or "末尾を補っても有効な減衰曲線が得られません。"
        levels = _levels(_integrate(power, rate_hz, 0.0, 0.0))
        fits = tuple(DecayFit(width, reason=reason) for width in WIDTHS_DB)
        return DecayCurve(levels, fits, corrected=False)

    fits = list(curve.fits)
    t20, t30 = fits[0].time_s, fits[1].time_s
    if t20 is not None and t30 is not None:
        difference = 100 * (t30 / t20 - 1)
        if abs(difference) > 10:
            direction = "長い" if difference > 0 else "短い"
            note = (
                f"T30はT20より{abs(difference):.1f}%{direction}値です。曲線の形を確認してください。"
            )
            for index, fit in enumerate(fits[:2]):
                fits[index] = replace(fit, warnings=(*fit.warnings, note))

    # 雑音推定の感度は、時間の変化だけでなく採否の変化でも判断する。
    if check_noise and any(fit.time_s is not None for fit in fits):
        for shift_db in (-1.0, 1.0):
            shifted = _corrected(power, rate_hz, bandwidth_hz, estimate, shift_db)
            for index, fit in enumerate(fits):
                if fit.time_s is None:
                    continue
                trial = shifted.fits[index].time_s if shifted is not None else None
                if trial is None or abs(trial / fit.time_s - 1) > 0.05:
                    note = "雑音の見積もりを1 dB変えると、残響時間や算出の可否が変わります。"
                    if note not in fit.warnings:
                        fits[index] = replace(fit, warnings=(*fit.warnings, note))
    return replace(curve, fits=tuple(fits))
