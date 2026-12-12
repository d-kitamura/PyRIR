"""保存した補正と、結果画面へ渡す周波数・位相・振幅を独立な有限和で照合する。"""

import json
from dataclasses import replace

import numpy as np
import pytest

from pyrir.config import SpectrumConfig
from pyrir.correction import CorrectionMemoryError
from pyrir.gui import results_data
from pyrir.gui.results_data import read_result, read_spectrum
from pyrir.storage import StorageError
from tests.test_measurement import _capture_delayed, _install_capture, _run
from tests.test_measurement import apparatus as apparatus
from tests.test_measurement import saved_calibration as saved_calibration
from tests.test_measurement_bounded import _measure
from tests.test_measurement_bounded import bounded_source as bounded_source


@pytest.fixture
def applied(monkeypatch, tmp_path, apparatus, saved_calibration):
    _, selected, setup = saved_calibration
    _capture_delayed(monkeypatch, 8)
    run = _run(
        tmp_path / "音響測定", apparatus, setup=setup.to_dict(), calibration_selection=selected
    )
    assert run.delay_analysis["status"] == "applied"
    return run


def _check_response(series, ir, delay_samples, magnitude=None):
    # 元のラグから参照遅延だけを引いた秒座標で有限和を直接計算する。
    # FFTの剰余配置や位相因子の乗算は使わず、±180°は同じ方向として照合する。
    times = (np.arange(ir.samples.size) - ir.offset_samples - delay_samples) / ir.sample_rate_hz
    assert series["x"] and all(-180 <= value <= 180 for value in series["y"])
    expected = np.array([ir.samples @ np.exp(-2j * np.pi * hz * times) for hz in series["x"]])
    phasors = np.exp(1j * np.deg2rad(series["y"]))
    np.testing.assert_allclose(phasors, expected / abs(expected), rtol=0, atol=1e-12)
    if magnitude is not None:
        assert magnitude["x"] == series["x"]
        np.testing.assert_allclose(magnitude["y"], 20 * np.log10(abs(expected)), rtol=0, atol=1e-12)


def test_full_ir_spectrum_before_and_after_correction_preserves_originals(applied, monkeypatch):
    path = applied.path
    before = {p: p.read_bytes() for p in path.rglob("*") if p.is_file()}
    original = read_result(path)["plots"]["ir"]
    report = read_spectrum(path)
    json.dumps(report, allow_nan=False)
    assert report["delay_analysis"] == applied.delay_analysis
    plots = report["plots"]
    delay = applied.delay_analysis["reference"]["median_samples"]
    assert delay == pytest.approx(3, abs=1e-8)
    _check_response(plots["phase"], applied.response, 0, plots["magnitude"])
    _check_response(plots["phase_corrected"], applied.response, delay, plots["magnitude"])

    # 同じ録音を参照したまま補正計算だけを失敗させ、未補正系列を照合する。
    def no_budget(*args):
        raise CorrectionMemoryError(1024, 512)

    monkeypatch.setattr(results_data, "correct_frequency_response", no_budget)
    fallback = read_spectrum(path)
    assert fallback["phase_issue"]
    assert fallback["plots"] == {key: plots[key] for key in ("magnitude", "phase")}
    assert read_result(path)["plots"]["ir"] == original
    assert before == {p: p.read_bytes() for p in path.rglob("*") if p.is_file()}


def test_candidate_uses_fractional_representative_before_reduction(
    monkeypatch, tmp_path, apparatus, bounded_source
):
    selected, _ = bounded_source
    run = _measure(monkeypatch, tmp_path, apparatus, bounded_source)
    delay = selected.assessment.representative_samples
    assert abs(delay - selected.calibration.median_samples) > 0.001
    assert abs(delay - round(delay)) > 0.001
    # 元の校正フォルダーに依存せず、測定時に保存した選択と補正を使う。
    selected.source.path.rename(tmp_path / "moved")
    full = read_spectrum(run.path)["plots"]
    monkeypatch.setattr(results_data, "_DISPLAY_BINS", 8)
    reduced = read_spectrum(run.path)["plots"]
    assert reduced["phase"]["x"] == reduced["phase_corrected"]["x"]
    for key, shift in (("phase", 0), ("phase_corrected", delay)):
        series = reduced[key]
        assert len(series["x"]) < series["count"] == len(full[key]["x"])
        assert min(series["y"]) == min(full[key]["y"])
        assert max(series["y"]) == max(full[key]["y"])
        _check_response(series, run.response, shift)


@pytest.mark.parametrize("threshold", [0.5, 1.0])
def test_single_fft_and_undefined_phase(applied, monkeypatch, threshold):
    # 振幅が0.5付近の検査用応答で、一部または全点の位相が未定義の条件を作る。
    compute = results_data.frequency_response
    masks = []

    def masked(view):
        spectrum = compute(view, SpectrumConfig(phase_min_magnitude=threshold))
        masks.append(spectrum.phase_defined[spectrum.passband_mask].tolist())
        return spectrum

    monkeypatch.setattr(results_data, "frequency_response", masked)
    read_result(applied.path)
    assert not masks
    report = read_spectrum(applied.path)
    (defined,) = masks
    json.dumps(report, allow_nan=False)
    plots = report["plots"]
    assert [y is not None for y in plots["phase"]["y"]] == defined
    if threshold == 1.0:
        assert not any(defined) and "phase_corrected" not in plots
        assert report["phase_issue"]
    else:
        assert any(defined) and not all(defined)
        assert [y is not None for y in plots["phase_corrected"]["y"]] == defined


def test_missing_or_incompatible_reference_never_applies_phase(
    monkeypatch, tmp_path, apparatus, saved_calibration
):
    _, selected, setup = saved_calibration
    _install_capture(monkeypatch, lambda r: replace(r, reported_input_latency_s=0.03))
    plain = _run(tmp_path / "未選択", apparatus, wav=False)
    failed = _run(
        tmp_path / "不適合",
        apparatus,
        setup=setup.to_dict(),
        calibration_selection=selected,
        wav=False,
    )
    assert plain.delay_analysis is None and failed.delay_analysis["status"] == "unavailable"
    monkeypatch.setattr(results_data, "correct_frequency_response", pytest.fail)
    for run in (plain, failed):
        assert set(read_spectrum(run.path)["plots"]) == {"magnitude", "phase"}

    # 補正の記録欄そのものがなかった版に、手元の校正を補わない。
    index = plain.path / "session.json"
    doc = json.loads(index.read_bytes())
    doc["schema_version"] = "1.1.0"
    doc.pop("calibration_selection")
    doc.pop("delay_analysis")
    doc["settings"].pop("delay")
    index.write_text(json.dumps(doc), encoding="utf-8")
    assert set(read_spectrum(plain.path)["plots"]) == {"magnitude", "phase"}


def test_corrupt_delay_record_rejected_even_when_spectrum_was_requested_later(applied):
    read_result(applied.path)
    index = applied.path / "session.json"
    doc = json.loads(index.read_bytes())
    doc["delay_analysis"]["reference"]["median_samples"] += 1
    index.write_text(json.dumps(doc), encoding="utf-8")
    with pytest.raises(StorageError):
        read_spectrum(applied.path)
