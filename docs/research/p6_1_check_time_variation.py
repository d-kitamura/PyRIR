"""P6.1の時変経路の数値記録を、模擬録音と独立な逆フィルタで検算する。

実行例: python docs/research/p6_1_check_time_variation.py result.json
製品APIから共有する波形は、DACへ送るfloat32の実励振のみ。
"""

import argparse
import hashlib
import json
import math
from dataclasses import asdict
from pathlib import Path

import numpy as np
from p6_1_check_level_noise import check_close, inverse_response, time_domain_norm

from pyrir.config import InverseConfig, MeasurementConfig
from pyrir.excitation import generate_excitation

SAMPLE_RATE = 48_000
FIR_LENGTH = 2**21
FFT_LENGTH = 2**22
FIRST_DELAY = 48
LAST_DELAY = 49
START_GAIN = 0.6
END_GAIN = 0.3
PROBES_HZ = (100, 200, 4000, 12000)
CONFIG = MeasurementConfig(
    sample_rate_hz=SAMPLE_RATE,
    start_frequency_hz=20,
    stop_frequency_hz=20000,
    passband_start_hz=25,
    passband_stop_hz=18000,
    sweep_duration_s=10,
    pre_silence_s=1,
    post_silence_s=4,
    fade_in_s=0.01,
    fade_out_s=0.01,
    output_level_dbfs=-30,
)


def measurement_grid() -> tuple[np.ndarray, list[int]]:
    """名目周波数と実際に当たったDFTビンを区別し、通過帯域の内側で照合する。"""
    spacing = SAMPLE_RATE / FFT_LENGTH
    first, last = math.ceil(25 / spacing), math.floor(18000 / spacing)
    nominal = np.geomspace(25, 18000, 121)
    bins = {min(last, max(first, round(f / spacing))) for f in nominal}
    probes = [round(f / spacing) for f in PROBES_HZ]
    return np.array(sorted(bins.union(probes))), probes


def delayed(x: np.ndarray, lag: int) -> np.ndarray:
    # 因果的な単一タップの畳み込みから録音を構成する。末尾が欠けないことも確認する。
    tap = np.zeros(lag + 1)
    tap[lag] = START_GAIN
    full = np.convolve(x, tap)
    if np.any(full[x.size :]):
        raise ValueError("nonzero tail outside the recording")
    return full[: x.size]


def measurements(x: np.ndarray) -> dict[str, np.ndarray]:
    """切替点を収録標本で定め、始状態に経路の変化分を加える。"""
    baseline = delayed(x, FIRST_DELAY)
    fixed_delay = delayed(x, LAST_DELAY)
    fixed_gain = (END_GAIN / START_GAIN) * baseline
    # tは、最初の経路で有音部先頭が到着してからの時間。幅0.50秒のsin²は半余弦と等価。
    arrival = CONFIG.sample_counts().pre_silence_samples + FIRST_DELAY
    first = arrival + round(4.75 * SAMPLE_RATE)
    last = arrival + round(5.25 * SAMPLE_RATE)
    weight = np.zeros(x.size)
    weight[first : last + 1] = np.sin(np.linspace(0, np.pi / 2, last - first + 1)) ** 2
    weight[last + 1 :] = 1
    return {
        "baseline": baseline,
        "fixed_gain": fixed_gain,
        "fixed_delay": fixed_delay,
        "varying_gain": baseline + weight * (fixed_gain - baseline),
        "varying_delay": baseline + weight * (fixed_delay - baseline),
    }


def bounded_difference(
    label: str, observed: np.ndarray, expected: np.ndarray, limit: float
) -> float:
    if observed.shape != expected.shape:
        raise ValueError(f"{label}: unexpected array shape")
    maximum = float(np.max(np.abs(observed - expected)))
    return check_close(label, maximum, 0.0, limit)


def check_endpoint(
    name: str, bins: np.ndarray, probes: list[int], ratio: np.ndarray, row: dict
) -> None:
    # 遅延が1標本増えると exp(-j2πk/N) 倍。時変時は切替から離れた周波数だけを比較する。
    gain = END_GAIN / START_GAIN if name.endswith("gain") else 1.0
    extra_delay = int(name.endswith("delay"))
    if name.startswith("varying"):
        comparison = np.searchsorted(bins, probes)
        final = gain * np.exp(-2j * np.pi * np.array(probes) * extra_delay / FFT_LENGTH)
        early = np.array(PROBES_HZ) <= 200
        expected = np.where(early, 1.0, final)
        other = np.where(early, final, 1.0)
        # 低域の1標本差は位相許容値の2°未満。複素平面上で2つの固定状態を識別する。
        observed = ratio[comparison]
        closer = np.abs(observed - expected) < np.abs(observed - other)
        amplitude = 10 ** (np.asarray(row["magnitude_db"])[comparison] / 20)
        phase = np.deg2rad(np.asarray(row["phase_deg"])[comparison])
        reported = amplitude * np.exp(1j * phase)
        if (
            not np.all(closer)
            or not np.all(np.abs(reported - expected) < np.abs(reported - other))
            or row["probe_closer_to_expected_state"] != closer.tolist()
        ):
            raise ValueError(f"{name}: failed to distinguish initial and final states")
        tolerance_db, tolerance_deg = 0.15, 2.0
    else:
        comparison = slice(None)
        expected = gain * np.exp(-2j * np.pi * bins * extra_delay / FFT_LENGTH)
        tolerance_db = tolerance_deg = 1e-8
    residual = ratio[comparison] / expected
    for field, value, tolerance in (
        ("maximum_checked_magnitude_error_db", 20 * np.log10(np.abs(residual)), tolerance_db),
        ("maximum_checked_phase_error_deg", np.angle(residual, deg=True), tolerance_deg),
    ):
        maximum = float(np.max(np.abs(value)))
        check_close(field, maximum, 0.0, tolerance)
        check_close(field, row[field], maximum, 1e-8)


def verify(report: dict) -> dict:
    bins, probes = measurement_grid()
    if (
        report["measurement_config"] != asdict(CONFIG)
        or report["inverse_config"]
        != asdict(InverseConfig(regularization_alpha=1e-8, memory_budget_bytes=4 * 2**30))
        or report["transition_s"] != [4.75, 5.25]
        or report["delay_samples"] != [FIRST_DELAY, LAST_DELAY]
        or report["gains"] != [START_GAIN, END_GAIN]
        or report["fft_length"] != FFT_LENGTH
        or report["passed"] is not True
        or report["frequency_bins"] != bins.tolist()
        or report["probe_bins"] != probes
        or report["probe_frequencies_hz"] != list(PROBES_HZ)
        or report["relative_l2_tolerance"] != 1e-10
        or report["fixed_magnitude_tolerance_db"] != 1e-8
        or report["fixed_phase_tolerance_deg"] != 1e-8
        or report["probe_magnitude_tolerance_db"] != 0.15
        or report["probe_phase_tolerance_deg"] != 2
    ):
        raise ValueError("reported experiment settings or spectral grid differ from the protocol")
    output = generate_excitation(CONFIG)
    if report["actual_excitation_f32le_sha256"] != hashlib.sha256(output.astype("<f4")).hexdigest():
        raise ValueError("excitation waveform differs from the report")
    x = output.astype(np.float64)
    raw = measurements(x)
    if set(report["cases"]) != set(raw):
        raise ValueError("missing or unexpected case")
    q = np.fft.rfft(inverse_response(x, FIR_LENGTH), FFT_LENGTH)
    # FFT長は全長IR（Ny+Nq-1）以上なので、Parsevalで折返しのない差のノルムを測れる。
    ir_length = x.size + FIR_LENGTH - 1
    base = np.fft.rfft(raw["baseline"], FFT_LENGTH)
    base_norm = time_domain_norm(base * q, FFT_LENGTH)
    dimensions = (x.size, FIR_LENGTH, FIR_LENGTH // 2, ir_length)
    fields = ("recording_samples", "inverse_samples", "offset_samples", "ir_samples")
    if tuple(report[field] for field in fields) != dimensions:
        raise ValueError("full IR length or origin differs")
    if not 0 <= report["baseline_reference_relative_l2_residual"] <= 1e-10:
        raise ValueError("baseline residual exceeds the protocol")
    check_close("baseline norm", report["baseline_ir_l2_norm"], base_norm, 1e-12)
    if np.any((base[bins] == 0) | (q[bins] == 0)):
        raise ValueError("relative transfer is undefined at a selected bin")
    max_magnitude_error = max_phase_error = max_l2_error = 0.0
    for name, recording in raw.items():
        row = report["cases"][name]
        y = np.fft.rfft(recording, FFT_LENGTH)
        # Z=YQ。共通のQは比で消えるため、製品側のIRやそのFFTを参照せず検査できる。
        ratio = y[bins] / base[bins]
        db = bounded_difference(
            "magnitude [dB]", np.asarray(row["magnitude_db"]), 20 * np.log10(np.abs(ratio)), 1e-8
        )
        # 出力仕様は主値(-180°～180°)。2πだけ移動した報告も拾うため、主値を直接比較する。
        deg = bounded_difference(
            "phase [deg]", np.asarray(row["phase_deg"]), np.angle(ratio, deg=True), 1e-8
        )
        check_endpoint(name, bins, probes, ratio, row)
        max_magnitude_error = max(db, max_magnitude_error)
        max_phase_error = max(deg, max_phase_error)
        final_name = name.replace("varying_", "fixed_")
        final_difference = np.fft.rfft(recording - raw[final_name], FFT_LENGTH)
        for key, delta in (
            ("relative_l2_from_baseline", y - base),
            ("relative_l2_from_final", final_difference),
        ):
            norm = time_domain_norm(delta * q, FFT_LENGTH) / base_norm
            error = check_close(key, row[key], norm, 1e-11)
            max_l2_error = max(max_l2_error, error)
        impulse = np.fft.irfft(y * q, FFT_LENGTH)[:ir_length]
        index = int(np.argmax(np.abs(impulse)))
        if (
            row["peak_lag_samples"] != index - FIR_LENGTH // 2
            or row["final_control"] != final_name
            or row["passed"] is not True
            or not 0 <= row["reference_relative_l2_residual"] <= 1e-10
        ):
            raise ValueError(f"{name}: unexpected full IR lag or failed reference")
    return {
        "verified_cases": len(raw),
        "spectral_bins_per_case": bins.size,
        "maximum_relative_l2_difference": max_l2_error,
        "maximum_magnitude_difference_db": max_magnitude_error,
        "maximum_phase_difference_deg": max_phase_error,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path, help="検算する時変系実験の結果JSON")
    report = json.loads(parser.parse_args().report.read_bytes())
    print(json.dumps(verify(report), indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
