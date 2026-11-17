"""全区間デジタルレベルの定義を、既知の列と極端な有限値で確認する。"""

import json
import math

import numpy as np
import pytest

from pyrir.levels import signal_levels


def test_dc_and_silence_are_included_without_normalization():
    samples = np.array([0, 0.5, 0.5, 0], dtype=np.float32)
    report = signal_levels(samples)
    assert report["state"] == "finite"
    assert report["sample_count"] == 4
    assert report["peak_fs"] == 0.5
    assert report["rms_fs"] == pytest.approx(math.sqrt(0.125))
    assert report["peak_dbfs"] == pytest.approx(-6.020599913279624)
    assert report["rms_dbfs"] == pytest.approx(-9.030899869919436)
    assert not report["rms_underflow"]


@pytest.mark.parametrize("samples", [np.zeros(4), np.array([-0.0, 0.0], dtype=np.float32)])
def test_zero_is_distinct_from_missing_and_empty_and_is_json_safe(samples):
    zero = signal_levels(samples)
    assert zero["state"] == "zero"
    assert zero["peak_fs"] == zero["rms_fs"] == 0
    assert zero["peak_dbfs"] is None and zero["rms_dbfs"] is None
    missing = signal_levels(None)
    empty = signal_levels(np.array([], dtype=np.float64))
    assert missing["state"] == "missing" and missing["peak_fs"] is None
    assert empty["state"] == "empty" and empty["rms_fs"] is None
    json.dumps([zero, missing, empty], allow_nan=False)


def test_nonfinite_data_is_not_silently_reduced_to_finite_subset():
    report = signal_levels(np.array([0.5, np.nan, np.inf, -np.inf]))
    assert report["state"] == "nonfinite"
    assert report["finite_count"] == 1
    assert report["nonfinite_count"] == 3
    assert report["peak_fs"] is None and report["rms_dbfs"] is None
    json.dumps(report, allow_nan=False)


@pytest.mark.parametrize("dtype", [np.float32, np.float64])
def test_large_finite_samples_do_not_overflow_when_squared(dtype):
    value = np.finfo(dtype).max / 2
    report = signal_levels(np.array([-value, value], dtype=dtype))
    assert report["peak_fs"] == report["rms_fs"] == float(dtype(value))
    assert math.isfinite(report["rms_dbfs"])
    json.dumps(report, allow_nan=False)


def test_linear_rms_underflow_retains_nonzero_state_and_log_value():
    tiny = np.nextafter(0.0, 1.0)
    report = signal_levels(np.array([tiny, 0, 0, 0, 0, 0, 0, 0, 0]))
    assert report["state"] == "finite"
    assert report["peak_fs"] == tiny
    assert report["rms_fs"] == 0.0 and report["rms_underflow"]
    assert report["rms_dbfs"] == pytest.approx(20 * math.log10(tiny) - 20 * math.log10(3))


@pytest.mark.parametrize(
    "value,error",
    [
        ([0.0], TypeError),
        (np.ma.array([0.0]), TypeError),
        (np.array([1]), ValueError),
        (np.array([1.0j]), ValueError),
        (np.zeros((1, 2)), ValueError),
        (np.array([1.0], dtype=np.float16), ValueError),
    ],
)
def test_reject_ambiguous_input_arrays(value, error):
    with pytest.raises(error):
        signal_levels(value)
