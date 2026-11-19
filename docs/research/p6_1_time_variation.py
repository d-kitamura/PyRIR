"""スイープ中のゲイン・経路遅延の変化が、全長IRと見かけの周波数応答に及ぼす影響を調べる。

実行例: python docs/research/p6_1_time_variation.py results.json
前後の状態を固定した対照と時変モデルに、同じ実励振と有限逆フィルタを使う。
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
from p6_1_finite_record import CONFIG, INVERSE, apply_taps, norm

from pyrir.excitation import generate_excitation
from pyrir.inverse import design_inverse, estimate_impulse_response

# 励振・逆設計は有限収録長の実験の4秒後無音条件と同じ。時間変化だけを加える。
DELAY_SAMPLES = (48, 49)
GAINS = (0.60, 0.30)
TRANSITION_S = (4.75, 5.25)
FFT_LENGTH = 2**22
PROBE_HZ = (100, 200, 4000, 12000)
FIXED_MAGNITUDE_TOLERANCE_DB = 1e-8
FIXED_PHASE_TOLERANCE_DEG = 1e-8
PROBE_MAGNITUDE_TOLERANCE_DB = 0.15
PROBE_PHASE_TOLERANCE_DEG = 2.0
RELATIVE_L2_TOLERANCE = 1e-10


def recording_weight(n: int) -> NDArray[np.float64]:
    """遅延48標本の経路でスイープの先頭が到着する録音標本を時刻0とする。"""
    start = CONFIG.sample_counts().pre_silence_samples + DELAY_SAMPLES[0]
    t = (np.arange(n) - start) / CONFIG.sample_rate_hz
    lo, hi = TRANSITION_S
    fraction = np.clip((t - lo) / (hi - lo), 0, 1)
    return (1 - np.cos(np.pi * fraction)) / 2


def spectral_grid() -> tuple[NDArray, NDArray]:
    """通過帯域内の対数間隔の表示点と、変化の前後を評価する4点をDFTビンで記録する。"""
    scale = FFT_LENGTH / CONFIG.sample_rate_hz
    lo, hi = CONFIG.passband_start_hz, CONFIG.passband_stop_hz
    grid = np.rint(np.geomspace(lo, hi, 121) * scale).astype(int)
    grid = np.clip(grid, math.ceil(lo * scale), math.floor(hi * scale))
    probes = np.rint(np.array(PROBE_HZ) * scale).astype(int)
    return np.union1d(grid, probes), probes


def check_endpoints(
    ratios: NDArray,
    bins: NDArray,
    probe_bins: NDArray,
    final_gain: float,
    final_delay: int,
    varying: bool,
) -> tuple[dict, bool]:
    """複素比を、一定ゲイン・一定遅延の解析式と照合する。時変系は前後の4点で評価。"""
    checked_bins = probe_bins if varying else bins
    # 遅延の増分は位相の負の傾きになる。基準経路の遅延は分母と共通。
    final = (
        final_gain
        / GAINS[0]
        * np.exp(-2j * np.pi * checked_bins * (final_delay - DELAY_SAMPLES[0]) / FFT_LENGTH)
    )
    observed = ratios[np.searchsorted(bins, checked_bins)]
    checks = {}
    if varying:
        # 最初の2点では変化前、最後の2点では変化後の状態が優勢になると予測する。
        before = checked_bins < probe_bins[2]
        expected = np.where(before, 1, final)
        opposite = np.where(before, final, 1)
        # 100 Hzにおける1標本の位相差は約0.75°。絶対許容値内でも前後の取り違えを検出する。
        closer = np.abs(observed - expected) < np.abs(observed - opposite)
        checks["probe_closer_to_expected_state"] = closer.tolist()
        passed = bool(closer.all())
        db_limit, phase_limit = PROBE_MAGNITUDE_TOLERANCE_DB, PROBE_PHASE_TOLERANCE_DEG
    else:
        expected = final
        passed = True
        db_limit, phase_limit = FIXED_MAGNITUDE_TOLERANCE_DB, FIXED_PHASE_TOLERANCE_DEG
    quotient = observed / expected
    mag = float(np.max(np.abs(20 * np.log10(np.abs(quotient)))))
    phase = float(np.max(np.abs(np.angle(quotient, deg=True))))
    checks["maximum_checked_magnitude_error_db"] = mag
    checks["maximum_checked_phase_error_deg"] = phase
    return checks, passed and mag <= db_limit and phase <= phase_limit


def run() -> dict:
    output = generate_excitation(CONFIG)
    x = output.astype(np.float64)
    design = design_inverse(output, CONFIG, INVERSE, recording_samples=x.size)
    ir_size = x.size + design.coefficients.size - 1
    if ir_size > FFT_LENGTH or np.any(x[-max(DELAY_SAMPLES) :]):
        raise ValueError("analysis grid or recording is too short for full convolution")

    # 固定経路の全録音を先に作る。 w は録音時刻で両経路に同じように掛ける。
    # 遅延変化は二つの経路の混合で定義し、切替区間内の分数遅延は仮定しない。
    states = {
        "baseline": (GAINS[0], DELAY_SAMPLES[0]),
        "fixed_gain": (GAINS[1], DELAY_SAMPLES[0]),
        "fixed_delay": (GAINS[0], DELAY_SAMPLES[1]),
    }
    controls = {name: apply_taps(x, ((delay, gain),)) for name, (gain, delay) in states.items()}
    baseline = controls["baseline"]
    weight = recording_weight(x.size)
    final_states = {name: name for name in states}
    final_states.update(varying_gain="fixed_gain", varying_delay="fixed_delay")
    bins, probe_bins = spectral_grid()
    q_fft = np.fft.rfft(design.coefficients, FFT_LENGTH)
    # 製品が使う畳み込み格子とは別に、基準IRを 0.60 * delay48(x*q) として構成。
    kernel = np.fft.irfft(np.fft.rfft(x, FFT_LENGTH) * q_fft, FFT_LENGTH)[:ir_size]
    baseline_reference = apply_taps(kernel, ((DELAY_SAMPLES[0], GAINS[0]),))
    fixed_irs = {
        name: estimate_impulse_response(recording, design).samples
        for name, recording in controls.items()
    }
    baseline_ir = fixed_irs["baseline"]
    if baseline_ir.size != ir_size or design.offset_samples != design.fft_length // 2:
        raise ValueError("unexpected native IR coordinates")
    baseline_norm = norm(baseline_ir)
    reference_residual = norm(baseline_ir - baseline_reference) / baseline_norm
    baseline_spectrum = np.fft.rfft(baseline_ir, FFT_LENGTH)[bins]
    if not np.all(np.abs(baseline_spectrum) > 0):
        raise ValueError("undefined comparison at a selected frequency")

    cases = {}
    for name, final_state in final_states.items():
        final_recording = controls[final_state]
        varying = name not in states
        delta = final_recording - baseline
        if varying:
            # この経路合成は時間によって変わるが、同じ入力への二経路の重み付き和である。
            recording = (1 - weight) * baseline + weight * final_recording
            ir = estimate_impulse_response(recording, design).samples
            delta = weight * delta
        else:
            ir = fixed_irs[name]

        # 畳み込みの線形性が与える符号付きの差 (z_case-z_base) = delta*q を別格子で検算。
        predicted = np.fft.irfft(np.fft.rfft(delta, FFT_LENGTH) * q_fft, FFT_LENGTH)[:ir_size]
        observed = ir - baseline_ir
        residual = norm(observed - predicted) / baseline_norm
        ratios = np.fft.rfft(ir, FFT_LENGTH)[bins] / baseline_spectrum
        checks, spectral_pass = check_endpoints(
            ratios, bins, probe_bins, *states[final_state], varying
        )
        peak_lag = int(np.argmax(np.abs(ir))) - design.offset_samples
        cases[name] = {
            "final_control": final_state,
            "relative_l2_from_baseline": norm(observed) / baseline_norm,
            "relative_l2_from_final": norm(ir - fixed_irs[final_state]) / baseline_norm,
            "reference_relative_l2_residual": residual,
            "peak_lag_samples": peak_lag,
            "magnitude_db": (20 * np.log10(np.abs(ratios))).tolist(),
            "phase_deg": np.angle(ratios, deg=True).tolist(),
            **checks,
            "passed": spectral_pass
            and residual <= RELATIVE_L2_TOLERANCE
            and (varying or peak_lag == states[final_state][1]),
        }
    return {
        "experiment": "P6.1 synthetic gain and delay-path changes during a single ordinary ESS",
        "software": {
            "python": platform.python_version(),
            "pyrir": version("pyrir"),
            "numpy": np.__version__,
            "scipy": scipy.__version__,
        },
        "measurement_config": asdict(CONFIG),
        "inverse_config": asdict(INVERSE),
        "actual_excitation_f32le_sha256": hashlib.sha256(
            output.astype("<f4", copy=False)
        ).hexdigest(),
        "inverse_f64le_sha256": hashlib.sha256(
            design.coefficients.astype("<f8", copy=False)
        ).hexdigest(),
        "delay_samples": DELAY_SAMPLES,
        "gains": GAINS,
        "transition_s": TRANSITION_S,
        "recording_samples": x.size,
        "inverse_samples": design.coefficients.size,
        "ir_samples": ir_size,
        "offset_samples": design.offset_samples,
        "fft_length": FFT_LENGTH,
        "frequency_bins": bins.tolist(),
        "probe_frequencies_hz": PROBE_HZ,
        "probe_bins": probe_bins.tolist(),
        "relative_l2_tolerance": RELATIVE_L2_TOLERANCE,
        "fixed_magnitude_tolerance_db": FIXED_MAGNITUDE_TOLERANCE_DB,
        "fixed_phase_tolerance_deg": FIXED_PHASE_TOLERANCE_DEG,
        "probe_magnitude_tolerance_db": PROBE_MAGNITUDE_TOLERANCE_DB,
        "probe_phase_tolerance_deg": PROBE_PHASE_TOLERANCE_DEG,
        "baseline_ir_l2_norm": baseline_norm,
        "baseline_reference_relative_l2_residual": reference_residual,
        "cases": cases,
        "passed": reference_residual <= RELATIVE_L2_TOLERANCE
        and all(row["passed"] for row in cases.values()),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="新規の結果JSON")
    path = parser.parse_args().output
    if os.path.lexists(path):
        parser.error(f"既に出力先があります: {path}")
    report = run()
    # 一時ディレクトリに全体を保存してから公開。同名の既存結果を保持する。
    with TemporaryDirectory(dir=path.parent) as folder:
        staged = Path(folder) / "report.json"
        staged.write_text(json.dumps(report, indent=2, allow_nan=False) + "\n", encoding="utf-8")
        if os.name == "nt":
            staged.rename(path)
        else:
            os.link(staged, path)
    print(path)
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
