"""P4.3の保存済み5回をP4.4の取得境界へ渡す、実機を使わない統合確認。

acquireだけを保存済みAcquisitionResultへ差し替える。逆設計・全長IR・
遅延推定・保存・読込みは製品APIを使う。手動設定は全項目を明示的な
合成ラベルとし、この結果を実接続の校正や新たな実機成功に使用しない。
"""

import argparse
import hashlib
import json
import platform
import resource
import subprocess
import time
from collections import Counter
from dataclasses import fields
from pathlib import Path
from unittest.mock import patch

import numpy as np
import scipy
from scipy.io import wavfile

from pyrir._acquisition_models import AcquisitionResult, CallbackRecord
from pyrir._audio_models import AudioTransport
from pyrir.acquisition import AcquisitionConfig
from pyrir.audio_devices import AudioInventory, AudioSelection
from pyrir.loopback import LoopbackSetup, load_loopback_session, run_loopback
from pyrir.storage import Recording, load_bundle


def file_hash(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def folder_hashes(path):
    return {str(p.relative_to(path)): file_hash(p) for p in sorted(path.rglob("*")) if p.is_file()}


def same_bits(left, right):
    return (
        left.dtype == right.dtype
        and left.shape == right.shape
        and left.tobytes() == right.tobytes()
    )


def restore_capture(bundle):
    """この試験の正常な原取得だけを復元する。未知の取得情報を補完しない。"""
    recordings = [value for value in bundle.records.values() if isinstance(value, Recording)]
    if len(recordings) != 1:
        raise ValueError("expected one original recording per input bundle")
    raw = recordings[0]
    diagnostic = json.loads(raw.acquisition["flags"]["pyrir_acquisition_v1"])
    if diagnostic["errors"] or diagnostic["status"] != "valid":
        raise ValueError("this replay study requires the five original valid captures")
    values = {
        item.name: diagnostic[item.name]
        for item in fields(AcquisitionResult)
        if item.name in diagnostic
    }
    values.update(
        excitation=raw.excitation,
        inventory=AudioInventory.from_dict(diagnostic["inventory"]),
        selection=AudioSelection(**diagnostic["selection"]),
        config=AcquisitionConfig(**diagnostic["config"]),
        transport=AudioTransport(**diagnostic["transport"]),
        samples=raw.samples,
        callbacks=tuple(
            CallbackRecord(
                **dict(item, flags=tuple(item["flags"]), timing_issues=tuple(item["timing_issues"]))
            )
            for item in diagnostic["callbacks"]
        ),
        errors=(),
        reasons=tuple(diagnostic["reasons"]),
    )
    result = AcquisitionResult(**values)
    if result.to_dict() != diagnostic:
        raise ValueError("restored acquisition diagnostic differs from its original")
    return raw, result, diagnostic


def check_wav(bundle):
    """WAVは対応する全長正本のfloat32丸め。IRの時間移動は要求しない。"""
    arrays = {item["id"]: item for item in bundle.manifest["arrays"]}
    written = 0
    for artifact in bundle.manifest["artifacts"]:
        if artifact["media_type"] != "audio/wav":
            continue
        if artifact["status"] != "written":
            raise ValueError("default WAV export was not written")
        parameters = artifact["parameters"]
        source = np.load(
            bundle.path / arrays[parameters["source_array_id"]]["path"], allow_pickle=False
        )
        fs, audio = wavfile.read(bundle.path / artifact["path"])
        assert fs == parameters["sample_rate_hz"] == 48000
        assert parameters["source_start_index"] == 0
        assert parameters["source_stop_index"] == len(source)
        assert not parameters["waveform_delay_correction_applied"]
        assert same_bits(audio, source.astype(np.float32))
        written += 1
    return written


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path)
    parser.add_argument("captures", type=Path, nargs=5)
    parser.add_argument(
        "--reference",
        type=Path,
        default=Path(__file__).with_name("p4-3-school-loopback-repeats-summary.json"),
    )
    args = parser.parse_args()
    if args.destination.exists():
        raise ValueError("destination must be new")
    if any(args.destination.resolve().is_relative_to(p.resolve()) for p in args.captures):
        raise ValueError("destination must be outside original capture folders")
    source_files = [
        Path("src/pyrir") / name
        for name in (
            "loopback.py",
            "_loopback_context.py",
            "inverse.py",
            "delay.py",
            "calibration.py",
            "storage.py",
        )
    ]
    code_hashes = {str(path): file_hash(path) for path in source_files}
    original_hashes = [folder_hashes(path) for path in args.captures]
    bundles = [load_bundle(path) for path in args.captures]
    restored = [restore_capture(bundle) for bundle in bundles]
    assert all(not b.warnings for b in bundles)
    first = restored[0][1]
    assert all(same_bits(c.excitation.samples, first.excitation.samples) for _, c, _ in restored)
    excitation_metadata = [
        next(item for item in b.manifest["records"] if item["kind"] == "excitation")["provenance"]
        for b in bundles
    ]
    assert all(value == excitation_metadata[0] for value in excitation_metadata)
    setup = LoopbackSetup(
        **{
            item.name: "offline-replay-only; not a physical calibration"
            for item in fields(LoopbackSetup)
        }
    )
    cursor = 0

    def replay_acquire(excitation, inventory, selection, *, config, control, enable_asio):
        nonlocal cursor
        assert enable_asio and not control.cancel_requested and not control.stop_requested
        assert (
            inventory == first.inventory and selection == first.selection and config == first.config
        )
        assert same_bits(excitation.samples, first.excitation.samples)
        capture = restored[cursor][1]
        cursor += 1
        return capture

    start = time.perf_counter()
    with patch("pyrir.loopback.acquire", replay_acquire):
        result = run_loopback(
            args.destination,
            first.excitation,
            first.inventory,
            first.selection,
            setup=setup,
            acquisition_config=first.config,
            enable_asio=True,
            excitation_provenance=excitation_metadata[0],
        )
    run_seconds = time.perf_counter() - start
    if result.status != "completed" or result.calibration is None or not result.calibration.stable:
        raise RuntimeError(json.dumps(result.to_dict(), ensure_ascii=False))
    assert cursor == 5 and not result.reasons and not result.warnings
    session = load_loopback_session(args.destination)
    assert not session["bundle_warnings"]
    assert (
        session["attempted_trials"] == session["analyzed_trials"] == session["included_trials"] == 5
    )
    assert session["not_run_trials"] == 0
    final = load_bundle(args.destination / "result")
    calibration = final.records[result.calibration_record_id]
    assert calibration.status == "stable_provisional" and calibration.valid_count == 5
    assert all(not trial.context.restart_verified for trial in calibration.trials)
    reference = json.loads(args.reference.read_text(encoding="utf-8"))
    delays = [trial.estimate.lag_samples for trial in calibration.trials]
    expected_delays = [trial["delay_samples"] for trial in reference["trials"]]
    # 以前の同一環境解析と比較する。新たな物理的精度の評価ではない。
    assert delays == expected_delays
    for key in ("median_samples", "range_samples", "mad_samples", "sample_std_samples"):
        assert getattr(calibration, key) == reference["statistics"][key]
    manifest_sizes = {}
    wav_count = check_wav(final)
    wav_counts = {"result": dict(Counter(item["quantity"] for item in final.manifest["artifacts"]))}
    for index, (original, capture, diagnostic) in enumerate(restored, 1):
        checkpoint = load_bundle(args.destination / f"trial-{index:03d}")
        assert not checkpoint.warnings
        saved = next(value for value in checkpoint.records.values() if isinstance(value, Recording))
        assert same_bits(saved.samples, original.samples)
        assert same_bits(saved.excitation.samples, original.excitation.samples)
        assert json.loads(saved.acquisition["flags"]["pyrir_acquisition_v1"]) == diagnostic
        assert saved.acquisition["context"].stream_id == capture.stream_id
        assert (
            dict(saved.acquisition["context"].configuration)["connection_id"] == setup.connection_id
        )
        final_recordings = [
            value
            for value in final.records.values()
            if isinstance(value, Recording)
            and value.acquisition["context"].stream_id == capture.stream_id
        ]
        assert len(final_recordings) == 2
        for recording in final_recordings:
            actual = (
                recording.samples
                if recording.acquired_samples is None
                else recording.acquired_samples
            )
            assert same_bits(actual, original.samples)
            assert json.loads(recording.acquisition["flags"]["pyrir_acquisition_v1"]) == diagnostic
        wav_count += check_wav(checkpoint)
        wav_counts[f"trial-{index:03d}"] = dict(
            Counter(item["quantity"] for item in checkpoint.manifest["artifacts"])
        )
        manifest_sizes[f"trial-{index:03d}"] = (checkpoint.path / "manifest.json").stat().st_size
    for record in final.manifest["records"]:
        if record["kind"] == "excitation" and record["source"] == "provided":
            assert record["provenance"] == excitation_metadata[0]
    manifest_sizes["result"] = (final.path / "manifest.json").stat().st_size
    assert original_hashes == [folder_hashes(path) for path in args.captures]
    code_unchanged = code_hashes == {str(path): file_hash(path) for path in source_files}
    summary = {
        "format": "pyrir-p4-4-offline-replay-study",
        "scope": "Offline replay of five saved P4.3 captures; acquire is mocked; all manual setup fields are synthetic; never use this result as a physical calibration.",
        "script_sha256": file_hash(Path(__file__)),
        "implementation_base_revision": subprocess.check_output(
            ["git", "rev-parse", "HEAD"], text=True
        ).strip(),
        "implementation_file_sha256": code_hashes,
        "implementation_files_unchanged_during_study": code_unchanged,
        "environment": {
            "platform": platform.platform(),
            "python": platform.python_version(),
            "numpy": np.__version__,
            "scipy": scipy.__version__,
        },
        "source_bundle_ids": [bundle.bundle_id for bundle in bundles],
        "source_file_sha256": original_hashes,
        "source_files_unchanged": True,
        "reference_summary_sha256": file_hash(args.reference),
        "all_original_diagnostics_and_float32_samples_preserved": True,
        "excitation_provenance_preserved": True,
        "all_original_delay_values_reproduced_exactly": True,
        "run_status": result.status,
        "calibration_status": calibration.status,
        "planned_trials": 5,
        "included_trials": calibration.valid_count,
        "delay_samples": delays,
        "median_samples": calibration.median_samples,
        "delay_ms": calibration.delay_s * 1000,
        "range_samples": calibration.range_samples,
        "mad_samples": calibration.mad_samples,
        "sample_std_samples": calibration.sample_std_samples,
        "callback_counts": [len(capture.callbacks) for _, capture, _ in restored],
        "manifest_bytes": manifest_sizes,
        "wav_count": wav_count,
        "wav_count_by_bundle_and_quantity": wav_counts,
        "all_wav_equal_float32_rounding_of_full_source": True,
        "total_session_bytes": sum(
            p.stat().st_size for p in args.destination.rglob("*") if p.is_file()
        ),
        "run_seconds": run_seconds,
        "maximum_process_rss_bytes_linux": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        * 1024,
        "loader_warnings": session["bundle_warnings"],
        "restart_verified": False,
    }
    (args.destination / "replay-summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8"
    )
    print(
        json.dumps(
            {
                key: summary[key]
                for key in (
                    "run_status",
                    "calibration_status",
                    "median_samples",
                    "range_samples",
                    "wav_count",
                    "total_session_bytes",
                    "run_seconds",
                )
            },
            ensure_ascii=False,
        )
    )


if __name__ == "__main__":
    main()
