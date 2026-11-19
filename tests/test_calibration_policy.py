"""D044の候補判定を、全組合せの独立な集合探索と既知の履歴で確認する。

実際の小さなIRを持つ既存fixtureへ既知ラグを注入し、推定器の精度とは
分離する。入力順は宣言された取得順。機器の実同期・将来の変動率は検証しない。
"""

import importlib.util
import itertools
import math
import random
import statistics
import subprocess
import sys
from dataclasses import FrozenInstanceError, replace
from pathlib import Path

import numpy as np
import pytest

from pyrir.calibration import check_calibration_compatibility, summarize_loopback
from pyrir.calibration_policy import BoundedCalibrationAssessment, assess_bounded_loopback
from pyrir.config import CalibrationConfig, DelayConfig
from pyrir.correction import CorrectionError, apply_delay_correction
from pyrir.storage import save_bundle
from pyrir.windowing import prepare_impulse_response

_SPEC = importlib.util.spec_from_file_location(
    "_bounded_calibration_test_helpers", Path(__file__).with_name("test_calibration.py")
)
_HELPERS = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_HELPERS)


@pytest.fixture(scope="module")
def base_estimate():
    # 同じ製品IR・取得文脈を再利用し、新しい判定だけを独立に検証する。
    return _HELPERS.base_estimate.__wrapped__()


def _trials(base, values):
    return _HELPERS._trials(base, tuple(float(value) for value in values))


def _assess(trials):
    return assess_bounded_loopback(trials, calibration_id="bounded-test", version=1)


def _no_candidate(result):
    assert result.representative_samples is None
    assert result.representative_delay_s is None
    assert result.representative_range_samples is None
    assert result.representative_trial_ids == ()
    assert result.nonrepresentative_trial_ids == ()


def _maximum_subsets(values):
    """整列窓を使わず、全1023部分集合から最大所属集合を求める。"""
    for count in range(len(values), 0, -1):
        groups = tuple(
            indices
            for indices in itertools.combinations(range(len(values)), count)
            if max(values[i] for i in indices) - min(values[i] for i in indices) <= 0.1
        )
        if groups:
            return groups
    raise AssertionError("nonempty input expected")


@pytest.mark.parametrize("maximum", [np.nextafter(0.1, -np.inf), 0.1])
def test_five_stable_trials_preserve_strict_statistics_and_all_ids(base_estimate, maximum):
    trials = _trials(base_estimate, (0, 0.025, 0.05, 0.075, maximum))
    result = _assess(trials)
    assert isinstance(result, BoundedCalibrationAssessment)
    assert result.method_version == "bounded-representative-v1"
    assert result.status == "stable_provisional"
    assert result.calibration.status == "stable_provisional"
    assert result.calibration.trials == trials
    assert result.calibration.config.repetitions == 5
    assert result.representative_trial_ids == tuple(t.trial_id for t in trials)
    assert result.nonrepresentative_trial_ids == ()
    assert result.representative_samples == result.calibration.median_samples == 0.05
    assert result.representative_delay_s == 0.05 / base_estimate.source.sample_rate_hz
    assert result.representative_range_samples == maximum
    assert result.additional_trials == 0
    assert result.reasons == ()
    assert isinstance(result.notices, tuple) and result.notices


def test_five_just_above_width_require_exactly_five_more_without_candidate(base_estimate):
    maximum = float(np.nextafter(0.1, np.inf))
    trials = _trials(base_estimate, (0, 0, 0, 0, maximum))
    result = _assess(trials)
    assert result.status == "additional_trials_required"
    assert result.calibration.status == "unstable"
    assert result.additional_trials == 5
    assert result.calibration.valid_count == 5
    _no_candidate(result)


@pytest.mark.parametrize(
    "values,observed_range",
    [
        (
            (
                1623.4883199767182,
                1622.4883160911959,
                1623.4883153817807,
                1623.4883226925213,
                1623.4883187964967,
            ),
            1.0000066013253672,
        ),
        (
            (
                1622.488325518927,
                1623.4883267764078,
                1623.4883255532404,
                1623.4883221962934,
                1623.4883211045467,
            ),
            1.0000012574807897,
        ),
    ],
    ids=["calibration03", "calibration04"],
)
def test_observed_five_lag_groups_remain_strictly_unstable(base_estimate, values, observed_range):
    # docs/research/p5-4-school-calibration-{03,04}-session.jsonのラグのみ。
    # 別blockの群を合算せず、合成IR容器上の判定回帰として個別に評価する。
    # 元録音を再解析したり、実機校正の代表候補を作ったりする検査ではない。
    result = _assess(_trials(base_estimate, values))
    assert result.status == "additional_trials_required"
    assert result.additional_trials == 5
    assert result.calibration.status == "unstable"
    assert result.calibration.range_samples == observed_range
    assert result.initial_range_samples == observed_range
    assert result.calibration.can_reference is False
    assert result.calibration.valid_count == 5
    _no_candidate(result)


@pytest.mark.parametrize("positions", [(0,), (4,), (0, 9), (2, 7)])
def test_isolated_deviations_including_edges_can_form_candidate(base_estimate, positions):
    values = [0.0] * 10
    for index in positions:
        values[index] = -1.0 if index % 2 == 0 else 1.0
    trials = _trials(base_estimate, values)
    result = _assess(trials)
    assert result.status == "representative_candidate"
    assert result.representative_samples == result.representative_delay_s == 0.0
    assert result.representative_range_samples == 0.0
    assert result.representative_trial_ids == tuple(
        trial.trial_id for i, trial in enumerate(trials) if i not in positions
    )
    assert result.nonrepresentative_trial_ids == tuple(trials[i].trial_id for i in positions)
    assert result.additional_trials == 0
    assert result.calibration.trials == trials
    assert result.calibration.valid_count == 10
    assert result.calibration.config.repetitions == 10
    assert result.calibration.exclusions == ()
    assert result.calibration.range_samples == max(values) - min(values)
    assert result.calibration.status == "unstable"
    assert result.calibration.stable is False
    assert result.calibration.can_reference is False


@pytest.mark.parametrize("positions", [(0, 1), (3, 4), (4, 5)])
def test_adjacent_minority_observations_are_not_treated_as_isolated(base_estimate, positions):
    values = [0.0] * 10
    for index in positions:
        values[index] = 1.0
    result = _assess(_trials(base_estimate, values))
    assert result.status == "rejected"
    assert "consecutive_deviations" in result.reasons
    assert result.additional_trials == 0
    _no_candidate(result)


@pytest.mark.parametrize("tail", [(0.0,) * 5, (1.0, 0.0, 0.0, 0.0, 0.0), (1.0,) * 5])
def test_ten_trials_after_initial_stability_do_not_claim_the_bounded_protocol(base_estimate, tail):
    result = _assess(_trials(base_estimate, (0.0,) * 5 + tail))
    assert result.status == "rejected"
    assert "initial_group_already_stable" in result.reasons
    assert result.additional_trials == 0
    _no_candidate(result)


@pytest.mark.parametrize(
    "values",
    [
        tuple(float(i) for i in range(10)),
        (1, 0, 1, 0, 1, 0, 1, 0, 1, 0),
        (1, 0, 0, 0, 0, 1, 0, 0, 1, 0),
    ],
)
def test_no_dominant_group_five_five_and_seven_three_are_rejected(base_estimate, values):
    result = _assess(_trials(base_estimate, values))
    assert result.status == "rejected"
    assert result.reasons
    assert result.calibration.valid_count == 10
    assert result.additional_trials == 0
    _no_candidate(result)


def test_overlapping_equal_maximal_sets_are_ambiguous_not_arbitrarily_tiebroken(base_estimate):
    # 7 central values plus either endpoint form different sets of 8; both fit.
    values = (1.0, *((0.0625,) * 7), 0.0, 0.125)
    groups = _maximum_subsets(values)
    assert len(groups) == 2 and all(len(group) == 8 for group in groups)
    result = _assess(_trials(base_estimate, values))
    assert result.status == "rejected"
    assert "ambiguous_dominant_group" in result.reasons
    _no_candidate(result)


@pytest.mark.parametrize(
    "endpoint,accepted",
    [(np.nextafter(0.1, -np.inf), True), (0.1, True), (np.nextafter(0.1, np.inf), False)],
)
def test_dominant_width_boundary_has_no_hidden_rounding(base_estimate, endpoint, accepted):
    values = (1.0, 0, 0, 0, 0, 0, 0, 1.0, 0, float(endpoint))
    result = _assess(_trials(base_estimate, values))
    assert (result.status == "representative_candidate") is accepted
    if accepted:
        assert result.representative_range_samples == endpoint
        assert len(result.representative_trial_ids) == 8
    else:
        _no_candidate(result)


@pytest.mark.parametrize("sign", [-1.0, 1.0])
@pytest.mark.parametrize(
    "deviation,accepted",
    [
        (np.nextafter(0.9, -np.inf), False),
        (0.9, True),
        (np.nextafter(0.9, np.inf), True),
        (np.nextafter(1.1, -np.inf), True),
        (1.1, True),
        (np.nextafter(1.1, np.inf), False),
        (0.5, False),
        (2.0, False),
    ],
)
def test_integer_neighborhood_bounds_are_inclusive_without_tolerance(
    base_estimate, sign, deviation, accepted
):
    result = _assess(_trials(base_estimate, (sign * float(deviation), *((0.0,) * 9))))
    assert (result.status == "representative_candidate") is accepted
    assert result.additional_trials == 0
    if not accepted:
        _no_candidate(result)


def test_public_selection_matches_exhaustive_subset_oracle(base_estimate):
    rng = random.Random(20261119)
    for _ in range(24):
        values = [rng.choice((0.0, 0.03125, 0.0625)) for _ in range(8)]
        values += [rng.choice((-1.0, 1.0)), rng.choice((-1.0, 1.0))]
        rng.shuffle(values)
        groups = _maximum_subsets(values)
        accepted = max(values[:5]) - min(values[:5]) > 0.1 and len(groups) == 1
        chosen = groups[0]
        other = tuple(i for i in range(10) if i not in chosen)
        center = statistics.median(values[i] for i in chosen)
        accepted = accepted and len(chosen) >= 8
        accepted = accepted and all(0.9 <= abs(values[i] - center) <= 1.1 for i in other)
        accepted = accepted and not any(i + 1 in other for i in other)
        trials = _trials(base_estimate, values)
        result = _assess(trials)
        assert (result.status == "representative_candidate") is accepted
        if accepted:
            assert result.representative_trial_ids == tuple(trials[i].trial_id for i in chosen)
            assert result.nonrepresentative_trial_ids == tuple(trials[i].trial_id for i in other)
            assert result.representative_samples == center
        else:
            _no_candidate(result)


@pytest.mark.parametrize("count", [0, 1, 4, 6, 8, 9, 11, 15])
def test_only_complete_five_or_ten_counts_are_evaluated(base_estimate, count):
    with pytest.raises(ValueError, match="5.*10"):
        _assess(_trials(base_estimate, (0.0,) * count))


def test_long_generator_is_consumed_at_most_eleven_times(base_estimate):
    consumed = []

    def stream():
        for index in range(11):
            consumed.append(index)
            yield _HELPERS._trial(base_estimate, index, 0.0)
        raise AssertionError("assessment must not request the twelfth trial")

    with pytest.raises(ValueError, match="5.*10"):
        _assess(stream())
    assert consumed == list(range(11))


@pytest.mark.parametrize("count", [5, 10])
@pytest.mark.parametrize("kind", ["invalid", "unknown", "rejected", "failed_peak", "nonfinite"])
def test_ineligible_trial_cannot_be_removed_or_replaced_to_rescue_group(base_estimate, count, kind):
    trials = list(_trials(base_estimate, (1.0, *((0.0,) * (count - 1)))))
    last = trials[-1]
    if kind in ("invalid", "unknown"):
        last = replace(last, acquisition_status=kind)
    elif kind == "rejected":
        last = replace(last, rejection_reasons=("declared missing samples",))
    elif kind == "failed_peak":
        last = replace(last, estimate=replace(last.estimate, status="search_boundary"))
    else:
        last = replace(
            last, estimate=replace(last.estimate, lag_samples=math.nan, delay_s=math.nan)
        )
    trials[-1] = last
    result = _assess(trials)
    assert result.status == "rejected"
    assert len(result.calibration.trials) == count
    assert result.calibration.exclusions
    assert result.calibration.trials[-1] is last
    assert result.additional_trials == 0
    _no_candidate(result)


@pytest.mark.parametrize("peak", [10 ** (-0.1 / 20), -(10 ** (-0.1 / 20)), 1.2, math.nan])
def test_clipped_or_nonfinite_raw_input_is_not_a_representative_mode(base_estimate, peak):
    trials = list(_trials(base_estimate, (1.0, *((0.0,) * 9))))
    recording = trials[-1].estimate.source.recording.copy()
    recording[0] = peak
    source = replace(trials[-1].estimate.source, recording=recording)
    trials[-1] = replace(trials[-1], estimate=replace(trials[-1].estimate, source=source))
    result = _assess(trials)
    assert result.status == "rejected"
    assert result.additional_trials == 0
    assert result.calibration.exclusions
    _no_candidate(result)


@pytest.mark.parametrize("kind", ["block", "configuration", "path", "stream", "search"])
def test_incompatible_context_cannot_form_a_candidate(base_estimate, kind):
    trials = list(_trials(base_estimate, (1.0, *((0.0,) * 9))))
    last = trials[-1]
    if kind == "block":
        last = replace(last, context=replace(last.context, block_id="different-block"))
    elif kind == "configuration":
        last = replace(
            last,
            context=replace(
                last.context,
                configuration=_HELPERS._change_snapshot(
                    last.context.configuration, "buffer", "other"
                ),
            ),
        )
    elif kind == "path":
        last = replace(
            last,
            context=replace(
                last.context,
                path=_HELPERS._change_snapshot(last.context.path, "input_gain", "6 dB"),
            ),
        )
    elif kind == "stream":
        last = replace(last, context=replace(last.context, stream_id=trials[0].context.stream_id))
    else:
        last = replace(last, estimate=replace(last.estimate, config=DelayConfig(search_stop_s=0.5)))
    trials[-1] = last
    result = _assess(trials)
    assert result.status == "rejected"
    assert result.calibration.status == "incompatible"
    assert result.calibration.valid_count == 10
    assert result.calibration.exclusions == ()
    assert result.additional_trials == 0
    _no_candidate(result)


@pytest.mark.parametrize("kind", ["method", "excitation", "inverse_coefficients", "regularization"])
def test_different_actual_signal_or_inverse_analysis_is_not_clustered(base_estimate, kind):
    trials = list(_trials(base_estimate, (1.0, *((0.0,) * 9))))
    trials[-1] = replace(
        trials[-1], estimate=_HELPERS._different_analysis(trials[-1].estimate, kind)
    )
    result = _assess(trials)
    assert result.status == "rejected"
    assert result.calibration.status == "incompatible"
    _no_candidate(result)


def test_duplicate_trial_id_is_rejected_before_selection(base_estimate):
    trials = list(_trials(base_estimate, (1.0, *((0.0,) * 9))))
    trials[-1] = replace(trials[-1], trial_id=trials[0].trial_id)
    with pytest.raises(ValueError, match="trial"):
        _assess(trials)


def test_assessment_is_immutable_and_does_not_change_or_authorize_source(base_estimate, tmp_path):
    trials = _trials(base_estimate, (1.0, *((0.0,) * 9)))
    before = tuple(trial.estimate.source.recording.tobytes() for trial in trials)
    result = _assess(iter(trials))
    strict = summarize_loopback(
        trials, calibration_id="bounded-test", version=1, config=CalibrationConfig(repetitions=10)
    )
    assert result.calibration == strict
    assert result.calibration.exclusions == ()
    assert result.calibration.included_trial_ids == tuple(trial.trial_id for trial in trials)
    assert tuple(trial.estimate.source.recording.tobytes() for trial in trials) == before
    with pytest.raises(FrozenInstanceError):
        result.status = "stable_provisional"
    acoustic = _HELPERS._estimate(base_estimate, 20.0)
    context = _HELPERS._context()
    assert not check_calibration_compatibility(result.calibration, acoustic, context).can_apply
    view = prepare_impulse_response(acoustic.source)
    with pytest.raises(CorrectionError):
        apply_delay_correction(view, acoustic, result.calibration, context)
    with pytest.raises(TypeError):
        apply_delay_correction(view, acoustic, result, context)
    with pytest.raises(TypeError, match="unsupported"):
        save_bundle(tmp_path / "not-a-stored-calibration", (result,))


def test_import_does_not_initialize_audio_backend():
    completed = subprocess.run(
        [
            sys.executable,
            "-I",
            "-c",
            "import sys; import pyrir.calibration_policy; "
            "assert 'sounddevice' not in sys.modules; "
            "assert 'pyrir.acquisition' not in sys.modules",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
