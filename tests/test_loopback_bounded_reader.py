"""D044のsession索引・初回snapshot・最終判定の束縛と旧形式互換を確認する。"""

import importlib.util
import json
import shutil
from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest

from pyrir.calibration_policy import assess_existing_loopback
from pyrir.loopback import load_loopback_session
from pyrir.storage import StorageError, load_bundle, save_derived_bundle

_SPEC = importlib.util.spec_from_file_location(
    "_bounded_reader_test_helpers", Path(__file__).with_name("test_loopback.py")
)
_HELPERS = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_HELPERS)


def _run(path, *, bounded=True, cancel_at=None, stable=False):
    apparatus = _HELPERS.apparatus.__wrapped__()

    def transform(result, index):
        if index == cancel_at:
            raise KeyboardInterrupt("synthetic cancellation")
        if not stable and index in (2, 8):
            return replace(
                result, samples=np.concatenate((np.zeros(1, np.float32), result.samples[:-1]))
            )
        return result

    with pytest.MonkeyPatch.context() as patch:
        _HELPERS._install_capture(patch, transform)
        return _HELPERS._run(path, apparatus, bounded=bounded, wav=False)


@pytest.fixture(scope="module")
def completed(tmp_path_factory):
    result = _run(tmp_path_factory.mktemp("bounded-reader") / "completed")
    assert result.status == "completed", result.reasons
    assert len(result.attempts) == 10
    return result.path


def _copy(source, tmp_path):
    path = tmp_path / "copy"
    shutil.copytree(source, path)
    return path


def _document(path):
    return json.loads((path / "session.json").read_text(encoding="utf-8"))


def _rewrite(path, document):
    (path / "session.json").write_text(json.dumps(document), encoding="utf-8")


def test_completed_ten_binds_initial_assessment_and_full_final_candidate(completed):
    document = load_loopback_session(completed)
    assert document["schema_version"] == "1.2.0"
    assert document["settings"]["bounded"] is True
    assert document["planned_trials"] == 10
    assert document["settings"]["calibration"]["repetitions"] == 5
    assert document["calibration"]["status"] == "unstable"
    assert document["bounded"]["assessment"]["status"] == "representative_candidate"
    assert document["initial_assessment_verified"]
    assert document["bounded_assessment_verified"]
    assert document["calibration_verified"]
    assert document["bundle_warnings"] == []


@pytest.mark.parametrize(
    "damage",
    [
        "legacy_version",
        "future_version",
        "invalid_protocol",
        "wrong_protocol",
        "old_schema_with_new_calibration",
        "missing_bounded",
        "unknown_bounded_field",
        "requested_ten",
        "unbounded_count",
        "missing_initial",
        "initial_path",
        "initial_bundle_id",
        "initial_record",
        "initial_record_type",
        "final_record",
        "final_record_type",
        "final_summary_missing",
        "final_method",
        "final_status",
        "final_selected_ids",
        "final_delay",
        "final_additional",
        "attempt_lag",
    ],
)
def test_tampered_bounded_index_is_rejected(completed, tmp_path, damage):
    path = _copy(completed, tmp_path)
    document = _document(path)
    bounded = document["bounded"]
    if damage == "legacy_version":
        document["schema_version"] = "1.0.0"
    elif damage == "future_version":
        document["schema_version"] = "99.0.0"
    elif damage == "invalid_protocol":
        document["settings"]["bounded"] = 1
    elif damage == "wrong_protocol":
        document["settings"]["bounded"] = False
    elif damage == "old_schema_with_new_calibration":
        document["schema_version"] = "1.1.0"
        del document["settings"]["bounded"]
    elif damage == "missing_bounded":
        del document["bounded"]
    elif damage == "unknown_bounded_field":
        bounded["automatic_success"] = True
    elif damage == "requested_ten":
        document["settings"]["calibration"]["repetitions"] = 10
    elif damage == "unbounded_count":
        document["planned_trials"] = 11
        document["not_run_trials"] = 1
    elif damage == "missing_initial":
        bounded["initial_bundle"] = None
    elif damage == "initial_path":
        bounded["initial_bundle"]["path"] = "../initial"
    elif damage == "initial_bundle_id":
        bounded["initial_bundle"]["bundle_id"] = "a8db86db-bb28-45fd-8eab-822d6f7ee53f"
    elif damage == "initial_record":
        bounded["initial_bundle"]["assessment_record_id"] = "missing"
    elif damage == "initial_record_type":
        initial = load_bundle(path / "initial")
        bounded["initial_bundle"]["assessment_record_id"] = next(
            key for key, value in initial.records.items() if value is initial.roots[0].calibration
        )
    elif damage == "final_record":
        bounded["assessment_record_id"] = "missing"
    elif damage == "final_record_type":
        bounded["assessment_record_id"] = document["calibration_record_id"]
    elif damage == "final_summary_missing":
        bounded["assessment"] = None
    elif damage == "final_method":
        bounded["assessment"]["method_version"] = "future-v2"
    elif damage == "final_status":
        bounded["assessment"]["status"] = "stable_provisional"
    elif damage == "final_selected_ids":
        bounded["assessment"]["representative_trial_ids"] = ["trial-002"]
    elif damage == "final_delay":
        bounded["assessment"]["representative_delay_s"] += 0.1
    elif damage == "final_additional":
        bounded["assessment"]["additional_trials"] = True
    elif damage == "attempt_lag":
        document["attempts"][0]["lag_samples"] += 0.01
    _rewrite(path, document)
    with pytest.raises(StorageError):
        load_loopback_session(path)


def test_other_valid_initial_calibration_cannot_authorize_final_ten(completed, tmp_path):
    path = _copy(completed, tmp_path)
    source = load_bundle(path / "initial")
    assessment = source.roots[0]
    other = assess_existing_loopback(
        replace(assessment.calibration, calibration_id="other-calibration")
    )
    saved = save_derived_bundle(path / "replacement", source, [other], wav=False)
    shutil.rmtree(path / "initial")
    saved.path.rename(path / "initial")
    document = _document(path)
    document["bounded"]["initial_bundle"].update(
        bundle_id=saved.bundle_id, assessment_record_id=saved.root_ids[-1]
    )
    _rewrite(path, document)
    with pytest.raises(StorageError, match="changed the saved initial five"):
        load_loopback_session(path)


def test_initial_estimate_cannot_be_replaced_after_additional_authorization(completed, tmp_path):
    path = _copy(completed, tmp_path)
    manifest_path = path / "initial" / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    estimate = next(
        record for record in manifest["records"] if record["kind"] == "peak_delay_estimate"
    )
    # 通常loaderはピーク探索を再実行しないため、有限な補間peak_valueだけを
    # 変更した容器は単体では読める。先頭5回の固定snapshotとしての一致は別に検査する。
    estimate["peak_value"] += 0.05
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    load_bundle(path / "initial")
    with pytest.raises(StorageError, match="changed the saved initial five"):
        load_loopback_session(path)


def test_raw_checkpoint_cannot_be_omitted_from_initial_bundle(completed, tmp_path):
    # 参照と正本自身は有効なまま、原録音rootを含まない初回グラフへ置換する。
    # trialの解析Recordingに元取得列が残っていても、独立raw checkpointを要求する。
    path = _copy(completed, tmp_path)
    manifest_path = path / "initial" / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    records = {record["id"]: record for record in manifest["records"]}
    raw_root = next(key for key in manifest["roots"] if records[key]["kind"] == "recording")
    manifest["roots"].remove(raw_root)
    # 未参照recordも残るため、bundle自身の閉包検査で既に拒否される。
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(StorageError):
        load_loopback_session(path)


def test_partial_additional_run_verifies_initial_only(tmp_path):
    result = _run(tmp_path / "partial", cancel_at=7)
    assert result.status == "cancelled"
    document = load_loopback_session(result.path)
    assert document["planned_trials"] == 10
    assert document["attempted_trials"] == 7
    assert document["calibration"] is None
    assert document["bounded"]["assessment"] is None
    assert document["initial_assessment_verified"] is True
    assert document["bounded_assessment_verified"] is False
    assert document["calibration_verified"] is False


def test_partial_result_cannot_claim_initial_as_final_candidate(tmp_path):
    result = _run(tmp_path / "partial", cancel_at=7)
    document = _document(result.path)
    document["bounded"]["assessment_record_id"] = document["bounded"]["initial_bundle"][
        "assessment_record_id"
    ]
    _rewrite(result.path, document)
    with pytest.raises(StorageError, match="lacks its final"):
        load_loopback_session(result.path)


@pytest.mark.parametrize("damage", ["additional_lag", "trial_root_missing", "trial_order"])
def test_partial_result_checks_every_generated_trial(tmp_path, damage):
    result = _run(tmp_path / "partial", cancel_at=7)
    if damage == "additional_lag":
        document = _document(result.path)
        document["attempts"][5]["lag_samples"] += 0.01
        _rewrite(result.path, document)
    else:
        manifest_path = result.path / "result" / "manifest.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        trial_ids = {
            record["id"] for record in manifest["records"] if record["kind"] == "loopback_trial"
        }
        positions = [index for index, key in enumerate(manifest["roots"]) if key in trial_ids]
        assert len(positions) == 6
        if damage == "trial_root_missing":
            manifest["roots"].pop(positions[-1])
        else:
            first, last = positions[0], positions[-1]
            manifest["roots"][first], manifest["roots"][last] = (
                manifest["roots"][last],
                manifest["roots"][first],
            )
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
        # failureの入力閉包にもtrialが残るので、正本自体はどちらの変更後も有効。
        load_bundle(result.path / "result")
    with pytest.raises(StorageError):
        load_loopback_session(result.path)


@pytest.mark.parametrize("bounded", [False, True])
def test_stable_five_keeps_requested_protocol(tmp_path, bounded):
    result = _run(tmp_path / "five", bounded=bounded, stable=True)
    document = load_loopback_session(result.path)
    assert document["status"] == "completed"
    assert document["attempted_trials"] == 5
    assert document["calibration"]["status"] == "stable_provisional"
    assert document["schema_version"] == "1.2.0"
    assert document["settings"]["bounded"] is bounded
    if bounded:
        assert document["bounded"]["initial_bundle"] is None
        assert document["bounded_assessment_verified"]
        assert not document["initial_assessment_verified"]
    else:
        assert "bounded" not in document
        assert "bounded_assessment_verified" not in document
        assert "initial_assessment_verified" not in document


def test_five_only_cannot_claim_an_initial_authorization_without_ten_plan(tmp_path):
    result = _run(tmp_path / "five", stable=True)
    document = _document(result.path)
    document["bounded"]["initial_bundle"] = {
        "path": "initial",
        "bundle_id": document["result_bundle"]["bundle_id"],
        "assessment_record_id": document["bounded"]["assessment_record_id"],
    }
    _rewrite(result.path, document)
    with pytest.raises(StorageError, match="additional trials require"):
        load_loopback_session(result.path)


@pytest.mark.parametrize("status", ["running", "failed", "cancelled"])
def test_saved_assessment_cannot_change_terminal_status_without_recorded_failure(
    completed, tmp_path, status
):
    path = _copy(completed, tmp_path)
    document = _document(path)
    document["status"] = status
    _rewrite(path, document)
    with pytest.raises(StorageError, match="requires completed status"):
        load_loopback_session(path)


def test_genuine_post_save_warning_failure_keeps_saved_assessment_and_failed_status(tmp_path):
    original = _HELPERS.module._bundle_warnings

    def warnings(bundle):
        if bundle.path.name == "result":
            raise MemoryError("synthetic post-publication warning failure")
        return original(bundle)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(_HELPERS.module, "_bundle_warnings", warnings)
        result = _run(tmp_path / "warning-failure", stable=True)
    assert result.status == "failed"
    document = load_loopback_session(result.path)
    assert document["status"] == "failed"
    assert document["bounded_assessment_verified"] is True
    assert document["calibration_verified"] is True
    assert document["reasons"][0].startswith("save_result: MemoryError:")


def test_legacy_schema_cannot_hide_bounded_provenance(completed, tmp_path):
    path = _copy(completed, tmp_path)
    document = _document(path)
    document["schema_version"] = "1.0.0"
    del document["settings"]["bounded"]
    del document["bounded"]
    document["settings"]["calibration"]["repetitions"] = 10
    _rewrite(path, document)
    with pytest.raises(StorageError, match="cannot discard bounded assessment history"):
        load_loopback_session(path)
