"""保存正本・診断とGUI表示の対応。音声を開かず既知の模擬録音を使う。"""

import json
from dataclasses import replace

import numpy as np
import pytest

from pyrir.excitation import generate_excitation
from pyrir.gui import results_data
from pyrir.gui.results import ResultsPage
from pyrir.gui.results_data import read_result, read_spectrum
from pyrir.storage import StoredExcitation
from tests import test_loopback
from tests.test_loopback_bounded import _CANDIDATE, _captures
from tests.test_measurement import _capture_delayed, _install_capture, _run
from tests.test_measurement import apparatus as apparatus
from tests.test_measurement import saved_calibration as saved_calibration

loopback_apparatus = test_loopback.apparatus


@pytest.fixture
def page(qapp):
    page = ResultsPage()
    yield page
    page.deleteLater()
    # FigureCanvasが生きたままPythonが終了してQtの親を先に解放することを防ぐ。
    from PySide6.QtCore import QCoreApplication, QEvent

    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def test_only_numeric_cells_switch_fonts_when_gui_digits_have_different_widths(qapp):
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QFont, QFontDatabase, QFontInfo, QFontMetricsF
    from PySide6.QtWidgets import QWidget

    from pyrir.gui.common import _BUNDLED_FONT
    from pyrir.gui.results import _Points

    font_id = QFontDatabase.addApplicationFont(str(_BUNDLED_FONT))
    try:
        view = QWidget()
        proportional = QFont(QFontDatabase.applicationFontFamilies(font_id)[0])
        proportional.setPointSizeF(13.5)
        view.setFont(proportional)
        points = _Points(view)
        points.set_series("phase", {"x": [1.0], "y": [None]})
        role = Qt.ItemDataRole.FontRole
        numeric_font = points.data(points.index(0, 0), role)
        assert QFontInfo(numeric_font).family() == "DejaVu Sans Mono"
        assert numeric_font.pointSizeF() == proportional.pointSizeF()
        metrics = QFontMetricsF(numeric_font)
        assert len({metrics.horizontalAdvance(digit) for digit in "0123456789"}) == 1
        assert points.data(points.index(0, 1), role) is None
        assert points.headerData(0, Qt.Orientation.Horizontal, role) is None

        view.setFont(numeric_font)
        already_aligned = _Points(view)
        already_aligned.set_series("phase", points.series)
        assert already_aligned.data(already_aligned.index(0, 0), role) is None
    finally:
        QFontDatabase.removeApplicationFont(font_id)


def test_open_tests_numeric_master_without_spectrum_or_reanalysis(
    monkeypatch, tmp_path, apparatus, page
):
    _install_capture(monkeypatch)
    run = _run(tmp_path / "音響測定", apparatus)
    session = run.path / "session.json"
    original_index = session.read_bytes()
    with monkeypatch.context() as m:
        m.setattr(results_data, "frequency_response", lambda *_: pytest.fail("FFT on open"))
        report = read_result(run.path)
    page.show_result(report)
    assert set(report["plots"]) == {"raw", "ir"}
    assert not page.spectrum_button.isHidden()
    requests = []
    page.spectrum_requested.connect(requests.append)
    page.spectrum_button.click()
    assert requests == [str(run.path)]
    spectrum = read_spectrum(run.path)
    json.dumps(spectrum, allow_nan=False)
    page.show_spectrum(spectrum)
    assert page.spectrum_button.isHidden()
    assert "magnitude" == page.plot_choice.currentData()
    phase = spectrum["plots"]["phase"]
    assert page.plot_choice.findData("phase") >= 0
    assert len(phase["y"]) > 0
    assert all(y is None or abs(y) <= 180 for y in phase["y"])
    assert session.read_bytes() == original_index
    rate = apparatus[0].measurement_config.sample_rate_hz
    # 実際の全長正本と照らす。添字0を時刻0へ移すとここで検出する。
    ir = run.response
    preview = report["plots"]["ir"]
    assert preview["x"][0] == -ir.offset_samples / rate
    assert preview["x"][-1] == (ir.samples.size - 1 - ir.offset_samples) / rate
    assert preview["count"] == ir.samples.size
    positions = np.rint(np.array(preview["x"]) * rate).astype(int) + ir.offset_samples
    np.testing.assert_array_equal(ir.samples[positions], preview["y"])
    assert max(preview["y"]) == ir.samples.max()
    assert min(preview["y"]) == ir.samples.min()
    # 高速FFTの実装と独立した、元の未補正ラグによる有限和。
    index = len(phase["y"]) // 2
    hz = phase["x"][index]
    lags = np.arange(ir.samples.size) - ir.offset_samples
    value = ir.samples @ np.exp(-2j * np.pi * hz * lags / rate)
    assert phase["y"][index] == pytest.approx(np.angle(value, deg=True), abs=1e-8)
    assert all((run.path / file["path"]).is_file() for file in report["files"])


def test_zero_magnitude_and_phase_remain_distinct(page, tmp_path, apparatus, monkeypatch):
    _install_capture(monkeypatch, lambda r: replace(r, samples=np.zeros_like(r.samples)))
    session = _run(tmp_path / "silent", apparatus, wav=False)
    page.show_result(read_result(session.path))
    assert "全ゼロ" in page.details.toPlainText()
    spectrum = read_spectrum(session.path)
    page.show_spectrum(spectrum)
    assert all(y is None for y in spectrum["plots"]["magnitude"]["y"])
    assert page.points.data(page.points.index(0, 1)) == "−∞"
    assert set(page.figure.axes[0].lines[0].get_ydata()) == {-120}
    page.plot_choice.setCurrentIndex(page.plot_choice.findData("phase"))
    assert page.points.data(page.points.index(0, 1)) == "未定義"


def test_compare_different_lengths_without_alignment_or_rescaling(
    page, tmp_path, apparatus, monkeypatch
):
    _install_capture(monkeypatch)
    first = _run(tmp_path / "測定1", apparatus, wav=False)
    config = replace(apparatus[0].measurement_config, post_silence_s=0.5)
    longer = StoredExcitation(generate_excitation(config), config)
    _capture_delayed(monkeypatch, 8)
    second = _run(tmp_path / "測定2", (longer, *apparatus[1:]), wav=False)
    a, b = read_result(first.path), read_result(second.path)
    before = {item: item.read_bytes() for item in tmp_path.rglob("*") if item.is_file()}
    page.show_result(a)
    assert "校正未選択" in page.summary.text()
    page.set_busy(True)
    assert not page.keep_button.isEnabled()
    page.set_busy(False)
    page.keep_button.click()
    assert "別のセッション" in page.comparison_note.text()
    # 同じセッションをもう一度開いても、2回の測定に見せない。
    page.show_result(a)
    assert len(page.figure.axes[0].lines) == 1
    page.show_result(b)
    for kind in ("ir", "raw"):
        page.plot_choice.setCurrentIndex(page.plot_choice.findData(kind))
        current, kept = page.figure.axes[0].lines
        assert current.get_linestyle() != kept.get_linestyle()
        assert page.points.series == b["plots"][kind]
        assert a["plots"][kind]["x"][-1] != b["plots"][kind]["x"][-1]
        for line, report in ((kept, a), (current, b)):
            series = report["plots"][kind]
            np.testing.assert_array_equal(line.get_xdata(), series["x"])
            np.testing.assert_array_equal(line.get_ydata(), series["y"])
            assert f"{series['x'][-1]:.6g} 秒" in page.comparison_note.text()
        assert "A（比較用）　測定1" in page.comparison_note.text()
        assert "B（表示中）　測定2" in page.comparison_note.text()
        page.table_source.setCurrentIndex(1)
        assert page.points.series == a["plots"][kind]
    page.clear_button.click()
    assert page.table_source.isHidden()
    assert page.points.series == b["plots"]["raw"]
    assert len(page.figure.axes[0].lines) == 1
    assert before == {item: item.read_bytes() for item in tmp_path.rglob("*") if item.is_file()}


def test_compare_spectra_only_after_explicit_display(page, tmp_path, apparatus, monkeypatch):
    _install_capture(monkeypatch, lambda r: replace(r, samples=np.zeros_like(r.samples)))
    first = _run(tmp_path / "silent", apparatus, wav=False)
    _install_capture(monkeypatch)
    second = _run(tmp_path / "sound", apparatus, wav=False)
    requests = []
    page.spectrum_requested.connect(requests.append)
    page.show_result(read_result(first.path))
    page.keep_button.click()
    page.show_spectrum(read_spectrum(first.path))
    page.show_result(read_result(second.path))
    assert page.plot_choice.findData("magnitude") < 0
    assert not requests
    page.show_spectrum(read_spectrum(second.path))
    assert page.figure.axes[0].get_xscale() == "log"
    assert set(page.figure.axes[0].lines[1].get_ydata()) == {-120}
    page.table_source.setCurrentIndex(1)
    assert page.points.data(page.points.index(0, 1)) == "−∞"
    page.plot_choice.setCurrentIndex(page.plot_choice.findData("phase"))
    assert all(line.get_linestyle() == "None" for line in page.figure.axes[0].lines)
    page.table_source.setCurrentIndex(1)
    assert page.points.data(page.points.index(0, 1)) == "未定義"


def test_compare_only_common_quantities_and_clear_after_open_error(
    page, tmp_path, apparatus, monkeypatch
):
    _install_capture(monkeypatch)
    level = _run(tmp_path / "level", apparatus, mode="level_check", wav=False)
    measure = _run(tmp_path / "measure", apparatus, wav=False)
    page.show_result(read_result(level.path))
    page.keep_button.click()
    page.show_result(read_result(measure.path))
    assert page.table_source.isHidden()
    assert "Aに全長インパルス応答がない" in page.comparison_note.text()
    assert len(page.figure.axes[0].lines) == 1
    page.plot_choice.setCurrentIndex(page.plot_choice.findData("raw"))
    assert len(page.figure.axes[0].lines) == 2
    page.table_source.setCurrentIndex(1)
    page.open_failed("別のフォルダー", "読めません")
    assert not page.figure.axes and page.points.rowCount() == 0
    assert not page.clear_button.isHidden()
    page.clear_button.click()
    assert page.comparison_note.isHidden() and page.keep_button.isHidden()


def test_correction_status_distinguishes_selection_and_application(
    page, tmp_path, apparatus, monkeypatch, saved_calibration
):
    _, selected, setup = saved_calibration
    options = {"setup": setup.to_dict(), "calibration_selection": selected, "wav": False}
    _capture_delayed(monkeypatch, 8)
    applied = _run(tmp_path / "applied", apparatus, **options)
    page.show_result(read_result(applied.path))
    assert "主ピークの時間にI/O遅延の暫定補正を適用済み" in page.summary.text()
    assert "I/O遅延を含む元の波形" in page.plot_note.text()
    _install_capture(monkeypatch, lambda r: replace(r, reported_input_latency_s=0.03))
    failed = _run(tmp_path / "failed", apparatus, **options)
    page.show_result(read_result(failed.path))
    assert "校正を選択・I/O遅延の補正は不成立" in page.summary.text()


def test_missing_wav_and_corrupt_master_are_separate(page, tmp_path, apparatus, monkeypatch):
    _install_capture(monkeypatch)
    run = _run(tmp_path / "level", apparatus, mode="level_check")
    next((run.path / "result").rglob("*.wav")).unlink()
    report = read_result(run.path)
    report["source_warnings"] = [{"code": "source_issue", "message": "励振元のWAV"}]
    page.show_result(report)
    assert set(report["plots"]) == {"raw"}
    assert "WAV 読込検査失敗" in page.details.toPlainText()
    assert "今回読み込んだ保存励振" in page.details.toPlainText()
    assert report["document"]["result_verified"]
    assert page.spectrum_button.isHidden()
    next((run.path / "raw").rglob("*.npy")).unlink()
    with pytest.raises((OSError, ValueError)):
        read_result(run.path)
    page.open_failed(str(run.path), "必須NPYの欠落")
    assert page.plot_choice.count() == 0
    assert page.points.rowCount() == 0
    assert "読込検査に失敗" in page.summary.text()
    assert not page.details.toPlainText()


def test_interrupted_nonfinite_samples_are_readable_without_a_fictitious_ir(
    page, tmp_path, apparatus, monkeypatch
):
    def invalid(capture):
        values = capture.samples.copy()
        values[11] = np.nan
        return replace(
            capture,
            outcome="cancelled",
            playback_completed=False,
            samples=values,
            reasons=("停止要求",),
        )

    _install_capture(monkeypatch, invalid)
    run = _run(tmp_path / "interrupted", apparatus, wav=False)
    report = read_result(run.path)
    json.dumps(report, allow_nan=False)
    page.show_result(report)
    assert report["plots"]["raw"]["y"][11] is None
    assert "中断" in page.summary.text()
    assert "全長IR 保存なし" in page.summary.text()
    assert "未定義" == page.points.data(page.points.index(11, 1))


def test_old_measurement_without_quality_and_correction_fields(
    page, tmp_path, apparatus, monkeypatch
):
    _install_capture(monkeypatch)
    run = _run(tmp_path / "old", apparatus, mode="level_check", wav=False)
    session = run.path / "session.json"
    doc = json.loads(session.read_bytes())
    doc["schema_version"] = "1.0.0"
    for warning in doc.pop("quality_diagnostics")["warnings"]:
        doc["warnings"].remove(warning)
    doc.pop("delay_analysis")
    doc.pop("calibration_selection")
    doc["settings"].pop("delay")
    session.write_text(json.dumps(doc), encoding="utf-8")
    page.show_result(read_result(run.path))
    assert "品質診断の記録なし" in page.summary.text()
    assert "I/O遅延参照　記録なし" in page.details.toPlainText()


def test_calibration_requires_explicit_action_and_keeps_all_attempts(
    page, tmp_path, loopback_apparatus, monkeypatch
):
    _captures(monkeypatch, _CANDIDATE)
    run = test_loopback._run(tmp_path / "calibration", loopback_apparatus, bounded=True, wav=False)
    opened = read_result(run.path)
    selected = []
    page.calibration_requested.connect(selected.append)
    page.show_result(opened)
    assert selected == []
    assert "全試行の判定 不安定" in page.summary.text()
    details = page.details.toPlainText()
    assert "代表候補 8 / 10" in details
    for trial in run.attempts:
        assert trial.trial_id in details
    assert not page.calibration_button.isHidden()
    page.set_busy(True)
    page.calibration_button.click()
    assert not selected
    page.set_busy(False)
    page.calibration_button.click()
    assert selected[0]["document"]["block_id"] == run.block_id


def test_loopback_checkpoint_survives_final_bundle_write_failure(
    page, tmp_path, loopback_apparatus, monkeypatch
):
    import pyrir.loopback as calibration_module

    test_loopback._install_capture(monkeypatch)
    save = calibration_module.save_bundle

    def fail_final(path, *args, **kwargs):
        if path.name == "result":
            raise OSError("synthetic final save failure")
        return save(path, *args, **kwargs)

    monkeypatch.setattr(calibration_module, "save_bundle", fail_final)
    run = test_loopback._run(tmp_path / "unfinished-calibration", loopback_apparatus, wav=False)
    page.show_result(read_result(run.path))
    assert "校正正本なし" in page.summary.text()
    assert "原録音 trial-005" in page.details.toPlainText()
    assert page.calibration_button.isHidden()
