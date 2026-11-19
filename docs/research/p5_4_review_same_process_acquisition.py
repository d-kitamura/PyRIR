"""同一PIDの固定5回診断を原bundle・群記録・stdout/stderrから検査する。

元ファイルとWAVを変更せず、録再やIR解析は行わない。PIDとコードhashは
診断harnessの保存記録であり、OS監査ログや機器内部動作の証明とは区別する。
"""

from __future__ import annotations

import argparse
import hashlib
import json
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
from pathlib import Path, PureWindowsPath

import numpy as np
from p4_4_review_acquisition import _CODE_FILES, _trial
from p5_4_acquire_same_process import _report_problem
from p5_4_review_process_acquisition import _hashes, _json, _schedule

import pyrir.acquisition
from pyrir._loopback_context import LoopbackSetup
from pyrir.acquisition import AcquisitionConfig
from pyrir.audio_devices import AudioInventory, AudioSelection
from pyrir.cli import _parser
from pyrir.loopback import _session_structure
from pyrir.storage import Recording, StoredExcitation, load_bundle

_SOURCE_FILES = (
    "cli.py",
    "_audio_cli.py",
    "_acquisition_cli.py",
    "acquisition.py",
    "_acquisition_callback.py",
    "_acquisition_models.py",
    "audio_devices.py",
)


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise ValueError(message)


def _hash_comparison(path: Path, recorded: str) -> dict:
    payload = path.read_bytes()
    lf = payload.replace(b"\r\n", b"\n")
    exact = hashlib.sha256(payload).hexdigest()
    crlf = hashlib.sha256(lf.replace(b"\n", b"\r\n")).hexdigest()
    return {
        "recorded_sha256": recorded,
        "current_file_sha256": exact,
        "current_lf_variant_sha256": hashlib.sha256(lf).hexdigest(),
        "current_crlf_variant_sha256": crlf,
        "exact_file_hash_match": recorded == exact,
        "crlf_variant_hash_match": recorded == crlf,
    }


def _argument_checks(argv: list[str], settings: dict) -> dict:
    args = _parser().parse_args(argv)
    config = AcquisitionConfig(
        blocksize=args.blocksize,
        latency=args.latency,
        timeout_s=args.timeout,
        max_callback_records=args.max_callback_records,
        memory_budget_bytes=args.memory_budget_bytes,
    )
    selection = AudioSelection(
        host_api=args.host_api,
        input_device=args.input_device,
        output_device=args.output_device,
        input_channel=args.input_channel,
        output_channel=args.output_channel,
        sample_rate_hz=args.sample_rate,
        wasapi_mode=args.wasapi_mode,
        input_stream_channels=args.input_stream_channels,
        output_stream_channels=args.output_stream_channels,
        clock_evidence=args.clock_evidence,
    )
    return {
        "argv_acquisition_config_matches_calibration03": asdict(config) == settings["acquisition"],
        "argv_selection_matches_calibration03": asdict(selection) == settings["selection"],
        "argv_uses_expected_saved_excitation": (
            args.excitation_bundle == "school-acoustic-level-01/raw"
            and args.excitation_record == "r_000002"
        ),
        "argv_uses_inventory05_asio_and_wav": (
            args.inventory == "school-audio-devices-05.json"
            and args.enable_asio
            and not args.no_wav
        ),
    }


def review(source: Path, reference: Path, calibration_path: Path) -> dict:
    before, reference_before = _hashes(source), _hashes(reference)
    group_name = "school-loopback-same-process-01"
    root = source / group_name
    group = _json(root / "group.json")
    calibration_bytes = calibration_path.read_bytes()
    calibration = _json(calibration_path)
    _session_structure(calibration)
    _require(
        group["format"] == "pyrir-p54-same-process-diagnostic"
        and type(group["schema_version"]) is int
        and group["schema_version"] == 1
        and type(group["planned_trials"]) is int
        and group["planned_trials"] == 5
        and len(group["attempts"]) == 5
        and type(group["not_run_trials"]) is int
        and group["not_run_trials"] == 0
        and group["status"] == "completed"
        and type(group["pid"]) is int
        and group["pid"] > 0,
        "expected a completed five-trial diagnostic with one recorded PID",
    )
    setup = _json(source / "school-loopback-setup-03.json")
    LoopbackSetup.from_dict(setup)
    _require(setup == calibration["setup"], "external setup differs from calibration03")
    inventory_json = _json(source / "school-audio-devices-05.json")
    inventory = AudioInventory.from_dict(inventory_json)
    reference_bundle = load_bundle(reference)
    excitation = reference_bundle.records.get("r_000002")
    _require(isinstance(excitation, StoredExcitation), "missing reference excitation")
    package = Path(pyrir.acquisition.__file__).resolve().parent
    _require(
        set(group["software"]["source_sha256"]) == set(_SOURCE_FILES),
        "unexpected recorded source hash set",
    )
    hashes = {
        name: _hash_comparison(package / name, group["software"]["source_sha256"][name])
        for name in _SOURCE_FILES
    }
    harness_hash = _hash_comparison(
        Path(__file__).with_name("p5_4_acquire_same_process.py"),
        group["software"]["script_sha256"],
    )
    expected_paths = {
        "school-audio-devices-05.json",
        "school-loopback-setup-03.json",
        f"{group_name}/group.json",
    }
    trials, bindings, replay, logs = [], [], [], []
    previous_finish = datetime.fromisoformat(group["started_at"])
    for index, attempt in enumerate(group["attempts"], start=1):
        name = f"trial-{index:03d}"
        path = root / name
        _require(
            attempt["trial"] == name
            and type(attempt["pid"]) is int
            and attempt["pid"] == group["pid"]
            and attempt["status"] == "completed"
            and type(attempt["cli_exit_code"]) is int
            and attempt["cli_exit_code"] == 0,
            f"{name}: group attempt identity or completion mismatch",
        )
        expected_output = str(PureWindowsPath(group["working_directory"]) / group_name / name)
        _require(
            attempt["argv"]
            == ["audio", "acquire", *group["acquire_arguments"], "--output", expected_output],
            f"{name}: argv differs from group arguments or expected new destination",
        )
        stdout = _json(root / f"{name}.stdout.txt")
        stderr = (root / f"{name}.stderr.txt").read_bytes()
        _require(stdout == attempt["report"], f"{name}: stdout and group report differ")
        _require(not stderr and _report_problem(stdout) is None, f"{name}: log reports a problem")
        bundle = load_bundle(path)
        raw = bundle.records.get("r_000001")
        _require(
            isinstance(raw, Recording) and bundle.manifest["roots"] == ["r_000001"],
            f"{name}: expected one recording root",
        )
        report, copied = _trial(path)
        diagnostic = report["diagnostic_summary"]
        manifest_excitation = next(r for r in bundle.manifest["records"] if r["id"] == "r_000002")
        x = raw.excitation.samples
        checks = {
            **_argument_checks(attempt["argv"], calibration["settings"]),
            "context_is_none": raw.acquisition["context"] is None,
            "actual_excitation_bit_equal_reference": (
                x.dtype == excitation.samples.dtype
                and x.shape == excitation.samples.shape
                and x.tobytes() == excitation.samples.tobytes()
            ),
            "excitation_source_provenance_matches": (
                manifest_excitation["provenance"]["source_bundle_id"] == reference_bundle.bundle_id
                and manifest_excitation["provenance"]["source_record_id"] == "r_000002"
            ),
            "raw_measurement_config_matches_calibration03": (
                asdict(raw.excitation.measurement_config) == calibration["settings"]["measurement"]
            ),
            "raw_acquisition_config_matches_calibration03": (
                diagnostic["config"] == calibration["settings"]["acquisition"]
            ),
            "raw_selection_matches_calibration03": (
                diagnostic["selection"] == calibration["settings"]["selection"]
            ),
        }
        full_diagnostic = json.loads(raw.acquisition["flags"]["pyrir_acquisition_v1"])
        checks["fresh_inventory_matches05_except_collection_time"] = {
            k: v for k, v in full_diagnostic["inventory"].items() if k != "collected_at"
        } == {k: v for k, v in inventory_json.items() if k != "collected_at"}
        expected_stdout = {
            "status": raw.acquisition["status"],
            "outcome": diagnostic["outcome"],
            "path": expected_output,
            "bundle_id": bundle.bundle_id,
            "captured_samples": raw.samples.size,
            "submitted_samples": diagnostic["submitted_samples"],
            "playback_completed": diagnostic["playback_completed"],
            "reasons": diagnostic["reasons"],
            "quality": list(raw.quality),
            "source_warnings": [],
            "warnings": [],
        }
        # 読込時のWAV欠落警告は共有時の省略に由来し、元stdoutへ追加しない。
        checks["stdout_matches_saved_raw_and_diagnostics"] = stdout == expected_stdout
        _require(all(checks.values()), f"{name}: binding checks failed: {checks}")
        start, finish = (datetime.fromisoformat(attempt[k]) for k in ("started_at", "finished_at"))
        audio_start, audio_finish = (
            datetime.fromisoformat(diagnostic[k]) for k in ("start_requested_at", "finished_at")
        )
        _require(
            previous_finish <= start <= audio_start <= audio_finish <= finish,
            f"{name}: group/audio wall-clock ordering mismatch",
        )
        previous_finish = finish
        report["start_requested_at_jst"] = audio_start.astimezone(
            timezone(timedelta(hours=9))
        ).isoformat()
        report["fresh_inventory_collected_at"] = full_diagnostic["inventory"]["collected_at"]
        y = raw.samples.astype(np.float64)
        report["clip_candidate_count_recomputed"] = int(
            np.count_nonzero(np.abs(y) >= 10 ** (-0.1 / 20))
        )
        report["over_range_count_recomputed"] = int(np.count_nonzero(np.abs(y) > 1))
        stdout_bytes = (root / f"{name}.stdout.txt").read_bytes()
        logs.append(
            {
                "trial": name,
                "pid": attempt["pid"],
                "cli_exit_code": attempt["cli_exit_code"],
                "stdout_json_equal_group_report": True,
                "stderr_bytes": len(stderr),
                "stdout_crlf_count": stdout_bytes.count(b"\r\n"),
                "stdout_lone_lf_count": stdout_bytes.count(b"\n") - stdout_bytes.count(b"\r\n"),
                "attempt_duration_s": (finish - start).total_seconds(),
                "attempt_to_audio_start_s": (audio_start - start).total_seconds(),
                "audio_finish_to_attempt_finish_s": (finish - audio_finish).total_seconds(),
            }
        )
        bindings.append({"trial": name, **checks})
        trials.append(report)
        replay.append(copied)
        expected_paths.update(
            f"{group_name}/{name}/{member}"
            for member in ("manifest.json", "arrays/a_000001.npy", "arrays/a_000002.npy")
        )
        expected_paths.update(f"{group_name}/{name}.{kind}.txt" for kind in ("stdout", "stderr"))
    _require(
        previous_finish <= datetime.fromisoformat(group["finished_at"]), "group ends too early"
    )
    _require(set(before) == expected_paths, "expected exactly the 28-file archive")
    _require(before == _hashes(source), "source changed during review")
    _require(reference_before == _hashes(reference), "reference changed during review")
    _require(calibration_bytes == calibration_path.read_bytes(), "calibration index changed")
    return {
        "scope": "Read-only group/log/raw acquisition checks and offline callback replay; no hardware acquisition or IR/delay estimation.",
        "source_file_sha256": before,
        "source_files_unchanged": True,
        "group": {
            "status": group["status"],
            "planned_trials": 5,
            "not_run_trials": 0,
            "pid": group["pid"],
            "all_attempts_same_pid": True,
            "started_at": group["started_at"],
            "finished_at": group["finished_at"],
            "software_source_hash_comparisons": hashes,
            "harness_hash_comparison": harness_hash,
        },
        "external_setup_equal_calibration03": True,
        "supplied_inventory_fingerprint": inventory.catalog_fingerprint,
        "reference_excitation": {
            "bundle_id": reference_bundle.bundle_id,
            "record_id": "r_000002",
            "payload_sha256": hashlib.sha256(excitation.samples.tobytes()).hexdigest(),
            "source_file_sha256": reference_before,
            "source_files_unchanged": True,
        },
        "calibration_session_sha256": hashlib.sha256(calibration_bytes).hexdigest(),
        "logs": logs,
        "bindings": bindings,
        "trials": trials,
        "schedule": _schedule(trials),
        "all_five_stream_ids_distinct": len({t["diagnostic_summary"]["stream_id"] for t in trials})
        == 5,
        "current_code_offline_callback_replay": replay,
        "reviewed_current_source_sha256": {
            "src/pyrir/" + name: hashlib.sha256((package / name).read_bytes()).hexdigest()
            for name in _CODE_FILES
        },
        "review_scripts_sha256": {
            name: hashlib.sha256(Path(__file__).with_name(name).read_bytes()).hexdigest()
            for name in (
                Path(__file__).name,
                "p4_4_review_acquisition.py",
                "p5_4_review_process_acquisition.py",
                "p5_4_acquire_same_process.py",
            )
        },
        "interpretation_limits": [
            "The group records one PID and the matching known harness directly calls the existing CLI without subprocess creation. This supports the intended topology, but the archive is not an independent OS process audit.",
            "The seven selected source hashes and harness hash are compared as exact bytes, with LF/CRLF alternatives reported separately. This does not authenticate every module, imported binary, dependency or device firmware.",
            "Context is None for audio acquire. Matching external setup does not create a calibration block or independently certify unchanged physical settings.",
            "No callback gap or status flag does not exclude a correspondence change before the callback. Timestamp reports do not determine physical delay or prove audio dropout.",
            "Callback replay tests current copy/index behavior with saved blocks, not original driver delivery. No samples are shifted, normalized, excluded or replaced.",
            "WAV exports were deliberately omitted; their load warnings are not evidence of original save failure. Original successful stdout and current reduced-archive warnings are kept distinct.",
        ],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("reference_excitation_bundle", type=Path)
    parser.add_argument("calibration_session", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    source, reference = args.source.resolve(), args.reference_excitation_bundle.resolve()
    calibration, output = args.calibration_session.resolve(), args.output.resolve()
    if (
        output.exists()
        or output == calibration
        or any(output == root or root in output.parents for root in (source, reference))
    ):
        parser.error("output must be new and outside original inputs")
    report = review(source, reference, calibration)
    with output.open("x", encoding="utf-8") as stream:
        json.dump(report, stream, ensure_ascii=False, allow_nan=False, indent=2)
        stream.write("\n")
    print(json.dumps({"trials": len(report["trials"]), "output": str(output)}))


if __name__ == "__main__":
    main()
