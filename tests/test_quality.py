"""固定診断を既知の数列・閾値両側・保存値の照合で検証する。実機試験ではない。"""

import json
import math
from copy import deepcopy
from dataclasses import replace

import numpy as np
import pytest

from pyrir._storage_models import unknown_acquisition
from pyrir.config import MeasurementConfig
from pyrir.quality import QUALITY_WARNING_CODES, assess_recording_quality, validate_quality_report
from pyrir.storage import Recording, StoredExcitation


def recording(values=None, *, dtype=np.float64, pre=0.5, post=0.5, fs=8):
    # 8 Hzの小さい配列を使い、0.5秒が4標本になる期待値を手で照合する。
    config = MeasurementConfig(
        sample_rate_hz=fs,
        start_frequency_hz=fs / 32,
        passband_start_hz=fs / 16,
        passband_stop_hz=fs * 3 / 8,
        stop_frequency_hz=fs * 7 / 16,
        sweep_duration_s=max(0.5, 2 / fs),
        pre_silence_s=pre,
        post_silence_s=post,
        fade_in_s=0,
        fade_out_s=0,
    )
    counts = config.sample_counts()
    x = np.zeros(counts.total_samples, dtype=np.float32)
    x[counts.pre_silence_samples : counts.pre_silence_samples + counts.sweep_samples] = 0.125
    y = np.full(x.size, 0.25, dtype=dtype) if values is None else np.array(values, dtype=dtype)
    acq = unknown_acquisition()
    acq.update(status="valid", completion="complete", expected_samples=x.size)
    return Recording(y, fs, StoredExcitation(x, config), acquisition=acq)


def codes(report):
    return {item["code"] for item in report["warnings"]}


def test_known_window_mean_rms_peak_and_ratio_include_dc_and_zeros():
    raw = recording([0, 0.25, 0, 0.25, 0, 0.5, -0.5, 0, -0.5, 0.5, -0.5, 0.5])
    x_before, y_before = raw.excitation.samples.tobytes(), raw.samples.tobytes()
    report = assess_recording_quality(raw)
    pre, tail = report["windows"]["pre"], report["windows"]["tail"]
    assert (pre["start_sample"], pre["stop_sample"]) == (0, 4)
    assert (tail["start_sample"], tail["stop_sample"]) == (8, 12)
    assert pre["mean_fs"] == 0.125
    assert pre["levels"]["peak_fs"] == 0.25
    assert pre["levels"]["rms_fs"] == pytest.approx(math.sqrt(1 / 32), rel=1e-15)
    assert tail["mean_fs"] == 0.0
    assert tail["levels"]["rms_fs"] == 0.5
    assert report["tail"]["rms_ratio"] == pytest.approx(math.sqrt(8), rel=1e-15)
    assert report["tail"]["level_difference_db"] == pytest.approx(10 * math.log10(8))
    assert report["dc"]["candidate"] and report["tail"]["elevated"]
    assert report["source"] == {"field": "samples", "dtype": "float64"}
    assert raw.samples.tobytes() == y_before and raw.excitation.samples.tobytes() == x_before
    assert raw.acquisition["status"] == "valid"
    validate_quality_report(json.loads(json.dumps(report, allow_nan=False)), raw)


@pytest.mark.parametrize("dtype", [np.float32, np.float64])
def test_clipping_threshold_adjacency_exact_runs_and_sign(dtype):
    boundary = dtype(10 ** (-0.1 / 20))
    below = np.nextafter(boundary, dtype(0), dtype=dtype)
    raw = recording(
        [0, -boundary, boundary, below, 1, -1.25, 0, -boundary, 0, 0, 0, 0], dtype=dtype
    )
    report = assess_recording_quality(raw)
    event = report["clipping"]
    assert event["state"] == "available"
    assert event["threshold_fs"] == float(boundary)
    assert event["comparison_dtype"] == np.dtype(dtype).name
    assert event["count"] == 5 and event["longest_run"] == 2
    assert event["first_index"] == 1 and event["first_sign"] == "negative"
    assert report["over_range"]["count"] == report["over_range"]["longest_run"] == 1
    assert report["over_range"]["first_index"] == 5
    assert "input_out_of_range" in codes(report)
    assert "input_clipping_candidate" not in codes(report)


def test_zero_hits_and_boundary_one_do_not_mean_clipping_is_absent_in_hardware():
    report = assess_recording_quality(recording([1, -1] + [0] * 10))
    assert report["over_range"]["count"] == 0
    assert report["over_range"]["longest_run"] == 0
    assert report["over_range"]["first_index"] is None
    assert report["over_range"]["first_sign"] is None
    assert report["clipping"]["first_sign"] == "positive"
    assert not any("pass" in k or "measurement_valid" in k for k in report)


@pytest.mark.parametrize(
    "mean,candidate", [(np.nextafter(0.001, 0), False), (0.001, True), (-0.001, True)]
)
def test_dc_threshold_is_inclusive_and_signed(mean, candidate):
    report = assess_recording_quality(recording([mean] * 4 + [0.25] * 4 + [0] * 4))
    assert report["windows"]["pre"]["mean_fs"] == mean
    assert report["dc"]["candidate"] is candidate
    assert ("pre_mean_bias_candidate" in codes(report)) is candidate


@pytest.mark.parametrize(
    "ratio,elevated", [(np.nextafter(math.sqrt(2), 0), False), (math.sqrt(2), True), (2.0, True)]
)
def test_tail_threshold_is_inclusive_and_does_not_subtract_noise(ratio, elevated):
    report = assess_recording_quality(recording([0.25] * 8 + [0.25 * ratio] * 4))
    assert report["tail"]["elevated"] is elevated
    assert report["tail"]["rms_ratio"] == ratio
    assert ("recording_tail_level_elevated" in codes(report)) is elevated


@pytest.mark.parametrize(
    "pre,tail,state,elevated,ratio,warning",
    [
        (0, 0, "both_zero", None, None, False),
        (0, 0.25, "zero_reference", None, None, True),
        (0.25, 0, "zero_tail", False, 0, False),
    ],
)
def test_zero_reference_states_never_emit_infinite_ratio(
    pre, tail, state, elevated, ratio, warning
):
    report = assess_recording_quality(recording([pre] * 4 + [0.25] * 4 + [tail] * 4))
    assert report["tail"]["state"] == state
    assert report["tail"]["elevated"] is elevated
    assert report["tail"]["rms_ratio"] == ratio
    assert report["tail"]["level_difference_db"] is None
    assert ("recording_tail_without_reference" in codes(report)) is warning
    json.dumps(report, allow_nan=False)


@pytest.mark.parametrize(
    "pre,post,label", [(0, 0.5, "pre"), (0.375, 0.5, "pre"), (0.5, 0, "tail"), (0.5, 0.375, "tail")]
)
def test_short_output_silence_is_not_extended_or_window_shifted(pre, post, label):
    raw = recording(pre=pre, post=post)
    report = assess_recording_quality(raw)
    window = report["windows"][label]
    assert window["state"] == "unavailable" and window["levels"] is None
    assert window["mean_fs"] is None
    assert f"{label}_window_unavailable" in codes(report)
    assert report["tail"]["state"] == "unavailable"
    assert report["windows"]["pre"]["stop_sample"] == 4
    assert report["windows"]["tail"]["stop_sample"] == raw.excitation.samples.size


@pytest.mark.parametrize("where,label", [(0, "pre"), (-1, "tail")])
def test_nonzero_actual_output_silence_disables_only_that_window(where, label):
    raw = recording()
    x = raw.excitation.samples.copy()
    x[where] = 1e-7
    raw = replace(raw, excitation=replace(raw.excitation, samples=x))
    report = assess_recording_quality(raw)
    assert report["windows"][label]["reasons"] == [f"planned_{label}_window_not_zero"]
    assert report["windows"]["tail" if label == "pre" else "pre"]["state"] == "available"


@pytest.mark.parametrize(
    "condition",
    [
        "unknown",
        "invalid",
        "partial",
        "length",
        "no_expected",
        "no_excitation",
        "wrong_fs",
        "wrong_counts",
        "wrong_x_length",
    ],
)
def test_inconsistent_or_unconfirmed_acquisition_disables_windows(condition):
    raw = recording()
    acq = deepcopy(raw.acquisition)
    if condition in ("unknown", "invalid"):
        acq["status"] = condition
    elif condition == "partial":
        acq["completion"] = "partial"
    elif condition == "length":
        raw = replace(raw, samples=raw.samples[:-1])
    elif condition == "no_expected":
        acq["expected_samples"] = None
    elif condition == "no_excitation":
        raw = replace(raw, excitation=None)
    elif condition == "wrong_fs":
        raw = replace(raw, sample_rate_hz=16)
    elif condition == "wrong_counts":
        counts = replace(raw.excitation.sample_counts, pre_silence_samples=5)
        raw = replace(raw, excitation=replace(raw.excitation, sample_counts=counts))
    elif condition == "wrong_x_length":
        raw = replace(raw, excitation=replace(raw.excitation, samples=raw.excitation.samples[:-1]))
    raw = replace(raw, acquisition=acq)
    report = assess_recording_quality(raw)
    assert all(w["state"] == "unavailable" for w in report["windows"].values())
    assert report["clipping"]["state"] == "available"
    assert report["tail"]["elevated"] is None
    validate_quality_report(report, raw)


@pytest.mark.parametrize(
    "values,state", [(None, "missing"), ([], "empty"), ([0, np.nan, np.inf, -np.inf], "nonfinite")]
)
def test_unavailable_events_do_not_summarize_finite_subset(values, state):
    raw = recording()
    raw = replace(raw, samples=None if values is None else np.array(values))
    report = assess_recording_quality(raw)
    assert report["input_levels"]["state"] == state
    for key in ("clipping", "over_range"):
        assert report[key]["state"] == state
        assert report[key]["count"] is None and report[key]["longest_run"] is None
    assert report["windows"]["pre"]["state"] == "unavailable"
    json.dumps(report, allow_nan=False)
    validate_quality_report(report, raw)


def test_acquired_source_is_used_instead_of_changed_analysis_samples():
    raw = recording()
    original = raw.samples.astype(np.float32)
    analyzed = replace(raw, samples=np.zeros(12), acquired_samples=original)
    report = assess_recording_quality(analyzed)
    assert report["source"] == {"field": "acquired_samples", "dtype": "float32"}
    assert report["input_levels"]["rms_fs"] == 0.25
    assert report["leading_zero_samples"] == 0


def test_leading_zeros_are_retained_in_observation_without_instrument_correction():
    raw = recording([0, -0.0, 0.25, 0.25] + [0.25] * 8)
    report = assess_recording_quality(raw)
    assert report["leading_zero_samples"] == 2
    assert report["windows"]["pre"]["mean_fs"] == 0.125
    assert report["windows"]["pre"]["levels"]["sample_count"] == 4
    assert report["windows"]["pre"]["levels"]["rms_fs"] == math.sqrt(1 / 32)


def test_subsample_window_rounds_half_up_or_stays_unavailable():
    report = assess_recording_quality(recording(fs=0.5, pre=2, post=2))
    assert report["definitions"]["window_samples"] == 0
    assert "window_rounds_to_zero" in report["windows"]["pre"]["reasons"]
    # fs=5の0.5秒は2.5標本なので3。偶数丸めの2ではない。
    report = assess_recording_quality(recording(fs=5, pre=1, post=1))
    assert report["definitions"]["window_samples"] == 3


@pytest.mark.parametrize(
    "pre,tail,ratio_state", [(1e-320, 1e308, "overflow"), (1e308, 1e-320, "underflow")]
)
def test_extreme_finite_ratio_is_recorded_without_infinity(pre, tail, ratio_state):
    report = assess_recording_quality(recording([pre] * 4 + [0.25] * 4 + [tail] * 4))
    assert report["tail"]["state"] == "evaluated"
    assert report["tail"]["ratio_state"] == ratio_state
    assert report["tail"]["rms_ratio"] is None
    assert math.isfinite(report["tail"]["level_difference_db"])
    assert math.isfinite(report["windows"]["pre"]["mean_fs"])
    json.dumps(report, allow_nan=False)
    validate_quality_report(report, recording([pre] * 4 + [0.25] * 4 + [tail] * 4))


def test_underflowed_nonzero_rms_does_not_become_zero_reference():
    tiny = np.nextafter(0.0, 1.0)
    raw = recording([tiny, 0, 0, 0] + [0.25] * 4 + [tiny] * 4)
    report = assess_recording_quality(raw)
    assert report["windows"]["pre"]["levels"]["rms_underflow"]
    assert report["tail"]["state"] == "evaluated"
    assert report["tail"]["rms_ratio"] == pytest.approx(2, rel=1e-12)
    assert report["tail"]["elevated"]
    json.dumps(report, allow_nan=False)


def test_no_warning_does_not_assert_unobserved_late_response_is_absent():
    # 配列末尾より後に到来する反射は今回の録音に入らない。この静かな末尾から
    # 完全収録を導くフィールド／成功判定が存在しないことを確認する。
    report = assess_recording_quality(recording([0.0001] * 4 + [0.25] * 4 + [0.0001] * 4))
    assert report["tail"]["state"] == "evaluated" and not report["tail"]["elevated"]
    assert report["warnings"] == []
    assert "complete" not in report["tail"] and "snr" not in report


@pytest.mark.parametrize(
    "mutation", ["count", "bounds", "peak", "threshold", "nan", "mean", "extra", "warning", "state"]
)
def test_validator_rejects_changes_to_metrics_metadata_and_decisions(mutation):
    raw = recording()
    report = assess_recording_quality(raw)
    if mutation == "count":
        report["clipping"]["count"] = 1
    elif mutation == "bounds":
        report["windows"]["pre"]["start_sample"] = 1
    elif mutation == "peak":
        report["input_levels"]["peak_fs"] += 1e-12
    elif mutation == "threshold":
        report["definitions"]["dc_threshold_fs"] *= 2
    elif mutation == "nan":
        report["windows"]["pre"]["mean_fs"] = math.nan
    elif mutation == "mean":
        report["windows"]["pre"]["mean_fs"] += 1e-6
    elif mutation == "extra":
        report["other"] = 1
    elif mutation == "warning":
        report["warnings"] = []
    elif mutation == "state":
        report["dc"]["candidate"] = False
    with pytest.raises(ValueError):
        validate_quality_report(report, raw)


def test_validator_preserves_consistent_dc_boundary_rounding():
    raw = recording([0.002, 0, 0.002, 0] + [0.25] * 8)
    report = assess_recording_quality(raw)
    assert report["dc"]["candidate"]
    report["windows"]["pre"]["mean_fs"] = np.nextafter(0.001, 0).item()
    report["dc"]["candidate"] = False
    report["warnings"] = [w for w in report["warnings"] if w["code"] != "pre_mean_bias_candidate"]
    validate_quality_report(report, raw)
    # 丸めは判定と通知の自己矛盾を許す理由にはしない。
    report["dc"]["candidate"] = True
    with pytest.raises(ValueError):
        validate_quality_report(report, raw)


def test_validator_preserves_consistent_rms_boundary_rounding():
    raw = recording([0.25] * 4 + [0.5] * 4 + [0.25 * math.sqrt(2)] * 4)
    report = assess_recording_quality(raw)
    assert report["tail"]["elevated"]
    tail = report["windows"]["tail"]["levels"]
    tail["rms_fs"] = np.nextafter(tail["rms_fs"], 0).item()
    report["tail"]["elevated"] = False
    report["tail"]["rms_ratio"] = tail["rms_fs"] / report["windows"]["pre"]["levels"]["rms_fs"]
    report["warnings"] = [
        w for w in report["warnings"] if w["code"] != "recording_tail_level_elevated"
    ]
    validate_quality_report(report, raw)


def test_warning_registry_matches_known_codes_and_rejects_nonrecording():
    with pytest.raises(TypeError):
        assess_recording_quality(np.zeros(12))
    with pytest.raises(ValueError):
        validate_quality_report(None, recording())
    assert len(QUALITY_WARNING_CODES) == 6
    assert "input_clipping_candidate" not in QUALITY_WARNING_CODES


@pytest.mark.parametrize("tail_multiple,elevated", [(1, False), (2, True)])
def test_subnormal_nonzero_rms_uses_log_comparison(tail_multiple, elevated):
    tiny = np.nextafter(0.0, 1.0)
    raw = recording([tiny] * 4 + [0.25] * 4 + [tail_multiple * tiny] * 4)
    report = assess_recording_quality(raw)
    assert report["tail"]["state"] == "evaluated"
    assert report["tail"]["elevated"] is elevated
    assert report["tail"]["rms_ratio"] == pytest.approx(tail_multiple, rel=1e-12)
    validate_quality_report(report, raw)
