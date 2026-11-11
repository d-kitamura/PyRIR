"""再解析の差分報告を独立な値で確認する。保存精度の合否と混同しない。"""

import json
import math
from dataclasses import replace

import numpy as np
import pytest

from pyrir._reanalysis_comparison import compare_results
from pyrir.analysis import FrequencyResponse
from pyrir.config import SpectrumConfig
from pyrir.delay import PeakDelayEstimate
from pyrir.inverse import ImpulseResponse


def _ir(samples):
    # 比較器は親を再解析しないため、親を参照できなくても直接値は比較できる。
    samples = np.asarray(samples)
    return ImpulseResponse(samples, samples, None, samples.size, 0)


def _response(phase):
    phase = np.asarray(phase, dtype=np.float64)
    count = phase.size
    return FrequencyResponse(
        view=None,
        config=SpectrumConfig(fft_length=8),
        frequencies_hz=np.arange(count, dtype=np.float64),
        values=np.zeros(count, dtype=np.complex128),
        magnitude_db=np.full(count, -np.inf),
        phase_rad=phase,
        phase_defined=np.isfinite(phase),
        passband_mask=np.ones(count, dtype=np.bool_),
        fft_length=8,
        estimated_workspace_bytes=1024,
    )


def _json_report(first, second):
    report = compare_results(first, second)
    assert json.loads(json.dumps(report, allow_nan=False)) == report
    assert "passed" not in report
    return report


def test_signed_zero_and_nan_payload_are_distinct_from_numeric_difference():
    first = np.array([0, 0x7FF8000000000001, 0x7FF0000000000000], dtype=np.uint64).view(np.float64)
    second = np.array(
        [0x8000000000000000, 0x7FF8000000000002, 0x7FF0000000000000], dtype=np.uint64
    ).view(np.float64)
    report = _json_report(_ir(first), _ir(second))["arrays"]["samples"]
    assert report["classifications_equal"]
    assert not report["bitwise_equal"]
    assert report["jointly_finite_count"] == 1
    assert report["max_abs_difference"] == 0
    assert report["before"]["class_counts"]["real"] == {
        "finite": 1,
        "nan": 1,
        "+inf": 1,
        "-inf": 0,
    }


def test_nonfinite_classification_positions_must_match():
    first = _ir(np.array([np.nan, np.inf, -np.inf, 2.0]))
    second = _ir(np.array([np.inf, np.nan, -np.inf, 2.25]))
    report = _json_report(first, second)["arrays"]["samples"]
    assert not report["classifications_equal"]
    assert report["max_abs_difference"] == 0.25


def test_shape_change_is_not_implicitly_aligned_or_interpolated():
    report = _json_report(_ir(np.ones(2)), _ir(np.ones(3)))["arrays"]["samples"]
    assert not report["shape_equal"]
    assert not report["bitwise_equal"]
    assert report["classifications_equal"] is None
    assert report["max_abs_difference"] is None
    assert "no alignment" in report["difference_reason"]


def test_float32_differences_are_evaluated_in_float64():
    maximum = np.finfo(np.float32).max
    report = _json_report(
        _ir(np.array([maximum], dtype=np.float32)),
        _ir(np.array([-maximum], dtype=np.float32)),
    )["arrays"]["samples"]
    assert report["max_abs_difference"] == 2 * float(maximum)
    assert report["difference_reason"] is None


def test_float64_overflow_is_null_with_reason_and_not_warning():
    maximum = np.finfo(np.float64).max
    report = _json_report(_ir(np.array([maximum])), _ir(np.array([-maximum])))["arrays"]["samples"]
    assert report["max_abs_difference"] is None
    assert report["difference_reason"] == "finite-sample difference exceeds float64 range"


def test_phase_branch_cut_uses_complex_unit_phasor_distance():
    first = _response([np.pi - 1e-8, np.nan])
    second = _response([-np.pi + 1e-8, np.nan])
    report = _json_report(first, second)
    phase = report["arrays"]["phase_rad"]
    assert phase["max_abs_difference"] > 6
    assert phase["max_phasor_difference"] == pytest.approx(2e-8, abs=2e-15)
    assert phase["classifications_equal"]
    assert report["arrays"]["phase_defined"]["bitwise_equal"]
    assert report["arrays"]["phase_defined"]["max_abs_difference"] is None
    assert report["arrays"]["magnitude_db"]["difference_reason"] == "no jointly finite samples"


def test_boolean_mask_mismatch_is_exact_even_when_counts_match():
    first = _response([np.nan, 0.0])
    second = _response([0.0, np.nan])
    report = _json_report(first, second)["arrays"]["phase_defined"]
    assert not report["classifications_equal"]
    assert not report["bitwise_equal"]
    assert report["before"]["class_counts"] == report["after"]["class_counts"]


def test_complex_components_are_classified_separately():
    first = replace(_response([0, 0]), values=np.array([complex(np.nan, 1), complex(1, np.inf)]))
    second = replace(_response([0, 0]), values=np.array([complex(1, np.nan), complex(1, np.inf)]))
    report = _json_report(first, second)["arrays"]["values"]
    assert not report["classifications_equal"]
    assert report["before"]["class_counts"]["real"]["nan"] == 1
    assert report["after"]["class_counts"]["imaginary"]["nan"] == 1


def test_dtype_change_is_reported_separately_from_numeric_equality():
    report = _json_report(
        _ir(np.array([0.5], dtype=np.float32)), _ir(np.array([0.5], dtype=np.float64))
    )["arrays"]["samples"]
    assert not report["dtype_equal"]
    assert not report["bitwise_equal"]
    assert report["classifications_equal"]
    assert report["max_abs_difference"] == 0


def test_chunk_boundaries_and_read_only_arrays_do_not_lose_last_sample():
    first = np.zeros(65_537)
    second = first.copy()
    second[-1] = 3.5
    first.flags.writeable = second.flags.writeable = False
    report = _json_report(_ir(first), _ir(second))["arrays"]["samples"]
    assert report["jointly_finite_count"] == 65_537
    assert report["max_abs_difference"] == 3.5
    assert not report["bitwise_equal"]
    assert not first.flags.writeable and not second.flags.writeable


def test_saved_config_and_actual_fft_length_are_reported_without_recalculating():
    first = _response([0])
    second = replace(first, config=SpectrumConfig(fft_length=None), fft_length=16)
    report = _json_report(first, second)
    assert report["configs"]["config"] == {
        "before": {"fft_length": 8, "phase_min_magnitude": 0.0},
        "after": {"fft_length": None, "phase_min_magnitude": 0.0},
        "equal": False,
    }
    assert report["scalars"]["fft_length"] == {"before": 8, "after": 16, "equal": False}
    assert "view" not in report["scalars"]


def test_scalar_failure_values_remain_json_null_and_classified():
    first = PeakDelayEstimate(
        source=None,
        config=None,
        status="failed",
        reason="no peak",
        lag_samples=None,
        delay_s=None,
        integer_lag_samples=None,
        fractional_offset_samples=None,
        peak_value=None,
        candidates=(),
        grid_difference_samples=None,
        search_start_lag_samples=0.0,
        search_stop_lag_samples=1.0,
        estimated_workspace_bytes=0,
    )
    report = _json_report(first, replace(first, peak_value=math.nan))
    assert report["scalars"]["peak_value"] == {
        "before": None,
        "after": {"value": None, "classification": "nan"},
        "equal": False,
    }


def test_different_result_types_are_rejected():
    with pytest.raises(TypeError, match="same type"):
        compare_results(_ir(np.ones(2)), _response([0, 0]))
