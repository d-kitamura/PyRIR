"""二乗IRの局所平均から雑音と響きの境目を探す（Lundeby型、調査報告 §5.2）。

積分後の曲線に直線を当てて求める残響時間とは区別する。ここでの傾きは
積分終端を決め、終端より後のエネルギーを補うためにだけ使う。
"""

import math
from dataclasses import dataclass

import numpy as np

from pyrir._decay_models import NoiseEstimate
from pyrir.arrays import Float64Array

_MAX_ITERATIONS = 30
_SHORT = "響きが消えた後の雑音を確認できません。再生後の録音時間を延ばしてください。"
_TOO_FEW = "減衰を追える区間が短く、雑音との交点が分かりません。"
_NOISE_MISSING = "末尾の雑音の大きさを推定できません。"


@dataclass(frozen=True, slots=True)
class _Line:
    slope_db_s: float
    intercept_db: float

    @property
    def drop_s(self) -> float:
        """10 dB下がるのにかかる時間 Δ。"""
        return -10 / self.slope_db_s

    def intersection(self, noise_power: float) -> float:
        return (10 * math.log10(noise_power) - self.intercept_db) / self.slope_db_s


def _line(times: Float64Array, levels: Float64Array) -> _Line | None:
    """静かな区間を間引かず、連続する5区間以上を等重みで使う。"""
    if times.size < 5 or not np.all(np.isfinite(levels)):
        return None
    center = float(times.mean())
    mean = float(levels.mean())
    x = times - center
    slope = float(np.sum(x * (levels - mean)) / np.sum(x * x))
    if slope >= 0:
        return None
    return _Line(slope, mean - slope * center)


def _blocks(
    power: Float64Array, rate_hz: float, width: int, boundary_s: float = 0.0
) -> tuple[Float64Array, Float64Array]:
    """指定した時刻に境界をそろえ、完全な区間の中央に平均パワーを置く。"""
    offset = math.floor(boundary_s * rate_hz + 0.5) % width
    count = (power.size - offset) // width
    means = power[offset : offset + count * width].reshape(count, width).mean(axis=1)
    times = (np.arange(count) * width + offset + (width - 1) / 2) / rate_hz
    # ゼロは −∞ として残す。人工的な下限値が雑音として採用されないようにする。
    with np.errstate(divide="ignore"):
        levels = 10 * np.log10(means)
    times.flags.writeable = levels.flags.writeable = False
    return times, levels


def _floor(samples: Float64Array, minimum: int) -> tuple[float | None, str]:
    if samples.size < minimum:
        return None, _SHORT
    # 低域では相関が強いので、3分割して比較する前に帯域幅に応じた長さを要求する。
    thirds = [float(part.mean()) for part in np.array_split(samples, 3)]
    if min(thirds) <= 0:
        return None, _NOISE_MISSING
    if 10 * (math.log10(max(thirds)) - math.log10(min(thirds))) > 3:
        return (
            None,
            "後半で雑音の大きさが変化しています。録音中の物音や響きの残りを確認してください。",
        )
    return float(samples.mean()), ""


def estimate_noise(
    power: Float64Array,
    rate_hz: float,
    center_hz: float | None,
    bandwidth_hz: float | None,
) -> NoiseEstimate:
    """観測可能な範囲の二乗IRを受け取り、交点を範囲の先頭からの秒数で返す。

    入力は濾波済み・二乗済みの有限な倍精度列。バンド指定は広帯域ならともに
    None、オクターブ帯なら公称値に丸める前の中心周波数と帯域幅を用いる。
    """
    initial_s = 0.03 if center_hz is None else 0.01 + 0.8 / center_hz
    initial = math.floor(initial_s * rate_hz + 0.5)
    if initial < 1 or power.size < initial:
        empty = np.empty(0, dtype=np.float64)
        empty.flags.writeable = False
        return NoiseEstimate(empty, empty, reason=_SHORT)
    times, levels = _blocks(power, rate_hz, initial)
    iteration = 0

    def failed(reason: str) -> NoiseEstimate:
        # 途中の近似直線を次の積分処理に渡さず、どこまで追えたかの表示は残す。
        return NoiseEstimate(times, levels, iterations=iteration, reason=reason)

    # フィルタを通す前のゼロ列は呼出元で除く。二乗後も末尾が無音なら推定しない。
    if not power[-max(1, math.floor(0.001 * rate_hz + 0.5)) :].any():
        return failed(_NOISE_MISSING)
    # 末尾10%は反復の出発点に限る。定常性や長さは交点を見積もってから調べる。
    noise = float(power[power.size * 9 // 10 :].mean())
    if noise <= 0:
        return failed(_NOISE_MISSING)
    peak = int(levels.argmax())
    peak_s = float(times[peak])
    quiet = levels[peak:] < 10 * math.log10(noise) + 10
    ends = np.flatnonzero(quiet[:-1] & quiet[1:])
    if ends.size == 0:
        return failed(_SHORT)
    end = peak + int(ends[0])
    line = _line(times[peak:end], levels[peak:end])
    if line is None:
        return failed(_TOO_FEW)

    minimum = max(3, math.ceil(0.1 * rate_hz), initial * 6)
    if bandwidth_hz is not None:
        minimum = max(minimum, math.ceil(90 * rate_hz / bandwidth_hz))

    crossing = line.intersection(noise)
    drop = line.drop_s
    previous_close = False
    while iteration < _MAX_ITERATIONS:
        iteration += 1
        if crossing <= peak_s or crossing + drop >= power.size / rate_hz:
            return failed(_SHORT)
        # 予測した信号が雑音より10 dB以上小さくなる時刻から雑音を測り直す。
        start = math.ceil((crossing + drop) * rate_hz)
        updated, reason = _floor(power[start:], minimum)
        if updated is None:
            return failed(reason)

        width = math.floor(drop * rate_hz / 5 + 0.5)
        if width < 1:
            return failed(_TOO_FEW)
        # 0秒に固定すると区間長が1標本動くだけで終盤の境界が大きくずれる。
        # そこで交点の手前10 dBの時刻を区間の境界とし、30～10 dB手前を使う。
        times, levels = _blocks(power, rate_hz, width, crossing - drop)
        fit = (times >= max(peak_s, crossing - 3 * drop)) & (times <= crossing - drop)
        fitted_times = times[fit]
        line = _line(fitted_times, levels[fit])
        if line is None or fitted_times[-1] - fitted_times[0] < line.drop_s:
            return failed(_TOO_FEW)

        new_crossing = line.intersection(updated)
        close = (
            abs(new_crossing - crossing) <= width / (2 * rate_hz)
            and abs(10 * (math.log10(updated) - math.log10(noise))) <= 0.2
            and abs(drop / line.drop_s - 1) <= 0.02
        )
        if close and previous_close:
            break
        previous_close = close
        # 揺れの大きい狭帯域で区間が行き来しないよう、次に探す位置と長さだけを
        # 1/4ずつ動かす。返す直線や雑音、積分対象の波形そのものは平滑化しない。
        crossing += (new_crossing - crossing) / 4
        drop += (line.drop_s - drop) / 4
        noise = updated
    else:
        return failed("響きと雑音の境目が安定しません。")

    # 最終の回帰直線が指定する雑音区間でも十分な長さと定常性があることを確認。
    start = math.ceil((new_crossing + line.drop_s) * rate_hz)
    final_noise, reason = _floor(power[start:], minimum)
    if final_noise is None:
        return failed(reason)
    final_s = line.intersection(final_noise)
    if abs(final_s - new_crossing) > line.drop_s * 0.02:
        return failed("響きと雑音の境目が安定しません。")

    # 交点付近の遅い反射は3分割した雑音の検査に入らないことがある。
    # 低域では短時間の平均が大きく揺れる。10 dB超の上振れだけで棄却しない。
    floor_db = 10 * math.log10(final_noise)
    if np.any(levels[times >= final_s] > floor_db + 15):
        return failed("交点より後に強い音があります。遅い反射や録音中の物音を確認してください。")
    warnings = ()
    late = times >= fitted_times[0]
    expected = np.maximum(floor_db, line.slope_db_s * times[late] + line.intercept_db)
    if np.any(levels[late] > expected + 10):
        warnings = ("後半に予想より強い音があります。減衰の形を確認してください。",)
    return NoiseEstimate(
        times,
        levels,
        noise_power=final_noise,
        intersection_s=final_s,
        slope_db_s=line.slope_db_s,
        intercept_db=line.intercept_db,
        iterations=iteration,
        warnings=warnings,
    )
