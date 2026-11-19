"""同一プロセス診断の原録音を、前回とbit一致する共通逆FIRで解析する。

過去の比較JSONを変更せず、そのhashと共通qの一致を確認して比較する。
新群の校正は作らず、分数主ピークと記述統計だけを残す。原波形は不変。
"""

import argparse
import hashlib
import json
import platform
import statistics
import subprocess
from dataclasses import asdict, fields
from pathlib import Path

import numpy as np
import scipy
from p5_4_reanalyze_process_raw import hashes, sha

from pyrir.config import DelayConfig, InverseConfig
from pyrir.delay import estimate_peak_delay
from pyrir.inverse import design_inverse, estimate_impulse_response
from pyrir.storage import Recording, load_bundle


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="28-file extraction root")
    parser.add_argument("previous_report", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    if args.output.resolve().is_relative_to(args.source.resolve()):
        raise ValueError("output must be outside originals")
    args.output.mkdir(parents=True, exist_ok=False)
    before = hashes(args.source)
    previous_hash = sha(args.previous_report)
    previous = json.loads(args.previous_report.read_text(encoding="utf-8"))
    root = args.source / "school-loopback-same-process-01"
    bundles = [load_bundle(root / f"trial-{i:03d}") for i in range(1, 6)]
    recordings = [next(r for r in b.roots if isinstance(r, Recording)) for b in bundles]
    x = recordings[0].excitation
    assert asdict(x.measurement_config) == previous["inverse"]["measurement"]
    assert (
        hashlib.sha256(x.samples.tobytes()).hexdigest()
        == previous["inverse"]["excitation_float32_payload_sha256"]
    )
    print(
        "Designing inverse and checking exact coefficient equality to previous analysis", flush=True
    )
    design = design_inverse(
        x.samples,
        x.measurement_config,
        InverseConfig(**previous["inverse"]["config"]),
        recording_samples=len(recordings[0].samples),
    )
    coefficient_hash = hashlib.sha256(design.coefficients.astype("<f8").tobytes()).hexdigest()
    assert coefficient_hash == previous["inverse"]["coefficients_float64_payload_sha256"]
    previous_estimate = previous["groups"]["calibration03"]["trials"][0]["estimate"]
    config = DelayConfig(**previous_estimate["config"])
    report = {
        "scope": "Diagnostic reanalysis only; same float64 inverse coefficients as previous two-group analysis; no calibration creation, alignment, exclusion, source overwrite, or new hardware acquisition.",
        "script_sha256": sha(Path(__file__)),
        "helper_script_sha256": sha(Path(__file__).with_name("p5_4_reanalyze_process_raw.py")),
        "revision": subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip(),
        "environment": {
            "python": platform.python_version(),
            "platform": platform.platform(),
            "numpy": np.__version__,
            "scipy": scipy.__version__,
        },
        "source_file_sha256": before,
        "previous_report_sha256": previous_hash,
        "coefficients_float64_payload_sha256": coefficient_hash,
        "coefficients_bit_equal_previous": True,
        "inverse_fft_length": design.fft_length,
        "inverse_offset_samples": design.offset_samples,
        "trials": [],
    }
    for index, (bundle, raw) in enumerate(zip(bundles, recordings, strict=True), 1):
        assert raw.samples is not None and len(raw.samples) == 720000
        assert raw.acquisition["status"] == "valid"
        assert raw.excitation.measurement_config == x.measurement_config
        assert raw.excitation.samples.tobytes() == x.samples.tobytes()
        response = estimate_impulse_response(raw.samples, design)
        estimate = estimate_peak_delay(response, config)
        assert estimate.status == "success", (index, estimate.status)
        assert estimate.method_version == previous_estimate["method_version"]
        values = {
            f.name: getattr(estimate, f.name)
            for f in fields(estimate)
            if f.name not in ("source", "config", "candidates")
        }
        values["config"] = asdict(config)
        values["candidates"] = [asdict(c) for c in estimate.candidates]
        ir_path = args.output / f"trial-{index:03d}-ir.npy"
        np.save(ir_path, response.samples, allow_pickle=False)
        report["trials"].append(
            {
                "trial": f"trial-{index:03d}",
                "bundle_id": bundle.bundle_id,
                "producer": bundle.manifest["producer"],
                "estimate": values,
                "ir_npy_sha256": sha(ir_path),
                "ir_samples": len(response.samples),
                "bundle_warnings": [asdict(w) for w in bundle.warnings],
            }
        )
        print(f"trial-{index:03d}: {estimate.lag_samples:.15f} samples", flush=True)
    lags = [r["estimate"]["lag_samples"] for r in report["trials"]]
    median = statistics.median(lags)
    report["statistics"] = {
        "median_samples": median,
        "range_samples": max(lags) - min(lags),
        "mad_samples": statistics.median(abs(x - median) for x in lags),
        "sample_std_samples": statistics.stdev(lags),
        "difference_from_first_samples": [x - lags[0] for x in lags],
        "difference_from_previous_process_median_samples": median
        - previous["groups"]["process"]["median_samples"],
    }
    report["source_files_unchanged"] = before == hashes(args.source)
    assert report["source_files_unchanged"] and sha(args.previous_report) == previous_hash
    (args.output / "summary.json").write_text(
        json.dumps(report, indent=2, ensure_ascii=False, allow_nan=False) + "\n", encoding="utf-8"
    )


if __name__ == "__main__":
    main()
