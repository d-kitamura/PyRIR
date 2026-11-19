"""スイープ後の収録長と、未収録の音が全長IRに与える誤差を調べる。

実行例: python docs/research/p6_1_finite_record.py results.json
入力は既知の線形系と無雑音の合成波形。機器の接続や測定ファイルは不要。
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
from scipy import fft

from pyrir.config import InverseConfig, MeasurementConfig
from pyrir.excitation import generate_excitation
from pyrir.inverse import InverseDesign, design_inverse, estimate_impulse_response

CONFIG = MeasurementConfig(
    sample_rate_hz=48_000,
    start_frequency_hz=20,
    stop_frequency_hz=20_000,
    passband_start_hz=25,
    passband_stop_hz=18_000,
    sweep_duration_s=10,
    pre_silence_s=1,
    post_silence_s=4,
    fade_in_s=0.01,
    fade_out_s=0.01,
    output_level_dbfs=-30,
)
INVERSE = InverseConfig(regularization_alpha=1e-8, memory_budget_bytes=4 * 2**30)
POST_SECONDS = (0.0, 0.25, 0.75, 1.5, 4.0)
TAPS = {
    "late_reflection": ((48, 0.60), (36_000, 0.30)),
    "decaying_echoes": ((48, 0.60),)
    + tuple((6000 * k, 0.25 * 0.80 ** (k - 1)) for k in range(1, 13)),
}
RELATIVE_L2_TOLERANCE = 1e-10


def apply_taps(samples: NDArray[np.float64], taps: tuple) -> NDArray[np.float64]:
    """既知の遅延・ゲインごとに波形を直接足し、基準の全記録区間に収める。"""
    result = np.zeros_like(samples)
    for lag, gain in taps:
        result[lag:] += gain * samples[:-lag]
    return result


def norm(samples: NDArray[np.float64]) -> float:
    return math.sqrt(float(np.sum(samples**2)))


def band_differences(observed: NDArray, reference: NDArray) -> dict:
    """同じ物理ラグ原点の系列を同じFFT格子で評価し、等間隔ビンを等しく扱う。"""
    length = fft.next_fast_len(reference.size, real=True)
    spacing = CONFIG.sample_rate_hz / length
    band = slice(
        math.ceil(CONFIG.passband_start_hz / spacing),
        math.floor(CONFIG.passband_stop_hz / spacing) + 1,
    )
    reference_mag = np.abs(fft.rfft(reference, length)[band])
    observed_mag = np.abs(fft.rfft(observed, length)[band])
    both = (
        (reference_mag > 0)
        & (observed_mag > 0)
        & np.isfinite(reference_mag)
        & np.isfinite(observed_mag)
    )
    if not np.any(both):
        raise ValueError("no comparable bins")
    db = np.abs(20 * np.log10(observed_mag[both] / reference_mag[both]))
    median, p95 = np.percentile(db, [50, 95])
    return {
        "band_fft_length": length,
        "passband_bins": band.stop - band.start,
        "comparable_bins": db.size,
        "passband_abs_db_difference_median": float(median),
        "passband_abs_db_difference_p95": float(p95),
    }


def evaluate_case(
    model: str,
    design: InverseDesign,
    x_full: NDArray,
    kernel: NDArray,
    q_fft: NDArray,
    fft_length: int,
) -> dict:
    config = design.measurement_config
    counts = config.sample_counts()
    n = counts.total_samples
    taps = TAPS[model]
    last_lag = max(lag for lag, _ in taps)
    if np.any(x_full[-last_lag:]):
        raise ValueError("the long recording does not cover the known FIR")
    y_full = apply_taps(x_full, taps)
    observed = estimate_impulse_response(y_full[:n], design)

    # 数値基準 r=h*(x*q)。qはこの後無音長の実励振から設計したものを両辺で使う。
    reference = apply_taps(kernel, taps)
    reference_norm = norm(reference)
    if (
        observed.offset_samples != design.fft_length // 2
        or observed.samples.size != n + design.fft_length - 1
    ):
        raise ValueError("unexpected native IR grid")
    # 短いIRの計算が終わってから、比較用に同じ終端まで0を付ける。原点の移動はしない。
    padded = np.pad(observed.samples, (0, reference.size - observed.samples.size))
    difference = padded - reference
    relative_error = norm(difference) / reference_norm

    # m は録音できなかった後半だけを元の位置に残す。線形性により z_short - r = -(m*q)。
    missing = y_full.copy()
    missing[:n] = 0.0
    missing_relative = norm(missing) / norm(y_full)
    predicted_loss = np.fft.irfft(np.fft.rfft(missing, fft_length) * q_fft, fft_length)[
        : reference.size
    ]
    residual = norm(difference + predicted_loss) / reference_norm
    complete = counts.post_silence_samples >= last_lag
    if complete:
        support_check = missing_relative == 0.0 and relative_error <= RELATIVE_L2_TOLERANCE
    else:
        support_check = missing_relative > 0.0 and relative_error > RELATIVE_L2_TOLERANCE
    last_index = observed.offset_samples + last_lag
    return {
        "model": model,
        "post_silence_s": config.post_silence_s,
        "captured_samples": n,
        "native_ir_samples": observed.samples.size,
        "padded_ir_samples": reference.size,
        "inverse_samples": design.coefficients.size,
        "offset_samples": observed.offset_samples,
        "expected_complete": complete,
        "full_y_f64le_sha256": hashlib.sha256(y_full.astype("<f8", copy=False)).hexdigest(),
        "captured_y_f64le_sha256": hashlib.sha256(y_full[:n].astype("<f8", copy=False)).hexdigest(),
        "missing_y_relative_l2": missing_relative,
        "ir_relative_l2_error": relative_error,
        "identity_relative_l2_residual": residual,
        "last_tap_lag_samples": last_lag,
        "last_tap_reference_ir_sample": float(reference[last_index]),
        "last_tap_observed_ir_sample": float(padded[last_index]),
        **band_differences(padded, reference),
        "passed": support_check and residual <= RELATIVE_L2_TOLERANCE,
    }


def run() -> dict:
    longest_output = generate_excitation(CONFIG)
    x_full = longest_output.astype(np.float64)
    designs, cases = [], []
    for post in POST_SECONDS:
        config = replace(CONFIG, post_silence_s=post)
        output = generate_excitation(config)
        # 全条件で共通のスイープ（フェードを含む）を使い、違いが末尾の0だけであることを検査。
        if not np.array_equal(
            output.view(np.uint32), longest_output[: output.size].view(np.uint32)
        ) or np.any(longest_output[output.size :]):
            raise ValueError("excitation samples differ before the recording boundary")
        design = design_inverse(output, config, INVERSE, recording_samples=output.size)
        common_length = x_full.size + design.coefficients.size - 1
        fft_length = 1 << (common_length - 1).bit_length()
        q_fft = np.fft.rfft(design.coefficients, fft_length)
        # 製品の recorded y*q とは別に、2のべきのNumPy FFTで x*q を先に計算する。
        kernel = np.fft.irfft(np.fft.rfft(x_full, fft_length) * q_fft, fft_length)[:common_length]
        designs.append(
            {
                "post_silence_s": post,
                "excitation_f32le_sha256": hashlib.sha256(
                    output.astype("<f4", copy=False)
                ).hexdigest(),
                "inverse_f64le_sha256": hashlib.sha256(
                    design.coefficients.astype("<f8", copy=False)
                ).hexdigest(),
                "reference_fft_length": fft_length,
            }
        )
        for model in TAPS:
            cases.append(evaluate_case(model, design, x_full, kernel, q_fft, fft_length))
    if len({row["band_fft_length"] for row in cases}) != 1:
        raise ValueError("the comparison band grid differs between cases")
    return {
        "experiment": "P6.1 finite post-sweep recording in two synthetic noiseless LTI systems",
        "software": {
            "python": platform.python_version(),
            "pyrir": version("pyrir"),
            "numpy": np.__version__,
            "scipy": scipy.__version__,
        },
        "reference_measurement_config": asdict(CONFIG),
        "inverse_config": asdict(INVERSE),
        "reference_recording_samples": x_full.size,
        "relative_l2_tolerance": RELATIVE_L2_TOLERANCE,
        "models": TAPS,
        "designs": designs,
        "cases": cases,
        "passed": all(row["passed"] for row in cases),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="新規の結果JSON")
    path = parser.parse_args().output
    if os.path.lexists(path):
        parser.error(f"既に出力先があります: {path}")
    report = run()
    # 計算とJSON化を完了してから公開し、既存ファイルや同時に作られた出力を保護する。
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
