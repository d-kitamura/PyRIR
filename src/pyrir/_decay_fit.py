"""雑音と有限長を補正したシュレーダー積分、減衰曲線の回帰と成立条件。

docs/research/p7-4-reverberation.md §5.3–5.4。帯域ごとの解析開始候補を標本0とする。
後期の二乗IRに当てた直線は補完用。残響時間は積分後のdB値から別に推定する。
"""

import math
from dataclasses import dataclass, replace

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


@dataclass(frozen=True, slots=True, eq=False)
class _LateCheck:
    """遅い減衰を再推定したときの初期側の検査。雑音水準の試算ごとに作り直す。"""

    start_s: float
    power: Float64Array
    noise: float


def _fit_interval(
    levels: Float64Array,
    width_db: int,
    rate_hz: float,
    bandwidth_hz: float | None,
    margin_db: float,
    intersection_s: float,
    late_slope_db_s: float,
    *,
    retry: _LateCheck | None = None,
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
    if retry is not None:
        # 二段減衰で後期直線を初期まで外挿すると、初期に強い成分を見落とす。
        # 後半を再推定したときは、回帰下端から先の実測パワーでも余裕を要求する。
        stop = last + math.ceil(3 * rate_hz / bandwidth_hz)
        if stop / rate_hz > retry.start_s:
            return DecayFit(
                width_db, reason="後半の響きを推定し直した区間に近く、安定して測れません。"
            )
        measured = float(retry.power[last:stop].mean()) - retry.noise
        local_gap_db = (
            10 * (math.log10(measured) - math.log10(retry.noise)) if measured > 0 else -math.inf
        )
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


def _tail_at(cutoff: int, rate_hz: float, noise: float, crossing: float, slope: float) -> float:
    """終端Kは除外する先頭。交点の信号パワーは雑音と等しい。

    Kを交点の前後に移した試算でも、同じ後期直線上のKでの予測値から
    離散の無限等比和を計算し、標本和と同様に秒の単位にそろえる。
    """
    power_at_cutoff = noise * 10.0 ** (slope * (cutoff / rate_hz - crossing) / 10)
    one_minus_ratio = -math.expm1(math.log(10) * slope / (10 * rate_hz))
    return power_at_cutoff / (rate_hz * one_minus_ratio)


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

    tail = _tail_at(cutoff, rate_hz, noise, crossing, slope)
    if not math.isfinite(tail) or tail <= 0:
        return None
    energy = _integrate(power[:cutoff], rate_hz, noise, tail)
    if not math.isfinite(energy[0]) or energy[0] <= 0:
        return None
    margin = 10 * (math.log10(energy[0]) - math.log10(tail))
    levels = _levels(energy)
    retry = None
    if estimate.late_start_s is not None:
        retry = _LateCheck(estimate.late_start_s, power, noise)
    fits = tuple(
        _fit_interval(levels, width, rate_hz, bandwidth_hz, margin, crossing, slope, retry=retry)
        for width in WIDTHS_DB
    )
    return DecayCurve(levels, fits, corrected=True, tail_energy=tail, margin_db=margin)


def _trial_time(levels: Float64Array, rate_hz: float, width: int) -> float | None:
    """感度検査と無補正の参考値用。試算ごとに−5 dBと回帰下端を探し直す。"""
    first = _first_below(levels, 5)
    last = _first_below(levels, 5 + width)
    if first is None or last is None or last - first < 2:
        return None
    slope, *_ = _line_statistics(levels[first : last + 1], rate_hz)
    return -60 / slope if math.isfinite(slope) and slope < 0 else None


def _endpoint_trials(
    power: Float64Array, rate_hz: float, estimate: NoiseEstimate
) -> list[Float64Array]:
    """交点と雑音を固定し、積分終端だけを前後に動かす。D084参照。"""
    crossing = estimate.intersection_s
    noise = estimate.noise_power
    slope = estimate.slope_db_s
    drop = -10.0 / slope
    trials = []
    for end in (crossing - drop, crossing + drop):
        # 移動した終端は仮の打切り位置。ここを新たな雑音との交点とはみなさない。
        cutoff = math.floor(end * rate_hz + 0.5)
        if not 0 < cutoff <= power.size:
            trials.append(np.empty(0))
            continue
        tail = _tail_at(cutoff, rate_hz, noise, crossing, slope)
        trials.append(_levels(_integrate(power[:cutoff], rate_hz, noise, tail)))

    return trials


def _post_energy(power: Float64Array, rate_hz: float, estimate: NoiseEstimate) -> float:
    """後期の観測から、見落とした可能性のあるエネルギーを試算する（正解の上限ではない）。"""
    crossing = estimate.intersection_s
    slope = estimate.slope_db_s
    noise = estimate.noise_power
    drop = -10.0 / slope
    # 交点を早く見積もると弱く長い響きを雑音と取り違える。末尾の方が静かなら
    # その水準までしか差し引かず、交点以後にどの程度のエネルギーが残り得るか調べる。
    # 観測を延ばすほど雑音を積み上げてしまわないよう、後期直線の60 dB分で打ち切る。
    start = math.ceil((crossing + drop) * rate_hz)
    floor = noise
    if power.size - start >= 3:
        early, _, late = np.array_split(power[start:], 3)
        floor = min(noise, float(late.mean()))
        # 交点から十分離れた後も前後の差が1 dBを超えて下降する場合は、
        # 弱い響きが混じった可能性を考え、差し引く量をさらに1 dB小さくする。
        if float(early.mean()) > float(late.mean()) * 10**0.1:
            floor *= 10**-0.1
    first = math.floor(crossing * rate_hz + 0.5)
    # 交点から離れた場所で続く弱い音は、短区間の最大値だけでは拾えない。
    # 同じ音を複数の区間が含み得るため、合計せず最大の試算を採る。
    largest = estimate.delayed_energy
    for step in range(1, 7):
        last = min(power.size, math.floor((crossing + step * drop) * rate_hz + 0.5))
        # 各標本では負の値も含める。補完は同じ後期直線を使い、二重に足さない。
        excess = float(np.sum(power[first:last] - floor)) / rate_hz
        largest = max(largest, excess + _tail_at(last, rate_hz, noise, crossing, slope))
        if last == power.size:
            break
    # 大きく遅れた反射は、交点直後だけの積分では見落とし得る。
    # 雑音を10 dB超上回る点の前後Δも調べ、間の静かな時間を含めずに比較する。
    high = (estimate.times_s >= crossing) & (estimate.levels_db > 10 * math.log10(noise) + 10)
    for center in estimate.times_s[high]:
        lo = max(first, math.floor((center - drop) * rate_hz))
        hi = math.ceil((center + drop) * rate_hz)
        largest = max(largest, float(np.sum(power[lo:hi] - floor)) / rate_hz)
    return largest


def _change_pct(reference: float, values: list[float | None]) -> float | None:
    if any(value is None or not math.isfinite(value) for value in values):
        return None
    return 100 * max(abs(value / reference - 1) for value in values)


@dataclass(frozen=True, slots=True, eq=False)
class _TailTrials:
    """3つの回帰で共有する試算。時間差を求める曲線と参考用の量を分けて保持する。"""

    endpoints: list[Float64Array]
    replacements: list[Float64Array]
    post_to_tail: float
    raw_levels: Float64Array


def _tail_trials(
    power: Float64Array, rate_hz: float, estimate: NoiseEstimate, tail_energy: float
) -> _TailTrials:
    """交点の先に響きが残ると仮定し、そのエネルギーを変えて再積分する（D085）。"""
    cutoff = math.floor(estimate.intersection_s * rate_hz + 0.5)
    post = _post_energy(power, rate_hz, estimate)
    # 交点前の同じ標本だけを使い、公称の補完量CをPで置き換える。CとPを足すと
    # 交点以降を二重に数えてしまう。先頭のエネルギーも変わるので毎回正規化する。
    # 弱い反射が雑音に埋もれ、Pを過小に見積もる例に備えて2P（約+3 dB）も試す。
    replacements = [
        _levels(_integrate(power[:cutoff], rate_hz, estimate.noise_power, amount))
        for amount in (post, 2 * post)
    ]
    return _TailTrials(
        _endpoint_trials(power, rate_hz, estimate),
        replacements,
        post / tail_energy,
        _levels(_integrate(power, rate_hz, 0.0, 0.0)),
    )


def _check_variation(
    fit: DecayFit,
    trials: list[float | None],
    tails: _TailTrials,
    rate_hz: float,
    retry: bool,
) -> DecayFit:
    """公称値の回帰区間ごとに判定する。全長の無補正積分は診断に限る。"""
    if fit.time_s is None:
        return fit
    depth = 5 + fit.width_db
    noise_change = _change_pct(fit.time_s, trials)

    def sensitivity(curves: list[Float64Array]) -> float | None:
        return _change_pct(
            fit.time_s, [_trial_time(levels, rate_hz, fit.width_db) for levels in curves]
        )

    endpoint_change = sensitivity(tails.endpoints)
    post_change = sensitivity(tails.replacements)
    raw = _trial_time(tails.raw_levels, rate_hz, fit.width_db)
    # tail_fraction = 公称の補完量 / 回帰下端の残存エネルギー。
    post_pct = 100 * tails.post_to_tail * fit.tail_fraction
    reason = ""
    if noise_change is None:
        reason = f"雑音の見積もりを変えると、−{depth} dBまで安定して測れません。"
    elif noise_change > 5:
        reason = "雑音の見積もりを変えると、残響時間が5%を超えて変わります。"
    elif endpoint_change is None:
        reason = f"積分の終端を変えると、−{depth} dBまで安定して測れません。"
    elif endpoint_change > 5:
        reason = "積分の終端を変えると、残響時間が5%を超えて変わります。"
    elif post_change is None:
        reason = f"交点より後の響きを見積もり直すと、−{depth} dBまで安定して測れません。"
    elif post_change > 5:
        reason = "交点より後の響きを見積もり直すと、残響時間が5%を超えて変わります。"
    if reason:
        result = DecayFit(fit.width_db, reason=reason)
    else:
        note = "雑音の推定値、積分の終端、交点後の響きの見積もりを変えても、残響時間の変化は5%以内です。"
        if not retry:
            note = "後半の音の強さに変化があります。" + note
        result = replace(fit, warnings=(*fit.warnings, note))
    return replace(
        result,
        noise_change_pct=noise_change,
        endpoint_change_pct=endpoint_change,
        post_energy_pct=post_pct,
        post_change_pct=post_change,
        tail_change_pct=None if raw is None else 100 * abs(raw / fit.time_s - 1),
    )


def _check_noise(
    power: Float64Array,
    rate_hz: float,
    bandwidth_hz: float | None,
    estimate: NoiseEstimate,
    curve: DecayCurve,
) -> list[DecayFit]:
    """後期直線を固定し、雑音水準ごとに交点・補完・逆積分・回帰をやり直す。"""
    fits = list(curve.fits)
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
        tails = _tail_trials(power, rate_hz, estimate, curve.tail_energy)
        return [
            _check_variation(fit, values, tails, rate_hz, estimate.late_start_s is not None)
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
        fits = _check_noise(power, rate_hz, bandwidth_hz, estimate, curve)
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
