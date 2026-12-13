"""D083　暗騒音の変動と残響時間の採否。手順は p7-4-noise-checks.md 参照。

同じスクリプトをD082版と現行版の環境で順に実行し、無雑音IRも一致する組で比較する。
実測ファイルに触れず、録音や再生も行わない。
"""

import argparse
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from p7_4_decay_checks import WIDTHS, reference_time
from scipy.signal import butter, sosfilt

from pyrir._decay_fit import fit_decay
from pyrir._decay_noise import estimate_noise

RATE = 8000


@dataclass(frozen=True)
class Case:
    profile: str
    band: int
    snr_db: int

    def name(self) -> str:
        snr = f"・{self.snr_db} dB" if self.snr_db else ""
        return f"{self.profile}・{self.band} Hz{snr}"


# 順序も乱数列の仕様に含む。構成を変える場合は比較元も同じ条件で再実行する。
CASES = (
    Case("弱い尾と上昇", 125, 78),
    Case("弱い尾", 250, 80),
    *(Case("一定", 1000, s) for s in (40, 55, 85)),
    Case("一定", 125, 55),
    Case("一定", 250, 55),
    *(Case("上昇", band, s) for band in (125, 250, 1000) for s in (55, 68, 95)),
    *(Case("下降", band, 60) for band in (125, 250, 1000)),
    *(Case("谷", band, 52) for band in (125, 250, 1000)),
    *(Case("早い下降", band, 28) for band in (125, 250, 1000)),
    Case("段差", 125, 33),
    Case("段差", 1000, 33),
    Case("突発", 125, 55),
    Case("突発", 1000, 55),
    Case("記録不足", 125, 55),
    Case("記録不足", 1000, 55),
    Case("雑音のみ", 125, 0),
    Case("雑音のみ", 1000, 0),
    Case("漂動のみ", 250, 0),
    Case("漂動のみ", 1000, 0),
    Case("擬似減衰", 1000, 0),
    Case("一定", 125, 36),
    Case("一定", 250, 36),
)


def envelopes(case: Case) -> tuple[np.ndarray | None, np.ndarray]:
    """無雑音側の振幅包絡と背景雑音の振幅包絡。後者の長さだけを観測する。"""
    t = np.arange(10 * RATE) / RATE
    stop = RATE if case.profile == "記録不足" else 5 * RATE
    u = t[:stop]
    power = 10.0 ** (-6 * t)
    noise_db = np.full(u.size, -case.snr_db, dtype=float)
    match case.profile:
        case "弱い尾と上昇":
            power = 10.0 ** (-20 * t) + 10.0 ** (-6.3 - t)
            noise_db += np.interp(u, [2, 5], [0, 8])
        case "弱い尾":
            power = 10.0 ** (-20 * t) + 10.0 ** (-6.5 - t)
        case "一定":
            pass
        case "上昇":
            noise_db += 12 * u / 5
        case "下降":
            noise_db -= 12 * u / 5
        case "谷":
            noise_db -= np.interp(u, [0, 1, 2, 5], [0, 6, 8, 0])
        case "早い下降":
            noise_db -= np.minimum(10 * u, 20)
        case "段差":
            noise_db[u >= 2] -= 8
        case "突発":
            noise_db[(u >= 3) & (u < 3.01)] += 45
        case "記録不足":
            power = 10.0 ** (-1.5 * t)
        case "雑音のみ" | "漂動のみ" | "擬似減衰":
            if case.profile == "漂動のみ":
                noise_db -= 12 * u / 5
            elif case.profile == "擬似減衰":
                # 背景音の減衰自体が、指数減衰する拡散残響を模倣する識別不能例。
                noise_db -= np.minimum(25 * u, 50)
            return None, 10.0 ** (noise_db / 20)
        case _:
            raise ValueError(case.profile)
    return np.sqrt(power), 10.0 ** (noise_db / 20)


def simulate(case: Case, seeds: list[np.random.SeedSequence]) -> tuple[np.ndarray, ...]:
    """帯域処理後の同一の無雑音実現と、雑音を加えた観測を対にする。"""
    center = 1_000 * 10 ** {125: -0.9, 250: -0.6, 1000: 0}[case.band]
    low, high = center * 10 ** np.array([-0.15, 0.15])
    sos = butter(3, [low, high], btype="bandpass", fs=RATE, output="sos")
    signal, noise = envelopes(case)
    shape = (len(seeds), len(WIDTHS))
    reference = np.full(shape, np.nan)
    times = np.full(shape, np.nan)
    flagged = np.zeros(shape, dtype=bool)
    variable = np.zeros(len(seeds), dtype=bool)
    for i, seed in enumerate(seeds):
        rng = np.random.Generator(np.random.PCG64(seed))
        wave = sosfilt(sos, noise * rng.standard_normal(noise.size))
        if signal is not None:
            clean = sosfilt(sos, signal * rng.standard_normal(signal.size))
            wave += clean[: noise.size]
            # 不成立例も含め、同じ無雑音IRへの独立回帰を全件求める。
            reference[i] = [reference_time(clean, RATE, width) for width in WIDTHS]
        power = np.square(wave)
        estimate = estimate_noise(power, RATE, center, high - low)
        variable[i] = getattr(estimate, "window", None) is not None
        curve = fit_decay(power, RATE, high - low, estimate)
        for j, fit in enumerate(curve.fits):
            if fit.time_s is not None:
                if not 0 < fit.time_s < np.inf:
                    raise AssertionError(fit)
                times[i, j] = fit.time_s
                flagged[i, j] = bool(estimate.warnings or fit.warnings)
    return reference, times, flagged, variable


def describe(
    reference: np.ndarray,
    old: np.ndarray | None,
    new: np.ndarray,
    flagged: np.ndarray,
    variable: np.ndarray,
) -> str:
    """算出・救済・取消・注意の件数と、各指標の成立例における対照との差を返す。"""
    now = np.isfinite(new)
    counts = f"{now.sum()} 注{flagged.sum()} 変{(variable & now).sum()}"
    if old is not None:
        was = np.isfinite(old)
        gained = now & ~was
        lost = was & ~now
        counts = f"{was.sum()}→{counts} +{gained.sum()} −{lost.sum()}"
    # 無響対照では秒数自体が誤検出。分母を持たないので誤差には集計しない。
    if not np.isfinite(reference).any():
        return counts + " 対照"
    errors = (new / reference - 1) * 100
    after = np.abs(errors) > 10
    bad = f" 大{after.sum()} 無注{(after & ~flagged).sum()}"
    if old is not None:
        before = np.abs(old / reference - 1) > 0.1
        bad = f" 大{before.sum()}→{after.sum()} 新{(after & gained).sum()} 無注{(after & ~flagged).sum()}"
    if not now.any():
        return counts + bad
    lo, median, hi = np.percentile(errors[now], [5, 50, 95])
    return (
        counts + bad + f" {median:+.2f} [{lo:+.2f},{hi:+.2f}] 最大{np.max(np.abs(errors[now])):.2f}"
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pilot", action="store_true", help="調整用の独立な乱数列を使う")
    parser.add_argument("--save", type=Path, help="比較用の試行結果を新規ファイルに保存する")
    parser.add_argument("--before", type=Path, help="同一条件で旧版が保存した試行結果")
    args = parser.parse_args()
    count = 20 if args.pilot else 100
    sources = np.random.SeedSequence([20261213, 83, int(args.pilot)]).spawn(len(CASES))
    labels = np.array([case.name() for case in CASES])
    if args.before:
        with np.load(args.before, allow_pickle=False) as saved:
            np.testing.assert_array_equal(labels, saved["labels"])
            old_ref, old_times = saved["reference"], saved["times"]
    rows = []
    print(f"各条件 {count} 件、左から T20, T30, T60")
    for i, (label, case, source) in enumerate(zip(labels, CASES, sources, strict=True)):
        reference, times, warnings, variable = simulate(case, source.spawn(count))
        rows.append((reference, times, warnings, variable))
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
        print(f"| {label} | {' | '.join(cells)} |", flush=True)
    if args.save:
        reference, times, warnings, variable = map(np.stack, zip(*rows, strict=True))
        # データは数値・真偽・文字列の配列のみ。測定ファイルや既存結果は上書きしない。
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
