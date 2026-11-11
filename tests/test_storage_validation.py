"""hashを再作成しても残る、保存値同士の不整合を数値コアとは独立に検査する。

丸め許容値は実装モジュール冒頭で固定済み。ここで不正値に合わせて緩めない。
実際の小さい解析結果を基準とし、1項目ずつ壊して検査対象を分離する。
"""

from dataclasses import replace

import numpy as np
import pytest

from pyrir._storage_models import OperationFailure, Recording, StoredExcitation
from pyrir._storage_validation import validate_objects
from pyrir.analysis import frequency_response
from pyrir.calibration import (
    REQUIRED_CONFIGURATION_KEYS,
    REQUIRED_PATH_KEYS,
    AcquisitionContext,
    LoopbackTrial,
    summarize_loopback,
)
from pyrir.config import DelayConfig, IRWindowConfig, MeasurementConfig, SpectrumConfig
from pyrir.correction import apply_delay_correction, correct_frequency_response
from pyrir.delay import estimate_peak_delay
from pyrir.excitation import generate_excitation
from pyrir.inverse import design_inverse, estimate_impulse_response
from pyrir.windowing import prepare_impulse_response


def _array_with(array, index, value):
    result = array.copy()
    result[index] = value
    result.flags.writeable = False
    return result


def _context(stream):
    return AcquisitionContext(
        block_id="storage-validation",
        stream_id=stream,
        configuration=tuple((key, "synthetic") for key in REQUIRED_CONFIGURATION_KEYS),
        path=tuple((key, "synthetic") for key in REQUIRED_PATH_KEYS),
    )


@pytest.fixture(scope="module")
def graph():
    config = MeasurementConfig(
        sample_rate_hz=1024,
        start_frequency_hz=32,
        passband_start_hz=64,
        passband_stop_hz=400,
        stop_frequency_hz=450,
        sweep_duration_s=0.25,
        pre_silence_s=0,
        post_silence_s=0,
        fade_in_s=2 / 1024,
        fade_out_s=2 / 1024,
    )
    excitation = generate_excitation(config)
    design = design_inverse(excitation, config, recording_samples=excitation.size)
    source = estimate_impulse_response(excitation, design)
    view = prepare_impulse_response(source)
    response = frequency_response(view)
    peak = estimate_peak_delay(source)
    assert peak.status == "success"
    trials = tuple(
        LoopbackTrial(
            trial_id=f"trial-{index}",
            estimate=peak,
            context=_context(f"loop-{index}"),
            acquisition_status="valid",
        )
        for index in range(5)
    )
    calibration = summarize_loopback(trials, calibration_id="calibration", version=1)
    correction = apply_delay_correction(view, peak, calibration, _context("acoustic"))
    corrected = correct_frequency_response(response, correction)
    return {
        "excitation": StoredExcitation(excitation, config),
        "recording": Recording(source.recording, config.sample_rate_hz),
        "design": design,
        "source": source,
        "view": view,
        "response": response,
        "peak": peak,
        **{f"trial-{index}": trial for index, trial in enumerate(trials)},
        "calibration": calibration,
        "correction": correction,
        "corrected": corrected,
    }


def test_actual_graph_valid_without_rerunning_analysis(graph, monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("loading must not rerun inverse design, FFT, or peak search")

    from scipy import fft

    import pyrir.delay
    import pyrir.inverse

    monkeypatch.setattr(pyrir.inverse, "design_inverse", forbidden)
    monkeypatch.setattr(pyrir.delay, "estimate_peak_delay", forbidden)
    monkeypatch.setattr(fft, "rfft", forbidden)
    monkeypatch.setattr(fft, "irfft", forbidden)
    samples = graph["source"].samples
    before = samples.tobytes()
    validate_objects(graph)
    assert samples.tobytes() == before
    assert not samples.flags.writeable


@pytest.mark.parametrize(
    "record,field,value,match",
    [
        ("design", "offset_samples", 1, "offset_samples"),
        ("design", "regularization_lambda", 0.01, "regularization_lambda"),
        ("design", "excitation_energy", 999.0, "excitation_energy"),
        ("design", "coefficient_l1_norm", 0.0, "coefficient_l1_norm"),
        ("design", "kernel_tail_l2_norm", 1.0, "kernel_tail_l2_norm"),
        ("design", "planned_recording_samples", 0, "planned_recording_samples"),
        ("design", "kernel_fft_length", 2**50, "kernel_fft_length"),
        ("source", "fft_length", 2, "fft_length"),
        ("source", "estimated_workspace_bytes", 1, "estimated_workspace_bytes"),
        ("view", "source_start_index", 1, "source indices"),
        ("view", "first_lag_samples", 1, "lag interval"),
        ("view", "modification_l1_norm", 1.0, "modification_l1_norm"),
        ("response", "fft_length", 2, "fft_length"),
        ("peak", "delay_s", 1.0, "delay_s"),
        ("peak", "lag_samples", 1.0, "lag_samples"),
        ("peak", "status", "assumed_good", "status"),
        ("peak", "method_version", "future", "method_version"),
        ("peak", "search_start_lag_samples", -1000.0, "search_start_lag_samples"),
        ("peak", "grid_difference_samples", 1.0, "refinement criterion"),
        ("calibration", "median_samples", 1.0, "median_samples"),
        ("calibration", "mad_samples", 1.0, "mad_samples"),
        ("calibration", "sample_std_samples", 1.0, "sample_std_samples"),
        ("calibration", "status", "unstable", "status"),
        ("calibration", "included_trial_ids", (), "included_trial_ids"),
        ("calibration", "reference_trial_id", "missing", "reference_trial_id"),
        ("calibration", "notices", (), "notices"),
        ("correction", "residual_delay_samples", 1.0, "residual_delay_samples"),
        ("correction", "residual_delay_s", 1.0, "residual_delay_s"),
        ("corrected", "estimated_workspace_bytes", 1, "estimated_workspace_bytes"),
    ],
)
def test_scalar_and_metadata_corruption_reports_record(graph, record, field, value, match):
    changed = replace(graph[record], **{field: value})
    with pytest.raises(ValueError, match=rf"record damaged.*{match}"):
        validate_objects({"damaged": changed})


@pytest.mark.parametrize(
    "record,field,index,value,match",
    [
        ("design", "coefficients", 0, np.nan, "coefficients"),
        ("source", "recording", 0, np.inf, "recording"),
        ("source", "samples", 0, np.nan, "samples"),
        ("view", "times_s", 0, 123.0, "times_s"),
        ("view", "window_weights", 0, 0.5, "window_weights"),
        ("view", "samples", 0, 100.0, "samples"),
        ("response", "frequencies_hz", 1, 123.0, "frequencies_hz"),
        ("response", "magnitude_db", 1, 123.0, "magnitude_db"),
        ("response", "phase_rad", 1, 123.0, "phase_rad"),
        ("response", "values", 0, 1j, "DC"),
        ("response", "passband_mask", 0, True, "passband_mask"),
        ("correction", "times_s", 0, 123.0, "times_s"),
        ("corrected", "values", 1, 123.0 + 4j, "values"),
        ("corrected", "phase_rad", 1, 123.0, "phase_rad"),
    ],
)
def test_corrupted_array_values_are_rejected_even_without_hash_checks(
    graph, record, field, index, value, match
):
    changed = replace(
        graph[record], **{field: _array_with(getattr(graph[record], field), index, value)}
    )
    with pytest.raises(ValueError, match=rf"record damaged.*{match}"):
        validate_objects({"damaged": changed})


@pytest.mark.parametrize("alpha", [0, 1e-300, 0.02, 0.5, 1.0])
def test_actual_cropped_window_and_padded_odd_spectrum(graph, alpha):
    view = prepare_impulse_response(
        graph["source"],
        IRWindowConfig(start_lag_samples=-11, stop_lag_samples=100, taper_alpha=alpha),
    )
    response = frequency_response(view, SpectrumConfig(fft_length=121))
    validate_objects({"view": view, "response": response})


def test_float64_array_roles_and_lengths_are_exact(graph):
    source = graph["source"]
    for samples in (
        source.samples.astype(np.float32),
        source.samples[:-1],
        source.samples[:, None],
    ):
        with pytest.raises(ValueError, match="record source.*samples"):
            validate_objects({"source": replace(source, samples=samples)})


def test_changed_evaluation_structure_and_acceptance_cannot_load(graph):
    design = graph["design"]
    final = design.attempts[-1]
    evaluation = final.evaluation
    malformed = (
        replace(evaluation, coarse=replace(evaluation.coarse, grid_length=8)),
        replace(evaluation, direct=replace(evaluation.direct, frequencies_hz=(1.0,))),
        replace(
            evaluation,
            small_refinement=replace(evaluation.small_refinement, total_complex_error=-1.0),
        ),
        replace(
            evaluation,
            fine=replace(
                evaluation.fine, small=replace(evaluation.fine.small, regularization_bias=1.0)
            ),
        ),
    )
    for changed in malformed:
        attempts = (*design.attempts[:-1], replace(final, evaluation=changed))
        with pytest.raises(ValueError, match="record design.*attempt"):
            validate_objects({"design": replace(design, attempts=attempts)})


def test_exact_float32_excitation_promotion_preserves_signed_zero(graph):
    excitation = graph["excitation"]
    signed = _array_with(excitation.samples, 0, -0.0)
    validate_objects({"x": replace(excitation, samples=signed)})
    assert np.signbit(signed[0])
    design = graph["design"]
    wrong = _array_with(design.excitation, 1, np.nextafter(design.excitation[1], np.inf))
    with pytest.raises(ValueError, match="exact dtype promotion"):
        validate_objects({"design": replace(design, excitation=wrong)})


def test_excitation_sample_counts_cannot_disagree_with_config(graph):
    excitation = graph["excitation"]
    changed = replace(excitation.sample_counts, post_silence_samples=1)
    with pytest.raises(ValueError, match="sample_counts"):
        validate_objects({"excitation": replace(excitation, sample_counts=changed)})


def test_phase_mask_and_nonfinite_display_conventions(graph):
    source = graph["source"]
    zero = replace(source, samples=np.zeros_like(source.samples))
    view = prepare_impulse_response(zero)
    response = frequency_response(view)
    assert np.all(np.isneginf(response.magnitude_db))
    assert np.all(np.isnan(response.phase_rad))
    validate_objects({"zero": zero, "view": view, "response": response})
    for name, value in (("magnitude_db", np.nan), ("phase_rad", 0.0)):
        with pytest.raises(ValueError, match=name):
            validate_objects(
                {
                    "response": replace(
                        response, **{name: _array_with(getattr(response, name), 0, value)}
                    )
                }
            )
    # 閾値から十分離れたmask改変は拒否する。
    with pytest.raises(ValueError, match="phase_defined"):
        validate_objects(
            {
                "response": replace(
                    response,
                    config=SpectrumConfig(phase_min_magnitude=1),
                    phase_defined=np.ones(response.values.size, dtype=bool),
                )
            }
        )
    with pytest.raises(ValueError, match="exact zero magnitude"):
        validate_objects(
            {
                "response": replace(
                    response,
                    phase_defined=np.ones(response.values.size, dtype=bool),
                    phase_rad=np.zeros(response.values.size),
                )
            }
        )


def test_threshold_roundoff_does_not_rewrite_saved_mask(graph):
    response = graph["response"]
    threshold = float(abs(response.values[1]))
    exact = frequency_response(response.view, SpectrumConfig(phase_min_magnitude=threshold))
    other = not exact.phase_defined[1]
    phase = float(np.angle(exact.values[1])) if other else np.nan
    changed = replace(
        exact,
        phase_defined=_array_with(exact.phase_defined, 1, other),
        phase_rad=_array_with(exact.phase_rad, 1, phase),
    )
    validate_objects({"response": changed})
    assert bool(changed.phase_defined[1]) is other


def test_failed_peak_states_preserve_nulls_and_diagnostics(graph):
    source = graph["source"]
    short = estimate_peak_delay(source, DelayConfig(search_start_s=100, search_stop_s=101))
    zero = estimate_peak_delay(replace(source, samples=np.zeros_like(source.samples)))
    validate_objects({"short": short, "zero": zero})
    with pytest.raises(ValueError, match="accepted lag"):
        validate_objects({"short": replace(short, lag_samples=0.0)})
    with pytest.raises(ValueError, match="source is nonzero"):
        validate_objects({"zero": replace(zero, source=source)})


def test_peak_candidate_values_distances_and_nullability(graph):
    peak = graph["peak"]
    candidate = peak.candidates[0]
    for changed in (
        replace(candidate, value=candidate.value + 1),
        replace(candidate, distance_from_selected_samples=1000),
        replace(candidate, relative_magnitude=0.5),
    ):
        with pytest.raises(ValueError, match="candidate"):
            validate_objects({"peak": replace(peak, candidates=(changed, *peak.candidates[1:]))})
    with pytest.raises(ValueError, match="accepted lag"):
        validate_objects({"peak": replace(peak, status="numerical_failure")})


def test_calibration_retains_exclusions_and_all_supported_states(graph):
    base = graph["trial-0"]
    rejected = replace(base, trial_id="rejected", acquisition_status="unknown")
    empty = summarize_loopback((rejected,), calibration_id="empty", version=1)
    one = summarize_loopback((base, rejected), calibration_id="one", version=1)
    incompatible = summarize_loopback(
        (base, replace(base, trial_id="duplicate-stream")), calibration_id="incompatible", version=1
    )
    assert empty.status == "no_valid_trials"
    assert one.status == "insufficient_count"
    assert incompatible.status == "incompatible"
    validate_objects({"empty": empty, "one": one, "incompatible": incompatible})
    with pytest.raises(ValueError, match="exclusions"):
        validate_objects({"one": replace(one, exclusions=())})
    with pytest.raises(ValueError, match="analysis_signature"):
        validate_objects(
            {
                "one": replace(
                    one,
                    analysis_signature=replace(one.analysis_signature, excitation_sha256="0" * 64),
                )
            }
        )


def test_calibration_duplicate_name_version_rejected_but_other_versions_allowed(graph):
    calibration = graph["calibration"]
    with pytest.raises(ValueError, match="record second.*duplicates record first"):
        validate_objects({"first": calibration, "second": replace(calibration)})
    validate_objects({"first": calibration, "second": replace(calibration, version=2)})


def test_correction_requires_shared_source_view_and_current_compatibility(graph):
    correction = graph["correction"]
    other = replace(correction.view.source)
    with pytest.raises(ValueError, match="share original IR"):
        validate_objects(
            {"correction": replace(correction, estimate=replace(correction.estimate, source=other))}
        )
    with pytest.raises(ValueError, match="compatibility"):
        validate_objects(
            {
                "correction": replace(
                    correction, compatibility=replace(correction.compatibility, can_apply=False)
                )
            }
        )
    with pytest.raises(ValueError, match="share original view"):
        validate_objects(
            {
                "corrected": replace(
                    graph["corrected"],
                    response=replace(graph["response"], view=replace(correction.view)),
                )
            }
        )


def test_raw_recording_failure_evidence_and_exact_acquired_copy(graph):
    valid = graph["recording"]
    acquisition = {
        **valid.acquisition,
        "status": "valid",
        "completion": "complete",
        "expected_samples": valid.samples.size,
    }
    promoted = Recording(
        valid.samples,
        valid.sample_rate_hz,
        acquired_samples=valid.samples.astype(np.float32),
        acquisition=acquisition,
    )
    failed = Recording(
        np.array([np.nan, np.inf], dtype=np.float32),
        48000,
        acquisition={
            **acquisition,
            "status": "invalid",
            "completion": "partial",
            "expected_samples": 3,
        },
    )
    validate_objects({"valid": promoted, "failed": failed, "not_started": Recording(None, 48000)})
    for acquisition in (
        {**promoted.acquisition, "completion": "partial"},
        {**promoted.acquisition, "expected_samples": 1},
    ):
        with pytest.raises(ValueError, match="acquisition"):
            validate_objects({"raw": replace(promoted, acquisition=acquisition)})
    with pytest.raises(ValueError, match="exact dtype promotion"):
        validate_objects(
            {
                "raw": replace(
                    promoted, acquired_samples=_array_with(promoted.acquired_samples, 0, -0.0)
                )
            }
        )
    with pytest.raises(ValueError, match="nonfinite evidence"):
        validate_objects({"raw": Recording(failed.samples, 48000)})


def test_operation_failures_remain_values_not_fake_success():
    failure = OperationFailure(
        "spectrum",
        "SpectrumMemoryError",
        "budget exceeded",
        diagnostics={"estimated_workspace_bytes": 100, "memory_budget_bytes": 1},
    )
    validate_objects({"failure": failure})
    with pytest.raises(ValueError, match="does not exceed budget"):
        validate_objects(
            {
                "failure": replace(
                    failure,
                    diagnostics={"estimated_workspace_bytes": 1, "memory_budget_bytes": 100},
                )
            }
        )
    validate_objects({"failure": OperationFailure.from_exception("allocate", MemoryError())})


def test_failed_attempt_keeps_nonfinite_diagnostic_evidence(graph):
    design = graph["design"]
    attempt = replace(design.attempts[0], small_imaginary_residual_ratio=np.inf)
    failure = OperationFailure(
        "inverse", "InverseDesignError", "failed", diagnostics={"attempts": (attempt,)}
    )
    validate_objects({"failure": failure})
    with pytest.raises(ValueError, match="small_imaginary_residual_ratio"):
        validate_objects({"design": replace(design, attempts=(attempt, *design.attempts[1:]))})


def test_chunked_long_view_and_complex_response_match_actual_outputs(graph):
    source = estimate_impulse_response(np.tile(graph["design"].excitation, 40), graph["design"])
    view = prepare_impulse_response(source, IRWindowConfig(taper_alpha=0.003))
    response = frequency_response(view, SpectrumConfig(fft_length=2 * view.samples.size + 1))
    assert response.values.size > 8192
    validate_objects({"source": source, "view": view, "response": response})
    times = _array_with(view.times_s, 8193, 100.0)
    with pytest.raises(ValueError, match="times_s"):
        validate_objects({"view": replace(view, times_s=times)})


def test_recording_acquired_float64_is_never_narrowed_to_force_matching():
    samples = np.array([0.5, 0.25], dtype=np.float32)
    acquired = samples.astype(np.float64)
    acquired[1] = np.nextafter(acquired[1], 1.0)
    with pytest.raises(ValueError, match="exact dtype promotion"):
        validate_objects({"raw": Recording(samples, 48000, acquired_samples=acquired)})


def test_numerical_consistency_tolerance_does_not_accept_physical_scale_error(graph):
    response = graph["response"]
    index = 10
    rounded = _array_with(
        response.frequencies_hz, index, np.nextafter(response.frequencies_hz[index], np.inf)
    )
    validate_objects({"response": replace(response, frequencies_hz=rounded)})
    corrupted = _array_with(
        response.frequencies_hz, index, response.frequencies_hz[index] * (1 + 1e-8)
    )
    with pytest.raises(ValueError, match="frequencies_hz"):
        validate_objects({"response": replace(response, frequencies_hz=corrupted)})
