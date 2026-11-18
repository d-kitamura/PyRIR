"""固定5回の別プロセス診断について、原録音と取得ログを読み取り検査する。

音声backendは開かず、逆FIR・遅延の再推定もしない。既存の取得レビューを
再利用し、保存実励振・校正03の要求設定・外部申告の一致を別に確認する。
申告の一致は機器状態やプロセスの独立性を自動認証するものではない。
"""

from __future__ import annotations

import argparse
import hashlib
import json
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
from p4_4_review_acquisition import _CODE_FILES, _trial

import pyrir.acquisition
from pyrir._loopback_context import LoopbackSetup
from pyrir.audio_devices import AudioInventory
from pyrir.loopback import _finite_json, _session_structure, _unique_pairs
from pyrir.storage import Recording, StoredExcitation, load_bundle


def _json(path: Path) -> dict:
    def reject(value):
        raise ValueError(f"nonfinite JSON constant: {value}")

    result = json.loads(path.read_bytes(), object_pairs_hook=_unique_pairs, parse_constant=reject)
    _finite_json(result)
    if type(result) is not dict:
        raise ValueError("JSON root must be an object")
    return result


def _hashes(source: Path) -> dict[str, str]:
    return {
        path.relative_to(source).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(source.rglob("*"))
        if path.is_file()
    }


def _schedule(trials: list[dict]) -> dict:
    starts = [datetime.fromisoformat(t["diagnostic_summary"]["start_requested_at"]) for t in trials]
    finishes = [datetime.fromisoformat(t["diagnostic_summary"]["finished_at"]) for t in trials]
    return {
        "source": "Recorded wall-clock metadata, not an audio sample clock.",
        "first_start": starts[0].isoformat(),
        "last_finish": finishes[-1].isoformat(),
        "start_to_start_s": [
            (b - a).total_seconds() for a, b in zip(starts[:-1], starts[1:], strict=True)
        ],
        "previous_finish_to_next_start_s": [
            (b - a).total_seconds() for a, b in zip(finishes[:-1], starts[1:], strict=True)
        ],
    }


def review(
    source: Path,
    reference: Path,
    calibration_path: Path,
    calibration_acquisition: Path | None = None,
) -> dict:
    before = _hashes(source)
    reference_before = _hashes(reference)
    calibration_bytes = calibration_path.read_bytes()
    calibration = _json(calibration_path)
    _session_structure(calibration)
    inventory_json = _json(source / "school-audio-devices-05.json")
    inventory = AudioInventory.from_dict(inventory_json)
    setup = _json(source / "school-loopback-setup-03.json")
    LoopbackSetup.from_dict(setup)
    if setup != calibration["setup"]:
        raise ValueError("external setup declaration differs from calibration03")
    reference_bundle = load_bundle(reference)
    excitation = reference_bundle.records.get("r_000002")
    if not isinstance(excitation, StoredExcitation):
        raise ValueError("reference r_000002 must be the saved actual excitation")
    expected_paths = {"school-audio-devices-05.json", "school-loopback-setup-03.json"}
    trials, replay, bindings = [], [], []
    for index in range(1, 6):
        name = f"school-loopback-process-{index:02d}"
        path = source / name
        expected_paths.update(
            f"{name}/{member}"
            for member in ("manifest.json", "arrays/a_000001.npy", "arrays/a_000002.npy")
        )
        bundle = load_bundle(path)
        raw = bundle.records.get("r_000001")
        if not isinstance(raw, Recording) or bundle.manifest["roots"] != ["r_000001"]:
            raise ValueError("expected one original recording root")
        diagnostic = json.loads(
            raw.acquisition["flags"]["pyrir_acquisition_v1"],
            object_pairs_hook=_unique_pairs,
        )
        x = raw.excitation.samples
        checks = {
            "context_is_none_as_expected_for_audio_acquire": raw.acquisition["context"] is None,
            "actual_excitation_bit_equal_reference": (
                x.dtype == excitation.samples.dtype
                and x.shape == excitation.samples.shape
                and x.tobytes() == excitation.samples.tobytes()
            ),
            "measurement_config_matches_calibration03": (
                asdict(raw.excitation.measurement_config) == calibration["settings"]["measurement"]
            ),
            "acquisition_config_matches_calibration03": (
                diagnostic["config"] == calibration["settings"]["acquisition"]
            ),
            "selection_matches_calibration03": (
                diagnostic["selection"] == calibration["settings"]["selection"]
            ),
            "fresh_inventory_matches_supplied05_except_collection_time": (
                {k: v for k, v in diagnostic["inventory"].items() if k != "collected_at"}
                == {k: v for k, v in inventory_json.items() if k != "collected_at"}
            ),
        }
        if not all(checks.values()):
            raise ValueError(f"{name}: mismatch in {checks}")
        report, copied = _trial(path)
        report["fresh_inventory_collected_at"] = diagnostic["inventory"]["collected_at"]
        start = datetime.fromisoformat(diagnostic["start_requested_at"])
        report["start_requested_at_jst"] = start.astimezone(
            timezone(timedelta(hours=9))
        ).isoformat()
        y = raw.samples.astype(np.float64)
        report["clip_candidate_count_recomputed"] = int(
            np.count_nonzero(np.abs(y) >= 10 ** (-0.1 / 20))
        )
        report["over_range_count_recomputed"] = int(np.count_nonzero(np.abs(y) > 1))
        bindings.append({"trial": name, **checks})
        trials.append(report)
        replay.append(copied)
    if set(before) != expected_paths:
        raise ValueError("expected the 17-file reduced diagnostic archive")
    unchanged = before == _hashes(source)
    reference_unchanged = reference_before == _hashes(reference)
    if (
        not unchanged
        or not reference_unchanged
        or calibration_bytes != calibration_path.read_bytes()
    ):
        raise ValueError("a source file changed during review")
    stream_ids = [t["diagnostic_summary"]["stream_id"] for t in trials]
    schedule = _schedule(trials)
    previous_schedule = None
    if calibration_acquisition is not None:
        previous_bytes = calibration_acquisition.read_bytes()
        previous = _json(calibration_acquisition)
        previous_schedule = {
            "reference_acquisition_review_sha256": hashlib.sha256(previous_bytes).hexdigest(),
            **_schedule(previous["trials"]),
        }
        schedule["previous_group_finish_to_current_start_s"] = (
            datetime.fromisoformat(schedule["first_start"])
            - datetime.fromisoformat(previous_schedule["last_finish"])
        ).total_seconds()
        if previous_bytes != calibration_acquisition.read_bytes():
            raise ValueError("previous acquisition review changed during read")
    package = Path(pyrir.acquisition.__file__).resolve().parent
    return {
        "scope": "Read-only original acquisition review; no new acquisition or delay estimation.",
        "source_file_sha256": before,
        "source_files_unchanged": unchanged,
        "external_setup_equal_calibration03": True,
        "supplied_inventory_fingerprint": inventory.catalog_fingerprint,
        "calibration_session_sha256": hashlib.sha256(calibration_bytes).hexdigest(),
        "reference_excitation": {
            "bundle_id": reference_bundle.bundle_id,
            "record_id": "r_000002",
            "dtype": str(excitation.samples.dtype),
            "sample_count": excitation.samples.size,
            "payload_sha256": hashlib.sha256(excitation.samples.tobytes()).hexdigest(),
            "source_file_sha256": reference_before,
            "source_files_unchanged": reference_unchanged,
        },
        "bindings": bindings,
        "trials": trials,
        "all_five_stream_ids_distinct": len(set(stream_ids)) == 5,
        "schedule": schedule,
        "calibration03_schedule_from_previous_review": previous_schedule,
        "current_code_offline_callback_replay": replay,
        "reviewed_current_source_sha256": {
            "src/pyrir/" + name: hashlib.sha256((package / name).read_bytes()).hexdigest()
            for name in _CODE_FILES
        },
        "review_script_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        "reused_review_script_sha256": hashlib.sha256(
            Path(__file__).with_name("p4_4_review_acquisition.py").read_bytes()
        ).hexdigest(),
        "interpretation_limits": [
            "The five folders are separate ordinary raw bundles, not a loopback session or an eligible calibration. Context is None; setup03 is an external declaration, not an automatically measured state.",
            "The intended protocol uses five separate Python processes, but the saved diagnostics have no process ID; new stream IDs alone do not independently prove process separation.",
            "Matching setup and request fields do not establish physical connection continuity across the calendar-date change or exclude device restarts.",
            "No callback counter gap or status flag is not proof that no sample correspondence changed before reaching the callback.",
            "API timestamp discontinuities and DAC-minus-ADC reports are not a physical round-trip delay measurement or proof of audio dropout.",
            "Offline callback replay checks copy/index behavior on saved input, not original driver delivery; original source revision and dependency lock can remain unknown.",
            "WAV files were intentionally omitted from the shared archive. Their loader warnings do not establish an original WAV save failure; the NPY originals are inspected.",
        ],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("reference_excitation_bundle", type=Path)
    parser.add_argument("calibration_session", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--calibration-acquisition-review", type=Path)
    args = parser.parse_args()
    source, reference = args.source.resolve(), args.reference_excitation_bundle.resolve()
    calibration, output = args.calibration_session.resolve(), args.output.resolve()
    if (
        output.exists()
        or output == calibration
        or any(output == root or root in output.parents for root in (source, reference))
    ):
        parser.error("output must be new and outside original inputs")
    report = review(source, reference, calibration, args.calibration_acquisition_review)
    with output.open("x", encoding="utf-8") as stream:
        json.dump(report, stream, ensure_ascii=False, allow_nan=False, indent=2)
        stream.write("\n")
    print(json.dumps({"trials": len(report["trials"]), "output": str(output)}))


if __name__ == "__main__":
    main()
