"""D044の全試行・代表候補・明示補正を、正本の保存境界で検査する。

候補値と全体中央値が異なる小さい実解析グラフを使い、保存された選択を
全体の安定性で上書きしない。機器の開始位置や物理精度の試験ではない。
"""

import json
from dataclasses import fields, replace
from types import SimpleNamespace

import numpy as np
import pytest

from pyrir.analysis import frequency_response
from pyrir.calibration import (
    DELAY_PATH_POLICY,
    LEGACY_PATH_POLICY,
    AcquisitionContext,
    LoopbackTrial,
    check_calibration_compatibility,
)
from pyrir.calibration_policy import assess_bounded_loopback, assess_existing_loopback
from pyrir.config import MeasurementConfig
from pyrir.correction import apply_delay_correction, correct_frequency_response
from pyrir.delay import estimate_peak_delay
from pyrir.excitation import generate_excitation
from pyrir.inverse import design_inverse, estimate_impulse_response
from pyrir.storage import (
    AnalysisRun,
    Recording,
    SaveResult,
    StorageError,
    load_bundle,
    save_bundle,
    save_derived_bundle,
)
from pyrir.windowing import prepare_impulse_response


def _context(stream):
    configuration = dict.fromkeys(
        (
            "os",
            "driver",
            "driver_version",
            "audio_library",
            "audio_library_version",
            "host_api",
            "host_mode",
            "device",
            "input_channel",
            "output_channel",
            "buffer",
            "lifecycle",
            "clock",
            "conversion",
        ),
        "declared synthetic",
    )
    path = dict.fromkeys(("input_mode", "input_gain", "output_gain", "dsp"), "synthetic")
    return AcquisitionContext(
        block_id="bounded-storage",
        stream_id=stream,
        configuration=tuple(configuration.items()),
        path=tuple(path.items()),
    )


@pytest.fixture(scope="module")
def graph():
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
    output = generate_excitation(config)
    design = design_inverse(output, config, recording_samples=output.size + 8)

    def peak(kernel):
        recording = np.convolve(output, kernel)
        recording = np.pad(recording, (0, output.size + 8 - recording.size))
        return estimate_peak_delay(estimate_impulse_response(recording, design))

    early, late, alternate, acoustic = (
        peak([1.0]),
        peak([0.95, 0.05]),
        peak([0.0, 1.0]),
        peak([0.0] * 7 + [1.0]),
    )
    assert all(item.status == "success" for item in (early, late, alternate, acoustic))
    estimates = (early, alternate, early, early, early, late, late, alternate, late, late)
    trials = tuple(
        LoopbackTrial(
            trial_id=f"trial-{index}",
            estimate=estimate,
            context=_context(f"loop-{index}"),
            acquisition_status="valid",
        )
        for index, estimate in enumerate(estimates)
    )
    assessment = assess_bounded_loopback(trials, calibration_id="bounded", version=1)
    assert assessment.status == "representative_candidate"
    assert assessment.calibration.status == "unstable"
    assert not assessment.calibration.can_reference
    assert assessment.representative_samples != assessment.calibration.median_samples
    additional = assess_bounded_loopback(trials[:5], calibration_id="additional", version=1)
    stable = assess_bounded_loopback(
        tuple(replace(trial, estimate=early) for trial in trials[:5]),
        calibration_id="stable",
        version=1,
    )
    rejected = assess_bounded_loopback(
        (trials[1], trials[7], *trials[2:7], trials[0], trials[8], trials[9]),
        calibration_id="rejected",
        version=1,
    )
    assert rejected.status == "rejected"
    view = prepare_impulse_response(acoustic.source)
    response = frequency_response(view)
    correction = apply_delay_correction(
        view, acoustic, assessment.calibration, _context("acoustic"), assessment=assessment
    )
    corrected = correct_frequency_response(response, correction)
    return SimpleNamespace(
        assessment=assessment,
        additional=additional,
        stable=stable,
        rejected=rejected,
        correction=correction,
        corrected=corrected,
        response=response,
    )


def _manifest(path):
    return json.loads((path / "manifest.json").read_text(encoding="utf-8"))


def _rewrite(path, manifest):
    (path / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")


def _record(manifest, kind):
    return next(record for record in manifest["records"] if record["kind"] == kind)


@pytest.mark.parametrize("name", ["assessment", "additional", "stable", "rejected"])
def test_assessment_roundtrip_keeps_every_trial_and_diagnostic(graph, tmp_path, name, monkeypatch):
    original = getattr(graph, name)
    saved = save_bundle(tmp_path / name, [original], wav=False)

    def forbid(*args, **kwargs):
        raise AssertionError("loading must not rerun signal processing")

    monkeypatch.setattr("pyrir.inverse.design_inverse", forbid)
    monkeypatch.setattr("pyrir.inverse.estimate_impulse_response", forbid)
    monkeypatch.setattr("pyrir.delay.estimate_peak_delay", forbid)
    monkeypatch.setattr("pyrir.analysis.frequency_response", forbid)
    loaded = load_bundle(saved.path)
    restored = loaded.roots[0]
    assert loaded.manifest["schema_version"] == "1.3.0"
    assert saved.root_ids == tuple(loaded.manifest["roots"])
    for field in fields(original):
        if field.name != "calibration":
            assert getattr(restored, field.name) == getattr(original, field.name)
    assert restored.calibration.status == original.calibration.status
    assert restored.calibration.can_reference == original.calibration.can_reference
    assert tuple(trial.trial_id for trial in restored.calibration.trials) == tuple(
        trial.trial_id for trial in original.calibration.trials
    )
    for before, after in zip(original.calibration.trials, restored.calibration.trials, strict=True):
        assert (
            before.estimate.source.recording.tobytes() == after.estimate.source.recording.tobytes()
        )
        assert before.estimate.source.samples.tobytes() == after.estimate.source.samples.tobytes()
        assert before.context == after.context
    record = _record(loaded.manifest, "bounded_calibration_assessment")
    assert restored.calibration is loaded.records[record["calibration_id"]]


def test_selected_correction_roundtrip_and_wav_origin_use_representative(graph, tmp_path):
    saved = save_bundle(tmp_path / "corrected", [graph.corrected, graph.correction], wav=True)
    loaded = load_bundle(saved.path)
    corrected, correction = loaded.roots
    assessment = correction.assessment
    assert assessment.calibration is correction.calibration
    assert correction.calibration.status == "unstable"
    assert corrected.correction is correction
    assert correction.correction_samples == assessment.representative_samples
    assert correction.times_s.tobytes() == graph.correction.times_s.tobytes()
    assert corrected.values.tobytes() == graph.corrected.values.tobytes()
    assert corrected.phase_rad.tobytes() == graph.corrected.phase_rad.tobytes()
    assert correction.residual_delay_samples == (
        correction.estimate.lag_samples - assessment.representative_samples
    )
    artifact = next(
        item for item in loaded.artifacts if item["quantity"] == "coordinate_corrected_ir"
    )
    assert artifact["parameters"]["time_origin_s"] == (
        correction.view.first_lag_samples / correction.view.sample_rate_hz
        - assessment.representative_delay_s
    )
    assert artifact["parameters"]["waveform_delay_correction_applied"] is False
    assert not loaded.warnings


_FORGED = [
    ("method_version", "future-v2"),
    ("status", "stable_provisional"),
    ("reasons", ("forged",)),
    ("notices", ()),
    ("initial_range_samples", 0.0),
    ("representative_trial_ids", ("trial-1",)),
    ("nonrepresentative_trial_ids", ()),
    ("representative_samples", 100.0),
    ("representative_delay_s", 100.0),
    ("representative_range_samples", 0.0),
    ("additional_trials", 5),
]


@pytest.mark.parametrize("field,value", _FORGED)
def test_forged_assessment_is_refused_before_save(graph, tmp_path, field, value):
    # 方式版は配列を持たないgrammar検査、他の捏造は分野検査で拒否する。
    # StorageErrorもValueErrorの一種であり、どちらも保存開始前の入力不正。
    with pytest.raises(ValueError):
        save_bundle(tmp_path / "forged", [replace(graph.assessment, **{field: value})], wav=False)
    assert not (tmp_path / "forged").exists()


@pytest.mark.parametrize("field,value", _FORGED)
def test_forged_assessment_manifest_is_recomputed_and_refused(graph, tmp_path, field, value):
    saved = save_bundle(tmp_path / "forged", [graph.assessment], wav=False)
    manifest = _manifest(saved.path)
    _record(manifest, "bounded_calibration_assessment")[field] = value
    _rewrite(saved.path, manifest)
    with pytest.raises(StorageError):
        load_bundle(saved.path)


@pytest.mark.parametrize("schema", ["1.0.0", "1.1.0", "1.2.0", "1.4.0"])
def test_gain_independent_assessment_requires_schema_1_3(graph, tmp_path, schema):
    saved = save_bundle(tmp_path / "wrong-version", [graph.assessment], wav=False)
    manifest = _manifest(saved.path)
    manifest["schema_version"] = schema
    _rewrite(saved.path, manifest)
    with pytest.raises(StorageError):
        load_bundle(saved.path)


@pytest.mark.parametrize("target", [None, "r_missing", "wrong_kind"])
def test_optional_assessment_reference_is_real_and_typed(graph, tmp_path, target):
    saved = save_bundle(tmp_path / "bad-ref", [graph.correction], wav=False)
    manifest = _manifest(saved.path)
    correction = _record(manifest, "delay_correction")
    correction["assessment_id"] = correction["calibration_id"] if target == "wrong_kind" else target
    _rewrite(saved.path, manifest)
    with pytest.raises(StorageError):
        load_bundle(saved.path)


def test_assessment_and_correction_must_share_same_calibration(graph, tmp_path):
    other = assess_bounded_loopback(
        graph.assessment.calibration.trials, calibration_id="other", version=1
    )
    forged = replace(graph.correction, assessment=other)
    with pytest.raises(StorageError, match="share original calibration"):
        save_bundle(tmp_path / "wrong-parent", [forged], wav=False)


@pytest.mark.parametrize("field", ["times_s", "residual_delay_samples", "residual_delay_s"])
def test_correction_using_all_trial_median_is_refused(graph, tmp_path, field):
    correction = graph.correction
    wrong = {
        "times_s": correction.view.times_s - correction.calibration.delay_s,
        "residual_delay_samples": correction.estimate.lag_samples
        - correction.calibration.median_samples,
        "residual_delay_s": (
            correction.estimate.lag_samples - correction.calibration.median_samples
        )
        / correction.view.sample_rate_hz,
    }
    with pytest.raises(StorageError, match=field):
        save_bundle(
            tmp_path / "wrong-coordinate", [replace(correction, **{field: wrong[field]})], wav=False
        )


def test_phase_using_all_trial_median_is_refused(graph, tmp_path):
    response = graph.response
    wrong = response.values * np.exp(
        2j * np.pi * response.frequencies_hz * graph.correction.calibration.delay_s
    )
    with pytest.raises(StorageError, match="values"):
        save_bundle(tmp_path / "wrong-phase", [replace(graph.corrected, values=wrong)], wav=False)


def test_loader_refuses_corrected_residual_from_all_trial_median(graph, tmp_path):
    saved = save_bundle(tmp_path / "wrong-residual", [graph.correction], wav=False)
    manifest = _manifest(saved.path)
    record = _record(manifest, "delay_correction")
    record["residual_delay_samples"] = (
        graph.correction.estimate.lag_samples - graph.correction.calibration.median_samples
    )
    _rewrite(saved.path, manifest)
    with pytest.raises(StorageError, match="residual_delay_samples"):
        load_bundle(saved.path)


def test_non_candidate_assessment_cannot_be_attached_to_stable_correction(graph, tmp_path):
    correction = apply_delay_correction(
        graph.correction.view,
        graph.correction.estimate,
        graph.stable.calibration,
        graph.correction.context,
    )
    with pytest.raises(StorageError, match="compatibility"):
        save_bundle(
            tmp_path / "non-candidate", [replace(correction, assessment=graph.stable)], wav=False
        )


def test_unknown_assessment_method_is_refused_before_array_loading(graph, tmp_path, monkeypatch):
    saved = save_bundle(tmp_path / "future-method", [graph.assessment], wav=False)
    manifest = _manifest(saved.path)
    _record(manifest, "bounded_calibration_assessment")["method_version"] = "future-v2"
    _rewrite(saved.path, manifest)

    def forbid(*args, **kwargs):
        raise AssertionError("unsupported method must be rejected before array allocation")

    monkeypatch.setattr("pyrir._storage_io.read_arrays", forbid)
    with pytest.raises(StorageError, match="unsupported bounded assessment method"):
        load_bundle(saved.path)


def _legacy_correction(graph):
    # 旧形式の全ゲイン比較によって、入力ゲインだけが違う経路注意を持つ補正を作る。
    calibration = replace(graph.stable.calibration, path_policy_version=LEGACY_PATH_POLICY)
    path = dict(graph.correction.context.path)
    path["input_gain"] = "recorded microphone gain"
    acoustic = replace(graph.correction.context, path=tuple(path.items()))
    correction = apply_delay_correction(
        graph.correction.view,
        graph.correction.estimate,
        calibration,
        acoustic,
    )
    return replace(
        correction,
        path_policy_version=LEGACY_PATH_POLICY,
        compatibility=check_calibration_compatibility(
            calibration, correction.estimate, acoustic, path_policy_version=LEGACY_PATH_POLICY
        ),
    )


def test_legacy_correction_has_exact_old_grammar_and_schema(graph, tmp_path):
    correction = _legacy_correction(graph)
    saved = save_bundle(tmp_path / "legacy", [correction], wav=False)
    loaded = load_bundle(saved.path)
    record = _record(loaded.manifest, "delay_correction")
    assert loaded.manifest["schema_version"] == "1.0.0"
    assert loaded.roots[0].assessment is None
    assert loaded.roots[0].path_policy_version == LEGACY_PATH_POLICY
    assert loaded.roots[0].compatibility.path_difference
    assert set(record) == {
        "id",
        "kind",
        "provenance",
        "view_id",
        "estimate_id",
        "calibration_id",
        "context",
        "compatibility",
        "times_s_array_id",
        "residual_delay_samples",
        "residual_delay_s",
        "estimated_workspace_bytes",
    }
    # 以前の位置引数5個で作る呼出しも互換を維持する。
    assert SaveResult(saved.path, saved.bundle_id, (), (), saved.size_estimate).root_ids == ()


def test_reapply_legacy_reference_keeps_recorded_gain_notice_only_on_original(graph, tmp_path):
    old = _legacy_correction(graph)
    source = load_bundle(save_bundle(tmp_path / "original", [old], wav=False).path)
    original = source.roots[0]
    current = apply_delay_correction(
        original.view, original.estimate, original.calibration, original.context
    )
    derived = save_derived_bundle(tmp_path / "derived", source, [current], wav=False)
    restored = load_bundle(derived.path)
    before, after = restored.roots
    assert (before.path_policy_version, after.path_policy_version) == (
        LEGACY_PATH_POLICY,
        DELAY_PATH_POLICY,
    )
    assert before.calibration is after.calibration
    assert before.context == after.context == original.context
    assert "path_difference_reference_only" in before.compatibility.notices
    assert "path_difference_reference_only" not in after.compatibility.notices
    np.testing.assert_array_equal(before.times_s, after.times_s)
    assert restored.manifest["schema_version"] == "1.3.0"
    assert "path_policy_version" not in _record(restored.manifest, "loopback_calibration")
    # 方式版を変えて旧警告を新しい診断へ転記しても、再計算との不整合を拒否する。
    manifest = restored.manifest
    saved_old = next(r for r in manifest["records"] if r["id"] == derived.root_ids[0])
    saved_old["path_policy_version"] = DELAY_PATH_POLICY
    _rewrite(derived.path, manifest)
    with pytest.raises(StorageError, match="compatibility"):
        load_bundle(derived.path)


def test_correction_cannot_lose_path_policy_after_current_calibration(graph, tmp_path):
    saved = save_bundle(tmp_path / "missing-policy", [graph.correction], wav=False)
    manifest = _manifest(saved.path)
    del _record(manifest, "delay_correction")["path_policy_version"]
    _rewrite(saved.path, manifest)
    with pytest.raises(StorageError, match="legacy correction"):
        load_bundle(saved.path)


@pytest.mark.parametrize("raw_only", [False, True], ids=["standalone-trial", "raw-recording"])
def test_unknown_gain_in_standalone_capture_requires_new_schema(graph, tmp_path, raw_only):
    trial = graph.stable.calibration.trials[0]
    path = tuple((key, value) for key, value in trial.context.path if key != "input_gain")
    context = replace(trial.context, path=path)
    root = replace(trial, context=context)
    if raw_only:
        recording = Recording(np.zeros(3), 48_000)
        root = replace(recording, acquisition={**recording.acquisition, "context": context})
    saved = save_bundle(tmp_path / "single", [root], wav=False)
    loaded = load_bundle(saved.path)
    restored = loaded.roots[0]
    assert (restored.acquisition["context"] if raw_only else restored.context) == context
    assert loaded.manifest["schema_version"] == "1.3.0"
    manifest = _manifest(saved.path)
    manifest["schema_version"] = "1.2.0"
    _rewrite(saved.path, manifest)
    with pytest.raises(StorageError, match="omitted gain requires schema"):
        load_bundle(saved.path)


def test_version_1_2_bounded_assessment_preserves_legacy_policy(graph, tmp_path):
    calibration = replace(graph.assessment.calibration, path_policy_version=LEGACY_PATH_POLICY)
    legacy = assess_existing_loopback(calibration)
    saved = save_bundle(tmp_path / "old-bounded", [legacy], wav=False)
    loaded = load_bundle(saved.path)
    assert loaded.manifest["schema_version"] == "1.2.0"
    assert loaded.roots[0].calibration.path_policy_version == LEGACY_PATH_POLICY
    assert loaded.roots[0].representative_trial_ids == graph.assessment.representative_trial_ids


@pytest.mark.parametrize("schema", ["1.0.0", "1.1.0"])
@pytest.mark.parametrize("value", [None, "r_missing"])
def test_legacy_schema_cannot_smuggle_assessment_field(graph, tmp_path, schema, value):
    saved = save_bundle(tmp_path / "legacy", [_legacy_correction(graph)], wav=False)
    manifest = _manifest(saved.path)
    manifest["schema_version"] = schema
    _record(manifest, "delay_correction")["assessment_id"] = value
    _rewrite(saved.path, manifest)
    with pytest.raises(StorageError, match="requires schema version 1.2.0"):
        load_bundle(saved.path)


def test_derivation_keeps_original_calibration_id_arrays_and_history(graph, tmp_path):
    original = save_bundle(tmp_path / "original", [graph.assessment.calibration], wav=False)
    source = load_bundle(original.path)
    before = {path.name: path.read_bytes() for path in original.path.rglob("*") if path.is_file()}
    assessment = assess_existing_loopback(source.roots[0])
    run = AnalysisRun("reuse_inverse", (source.roots[0],), (assessment,), None, {}, {})
    derived = save_derived_bundle(tmp_path / "derived", source, [assessment, run], wav=False)
    loaded = load_bundle(derived.path)
    assert loaded.manifest["schema_version"] == "1.3.0"
    assert derived.root_ids == tuple(loaded.manifest["roots"])
    assert len(derived.root_ids) == 3
    assert derived.root_ids[0] == original.root_ids[0]
    assert loaded.roots[1].calibration is loaded.roots[0]
    assert loaded.roots[2].outputs[0] is loaded.roots[1]
    assert (
        sum(record["kind"] == "loopback_calibration" for record in loaded.manifest["records"]) == 1
    )
    assert set(source.arrays) == set(loaded.arrays)
    assert all(
        source.arrays[key].tobytes() == loaded.arrays[key].tobytes() for key in source.arrays
    )
    assert before == {
        path.name: path.read_bytes() for path in original.path.rglob("*") if path.is_file()
    }


def test_corrected_plots_keep_trial_counts_and_start_variation_after_reload(graph, tmp_path):
    from pyrir.plotting import plot_frequency_response, plot_time_response

    saved = save_bundle(tmp_path / "for-plots", [graph.corrected], wav=False)
    response = load_bundle(saved.path).roots[0]
    for figure in (plot_time_response(response.correction), plot_frequency_response(response)):
        assert "8/10 trials, observed start variation" in figure.axes[0].get_title()
