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


def _line_statistics(y: Float64Array, rate_hz: float) -> tuple[float, float, float, float]:
    """等間隔の全標本を使い、中心化した時刻を原点として傾きと残差を求める。"""
    count = y.size
    x = np.arange(count, dtype=np.float64) - (count - 1) / 2
    mean = float(y.mean())
    centered = y - mean
    gradient = float(np.sum(x * centered) / np.sum(x * x))
    slope_db_s = gradient * rate_hz
    residual = centered - gradient * x
    error = float(np.sum(residual * residual))
    total = float(np.sum(centered * centered))
    r_squared = 1.0 - error / total if total > 0 else 0.0
    return slope_db_s, mean, r_squared, math.sqrt(error / count)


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

    slope_db_s, mean, r_squared, rms = _line_statistics(levels[first : last + 1], rate_hz)
    if not math.isfinite(slope_db_s) or slope_db_s >= 0:
        return DecayFit(width_db, reason="この区間では右下がりの直線が得られません。")
    time_s = -60.0 / slope_db_s
    if bandwidth_hz is not None and bandwidth_hz * time_s <= 16.0:
        return DecayFit(width_db, reason="響きが短く、この帯域のフィルタの響きと区別できません。")

    return DecayFit(
        width_db=width_db,
        time_s=time_s,
        start=first,
        stop=last + 1,
        slope_db_s=slope_db_s,
        intercept_db=mean - slope_db_s * (first + last) / (2 * rate_hz),
        r_squared=r_squared,
        residual_rms_db=rms,
        tail_fraction=10.0 ** (-tail_gap_db / 10),
        warnings=(f"減衰曲線が回帰直線から離れています（R² {r_squared:.5f}、目安0.99以上）。",)
        if r_squared < 0.99
        else (),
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


def _uncorrected_time(levels: Float64Array, rate_hz: float, width: int) -> float | None:
    """末尾まで全て響きとみなした場合の感度検査専用。表示値の代用にはしない。"""
    first = _first_below(levels, 5)
    last = _first_below(levels, 5 + width)
    if first is None or last is None or last - first < 2:
        return None
    slope, *_ = _line_statistics(levels[first : last + 1], rate_hz)
    return -60 / slope if slope < 0 else None


def _check_variation(
    fit: DecayFit, trials: list[float | None], raw_levels: Float64Array, rate_hz: float
) -> DecayFit:
    """局所推定では、交点が動く場合と補正に頼らない場合の両方を調べる。"""
    if fit.time_s is None:
        return fit
    depth = 5 + fit.width_db
    if None in trials:
        return DecayFit(
            fit.width_db, reason=f"雑音の見積もりを変えると、−{depth} dBまで安定して測れません。"
        )
    noise_change = 100 * max(abs(value / fit.time_s - 1) for value in trials)
    raw = _uncorrected_time(raw_levels, rate_hz, fit.width_db)
    tail_change = None if raw is None else 100 * abs(raw / fit.time_s - 1)
    if noise_change > 5:
        reason = "雑音の見積もりを変えると、残響時間が5%を超えて変わります。"
    elif tail_change is None:
        reason = f"雑音が変動し、補正前の曲線で−{depth} dBまで確かめられません。"
    elif tail_change > 5:
        reason = "雑音が変動し、補正せず末尾まで含めると残響時間が5%を超えて変わります。"
    else:
        note = (
            "雑音が変動しています。雑音の推定値や積分範囲を変えても、残響時間の変化は5%以内です。"
        )
        return replace(
            fit,
            noise_change_pct=noise_change,
            tail_change_pct=tail_change,
            warnings=(*fit.warnings, note),
        )
    return DecayFit(
        fit.width_db, reason=reason, noise_change_pct=noise_change, tail_change_pct=tail_change
    )


def _check_noise(
    power: Float64Array,
    rate_hz: float,
    bandwidth_hz: float | None,
    estimate: NoiseEstimate,
    fits: list[DecayFit],
) -> list[DecayFit]:
    """後期直線を固定し、雑音水準ごとに交点・補完・逆積分・回帰をやり直す。"""
    window = estimate.window
    shifts = {-1.0, 1.0}
    if window:
        shifts.update(window.check_bounds_db)
    times = [[] for _ in fits]
    for shift in sorted(shifts):
        trial = _corrected(power, rate_hz, bandwidth_hz, estimate, shift)
        for index, values in enumerate(times):
            values.append(trial.fits[index].time_s if trial is not None else None)

    if window:
        # 補正なしで観測された後半をすべて含める、意図的に厳しい比較。
        # 暗騒音の一部と思った信号が実は弱く長い残響だった場合にも備える。
        raw_levels = _levels(_integrate(power, rate_hz, 0.0, 0.0))
        return [
            _check_variation(fit, values, raw_levels, rate_hz)
            for fit, values in zip(fits, times, strict=True)
        ]

    # 安定時の±1 dB試算は従来どおり注意に留める。
    for index, fit in enumerate(fits):
        if fit.time_s and any(t is None or abs(t / fit.time_s - 1) > 0.05 for t in times[index]):
            note = "雑音の見積もりを1 dB変えると、残響時間や算出の可否が変わります。"
            fits[index] = replace(fit, warnings=(*fit.warnings, note))
    return fits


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
    if (check_noise or estimate.window) and any(f.time_s is not None for f in fits):
        fits = _check_noise(power, rate_hz, bandwidth_hz, estimate, fits)
    # 保留した値と他の指標を比べて注意を出さない。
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

    return replace(curve, fits=tuple(fits))
