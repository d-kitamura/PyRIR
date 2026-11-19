"""振幅を変えた通常ESSを既知の2次・3次の非線形系に通し、全長IRの変化を調べる。

実行例: python docs/research/p6_1_nonlinearity.py results.json
録音は無雑音の合成波形で、単一の遅延以外にメモリを持たない系を使う。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import platform
from dataclasses import asdict, replace
from importlib.metadata import version
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
import scipy
from numpy.typing import NDArray

from pyrir.config import InverseConfig, MeasurementConfig
from pyrir.excitation import generate_excitation
from pyrir.inverse import design_inverse, estimate_impulse_response

CONFIG = MeasurementConfig(
    sample_rate_hz=48_000,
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
INVERSE = InverseConfig(regularization_alpha=1e-8, memory_budget_bytes=4 * 2**30)
LEVELS_DBFS = (-30.0, -36.0, -42.0)
DELAY_SAMPLES = 48
COEFFICIENTS = {"linear": 0.6, "quadratic": 2.0, "cubic": 10.0}
ORDERS = {"quadratic": 2, "cubic": 3}
WINDOW_HALF_WIDTH_SAMPLES = 96
LOCATION_TOLERANCE_SAMPLES = 20
RELATIVE_L2_TOLERANCE = 1e-10
CHANGE_TOLERANCE_DB = 0.01


def norm(samples: NDArray[np.float64]) -> float:
    return math.sqrt(float(np.sum(samples**2)))


def delayed(samples: NDArray[np.float64]) -> NDArray[np.float64]:
    """完全収録を確保した既知系。列の外へ出る末尾が全て0であることを確認する。"""
    if np.any(samples[-DELAY_SAMPLES:]):
        raise ValueError("recording does not cover the delayed signal")
    recording = np.zeros_like(samples)
    recording[DELAY_SAMPLES:] = samples[:-DELAY_SAMPLES]
    return recording


def harmonic_window(
    order: int,
    config: MeasurementConfig,
    offset: int,
    linear: NDArray,
    residual: NDArray,
    combined: NDArray,
) -> dict:
    # 通常ESSの瞬時周波数では f(t + L ln k) = k f(t)。
    # 有限帯域・位相定数のため、この座標に波形の正ピークが来るとは限らない。
    sweep_samples = config.sample_counts().sweep_samples
    sweep_rate = math.log(config.stop_frequency_hz / config.start_frequency_hz)
    predicted = DELAY_SAMPLES - sweep_samples * math.log(order) / sweep_rate
    start = offset + round(predicted) - WINDOW_HALF_WIDTH_SAMPLES
    stop = offset + round(predicted) + WINDOW_HALF_WIDTH_SAMPLES + 1
    if not 0 <= start < stop <= residual.size:
        raise ValueError("harmonic search window lies outside the full IR")
    index = start + int(np.argmax(np.abs(residual[start:stop])))
    combined_index = start + int(np.argmax(np.abs(combined[start:stop])))
    peak = float(residual[index])
    background = float(np.max(np.abs(linear[start:stop])))
    lag = index - offset
    return {
        "order": order,
        "predicted_lag_samples": predicted,
        "peak_lag_samples": lag,
        "peak_signed": peak,
        "linear_background_abs_peak": background,
        "combined_abs_peak": abs(float(combined[combined_index])),
        "combined_peak_lag_samples": combined_index - offset,
        "window_half_width_samples": WINDOW_HALF_WIDTH_SAMPLES,
        "passed": abs(lag - predicted) <= LOCATION_TOLERANCE_SAMPLES and abs(peak) > background,
    }


def evaluate_level(level_dbfs: float) -> dict:
    config = replace(CONFIG, output_level_dbfs=level_dbfs)
    output = generate_excitation(config)
    design = design_inverse(output, config, INVERSE, recording_samples=output.size)
    x = output.astype(np.float64)
    first = COEFFICIENTS["linear"] * x
    second = COEFFICIENTS["quadratic"] * x**2
    third = COEFFICIENTS["cubic"] * x**3
    # 録音だけを切り替え、同じ水準の対照と全て同じq・ラグ軸で比較する。
    linear = estimate_impulse_response(delayed(first), design).samples
    expected_size = x.size + design.coefficients.size - 1
    if linear.size != expected_size or design.offset_samples != design.fft_length // 2:
        raise ValueError("unexpected native IR grid")
    linear_norm = norm(linear)
    # 線形録音の正解は、実効カーネルκ=x*qを既知量だけ遅らせて0.6倍したもの。
    reference = np.zeros_like(linear)
    reference[DELAY_SAMPLES:] = COEFFICIENTS["linear"] * design.effective_kernel[:-DELAY_SAMPLES]
    linear_residual = norm(linear - reference) / linear_norm
    linear_peak_lag = int(np.argmax(np.abs(linear))) - design.offset_samples
    responses = {}
    for name, polynomial in (
        ("quadratic", first + second),
        ("cubic", first + third),
        ("combined", first + second + third),
    ):
        recording = delayed(polynomial)
        if np.max(np.abs(recording)) >= 1:
            raise ValueError("synthetic recording reaches digital full scale")
        responses[name] = estimate_impulse_response(recording, design).samples
    order_residuals = {name: samples - linear for name, samples in responses.items()}
    models = {"linear": {"ir_relative_l2_deviation": 0.0}}
    for name, residual in order_residuals.items():
        models[name] = {"ir_relative_l2_deviation": norm(residual) / linear_norm}
    windows = {
        name: harmonic_window(
            order,
            config,
            design.offset_samples,
            linear,
            order_residuals[name],
            responses["combined"],
        )
        for name, order in ORDERS.items()
    }

    # y→y*q は線形。合成録音から得たIR差を、符号を保った次数別のIR差と照合する。
    difference = (
        order_residuals["combined"] - order_residuals["quadratic"] - order_residuals["cubic"]
    )
    superposition = norm(difference) / linear_norm
    # sin³φ=(3sinφ−sin3φ)/4 の基本波は線形ピーク近傍にも寄与する。
    linear_index = design.offset_samples + DELAY_SAMPLES
    cubic_at_linear_lag = float(order_residuals["cubic"][linear_index])
    return {
        "level_dbfs": level_dbfs,
        "excitation_peak_fs": float(np.max(np.abs(x))),
        "actual_excitation_f32le_sha256": hashlib.sha256(
            output.astype("<f4", copy=False)
        ).hexdigest(),
        "inverse_f64le_sha256": hashlib.sha256(
            design.coefficients.astype("<f8", copy=False)
        ).hexdigest(),
        "recording_samples": x.size,
        "inverse_samples": design.coefficients.size,
        "offset_samples": design.offset_samples,
        "ir_samples": expected_size,
        "linear_ir_l2_norm": linear_norm,
        "linear_peak_lag_samples": linear_peak_lag,
        "linear_at_linear_lag": float(linear[linear_index]),
        "linear_reference_relative_l2_residual": linear_residual,
        "models": models,
        "harmonic_windows": windows,
        "cubic_at_linear_lag": cubic_at_linear_lag,
        "superposition_relative_l2_residual": superposition,
        "passed": linear_peak_lag == DELAY_SAMPLES
        and linear_residual <= RELATIVE_L2_TOLERANCE
        and superposition <= RELATIVE_L2_TOLERANCE
        and all(window["passed"] for window in windows.values()),
    }


def run() -> dict:
    levels = [evaluate_level(level) for level in LEVELS_DBFS]
    comparisons = []
    for high, low in zip(levels[:-1], levels[1:], strict=True):
        # x→s*x で λ→s²λ、q→q/s。k次項を逆処理した振幅は s^(k−1) 倍。
        # float32出力の実測peak比で比較し、丸めにより厳密な定数倍からずれる分を許容する。
        level_change_db = 20 * math.log10(low["excitation_peak_fs"] / high["excitation_peak_fs"])
        for name, order in ORDERS.items():
            expected = (order - 1) * level_change_db
            high_norm = high["models"][name]["ir_relative_l2_deviation"]
            low_norm = low["models"][name]["ir_relative_l2_deviation"]
            observed = 20 * math.log10(low_norm / high_norm)
            comparisons.append(
                {
                    "model": name,
                    "high_level_dbfs": high["level_dbfs"],
                    "low_level_dbfs": low["level_dbfs"],
                    "expected_change_db": expected,
                    "observed_change_db": observed,
                    "passed": abs(observed - expected) <= CHANGE_TOLERANCE_DB,
                }
            )
    return {
        "experiment": "P6.1 synthetic delayed memoryless polynomial driven by ordinary ESS",
        "software": {
            "python": platform.python_version(),
            "pyrir": version("pyrir"),
            "numpy": np.__version__,
            "scipy": scipy.__version__,
        },
        "reference_measurement_config": asdict(CONFIG),
        "inverse_config": asdict(INVERSE),
        "delay_samples": DELAY_SAMPLES,
        "polynomial_coefficients": COEFFICIENTS,
        "location_tolerance_samples": LOCATION_TOLERANCE_SAMPLES,
        "relative_l2_tolerance": RELATIVE_L2_TOLERANCE,
        "change_tolerance_db": CHANGE_TOLERANCE_DB,
        "levels": levels,
        "comparisons": comparisons,
        "passed": all(level["passed"] for level in levels)
        and all(row["passed"] for row in comparisons),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="新規の結果JSON")
    path = parser.parse_args().output
    if os.path.lexists(path):
        parser.error(f"既に出力先があります: {path}")
    report = run()
    # 完成したJSONを一度だけ公開する。同時に作られた出力や既存のファイルも保持する。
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
