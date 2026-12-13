"""D085　家庭の環境音を模した信号を録音に重ねるオフライン試験。音声機器は使わない。"""

import argparse
from pathlib import Path

import numpy as np
from p7_4_decay_checks import WIDTHS, reference_time
from scipy.signal import butter, fftconvolve, sosfilt

from pyrir._acquisition_models import REPETITIONS_FLAG
from pyrir._sweep_average import synchronous_average
from pyrir.config import MeasurementConfig
from pyrir.excitation import generate_excitation
from pyrir.inverse import design_inverse, estimate_impulse_response
from pyrir.reverberation import analyze_reverberation
from pyrir.storage import Recording, StoredExcitation

RATE = 48_000
BANDS = (125, 250, 500)
REPEATS = 10
LAG = round(0.096 * RATE)
MODES = ("無雑音", "同期1", "同期10", "定常1", "定常10", "通過1", "通過10", "直接音", "背景音")


def reference(h: np.ndarray) -> np.ndarray:
    """既知の無雑音経路から直接求める。逆フィルタも開始点推定も通さない。"""
    times = []
    for exponent in (-0.9, -0.6, -0.3):
        center = 1000 * 10**exponent
        edges = center * 10 ** np.array([-0.15, 0.15])
        sos = butter(3, edges, fs=RATE, btype="bandpass", output="sos")
        clean = sosfilt(sos, h)
        times.append([reference_time(clean, RATE, width) for width in WIDTHS])
    return np.array(times)


def rms(samples: np.ndarray) -> float:
    return float(np.sqrt(np.mean(np.square(samples))))


def average(capture: np.ndarray, excitation: StoredExcitation) -> np.ndarray:
    """模擬取得はメモリ上に限る。実際の録音と同じ周期境界で加算する。"""
    if np.max(np.abs(capture)) >= 1:
        raise ValueError("平均前の模擬入力が飽和")
    raw = Recording(
        capture.ravel(),
        RATE,
        excitation=excitation,
        acquisition={
            "status": "valid",
            "completion": "complete",
            "flags": {REPETITIONS_FLAG: str(REPEATS), "simulation": "true"},
        },
    )
    mean = synchronous_average(raw, REPEATS).samples
    np.testing.assert_array_equal(mean, capture.mean(axis=0, dtype=np.float64))
    return mean


def recordings(h: np.ndarray, excitation: StoredExcitation, rng: np.random.Generator):
    """発音区間を基準とした雑音を、逆処理の前に加える。"""
    x = excitation.samples.astype(np.float64)
    t = np.arange(x.size) / RATE
    wet = np.pad(fftconvolve(x, h), (LAG, 0))[: x.size]
    scale = rms(wet[RATE + LAG : 11 * RATE + LAG])
    yield wet.astype(np.float32)

    # 15秒周期で位相が戻る周波数を選ぶ。同期平均で消えない音の対照。
    phase = rng.uniform(0, 2 * np.pi, 3)
    tonal = sum(np.sin(2 * np.pi * f * t + p) for f, p in zip((120, 240, 480), phase, strict=True))
    tonal *= scale * 10 ** (-55 / 20) / rms(tonal)
    coherent = np.tile((wet + tonal).astype(np.float32), (REPEATS, 1))
    yield coherent[0]
    yield average(coherent, excitation)

    # 送風音は10周期を連続生成。1周期と10周期の比較で同じ最初の録音を使う。
    fan = butter(2, (65, 1800), btype="bandpass", fs=RATE, output="sos")
    stream = sosfilt(fan, rng.standard_normal(x.size * REPEATS)).reshape(REPEATS, x.size)
    stream *= scale * 10 ** (-48 / 20) / rms(stream)
    stream += tonal
    steady = (wet + stream).astype(np.float32)
    yield steady[0]
    yield average(steady, excitation)

    # 通過中に増減する低音を第1周期だけに加える。実車種や速度は想定しない。
    road = butter(2, (65, 700), btype="bandpass", fs=RATE, output="sos")
    passing = sosfilt(road, rng.standard_normal(x.size))
    passing *= scale * 10 ** (-30 / 20) / rms(passing)
    stream[0] += passing * np.exp(-0.5 * ((t - 5.1) / 0.85) ** 2)
    combined = (wet + stream).astype(np.float32)
    yield combined[0]
    yield average(combined, excitation)
    direct = np.pad(h[0] * x[:-LAG], (LAG, 0))
    yield (direct + stream[0]).astype(np.float32)
    yield stream[0].astype(np.float32)


def run(pilot: bool) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    config = MeasurementConfig(sample_rate_hz=RATE)
    x = generate_excitation(config)
    excitation = StoredExcitation(x, config)
    design = design_inverse(x, config, recording_samples=x.size)
    print("励振長・既知オフセット", x.size, design.offset_samples, flush=True)
    seeds = np.random.SeedSequence([20261213, 85, 48, int(pilot)]).spawn(1 if pilot else 6)
    reference_s = np.empty((len(seeds), len(BANDS), len(WIDTHS)))
    results = np.full((len(seeds), len(MODES), len(BANDS), len(WIDTHS)), np.nan)
    flags = np.zeros(results.shape, dtype=bool)
    t = np.arange(3 * RATE) / RATE
    for i, seed in enumerate(seeds):
        rng = np.random.Generator(np.random.PCG64(seed))
        h = 0.004 * rng.standard_normal(t.size) * 10 ** (-3 * t / 0.38)
        h[0] += 0.12
        reference_s[i] = reference(h)
        for j, y in enumerate(recordings(h, excitation, rng)):
            if np.max(np.abs(y)) >= 1:
                raise ValueError("模擬入力が飽和")
            ir = estimate_impulse_response(y, design)
            result = analyze_reverberation(ir.samples, ir.offset_samples, config, bands=BANDS)
            for k, band in enumerate(result.bands):
                for m, fit in enumerate(band.curve.fits):
                    if fit.time_s is not None:
                        results[i, j, k, m] = fit.time_s
                        flags[i, j, k, m] = bool(
                            result.warnings or band.estimate.warnings or fit.warnings
                        )
                        # 旧版からの誤差も追跡する。残響のない対照は基準と比較しない。
                        if j < len(MODES) - 2 and abs(fit.time_s / reference_s[i, k, m] - 1) > 0.05:
                            print(
                                "差が5%を超えた例",
                                i + 1,
                                MODES[j],
                                BANDS[k],
                                "基準",
                                reference_s[i, k, m],
                                "交点",
                                band.estimate.intersection_s,
                                fit,
                            )
        np.testing.assert_array_equal(results[i, 1], results[i, 2])
        print("完了", i + 1, flush=True)
    return reference_s, results, flags


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pilot", action="store_true")
    parser.add_argument("--before", type=Path)
    parser.add_argument("--save", type=Path)
    args = parser.parse_args()
    ref, data, flags = run(args.pilot)
    if args.save:
        with args.save.open("xb") as output:
            np.savez_compressed(output, reference=ref, times=data, warnings=flags)
    valid = np.isfinite(data)
    if args.before:
        with np.load(args.before, allow_pickle=False) as old:
            np.testing.assert_array_equal(ref, old["reference"])
            previous = np.isfinite(old["times"])
            shared = previous & valid
            np.testing.assert_array_equal(data[shared], old["times"][shared])
    else:
        previous = valid
    for i, mode in enumerate(MODES):
        print(
            mode,
            "前回・今回の算出数 (指標別)",
            previous[:, i].sum(axis=(0, 1)),
            valid[:, i].sum(axis=(0, 1)),
            "今回の内訳 (帯域×指標)",
            valid[:, i].sum(axis=0),
            "注意",
            flags[:, i].sum(),
        )
        if i >= len(MODES) - 2:
            continue
        delta = 100 * (data[:, i] / ref - 1)
        for label, mask in (("全体", valid[:, i]), ("新規", valid[:, i] & ~previous[:, i])):
            if mask.any():
                err = np.abs(delta[mask])
                print(
                    label,
                    mask.sum(),
                    "絶対差の中央値・最大・5%超",
                    np.median(err),
                    err.max(),
                    (err > 5).sum(),
                )
    print(
        "新規・保留・対照での誤算出",
        (valid & ~previous).sum(),
        (~valid & previous).sum(),
        valid[:, -2:].sum(),
    )


if __name__ == "__main__":
    main()
