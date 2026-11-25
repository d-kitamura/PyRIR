"""D044-3の固定5＋追加5を、実IRを通す録再fakeで検証する。

取得の開始回数・保存順・状態遷移を確認する。合成録音の再現性を実機の
stream開始位置の安定性とは扱わず、元の全試行と失敗を保持する。
"""

import json
from dataclasses import asdict, replace

import numpy as np
import pytest

import pyrir.loopback as module
from pyrir._acquisition_models import AcquisitionControl
from pyrir.calibration import LoopbackCalibration, LoopbackTrial
from pyrir.calibration_policy import BoundedCalibrationAssessment
from pyrir.cli import main
from pyrir.config import CalibrationConfig, InverseConfig
from pyrir.correction import apply_delay_correction
from pyrir.delay import estimate_peak_delay
from pyrir.inverse import ImpulseResponse, estimate_impulse_response
from pyrir.loopback import load_loopback_session
from pyrir.measurement import load_measurement_calibration
from pyrir.storage import OperationFailure, Recording, StoredExcitation, load_bundle
from pyrir.windowing import prepare_impulse_response
from tests.test_loopback import _install_capture, _recording, _run
from tests.test_loopback import apparatus as apparatus

_CANDIDATE = (1, 0, 0, 0, 0, 0, 0, 0, 0, 1)
_REJECTED = (1, 0, 0, 0, 0, 1, 1, 1, 1, 0)


def _captures(monkeypatch, positions, transform=None):
    """端の零を保つ0/1標本の既知遅延。追加取得は予定列の長さで検出する。"""
    recordings = []

    def vary(capture, number):
        lag = positions[number - 1]
        samples = capture.samples
        if lag:
            # このfixtureの末尾1標本は零なので、線形遅延の非零末尾を捨てない。
            assert samples[-lag:].tobytes() == np.zeros(lag, dtype=samples.dtype).tobytes()
            samples = np.pad(samples[:-lag], (lag, 0))
        capture = replace(capture, samples=samples)
        if transform is not None:
            capture = transform(capture, number)
        recordings.append(capture)
        return capture

    return _install_capture(monkeypatch, vary), recordings


def _document(result):
    return json.loads((result.path / "session.json").read_text(encoding="utf-8"))


def _assessment(result):
    bundle = load_bundle(result.calibration_bundle_path)
    value = bundle.records[result.assessment_record_id]
    assert type(value) is BoundedCalibrationAssessment
    assert value.calibration is bundle.records[result.calibration_record_id]
    return bundle, value


@pytest.mark.parametrize(
    ("positions", "status", "expected_count"),
    [
        ((0,) * 5, "stable_provisional", 5),
        (_CANDIDATE, "representative_candidate", 10),
        (_REJECTED, "rejected", 10),
    ],
)
def test_fixed_group_finishes_once_with_full_policy_result(
    monkeypatch, tmp_path, apparatus, positions, status, expected_count
):
    calls, captures = _captures(monkeypatch, positions)
    result = _run(tmp_path / "bounded", apparatus, bounded=True, wav=False)
    assert result.status == "completed", result.reasons
    assert len(calls) == expected_count
    bundle, assessment = _assessment(result)
    assert assessment.status == status
    assert result.assessment.status == status
    assert len(assessment.calibration.trials) == expected_count
    assert assessment.calibration.valid_count == expected_count
    assert not assessment.calibration.exclusions
    assert assessment.calibration.version == (1 if expected_count == 5 else 2)
    if status != "stable_provisional":
        assert assessment.calibration.status == "unstable"
        assert not assessment.calibration.can_reference
    index = load_loopback_session(result.path)
    assert index["schema_version"] == "1.2.0"
    assert index["settings"]["bounded"] is True
    assert index["planned_trials"] == expected_count
    assert index["attempted_trials"] == index["analyzed_trials"] == expected_count
    assert index["not_run_trials"] == 0
    assert index["settings"]["calibration"]["repetitions"] == 5
    assert index["bounded"]["assessment_record_id"] == result.assessment_record_id
    assert index["bounded"]["assessment"]["status"] == status
    assert (index["bounded"]["initial_bundle"] is None) == (expected_count == 5)
    responses = [value for value in bundle.records.values() if type(value) is ImpulseResponse]
    assert len(responses) == expected_count
    assert len({id(response.design) for response in responses}) == 1
    for attempt, captured in zip(result.attempts, captures, strict=True):
        raw = _recording(load_bundle(attempt.raw_bundle_path))
        assert raw.samples.dtype == np.float32
        assert raw.samples.tobytes() == captured.samples.tobytes()
        assert raw.excitation.samples.tobytes() == apparatus[0].samples.tobytes()
        assert raw.acquisition["context"].block_id == result.block_id
    assert (
        len({trial.context.stream_id for trial in assessment.calibration.trials}) == expected_count
    )


def test_initial_authorization_is_durable_before_sixth_acquisition(
    monkeypatch, tmp_path, apparatus
):
    observations = []

    def inspect(capture, number):
        if number == 6:
            document = json.loads(
                (tmp_path / "bounded" / "session.json").read_text(encoding="utf-8")
            )
            reference = document["bounded"]["initial_bundle"]
            assert reference["path"] == "initial"
            initial = load_bundle(tmp_path / "bounded" / "initial")
            assessment = initial.records[reference["assessment_record_id"]]
            assert initial.bundle_id == reference["bundle_id"]
            assert assessment.status == "additional_trials_required"
            assert assessment.additional_trials == 5
            assert assessment.calibration.version == 1
            assert len(assessment.calibration.trials) == 5
            assert document["planned_trials"] == 10
            observations.append(assessment.calibration.calibration_id)
        return capture

    _captures(monkeypatch, _CANDIDATE, inspect)
    result = _run(tmp_path / "bounded", apparatus, bounded=True, wav=False)
    assert result.status == "completed", result.reasons
    assert observations == [result.calibration.calibration_id]
    initial = load_bundle(result.path / "initial")
    initial_values = [
        value for value in initial.records.values() if type(value) is LoopbackCalibration
    ]
    assert len(initial_values) == 1
    assert initial_values[0].version == 1
    assert result.calibration.version == 2
    for before, after in zip(initial_values[0].trials, result.calibration.trials[:5], strict=True):
        assert before.trial_id == after.trial_id
        assert before.context == after.context
        assert before.estimate.lag_samples == after.estimate.lag_samples
        assert (
            before.estimate.source.recording.tobytes() == after.estimate.source.recording.tobytes()
        )
        assert (
            before.estimate.source.design.coefficients.tobytes()
            == after.estimate.source.design.coefficients.tobytes()
        )


@pytest.mark.parametrize("where", [5, 7, 10])
def test_configuration_mismatch_never_authorizes_another_group_or_remaining_trials(
    monkeypatch, tmp_path, apparatus, where
):
    def change(capture, number):
        return replace(capture, reported_input_latency_s=0.04) if number == where else capture

    calls, _ = _captures(monkeypatch, _CANDIDATE, change)
    result = _run(tmp_path / "bounded", apparatus, bounded=True, wav=False)
    assert len(calls) == where
    index = load_loopback_session(result.path)
    assert index["analyzed_trials"] == where
    if where == 7:
        assert result.status == "failed"
        assert result.calibration is None and result.assessment is None
        assert index["bounded"]["initial_bundle"] is not None
    else:
        assert result.status == "completed", result.reasons
        assert result.assessment.status == "rejected"
        assert result.calibration.status == "incompatible"
        assert (index["bounded"]["initial_bundle"] is not None) == (where == 10)


def test_duplicate_stream_in_additional_group_stops_with_raw_and_estimate_retained(
    monkeypatch, tmp_path, apparatus
):
    def duplicate(capture, number):
        return replace(capture, stream_id="synthetic-stream-2") if number == 7 else capture

    calls, _ = _captures(monkeypatch, _CANDIDATE, duplicate)
    result = _run(tmp_path / "bounded", apparatus, bounded=True, wav=False)
    assert len(calls) == 7
    assert result.status == "failed"
    assert result.calibration is None and result.assessment is None
    assert result.attempts[-1].trial is not None
    assert result.attempts[-1].raw_bundle_path.is_dir()
    assert load_loopback_session(result.path)["analyzed_trials"] == 7


def test_imported_excitation_provenance_survives_initial_checkpoint_and_final_bundle(
    monkeypatch, tmp_path, apparatus
):
    _captures(monkeypatch, _CANDIDATE)
    provenance = {
        "origin": "unknown",
        "processed_at": None,
        "software": None,
        "source_bundle_id": "93bba32a-0914-4f27-bba7-1a6e8e409b1c",
        "source_record_id": "r000001",
    }
    result = _run(
        tmp_path / "bounded", apparatus, bounded=True, wav=False, excitation_provenance=provenance
    )
    assert result.status == "completed", result.reasons
    for path in (
        result.path / "initial",
        result.path / "result",
        *(attempt.raw_bundle_path for attempt in result.attempts),
    ):
        bundle = load_bundle(path)
        rows = [row for row in bundle.manifest["records"] if row["kind"] == "excitation"]
        assert rows
        original = [row for row in rows if row["provenance"]["source_bundle_id"] is not None]
        assert original
        assert all(row["provenance"] == provenance for row in original)
        # qの内部float64実xから復元した補助励振は既存codecが区別して保存する。
        # 元のfloat32保存物と同じ来歴を後付けして認証しない。
        recovered = [row for row in rows if row["provenance"]["source_bundle_id"] is None]
        assert all(row["source"] == "recovered_from_design" for row in recovered)


@pytest.mark.parametrize("where", [2, 7])
@pytest.mark.parametrize("kind", ["cancelled", "partial", "clipped", "nonfinite"])
def test_invalid_capture_in_either_group_is_kept_without_retry_or_final_assessment(
    monkeypatch, tmp_path, apparatus, where, kind
):
    def damage(capture, number):
        if number != where:
            return capture
        if kind in ("cancelled", "partial"):
            return replace(
                capture,
                outcome="cancelled" if kind == "cancelled" else "failed",
                samples=capture.samples[:13],
                submitted_samples=13,
                playback_completed=False,
                reasons=("synthetic incomplete capture",),
            )
        samples = capture.samples.copy()
        samples[3] = np.float32(1.125 if kind == "clipped" else np.nan)
        if kind == "nonfinite":
            return replace(
                capture, samples=samples, outcome="failed", reasons=("synthetic nonfinite capture",)
            )
        return replace(capture, samples=samples)

    calls, captures = _captures(monkeypatch, _CANDIDATE, damage)
    result = _run(tmp_path / "bounded", apparatus, bounded=True, wav=False)
    assert len(calls) == where
    assert result.status == ("cancelled" if kind == "cancelled" else "failed")
    assert result.calibration is None
    assert result.assessment is None and result.assessment_record_id is None
    raw = _recording(load_bundle(result.attempts[-1].raw_bundle_path))
    assert raw.samples.tobytes() == captures[-1].samples.tobytes()
    assert result.attempts[-1].trial is None
    index = load_loopback_session(result.path)
    assert index["analyzed_trials"] == where - 1
    assert index["not_run_trials"] == (5 if where < 6 else 10) - where
    assert index["bounded"]["assessment"] is None
    assert (index["bounded"]["initial_bundle"] is not None) == (where > 5)
    final = load_bundle(result.path / "result")
    assert any(type(value) is OperationFailure for value in final.records.values())
    # 完成校正を作れない場合も、解析できた各回をIRだけへ縮めず保持する。
    trials = {
        value.trial_id: value for value in final.records.values() if type(value) is LoopbackTrial
    }
    assert set(trials) == {attempt.trial_id for attempt in result.attempts[:-1]}
    for attempt in result.attempts[:-1]:
        saved_trial = trials[attempt.trial_id]
        assert saved_trial.context == attempt.trial.context
        assert saved_trial.estimate.lag_samples == attempt.trial.estimate.lag_samples
        assert (
            saved_trial.estimate.source.recording.tobytes()
            == attempt.recording.samples.astype(np.float64).tobytes()
        )


@pytest.mark.parametrize("where", [2, 5, 7, 10])
@pytest.mark.parametrize("interrupt", [False, True])
def test_analysis_exception_keeps_raw_and_stops_without_manufacturing_final_calibration(
    monkeypatch, tmp_path, apparatus, where, interrupt
):
    calls, _ = _captures(monkeypatch, _CANDIDATE)
    original = module.estimate_peak_delay

    def estimate(*args, **kwargs):
        if len(calls) == where:
            if interrupt:
                raise KeyboardInterrupt("synthetic analysis interrupt")
            raise RuntimeError("synthetic analysis failure")
        return original(*args, **kwargs)

    monkeypatch.setattr(module, "estimate_peak_delay", estimate)
    result = _run(tmp_path / "bounded", apparatus, bounded=True, wav=False)
    assert len(calls) == where
    assert result.status == ("cancelled" if interrupt else "failed")
    assert result.calibration is None and result.assessment is None
    assert result.attempts[-1].raw_bundle_path.is_dir()
    assert result.attempts[-1].failure.operation == "analyze"
    index = load_loopback_session(result.path)
    assert index["analyzed_trials"] == where - 1
    final = load_bundle(result.path / "result")
    assert any(type(value) is ImpulseResponse for value in final.records.values())
    assert any(type(value) is OperationFailure for value in final.records.values())


@pytest.mark.parametrize("where", [5, 10])
def test_cancel_after_group_last_estimate_never_turns_it_into_a_completed_assessment(
    monkeypatch, tmp_path, apparatus, where
):
    calls, _ = _captures(monkeypatch, _CANDIDATE)
    control = AcquisitionControl()
    original = module.estimate_peak_delay

    def estimate(*args, **kwargs):
        value = original(*args, **kwargs)
        if len(calls) == where:
            control.cancel()
        return value

    monkeypatch.setattr(module, "estimate_peak_delay", estimate)
    result = _run(tmp_path / "bounded", apparatus, bounded=True, wav=False, control=control)
    assert len(calls) == where
    assert result.status == "cancelled"
    assert result.calibration is None and result.assessment is None
    index = load_loopback_session(result.path)
    assert index["analyzed_trials"] == where


@pytest.mark.parametrize("where", ["trial-002", "initial", "trial-007", "result"])
def test_save_failure_stops_and_preserves_every_available_raw_checkpoint(
    monkeypatch, tmp_path, apparatus, where
):
    calls, _ = _captures(monkeypatch, _CANDIDATE)
    original = module.save_bundle

    def save(path, *args, **kwargs):
        if path.name == where:
            raise OSError("synthetic storage failure")
        return original(path, *args, **kwargs)

    monkeypatch.setattr(module, "save_bundle", save)
    result = _run(tmp_path / "bounded", apparatus, bounded=True, wav=False)
    expected = {"trial-002": 2, "initial": 5, "trial-007": 7, "result": 10}[where]
    assert len(calls) == expected
    assert result.status == "failed", result.reasons
    assert result.attempts[0].raw_bundle_path.is_dir()
    index = load_loopback_session(result.path)
    assert index["status"] == "failed"
    if where == "result":
        assert index["result_bundle"] is None
        assert result.assessment_record_id is None
        assert result.calibration_record_id is None
    else:
        assert result.calibration is None and result.assessment is None
        final = load_bundle(result.path / "result")
        assert any(type(value) is OperationFailure for value in final.records.values())
        if where.startswith("trial"):
            # 原checkpointの保存が失敗しても、取得済み列は集約失敗bundleに救済する。
            raw = [
                v
                for v in final.records.values()
                if type(v) is Recording and v.samples.dtype == np.float32
            ]
            assert len(raw) == expected


@pytest.mark.parametrize("where", [2, 6, 8])
def test_progress_error_never_starts_or_skips_the_next_scheduled_trial(
    monkeypatch, tmp_path, apparatus, where
):
    calls, _ = _captures(monkeypatch, _CANDIDATE)

    def progress(event):
        if event["phase"] == "acquire" and event["trial"] == where:
            raise RuntimeError("synthetic UI callback failure")

    result = _run(tmp_path / "bounded", apparatus, bounded=True, wav=False, progress=progress)
    assert len(calls) == where - 1
    assert result.status == "failed"
    assert result.calibration is None and result.assessment is None
    assert load_loopback_session(result.path)["attempted_trials"] == where - 1


@pytest.mark.parametrize("repetitions", [1, 4, 6, 10])
def test_bounded_rejects_conflicting_counts_before_destination_or_audio(
    monkeypatch, tmp_path, apparatus, repetitions
):
    calls, _ = _captures(monkeypatch, _CANDIDATE)
    destination = tmp_path / "bounded"
    with pytest.raises(ValueError):
        _run(
            destination,
            apparatus,
            bounded=True,
            calibration_config=CalibrationConfig(repetitions=repetitions),
        )
    assert calls == []
    assert not destination.exists()


@pytest.mark.parametrize("value", [1, "true", None])
def test_bounded_mode_requires_an_explicit_boolean(monkeypatch, tmp_path, apparatus, value):
    calls, _ = _captures(monkeypatch, _CANDIDATE)
    with pytest.raises((TypeError, ValueError)):
        _run(tmp_path / "bounded", apparatus, bounded=value)
    assert calls == []


def test_mode_reserves_ten_trials_even_when_initial_five_finish_stably(
    monkeypatch, tmp_path, apparatus
):
    _captures(monkeypatch, (0,) * 5)
    bounded = _run(tmp_path / "bounded", apparatus, bounded=True, wav=False)
    _captures(monkeypatch, (0,) * 5)
    ordinary = _run(tmp_path / "ordinary", apparatus, wav=False)
    design = bounded.calibration.trials[0].estimate.source.design
    count = apparatus[0].samples.size
    per = 32 * count + 8 * (count + design.coefficients.size - 1)
    base = sum(
        a.nbytes
        for a in (
            apparatus[0].samples,
            design.excitation,
            design.coefficients,
            design.effective_kernel,
        )
    )
    assert _document(bounded)["planned_retained_array_bytes"] == 10 * per + base
    assert _document(ordinary)["planned_retained_array_bytes"] == 5 * per + base
    assert _document(ordinary)["schema_version"] == "1.2.0"
    assert _document(ordinary)["settings"]["bounded"] is False
    assert "bounded" not in ordinary.to_dict()
    assert "bounded" not in _document(ordinary)


def test_fixed_ten_trial_mode_does_not_automatically_create_a_candidate(
    monkeypatch, tmp_path, apparatus
):
    calls, _ = _captures(monkeypatch, _CANDIDATE)
    result = _run(
        tmp_path / "fixed",
        apparatus,
        wav=False,
        calibration_config=CalibrationConfig(repetitions=10),
    )
    assert len(calls) == 10
    assert result.status == "completed"
    assert result.calibration.status == "unstable"
    assert "bounded" not in _document(result)
    final = load_bundle(result.calibration_bundle_path)
    assert not any(type(value) is BoundedCalibrationAssessment for value in final.records.values())


def test_design_budget_failure_starts_no_bounded_trials(monkeypatch, tmp_path, apparatus):
    calls, _ = _captures(monkeypatch, _CANDIDATE)
    result = _run(
        tmp_path / "bounded",
        apparatus,
        bounded=True,
        wav=False,
        inverse_config=InverseConfig(memory_budget_bytes=1),
    )
    assert calls == []
    assert result.status == "failed"
    assert result.calibration is None and result.assessment is None
    assert load_loopback_session(result.path)["not_run_trials"] == 5


def test_final_candidate_is_only_usable_by_explicit_assessment_selection(
    monkeypatch, tmp_path, apparatus
):
    _captures(monkeypatch, _CANDIDATE)
    result = _run(tmp_path / "bounded", apparatus, bounded=True, wav=False)
    with pytest.raises(ValueError, match="cannot be referenced"):
        load_measurement_calibration(
            result.calibration_bundle_path,
            result.calibration_record_id,
            continue_block_id=result.block_id,
        )
    selected = load_measurement_calibration(
        result.calibration_bundle_path,
        result.assessment_record_id,
        continue_block_id=result.block_id,
    )
    assert selected.assessment.status == "representative_candidate"
    assert selected.calibration.status == "unstable"
    design = selected.calibration.trials[0].estimate.source.design
    ir = estimate_impulse_response(apparatus[0].samples * np.float32(0.5), design)
    estimate = estimate_peak_delay(ir, selected.calibration.trials[0].estimate.config)
    context = replace(selected.calibration.context, stream_id="independent-acoustic-stream")
    corrected = apply_delay_correction(
        prepare_impulse_response(ir),
        estimate,
        selected.calibration,
        context,
        assessment=selected.assessment,
    )
    assert corrected.assessment is selected.assessment
    assert corrected.samples.tobytes() == ir.samples.tobytes()
    assert (
        corrected.residual_delay_samples
        == estimate.lag_samples - selected.assessment.representative_samples
    )
    assert "observed_start_variation" in corrected.compatibility.notices


@pytest.mark.parametrize("where", [5, 10])
def test_group_assessment_exception_is_saved_without_final_calibration(
    monkeypatch, tmp_path, apparatus, where
):
    calls, _ = _captures(monkeypatch, _CANDIDATE)
    original = module.assess_bounded_loopback

    def assess(*args, **kwargs):
        if len(calls) == where:
            raise RuntimeError("synthetic group assessment failure")
        return original(*args, **kwargs)

    monkeypatch.setattr(module, "assess_bounded_loopback", assess)
    result = _run(tmp_path / "bounded", apparatus, bounded=True, wav=False)
    assert len(calls) == where
    assert result.status == "failed"
    assert result.calibration is None and result.assessment is None
    index = load_loopback_session(result.path)
    assert index["analyzed_trials"] == where
    assert index["bounded"]["assessment_record_id"] is None
    final = load_bundle(result.path / "result")
    assert any(type(value) is OperationFailure for value in final.records.values())


@pytest.mark.parametrize("where", [2, 7])
@pytest.mark.parametrize("change", ["nonzero", "zero_sign"])
def test_changed_actual_excitation_is_saved_and_stops_before_applying_old_inverse(
    monkeypatch, tmp_path, apparatus, where, change
):
    changed = []

    def modify(capture, number):
        if number != where:
            return capture
        samples = capture.excitation.samples.copy()
        if change == "nonzero":
            samples *= np.float32(0.5)
        else:
            assert samples[0] == 0
            samples.view(np.uint32)[0] ^= np.uint32(0x80000000)
        excitation = StoredExcitation(samples, capture.excitation.measurement_config)
        changed.append(excitation)
        return replace(capture, excitation=excitation)

    calls, _ = _captures(monkeypatch, _CANDIDATE, modify)
    result = _run(tmp_path / "bounded", apparatus, bounded=True, wav=False)
    assert len(calls) == where
    assert result.status == "failed"
    assert result.calibration is None and result.assessment is None
    assert result.attempts[-1].trial is None
    assert result.attempts[-1].failure.operation == "validate_acquisition"
    raw = _recording(load_bundle(result.attempts[-1].raw_bundle_path))
    assert raw.excitation.samples.tobytes() == changed[0].samples.tobytes()
    assert raw.excitation.samples.tobytes() != apparatus[0].samples.tobytes()
    assert load_loopback_session(result.path)["analyzed_trials"] == where - 1


@pytest.mark.parametrize("where", [5, 7, 10])
def test_unresolved_peak_is_retained_and_only_a_complete_group_gets_rejected_assessment(
    monkeypatch, tmp_path, apparatus, where
):
    def silence(capture, number):
        return (
            replace(capture, samples=np.zeros_like(capture.samples)) if number == where else capture
        )

    calls, _ = _captures(monkeypatch, _CANDIDATE, silence)
    result = _run(tmp_path / "bounded", apparatus, bounded=True, wav=False)
    assert len(calls) == where
    assert result.attempts[-1].trial.estimate.status == "zero_search_signal"
    index = load_loopback_session(result.path)
    assert index["analyzed_trials"] == where
    if where == 7:
        assert result.status == "failed"
        assert result.calibration is None and result.assessment is None
    else:
        assert result.status == "completed", result.reasons
        assert result.assessment.status == "rejected"
        assert result.calibration.valid_count == where - 1
        assert result.calibration.exclusions[0].trial_id == f"trial-{where:03d}"


def test_default_wav_exports_and_bounded_numeric_results_reload_together(
    monkeypatch, tmp_path, apparatus
):
    _captures(monkeypatch, _CANDIDATE)
    result = _run(tmp_path / "bounded", apparatus, bounded=True)
    assert result.status == "completed", result.reasons
    index = load_loopback_session(result.path)
    assert index["calibration_verified"]
    assert index["settings"]["wav"] is True
    assert not index["bundle_warnings"]
    for path in (result.path / "initial", result.path / "result"):
        bundle = load_bundle(path)
        assert bundle.artifacts
        assert not bundle.warnings


def test_extension_index_write_failure_stops_before_sixth_stream(monkeypatch, tmp_path, apparatus):
    calls, _ = _captures(monkeypatch, _CANDIDATE)
    atomic_index = module._atomic_index

    def fail_decision_checkpoint(path, document):
        if document["phase"] == "additional_trials":
            raise OSError("synthetic failure writing the extension decision")
        atomic_index(path, document)

    monkeypatch.setattr(module, "_atomic_index", fail_decision_checkpoint)
    result = _run(tmp_path / "bounded", apparatus, bounded=True, wav=False)
    assert calls == list(range(1, 6))
    assert result.status == "failed" and result.reasons[0].startswith("save_index:")
    restored = load_loopback_session(result.path)
    assert restored["initial_assessment_verified"]
    assert restored["not_run_trials"] == 5
    assert restored["bounded"]["assessment_record_id"] is None


def test_cli_acquires_ten_trials_and_reopens_selected_candidate(
    monkeypatch, tmp_path, apparatus, capsys
):
    excitation, inventory, selection, setup = apparatus
    calls, _ = _captures(monkeypatch, _CANDIDATE)
    for name, settings in (
        ("inventory", inventory.to_dict()),
        ("setup", setup.to_dict()),
        ("measurement", asdict(excitation.measurement_config)),
    ):
        (tmp_path / f"{name}.json").write_text(json.dumps(settings), encoding="utf-8")
    destination = tmp_path / "cli-calibration"
    arguments = [
        "audio",
        "calibrate",
        "--bounded",
        "--no-wav",
        "--inventory",
        str(tmp_path / "inventory.json"),
        "--setup-json",
        str(tmp_path / "setup.json"),
        "--measurement-config",
        str(tmp_path / "measurement.json"),
        "--host-api",
        str(selection.host_api),
        "--input-device",
        str(selection.input_device),
        "--output-device",
        str(selection.output_device),
        "--input-channel",
        "1",
        "--output-channel",
        "1",
        "--sample-rate",
        str(selection.sample_rate_hz),
        "--clock-evidence",
        selection.clock_evidence,
        "--output",
        str(destination),
    ]
    assert main(arguments) == 0
    output = capsys.readouterr()
    report = json.loads(output.out)
    assert calls == list(range(1, 11))
    assert '"phase": "additional_trials"' in output.err
    assert report["calibration"]["status"] == "unstable"
    assert report["bounded"]["assessment"]["status"] == "representative_candidate"
    assert main(["audio", "calibration-info", str(destination)]) == 0
    reopened = json.loads(capsys.readouterr().out)
    assert reopened["bounded_assessment_verified"] and reopened["initial_assessment_verified"]
    assert reopened["bounded"]["assessment_record_id"] == report["bounded"]["assessment_record_id"]
