"""別プロセス取得と校正03の原録音を、共通の逆FIRで比較する調査用コード。

校正contextを付与せず、各群の記述統計だけを計算する。原データの整列・
除外・上書きはしない。Windows保存qは未受領なので、共通Linux再設計を
両群に適用した比較であり、保存校正の適用や新しい校正の作成ではない。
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

from pyrir.config import DelayConfig, InverseConfig
from pyrir.delay import estimate_peak_delay
from pyrir.inverse import design_inverse, estimate_impulse_response
from pyrir.storage import Recording, load_bundle


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def hashes(root):
    return {str(p.relative_to(root)): sha(p) for p in sorted(root.rglob("*")) if p.is_file()}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("calibration03", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    for source in (args.source, args.calibration03):
        if args.output.resolve().is_relative_to(source.resolve()):
            raise ValueError("output must be outside original data")
    args.output.mkdir(parents=True, exist_ok=False)
    before = {"process": hashes(args.source), "calibration03": hashes(args.calibration03)}
    session = json.loads((args.calibration03 / "session.json").read_text(encoding="utf-8"))
    reference_bundle = load_bundle(args.calibration03 / "trial-001")
    reference = next(r for r in reference_bundle.roots if isinstance(r, Recording))
    print("Designing one inverse from saved actual excitation", flush=True)
    design = design_inverse(
        reference.excitation.samples,
        reference.excitation.measurement_config,
        InverseConfig(**session["settings"]["inverse"]),
        recording_samples=len(reference.samples),
    )
    delay_config = DelayConfig(**session["settings"]["delay"])
    np.save(args.output / "inverse-coefficients.npy", design.coefficients, allow_pickle=False)
    report = {
        "scope": "Common Linux inverse applied to both original groups; diagnostic statistics only; no calibration creation, source alignment, exclusion or mutation.",
        "script_sha256": sha(Path(__file__)),
        "revision": subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip(),
        "environment": {
            "python": platform.python_version(),
            "platform": platform.platform(),
            "numpy": np.__version__,
            "scipy": scipy.__version__,
        },
        "source_file_sha256": before,
        "inverse": {
            "measurement": asdict(design.measurement_config),
            "config": asdict(design.inverse_config),
            "fft_length": design.fft_length,
            "offset_samples": design.offset_samples,
            "coefficients_npy_sha256": sha(args.output / "inverse-coefficients.npy"),
            "coefficients_float64_payload_sha256": hashlib.sha256(
                design.coefficients.astype("<f8").tobytes()
            ).hexdigest(),
            "excitation_float32_payload_sha256": hashlib.sha256(
                reference.excitation.samples.tobytes()
            ).hexdigest(),
        },
        "groups": {},
    }
    for group, root, pattern in (
        ("calibration03", args.calibration03, "trial-{index:03d}"),
        ("process", args.source, "school-loopback-process-{index:02d}"),
    ):
        rows = []
        for index in range(1, 6):
            folder = root / pattern.format(index=index)
            bundle = load_bundle(folder)
            raw = next(r for r in bundle.roots if isinstance(r, Recording))
            assert raw.samples is not None and len(raw.samples) == len(reference.samples)
            assert raw.acquisition["status"] == "valid"
            assert raw.excitation.measurement_config == reference.excitation.measurement_config
            assert raw.excitation.samples.tobytes() == reference.excitation.samples.tobytes()
            response = estimate_impulse_response(raw.samples, design)
            estimate = estimate_peak_delay(response, delay_config)
            assert estimate.status == "success", (group, index, estimate.status)
            ir_path = args.output / f"{group}-{index:02d}-ir.npy"
            np.save(ir_path, response.samples, allow_pickle=False)
            values = {
                f.name: getattr(estimate, f.name)
                for f in fields(estimate)
                if f.name not in ("source", "config", "candidates")
            }
            values["config"] = asdict(estimate.config)
            values["candidates"] = [asdict(c) for c in estimate.candidates]
            saved = (
                session["attempts"][index - 1]["lag_samples"] if group == "calibration03" else None
            )
            rows.append(
                {
                    "trial": folder.name,
                    "bundle_id": bundle.bundle_id,
                    "producer": bundle.manifest["producer"],
                    "estimate": values,
                    "ir_npy_sha256": sha(ir_path),
                    "ir_samples": len(response.samples),
                    "saved_lag_samples": saved,
                    "difference_from_saved_samples": None
                    if saved is None
                    else estimate.lag_samples - saved,
                    "bundle_warnings": [asdict(w) for w in bundle.warnings],
                }
            )
            print(f"{group} {index}: {estimate.lag_samples:.15f} samples", flush=True)
        lags = [r["estimate"]["lag_samples"] for r in rows]
        median = statistics.median(lags)
        report["groups"][group] = {
            "trials": rows,
            "median_samples": median,
            "range_samples": max(lags) - min(lags),
            "mad_samples": statistics.median(abs(x - median) for x in lags),
            "sample_std_samples": statistics.stdev(lags),
            "difference_from_first_samples": [x - lags[0] for x in lags],
        }
    report["process_median_minus_calibration03_median_samples"] = (
        report["groups"]["process"]["median_samples"]
        - report["groups"]["calibration03"]["median_samples"]
    )
    after = {"process": hashes(args.source), "calibration03": hashes(args.calibration03)}
    report["source_files_unchanged"] = before == after
    assert report["source_files_unchanged"]
    (args.output / "summary.json").write_text(
        json.dumps(report, indent=2, ensure_ascii=False, allow_nan=False) + "\n", encoding="utf-8"
    )


if __name__ == "__main__":
    main()
