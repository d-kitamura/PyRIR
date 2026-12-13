"""D084　観測の長さ、低域の響き、後期の反射・突発音と残響時間の推定を調べる。

再現手順は p7-4-tail-checks.md。外部音声を読まず、録再・GUIの操作は行わない。
"""

import argparse
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from p7_4_decay_checks import WIDTHS, reference_time
from p7_4_noise_checks import RATE, describe
from scipy.signal import butter, sosfilt
from scipy.stats import linregress

from pyrir._decay_fit import fit_decay
from pyrir._decay_noise import estimate_noise


def band_edges(band: int) -> tuple[float, float, float]:
    center = 1000 * 10 ** {125: -0.9, 250: -0.6, 500: -0.3, 1000: 0}[band]
    return center, center * 10**-0.15, center * 10**0.15


def known_power() -> None:
    """履歴の0.396秒の例。回帰の採否にかかわらず積分曲線から傾きを独立に計算。"""
    rate = 48_000
    center, low, high = band_edges(500)
    t = np.arange(5 * rate) / rate
    power = 10.0 ** (-6 * t / 0.396) + 10**-8.45 * np.where((t >= 0.56) & (t < 0.62), 3, 1)
    print("観測長・補正曲線の独立回帰・無補正の独立回帰・T60の採否 [秒]")
    for duration in (1, 2, 2.5, 3, 4, 4.903729):
        p = power[: round(duration * rate)]
        estimate = estimate_noise(p, rate, center, high - low)
        curve = fit_decay(p, rate, high - low, estimate)
        if not curve.corrected:
            raise AssertionError(estimate.reason)
        i, j = (np.flatnonzero(curve.levels_db <= -d)[0] for d in (5, 65))
        slope = linregress(t[i : j + 1], curve.levels_db[i : j + 1]).slope
        raw = reference_time(np.sqrt(p), rate, 60)
        fit = curve.fits[2]
        if fit.time_s is not None:
            np.testing.assert_allclose(fit.time_s, -60 / slope, rtol=1e-9)
        print(f"{duration:.6f} {-60 / slope:.6f} {raw:.6f}", fit.time_s or fit.reason)


@dataclass(frozen=True)
class Case:
    profile: str
    band: int
    snr_db: float
    durations: tuple[float, ...] = (5.0,)


CASES = (
    Case("交点付近", 500, 84.5, (1.0, 2.5, 5.0)),
    Case("後半上昇", 500, 56, (1.0, 2.5, 5.0)),
    *(Case(name, band, 85) for band in (125, 250) for name in ("共振", "二段")),
    *(Case(name, band, 85) for band in (125, 1000) for name in ("弱い反射", "強い反射", "突発")),
    *(Case("長い反射", band, 85) for band in (125, 1000)),
    *(Case("弱い共振", band, 85) for band in (125, 250)),
)


def waveforms(case: Case, rng: np.random.Generator) -> tuple[np.ndarray, np.ndarray]:
    """10秒の無雑音IRと、同じIRに雑音を加えた5秒の観測を作る。"""
    t = np.arange(10 * RATE) / RATE
    u = t[: 5 * RATE]
    noise = rng.standard_normal(u.size) * 10 ** (-case.snr_db / 20)
    rt = 0.7 if case.profile == "後半上昇" else 0.396
    clean = rng.standard_normal(t.size) * 10.0 ** (-3 * t / rt)
    match case.profile:
        case "交点付近":
            noise[(u >= 0.56) & (u < 0.62)] *= np.sqrt(3)
        case "後半上昇":
            noise *= 10.0 ** (np.interp(u, [1, 5], [0, 6]) / 20)
        case "共振" | "弱い共振" | "二段":
            # 後半の減衰が遅い。単一の固有振動を想定する場合と拡散音の場合を分ける。
            if case.profile != "二段":
                phase = rng.uniform(0, 2 * np.pi)
                late = np.sqrt(2) * np.cos(2 * np.pi * case.band * t + phase)
            else:
                late = rng.standard_normal(t.size)
            level = -63 if case.profile == "弱い共振" else -40
            clean += late * 10.0 ** (level / 20 - 3 * t / 1.5)
        case "長い反射":
            # 一つ一つの区間は弱くても、総エネルギーがT60に効く遅い到来。
            offset = round(0.9 * RATE)
            extra = rng.standard_normal(t.size - offset)
            clean[offset:] += extra * 10.0 ** (-73 / 20 - 3 * t[:-offset] / 1.5)
        case "弱い反射" | "強い反射":
            # 主成分が十分減衰してから届く経路。無雑音の基準にも含める。
            level = -65 if case.profile == "弱い反射" else -40
            offset = round(0.9 * RATE)
            clean[offset:] += clean[:-offset] * 10 ** (level / 20)
        case "突発":
            # 録音に重なる雑音だけを強くする。無雑音の基準には加えない。
            noise[(u >= 0.9) & (u < 0.902)] *= 10 ** (45 / 20)
        case _:
            raise ValueError(case.profile)
    return clean, clean[: u.size] + noise


def simulate(case: Case, seeds: list[np.random.SeedSequence]) -> tuple[np.ndarray, ...]:
    center, low, high = band_edges(case.band)
    bandwidth = high - low
    sos = butter(3, [low, high], fs=RATE, btype="bandpass", output="sos")
    shape = (len(case.durations), len(seeds), len(WIDTHS))
    reference = np.full(shape, np.nan)
    times = np.full(shape, np.nan)
    warnings = np.zeros(shape, dtype=bool)
    variable = np.zeros(shape[:2], dtype=bool)
    for i, seed in enumerate(seeds):
        clean, observed = waveforms(case, np.random.Generator(np.random.PCG64(seed)))
        clean = sosfilt(sos, clean)
        reference[:, i] = [reference_time(clean, RATE, width) for width in WIDTHS]
        # 因果フィルタの出力を一度だけ作り、観測時間の異なる試行で前半を完全に共有。
        full = np.square(sosfilt(sos, observed))
        for j, duration in enumerate(case.durations):
            p = full[: round(duration * RATE)]
            estimate = estimate_noise(p, RATE, center, bandwidth)
            curve = fit_decay(p, RATE, bandwidth, estimate)
            variable[j, i] = estimate.window is not None
            for k, fit in enumerate(curve.fits):
                if fit.time_s is not None:
                    if not 0 < fit.time_s < np.inf:
                        raise AssertionError(fit)
                    times[j, i, k] = fit.time_s
                    warnings[j, i, k] = bool(estimate.warnings or fit.warnings)
    return reference, times, warnings, variable


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pilot", action="store_true", help="本試験とは別の乱数で各20件")
    parser.add_argument("--save", type=Path, help="試行結果を新規ファイルに保存")
    parser.add_argument("--before", type=Path, help="比較する旧版の試行結果")
    args = parser.parse_args()
    known_power()
    count = 20 if args.pilot else 100
    sources = np.random.SeedSequence([20261213, 84, int(args.pilot)]).spawn(len(CASES))
    labels = np.array(
        [f"{c.profile}・{c.band} Hz・{duration:g}秒" for c in CASES for duration in c.durations]
    )
    if args.before:
        with np.load(args.before, allow_pickle=False) as old:
            np.testing.assert_array_equal(old["labels"], labels)
            old_ref, old_times = old["reference"], old["times"]
    all_rows = []
    print(f"各条件{count}件、左からT20、T30、T60")
    for case, source in zip(CASES, sources, strict=True):
        rows = simulate(case, source.spawn(count))
        for reference, times, warnings, variable in zip(*rows, strict=True):
            i = len(all_rows)
            all_rows.append((reference, times, warnings, variable))
            if args.before:
                np.testing.assert_array_equal(reference, old_ref[i])
            cells = [
                describe(
                    reference[:, j],
                    old_times[i, :, j] if args.before else None,
                    times[:, j],
                    warnings[:, j],
                    variable,
                )
                for j in range(len(WIDTHS))
            ]
            print(f"| {labels[i]} | {' | '.join(cells)} |", flush=True)
    if args.save:
        reference, times, warnings, variable = map(np.stack, zip(*all_rows, strict=True))
        with args.save.open("xb") as output:
            np.savez_compressed(
                output,
                labels=labels,
                reference=reference,
                times=times,
                warnings=warnings,
                variable=variable,
            )


if __name__ == "__main__":
    main()
