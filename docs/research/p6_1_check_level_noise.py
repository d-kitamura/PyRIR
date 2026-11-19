"""P6.1の既知系を周波数領域で独立に解き、レベル・雑音の実験報告を照合する。

入力は p6_1_level_noise.py の出力JSON。励振波形は同じ製品APIで生成する。
逆設計・畳み込み・IR推定はこの検算で独立に計算する。
"""

import argparse
import hashlib
import json
import math
from dataclasses import asdict
from pathlib import Path

import numpy as np
from scipy.fft import next_fast_len

from pyrir.config import MeasurementConfig
from pyrir.excitation import generate_excitation

LEVELS = (-30, -36)
SEEDS = (6101, 6102, 6103)
TAPS = ((57, 0.60), (154, -0.20), (341, 0.10))
ABS_TOL_DB = 1e-9


def check_close(label: str, actual: float, expected: float, tolerance: float) -> float:
    error = abs(actual - expected)
    if not math.isfinite(error) or error > tolerance:
        raise ValueError(f"{label}: {actual} vs {expected}, tolerance {tolerance}")
    return error


def keyed(rows: list, keys: tuple[str, ...], expected: set) -> dict:
    """同じseed・条件の重複や欠落があれば照合できない。"""
    indexed = {tuple(row[key] for key in keys): row for row in rows}
    if len(indexed) != len(rows) or set(indexed) != expected:
        raise ValueError(f"unexpected or duplicate rows for {keys}")
    return indexed


def inverse_response(x: np.ndarray, length: int) -> np.ndarray:
    """実数DFT格子に、通過帯域・正則化・既知のシフトを直接与える。"""
    frequency = np.fft.rfftfreq(length, 1 / 48_000)
    rise = np.clip((frequency - 20) / (25 - 20), 0, 1)
    fall = np.clip((frequency - 18_000) / (20_000 - 18_000), 0, 1)
    band = np.sin(np.pi * rise / 2) ** 2 * np.cos(np.pi * fall / 2) ** 2
    band[frequency >= 20_000] = 0.0
    spectrum = np.fft.rfft(x, length)
    denominator = np.abs(spectrum) ** 2 + 1e-8 * np.dot(x, x)
    return np.fft.fftshift(np.fft.irfft(band * spectrum.conj() / denominator, length))


def time_domain_norm(real_spectrum: np.ndarray, length: int) -> float:
    """Parseval。偶数長DFTのDCとNyquistを各1回、内側のビンを各2回数える。"""
    positive = real_spectrum[1:-1]
    power = 2 * np.vdot(positive, positive).real
    power += abs(real_spectrum[0]) ** 2 + abs(real_spectrum[-1]) ** 2
    return math.sqrt(power / length)


def check_level(report: dict, level_dbfs: int) -> tuple[float, dict, dict]:
    # 製品既定値が将来変わっても今回の実験条件をそのまま再現する。
    config = MeasurementConfig(
        sample_rate_hz=48_000,
        start_frequency_hz=20,
        stop_frequency_hz=20_000,
        passband_start_hz=25,
        passband_stop_hz=18_000,
        sweep_duration_s=10,
        pre_silence_s=1,
        post_silence_s=4,
        output_level_dbfs=level_dbfs,
        fade_in_s=0.01,
        fade_out_s=0.01,
    )
    clean_error = report["clean_ir_relative_l2_error"]
    if not report["clean_check_passed"] or not (0 <= clean_error <= 1e-10):
        raise ValueError("clean relative L2 check failed")
    if (
        report["measurement_config"] != asdict(config)
        or report["inverse_config"]["regularization_alpha"] != 1e-8
    ):
        raise ValueError("measurement or inverse configuration differs from the protocol")
    x_output = generate_excitation(config)
    if (
        hashlib.sha256(x_output.astype("<f4", copy=False)).hexdigest()
        != report["actual_excitation_f32le_sha256"]
    ):
        raise ValueError("excitation payload differs")
    x = x_output.astype(np.float64)
    impulse = np.zeros(342)
    for lag, gain in TAPS:
        impulse[lag] = gain
    full = np.convolve(x, impulse)
    if np.any(full[x.size :]):
        raise ValueError("a nonzero response continues beyond the recording")
    clean = full[: x.size]
    m = 2**21
    q = inverse_response(x, m)
    ir_length = x.size + m - 1
    # 線形畳み込み全長を含む2のべきの格子でノルムを求める。
    fft_length = 1 << (ir_length - 1).bit_length()
    q_fft = np.fft.rfft(q, fft_length)
    clean_norm = time_domain_norm(q_fft * np.fft.rfft(clean, fft_length), fft_length)
    for key in ("reference_l2_norm", "clean_ir_l2_norm"):
        check_close(key, report[key], clean_norm, 1e-12 * clean_norm)

    # 分位点だけは報告と同じ表示前の周波数格子にそろえる。
    grid = next_fast_len(ir_length, real=True)
    frequencies = np.fft.rfftfreq(grid, 1 / 48_000)
    band = (frequencies >= 25) & (frequencies <= 18_000)
    y_band = np.fft.rfft(clean, grid)[band]
    if np.any(y_band == 0) or np.any(np.fft.rfft(q, grid)[band] == 0):
        raise ValueError("a magnitude ratio is undefined")
    sizes = (x.size, m, m // 2, ir_length, grid, y_band.size)
    size_keys = (
        "recording_samples",
        "inverse_samples",
        "offset_samples",
        "ir_samples",
        "fft_length_for_band_metrics",
        "passband_bins",
    )
    if tuple(report[k] for k in size_keys) != sizes:
        raise ValueError("array dimensions, origin or passband grid differ")

    modes = {"fixed": 1.0, "scaled": 10 ** ((level_dbfs + 30) / 20)}
    rows = keyed(
        report["noisy_trials"], ("seed", "noise_mode"), {(s, m) for s in SEEDS for m in modes}
    )
    errors = {"relative_l2_db": 0.0, "magnitude_p50_db": 0.0, "magnitude_p95_db": 0.0}
    expected_relative_db = {}
    for seed in SEEDS:
        noise = 1e-4 * np.random.Generator(np.random.PCG64(seed)).standard_normal(x.size)
        noise_norm = time_domain_norm(q_fft * np.fft.rfft(noise, fft_length), fft_length)
        noise_band = np.fft.rfft(noise, grid)[band]
        for mode, scale in modes.items():
            row = rows[seed, mode]
            if row["comparable_bins"] != y_band.size:
                raise ValueError("missing frequency bins")
            check_close("noise_std_fs", row["noise_std_fs"], 1e-4 * scale, 1e-16)
            relative = noise_norm * scale / clean_norm
            expected_db = 20 * math.log10(relative)
            expected_relative_db[seed, mode] = expected_db
            # 各ビンで |(Y+E)Q|/|YQ| のQが消える。全IRのFFTの代わりに入力だけで検算する。
            difference_db = np.abs(20 * np.log10(np.abs(1 + scale * noise_band / y_band)))
            p50, p95 = np.percentile(difference_db, [50, 95])
            check_close("ir_relative_l2_error", row["ir_relative_l2_error"], relative, 1e-12)
            for key, field, expected in (
                ("relative_l2_db", "ir_relative_l2_error_db", expected_db),
                ("magnitude_p50_db", "passband_abs_db_difference_median", p50),
                ("magnitude_p95_db", "passband_abs_db_difference_p95", p95),
            ):
                error = check_close(field, row[field], expected, ABS_TOL_DB)
                errors[key] = max(errors[key], error)
    return clean_norm, expected_relative_db, errors


def verify(report: dict) -> dict:
    if report["clean_relative_l2_limit"] != 1e-10 or report["paired_change_tolerance_db"] != 0.01:
        raise ValueError("experiment tolerances differ from the protocol")
    if not report["passed"] or report["taps_lag_gain"] != [list(tap) for tap in TAPS]:
        raise ValueError("experiment status or FIR taps differ")
    levels = {r["measurement_config"]["output_level_dbfs"]: r for r in report["levels"]}
    if len(report["levels"]) != len(LEVELS) or set(levels) != set(LEVELS):
        raise ValueError("expected exactly the two protocol levels")
    high_norm, high_trials, high_errors = check_level(levels[-30], -30)
    low_norm, low_trials, low_errors = check_level(levels[-36], -36)
    expected_change = 20 * math.log10(low_norm / high_norm)
    clean_scale = report["clean_scale_change"]
    if (
        not clean_scale["passed"]
        or clean_scale["tolerance_db"] != 0.001
        or clean_scale["expected_change_db"] != 0
    ):
        raise ValueError("clean scale test differs from the protocol")
    check_close("clean scale invariant", expected_change, 0.0, 0.001)
    check_close(
        "clean_scale_change",
        clean_scale["observed_low_minus_high_db"],
        expected_change,
        ABS_TOL_DB,
    )
    pairs = keyed(report["comparisons"], ("seed", "noise_mode"), set(high_trials))
    for key, pair in pairs.items():
        invariant = 6.0 if key[1] == "fixed" else 0.0
        if pair["expected_change_db"] != invariant:
            raise ValueError("unexpected paired change in protocol")
        check_close("paired change invariant", low_trials[key] - high_trials[key], invariant, 0.01)
        check_close(
            "paired level change",
            pair["observed_low_minus_high_db"],
            low_trials[key] - high_trials[key],
            ABS_TOL_DB,
        )
        if not pair["passed"]:
            raise ValueError("paired level check failed")
    return {
        "verified_level_seed_mode_rows": len(high_trials) + len(low_trials),
        "independent_clean_l2_low_minus_high_db": expected_change,
        "largest_report_difference_db": {
            k: max(high_errors[k], low_errors[k]) for k in high_errors
        },
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path, help="検算するP6.1の結果JSON")
    args = parser.parse_args()
    print(json.dumps(verify(json.loads(args.report.read_bytes())), indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
