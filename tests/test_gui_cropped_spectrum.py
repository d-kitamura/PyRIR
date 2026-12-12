"""全長IRからの切り出しを、元のラグ座標で評価した複素有限和と照合する。"""

from dataclasses import replace

import numpy as np
import pytest

from pyrir.gui import results_data
from pyrir.gui.results_data import cropped_spectrum, read_display, read_result, visible_series
from pyrir.windowing import WindowingMemoryError
from tests.test_gui_phase_data import applied as applied
from tests.test_measurement import _capture_delayed, _run
from tests.test_measurement import apparatus as apparatus
from tests.test_measurement import saved_calibration as saved_calibration
from tests.test_measurement_bounded import _measure
from tests.test_measurement_bounded import bounded_source as bounded_source


def _check_sum(cropped, first, stop, edge, correction_samples=None):
    # scipyの窓・FFT・補正用位相因子を使わず、両端からの距離とラグから直接求める。
    ir = cropped["_zoom"]["ir"]
    lag = np.arange(first, stop)
    values = ir[lag + cropped["offset_samples"]]
    if edge:
        distance = np.minimum(lag - first, stop - 1 - lag)
        values = values * np.sin(np.minimum(distance / edge, 1) * np.pi / 2) ** 2
    assert cropped["_taper_alpha"] == pytest.approx(2 * edge / (stop - first - 1))
    detail = cropped["_zoom"]
    frequency = detail["frequency"]
    assert frequency.size > 0
    shifts = {"phase": 0}
    if correction_samples is not None:
        shifts["phase_corrected"] = correction_samples
    for kind, shift in shifts.items():
        time = (lag - shift) / 1024
        expected = np.array([values @ np.exp(-2j * np.pi * f * time) for f in frequency])
        actual = 10 ** (detail["magnitude"] / 20) * np.exp(1j * detail[kind])
        np.testing.assert_allclose(actual, expected, rtol=0, atol=1e-12)
        shown = cropped["plots"][kind]
        indices = np.searchsorted(frequency, shown["x"])
        np.testing.assert_array_equal(shown["y"], np.rad2deg(detail[kind][indices]))


def test_crop_keeps_signed_lags_and_uses_saved_representative_on_new_grid(
    monkeypatch, tmp_path, apparatus, bounded_source
):
    run = _measure(monkeypatch, tmp_path, apparatus, bounded_source)
    selected, _ = bounded_source
    delay = selected.assessment.representative_samples
    assert abs(delay - round(delay)) > 0.001
    assert abs(delay - selected.calibration.median_samples) > 0.001
    full = read_display(run.path)
    saved = {k: v.copy() for k, v in full["_zoom"].items()}
    # 保存場所を移動しても検査済みの配列・補正値だけで再計算できる。
    run.path.rename(tmp_path / "移動")
    monkeypatch.setattr(results_data, "_DISPLAY_BINS", 3)
    cropped = cropped_spectrum(full, -20, 44, 8)
    assert cropped["_crop"] == (-20, 44) and "_crop" not in full
    assert cropped["fft_length"] == 64 and cropped["spacing_hz"] == 16
    np.testing.assert_array_equal(cropped["_zoom"]["frequency"], np.arange(64, 401, 16))
    _check_sum(cropped, -20, 44, 10, delay)
    assert len(cropped["plots"]["magnitude"]["x"]) < cropped["plots"]["magnitude"]["count"]
    assert cropped["plots"]["phase"]["x"] == cropped["plots"]["phase_corrected"]["x"]
    for kind in ("phase", "phase_corrected"):
        zoomed = visible_series(cropped, kind, (112, 160))
        assert zoomed["x"] == [112, 128, 144, 160]
        np.testing.assert_array_equal(zoomed["y"], np.rad2deg(cropped["_zoom"][kind][3:7]))

    # 再調整でも全長のIRから窓を一度だけ掛ける。ピークまでの4標本にテーパーを短縮。
    adjusted = cropped_spectrum(cropped, 4, 69, 8)
    _check_sum(adjusted, 4, 69, 4, delay)
    for report in (cropped, adjusted):
        for kind in ("ir", "raw"):
            assert report["_zoom"][kind] is full["_zoom"][kind]
            assert report["plots"][kind] is full["plots"][kind]
        assert all(not a.flags.writeable for a in report["_zoom"].values())
    for key, original in saved.items():
        np.testing.assert_array_equal(full["_zoom"][key], original)


def test_excluding_earlier_response_keeps_main_gain_and_delay(monkeypatch, tmp_path, apparatus):
    _capture_delayed(monkeypatch, 8)
    full = read_display(_run(tmp_path / "未補正", apparatus, wav=False).path)
    assert "phase_corrected" not in full["_zoom"]
    # 未補正ラグ−32の先行成分と＋8の主成分。切り出し後の先頭へ主成分を移さない。
    samples = np.zeros_like(full["_zoom"]["ir"])
    samples[full["offset_samples"] + np.array([-32, 8])] = [0.25, 0.5]
    samples.flags.writeable = False
    full["_zoom"]["ir"] = samples
    with_early = cropped_spectrum(full, -48, 16, 8)
    main = cropped_spectrum(full, -16, 48, 8)
    assert "phase_corrected" not in main["_zoom"] and "phase_corrected" not in main["plots"]
    assert np.ptp(with_early["_zoom"]["magnitude"]) > 9
    np.testing.assert_allclose(main["_zoom"]["magnitude"], 20 * np.log10(0.5), atol=1e-12)
    _check_sum(with_early, -48, 16, 7)
    _check_sum(main, -16, 48, 10)
    _check_sum(cropped_spectrum(full, 8, 40), 8, 40, 0)


def test_empty_or_unavailable_corrected_phase_never_reuses_original(applied, monkeypatch):
    full = read_display(applied.path)
    assert "phase_corrected" in full["plots"]
    silent = {**full, "_zoom": {**full["_zoom"], "ir": np.zeros_like(full["_zoom"]["ir"])}}
    result = cropped_spectrum(silent, -8, 25, 8)
    assert result["phase_issue"] and np.isnan(result["_zoom"]["phase"]).all()
    assert np.isneginf(result["_zoom"]["magnitude"]).all()
    assert "phase_corrected" not in result["plots"] and "phase_corrected" not in result["_zoom"]

    def fail(*args):
        raise MemoryError

    monkeypatch.setattr(results_data, "_correct_frequency_arrays", fail)
    result = cropped_spectrum(full, -8, 25, 8)
    assert "メモリ" in result["phase_issue"]
    assert "phase_corrected" not in result["plots"] and "phase_corrected" not in result["_zoom"]
    _check_sum(result, -8, 25, 8)


def test_invalid_range_no_frequency_and_budget(applied):
    with pytest.raises(ValueError, match="全長"):
        cropped_spectrum(read_result(applied.path), -20, 44)
    full = read_display(applied.path)
    lower = -full["offset_samples"]
    upper = lower + len(full["_zoom"]["ir"])
    for start, stop in ((lower - 1, 0), (0, upper + 1), (1, 1), (2, 1), (1, 2)):
        with pytest.raises(ValueError):
            cropped_spectrum(full, start, stop)
    with pytest.raises(TypeError):
        cropped_spectrum(full, 7.5, 35)
    with pytest.raises(ValueError, match="範囲を広げ"):
        cropped_spectrum(full, 7, 9)
    full["_fft_source"] = replace(full["_fft_source"], budget=1)
    with pytest.raises(WindowingMemoryError):
        cropped_spectrum(full, 1, 25, 8)
