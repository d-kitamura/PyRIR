"""P6.1の合成実験。出力を6 dB下げたときに加法雑音によるIRの誤差がどう変わるか調べる。

実行例: python docs/research/p6_1_level_noise.py results.json
音声機器や以前の実測ファイルを必要としない。結果には各条件・各seedの値を残す。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import platform
from dataclasses import asdict
from importlib.metadata import version
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
import scipy
from numpy.typing import NDArray
from scipy import fft

from pyrir.config import InverseConfig, MeasurementConfig
from pyrir.excitation import generate_excitation
from pyrir.inverse import design_inverse, estimate_impulse_response

LEVELS_DBFS = (-30.0, -36.0)
TAPS = ((57, 0.60), (154, -0.20), (341, 0.10))
SEEDS = (6101, 6102, 6103)
BASE_NOISE_STD_FS = 1e-4
CLEAN_RELATIVE_L2_LIMIT = 1e-10
CHANGE_TOLERANCE_DB = 0.01
CLEAN_SCALE_TOLERANCE_DB = 0.001


def apply_system(signal: NDArray[np.float64]) -> NDArray[np.float64]:
    """既知の因果的な3タップを加算し、指定した観測長までを返す。"""
    output = np.zeros_like(signal)
    for lag, gain in TAPS:
        output[lag:] += gain * signal[:-lag]
    return output


def finite_target(x: NDArray[np.float64], q: NDArray[np.float64]) -> NDArray[np.float64]:
    """別のFFT長と直接のタップ加算で h*(x*q) を作り、製品の出力長と照合する。"""
    # 末尾には最後のタップ遅延以上のゼロを用意し、x*h の末尾を欠落させない。
    if np.any(x[-max(lag for lag, _ in TAPS) :]):
        raise ValueError("observation too short for the last system tap")
    length = x.size + q.size - 1
    power_of_two = 1 << (length - 1).bit_length()
    kernel = np.fft.irfft(np.fft.rfft(x, power_of_two) * np.fft.rfft(q, power_of_two), power_of_two)
    return apply_system(kernel[:length])


def evaluate_level(level: float) -> dict:
    """励振・逆フィルタ・正解をレベルごとに作り、同じノイズ実現を条件間で対にする。"""
    # 実測で用いた条件を明記し、製品の既定値が変わっても同じ実験を再現する。
    config = MeasurementConfig(
        sample_rate_hz=48_000.0,
        start_frequency_hz=20.0,
        stop_frequency_hz=20_000.0,
        passband_start_hz=25.0,
        passband_stop_hz=18_000.0,
        sweep_duration_s=10.0,
        pre_silence_s=1.0,
        post_silence_s=4.0,
        fade_in_s=0.01,
        fade_out_s=0.01,
        output_level_dbfs=level,
    )
    inverse_config = InverseConfig(regularization_alpha=1e-8, memory_budget_bytes=4 * 2**30)
    output = generate_excitation(config)
    design = design_inverse(output, config, inverse_config, recording_samples=output.size)
    x = output.astype(np.float64)
    recording = apply_system(x)
    reference = finite_target(x, design.coefficients)
    reference_norm = math.sqrt(float(np.sum(reference**2)))
    clean = estimate_impulse_response(recording, design)
    if clean.offset_samples != design.fft_length // 2 or clean.samples.size != reference.size:
        raise ValueError("IR origin or length differs from the reference")
    clean_error = math.sqrt(float(np.sum((clean.samples - reference) ** 2))) / reference_norm

    # 位相を評価しないため、共通原点の位相因子は絶対値を取ると消える。
    # 通過帯域内の全ての等間隔ビンを等しく重み付けし、表示用dB下限を加えない。
    nfft = fft.next_fast_len(reference.size, real=True)
    spacing_hz = config.sample_rate_hz / nfft
    band = slice(
        math.ceil(config.passband_start_hz / spacing_hz),
        math.floor(config.passband_stop_hz / spacing_hz) + 1,
    )
    target_magnitude = np.abs(fft.rfft(reference, nfft)[band])
    rows = []
    for seed in SEEDS:
        # 有限標本のRMSは乱数ごとに自然に変動する。標本RMSでの正規化は行わない。
        unit_noise = np.random.Generator(np.random.PCG64(seed)).standard_normal(x.size)
        gain_ratio = 10 ** ((level - LEVELS_DBFS[0]) / 20)
        for mode, sigma in (
            ("fixed", BASE_NOISE_STD_FS),
            ("scaled", BASE_NOISE_STD_FS * gain_ratio),
        ):
            noise = sigma * unit_noise
            response = estimate_impulse_response(recording + noise, design)
            difference = response.samples - reference
            relative_l2 = math.sqrt(float(np.sum(difference**2))) / reference_norm
            magnitude = np.abs(fft.rfft(response.samples, nfft)[band])
            comparable = (
                (magnitude > 0)
                & np.isfinite(magnitude)
                & (target_magnitude > 0)
                & np.isfinite(target_magnitude)
            )
            if not comparable.any():
                raise ArithmeticError("no comparable magnitude bins")
            delta_db = np.abs(20 * np.log10(magnitude[comparable] / target_magnitude[comparable]))
            median, p95 = np.percentile(delta_db, [50, 95])
            rows.append(
                {
                    "seed": seed,
                    "noise_mode": mode,
                    "noise_std_fs": sigma,
                    "realized_recording_noise_rms_fs": float(np.sqrt(np.mean(noise**2))),
                    "ir_relative_l2_error": relative_l2,
                    "ir_relative_l2_error_db": 20 * math.log10(relative_l2),
                    "comparable_bins": int(delta_db.size),
                    "passband_abs_db_difference_median": float(median),
                    "passband_abs_db_difference_p95": float(p95),
                }
            )
    return {
        "measurement_config": asdict(config),
        "inverse_config": asdict(design.inverse_config),
        "actual_excitation_f32le_sha256": hashlib.sha256(
            output.astype("<f4", copy=False)
        ).hexdigest(),
        "inverse_f64le_sha256": hashlib.sha256(
            design.coefficients.astype("<f8", copy=False)
        ).hexdigest(),
        "recording_samples": x.size,
        "inverse_samples": design.coefficients.size,
        "offset_samples": design.offset_samples,
        "ir_samples": reference.size,
        "fft_length_for_band_metrics": nfft,
        "passband_bins": band.stop - band.start,
        "reference_l2_norm": reference_norm,
        "clean_ir_l2_norm": math.sqrt(float(np.sum(clean.samples**2))),
        "clean_ir_relative_l2_error": clean_error,
        "clean_check_passed": clean_error <= CLEAN_RELATIVE_L2_LIMIT,
        "noisy_trials": rows,
    }


def run() -> dict:
    high, low = [evaluate_level(level) for level in LEVELS_DBFS]
    if high["measurement_config"]["sample_rate_hz"] != low["measurement_config"]["sample_rate_hz"]:
        raise ValueError("sample rates differ between levels")
    if any(high[key] != low[key] for key in ("recording_samples", "ir_samples", "offset_samples")):
        raise ValueError("recording lengths or full IR lag grids differ between levels")
    # 正解の大きさで割る前の全長IRでも、入力レベルを変えて測った系の大きさを保てるか確認。
    clean_scale_change_db = 20 * math.log10(low["clean_ir_l2_norm"] / high["clean_ir_l2_norm"])
    scale_passed = abs(clean_scale_change_db) <= CLEAN_SCALE_TOLERANCE_DB
    comparisons = []
    for a, b in zip(high["noisy_trials"], low["noisy_trials"], strict=True):
        if (a["seed"], a["noise_mode"]) != (b["seed"], b["noise_mode"]):
            raise ValueError("paired conditions differ")
        # λ=α||x||²なのでxの定数倍に対しqは逆数倍。固定雑音は相対的に6 dB上昇する。
        # float32化したxは完全な定数倍ではなく、この数値実験の許容差を適用する。
        expected = LEVELS_DBFS[0] - LEVELS_DBFS[1] if a["noise_mode"] == "fixed" else 0.0
        change = b["ir_relative_l2_error_db"] - a["ir_relative_l2_error_db"]
        comparisons.append(
            {
                "noise_mode": a["noise_mode"],
                "seed": a["seed"],
                "expected_change_db": expected,
                "observed_low_minus_high_db": change,
                "passed": abs(change - expected) <= CHANGE_TOLERANCE_DB,
            }
        )
    return {
        "experiment": "P6.1 synthetic LTI level and additive recording noise",
        "software": {
            "python": platform.python_version(),
            "pyrir": version("pyrir"),
            "numpy": np.__version__,
            "scipy": scipy.__version__,
        },
        "taps_lag_gain": TAPS,
        "generator": "PCG64 standard_normal, float64 synthetic recording, no ADC quantization",
        "clean_relative_l2_limit": CLEAN_RELATIVE_L2_LIMIT,
        "clean_scale_change": {
            "expected_change_db": 0,
            "observed_low_minus_high_db": clean_scale_change_db,
            "tolerance_db": CLEAN_SCALE_TOLERANCE_DB,
            "passed": scale_passed,
        },
        "paired_change_tolerance_db": CHANGE_TOLERANCE_DB,
        "levels": [high, low],
        "comparisons": comparisons,
        "passed": high["clean_check_passed"]
        and low["clean_check_passed"]
        and scale_passed
        and all(row["passed"] for row in comparisons),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="新しく作る結果JSONのパス")
    path = parser.parse_args().output
    if os.path.lexists(path):
        parser.error(f"既に出力先があります: {path}")
    report = run()
    # 全計算・JSON化の後に、同じファイルシステム内で完成したファイルを一度だけ公開する。
    # 同時実行で先に作成された宛先も保持する。Windowsのrenameは既存宛先を拒否する。
    with TemporaryDirectory(dir=path.parent) as tmp:
        staged = Path(tmp) / "report.json"
        staged.write_text(json.dumps(report, indent=2, allow_nan=False) + "\n", encoding="utf-8")
        if os.name == "nt":
            staged.rename(path)
        else:
            os.link(staged, path)
    print(path)
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
