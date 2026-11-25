"""D044の追加5回を、保存済み初回判定と全録音へ結び付けて検査する。

索引の宣言だけで追加取得や代表候補を認定しない。初回bundleの判定・親・
原録音と最終bundleの先頭5回が一致することを確認し、途中状態は保持する。
"""

from __future__ import annotations

import struct
from dataclasses import fields, is_dataclass
from typing import get_type_hints

import numpy as np

from pyrir._storage_codec import _inline_decode
from pyrir.calibration import LoopbackTrial
from pyrir.calibration_policy import (
    BOUNDED_METHOD_VERSION,
    INITIAL_TRIALS,
    MAXIMUM_TRIALS,
    BoundedCalibrationAssessment,
)
from pyrir.storage import Recording, StorageError, load_bundle


def validate_bounded_structure(document: dict) -> None:
    from pyrir.loopback import _keys, _uuid

    bounded = _keys(
        document["bounded"], {"initial_bundle", "assessment_record_id", "assessment"}, "bounded"
    )
    count = document["planned_trials"]
    if (
        count not in (INITIAL_TRIALS, MAXIMUM_TRIALS)
        or document["settings"]["calibration"]["repetitions"] != INITIAL_TRIALS
    ):
        raise StorageError("bounded policy requires an initial 5 and a maximum of 10 trials")
    initial = bounded["initial_bundle"]
    if initial is not None:
        _keys(initial, {"path", "bundle_id", "assessment_record_id"}, "initial reference")
        if initial["path"] != "initial" or not isinstance(initial["assessment_record_id"], str):
            raise StorageError("invalid initial assessment reference")
        _uuid(initial["bundle_id"], "initial.bundle_id")
    if (count == MAXIMUM_TRIALS) != (initial is not None):
        raise StorageError("additional trials require the saved initial assessment")
    if initial is not None and len(document["attempts"]) < INITIAL_TRIALS:
        raise StorageError("initial assessment requires five retained attempts")
    record_id, summary = bounded["assessment_record_id"], bounded["assessment"]
    if record_id is not None and (type(record_id) is not str or not record_id):
        raise StorageError("invalid bounded assessment record ID")
    if (summary is None) != (document["calibration"] is None):
        raise StorageError("bounded assessment and final calibration must be paired")
    if summary is not None:
        names = {item.name for item in fields(BoundedCalibrationAssessment)} - {"calibration"}
        _keys(summary, names, "bounded assessment summary")
        hints = get_type_hints(BoundedCalibrationAssessment)
        try:
            for name in names:
                _inline_decode(summary[name], hints[name], f"bounded.assessment.{name}")
        except (ValueError, TypeError) as error:
            raise StorageError(f"invalid bounded assessment summary: {error}") from error
        if summary["method_version"] != BOUNDED_METHOD_VERSION:
            raise StorageError("unsupported bounded assessment method version")
        if summary["status"] == "additional_trials_required":
            raise StorageError(
                "additional request is an initial checkpoint, not a final assessment"
            )
        if count == INITIAL_TRIALS and summary["status"] == "representative_candidate":
            raise StorageError("representative candidate requires ten trials")
    if record_id is not None and (
        summary is None
        or document["result_bundle"] is None
        or document["calibration_record_id"] is None
    ):
        raise StorageError("bounded assessment lacks its final bundle/calibration")
    if document["calibration_record_id"] is not None and record_id is None:
        raise StorageError("bounded final calibration lacks assessment reference")
    if document["status"] == "completed" and record_id is None:
        raise StorageError("completed bounded session requires a saved final assessment")
    if record_id is not None and document["status"] != "completed":
        # 保存済みIDの設定後、警告集約等でsave_resultの後処理が失敗し得る。
        # この明示的な失敗経路だけを許し、完成判定の索引を理由なしに取消へ
        # 書き換えたり、running状態のまま適用可能と表示したりしない。
        reasons = document["reasons"]
        if (
            document["status"] not in ("failed", "cancelled")
            or document["phase"] != "finished"
            or not any(reason.startswith("save_result: ") for reason in reasons)
            or any(not reason.startswith(("save_result: ", "staging_path: ")) for reason in reasons)
        ):
            raise StorageError(
                "saved final assessment requires completed status or a save_result failure"
            )


def _retained_equal(first, second, seen=None) -> bool:
    """初回正本の先頭5試行を厳密に保持する。数値許容差による置換を認めない。"""
    if type(first) is not type(second):
        return False
    if seen is None:
        seen = set()
    pair = (id(first), id(second))
    if pair in seen:
        return True
    seen.add(pair)
    if isinstance(first, np.ndarray):
        return (
            first.dtype == second.dtype
            and first.shape == second.shape
            and memoryview(first).cast("B") == memoryview(second).cast("B")
        )
    if is_dataclass(first):
        return all(
            _retained_equal(getattr(first, item.name), getattr(second, item.name), seen)
            for item in fields(first)
        )
    if isinstance(first, (list, tuple)):
        return len(first) == len(second) and all(
            _retained_equal(a, b, seen) for a, b in zip(first, second, strict=True)
        )
    if isinstance(first, dict):
        return first.keys() == second.keys() and all(
            _retained_equal(first[key], second[key], seen) for key in first
        )
    if isinstance(first, float):
        return struct.pack("<d", first) == struct.pack("<d", second)
    return first == second


def _check_trials(bundle, trials, attempts, document, raw_fingerprints) -> None:
    from dataclasses import asdict

    from pyrir.loopback import _capture_fingerprint

    if len(trials) != len(attempts):
        raise StorageError("bounded calibration does not retain every indexed trial")
    # IRのrecord→録音recordという保存関係から取得元まで辿る。rawを別rootに
    # 併記しただけで、異なる録音由来のIRを同じ試行として受け入れない。
    ids = {id(value): key for key, value in bundle.records.items()}
    descriptors = {record["id"]: record for record in bundle.manifest["records"]}
    for trial, attempt in zip(trials, attempts, strict=True):
        expected = raw_fingerprints.get(attempt["trial_id"])
        source = trial.estimate.source
        recording_id = descriptors[ids[id(source)]]["recording_id"]
        recording = bundle.records[recording_id]
        if (
            expected is None
            or not isinstance(recording, Recording)
            or recording.acquired_samples is None
            or _capture_fingerprint(recording, acquired=True) != expected
        ):
            raise StorageError("bounded trial does not match its raw checkpoint recording")
        if (
            trial.trial_id != attempt["trial_id"]
            or trial.context != recording.acquisition["context"]
            or trial.context.block_id != document["block_id"]
            or trial.context.stream_id != attempt["stream_id"]
            or trial.acquisition_status != attempt["acquisition_status"]
            or trial.estimate.status != attempt["estimate_status"]
            or trial.estimate.lag_samples != attempt["lag_samples"]
            or asdict(source.design.inverse_config) != document["settings"]["inverse"]
            or asdict(trial.estimate.config) != document["settings"]["delay"]
        ):
            raise StorageError("bounded trial differs from its indexed acquisition/analysis")


def verify_bounded_checkpoints(
    path, document, raw_fingerprints, final_bundle, path_policy
) -> list[dict]:
    from pyrir.loopback import _assessment_summary, _bundle_warnings, _capture_fingerprint

    bounded = document["bounded"]
    initial_reference = bounded["initial_bundle"]
    initial = None
    warnings = []
    if initial_reference is not None:
        bundle = load_bundle(path / "initial")
        initial = bundle.records.get(initial_reference["assessment_record_id"])
        if (
            bundle.bundle_id != initial_reference["bundle_id"]
            or initial_reference["assessment_record_id"] not in bundle.manifest["roots"]
            or not isinstance(initial, BoundedCalibrationAssessment)
        ):
            raise StorageError("saved initial assessment reference mismatch")
        if (
            initial.status != "additional_trials_required"
            or initial.calibration.path_policy_version != path_policy
            or initial.additional_trials != MAXIMUM_TRIALS - INITIAL_TRIALS
            or initial.calibration.config.repetitions != INITIAL_TRIALS
            or initial.calibration.version != 1
            or any(
                attempt["status"] != "analyzed" for attempt in document["attempts"][:INITIAL_TRIALS]
            )
        ):
            raise StorageError("initial assessment does not authorize the fixed additional five")
        _check_trials(
            bundle,
            initial.calibration.trials,
            document["attempts"][:INITIAL_TRIALS],
            document,
            raw_fingerprints,
        )
        # 初回にも全原録音rootを要求し、解析列だけを原checkpointの代用にしない。
        retained = {_capture_fingerprint(raw) for raw in bundle.roots if isinstance(raw, Recording)}
        if any(
            raw_fingerprints[attempt["trial_id"]] not in retained
            for attempt in document["attempts"][:INITIAL_TRIALS]
        ):
            raise StorageError("initial bundle does not retain its original raw checkpoints")
        warnings.extend(_bundle_warnings(bundle))
    assessment_id = bounded["assessment_record_id"]
    retained_trials = ()
    if final_bundle is not None:
        retained_trials = tuple(
            value for value in final_bundle.roots if isinstance(value, LoopbackTrial)
        )
        analyzed_attempts = tuple(
            attempt for attempt in document["attempts"] if attempt["estimate_status"] is not None
        )
        # 途中で止まっても、既に生成した推定値を「校正なし」として照合対象から
        # 外さない。未推定・原保存失敗の回に架空のtrialを要求することもしない。
        _check_trials(final_bundle, retained_trials, analyzed_attempts, document, raw_fingerprints)
    if assessment_id is not None:
        assessment = final_bundle.records.get(assessment_id)
        if (
            not isinstance(assessment, BoundedCalibrationAssessment)
            or assessment_id not in final_bundle.manifest["roots"]
            or assessment.calibration is not final_bundle.records[document["calibration_record_id"]]
            or _assessment_summary(assessment) != bounded["assessment"]
        ):
            raise StorageError("final bounded assessment reference/summary mismatch")
        calibration = assessment.calibration
        if len(retained_trials) != len(calibration.trials) or any(
            saved is not selected
            for saved, selected in zip(retained_trials, calibration.trials, strict=True)
        ):
            raise StorageError("final calibration does not reference the retained trial roots")
        if calibration.config.repetitions != document["planned_trials"]:
            raise StorageError("bounded final calibration planned count mismatch")
        if initial is None:
            if calibration.version != 1:
                raise StorageError("initial-only calibration must retain version one")
        elif (
            calibration.calibration_id != initial.calibration.calibration_id
            or calibration.version != 2
            or not _retained_equal(initial.calibration.trials, calibration.trials[:INITIAL_TRIALS])
        ):
            raise StorageError("final calibration changed the saved initial five trials")
    document["initial_assessment_verified"] = initial_reference is not None
    document["bounded_assessment_verified"] = assessment_id is not None
    return warnings
