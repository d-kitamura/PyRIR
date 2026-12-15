"""後から選んだ秒単位の遅延で、表示中の位相だけを補正する。"""

from dataclasses import replace

import numpy as np
import pytest

from pyrir.correction import CorrectionMemoryError
from pyrir.gui import results_data
from pyrir.gui.results_data import (
    cropped_spectrum,
    frequency_series,
    read_display,
    read_result,
    visible_series,
    with_phase_delay,
)
from tests.test_gui_cropped_spectrum import _check_sum
from tests.test_gui_phase_data import _check_response
from tests.test_gui_phase_data import applied as applied
from tests.test_measurement import _capture_delayed, _run
from tests.test_measurement import apparatus as apparatus
from tests.test_measurement import saved_calibration as saved_calibration


def test_delay_in_seconds_applies_to_full_and_cropped_grids(monkeypatch, tmp_path, apparatus):
    _capture_delayed(monkeypatch, 8)
    run = _run(tmp_path / "未補正", apparatus, wav=False)
    full = read_display(run.path)
    cropped = cropped_spectrum(full, -20, 44, 8)
    before = {p: p.read_bytes() for p in run.path.rglob("*") if p.is_file()}
    # 他の装置で得た48 kHzの標本数を秒に変換済み。表示するIRは1024 Hz。
    delay_s = 1623.5 / 48000
    shift = delay_s * run.response.sample_rate_hz
    monkeypatch.setattr(results_data, "frequency_response", pytest.fail)
    monkeypatch.setattr(results_data, "_frequency_response_arrays", pytest.fail)
    for original in (full, cropped):
        result = with_phase_delay(original, delay_s)
        for key in ("document", "_fft_source"):
            assert result[key] is original[key]
        for key in ("raw", "ir", "magnitude"):
            assert result["plots"][key] is original["plots"][key]
        for key, values in original["_zoom"].items():
            assert result["_zoom"][key] is values
        assert "phase_corrected" not in original["plots"]
        assert "phase_corrected" not in original["_zoom"]
        assert not result["_zoom"]["phase_corrected"].flags.writeable
        assert result["phase_issue"] is None
        if original is full:
            _check_response(result["plots"]["phase_corrected"], run.response, shift)
            _check_response(result["plots"]["phase"], run.response, 0)
        else:
            _check_sum(result, -20, 44, 10, shift)
    assert before == {p: p.read_bytes() for p in run.path.rglob("*") if p.is_file()}


def test_replacing_delay_reselects_extrema_and_invalidates_linear_cache(applied, monkeypatch):
    monkeypatch.setattr(results_data, "_DISPLAY_BINS", 4)
    original = read_display(applied.path)
    original_linear = frequency_series(original, "phase_corrected", logarithmic=False)
    saved_phase = original["_zoom"]["phase_corrected"].copy()
    # 保存時の約3標本を、別の値で2度置換する。差分を累積させない。
    updated = with_phase_delay(original, 7.1 / 1024)
    selected = with_phase_delay(updated, -1.25 / 1024)
    for logarithmic in (True, False):
        phase = frequency_series(selected, "phase", logarithmic=logarithmic)
        corrected = frequency_series(selected, "phase_corrected", logarithmic=logarithmic)
        assert len(phase["x"]) < phase["count"]
        assert phase["x"] == corrected["x"]
        _check_response(phase, applied.response, 0)
        _check_response(corrected, applied.response, -1.25)
        zoomed = visible_series(selected, "phase_corrected", (175, 190), logarithmic=logarithmic)
        assert set(zoomed["x"]) - set(corrected["x"])
        _check_response(zoomed, applied.response, -1.25)
    assert frequency_series(original, "phase_corrected", logarithmic=False) is original_linear
    np.testing.assert_array_equal(original["_zoom"]["phase_corrected"], saved_phase)
    _check_response(original_linear, applied.response, original["_fft_source"].correction_samples)


def test_undefined_phase_and_failure_do_not_substitute_saved_values(applied):
    full = read_display(applied.path)
    phase = full["_zoom"]["phase"].copy()
    phase[1] = np.nan
    masked = {**full, "_zoom": {**full["_zoom"], "phase": phase}}
    result = with_phase_delay(masked, 0.0)
    assert result["plots"]["phase_corrected"]["y"][1] is None
    np.testing.assert_allclose(result["_zoom"]["phase_corrected"], phase, rtol=0, atol=1e-15)
    phase[:] = np.nan
    with pytest.raises(ValueError, match="平坦帯域"):
        with_phase_delay(masked, 0.01)
    with pytest.raises(ValueError, match="未補正"):
        with_phase_delay(read_result(applied.path), 0.01)
    for invalid in (np.nan, np.inf, -np.inf):
        with pytest.raises(ValueError):
            with_phase_delay(full, invalid)
    with pytest.raises(TypeError):
        with_phase_delay(full, True)
    tiny = {**full, "_fft_source": replace(full["_fft_source"], budget=1)}
    with pytest.raises(CorrectionMemoryError):
        with_phase_delay(tiny, 0.01)
