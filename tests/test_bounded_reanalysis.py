"""D044判定全体の再解析と、明示選択された判定による補正の再演を検査する。

既知の整数遅延を持つ実float32励振/原録音から製品IRを計算する。保存時の
仮のラグ注入に依存せず、全試行の再計算後も候補を判定できる履歴を使う。
"""

import hashlib
import json
from dataclasses import replace
from types import SimpleNamespace

import numpy as np
import pytest

from pyrir._reanalysis_comparison import compare_results
from pyrir.analysis import frequency_response
from pyrir.calibration import (
    REQUIRED_CONFIGURATION_KEYS,
    REQUIRED_PATH_KEYS,
    AcquisitionContext,
    LoopbackCalibration,
    LoopbackTrial,
    summarize_loopback,
)
from pyrir.calibration_policy import BoundedCalibrationAssessment, assess_existing_loopback
from pyrir.config import CalibrationConfig, DelayConfig, MeasurementConfig, SpectrumConfig
from pyrir.correction import (
    CorrectedFrequencyResponse,
    DelayCorrection,
    apply_delay_correction,
    correct_frequency_response,
)
from pyrir.delay import PeakDelayEstimate, estimate_peak_delay
from pyrir.excitation import generate_excitation
from pyrir.inverse import design_inverse, estimate_impulse_response
from pyrir.reanalysis import reanalyze
from pyrir.storage import (
    AnalysisRun,
    Recording,
    RecordMetadata,
    load_bundle,
    save_bundle,
)
from pyrir.windowing import prepare_impulse_response


def _context(stream):
    return AcquisitionContext(
        block_id="bounded-reanalysis-block",
        stream_id=stream,
        configuration=tuple(
            (key, "synthetic declared setting") for key in REQUIRED_CONFIGURATION_KEYS
        ),
        path=tuple((key, "synthetic declared path") for key in REQUIRED_PATH_KEYS),
    )


def _id(bundle, value):
    return next(key for key, item in bundle.records.items() if item is value)


def _hashes(path):
    return {
        item.relative_to(path): hashlib.sha256(item.read_bytes()).hexdigest()
        for item in path.rglob("*")
        if item.is_file()
    }


@pytest.fixture(scope="module")
def saved(tmp_path_factory):
    config = MeasurementConfig(
        sample_rate_hz=1024,
        start_frequency_hz=32,
        passband_start_hz=64,
        passband_stop_hz=400,
        stop_frequency_hz=450,
        sweep_duration_s=256 / 1024,
        pre_silence_s=0,
        post_silence_s=0,
        fade_in_s=2 / 1024,
        fade_out_s=2 / 1024,
    )
    x = generate_excitation(config)
    design = design_inverse(x, config, recording_samples=x.size + 16)
    bindings, metadata = [], []

    def capture(lag, stream):
        y = np.pad(x, (lag, 16 - lag))
        ir = estimate_impulse_response(y, design)
        estimate = estimate_peak_delay(ir, DelayConfig(search_start_s=-0.01, search_stop_s=0.05))
        assert estimate.status == "success"
        context = _context(stream)
        raw = Recording(
            ir.recording,
            config.sample_rate_hz,
            acquired_samples=y,
            acquisition={
                "status": "valid",
                "completion": "complete",
                "expected_samples": y.size,
                "captured_at": "2026-01-02T03:04:05Z",
                "source_dtype": "<f4",
                "encoding": "float32",
                "context": context,
                "reasons": [],
                "flags": {"synthetic_test": "known integer delay; not a hardware capture"},
            },
        )
        provenance = {
            "origin": "synthetic",
            "processed_at": "2026-01-02T03:05:06Z",
            "software": None,
            "source_bundle_id": None,
            "source_record_id": None,
        }
        bindings.append((ir, raw))
        metadata.extend((RecordMetadata(raw, provenance), RecordMetadata(ir, provenance)))
        return estimate, context

    trials = []
    for index, lag in enumerate((3, *((4,) * 9))):
        estimate, context = capture(lag, f"electrical-{index}")
        trials.append(
            LoopbackTrial(
                trial_id=f"trial-{index}",
                estimate=estimate,
                context=context,
                acquisition_status="valid",
            )
        )
    trials = tuple(trials)
    calibration = summarize_loopback(
        trials,
        calibration_id="candidate-calibration",
        version=3,
        config=CalibrationConfig(repetitions=10),
    )
    assessment = assess_existing_loopback(calibration)
    assert assessment.status == "representative_candidate"
    alternate = assess_existing_loopback(
        replace(calibration, calibration_id="alternate", version=4)
    )
    later = replace(calibration, version=9)
    stable = summarize_loopback(trials[1:6], calibration_id="stable-other", version=2)
    stable_assessment = assess_existing_loopback(stable)
    additional = assess_existing_loopback(
        summarize_loopback(trials[:5], calibration_id="additional", version=2)
    )
    rejected = assess_existing_loopback(
        summarize_loopback(
            (*trials[1:], trials[0]),
            calibration_id="unexpected-extension",
            version=2,
            config=CalibrationConfig(repetitions=10),
        )
    )
    estimate, context = capture(12, "acoustic")
    view = prepare_impulse_response(estimate.source)
    correction = apply_delay_correction(view, estimate, calibration, context, assessment=assessment)
    response = frequency_response(view, SpectrumConfig(phase_min_magnitude=1e-6))
    corrected = correct_frequency_response(response, correction)
    path = tmp_path_factory.mktemp("bounded-reanalysis") / "source"
    result = save_bundle(
        path,
        [assessment, corrected, alternate, later, stable, additional, rejected, stable_assessment],
        wav=False,
        recording_sources=bindings,
        metadata=metadata,
    )
    bundle = load_bundle(result.path)
    assessment, corrected, alternate, later, stable, additional, rejected, stable_assessment = (
        bundle.roots
    )
    return SimpleNamespace(
        bundle=bundle,
        assessment=assessment,
        corrected=corrected,
        correction=corrected.correction,
        alternate=alternate,
        later=later,
        stable=stable,
        stable_assessment=stable_assessment,
        additional=additional,
        rejected=rejected,
    )


def test_whole_assessment_replays_every_trial_and_increments_parent_once(saved):
    result = reanalyze(saved.bundle, _id(saved.bundle, saved.assessment))
    assert result.run.status == "success"
    assessment = result.run.outputs[-1]
    assert isinstance(assessment, BoundedCalibrationAssessment)
    assert assessment.status == "representative_candidate"
    assert assessment.calibration.calibration_id == saved.assessment.calibration.calibration_id
    assert assessment.calibration.version == 10
    assert saved.assessment.calibration.version == 3
    assert saved.later.version == 9
    assert len([item for item in result.run.outputs if isinstance(item, LoopbackCalibration)]) == 1
    assert len([item for item in result.run.outputs if isinstance(item, PeakDelayEstimate)]) == 10
    assert assessment.calibration.status == "unstable"
    assert assessment.calibration.can_reference is False
    assert assessment.calibration.valid_count == 10
    assert assessment.calibration.exclusions == ()
    assert assessment.representative_trial_ids == saved.assessment.representative_trial_ids
    assert assessment.nonrepresentative_trial_ids == saved.assessment.nonrepresentative_trial_ids
    for old, new in zip(
        saved.assessment.calibration.trials, assessment.calibration.trials, strict=True
    ):
        assert new is not old
        assert new.context == old.context
        assert new.acquisition_status == old.acquisition_status
        assert new.estimate.source.recording.tobytes() == old.estimate.source.recording.tobytes()
        assert new.estimate.source.design is old.estimate.source.design


@pytest.mark.parametrize("name", ["assessment", "stable_assessment", "additional", "rejected"])
def test_completed_assessment_replay_retains_its_policy_status(saved, name, tmp_path):
    original = getattr(saved, name)
    result = reanalyze(saved.bundle, _id(saved.bundle, original))
    assert result.run.status == "success"
    assert result.run.outputs[-1].status == original.status
    restored = load_bundle(result.save(tmp_path / name, wav=False).path)
    run = next(root for root in restored.roots if isinstance(root, AnalysisRun))
    assert run.outputs[-1].status == original.status
    assert len(run.outputs[-1].calibration.trials) == len(original.calibration.trials)


def test_unresolved_trial_estimates_produce_retained_rejected_assessment(saved, tmp_path):
    result = reanalyze(
        saved.bundle,
        _id(saved.bundle, saved.assessment),
        delay_config={"search_start_s": 10, "search_stop_s": 11},
    )
    assert result.run.status == "success"  # 判定処理完了と候補成立を分ける。
    assessment = result.run.outputs[-1]
    assert assessment.status == "rejected"
    assert assessment.representative_samples is None
    assert assessment.calibration.status == "no_valid_trials"
    assert len(assessment.calibration.trials) == len(assessment.calibration.exclusions) == 10
    assert all(trial.estimate.lag_samples is None for trial in assessment.calibration.trials)
    restored = load_bundle(result.save(tmp_path / "unresolved", wav=False).path)
    run = next(root for root in restored.roots if isinstance(root, AnalysisRun))
    assert run.outputs[-1].status == "rejected"
    assert run.outputs[-1].calibration.version == 10


@pytest.mark.parametrize("name", ["correction", "corrected"])
def test_correction_replay_keeps_explicit_saved_assessment_without_reaggregating(saved, name):
    result = reanalyze(saved.bundle, _id(saved.bundle, getattr(saved, name)))
    assert result.run.status == "success"
    value = result.run.outputs[-1]
    correction = value.correction if isinstance(value, CorrectedFrequencyResponse) else value
    assert isinstance(correction, DelayCorrection)
    assert correction.assessment is saved.assessment
    assert correction.calibration is saved.assessment.calibration
    assert correction.calibration.version == 3
    assert correction.calibration.status == "unstable"
    assert not any(isinstance(item, LoopbackCalibration) for item in result.run.outputs)
    assert not any(isinstance(item, BoundedCalibrationAssessment) for item in result.run.outputs)
    assert correction.times_s.tobytes() == saved.correction.times_s.tobytes()
    if isinstance(value, CorrectedFrequencyResponse):
        assert value.values.tobytes() == saved.corrected.values.tobytes()
        np.testing.assert_array_equal(value.magnitude_db, saved.corrected.magnitude_db)


def test_explicit_assessment_record_override_is_saved_as_a_selected_input(saved, tmp_path):
    selected_id = _id(saved.bundle, saved.alternate)
    result = reanalyze(
        saved.bundle,
        _id(saved.bundle, saved.corrected),
        calibration_record_id=selected_id,
    )
    assert result.run.status == "success"
    assert result.run.outputs[-1].correction.assessment is saved.alternate
    assert result.run.outputs[-1].correction.calibration is saved.alternate.calibration
    assert result.run.inputs == (saved.corrected, saved.alternate)
    assert result.run.settings["calibration_record_id"] == selected_id
    restored = load_bundle(result.save(tmp_path / "alternate", wav=False).path)
    run = next(root for root in restored.roots if isinstance(root, AnalysisRun))
    assert run.outputs[-1].correction.assessment is restored.records[selected_id]
    assert run.outputs[-1].correction.calibration.status == "unstable"


def test_bare_stable_calibration_override_does_not_carry_old_assessment(saved):
    result = reanalyze(
        saved.bundle,
        _id(saved.bundle, saved.corrected),
        calibration_record_id=_id(saved.bundle, saved.stable),
    )
    assert result.run.status == "success"
    correction = result.run.outputs[-1].correction
    assert correction.calibration is saved.stable
    assert correction.assessment is None


@pytest.mark.parametrize("kind", ["bare_unstable", "rejected", "additional", "redesign"])
def test_disallowed_reference_or_changed_inverse_fails_without_fallback(saved, tmp_path, kind):
    kwargs = {}
    if kind == "bare_unstable":
        kwargs["calibration_record_id"] = _id(saved.bundle, saved.assessment.calibration)
    elif kind == "redesign":
        kwargs = {
            "inverse_mode": "redesign_inverse",
            "inverse_config": {"regularization_alpha": 2e-8},
        }
    else:
        kwargs["calibration_record_id"] = _id(saved.bundle, getattr(saved, kind))
    result = reanalyze(saved.bundle, _id(saved.bundle, saved.corrected), **kwargs)
    assert result.run.status == "failed"
    assert result.run.failure.error_type == "CorrectionError"
    assert not any(isinstance(item, DelayCorrection) for item in result.run.outputs)
    assert saved.assessment.calibration.version == 3
    assert saved.assessment.calibration.status == "unstable"
    restored = load_bundle(result.save(tmp_path / kind, wav=False).path)
    run = next(root for root in restored.roots if isinstance(root, AnalysisRun))
    assert run.status == "failed"
    assert (
        restored.records[_id(saved.bundle, saved.assessment)].status == "representative_candidate"
    )


def test_assessment_target_preserves_all_original_records_raw_and_provenance(saved, tmp_path):
    before = _hashes(saved.bundle.path)
    original_id = _id(saved.bundle, saved.assessment)
    result = reanalyze(saved.bundle, original_id)
    restored = load_bundle(result.save(tmp_path / "complete-history", wav=False).path)
    assert _hashes(saved.bundle.path) == before
    assert set(saved.bundle.records) <= set(restored.records)
    for key, array in saved.bundle.arrays.items():
        assert restored.arrays[key].dtype == array.dtype
        assert restored.arrays[key].tobytes() == array.tobytes()
    for key, value in saved.bundle.records.items():
        if isinstance(value, Recording):
            assert restored.records[key].acquisition == value.acquisition
            assert (
                restored.records[key].acquired_samples.tobytes() == value.acquired_samples.tobytes()
            )
    old_manifest = {record["id"]: record for record in saved.bundle.manifest["records"]}
    new_manifest = {record["id"]: record for record in restored.manifest["records"]}
    for key, old in old_manifest.items():
        new = new_manifest[key]
        assert {field: value for field, value in new.items() if field != "provenance"} == {
            field: value for field, value in old.items() if field != "provenance"
        }
        # 派生bundleへ取り込んだ原recordには直前bundleへの来歴を付ける。
        # 原由来・取得記録・演算日時は書き換えず、原ファイルも変更しない。
        assert new["provenance"] == old["provenance"] | {
            "source_bundle_id": saved.bundle.bundle_id,
            "source_record_id": key,
        }
    run = next(root for root in restored.roots if isinstance(root, AnalysisRun))
    derived = new_manifest[_id(restored, run.outputs[-1])]
    assert derived["provenance"]["source_bundle_id"] == saved.bundle.bundle_id
    assert derived["provenance"]["source_record_id"] == original_id
    for old, new in zip(
        saved.assessment.calibration.trials, run.outputs[-1].calibration.trials, strict=True
    ):
        old_ir = old_manifest[_id(saved.bundle, old.estimate.source)]
        new_ir = new_manifest[_id(restored, new.estimate.source)]
        assert old_ir["recording_id"] == new_ir["recording_id"]


def test_policy_comparison_records_membership_order_reasons_and_values(saved):
    original = saved.assessment
    changed = replace(
        original,
        representative_trial_ids=tuple(reversed(original.representative_trial_ids)),
        reasons=("example diagnostic change",),
        representative_samples=original.representative_samples + 0.25,
    )
    # 比較器は診断差を表示するだけ。改変した容器を有効な判定として保存しない。
    report = compare_results(original, changed)
    assert report["result_type"] == "BoundedCalibrationAssessment"
    assert not report["sequences"]["representative_trial_ids"]["equal"]
    assert not report["sequences"]["reasons"]["equal"]
    assert not report["scalars"]["representative_samples"]["equal"]
    assert "calibration" not in report["scalars"]
    assert "passed" not in report
    assert json.loads(json.dumps(report, allow_nan=False)) == report


def test_reference_override_is_rejected_for_noncorrection_target(saved):
    with pytest.raises(ValueError, match="correction"):
        reanalyze(
            saved.bundle,
            _id(saved.bundle, saved.assessment),
            calibration_record_id=_id(saved.bundle, saved.alternate),
        )
