"""受領rawだけから逆設計・全長IR・主ピークを再計算し、結果manifestと照合。

resultの配列は未受領なので全体load_bundleを実行しない。raw正本を検査し、
新しい派生NPYだけを出力する。元録音の整列、補正、外れ値除外はしない。
"""

import argparse
import hashlib
import json
import platform
import subprocess
from dataclasses import asdict, fields
from pathlib import Path

import numpy as np
import scipy

from pyrir._storage_io import _array_header
from pyrir.calibration import LoopbackTrial, _analysis_signature, summarize_loopback
from pyrir.config import CalibrationConfig, DelayConfig, InverseConfig
from pyrir.delay import estimate_peak_delay
from pyrir.inverse import design_inverse, estimate_impulse_response
from pyrir.storage import Recording, load_bundle


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def all_hashes(path):
    return {str(p.relative_to(path)): sha(p) for p in sorted(path.rglob("*")) if p.is_file()}


def write_and_compare(path, values, descriptor):
    """保存製品と同じNPY 1.0ヘッダー／little-endian payloadで照合する。"""
    dtype, header = _array_header(values)
    canonical = values.astype(dtype, copy=False)
    with path.open("xb") as stream:
        stream.write(header)
        stream.write(canonical.tobytes())
    return {
        "path": str(path),
        "shape": list(values.shape),
        "dtype": dtype.str,
        "payload_sha256": hashlib.sha256(canonical.tobytes()).hexdigest(),
        "npy_sha256": sha(path),
        "saved_array_id": descriptor["id"],
        "saved_npy_sha256": descriptor["sha256"],
        "npy_hash_equal": sha(path) == descriptor["sha256"],
        "shape_equal": list(values.shape) == descriptor["shape"],
        "dtype_equal": dtype.str == descriptor["dtype"],
    }


def differences(saved, actual, path=""):
    """保存JSONと再計算結果の相違を、数値なら差も添えて返す。"""
    if isinstance(saved, dict) and isinstance(actual, dict):
        out = []
        for key in sorted(set(saved) | set(actual)):
            if key not in saved or key not in actual:
                out.append(
                    {
                        "field": path + "." + key,
                        "saved": saved.get(key),
                        "computed": actual.get(key),
                    }
                )
            else:
                out.extend(differences(saved[key], actual[key], path + "." + key))
        return out
    if isinstance(saved, (list, tuple)) and isinstance(actual, (list, tuple)):
        if len(saved) != len(actual):
            return [{"field": path, "error": "length differs"}]
        return [
            item
            for i, pair in enumerate(zip(saved, actual, strict=True))
            for item in differences(*pair, path=f"{path}[{i}]")
        ]
    if saved == actual:
        return []
    item = {"field": path, "saved": saved, "computed": actual}
    if type(saved) in (int, float) and type(actual) in (int, float):
        item["computed_minus_saved"] = actual - saved
    return [item]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    if args.output.resolve().is_relative_to(args.source.resolve()):
        raise ValueError("output must be outside originals")
    args.output.mkdir(parents=True, exist_ok=False)
    before = all_hashes(args.source)
    session = json.loads((args.source / "session.json").read_text(encoding="utf-8"))
    manifest = json.loads((args.source / "result/manifest.json").read_text(encoding="utf-8"))
    records = {record["id"]: record for record in manifest["records"]}
    arrays = {array["id"]: array for array in manifest["arrays"]}
    saved_design = next(r for r in records.values() if r["kind"] == "inverse_design")
    saved_calibration = records[session["calibration_record_id"]]
    raw_bundles = [load_bundle(args.source / f"trial-{index:03d}") for index in range(1, 6)]
    raw = [
        next(record for record in b.records.values() if isinstance(record, Recording))
        for b in raw_bundles
    ]
    assert all(record.samples is not None and record.samples.size == 720000 for record in raw)
    assert all(record.acquisition["status"] == "valid" for record in raw)
    assert all(
        record.excitation.samples.tobytes() == raw[0].excitation.samples.tobytes() for record in raw
    )
    assert all(
        record.excitation.measurement_config == raw[0].excitation.measurement_config
        for record in raw
    )
    inverse_config = InverseConfig(**session["settings"]["inverse"])
    delay_config = DelayConfig(**session["settings"]["delay"])
    print("Designing inverse from original float32 x", flush=True)
    design = design_inverse(
        raw[0].excitation.samples,
        raw[0].excitation.measurement_config,
        inverse_config,
        recording_samples=720000,
    )
    result = {
        "scope": "Raw checkpoints loaded; result manifest inspected; result arrays were not supplied. No source modification, alignment, correction or exclusions.",
        "script_sha256": sha(Path(__file__)),
        "revision": subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip(),
        "environment": {
            "python": platform.python_version(),
            "platform": platform.platform(),
            "numpy": np.__version__,
            "scipy": scipy.__version__,
        },
        "original_producer": manifest["producer"],
        "source_file_sha256": before,
        "raw_loader_warnings": [[asdict(warning) for warning in b.warnings] for b in raw_bundles],
        "all_excitation_bits_equal": True,
        "excitation_float32_payload_sha256": hashlib.sha256(
            raw[0].excitation.samples.tobytes()
        ).hexdigest(),
        "inverse_arrays": {},
        "inverse_scalar_differences": [],
        "trials": [],
    }
    for field, key in (
        ("excitation", "excitation_array_id"),
        ("coefficients", "coefficients_array_id"),
        ("effective_kernel", "effective_kernel_array_id"),
    ):
        result["inverse_arrays"][field] = write_and_compare(
            args.output / f"{field}.npy", getattr(design, field), arrays[saved_design[key]]
        )
    for field in fields(design):
        if field.name in result["inverse_arrays"]:
            continue
        value = getattr(design, field.name)
        if field.name in ("measurement_config", "inverse_config"):
            value = asdict(value)
        elif field.name == "attempts":
            value = [asdict(attempt) for attempt in value]
        result["inverse_scalar_differences"].extend(
            differences(saved_design[field.name], value, field.name)
        )
    trials = []
    for index, (recording, saved_trial_id) in enumerate(
        zip(raw, saved_calibration["trial_ids"], strict=True), 1
    ):
        saved_trial = records[saved_trial_id]
        saved_estimate = records[saved_trial["estimate_id"]]
        saved_ir = records[saved_estimate["source_id"]]
        saved_recording = records[saved_ir["recording_id"]]
        raw_descriptor = next(
            a for a in raw_bundles[index - 1].manifest["arrays"] if a["role"] == "recording"
        )
        assert (
            raw_descriptor["sha256"]
            == arrays[saved_recording["acquired_samples_array_id"]]["sha256"]
        )
        assert saved_ir["design_id"] == saved_design["id"]
        response = estimate_impulse_response(recording.samples, design)
        estimate = estimate_peak_delay(response, delay_config)
        trial = LoopbackTrial(
            trial_id=saved_trial["trial_id"],
            estimate=estimate,
            context=recording.acquisition["context"],
            acquisition_status=recording.acquisition["status"],
            rejection_reasons=tuple(recording.acquisition["reasons"]),
        )
        trials.append(trial)
        estimate_values = {
            f.name: getattr(estimate, f.name)
            for f in fields(estimate)
            if f.name not in ("source", "config", "candidates")
        }
        estimate_values["config"] = asdict(estimate.config)
        estimate_values["candidates"] = [asdict(candidate) for candidate in estimate.candidates]
        estimate_diffs = differences(
            {k: saved_estimate[k] for k in estimate_values}, estimate_values
        )
        result["trials"].append(
            {
                "trial_id": saved_trial["trial_id"],
                "raw_bundle_id": raw_bundles[index - 1].bundle_id,
                "raw_recording_matches_result_manifest_hash": True,
                "ir": write_and_compare(
                    args.output / f"trial-{index:03d}-ir.npy",
                    response.samples,
                    arrays[saved_ir["samples_array_id"]],
                ),
                "saved_lag_samples": saved_estimate["lag_samples"],
                "computed_lag_samples": estimate.lag_samples,
                "lag_difference_samples": estimate.lag_samples - saved_estimate["lag_samples"],
                "all_estimate_field_differences": estimate_diffs,
                "computed_estimate": estimate_values,
                "fft_length_matches": response.fft_length == saved_ir["fft_length"],
                "offset_samples": response.offset_samples,
            }
        )
        print(
            f"{trial.trial_id}: {estimate.lag_samples:.15g}, difference {estimate.lag_samples - saved_estimate['lag_samples']:.3g}",
            flush=True,
        )
    calibration = summarize_loopback(
        trials,
        calibration_id=saved_calibration["calibration_id"],
        version=saved_calibration["version"],
        config=CalibrationConfig(**session["settings"]["calibration"]),
    )
    statistic_keys = (
        "status",
        "median_samples",
        "delay_s",
        "minimum_samples",
        "maximum_samples",
        "range_samples",
        "mad_samples",
        "sample_std_samples",
        "included_trial_ids",
        "reasons",
        "notices",
    )
    statistics = {key: getattr(calibration, key) for key in statistic_keys}
    result["calibration"] = statistics
    result["calibration_differences"] = differences(
        {key: saved_calibration[key] for key in statistic_keys}, statistics
    )
    result["analysis_signature_differences"] = differences(
        saved_calibration["analysis_signature"], asdict(_analysis_signature(trials[0].estimate))
    )
    result["source_files_unchanged"] = before == all_hashes(args.source)
    assert result["source_files_unchanged"]
    (args.output / "summary.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8"
    )
    print(
        json.dumps(
            {
                "status": calibration.status,
                "range_samples": calibration.range_samples,
                "q_hash_equal": result["inverse_arrays"]["coefficients"]["npy_hash_equal"],
                "all_ir_hashes_equal": all(t["ir"]["npy_hash_equal"] for t in result["trials"]),
                "maximum_lag_difference": max(
                    abs(t["lag_difference_samples"]) for t in result["trials"]
                ),
            },
            ensure_ascii=False,
        )
    )


if __name__ == "__main__":
    main()
