"""低域で局所回帰の低下幅が10 dBに足りなかった波形を同じ条件で再検査する。

予備試験・本試験ともに旧版で該当する試行番号を先に列挙する。
p7-4-low-boundary.md の手順で、同一の無雑音波形に対する差を調べる。
"""

import argparse
import csv
from hashlib import sha256
from pathlib import Path

import numpy as np
from p7_4_decay_checks import WIDTHS, reference_time
from scipy.signal import butter, sosfilt

from pyrir._decay_fit import fit_decay
from pyrir._decay_noise import estimate_noise

RATE = 8_000
T = np.arange(5 * RATE) / RATE
COUNT = 2500


def waveforms(seed: int, band: int, index: int) -> tuple[float, float, np.ndarray, np.ndarray]:
    """二段の拡散減衰・共振・遅い反射に、定常音や通過音に似た強弱を重ねる。"""
    rng = np.random.default_rng([seed, band, index])
    center = 1000 * 10 ** (-0.9 if band == 125 else -0.6)
    low, high = center * 10 ** np.array([-0.15, 0.15])
    sos = butter(3, [low, high], fs=RATE, btype="bandpass", output="sos")
    primary = rng.uniform(0.27, 0.55)
    secondary = rng.uniform(0.7, 1.6)
    level = rng.uniform(42, 70)
    snr = rng.uniform(63, 90)

    def diffuse():
        return sosfilt(sos, rng.standard_normal(T.size))

    clean = diffuse() * 10 ** (-3 * T / primary)
    mode = index % 8
    # 正弦波の初期パワーを理想矩形帯域での白色雑音に合わせる近似。
    tone = np.sin(2 * np.pi * center * T) * np.sqrt((high - low) / RATE * 4)
    if mode < 6:
        extra = diffuse() if mode % 2 == 0 else tone
        clean += extra * 10 ** (-level / 20 - 3 * T / secondary)
    if mode == 6:
        lag = int(RATE * rng.uniform(0.45, 1))
        clean[lag:] += clean[:-lag] * 10 ** (-level / 20)
    noise = diffuse()
    if mode in [2, 3, 5]:
        noise += tone * rng.uniform(0.1, 0.5)
    if mode in [4, 5, 7]:
        noise *= 1 + 2 * np.exp(-(((T - rng.uniform(0.3, 4)) / 0.3) ** 2))
    observed = clean + noise * 10 ** (-snr / 20)
    return center, high - low, clean, observed**2


def screen(path: Path, seed: int) -> None:
    with path.open("x", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream)
        for band in (125, 250):
            for index in range(COUNT):
                center, width, _, power = waveforms(seed, band, index)
                est = estimate_noise(power, RATE, center, width)
                if est.reason and est.diagnostic and "直線の低下幅" in est.diagnostic.detail:
                    writer.writerow(
                        [
                            seed,
                            band,
                            index,
                            sha256(power.tobytes()).hexdigest(),
                            est.diagnostic.detail,
                        ]
                    )
            print(f"{band} Hz 終了", flush=True)


def review(path: Path, seed: int) -> None:
    with path.open(encoding="utf-8", newline="") as stream:
        cases = list(csv.reader(stream))
    for band in (125, 250):
        selected = [row for row in cases if int(row[1]) == band]
        errors = {width: [] for width in WIDTHS}
        converged = 0
        for saved_seed, _, num, digest, detail in selected:
            center, width, clean, power = waveforms(seed, band, int(num))
            assert int(saved_seed) == seed and digest == sha256(power.tobytes()).hexdigest()
            est = estimate_noise(power, RATE, center, width)
            if est.reason:
                assert est.diagnostic.retry_detail
                continue
            assert est.window and est.warnings
            converged += 1
            curve = fit_decay(power, RATE, width, est)
            row = []
            for fit in curve.fits:
                if fit.time_s is None:
                    row.append("—")
                else:
                    ref = reference_time(clean, RATE, fit.width_db)
                    diff = 100 * (fit.time_s / ref - 1)
                    errors[fit.width_db].append(abs(diff))
                    row.append(f"{diff:+.4f}")
            print(band, num, detail, *row)
        print(band, "低下幅不足", len(selected), "交点確定", converged)
        for width, err in errors.items():
            if err:
                print(
                    f"T{width} {len(err)}件  中央値 {np.median(err):.4f}%  最大 {max(err):.4f}%  5%超 {sum(e > 5 for e in err)}件"
                )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pilot", action="store_true")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--screen", type=Path)
    mode.add_argument("--before", type=Path)
    args = parser.parse_args()
    seed = 851149 if args.pilot else 853971
    if args.screen:
        screen(args.screen, seed)
    else:
        review(args.before, seed)
