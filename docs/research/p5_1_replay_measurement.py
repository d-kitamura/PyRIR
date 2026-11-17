"""P4.3の電気ループバック原録音をP5.1へ再使用するオフライン統合確認。

取得だけを保存済みAcquisitionResultへ差し替える。数値演算は実装をそのまま
実行し、呼出し順序を観測する。新しい音響測定・Windows録再の成功ではない。
元bundleを書き換えず、新しい3 sessionと集計JSONを作る。
"""

import argparse
import hashlib
import json
import platform
import subprocess
import sys
import time
from collections import Counter
from pathlib import Path
from unittest.mock import patch

import numpy as np
import scipy
from p4_4_replay_loopback import folder_hashes, restore_capture, same_bits
from scipy.io import wavfile

import pyrir.measurement as measurement
from pyrir.inverse import ImpulseResponse
from pyrir.storage import Recording, load_bundle


def file_hash(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def waveform_hash(values):
    return hashlib.sha256(
        values.astype(values.dtype.newbyteorder("<"), copy=False).tobytes()
    ).hexdigest()


def check_levels(report, samples):
    """本データの有限値を独立な直接二乗で集計する。一般の巨大値向け算法ではない。"""
    values = samples.astype(np.float64)
    peak = float(np.max(abs(values)))
    rms = float(np.sqrt(np.mean(values * values)))
    assert report["state"] == "finite"
    assert report["sample_count"] == report["finite_count"] == len(values)
    assert report["nonfinite_count"] == 0
    assert report["peak_fs"] == peak
    # 製品はoverflowを避ける尺度付き二乗、本確認は直接二乗。和の丸めだけを許す。
    np.testing.assert_allclose(report["rms_fs"], rms, rtol=2e-15, atol=0)
    return {
        "direct_peak_fs": peak,
        "direct_rms_fs": rms,
        "rms_difference_fs": report["rms_fs"] - rms,
        "reported_peak_dbfs": report["peak_dbfs"],
        "reported_rms_dbfs": report["rms_dbfs"],
        "rms_comparison_rtol": 2e-15,
        "rms_comparison_atol": 0,
    }


def check_wavs(bundle, *, form, reference_ir):
    """全WAVをNPYに照合。IRだけ指定形式で切り出し、正本は全長のまま。"""
    arrays = {item["id"]: item for item in bundle.manifest["arrays"]}
    counts = Counter()
    ir_export = None
    for artifact in bundle.manifest["artifacts"]:
        assert artifact["status"] == "written"
        assert artifact["media_type"] == "audio/wav"
        parameters = artifact["parameters"]
        values = np.load(
            bundle.path / arrays[parameters["source_array_id"]]["path"], allow_pickle=False
        )
        start, stop = parameters["source_start_index"], parameters["source_stop_index"]
        fs, audio = wavfile.read(bundle.path / artifact["path"])
        assert fs == parameters["sample_rate_hz"] == 48000
        assert same_bits(audio, values[start:stop].astype(np.float32))
        assert not parameters["waveform_delay_correction_applied"]
        assert not parameters["coordinate_correction_applied"]
        counts[artifact["quantity"]] += 1
        if artifact["quantity"] in ("full_ir", "ir_from_lag_zero"):
            assert reference_ir is not None and ir_export is None
            expected_start = 0 if form == "full" else reference_ir.offset_samples
            assert start == expected_start and stop == reference_ir.samples.size
            assert same_bits(values, reference_ir.samples)
            assert parameters["requested_ir_wav_format"] == form
            ir_export = {
                "quantity": artifact["quantity"],
                "samples": audio.size,
                "source_start_index": start,
                "source_stop_index": stop,
                "first_lag_samples": parameters["first_lag_samples"],
                "time_origin_s": parameters["time_origin_s"],
                "waveform_delay_correction_applied": False,
                "float32_rounding_bit_match": True,
            }
        else:
            assert start == 0 and stop == values.size
    return {"counts": dict(counts), "ir": ir_export}


def run_case(path, mode, form, capture, diagnostic, original, provenance, reference_ir):
    calls = []
    setup = {"study": "offline replay of P4.3 electrical loopback; no new acoustic acquisition"}
    actual_design = measurement.design_inverse
    actual_estimate = measurement.estimate_impulse_response

    def observe_design(*args, **kwargs):
        calls.append("design_inverse_started")
        result = actual_design(*args, **kwargs)
        calls.append("design_inverse_completed")
        return result

    def replay_acquire(excitation, inventory, selection, *, config, control, enable_asio):
        assert same_bits(excitation.samples, capture.excitation.samples)
        assert inventory == capture.inventory and selection == capture.selection
        assert config == capture.config and enable_asio
        assert not control.cancel_requested and not control.stop_requested
        expected = (
            [] if mode == "level_check" else ["design_inverse_started", "design_inverse_completed"]
        )
        assert calls == expected  # 1回だけ、測定モードでは設計完了後に取得を開始する。
        calls.append("acquire_from_archive")
        return capture

    def observe_estimate(*args, **kwargs):
        assert (path / "raw" / "manifest.json").is_file()
        checkpoint = load_bundle(path / "raw")
        saved_raw = next(
            value for value in checkpoint.records.values() if isinstance(value, Recording)
        )
        assert same_bits(saved_raw.samples, original.samples)
        calls.append("estimate_after_raw_checkpoint")
        return actual_estimate(*args, **kwargs)

    start = time.perf_counter()
    # 数値関数のwrapperは呼出しを観測するだけで、値・設定・実装を差し替えない。
    with (
        patch.object(measurement, "acquire", replay_acquire),
        patch.object(measurement, "design_inverse", observe_design),
        patch.object(measurement, "estimate_impulse_response", observe_estimate),
    ):
        result = measurement.run_measurement(
            path,
            capture.excitation,
            capture.inventory,
            capture.selection,
            mode=mode,
            setup=setup,
            acquisition_config=capture.config,
            enable_asio=True,
            excitation_provenance=provenance,
            **({"ir_wav_format": form} if form == "lag_zero" else {}),
        )
    run_seconds = time.perf_counter() - start
    assert result.status == "completed", result.to_dict()
    assert not result.reasons and not result.warnings
    assert "sounddevice" not in sys.modules
    index = measurement.load_measurement_session(path)
    assert index["status"] == "completed" and index["mode"] == mode
    assert index["setup"] == setup
    assert not index.get("bundle_warnings")
    raw_bundle, final = load_bundle(path / "raw"), load_bundle(path / "result")
    assert not raw_bundle.warnings and not final.warnings
    saved_raw = next(value for value in raw_bundle.records.values() if isinstance(value, Recording))
    assert same_bits(saved_raw.samples, original.samples)
    assert same_bits(saved_raw.excitation.samples, original.excitation.samples)
    assert saved_raw.acquisition["context"] is None
    assert json.loads(saved_raw.acquisition["flags"]["pyrir_acquisition_v1"]) == diagnostic
    assert json.loads(saved_raw.acquisition["flags"]["pyrir_measurement_setup_v1"]) == setup
    for bundle in (raw_bundle, final):
        for record in bundle.manifest["records"]:
            if record["kind"] == "excitation" and record["source"] == "provided":
                assert record["provenance"] == provenance
    kinds = Counter(record["kind"] for record in final.manifest["records"])
    assert not {"peak_delay_estimate", "loopback_calibration", "delay_correction"} & kinds.keys()
    raw_wav = check_wavs(raw_bundle, form=form, reference_ir=None)
    final_wav = check_wavs(
        final, form=form, reference_ir=reference_ir if mode == "measure" else None
    )
    response = None
    if mode == "level_check":
        assert result.response is None
        assert not {"inverse_design", "impulse_response"} & kinds.keys()
        assert calls == ["acquire_from_archive"]
    else:
        response = next(
            value for value in final.records.values() if isinstance(value, ImpulseResponse)
        )
        assert same_bits(response.samples, reference_ir.samples)
        assert same_bits(response.design.coefficients, reference_ir.design.coefficients)
        assert same_bits(response.recording, original.samples.astype(np.float64))
        assert response.offset_samples == reference_ir.offset_samples
        assert same_bits(result.response.samples, reference_ir.samples)
        assert final_wav["ir"] is not None
        recordings = [value for value in final.records.values() if isinstance(value, Recording)]
        assert len(recordings) == 2
        analyzed = next(value for value in recordings if value.acquired_samples is not None)
        assert same_bits(analyzed.acquired_samples, original.samples)
        assert json.loads(analyzed.acquisition["flags"]["pyrir_acquisition_v1"]) == diagnostic
        assert calls == [
            "design_inverse_started",
            "design_inverse_completed",
            "acquire_from_archive",
            "estimate_after_raw_checkpoint",
        ]
    return {
        "mode": mode,
        "ir_wav_format": form,
        "status": result.status,
        "calls": calls,
        "raw_bits_and_original_diagnostic_values_preserved": True,
        "excitation_provenance_preserved": True,
        "no_peak_estimate_or_calibration_created": True,
        "levels": index["levels"],
        "level_independent_comparison": {
            "output": check_levels(index["levels"]["output"], original.excitation.samples),
            "input": check_levels(index["levels"]["input"], original.samples),
        },
        "full_ir": None
        if response is None
        else {
            "samples": response.samples.size,
            "offset_samples": response.offset_samples,
            "payload_sha256": waveform_hash(response.samples),
            "reference_bit_match": True,
            "inverse_coefficients_reference_bit_match": True,
        },
        "raw_wav": raw_wav,
        "result_wav": final_wav,
        "manifest_bytes": {
            name: (path / name / "manifest.json").stat().st_size for name in ("raw", "result")
        },
        "total_session_bytes": sum(p.stat().st_size for p in path.rglob("*") if p.is_file()),
        "run_seconds": run_seconds,
        "loader_warnings": index.get("bundle_warnings", []),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("capture", type=Path, help="P4.3 school-loopback-01の原bundle")
    parser.add_argument("reference", type=Path, help="同じ原録音を解析済みのderived bundle")
    parser.add_argument("destination", type=Path, help="新規の研究出力フォルダー")
    args = parser.parse_args()
    if args.destination.exists():
        raise ValueError("destination must be new")
    if any(
        args.destination.resolve().is_relative_to(path.resolve())
        for path in (args.capture, args.reference)
    ):
        raise ValueError("destination must be outside original and reference bundles")
    originals = {"capture": folder_hashes(args.capture), "reference": folder_hashes(args.reference)}
    code_files = [
        Path("src/pyrir") / name
        for name in (
            "measurement.py",
            "_measurement_session.py",
            "levels.py",
            "inverse.py",
            "storage.py",
        )
    ]
    code_hashes = {str(path): file_hash(path) for path in code_files}
    original_bundle, reference_bundle = load_bundle(args.capture), load_bundle(args.reference)
    assert not original_bundle.warnings and not reference_bundle.warnings
    original, capture, diagnostic = restore_capture(original_bundle)
    reference_ir = next(
        value for value in reference_bundle.records.values() if isinstance(value, ImpulseResponse)
    )
    assert same_bits(reference_ir.recording, original.samples.astype(np.float64))
    provenance = next(
        record["provenance"]
        for record in original_bundle.manifest["records"]
        if record["kind"] == "excitation"
    )
    args.destination.mkdir()
    results = {}
    for name, mode, form in (
        ("level-check", "level_check", "full"),
        ("measure-full", "measure", "full"),
        ("measure-lag-zero", "measure", "lag_zero"),
    ):
        results[name] = run_case(
            args.destination / name,
            mode,
            form,
            capture,
            diagnostic,
            original,
            provenance,
            reference_ir,
        )
        print(f"{name}: completed", flush=True)
    assert originals == {
        "capture": folder_hashes(args.capture),
        "reference": folder_hashes(args.reference),
    }
    summary = {
        "format": "pyrir-p5-1-offline-measurement-replay",
        "scope": "Archived P4.3 electrical loopback reused offline; no new audio stream or acoustic measurement; numerical operations executed without substitution.",
        "script_sha256": file_hash(Path(__file__)),
        "capture_reconstruction_script_sha256": file_hash(
            Path(__file__).with_name("p4_4_replay_loopback.py")
        ),
        "implementation_base_revision": subprocess.check_output(
            ["git", "rev-parse", "HEAD"], text=True
        ).strip(),
        "implementation_file_sha256": code_hashes,
        "implementation_files_unchanged_during_study": code_hashes
        == {str(path): file_hash(path) for path in code_files},
        "environment": {
            "platform": platform.platform(),
            "python": platform.python_version(),
            "numpy": np.__version__,
            "scipy": scipy.__version__,
        },
        "source_bundle_id": original_bundle.bundle_id,
        "reference_bundle_id": reference_bundle.bundle_id,
        "source_file_sha256": originals,
        "source_and_reference_files_unchanged": True,
        "sounddevice_not_imported": "sounddevice" not in sys.modules,
        "cases": results,
    }
    (args.destination / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8"
    )
    print(
        json.dumps(
            {
                "cases": list(results),
                "source_files_unchanged": True,
                "implementation_files_unchanged": summary[
                    "implementation_files_unchanged_during_study"
                ],
            }
        )
    )


if __name__ == "__main__":
    main()
