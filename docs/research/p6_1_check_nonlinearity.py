"""既知の多項式に対するP6.1のIRを、周波数領域のノルムと局所の直接和で検算する。

製品と共通にするのは実出力のfloat32励振まで。有限逆フィルタは式から組み立て、
通常のIR推定を呼ばずに誤差と符号付きピークを求める。
"""

import argparse
import hashlib
import json
import math
from dataclasses import asdict, replace
from itertools import pairwise
from pathlib import Path

import numpy as np
from p6_1_check_level_noise import check_close, keyed, time_domain_norm

from pyrir.config import InverseConfig, MeasurementConfig
from pyrir.excitation import generate_excitation

LEVELS = (-30, -36, -42)
SAMPLE_RATE = 48_000
DELAY = 48
WINDOW_RADIUS = 96
INVERSE_LENGTH = 2**21
COEFFICIENTS = {"linear": 0.60, "quadratic": 2.0, "cubic": 10.0}
CONFIG = MeasurementConfig(
    sample_rate_hz=SAMPLE_RATE,
    start_frequency_hz=20,
    stop_frequency_hz=6000,
    passband_start_hz=25,
    passband_stop_hz=5400,
    sweep_duration_s=10,
    pre_silence_s=1,
    post_silence_s=4,
    fade_in_s=0.01,
    fade_out_s=0.01,
    output_level_dbfs=-30,
)


def independent_inverse(x: np.ndarray) -> np.ndarray:
    """振幅窓の両遷移を、区分線形の角度とsin²でまとめて表す。"""
    frequency = np.fft.rfftfreq(INVERSE_LENGTH, 1 / SAMPLE_RATE)
    turns = np.interp(frequency, [20, 25, 5400, 6000], [0, 1, 1, 0])
    band = np.sin(np.pi / 2 * turns) ** 2
    spectrum = np.fft.rfft(x, INVERSE_LENGTH)
    regularized_power = np.abs(spectrum) ** 2 + 1e-8 * np.dot(x, x)
    # 零遅延の非因果係数を配列中央(D)へ移す。
    return np.fft.fftshift(np.fft.irfft(band * spectrum.conj() / regularized_power, INVERSE_LENGTH))


def local_response(q: np.ndarray, active: np.ndarray, first_lag: int, last_lag: int) -> np.ndarray:
    """指定ラグの各標本を有限長の畳み込み和で計算する。FFTのIRを再使用しない。"""
    # active は前後の無音を省いた物理出力。既知の伝送遅延を加えた時刻が録音内の原点。
    recording_start = int(CONFIG.pre_silence_s * SAMPLE_RATE) + DELAY
    offset_in_active = INVERSE_LENGTH // 2 - recording_start
    first = offset_in_active + first_lag - (active.size - 1)
    stop = offset_in_active + last_lag + 1
    if not 0 <= first < stop <= q.size:
        raise ValueError("evaluation window exceeds the independent FIR")
    # qの窓を1標本ずつ進め、各行と逆順の録音との内積を求める。窓はビューで共有。
    windows = np.lib.stride_tricks.sliding_window_view(q[first:stop], active.size)
    return np.einsum("ij,j->i", windows, active[::-1].copy())


def check_level(row: dict, level: int) -> tuple[dict, float, float]:
    config = replace(CONFIG, output_level_dbfs=level)
    output = generate_excitation(config)
    if (
        hashlib.sha256(output.astype("<f4", copy=False)).hexdigest()
        != row["actual_excitation_f32le_sha256"]
    ):
        raise ValueError("float32 excitation payload differs from the reported experiment")
    x = output.astype(np.float64)
    dimensions = (x.size, INVERSE_LENGTH, INVERSE_LENGTH // 2, x.size + INVERSE_LENGTH - 1)
    if (
        tuple(
            row[key]
            for key in ("recording_samples", "inverse_samples", "offset_samples", "ir_samples")
        )
        != dimensions
    ):
        raise ValueError("unexpected physical or IR coordinates")
    check_close("excitation_peak_fs", row["excitation_peak_fs"], np.max(np.abs(x)), 1e-15)
    q = independent_inverse(x)
    # 全線形畳み込み長を超える偶数の2べき格子。共通の遅延と前無音は絶対値で消える。
    fft_length = 1 << (dimensions[-1] - 1).bit_length()
    q_spectrum = np.fft.rfft(q, fft_length)
    counts = config.sample_counts()
    active = x[counts.pre_silence_samples : counts.pre_silence_samples + counts.sweep_samples]
    linear = COEFFICIENTS["linear"] * active
    square = COEFFICIENTS["quadratic"] * np.square(active)
    cube = COEFFICIENTS["cubic"] * np.power(active, 3)

    def response_norm(samples: np.ndarray) -> float:
        return time_domain_norm(q_spectrum * np.fft.rfft(samples, fft_length), fft_length)

    linear_spectrum = q_spectrum * np.fft.rfft(linear, fft_length)
    linear_norm = time_domain_norm(linear_spectrum, fft_length)
    # 前無音を省いた座標のIRなので、全体のピークを元の時間軸に戻す。
    peak = int(np.argmax(np.abs(np.fft.irfft(linear_spectrum, fft_length))))
    peak_lag = peak + counts.pre_silence_samples + DELAY - INVERSE_LENGTH // 2
    check_close("linear IR norm", row["linear_ir_l2_norm"], linear_norm, 1e-12)
    ratios = {
        "linear": 0.0,
        "quadratic": response_norm(square) / linear_norm,
        "cubic": response_norm(cube) / linear_norm,
        "combined": response_norm(square + cube) / linear_norm,
    }
    if set(row["models"]) != set(ratios):
        raise ValueError("missing or unexpected model in the experiment")
    max_ratio_error = max(
        check_close(name, row["models"][name]["ir_relative_l2_deviation"], value, 1e-11)
        for name, value in ratios.items()
    )
    max_window_error = 0.0
    if set(row["harmonic_windows"]) != {"quadratic", "cubic"}:
        raise ValueError("incomplete harmonic windows")
    for name, samples, order in (("quadratic", square, 2), ("cubic", cube, 3)):
        # f(t+Δt)=k f(t)。逆処理後は主成分よりΔtだけ前に現れる。
        lag = DELAY - counts.sweep_samples * math.log(order) / math.log(6000 / 20)
        first_lag = round(lag) - WINDOW_RADIUS
        last_lag = round(lag) + WINDOW_RADIUS
        window = local_response(q, samples, first_lag, last_lag)
        background = local_response(q, linear, first_lag, last_lag)
        peak = int(np.argmax(np.abs(window)))
        combined = local_response(q, linear + square + cube, first_lag, last_lag)
        combined_peak = int(np.argmax(np.abs(combined)))
        observed = row["harmonic_windows"][name]
        if (
            observed["order"],
            observed["peak_lag_samples"],
            observed["window_half_width_samples"],
            observed["combined_peak_lag_samples"],
        ) != (order, first_lag + peak, WINDOW_RADIUS, first_lag + combined_peak):
            raise ValueError(f"{name}: wrong order, peak lag or window")
        check_close("analytical harmonic lag", observed["predicted_lag_samples"], lag, 1e-8)
        peak_error = check_close("signed local peak", observed["peak_signed"], window[peak], 1e-12)
        background_error = check_close(
            "linear background",
            observed["linear_background_abs_peak"],
            np.max(np.abs(background)),
            1e-12,
        )
        combined_error = check_close(
            "combined absolute peak",
            observed["combined_abs_peak"],
            abs(combined[combined_peak]),
            1e-12,
        )
        max_window_error = max(max_window_error, peak_error, background_error, combined_error)
        if (
            abs(first_lag + peak - lag) > 20
            or abs(window[peak]) <= np.max(np.abs(background))
            or observed["passed"] is not True
        ):
            raise ValueError("harmonic position or prominence does not meet the protocol")

    for key, signal in (("linear_at_linear_lag", linear), ("cubic_at_linear_lag", cube)):
        sample = local_response(q, signal, DELAY, DELAY)[0]
        error = check_close(key, row[key], sample, 1e-12)
        max_window_error = max(max_window_error, error)
    if (
        not 0 <= row["superposition_relative_l2_residual"] <= 1e-10
        or not 0 <= row["linear_reference_relative_l2_residual"] <= 1e-10
        or row["linear_peak_lag_samples"] != peak_lag
        or peak_lag != DELAY
        or row["passed"] is not True
    ):
        raise ValueError("reported linear control or superposition failed")
    return ratios, max_ratio_error, max_window_error


def verify(report: dict) -> dict:
    if (
        report["reference_measurement_config"] != asdict(CONFIG)
        or report["inverse_config"]
        != asdict(InverseConfig(regularization_alpha=1e-8, memory_budget_bytes=4 * 2**30))
        or report["polynomial_coefficients"] != COEFFICIENTS
        or report["delay_samples"] != DELAY
        or report["location_tolerance_samples"] != 20
        or report["relative_l2_tolerance"] != 1e-10
        or report["change_tolerance_db"] != 0.01
        or report["passed"] is not True
    ):
        raise ValueError("experiment status or model configuration differs from the protocol")
    levels = keyed(report["levels"], ("level_dbfs",), {(level,) for level in LEVELS})
    ratios = {}
    max_ratio_error = max_window_error = 0.0
    for level in LEVELS:
        ratios[level], norm_error, sample_error = check_level(levels[level,], level)
        max_ratio_error = max(norm_error, max_ratio_error)
        max_window_error = max(sample_error, max_window_error)
    # 隣り合う2水準のモデルごとに、報告された変化と理論上のレベル依存性も検査する。
    pairs = {(high, low, name) for high, low in pairwise(LEVELS) for name in ("quadratic", "cubic")}
    comparisons = keyed(
        report["comparisons"], ("high_level_dbfs", "low_level_dbfs", "model"), pairs
    )
    for (high, low, name), row in comparisons.items():
        degree = {"quadratic": 2, "cubic": 3}[name]
        change = 20 * math.log10(ratios[low][name] / ratios[high][name])
        expected = (
            (degree - 1)
            * 20
            * math.log10(levels[low,]["excitation_peak_fs"] / levels[high,]["excitation_peak_fs"])
        )
        check_close("scaling change", row["observed_change_db"], change, 1e-8)
        check_close(
            "predicted change from excitation peaks", row["expected_change_db"], expected, 1e-9
        )
        check_close("fixed-level scaling", change, expected, 0.01)
        if row["passed"] is not True:
            raise ValueError("reported level comparison failed")
    return {
        "verified_levels": len(levels),
        "verified_model_results": sum(map(len, ratios.values())),
        "verified_harmonic_windows": len(levels) * 2,
        "verified_level_pairs": len(comparisons),
        "maximum_relative_l2_ratio_difference": max_ratio_error,
        "maximum_local_coefficient_difference": max_window_error,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path, help="非線形性の結果JSON")
    print(
        json.dumps(
            verify(json.loads(parser.parse_args().report.read_bytes())), indent=2, allow_nan=False
        )
    )


if __name__ == "__main__":
    main()
