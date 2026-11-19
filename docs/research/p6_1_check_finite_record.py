"""既知の有限反射を使い、収録長の実験報告を独立に検算する。

使用例: python docs/research/p6_1_check_finite_record.py results.json
製品から使うのは励振の生成のみ。原録音を遅延間隔ごとのFIRで再構成し、
短い録音で失った成分のエネルギーと振幅比を周波数領域で求める。
"""

import argparse
import hashlib
import json
from dataclasses import asdict, replace
from pathlib import Path

import numpy as np
from p6_1_check_level_noise import check_close, inverse_response, keyed, time_domain_norm
from scipy.fft import next_fast_len
from scipy.signal import lfilter

from pyrir.config import MeasurementConfig
from pyrir.excitation import generate_excitation

POST_SECONDS = (0, 0.25, 0.75, 1.5, 4)
LONG_CONFIG = MeasurementConfig(
    sample_rate_hz=48_000,
    start_frequency_hz=20,
    stop_frequency_hz=20_000,
    passband_start_hz=25,
    passband_stop_hz=18_000,
    sweep_duration_s=10,
    pre_silence_s=1,
    post_silence_s=4,
    output_level_dbfs=-30,
    fade_in_s=0.01,
    fade_out_s=0.01,
)
# どちらも48標本後の直接音と、一定間隔の反射成分に分けて計算できる。
ECHOES = {
    "late_reflection": (36_000, [0.3]),
    "decaying_echoes": (6_000, [0.25 * 0.80**k for k in range(12)]),
}


def complete_recording(x: np.ndarray, spacing: int, gains: list[float]) -> np.ndarray:
    """間隔で折りたたんだ各列を独立に畳み込む。各行を1つ遅らせるとspacing標本遅れる。"""
    rows = x.astype(np.float64).reshape(-1, spacing)
    # 末尾に余裕のある長い列で一度だけ計算するため、全タップを収録できる。
    y = lfilter([0.0, *gains], [1.0], rows, axis=0).ravel()
    y[48:] += 0.6 * x[:-48].astype(np.float64)
    return y


def verify(report: dict) -> dict:
    model_taps = {
        model: [[48, 0.6], *[[i * hop, g] for i, g in enumerate(gains, 1)]]
        for model, (hop, gains) in ECHOES.items()
    }
    if report["models"] != model_taps or not report["passed"]:
        raise ValueError("unexpected FIR or failed experiment")
    if (
        report["reference_measurement_config"] != asdict(LONG_CONFIG)
        or report["inverse_config"]["regularization_alpha"] != 1e-8
        or report["relative_l2_tolerance"] != 1e-10
    ):
        raise ValueError("the report does not match the finite-record protocol")
    cases = keyed(
        report["cases"], ("model", "post_silence_s"), {(m, t) for m in ECHOES for t in POST_SECONDS}
    )
    designs = keyed(report["designs"], ("post_silence_s",), {(t,) for t in POST_SECONDS})
    full_x = generate_excitation(LONG_CONFIG)
    if report["reference_recording_samples"] != full_x.size:
        raise ValueError("reference recording length differs")
    counts = LONG_CONFIG.sample_counts()
    end = counts.pre_silence_samples + counts.sweep_samples
    # この条件では最短の記録でも528,000標本ある。全水準で同じ逆FIR長を用いる。
    m = 2**21
    reference_length = full_x.size + m - 1
    fft_length = 1 << (reference_length - 1).bit_length()
    grid = next_fast_len(reference_length, real=True)
    hz = np.fft.rfftfreq(grid, 1 / LONG_CONFIG.sample_rate_hz)
    band = (hz >= 25) & (hz <= 18_000)
    bin_count = int(np.count_nonzero(band))
    recordings = {model: complete_recording(full_x, *echoes) for model, echoes in ECHOES.items()}
    full_spectra = {model: np.fft.rfft(y, grid)[band] for model, y in recordings.items()}
    maxima = {"missing_y_relative_l2": 0.0, "ir_relative_l2_error": 0.0, "passband_db": 0.0}
    for post in POST_SECONDS:
        x = generate_excitation(replace(LONG_CONFIG, post_silence_s=post))
        n = x.size
        if not np.array_equal(x, full_x[:n]) or np.any(x[end:]):
            raise ValueError("the active excitation changed between durations")
        design = designs[(post,)]
        if (
            design["excitation_f32le_sha256"] != hashlib.sha256(x.astype("<f4")).hexdigest()
            or design["reference_fft_length"] != fft_length
        ):
            raise ValueError(f"{post}: inconsistent excitation or reference FFT")
        # 通過帯域形状・αは先のレベル実験と同じ。各水準の入力で独立に再設計する。
        q = inverse_response(x.astype(np.float64), m)
        q_fft = np.fft.rfft(q, fft_length)
        if np.any(np.fft.rfft(q, grid)[band] == 0):
            raise ValueError("a passband inverse coefficient is zero")
        for model, y in recordings.items():
            case = cases[model, post]
            last_delay = model_taps[model][-1][0]
            complete = n >= end + last_delay  # 半開区間の理論上の終端を収録する設定
            expected = {
                "captured_samples": n,
                "native_ir_samples": n + m - 1,
                "padded_ir_samples": reference_length,
                "inverse_samples": m,
                "offset_samples": m // 2,
                "last_tap_lag_samples": last_delay,
                "band_fft_length": grid,
                "expected_complete": complete,
                "passband_bins": bin_count,
                "comparable_bins": bin_count,
            }
            if any(case[k] != v for k, v in expected.items()) or not case["passed"]:
                raise ValueError(f"{model} {post}: inconsistent dimensions, support, or status")
            # 欠落部だけをN点目から配列先頭に移す。時間平行移動はノルムに影響しない。
            missed = y[n:]
            if complete != (not np.any(missed)):
                raise ValueError(f"{model} {post}: unexpected tail support")
            if complete:
                if (
                    case["missing_y_relative_l2"] != 0
                    or not 0 <= case["ir_relative_l2_error"] <= 1e-10
                ):
                    raise ValueError("reported complete case does not meet the protocol")
            elif case["missing_y_relative_l2"] <= 0 or case["ir_relative_l2_error"] <= 1e-10:
                raise ValueError("reported incomplete case does not meet the protocol")
            missed_ratio = np.linalg.norm(missed) / np.linalg.norm(y)
            target_norm = time_domain_norm(q_fft * np.fft.rfft(y, fft_length), fft_length)
            missing_norm = time_domain_norm(q_fft * np.fft.rfft(missed, fft_length), fft_length)
            for name, value in (
                ("missing_y_relative_l2", missed_ratio),
                ("ir_relative_l2_error", missing_norm / target_norm),
            ):
                error = check_close(name, case[name], value, 1e-10)
                maxima[name] = max(maxima[name], error)
            # Qは比で消える。各録音を一度だけFFTし、実験と同じ線形周波数格子を使う。
            spectrum = np.fft.rfft(y[:n], grid)[band]
            full_spectrum = full_spectra[model]
            if np.any(spectrum == 0) or np.any(full_spectrum == 0):
                raise ValueError("magnitude difference undefined on the reference grid")
            db_error = np.abs(20 * np.log10(np.abs(spectrum) / np.abs(full_spectrum)))
            for field, quantile in (("median", 50), ("p95", 95)):
                discrepancy = check_close(
                    f"{model} {post} {field}",
                    case["passband_abs_db_difference_" + field],
                    np.percentile(db_error, quantile),
                    1e-8,
                )
                maxima["passband_db"] = max(maxima["passband_db"], discrepancy)
            if not 0 <= case["identity_relative_l2_residual"] <= 1e-10:
                raise ValueError("reported time-domain identity failed")
            # 最後の反射位置(D+L)だけを時間領域の内積で検算。符号と原点も確認する。
            index = m // 2 + last_delay
            for field, samples in (("reference", y), ("observed", y[:n])):
                size = min(index + 1, samples.size)
                coefficient = np.dot(samples[:size], q[index - size + 1 : index + 1][::-1])
                check_close(
                    f"last_tap_{field}", case[f"last_tap_{field}_ir_sample"], coefficient, 1e-11
                )
    return {"verified_cases": len(cases), "maximum_report_differences": maxima}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path, help="有限収録長の結果JSON")
    report = json.loads(parser.parse_args().report.read_bytes())
    print(json.dumps(verify(report), indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
