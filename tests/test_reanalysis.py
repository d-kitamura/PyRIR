"""S09: 保存した入力・条件からの再解析を、独立な有限和と照合する。

数値基準は実行前に固定する。畳み込みはL2積による規格化誤差1e-10、
有限和スペクトルは1e-12×max(1,L1)。保存のbit保持へこれらの誤差を
流用しない。校正の取得状態・原データ・共有参照は別に厳密照合する。
"""

import hashlib
import json
import math
from dataclasses import replace
from types import SimpleNamespace

import numpy as np
import pytest
from scipy.io import wavfile

from pyrir._reanalysis_comparison import compare_results
from pyrir.analysis import FrequencyResponse, frequency_response
from pyrir.calibration import (
    DELAY_PATH_POLICY,
    LEGACY_PATH_POLICY,
    REQUIRED_CONFIGURATION_KEYS,
    REQUIRED_PATH_KEYS,
    AcquisitionContext,
    LoopbackCalibration,
    LoopbackTrial,
    check_calibration_compatibility,
    summarize_loopback,
)
from pyrir.config import DelayConfig, IRWindowConfig, MeasurementConfig, SpectrumConfig
from pyrir.correction import (
    CorrectedFrequencyResponse,
    DelayCorrection,
    apply_delay_correction,
    correct_frequency_response,
)
from pyrir.delay import PeakDelayEstimate, estimate_peak_delay
from pyrir.excitation import generate_excitation
from pyrir.inverse import ImpulseResponse, InverseDesign, design_inverse, estimate_impulse_response
from pyrir.reanalysis import reanalyze
from pyrir.storage import AnalysisRun, Recording, RecordMetadata, load_bundle, save_bundle
from pyrir.windowing import IRView, prepare_impulse_response


def _context(stream):
    return AcquisitionContext(
        block_id="synthetic-reanalysis-block",
        stream_id=stream,
        configuration=tuple(
            (key, "declared synthetic value") for key in REQUIRED_CONFIGURATION_KEYS
        ),
        path=tuple((key, "declared synthetic value") for key in REQUIRED_PATH_KEYS),
    )


@pytest.fixture(scope="module")
def saved(tmp_path_factory):
    """本物の小さい逆設計と、取得時float32を明示した合成録音を保存する。"""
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
    design = design_inverse(output, config, recording_samples=output.size + 7)
    electrical_ir = estimate_impulse_response(output, design)
    electrical = estimate_peak_delay(electrical_ir, DelayConfig(search_stop_s=0.1))
    trials = tuple(
        LoopbackTrial(
            trial_id=f"trial-{index}",
            estimate=electrical,
            context=_context(f"trial-stream-{index}"),
            acquisition_status="valid" if index < 5 else "unknown",
        )
        for index in range(6)
    )
    calibration = summarize_loopback(trials, calibration_id="reanalysis-calibration", version=3)
    later_calibration = summarize_loopback(
        trials, calibration_id="reanalysis-calibration", version=9
    )
    impulse = estimate_impulse_response(np.pad(output, (7, 0)), design)
    delay = estimate_peak_delay(impulse, DelayConfig(search_start_s=0, search_stop_s=0.1))
    view = prepare_impulse_response(
        impulse, IRWindowConfig(start_lag_samples=-2, stop_lag_samples=64, taper_alpha=0.25)
    )
    response = frequency_response(view, SpectrumConfig(fft_length=128, phase_min_magnitude=1e-6))
    correction = apply_delay_correction(view, delay, calibration, _context("acoustic"))
    corrected = correct_frequency_response(response, correction)
    recording = Recording(
        impulse.recording,
        config.sample_rate_hz,
        acquired_samples=impulse.recording.astype(np.float32),
        acquisition={
            "status": "unknown",
            "completion": "complete",
            "expected_samples": impulse.recording.size,
            "captured_at": "2026-01-02T03:04:05Z",
            "source_dtype": "<f4",
            "encoding": "float32",
            "context": _context("acoustic"),
            "reasons": ["synthetic acquisition; no physical validation"],
            "flags": {},
        },
    )
    provenance = {
        "origin": "synthetic",
        "processed_at": "2026-01-02T03:05:06Z",
        "software": None,
        "source_bundle_id": None,
        "source_record_id": None,
    }
    path = tmp_path_factory.mktemp("s09") / "source"
    save_bundle(
        path,
        [corrected, later_calibration],
        wav=False,
        recording_sources=[(impulse, recording)],
        metadata=[RecordMetadata(impulse, provenance)],
    )
    bundle = load_bundle(path)
    corrected = bundle.roots[0]
    return SimpleNamespace(
        bundle=bundle,
        corrected=corrected,
        correction=corrected.correction,
        response=corrected.response,
        view=corrected.response.view,
        impulse=corrected.response.view.source,
        delay=corrected.correction.estimate,
        calibration=corrected.correction.calibration,
        later_calibration=bundle.roots[1],
        design=corrected.response.view.source.design,
    )


def _record_id(bundle, value):
    return next(
        identifier for identifier, candidate in bundle.records.items() if candidate is value
    )


def _target(saved, name, **kwargs):
    return reanalyze(saved.bundle, _record_id(saved.bundle, getattr(saved, name)), **kwargs)


def _files(path):
    return {
        file.relative_to(path): hashlib.sha256(file.read_bytes()).hexdigest()
        for file in path.rglob("*")
        if file.is_file()
    }


def test_replay_preserves_old_gain_diagnostic_and_creates_current_correction(saved, tmp_path):
    # P7.1a前の校正・音響側ともに実際のゲイン申告があり、旧規則では経路差になった例。
    electrical_path = (
        ("input_mode", "line"),
        ("dsp", "off"),
        ("input_gain", "-8"),
        ("output_gain", "0"),
    )
    acoustic_path = (
        ("input_mode", "line"),
        ("dsp", "off"),
        ("input_gain", "+35"),
        ("output_gain", "0"),
    )
    trials = tuple(
        replace(trial, context=replace(trial.context, path=electrical_path))
        for trial in saved.calibration.trials
    )
    calibration = summarize_loopback(
        trials, calibration_id="prior", version=1, path_policy_version=LEGACY_PATH_POLICY
    )
    context = replace(saved.correction.context, path=acoustic_path)
    correction = apply_delay_correction(saved.view, saved.delay, calibration, context)
    # 時間軸・残差の式は共通。旧規則で計算した診断を持つ当時の形式を保存する。
    historical = replace(
        correction,
        path_policy_version=LEGACY_PATH_POLICY,
        compatibility=check_calibration_compatibility(
            calibration, saved.delay, context, path_policy_version=LEGACY_PATH_POLICY
        ),
    )
    old = load_bundle(save_bundle(tmp_path / "old-correction", [historical], wav=False).path)
    old_id = old.manifest["roots"][0]
    assert old.manifest["schema_version"] == "1.0.0"
    old_files = _files(old.path)

    result = reanalyze(old, old_id)
    assert result.run.status == "success"
    assert result.run.settings["method_versions"]["delay_path"] == DELAY_PATH_POLICY
    copied = load_bundle(result.save(tmp_path / "current-replay", wav=False).path)
    original = copied.records[old_id]
    replay = next(value for value in copied.roots if isinstance(value, AnalysisRun)).outputs[-1]
    assert (
        original.path_policy_version
        == original.calibration.path_policy_version
        == LEGACY_PATH_POLICY
    )
    assert original.compatibility.path_difference
    assert "path_difference_reference_only" in original.compatibility.notices
    assert replay.calibration is original.calibration
    assert replay.path_policy_version == DELAY_PATH_POLICY
    assert not replay.compatibility.path_difference
    assert "path_difference_reference_only" not in replay.compatibility.notices
    assert original.context == replay.context == context
    assert replay.residual_delay_samples == pytest.approx(original.residual_delay_samples)
    np.testing.assert_array_equal(original.times_s, replay.times_s)
    assert _files(old.path) == old_files


def _direct_convolution(first, second):
    # FFT・製品のconvolution関数に依存しない短列の定義式。
    return np.array(
        [
            math.fsum(
                float(first[j]) * float(second[k - j])
                for j in range(max(0, k - len(second) + 1), min(k + 1, len(first)))
            )
            for k in range(len(first) + len(second) - 1)
        ]
    )


def test_reuse_is_explicit_and_convolution_matches_independent_sum(saved, monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("saved q reuse must not redesign or regenerate excitation")

    monkeypatch.setattr("pyrir.excitation.generate_excitation", forbidden)
    monkeypatch.setattr("pyrir.inverse.design_inverse", forbidden)
    result = _target(saved, "impulse")
    assert result.run.operation == "reuse_inverse"
    assert result.run.status == "success"
    impulse = result.run.outputs[-1]
    assert impulse is not saved.impulse
    assert impulse.design is saved.design
    assert impulse.recording.tobytes() == saved.impulse.recording.tobytes()
    expected = _direct_convolution(impulse.recording, impulse.design.coefficients)
    normalization = np.linalg.norm(impulse.recording) * np.linalg.norm(impulse.design.coefficients)
    assert normalization > 0
    assert np.max(np.abs(impulse.samples - expected)) / normalization <= 1e-10
    assert result.run.comparisons
    json.dumps(result.run.comparisons, allow_nan=False)
    json.dumps(result.run.settings, allow_nan=False)


def test_redesign_uses_saved_actual_x_and_preserves_planned_recording_length(saved, monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("reanalysis must use actual saved output, not a regenerated sweep")

    monkeypatch.setattr("pyrir.excitation.generate_excitation", forbidden)
    result = _target(
        saved,
        "impulse",
        inverse_mode="redesign_inverse",
        inverse_config={"regularization_alpha": 2e-8},
    )
    assert result.run.status == "success"
    design = result.run.outputs[-1].design
    assert design is not saved.design
    assert design.excitation.tobytes() == saved.design.excitation.tobytes()
    assert design.measurement_config == saved.design.measurement_config
    assert design.planned_recording_samples == saved.design.planned_recording_samples
    assert design.inverse_config.regularization_alpha == 2e-8
    assert (
        design.inverse_config.memory_budget_bytes == saved.design.inverse_config.memory_budget_bytes
    )
    assert saved.design.inverse_config.regularization_alpha == 1e-8
    assert design.attempts


@pytest.mark.parametrize(
    ("name", "expected_type"),
    [
        ("design", InverseDesign),
        ("impulse", ImpulseResponse),
        ("view", IRView),
        ("response", FrequencyResponse),
        ("delay", PeakDelayEstimate),
        ("correction", DelayCorrection),
        ("corrected", CorrectedFrequencyResponse),
    ],
)
def test_explicit_selected_record_defines_replayed_target(saved, name, expected_type):
    result = _target(saved, name)
    assert result.run.status == "success"
    assert isinstance(result.run.outputs[-1], expected_type)


def test_saved_nondefault_configs_and_shared_parents_survive_replay(saved):
    result = _target(saved, "corrected")
    corrected = result.run.outputs[-1]
    assert corrected.response.config == saved.response.config
    assert corrected.response.view.config == saved.view.config
    assert corrected.correction.estimate.config == saved.delay.config
    assert corrected.response.view is corrected.correction.view
    assert corrected.correction.estimate.source is corrected.response.view.source
    assert corrected.correction.calibration is saved.calibration
    assert corrected.correction.context == saved.correction.context
    assert np.array_equal(corrected.response.phase_defined, saved.response.phase_defined)
    assert np.array_equal(corrected.response.passband_mask, saved.response.passband_mask)
    assert corrected.correction.estimate.status == saved.delay.status


def test_partial_window_and_spectrum_changes_keep_other_saved_settings(saved):
    result = _target(
        saved,
        "response",
        window_config={"start_lag_samples": 3},
        spectrum_config={"fft_length": 256},
    )
    response = result.run.outputs[-1]
    assert response.view.config == replace(saved.view.config, start_lag_samples=3)
    assert response.config == replace(saved.response.config, fft_length=256)
    assert saved.view.config.start_lag_samples == -2
    values = response.view.samples
    first = response.view.first_lag_samples
    expected = np.array(
        [
            complex(
                math.fsum(
                    float(value) * math.cos(math.tau * f * (first + k) / 1024)
                    for k, value in enumerate(values)
                ),
                math.fsum(
                    -float(value) * math.sin(math.tau * f * (first + k) / 1024)
                    for k, value in enumerate(values)
                ),
            )
            for f in response.frequencies_hz
        ]
    )
    tolerance = 1e-12 * max(1.0, math.fsum(abs(float(value)) for value in values))
    np.testing.assert_allclose(response.values, expected, rtol=0, atol=tolerance)
    assert response.view.times_s[0] == 3 / 1024


def test_partial_delay_override_inherits_other_bound(saved):
    result = _target(saved, "delay", delay_config={"search_stop_s": 0.08})
    estimate = result.run.outputs[-1]
    assert estimate.config == replace(saved.delay.config, search_stop_s=0.08)
    assert estimate.status == "success"
    assert abs(estimate.lag_samples - 7) <= 1e-3


def test_calibration_can_be_explicitly_selected_without_reaggregation(saved):
    result = _target(
        saved,
        "corrected",
        calibration_record_id=_record_id(saved.bundle, saved.later_calibration),
    )
    assert result.run.status == "success"
    assert result.run.outputs[-1].correction.calibration is saved.later_calibration
    assert saved.later_calibration.version == 9


def test_reaggregated_calibration_gets_new_version_and_keeps_excluded_trial(saved):
    result = _target(saved, "calibration")
    assert result.run.status == "success"
    calibration = result.run.outputs[-1]
    assert isinstance(calibration, LoopbackCalibration)
    assert calibration.calibration_id == saved.calibration.calibration_id
    assert calibration.version == 10
    assert calibration.exclusions == saved.calibration.exclusions
    assert len(calibration.trials) == 6
    assert calibration.trials[-1].acquisition_status == "unknown"
    assert calibration.trials[0].context == saved.calibration.trials[0].context
    assert saved.calibration.version == 3


def test_trial_replay_keeps_acquisition_state_and_identity(saved):
    original = saved.calibration.trials[-1]
    result = reanalyze(saved.bundle, _record_id(saved.bundle, original))
    trial = result.run.outputs[-1]
    assert result.run.status == "success"
    assert trial.trial_id == original.trial_id
    assert trial.acquisition_status == "unknown"
    assert trial.context == original.context
    assert trial.rejection_reasons == original.rejection_reasons
    assert trial.estimate is not original.estimate


def test_failed_peak_is_retained_and_operation_is_not_reported_successful(saved, tmp_path):
    result = _target(saved, "delay", delay_config={"search_start_s": 10, "search_stop_s": 11})
    assert result.run.status == "failed"
    failed = result.run.outputs[-1]
    assert isinstance(failed, PeakDelayEstimate)
    assert failed.status != "success"
    assert failed.lag_samples is None
    assert failed.reason
    restored = load_bundle(result.save(tmp_path / "failed-peak", wav=False).path)
    run = next(value for value in restored.roots if isinstance(value, AnalysisRun))
    assert run.status == "failed"
    assert run.outputs[-1].reason == failed.reason


def test_calibration_replay_retains_all_unresolved_trials_for_aggregation(saved):
    result = _target(saved, "calibration", delay_config={"search_start_s": 10, "search_stop_s": 11})
    # 集計を最後まで行ったことと、校正が使えることは別。途中の推定失敗で
    # 残りの試行を捨てたり、有効値・代表遅延を作り出したりしない。
    calibration = result.run.outputs[-1]
    assert isinstance(calibration, LoopbackCalibration)
    assert calibration.status == "no_valid_trials"
    assert calibration.median_samples is None
    assert len(calibration.trials) == len(calibration.exclusions) == 6
    assert all(trial.estimate.lag_samples is None for trial in calibration.trials)
    assert calibration.version == 10


def test_saved_calibration_with_excluded_failed_peak_replays_all_trials(saved, tmp_path):
    failed_estimate = estimate_peak_delay(
        saved.calibration.trials[0].estimate.source,
        DelayConfig(search_start_s=10, search_stop_s=11),
    )
    assert failed_estimate.status != "success"
    failed_trial = LoopbackTrial(
        trial_id="failed-peak-trial",
        estimate=failed_estimate,
        context=_context("failed-peak-stream"),
        acquisition_status="valid",
    )
    original = summarize_loopback(
        (*saved.calibration.trials[:5], failed_trial),
        calibration_id="calibration-with-failed-peak",
        version=3,
    )
    assert original.status == "stable_provisional"
    assert len(original.exclusions) == 1
    source = load_bundle(save_bundle(tmp_path / "mixed-trials", [original], wav=False).path)
    result = reanalyze(source, _record_id(source, source.roots[0]))
    assert result.run.status == "success"
    calibration = result.run.outputs[-1]
    assert calibration.status == "stable_provisional"
    assert calibration.version == 4
    assert calibration.exclusions == original.exclusions
    assert len(calibration.trials) == 6
    assert calibration.trials[-1].estimate.status == failed_estimate.status
    assert calibration.trials[-1].estimate.reason == failed_estimate.reason


def test_redesign_does_not_silently_recompute_incompatible_calibration(saved, tmp_path):
    result = _target(
        saved,
        "corrected",
        inverse_mode="redesign_inverse",
        inverse_config={"regularization_alpha": 2e-8},
    )
    assert result.run.status == "failed"
    assert result.run.failure is not None
    assert result.run.failure.error_type == "CorrectionError"
    assert not result.run.failure.diagnostics["compatibility"].can_apply
    saved_result = result.save(tmp_path / "failed-correction", wav=False)
    restored = load_bundle(saved_result.path)
    run = next(value for value in restored.roots if isinstance(value, AnalysisRun))
    assert run.status == "failed"
    assert run.failure.error_type == "CorrectionError"
    assert not run.failure.diagnostics["compatibility"].can_apply
    assert saved.calibration.version == 3


def test_resource_failure_preserves_requested_budget_and_can_be_saved(saved, tmp_path):
    result = _target(
        saved,
        "impulse",
        inverse_mode="redesign_inverse",
        inverse_config={"memory_budget_bytes": 1},
    )
    assert result.run.status == "failed"
    assert result.run.failure.error_type == "InverseResourceError"
    assert result.run.failure.diagnostics["budget_bytes"] == 1
    assert result.run.failure.diagnostics["required_bytes"] > 1
    restored = load_bundle(result.save(tmp_path / "failed-budget", wav=False).path)
    run = next(value for value in restored.roots if isinstance(value, AnalysisRun))
    assert run.failure.diagnostics["budget_bytes"] == 1
    assert _record_id(restored, run.inputs[0]) in saved.bundle.records
    assert set(restored.manifest["roots"]) - set(saved.bundle.manifest["roots"]) == {
        _record_id(restored, run)
    }


def test_selected_view_is_saved_as_root_and_wav_without_rooting_intermediate_results(
    saved, tmp_path
):
    result = _target(saved, "view", window_config={"start_lag_samples": 3})
    saved_result = result.save(tmp_path / "selected-view")
    assert saved_result.all_wavs_written
    restored = load_bundle(saved_result.path)
    run = next(value for value in restored.roots if isinstance(value, AnalysisRun))
    view = run.outputs[-1]
    view_id = _record_id(restored, view)
    assert isinstance(view, IRView)
    assert view in restored.roots
    assert set(restored.manifest["roots"]) - set(saved.bundle.manifest["roots"]) == {
        _record_id(restored, run),
        view_id,
    }
    for intermediate in run.outputs[:-1]:
        assert _record_id(restored, intermediate) not in restored.manifest["roots"]
    artifacts = [artifact for artifact in restored.artifacts if artifact["source_id"] == view_id]
    assert len(artifacts) == 1
    artifact = artifacts[0]
    assert artifact["quantity"] == "ir_view"
    assert artifact["parameters"]["first_lag_samples"] == 3
    rate, waveform = wavfile.read(restored.path / artifact["path"])
    assert rate == view.source.sample_rate_hz
    assert waveform.dtype == np.float32
    assert waveform.tobytes() == view.samples.astype(np.float32).tobytes()


def test_derived_bundle_keeps_original_arrays_acquisition_and_source_files(saved, tmp_path):
    source_files = _files(saved.bundle.path)
    result = _target(saved, "response", spectrum_config={"fft_length": 256})
    restored = load_bundle(result.save(tmp_path / "derived", wav=False).path)
    assert _files(saved.bundle.path) == source_files
    for identifier, original in saved.bundle.arrays.items():
        assert restored.arrays[identifier].dtype == original.dtype
        assert restored.arrays[identifier].tobytes() == original.tobytes()
    assert set(saved.bundle.records) <= set(restored.records)
    run = next(value for value in restored.roots if isinstance(value, AnalysisRun))
    response = run.outputs[-1]
    old_ir_record = next(
        record
        for record in saved.bundle.manifest["records"]
        if record["id"] == _record_id(saved.bundle, saved.impulse)
    )
    new_ir_record = next(
        record
        for record in restored.manifest["records"]
        if restored.records[record["id"]] is response.view.source
    )
    assert new_ir_record["recording_id"] == old_ir_record["recording_id"]
    recording = restored.records[new_ir_record["recording_id"]]
    original_recording = saved.bundle.records[old_ir_record["recording_id"]]
    assert recording.acquisition == original_recording.acquisition
    assert recording.acquired_samples.tobytes() == original_recording.acquired_samples.tobytes()
    assert recording.acquisition["status"] == "unknown"
    assert new_ir_record["provenance"]["source_bundle_id"] == saved.bundle.bundle_id
    assert new_ir_record["provenance"]["source_record_id"] == old_ir_record["id"]
    assert new_ir_record["provenance"]["processed_at"] is not None
    assert new_ir_record["provenance"]["software"] is not None


@pytest.mark.parametrize(
    "kwargs",
    [
        {"inverse_mode": "automatic"},
        {"inverse_config": {"regularization_alpha": 2e-8}},
        {"window_config": {"start_lag_samples": 0}},
        {"spectrum_config": {"fft_length": 128}},
        {"delay_config": {"search_start_s": 0}},
        {"calibration_record_id": "not_a_record"},
    ],
)
def test_invalid_or_irrelevant_options_are_rejected_instead_of_ignored(saved, kwargs):
    with pytest.raises((TypeError, ValueError)):
        _target(saved, "impulse", **kwargs)


@pytest.mark.parametrize("record_id", ["not_a_record", "", None])
def test_record_selection_is_required_and_never_guessed(saved, record_id):
    with pytest.raises((TypeError, ValueError, KeyError)):
        reanalyze(saved.bundle, record_id)


def test_raw_recording_is_not_silently_promoted_to_supported_analysis(saved):
    recording_id = next(
        identifier
        for identifier, value in saved.bundle.records.items()
        if isinstance(value, Recording)
    )
    with pytest.raises((TypeError, ValueError)):
        reanalyze(saved.bundle, recording_id)


def test_report_distinguishes_phase_branch_nonfinite_classes_and_mask_changes(saved):
    before = replace(
        saved.response,
        phase_rad=np.array([math.pi, math.nan, -math.pi]),
        phase_defined=np.array([True, False, True]),
        magnitude_db=np.array([-math.inf, 0.0, 1.0]),
    )
    after = replace(
        before,
        phase_rad=np.array([-math.pi, math.nan, math.pi]),
        phase_defined=np.array([True, True, True]),
        magnitude_db=np.array([math.inf, 0.0, 1.0]),
    )
    report = compare_results(before, after)
    phase = report["arrays"]["phase_rad"]
    assert phase["classifications_equal"]
    assert phase["jointly_finite_count"] == 2
    assert phase["max_phasor_difference"] < 1e-14
    assert not report["arrays"]["phase_defined"]["classifications_equal"]
    assert not report["arrays"]["magnitude_db"]["classifications_equal"]
    assert not phase["bitwise_equal"]
    json.dumps(report, allow_nan=False)


def test_report_does_not_align_changed_lengths_or_overflow_json(saved):
    original = replace(saved.impulse, samples=np.array([1e308, -0.0]))
    reversed_sign = replace(original, samples=np.array([-1e308, 0.0]))
    report = compare_results(original, reversed_sign)
    samples = report["arrays"]["samples"]
    assert samples["max_abs_difference"] is None
    assert samples["difference_reason"]
    assert not samples["bitwise_equal"]
    json.dumps(report, allow_nan=False)

    shorter = replace(original, samples=np.array([1e308]))
    samples = compare_results(original, shorter)["arrays"]["samples"]
    assert not samples["shape_equal"]
    assert samples["max_abs_difference"] is None
    assert samples["difference_reason"]
