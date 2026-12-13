"""二乗IRの局所平均から雑音と響きの境目を探す（Lundeby型、調査報告 §5.2）。

積分後の曲線に直線を当てて求める残響時間とは区別する。ここでの傾きは
積分終端を決め、終端より後のエネルギーを補うためにだけ使う。
"""

import math
from dataclasses import dataclass, replace

import numpy as np
from numpy.typing import NDArray

from pyrir._decay_models import NoiseDiagnostic, NoiseEstimate, NoiseWindow
from pyrir.arrays import Float64Array

_MAX_ITERATIONS = 30
_SHORT = "響きが消えた後の雑音を確認できません。再生後の録音時間を延ばしてください。"
_TOO_FEW = "減衰の傾きを確かめられず、雑音との交点を決められません。"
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


def _range_db(blocks: list[float]) -> float:
    return 10 * (math.log10(max(blocks)) - math.log10(min(blocks)))


def _floor(
    power: Float64Array, start: int, minimum: int, rate_hz: float, *, local: bool
) -> tuple[float | None, NoiseWindow | None, str]:
    """暗騒音が変動するときは交点に近い安定区間を探す（D083）。

    最小パワーの区間を選ぶと、偶然静かだった部分に偏る。交点の後、響きがさらに
    10 dB下がったと予測する時刻から順に調べ、十分長い最初の区間を使う。
    """
    samples = power[start:]
    if samples.size < minimum:
        return None, None, _SHORT
    thirds = [float(part.mean()) for part in np.array_split(samples, 3)]
    if min(thirds) <= 0:
        return None, None, _NOISE_MISSING
    if not local and _range_db(thirds) <= 3:
        return float(samples.mean()), None, ""

    # 交点推定を繰り返しても、いったん変動が見つかったら個別の検査を省略しない。
    # 最後の候補は観測の末尾に合わせる。短い余りを独立の雑音水準として使わない。
    step = max(1, minimum // 3)
    last = samples.size - minimum
    for offset in range(0, last + step, step):
        first = min(offset, last)
        candidate = samples[first : first + minimum]
        parts = [float(part.mean()) for part in np.array_split(candidate, 3)]
        if min(parts) <= 0 or _range_db(parts) > 3:
            continue
        nominal = float(candidate.mean())
        # 局所推定に採らなかった部分も含め、時間平均したパワーの幅を保存する。
        levels = [*thirds, *parts]
        for block in np.array_split(samples, samples.size // minimum):
            levels.append(float(block.mean()))
        if min(levels) <= 0:
            return None, None, _NOISE_MISSING
        window = NoiseWindow(
            (start + first) / rate_hz,
            (start + first + minimum) / rate_hz,
            10 * (math.log10(min(levels)) - math.log10(nominal)),
            10 * (math.log10(max(levels)) - math.log10(nominal)),
        )
        return nominal, window, ""
    return (
        None,
        None,
        "後半の音の強さが変わり、安定した区間が見つかりません。再生後の録音時間を延ばしてください。",
    )


def _explain(
    levels: Float64Array, line: _Line | None = None, times: Float64Array | None = None
) -> str:
    if levels.size < 5:
        return f"傾きを求めるには5点以上必要ですが、{levels.size}点しかありません。"
    if not np.all(np.isfinite(levels)):
        return "無音の区間を含むため、傾きを求められません。"
    if line is None:
        return "確認区間の直線が右下がりになりません。"
    change = -line.slope_db_s * (times[-1] - times[0])
    if round(change, 2) >= 10:
        return "確認区間の直線の低下幅がわずかに10 dBに届きません。"
    return f"確認区間の直線の低下幅は{change:.2f} dBで、必要な10 dBに届きません。"


def _delayed_energy(
    power: Float64Array, rate_hz: float, crossing: float, drop_s: float, noise: float
) -> float:
    """交点から離れた弱い反射や生活音のまとまりを検出する（D085）。"""
    # 後期直線がさらに10 dB下がる時間Δを待ち、長さ4ΔをΔ/2ずつずらす。
    # 交点直後の余韻や、低域の短い区間だけの揺らぎを拾いすぎないようにする。
    start = math.ceil((crossing + drop_s) * rate_hz)
    step = max(1, round(rate_hz * drop_s / 2))
    width = 8 * step
    tail = power[start:]
    if tail.size < width:
        return 0.0
    # 重なる部分を毎回加算せず、連続する8区間の和を求める。末尾の端数も
    # 同じ長さの窓を右端に合わせて検査する。最大の1窓だけを使う。
    count = tail.size // step
    blocks = tail[: count * step].reshape(count, step).sum(axis=1, dtype=np.float64)
    sums = np.convolve(blocks, np.ones(8), mode="valid")
    means = sums / width
    # 数秒かけて背景音が上昇する場合もある。直前の同じ長さの区間でも既に
    # 音が強ければ、その水準からさらに増えた分だけを調べる。公称の雑音は変えない。
    baseline = np.full_like(means, noise)
    baseline[8:] = np.maximum(noise, means[:-8])
    if tail.size % step:
        previous = float(tail[-2 * width : -width].mean()) if tail.size >= 2 * width else noise
        baseline = np.append(baseline, max(noise, previous))
        means = np.append(means, tail[-width:].mean())
    excess = np.where(means > baseline * 10**0.3, means - baseline, 0.0)
    return float(excess.max()) * width / rate_hz


def _retry_late(
    power: Float64Array,
    rate_hz: float,
    bandwidth_hz: float,
    minimum: int,
    problem: NoiseEstimate,
) -> NoiseEstimate:
    """低域で速い減衰と遅い減衰が重なる場合に、後半を長めの区間で再検査する（D084）。

    最初の回帰に失敗したときだけ試す。再推定も成立しないときは、最初の候補と
    その理由を残し、長い区間でどこを調べて何が不足したのかを別に記録する。
    """
    candidate = problem.diagnostic.candidate_s
    duration = power.size / rate_hz
    width = math.ceil(rate_hz * max(0.05, 8 / bandwidth_hz))

    def reject(detail: str, interval: tuple[float, float]) -> NoiseEstimate:
        # 観測外しか調べられなかったときは、図に存在しない区間を描かない。
        a, b = max(0.0, interval[0]), min(duration, interval[1])
        diagnostic = replace(
            problem.diagnostic, retry_detail=detail, retry_interval_s=(a, b) if a < b else None
        )
        return replace(problem, diagnostic=diagnostic)

    def span_of(t: Float64Array) -> tuple[float, float]:
        # 平均パワーを置いた中心時刻から、実際に使った区間の両端 [開始, 終了) に戻す。
        return float(t[0] - (width - 1) / (2 * rate_hz)), float(t[-1] + (width + 1) / (2 * rate_hz))

    # 仮の交点直後はまだ響きが残る可能性がある。少なくとも雑音の最小観測長を空ける。
    remaining = duration - candidate
    start = math.ceil(rate_hz * candidate + max(minimum, rate_hz * remaining / 4))
    prior, _, reason = _floor(power, start, minimum, rate_hz, local=True)
    if prior is None:
        return reject(reason, (start / rate_hz, duration))
    floor_db = 10 * math.log10(prior)
    times, levels = _blocks(power, rate_hz, width, candidate)
    peak = int(levels.argmax())
    # ピークと初期の急な減衰を含めず、雑音に近づいてからの緩い勾配を検査。
    threshold = min(float(problem.levels_db.max()) - 40, floor_db + 25)
    below = np.flatnonzero(levels[peak:] <= threshold)
    if not below.size:
        return reject("響きが十分に弱まらず、後半の減衰を調べられません。", span_of(times[peak:]))
    first = peak + int(below[0])
    if times[first] > candidate + width / rate_hz:
        return reject(
            f"響きが弱まるのが交点候補より{times[first] - candidate:.3f}秒遅く、傾きを確かめられません。",
            span_of(times[first : first + 1]),
        )
    times, levels = times[first:], levels[first:]
    quiet = levels < floor_db + 3
    ends = np.flatnonzero((quiet[:-1] & quiet[1:]) | (levels[:-1] <= floor_db))
    if not ends.size:
        return reject("後半の響きが雑音に埋もれる時刻を特定できません。", span_of(times))
    if ends[0] < 5:
        return reject(
            f"{width / rate_hz * 1000:.1f}ミリ秒ずつ平均すると、雑音に埋もれる前は{ends[0]}点です（5点以上必要）。",
            span_of(times[: ends[0] + 2]),
        )
    times, levels = times[: ends[0]], levels[: ends[0]]
    interval = span_of(times)
    # 雑音より低い点を飛ばして回帰を延ばさない。
    signal = 10.0 ** (levels / 10) - prior
    if np.any(signal <= 0):
        return reject("雑音を差し引くと響きが残らない区間があります。", interval)
    corrected = 10 * np.log10(signal)
    line = _line(times, corrected)
    if line is None or times[-1] - times[0] < line.drop_s:
        return reject(_explain(corrected, line, times), interval)
    # 原点の違う2つの減衰をつないだり、突発音に傾きを引っ張られたりする
    # 例を避けるため、単一の外れと区間全体の散らばりを両方確認する。
    errors = corrected - (line.slope_db_s * times + line.intercept_db)
    peak_error = np.max(np.abs(errors))
    rms = np.sqrt(np.mean(errors**2))
    if peak_error > 6 or rms > 2.5:
        return reject(
            f"直線からのずれが大きすぎます（最大{peak_error:.2f} dB、RMS {rms:.2f} dB。目安はそれぞれ6、2.5 dB以下）。",
            interval,
        )

    # この傾きで交点の先に雑音だけの十分長い区間が得られるか再確認する。
    crossing = line.intersection(prior)
    for _ in range(10):
        start = math.ceil(rate_hz * (crossing + line.drop_s))
        noise, window, reason = _floor(power, start, minimum, rate_hz, local=True)
        if noise is None:
            return reject(reason, (start / rate_hz, duration))
        shift = _range_db([noise, prior])
        if shift > 3:
            return reject(
                f"雑音を測り直すと{shift:.2f} dB変わります（目安3 dB以内）。",
                (window.start_s, window.stop_s),
            )
        final = line.intersection(noise)
        if abs(final - crossing) <= 0.02 * line.drop_s:
            break
        crossing = final
    else:
        return reject("10回繰り返しても、交点が安定しません。", interval)
    if not times[-1] <= final <= times[-1] + line.drop_s:
        return reject(
            f"交点が{final:.3f}秒となり、後半の傾きから確認できる範囲を外れます。", interval
        )

    # 平均時間を延ばすと突発音まで均される。元の短区間でも予測から外れないか確認。
    begin = interval[0]
    mask = problem.times_s >= min(begin, candidate)
    expected = np.maximum(
        10 * math.log10(noise), line.slope_db_s * problem.times_s[mask] + line.intercept_db
    )
    tolerance = np.where(problem.times_s[mask] >= final, 15, 10)
    loud = np.flatnonzero(problem.levels_db[mask] > expected + tolerance)
    if loud.size:
        i = loud[0]
        t = problem.times_s[mask][i]
        excess = problem.levels_db[mask][i] - expected[i]
        return reject(
            f"{t:.3f}秒付近に予測より{excess:.2f} dB強い音があります（目安{tolerance[i]} dB以下）。",
            (min(begin, candidate), duration),
        )
    span = max(0.1, 2 * line.drop_s, 45 / bandwidth_hz)
    first = math.ceil(final * rate_hz)
    nearby = float(power[first : first + math.ceil(rate_hz * span)].mean())
    if nearby <= 0:
        return reject(_NOISE_MISSING, (final, final + span))
    # 変動の有無にかかわらず、仮の雑音水準も含めた感度検査を必ず課す。
    shifts = [10 * (math.log10(v) - math.log10(noise)) for v in (nearby, prior)]
    window = NoiseWindow(
        window.start_s, window.stop_s, min(window.lower_db, *shifts), max(window.upper_db, *shifts)
    )
    return NoiseEstimate(
        problem.times_s,
        problem.levels_db,
        noise_power=noise,
        intersection_s=final,
        slope_db_s=line.slope_db_s,
        intercept_db=line.intercept_db,
        iterations=problem.iterations,
        warnings=("低音の響きがゆっくり減る区間から、交点を推定し直しました。",),
        window=window,
        late_start_s=begin,
        delayed_energy=_delayed_energy(power, rate_hz, final, line.drop_s, noise),
    )


def _extended_line(
    times: Float64Array,
    levels: Float64Array,
    fit: NDArray[np.bool_],
    line: _Line,
    peak_s: float,
    block_span_s: float,
) -> tuple[_Line | None, str]:
    """反復途中で10 dBに惜しくも届かない場合の仮更新（D085）。

    ブロック中心間の長さは両端の半ブロックずつを含まない。実際に平均した
    標本の全幅なら10 dBに達する場合だけ、直前の1ブロックも使って検算する。
    後ろへ延ばすと雑音を拾いやすいため、手前だけを検査し、点を選別しない。
    """
    indices = np.flatnonzero(fit)
    first, last = indices[0], indices[-1]
    if times[last] - times[first] + block_span_s < line.drop_s:
        return None, ""
    if first == 0 or times[first - 1] < peak_s:
        return None, "ピークの手前には確認区間を広げられません。"
    extra = first - 1
    # 直前の1点だけが突出して無理に傾きが付く場合を避ける。許容幅は低域再推定と共通。
    prediction = line.slope_db_s * times[extra] + line.intercept_db
    if not math.isfinite(levels[extra]) or abs(levels[extra] - prediction) > 6:
        return None, "手前の1点が直線から外れ、確認区間を広げられません。"
    extended = _line(times[extra : last + 1], levels[extra : last + 1])
    if extended is None or times[last] - times[extra] < extended.drop_s:
        return None, "手前に1区間を加えても10 dB下がりません。"
    return extended, ""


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
    boundary: NoiseEstimate | None = None
    low_band = bandwidth_hz is not None and bandwidth_hz <= 200

    duration = power.size / rate_hz
    interval = None
    minimum = max(3, math.ceil(0.1 * rate_hz), initial * 6)
    if bandwidth_hz is not None:
        minimum = max(minimum, math.ceil(90 * rate_hz / bandwidth_hz))

    def failed(
        reason: str,
        candidate: float | None = None,
        floor: float | None = None,
        interval: tuple[float, float] | None = None,
        detail: str = "",
        points: tuple[int, ...] = (),
        *,
        retry: bool = False,
    ) -> NoiseEstimate:
        if boundary is not None:
            # 仮更新で最後まで収束しなければ元の診断を返す。試算と最初の交点を混ぜない。
            diag = boundary.diagnostic
            text = diag.detail + " 手前に1区間を加えても交点が確定しません。"
            return replace(boundary, iterations=iteration, diagnostic=replace(diag, detail=text))
        # 棄却した候補は図の説明用だけに残す。通常の交点・雑音欄には書かない。
        diagnostic = None
        if floor is not None or interval is not None:
            if interval is not None:
                a, b = interval
                interval = (
                    (max(0.0, a), min(duration, b)) if a < duration and b > max(0.0, a) else None
                )
            diagnostic = NoiseDiagnostic(candidate, floor, interval, points, detail)
        result = NoiseEstimate(
            times, levels, iterations=iteration, reason=reason, diagnostic=diagnostic
        )
        # 公称125・250 Hzのオクターブだけが対象。高域の不成立をこの方法で補わない。
        if retry and low_band and candidate is not None:
            return _retry_late(power, rate_hz, bandwidth_hz, minimum, result)
        return result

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
        return failed(
            _SHORT,
            floor=noise,
            interval=(peak_s, duration),
            detail="雑音より10 dB高い水準を下回る区間が2つ続きません。",
        )
    end = peak + int(ends[0])
    line = _line(times[peak:end], levels[peak:end])
    if line is None:
        return failed(
            _TOO_FEW,
            floor=noise,
            interval=(peak_s, float(times[end])),
            detail=_explain(levels[peak:end]),
        )

    crossing = line.intersection(noise)
    drop = line.drop_s
    previous_close = False
    local = False
    while iteration < _MAX_ITERATIONS:
        iteration += 1
        if crossing <= peak_s or crossing + drop >= power.size / rate_hz:
            return failed(
                _SHORT,
                crossing,
                noise,
                (crossing, duration),
                "交点の先で雑音を測る時間が足りません。",
            )
        # 予測した信号が雑音より10 dB以上小さくなる時刻から雑音を測り直す。
        start = math.ceil((crossing + drop) * rate_hz)
        updated, window, reason = _floor(power, start, minimum, rate_hz, local=local)
        local = window is not None
        if updated is None:
            return failed(reason, crossing, noise, (start / rate_hz, duration))

        width = math.floor(drop * rate_hz / 5 + 0.5)
        interval = (max(peak_s, crossing - 3 * drop), crossing - drop)
        if width < 1:
            return failed(_TOO_FEW, crossing, updated, interval)
        # 0秒に固定すると区間長が1標本動くだけで終盤の境界が大きくずれる。
        # そこで交点の手前10 dBの時刻を区間の境界とし、30～10 dB手前を使う。
        times, levels = _blocks(power, rate_hz, width, crossing - drop)
        fit = (times >= interval[0]) & (times <= interval[1])
        fitted_times = times[fit]
        line = _line(fitted_times, levels[fit])
        extended = False
        if line is None or fitted_times[-1] - fitted_times[0] < line.drop_s:
            rejected = failed(
                _TOO_FEW,
                crossing,
                updated,
                interval,
                _explain(levels[fit], line, fitted_times),
                retry=True,
            )

            # 低域の再推定も不成立のときだけ、一度だけ反復の継続を試みる。
            if boundary is not None or line is None or not low_band or not rejected.reason:
                return rejected
            line, note = _extended_line(times, levels, fit, line, peak_s, (width - 1) / rate_hz)
            if line is None:
                diag = rejected.diagnostic
                if note:
                    diag = replace(diag, detail=diag.detail + " " + note)
                return replace(rejected, diagnostic=diag)
            boundary = rejected
            extended = True

        new_crossing = line.intersection(updated)
        # 追加した点は次の候補を決めるためだけに使い、収束判定には含めない。
        close = not extended and (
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
        return failed(
            "響きと雑音の境目が安定しません。",
            crossing,
            noise,
            interval,
            "推定を繰り返しても、交点と傾きが安定しません。",
            retry=True,
        )

    # 最終の回帰直線が指定する雑音区間でも十分な長さと定常性があることを確認。
    start = math.ceil((new_crossing + line.drop_s) * rate_hz)
    final_noise, window, reason = _floor(power, start, minimum, rate_hz, local=local)
    if final_noise is None:
        return failed(reason, new_crossing, updated, (start / rate_hz, duration))
    final_s = line.intersection(final_noise)
    if abs(final_s - new_crossing) > line.drop_s * 0.02:
        return failed(
            "響きと雑音の境目が安定しません。",
            final_s,
            final_noise,
            interval,
            "雑音を測り直すと交点が動きます。",
            retry=True,
        )

    # 末尾だけが安定し、交点付近ではまだ雑音や遅い響きが減り続ける場合がある。
    # 単一指数なら交点から20 dB下がる間の平均は、雑音込みで雑音単独の約1.21倍。
    # 低域は平均時間を延ばす。ここは変動の検出用で、雑音の平均値は上書きしない。
    span = max(0.1, 2 * line.drop_s)
    if bandwidth_hz is not None:
        span = max(span, 45 / bandwidth_hz)
    first = math.ceil(final_s * rate_hz)
    nearby = float(power[first : first + math.ceil(rate_hz * span)].mean())
    if nearby <= 0:
        return failed(_NOISE_MISSING, final_s, final_noise, (final_s, final_s + span))
    offset_db = 10 * (math.log10(nearby) - math.log10(final_noise))
    floor_db = 10 * math.log10(final_noise)
    loud = np.any(levels[times >= final_s] > floor_db + 10)
    delayed = _delayed_energy(power, rate_hz, final_s, line.drop_s, final_noise)
    if window is None and (abs(offset_db) > 3 or loud or delayed > 0 or boundary is not None):
        # 後半全体の平均が安定していても、交点付近の変化や遅い反射を確認する。
        thirds = [float(part.mean()) for part in np.array_split(power[start:], 3)]
        window = NoiseWindow(
            start / rate_hz,
            power.size / rate_hz,
            10 * (math.log10(min(thirds)) - math.log10(final_noise)),
            10 * (math.log10(max(thirds)) - math.log10(final_noise)),
        )
    if window is not None:
        window = NoiseWindow(
            window.start_s,
            window.stop_s,
            min(window.lower_db, offset_db),
            max(window.upper_db, offset_db),
        )

    # 交点付近の遅い反射は3分割した雑音の検査に入らないことがある。
    # 低域では短時間の平均が大きく揺れる。10 dB超の上振れだけで棄却しない。
    points = np.flatnonzero((times >= final_s) & (levels > floor_db + 15))
    if points.size:
        return failed(
            "交点より後に強い音があります。遅い反射や録音中の物音を確認してください。",
            final_s,
            final_noise,
            (final_s, duration),
            "交点候補以降に、仮の雑音より15 dBを超えて強い区間があります。響きが続いている可能性もあります。",
            tuple(map(int, points)),
            retry=True,
        )
    warnings = ()
    late = times >= fitted_times[0]
    expected = np.maximum(floor_db, line.slope_db_s * times[late] + line.intercept_db)
    if np.any(levels[late] > expected + 10):
        warnings = ("後半に予想より強い音があります。減衰の形を確認してください。",)
    if boundary is not None:
        warnings = (*warnings, "低音の減衰を手前の1区間でも確かめて、交点を求めました。")
    return NoiseEstimate(
        times,
        levels,
        noise_power=final_noise,
        intersection_s=final_s,
        slope_db_s=line.slope_db_s,
        intercept_db=line.intercept_db,
        iterations=iteration,
        warnings=warnings,
        window=window,
        delayed_energy=delayed,
    )
