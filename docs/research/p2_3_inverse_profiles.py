"""P2.3製品APIによる一軸条件行列の実行記録をJSONへ出力する。

実行例（リポジトリへインストール済みのpyrirを使い、sys.pathを変更しない）:
    .venv/bin/python docs/research/p2_3_inverse_profiles.py > /tmp/p23-profiles.json

一度に一条件を実行し、4 GiB予算を超えた条件は設計未完了として記録する。
係数や生配列はJSONへ複製せず、設定・検査結果・尺度・資源情報を記録する。
"""

from __future__ import annotations

import gc
import json
import platform
import sys
import time
from dataclasses import asdict

import numpy as np
import scipy

from pyrir.config import InverseConfig, MeasurementConfig
from pyrir.excitation import generate_excitation
from pyrir.inverse import InverseDesignError, InverseResourceError, design_inverse

PROFILES = (
    ("default", {}),
    ("sample_rate_44100", {"sample_rate_hz": 44_100.0}),
    ("sample_rate_96000", {"sample_rate_hz": 96_000.0}),
    ("sweep_6_seconds", {"sweep_duration_s": 6.0}),
    ("sweep_30_seconds", {"sweep_duration_s": 30.0}),
    ("level_minus40_dbfs", {"output_level_dbfs": -40.0}),
    ("level_minus6_dbfs", {"output_level_dbfs": -6.0}),
)


def _lifetime_peak_rss_bytes() -> int | None:
    """Linuxでの当プロセス開始以来の最大RSS。各条件単独の最大値ではない。"""
    if sys.platform != "linux":
        return None
    import resource

    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * 1024


def run_profile(name: str, changes: dict[str, float]) -> dict:
    """製品と同じ入力境界を通し、合否・未完了理由を保存する。"""
    start = time.perf_counter()
    config = MeasurementConfig(**changes)
    inverse_config = InverseConfig()
    output = generate_excitation(config)
    row = {
        "name": name,
        "measurement_config": asdict(config),
        "sample_counts": asdict(config.sample_counts()),
        "inverse_config": asdict(inverse_config),
        "actual_output_dtype": str(output.dtype),
        "actual_output_samples": output.size,
        "actual_output_peak_fs": float(np.max(np.abs(output))),
        "planned_recording_samples": output.size,
    }
    try:
        design = design_inverse(output, config, inverse_config, recording_samples=output.size)
    except InverseResourceError as error:
        row.update(
            status="design_incomplete_resource_limit",
            reason=str(error),
            required_workspace_bytes=error.required_bytes,
            memory_budget_bytes=error.budget_bytes,
            attempts=[asdict(attempt) for attempt in error.attempts],
        )
    except InverseDesignError as error:
        row.update(
            status="design_incomplete_numerical_criteria",
            reason=str(error),
            attempts=[asdict(attempt) for attempt in error.attempts],
        )
    else:
        row.update(
            status="accepted_sampled_design",
            design_fft_length=design.fft_length,
            offset_samples=design.offset_samples,
            kernel_samples=design.effective_kernel.size,
            kernel_fft_length=design.kernel_fft_length,
            excitation_energy=design.excitation_energy,
            regularization_lambda=design.regularization_lambda,
            kernel_at_known_offset=float(design.effective_kernel[design.offset_samples]),
            kernel_peak=float(np.max(np.abs(design.effective_kernel))),
            coefficient_l1_norm=design.coefficient_l1_norm,
            coefficient_l2_norm=design.coefficient_l2_norm,
            kernel_tail_l1_norm=design.kernel_tail_l1_norm,
            kernel_tail_l2_norm=design.kernel_tail_l2_norm,
            folding_l1_bound=design.folding_l1_bound,
            folding_l2_bound=design.folding_l2_bound,
            attempts=[asdict(attempt) for attempt in design.attempts],
            all_acceptance_conditions_passed=design.attempts[-1].evaluation.passed,
            failure_reasons=design.attempts[-1].evaluation.failure_reasons,
        )
    row["elapsed_seconds"] = time.perf_counter() - start
    row["process_lifetime_peak_rss_bytes"] = _lifetime_peak_rss_bytes()
    return row


def main() -> dict:
    rows = []
    for name, changes in PROFILES:
        print(f"Running {name}", file=sys.stderr, flush=True)
        rows.append(run_profile(name, changes))
        gc.collect()
    return {
        "scope": "Product API, offline sampled inverse design; no audio hardware or IR recovery",
        "versions": {
            "python": platform.python_version(),
            "platform": platform.platform(),
            "numpy": np.__version__,
            "scipy": scipy.__version__,
        },
        "resource_measurement": (
            "Linux resource.getrusage(RUSAGE_SELF).ru_maxrss converted from KiB to bytes; "
            "cumulative process-lifetime maximum after each profile, not per-profile RSS. "
            "Elapsed time includes generation and inverse design. Other platforms report null RSS."
        ),
        "profiles": rows,
    }


if __name__ == "__main__":
    print(json.dumps(main(), ensure_ascii=False, indent=2, allow_nan=False))
