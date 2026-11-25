"""事前校正の統計・採否・再利用条件を、合成した履歴で独立に確認する。

遅延推定器の精度はtest_delayで別に検査する。ここでは実際の小さい製品IRを
参照する結果容器へ既知の遅延を設定し、統計と状態遷移だけを分離して試験する。
取得状態・機器構成は明示した模擬メタデータで、実機の同期を認定しない。
標本単位の統計許容差は事前に2e-14とし、安定性の0.1標本基準は緩めない。
"""

import math
from dataclasses import FrozenInstanceError, replace
from fractions import Fraction

import numpy as np
import pytest

from pyrir.calibration import (
    DELAY_PATH_POLICY,
    LEGACY_PATH_POLICY,
    AcquisitionContext,
    LoopbackTrial,
    check_calibration_compatibility,
    summarize_loopback,
)
from pyrir.config import CalibrationConfig, DelayConfig, MeasurementConfig
from pyrir.delay import PeakDelayEstimate, estimate_peak_delay
from pyrir.excitation import generate_excitation
from pyrir.inverse import design_inverse, estimate_impulse_response

_STATISTICS_ABSOLUTE_TOLERANCE = 2e-14
_CONFIGURATION = (
    ("os", "synthetic-os"),
    ("driver", "synthetic-driver"),
    ("driver_version", "1"),
    ("audio_library", "synthetic-audio-api"),
    ("audio_library_version", "1"),
    ("host_api", "synthetic-host"),
    ("host_mode", "exclusive"),
    ("device", "one-synthetic-interface"),
    ("input_channel", "0"),
    ("output_channel", "0"),
    ("buffer", "128 frames"),
    ("lifecycle", "open/start/stop/close each trial"),
    ("clock", "declared common synthetic clock"),
    ("conversion", "none"),
)
_PATH = (
    ("input_mode", "line"),
    ("input_gain", "0 dB"),
    ("output_gain", "0 dB"),
    ("dsp", "none"),
)


@pytest.fixture(scope="module")
def base_estimate() -> PeakDelayEstimate:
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
    design = design_inverse(output, config, recording_samples=output.size)
    response = estimate_impulse_response(output, design)
    result = estimate_peak_delay(response)
    assert result.status == "success"
    return result


def _estimate(base: PeakDelayEstimate, delay: float) -> PeakDelayEstimate:
    """統計の既知値を容器へ注入する。これを実測・推定精度の証明にしない。"""
    integer = round(delay)
    return replace(
        base,
        lag_samples=delay,
        delay_s=delay / base.source.sample_rate_hz,
        integer_lag_samples=integer,
        fractional_offset_samples=delay - integer,
    )


def _context(stream_id: str = "acoustic") -> AcquisitionContext:
    return AcquisitionContext(
        block_id="synthetic-block-1",
        stream_id=stream_id,
        configuration=_CONFIGURATION,
        path=_PATH,
        restart_verified=False,
    )


def _trial(base: PeakDelayEstimate, index: int, delay: float) -> LoopbackTrial:
    return LoopbackTrial(
        trial_id=f"trial-{index}",
        estimate=_estimate(base, delay),
        context=_context(f"loop-{index}"),
        acquisition_status="valid",
    )


def _trials(base: PeakDelayEstimate, delays: tuple[float, ...]) -> tuple[LoopbackTrial, ...]:
    return tuple(_trial(base, index, delay) for index, delay in enumerate(delays))


def _summarize(trials: tuple[LoopbackTrial, ...], **kwargs):
    return summarize_loopback(trials, calibration_id="synthetic-calibration", version=1, **kwargs)


def _change_snapshot(snapshot: tuple[tuple[str, str], ...], key: str, value: str):
    return tuple((name, value if name == key else old) for name, old in snapshot)


def test_statistics_use_all_fractional_delays_and_unscaled_mad(base_estimate):
    offsets = tuple(Fraction(value, 100) for value in (-4, -2, 0, 1, 2))
    delays = tuple(float(Fraction(25, 2) + value) for value in offsets)
    result = _summarize(_trials(base_estimate, delays))
    mean = sum(offsets) / len(offsets)
    variance = sum((value - mean) ** 2 for value in offsets) / (len(offsets) - 1)

    assert result.median_samples == pytest.approx(12.5, rel=0, abs=_STATISTICS_ABSOLUTE_TOLERANCE)
    assert result.range_samples == pytest.approx(0.06, rel=0, abs=_STATISTICS_ABSOLUTE_TOLERANCE)
    assert result.mad_samples == pytest.approx(0.02, rel=0, abs=_STATISTICS_ABSOLUTE_TOLERANCE)
    assert result.sample_std_samples == pytest.approx(
        math.sqrt(variance), rel=0, abs=_STATISTICS_ABSOLUTE_TOLERANCE
    )
    assert result.delay_s == pytest.approx(12.5 / 1024, rel=0, abs=1e-17)
    assert result.minimum_samples == delays[0]
    assert result.maximum_samples == delays[-1]
    assert result.valid_count == 5
    assert result.stable is True
    assert result.provisional is True


def test_even_count_median_does_not_round_to_integer(base_estimate):
    result = _summarize(_trials(base_estimate, (12.0, 12.02, 12.04, 12.06)))
    assert result.median_samples == pytest.approx(12.03, rel=0, abs=_STATISTICS_ABSOLUTE_TOLERANCE)
    assert result.sample_std_samples is not None


def test_single_trial_has_undefined_sample_standard_deviation(base_estimate):
    result = _summarize(_trials(base_estimate, (12.25,)))
    assert result.median_samples == 12.25
    assert result.range_samples == 0
    assert result.mad_samples == 0
    assert result.sample_std_samples is None
    assert result.status == "insufficient_count"
    assert result.stable is False
    assert result.can_reference is True
    assert result.provisional is True


def test_valid_outlier_remains_in_all_statistics(base_estimate):
    trials = _trials(base_estimate, (12.0, 12.01, 12.02, 12.03, 13.0))
    result = _summarize(trials)
    assert result.median_samples == 12.02
    assert result.range_samples == 1.0
    assert len(result.trials) == 5
    assert result.trials[-1] is trials[-1]
    assert result.valid_count == 5
    assert result.exclusions == ()
    assert result.status == "unstable"
    compatible = check_calibration_compatibility(result, _estimate(base_estimate, 20), _context())
    assert compatible.can_apply is False


def test_requested_count_does_not_silently_discard_extra_valid_trials(base_estimate):
    result = _summarize(
        _trials(base_estimate, (12.0, 12.01, 12.02, 12.03, 12.04, 12.05, 13.0)),
        config=CalibrationConfig(repetitions=5),
    )
    assert len(result.trials) == 7
    assert result.median_samples == 12.03
    assert result.range_samples == 1.0


@pytest.mark.parametrize("key", [name for name, _ in _CONFIGURATION])
def test_changed_acquisition_configuration_prevents_reuse(base_estimate, key):
    result = _summarize(_trials(base_estimate, (12.0,) * 5))
    context = _context()
    changed = replace(
        context,
        configuration=_change_snapshot(context.configuration, key, "different setting"),
    )
    compatibility = check_calibration_compatibility(result, _estimate(base_estimate, 20), changed)
    assert compatibility.can_apply is False
    assert compatibility.reasons


def test_changed_block_prevents_reuse_of_previous_calibration(base_estimate):
    result = _summarize(_trials(base_estimate, (12.0,) * 5))
    context = replace(_context(), block_id="different-block")
    compatibility = check_calibration_compatibility(result, _estimate(base_estimate, 20), context)
    assert compatibility.can_apply is False
    assert compatibility.reasons


@pytest.mark.parametrize("key", ["input_mode", "dsp"])
def test_changed_route_setting_is_explicit_reference_difference(base_estimate, key):
    result = _summarize(_trials(base_estimate, (12.0,) * 5))
    context = _context()
    changed = replace(context, path=_change_snapshot(context.path, key, "different path value"))
    compatibility = check_calibration_compatibility(result, _estimate(base_estimate, 20), changed)
    assert compatibility.can_apply is True
    assert compatibility.path_difference is True
    assert "path_difference_reference_only" in compatibility.notices


@pytest.mark.parametrize("gain_key", ["input_gain", "output_gain"])
@pytest.mark.parametrize("changed_value", ["+35 dB", None])
def test_gain_only_change_does_not_affect_reference_or_all_trial_statistics(
    base_estimate, gain_key, changed_value
):
    trials = list(_trials(base_estimate, (12.00, 12.01, 12.02, 12.03, 12.04)))
    expected = _summarize(trials)
    # 校正群の先頭（参照試行）だけが別ゲイン、またはそのゲインが未申告。
    first = trials[0]
    memo = dict(first.context.path)
    if changed_value is None:
        del memo[gain_key]
    else:
        memo[gain_key] = changed_value
    trials[0] = replace(first, context=replace(first.context, path=tuple(memo.items())))

    calibration = _summarize(trials)
    assert calibration.path_policy_version == DELAY_PATH_POLICY
    assert calibration.status == "stable_provisional"
    assert calibration.median_samples == expected.median_samples
    assert calibration.range_samples == expected.range_samples
    assert calibration.included_trial_ids == expected.included_trial_ids
    assert dict(calibration.context.path) == memo
    assert calibration.trials[-1].context.path == first.context.path
    compatibility = check_calibration_compatibility(calibration, base_estimate, _context())
    assert compatibility.can_apply and not compatibility.path_difference
    assert "path_difference_reference_only" not in compatibility.notices


def test_legacy_path_rule_reconstructs_original_decision_without_changing_new_policy(base_estimate):
    trials = list(_trials(base_estimate, (12.0,) * 5))
    original = _summarize(trials, path_policy_version=LEGACY_PATH_POLICY)
    context = _context()
    changed = replace(context, path=_change_snapshot(context.path, "input_gain", "35 dB"))
    old_check = check_calibration_compatibility(
        original, base_estimate, changed, path_policy_version=LEGACY_PATH_POLICY
    )
    assert old_check.can_apply and old_check.path_difference
    assert "path_difference_reference_only" in old_check.notices
    assert not check_calibration_compatibility(original, base_estimate, changed).path_difference

    last = trials[-1]
    trials[-1] = replace(last, context=replace(last.context, path=changed.path))
    old = _summarize(trials, path_policy_version=LEGACY_PATH_POLICY)
    assert not old.can_reference and old.reasons == ("loopback_path_mismatch",)
    assert not check_calibration_compatibility(old, base_estimate, changed).can_apply
    assert _summarize(trials).stable


def test_optional_gain_rule_keeps_other_and_unknown_path_conditions(base_estimate):
    trial = _trial(base_estimate, 1, 12.0)
    new_path = (("input_mode", "line"), ("dsp", "none"), ("monitor_gain", "routed"))
    next_trial = _trial(base_estimate, 2, 12.0)
    next_trial = replace(next_trial, context=replace(next_trial.context, path=new_path))
    assert _summarize((trial, next_trial)).reasons == ("loopback_path_mismatch",)
    changed = replace(_context(), path=new_path)
    assert check_calibration_compatibility(
        _summarize((trial,)), base_estimate, changed
    ).path_difference


def test_legacy_rejects_missing_gains_even_on_excluded_trials_and_unknown_version_is_invalid(
    base_estimate,
):
    trial = _trial(base_estimate, 1, 12.0)
    unknown = replace(trial.context, path=(("input_mode", "line"), ("dsp", "none")))
    excluded = replace(trial, context=unknown, acquisition_status="invalid")
    with pytest.raises(ValueError, match="legacy path"):
        _summarize((excluded,), path_policy_version=LEGACY_PATH_POLICY)
    with pytest.raises(ValueError, match="unsupported path_policy_version"):
        _summarize((), path_policy_version="unknown")


def test_acoustic_search_range_may_differ_without_invalidating_hardware_reference(base_estimate):
    result = _summarize(_trials(base_estimate, (12.0,) * 5))
    acoustic = replace(
        _estimate(base_estimate, 20),
        config=DelayConfig(search_start_s=15 / 1024, search_stop_s=25 / 1024),
        search_start_lag_samples=15.0,
        search_stop_lag_samples=25.0,
    )
    compatibility = check_calibration_compatibility(result, acoustic, _context())
    assert compatibility.can_apply is True
    assert acoustic.config != result.trials[0].estimate.config


def test_accepted_reference_remains_provisional_and_retains_source_history(base_estimate):
    trials = _trials(base_estimate, (12.0,) * 5)
    result = _summarize(trials)
    compatibility = check_calibration_compatibility(
        result, _estimate(base_estimate, 20), _context()
    )
    assert compatibility.can_apply is True
    assert result.provisional is True
    assert tuple(trial.trial_id for trial in result.trials) == tuple(
        trial.trial_id for trial in trials
    )
    assert all(trial.estimate.source is base_estimate.source for trial in result.trials)
    assert compatibility.notices
    with pytest.raises(FrozenInstanceError):
        result.version = 2


@pytest.mark.parametrize("count,stable", [(4, False), (5, True), (6, True)])
def test_stability_requires_five_valid_trials_even_when_all_values_are_equal(
    base_estimate, count, stable
):
    result = _summarize(_trials(base_estimate, (12.25,) * count))
    assert result.valid_count == count
    assert result.stable is stable
    assert result.can_reference is True
    assert result.provisional is True


@pytest.mark.parametrize("maximum,stable", [(0.1, True), (np.nextafter(0.1, np.inf), False)])
def test_stability_limit_is_inclusive_without_hidden_tolerance(base_estimate, maximum, stable):
    result = _summarize(_trials(base_estimate, (0.0, 0.025, 0.05, 0.075, float(maximum))))
    assert result.range_samples == maximum
    assert result.stable is stable
    assert result.can_reference is stable


def test_invalid_unknown_and_failed_trials_are_retained_with_reasons(base_estimate):
    good = _trials(base_estimate, (12.0,) * 5)
    invalid = replace(_trial(base_estimate, 5, 100.0), acquisition_status="invalid")
    unknown = replace(_trial(base_estimate, 6, 200.0), acquisition_status="unknown")
    unsuccessful = replace(
        base_estimate,
        status="zero_search_signal",
        lag_samples=None,
        delay_s=None,
        integer_lag_samples=None,
        fractional_offset_samples=None,
        peak_value=None,
        reason="synthetic failed estimate",
    )
    failed = replace(_trial(base_estimate, 7, 300.0), estimate=unsuccessful)
    result = _summarize((*good, invalid, unknown, failed))

    assert len(result.trials) == 8
    assert result.valid_count == 5
    assert result.median_samples == 12.0
    assert result.range_samples == 0.0
    assert result.stable is True
    reasons = {item.trial_id: item.reasons for item in result.exclusions}
    assert "acquisition_invalid" in reasons[invalid.trial_id]
    assert "acquisition_unknown" in reasons[unknown.trial_id]
    assert "delay_estimation_failed:zero_search_signal" in reasons[failed.trial_id]
    assert result.included_trial_ids == tuple(trial.trial_id for trial in good)


def test_caller_rejection_is_explicit_in_history(base_estimate):
    rejected = replace(
        _trial(base_estimate, 5, 12.0), rejection_reasons=("declared acquisition discontinuity",)
    )
    result = _summarize((*_trials(base_estimate, (12.0,) * 5), rejected))
    assert result.valid_count == 5
    assert result.trials[-1] is rejected
    assert "declared acquisition discontinuity" in result.exclusions[0].reasons


@pytest.mark.parametrize("peak", [10 ** (-0.1 / 20), -(10 ** (-0.1 / 20)), 1.2])
def test_clipping_candidate_is_excluded_without_discarding_raw_recording(base_estimate, peak):
    recording = base_estimate.source.recording.copy()
    recording[0] = peak
    recording.flags.writeable = False
    source = replace(base_estimate.source, recording=recording)
    clipped = replace(
        _trial(base_estimate, 5, 12.0), estimate=replace(base_estimate, source=source)
    )
    result = _summarize((*_trials(base_estimate, (12.0,) * 5), clipped))
    assert result.valid_count == 5
    assert result.trials[-1].estimate.source.recording[0] == peak
    assert "clipping_candidate" in result.exclusions[0].reasons


def test_recording_below_clip_candidate_threshold_is_not_globally_snr_gated(base_estimate):
    recording = np.full_like(base_estimate.source.recording, 10 ** (-0.1 / 20) - 1e-4)
    source = replace(base_estimate.source, recording=recording)
    trial = replace(_trial(base_estimate, 0, 12.0), estimate=replace(base_estimate, source=source))
    result = _summarize((trial,))
    assert result.valid_count == 1
    assert result.exclusions == ()
    assert result.can_reference is True


def test_no_valid_trials_never_returns_successful_zero_delay(base_estimate):
    trials = tuple(
        replace(trial, acquisition_status="unknown")
        for trial in _trials(base_estimate, (12.0,) * 5)
    )
    result = _summarize(trials)
    assert result.status == "no_valid_trials"
    assert result.valid_count == 0
    assert result.median_samples is None
    assert result.delay_s is None
    assert result.sample_std_samples is None
    assert result.can_reference is False
    compatibility = check_calibration_compatibility(
        result, _estimate(base_estimate, 20), _context()
    )
    assert compatibility.can_apply is False


def test_empty_history_has_no_reference_value():
    result = _summarize(())
    assert result.status == "no_valid_trials"
    assert result.trials == ()
    assert result.valid_count == 0
    assert result.median_samples is None
    assert result.delay_s is None
    assert result.minimum_samples is None
    assert result.maximum_samples is None
    assert result.range_samples is None
    assert result.mad_samples is None
    assert result.sample_std_samples is None
    assert result.can_reference is False


def test_unsuccessful_acoustic_peak_cannot_receive_calibration(base_estimate):
    result = _summarize(_trials(base_estimate, (12.0,) * 5))
    acoustic = replace(
        base_estimate,
        status="search_boundary",
        lag_samples=None,
        delay_s=None,
        fractional_offset_samples=None,
        peak_value=None,
        reason="synthetic boundary failure",
    )
    compatibility = check_calibration_compatibility(result, acoustic, _context())
    assert compatibility.can_apply is False
    assert compatibility.reasons


def test_repeated_trial_identifier_is_rejected(base_estimate):
    trials = _trials(base_estimate, (12.0,) * 5)
    with pytest.raises(ValueError, match="trial"):
        _summarize((*trials, trials[0]))


def test_reusing_one_stream_cannot_establish_restart_stability(base_estimate):
    trials = tuple(
        replace(trial, context=replace(trial.context, stream_id="same-stream"))
        for trial in _trials(base_estimate, (12.0,) * 5)
    )
    result = _summarize(trials)
    assert len(result.trials) == 5
    assert result.status == "incompatible"
    assert result.stable is False
    assert result.can_reference is False
    assert result.reasons


def test_acoustic_stream_must_not_reuse_electrical_trial_identity(base_estimate):
    trials = _trials(base_estimate, (12.0,) * 5)
    result = _summarize(trials)
    compatibility = check_calibration_compatibility(
        result, _estimate(base_estimate, 20), trials[0].context
    )
    assert compatibility.can_apply is False
    assert compatibility.reasons


@pytest.mark.parametrize("kind", ["block", "configuration", "path", "electrical_search"])
def test_mixed_valid_group_is_incompatible_without_silent_outlier_exclusion(base_estimate, kind):
    trials = list(_trials(base_estimate, (12.0,) * 5))
    last = trials[-1]
    if kind == "block":
        last = replace(last, context=replace(last.context, block_id="different-block"))
    elif kind == "configuration":
        last = replace(
            last,
            context=replace(
                last.context,
                configuration=_change_snapshot(last.context.configuration, "buffer", "256 frames"),
            ),
        )
    elif kind == "path":
        last = replace(
            last,
            context=replace(
                last.context, path=_change_snapshot(last.context.path, "dsp", "filter")
            ),
        )
    else:
        last = replace(last, estimate=replace(last.estimate, config=DelayConfig(search_stop_s=0.5)))
    trials[-1] = last
    result = _summarize(tuple(trials))
    assert result.status == "incompatible"
    assert result.valid_count == 5
    assert result.exclusions == ()
    assert len(result.trials) == 5
    assert result.can_reference is False


def _different_analysis(base: PeakDelayEstimate, kind: str) -> PeakDelayEstimate:
    design = base.source.design
    if kind == "method":
        return replace(base, method_version="different-estimator-version")
    if kind == "excitation":
        values = design.excitation.copy()
        values[10] = np.nextafter(values[10], np.inf)
        design = replace(design, excitation=values)
    elif kind == "inverse_coefficients":
        values = design.coefficients.copy()
        values[10] = np.nextafter(values[10], np.inf)
        design = replace(design, coefficients=values)
    elif kind == "design_length":
        design = replace(design, fft_length=design.fft_length * 2)
    elif kind == "known_offset":
        design = replace(design, offset_samples=design.offset_samples + 1)
    elif kind == "analysis_band":
        measurement = replace(design.measurement_config, passband_stop_hz=399)
        design = replace(design, measurement_config=measurement)
    elif kind == "regularization":
        inverse = replace(design.inverse_config, regularization_alpha=2e-8)
        design = replace(design, inverse_config=inverse)
    elif kind == "sample_rate":
        measurement = replace(design.measurement_config, sample_rate_hz=2048)
        design = replace(design, measurement_config=measurement)
    else:
        raise AssertionError(kind)
    source = replace(base.source, design=design)
    return replace(base, source=source, delay_s=base.lag_samples / source.sample_rate_hz)


@pytest.mark.parametrize(
    "kind",
    [
        "method",
        "excitation",
        "inverse_coefficients",
        "design_length",
        "known_offset",
        "analysis_band",
        "regularization",
        "sample_rate",
    ],
)
def test_changed_analysis_or_actual_coefficients_prevents_reuse(base_estimate, kind):
    result = _summarize(_trials(base_estimate, (12.0,) * 5))
    acoustic = _different_analysis(_estimate(base_estimate, 20), kind)
    compatibility = check_calibration_compatibility(result, acoustic, _context())
    assert compatibility.can_apply is False
    assert compatibility.reasons


def test_equal_array_copies_and_different_resource_budget_remain_compatible(base_estimate):
    result = _summarize(_trials(base_estimate, (12.0,) * 5))
    original = base_estimate.source.design
    copied = replace(
        original,
        excitation=original.excitation.copy(),
        coefficients=original.coefficients.copy(),
        inverse_config=replace(original.inverse_config, memory_budget_bytes=8 * 2**30),
    )
    source = replace(base_estimate.source, design=copied)
    acoustic = replace(_estimate(base_estimate, 20), source=source)
    compatibility = check_calibration_compatibility(result, acoustic, _context())
    assert compatibility.can_apply is True


def test_snapshot_order_is_canonical_and_missing_conditions_are_rejected():
    context = _context()
    reordered = replace(
        context,
        configuration=tuple(reversed(context.configuration)),
        path=tuple(reversed(context.path)),
    )
    assert context == reordered
    with pytest.raises(ValueError, match="missing|required"):
        replace(
            context,
            configuration=tuple(pair for pair in context.configuration if pair[0] != "clock"),
        )
    with pytest.raises(ValueError, match="duplicate"):
        replace(context, path=(*context.path, context.path[0]))


def test_invalid_attempt_with_different_context_does_not_invalidate_valid_reattempts(base_estimate):
    invalid = replace(
        _trial(base_estimate, 5, 100.0),
        context=replace(_context("failed-stream"), block_id="previous-failed-context"),
        acquisition_status="invalid",
    )
    result = _summarize((*_trials(base_estimate, (12.0,) * 5), invalid))
    assert result.status == "stable_provisional"
    assert len(result.trials) == 6
    assert result.valid_count == 5
    assert result.exclusions[0].trial_id == invalid.trial_id


def test_new_calibration_version_does_not_rewrite_old_reference(base_estimate):
    original_trials = _trials(base_estimate, (12.0,) * 5)
    original = _summarize(original_trials)
    updated = summarize_loopback(
        _trials(base_estimate, (12.25,) * 5),
        calibration_id=original.calibration_id,
        version=2,
    )
    assert original.version == 1
    assert original.median_samples == 12.0
    assert original.trials[0] is original_trials[0]
    assert updated.version == 2
    assert updated.median_samples == 12.25
    assert original.provisional and updated.provisional


@pytest.mark.parametrize("value", [np.nan, np.inf, -np.inf])
def test_claimed_success_with_nonfinite_delay_is_retained_but_not_adopted(base_estimate, value):
    invalid = replace(base_estimate, lag_samples=value, delay_s=value)
    trial = replace(_trial(base_estimate, 0, 12.0), estimate=invalid)
    result = _summarize((trial,))
    assert result.valid_count == 0
    assert result.can_reference is False
    assert result.trials[0] is trial
    assert "invalid_delay_estimate" in result.exclusions[0].reasons


def test_nonfinite_raw_recording_is_retained_but_not_adopted(base_estimate):
    recording = base_estimate.source.recording.copy()
    recording[0] = np.nan
    source = replace(base_estimate.source, recording=recording)
    trial = replace(_trial(base_estimate, 0, 12.0), estimate=replace(base_estimate, source=source))
    result = _summarize((trial,))
    assert result.valid_count == 0
    assert result.can_reference is False
    assert np.isnan(result.trials[0].estimate.source.recording[0])
    assert "invalid_recording" in result.exclusions[0].reasons
