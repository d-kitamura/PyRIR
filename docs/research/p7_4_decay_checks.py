"""P7.4 残響解析の独立検算。再現手順と評価指標は p7-4-decay-checks.md。

実機・外部音声は使わない。結果を標準出力に書き、測定や画面の設定は変えない。
--pilot の拡散残響と本番は互いに異なる乱数列を使う。直接経路の対照は共通。
"""

import argparse
import math
from dataclasses import dataclass, replace
from time import perf_counter

import numpy as np
from scipy.signal import butter, fftconvolve, sosfilt
from scipy.stats import linregress

from pyrir._decay_fit import fit_decay
from pyrir._decay_models import NoiseEstimate
from pyrir._decay_noise import estimate_noise
from pyrir.config import MeasurementConfig
from pyrir.excitation import generate_excitation
from pyrir.inverse import InverseDesign, design_inverse, estimate_impulse_response
from pyrir.reverberation import analyze_reverberation

RATE = 16_000
WIDTHS = (20, 30, 60)


def exact_check() -> None:
    """平均パワーを与えた場合の解析解。期待値の計算に積分の実装を流用しない。"""
    max_db = max_rel = 0.0
    for rate in (16_000, 48_000, 96_000):
        t = np.arange(2 * rate) / rate
        signal = 10.0 ** (-6 * t)
        for k in (round(85 * rate / 60) + i for i in (-1, 0, 1)):
            for scale in (1, 2):
                floor = scale * signal[k]
                ti = -10 * math.log10(floor) / 60
                ideal = NoiseEstimate(
                    times_s=np.empty(0),
                    levels_db=np.empty(0),
                    noise_power=floor,
                    intersection_s=ti,
                    slope_db_s=-60,
                    intercept_db=0,
                )
                curve = fit_decay(signal + floor, rate, None, ideal)
                if not curve.corrected or not all(fit.time_s for fit in curve.fits):
                    raise AssertionError(curve.fits)
                # 無限等比和の比は公比の n 乗。EDCのdB値はちょうど −60t。
                diff = np.max(np.abs(curve.levels_db + 60 * t[: curve.levels_db.size]))
                max_db = max(max_db, diff)
                max_rel = max(max_rel, *(abs(fit.time_s - 1) for fit in curve.fits))
    print(f"既知解　曲線の最大絶対差 {max_db:.4g} dB、時間の最大相対差 {max_rel:.4g}")
    if not (max_db <= 1e-8 and max_rel <= 1e-9):
        raise AssertionError("ideal decay tolerance exceeded")


def staged_check() -> None:
    """1秒の減衰の期待パワーに対し、雑音、交点、後期傾きの順に推定値を導入。"""
    power = 10.0 ** (-6 * np.arange(4 * RATE) / RATE) + 1e-8
    estimated = estimate_noise(power, RATE, None, None)
    if estimated.reason:
        raise AssertionError(estimated.reason)
    ideal = replace(
        estimated, noise_power=1e-8, intersection_s=80 / 60, slope_db_s=-60, intercept_db=0
    )
    # 以下は要因ごとの感度の切り分け用。雑音、交点、傾きから切片が決まる。
    for noise, crossing, slope in (
        (ideal.noise_power, ideal.intersection_s, ideal.slope_db_s),
        (estimated.noise_power, ideal.intersection_s, ideal.slope_db_s),
        (estimated.noise_power, estimated.intersection_s, ideal.slope_db_s),
        (estimated.noise_power, estimated.intersection_s, estimated.slope_db_s),
    ):
        trial = replace(
            ideal,
            noise_power=noise,
            intersection_s=crossing,
            slope_db_s=slope,
            intercept_db=10 * math.log10(noise) - crossing * slope,
        )
        curve = fit_decay(power, RATE, None, trial)
        print(
            "段階",
            f"{noise:.6g} {crossing:.7f} {slope:.7f}",
            *(f"{fit.time_s:.10f}" for fit in curve.fits),
        )


def reference_time(clean: np.ndarray, rate: int, width: int) -> float:
    """十分長い同一実現の無雑音IR。雑音推定・打ち切り補正を経由しない。"""
    energy = np.cumsum(np.square(clean[::-1]))[::-1]
    # 線形エネルギーのまま、先頭から最初に各水準へ達する標本を探す。
    start, last = (np.argmax(energy <= energy[0] * 10 ** (-d / 10)) for d in (5, 5 + width))
    if start >= last or not (energy[last] > 0):
        raise ValueError("invalid clean reference")
    levels = 10 * np.log10(energy[start : last + 1])
    # 標本番号に対する傾き。切片ありのため縦軸の正規化と時間原点は任意。
    slope = linregress(np.arange(levels.size), levels).slope
    return float(-60 / (rate * slope))


@dataclass(frozen=True)
class Case:
    band_hz: int
    rt_s: float
    snr_db: int | None
    duration_s: int


# 境界の両側、短い記録と長い記録を含める。入力と雑音だけの対照を分ける。
CASES = (
    *(Case(1000, 1, s, 4) for s in (20, 35, 45, 55, 75, 85)),
    Case(0, 1, 55, 4),
    Case(125, 1, 55, 4),
    Case(125, 0.3, 55, 4),
    Case(1000, 0.3, 55, 4),
    Case(125, 2, 85, 4),
    Case(125, 2, 85, 6),
    Case(1000, 4, 55, 4),
    Case(1000, 4, 55, 8),
    *(Case(band, 1, None, 4) for band in (0, 125, 1000)),
)


def simulate(case: Case, seeds: list[np.random.SeedSequence]) -> None:
    """到来と終端を既知とした実験。モデル信号と背景雑音を独立に発生させる。"""
    n = RATE * case.duration_s
    # 短い記録でも参照側は150 dB以上の理論減衰を含める。
    indices = np.arange(max(n, round(2.5 * case.rt_s * RATE)))
    envelope = 10.0 ** (-3 * indices / (case.rt_s * RATE))
    center = bandwidth = sos = None
    if case.band_hz:
        center = 1000 * 10 ** (-0.9 if case.band_hz == 125 else 0.0)
        edges = center * 10 ** np.array([-0.15, 0.15])
        bandwidth = edges[1] - edges[0]
        sos = butter(3, edges, btype="bandpass", fs=RATE, output="sos")

    warning = np.zeros(3, dtype=int)
    large = np.zeros(3, dtype=int)
    errors = [[], [], []]
    paired = [[], [], []]
    margins = []
    for seed in seeds:
        rng = np.random.Generator(np.random.PCG64(seed))
        clean = rng.standard_normal(envelope.size) * envelope
        noise = rng.standard_normal(n)
        if case.snr_db is not None:
            noise *= 10 ** (-case.snr_db / 20)
        else:
            clean.fill(0)
        if sos is not None:
            clean = sosfilt(sos, clean)
            noise = sosfilt(sos, noise)
        if case.snr_db is not None:
            # 平均的に単一指数なら、総エネルギーに (1-r) を掛けると初期パワー。
            equivalent = np.square(clean).sum() / np.square(envelope).sum()
            margins.append(10 * math.log10(equivalent / np.square(noise).mean()))
        power = np.square(clean[:n] + noise)
        est = estimate_noise(power, RATE, center, bandwidth)
        curve = fit_decay(power, RATE, bandwidth, est)
        for i, fit in enumerate(curve.fits):
            if fit.time_s is None:
                continue
            if case.snr_db is None:
                raise AssertionError(f"noise-only time: {case}, {seed}, {fit}")
            flagged = bool(fit.warnings or est.warnings)
            reference = reference_time(clean, RATE, WIDTHS[i])
            diff = 100 * (fit.time_s / reference - 1)
            warning[i] += flagged
            large[i] += not flagged and abs(diff) > 10
            errors[i].append(100 * (fit.time_s / case.rt_s - 1))
            paired[i].append(diff)
    snr = f"{np.median(margins):.1f}" if margins else "—"
    rt = case.rt_s if case.snr_db is not None else "—"
    desc = f"{case.band_hz or '広帯域'} | {rt} | {case.snr_db or '雑音のみ'} | {case.duration_s} | {snr}"
    cells = []
    for i, err in enumerate(errors):
        if not err:
            cells.append("0")
            continue
        lo, median, hi = np.percentile(err, [5, 50, 95])
        cells.append(
            f"{len(err)}/{warning[i]}/{large[i]}　{median:+.1f} [{lo:+.1f}, {hi:+.1f}]　{np.median(paired[i]):+.1f}"
        )
    print(f"| {desc} | {' | '.join(cells)} |", flush=True)


def kernel_check(design: InverseDesign) -> None:
    """残響のない経路の誤検出を、同じ白色雑音の大きさだけを変えて調べる。"""
    config = design.measurement_config
    offset = design.offset_samples
    for seed in (74, 812):
        noise = np.random.Generator(np.random.PCG64(seed)).standard_normal(design.excitation.size)
        # (x + a v) * q = κ + a (v * q)。白色雑音の経路だけを別に計算する。
        filtered = fftconvolve(noise, design.coefficients)
        unguarded = []
        for step in range(38, 63):
            exponent = step / 10
            z = design.effective_kernel + 10 ** (-exponent) * filtered
            result = analyze_reverberation(z, offset, config)
            if any(fit.time_s is not None for b in result.bands for fit in b.curve.fits):
                raise AssertionError(f"kernel with noise: {seed}, {exponent}")
            # 同一の交点で、広帯域固有の判定を通す前の回帰を数える。
            wide = next(b for b in result.bands if b.band_hz == 0)
            wave = z[offset + result.start_lag_samples : offset + result.stop_lag_samples]
            power = np.square(wave / result.reference_amplitude)
            before = fit_decay(power, result.rate_hz, None, wide.estimate)
            if any(fit.time_s is not None for fit in before.fits):
                unguarded.append(exponent)
            if seed == 74 and step == 50:
                for fit in before.fits:
                    print(fit)
        print("直接経路", seed, "広帯域の追加判定前", unguarded, "判定後 0 件")


def sweep_check(seed: np.random.SeedSequence) -> None:
    """実励振と有限逆フィルタを含むオフライン試験。既定の周波数と時刻を明示する。"""
    config = MeasurementConfig(
        sample_rate_hz=48_000,
        start_frequency_hz=20,
        stop_frequency_hz=20_000,
        passband_start_hz=25,
        passband_stop_hz=18_000,
        sweep_duration_s=10,
        pre_silence_s=1,
        post_silence_s=4,
        output_level_dbfs=-20,
        fade_in_s=0.01,
        fade_out_s=0.01,
    )
    x = generate_excitation(config)
    design = design_inverse(x, config, recording_samples=x.size)
    rng = np.random.Generator(np.random.PCG64(seed))
    rate = int(config.sample_rate_hz)
    t = np.arange(3 * rate) / rate
    h = 0.005 * rng.standard_normal(t.size) * 10.0 ** (-3 * t)
    h[0] += 0.15
    lag = round(0.03 * rate)
    # どちらも同じ30 ms遅延、同じ背景雑音。直接波だけの対照と区別する。
    wet = np.pad(fftconvolve(x.astype(float), h), (lag, 0))[: x.size]
    direct = np.pad(x.astype(float), (lag, 0))[: x.size] * 0.15
    noise = 1e-4 * rng.standard_normal(x.size)
    print("逆設計長", design.fft_length, "既知オフセット", design.offset_samples)
    print("広帯域の基準秒数", [round(reference_time(h, rate, w), 5) for w in WIDTHS])
    for name, y in (
        ("kernel", x),
        ("low_noise", x + 1e-5 * np.random.Generator(np.random.PCG64(74)).standard_normal(x.size)),
        ("delay", direct + noise),
        ("noise", noise),
        ("room", wet + noise),
    ):
        if np.max(np.abs(y)) >= 1:
            raise ValueError("recording would clip")
        ir = estimate_impulse_response(y.astype(np.float32), design)
        started = perf_counter()
        result = analyze_reverberation(ir.samples, ir.offset_samples, config)
        print(
            name,
            f"解析 {perf_counter() - started:.3f} 秒",
            "開始・終了ラグ",
            result.start_lag_samples,
            result.stop_lag_samples,
            result.warnings,
        )
        for band in result.bands:
            values = [
                round(fit.time_s, 5) if fit.time_s is not None else None for fit in band.curve.fits
            ]
            warnings = [fit.width_db for fit in band.curve.fits if fit.warnings]
            print(band.band_hz, values, "注意", warnings)
            if name != "room" and any(value is not None for value in values):
                raise AssertionError(f"false positive: {name} {band.band_hz} Hz")
        if name == "room" and not any(b.curve.fits[1].time_s for b in result.bands):
            raise AssertionError("room: T30 unavailable in every band")
    kernel_check(design)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pilot", action="store_true", help="本番から独立の少数例で予備確認")
    parser.add_argument("--chain-only", action="store_true", help="逆処理を含む試験だけ実行")
    options = parser.parse_args()
    count = 12 if options.pilot else 200
    streams = np.random.SeedSequence([20261213, 74, int(options.pilot)]).spawn(len(CASES) + 1)
    if options.chain_only:
        sweep_check(streams[-1])
        return
    exact_check()
    staged_check()
    print(f"各条件 {count} 回")
    started = perf_counter()
    for case, source in zip(CASES, streams[:-1], strict=True):
        simulate(case, source.spawn(count))
    print(f"乱数試験の経過時間 {perf_counter() - started:.2f} 秒")
    sweep_check(streams[-1])


if __name__ == "__main__":
    main()
