"""保存正本・診断とGUI表示の対応。音声を開かず既知の模擬録音を使う。"""

import json
from dataclasses import replace

import numpy as np
import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QFont, QTextCursor

from pyrir.excitation import generate_excitation
from pyrir.gui import results_data
from pyrir.gui.history_data import read_history
from pyrir.gui.results import ResultsPage
from pyrir.gui.results_data import read_display, read_result, read_spectrum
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
    from PySide6.QtGui import QFontDatabase, QFontInfo, QFontMetricsF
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
    assert page.plot_choice.findData("magnitude") == -1
    spectrum = read_spectrum(run.path)
    json.dumps(spectrum, allow_nan=False)
    loaded = read_display(run.path)
    page.show_result(loaded)
    assert [page.plot_choice.tabText(i) for i in range(7)] == [
        "残響時間",
        "インパルス応答",
        "振幅応答",
        "位相応答",
        "スペクトログラム",
        "録音信号",
        "測定の詳細",
    ]
    assert page.plot_choice.currentData() == "ir"
    # 履歴選択時に計算済み。両タブへ何度移っても、計算・読込みを繰り返さない。
    monkeypatch.setattr(results_data, "frequency_response", lambda *_: pytest.fail("FFT on tab"))
    monkeypatch.setattr(
        results_data, "_inspect_measurement_session", lambda *_: pytest.fail("read on tab")
    )
    for index in (2, 3, page.plot_choice.findData("raw"), 1, 3, 2):
        page.plot_choice.setCurrentIndex(index)
        kind = page.plot_choice.currentData()
        assert page.points.series == loaded["plots"][kind]
        if index in (2, 3):
            assert page.points.series == spectrum["plots"][kind]
    details = page.details.toPlainText()
    assert "周波数応答の計算" in details
    assert f"全長IRのFFT（矩形窓）　{spectrum['fft_length']} 点" in details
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


def test_detail_headings_keep_saved_diagnostics_as_plain_text(
    page, tmp_path, apparatus, monkeypatch
):
    _install_capture(monkeypatch)
    run = _run(tmp_path / "測定", apparatus)
    report = read_result(run.path)
    message = '<img src="file:///missing.png"> & <a href="link">通知</a>'
    report["source_warnings"] = [{"code": "test", "message": message}]
    report["document"]["setup"] = {
        "driver": "<b>音声機器</b>",
        "connection_id": "未記録・自動識別 " + "a" * 32,
    }
    page.show_result(report)
    assert page.details.isReadOnly()
    text = page.details.toPlainText()
    assert message in text and "ドライバ名　<b>音声機器</b>" in text
    assert "今回の接続名　測定時の接続のみ（自動識別） " + "a" * 32 in text
    assert "出力予定の信号" in text and "ピーク / RMS" in text and "計画出力" not in text
    assert all(file["path"] in text for file in report["files"])
    assert "録音信号　" in text and "再生後の録音" in text
    doc = page.details.document()
    headings = []
    block = doc.begin()
    while block.isValid():
        cursor = QTextCursor(block)
        if block.blockFormat().headingLevel():
            headings.append(block.text())
            assert cursor.charFormat().fontWeight() == QFont.Weight.Bold
        else:
            assert cursor.charFormat().fontWeight() != QFont.Weight.Bold
            assert not cursor.charFormat().isAnchor()
        block = block.next()
    assert headings == [
        "概要",
        "注意点",
        "録音品質",
        "I/O遅延と補正",
        "保存ファイル",
        "測定条件",
        "機器の設定と配線の記録",
    ]
    assert page.details.textCursor().atStart()
    # 読み替えた結果に前の警告やFFTの情報が残らない。
    page.show_result(read_display(run.path))
    page.show_result(read_result(run.path))
    assert "周波数応答の計算" not in page.details.toPlainText()
    assert message not in page.details.toPlainText()


def test_zero_magnitude_and_phase_remain_distinct(page, tmp_path, apparatus, monkeypatch):
    _install_capture(monkeypatch, lambda r: replace(r, samples=np.zeros_like(r.samples)))
    session = _run(tmp_path / "silent", apparatus, wav=False)
    page.show_result(read_result(session.path))
    assert "全ゼロ" in page.details.toPlainText()
    spectrum = read_display(session.path)
    page.show_result(spectrum)
    page.plot_choice.setCurrentIndex(2)
    assert all(y is None for y in spectrum["plots"]["magnitude"]["y"])
    assert page.points.data(page.points.index(0, 1)) == "−∞"
    alignment = Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
    assert page.table.horizontalHeader().defaultAlignment() == alignment
    for column in (0, 1):
        index = page.points.index(0, column)
        assert page.points.data(index, Qt.ItemDataRole.TextAlignmentRole) == alignment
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
    assert "I/O遅延測定の結果は未選択" in page.details.toPlainText()
    page.show_results([(0, a), (1, b)], b)
    labels = ["A　測定1", "B　測定2"]
    assert [page.table_source.itemText(i) for i in range(2)] == labels
    assert "測定2" in page.details.toPlainText() and "B　音響測定" in page.details.toPlainText()
    assert str(second.path) in page.details.toPlainText()
    assert page.table_source.isHidden()
    page.tabs.setCurrentWidget(page.table)
    assert not page.table_source.isHidden()
    page.tabs.setCurrentWidget(page.details)
    assert page.table_source.isHidden()
    page.tabs.setCurrentWidget(page.table)
    for kind in ("ir", "raw"):
        page.plot_choice.setCurrentIndex(page.plot_choice.findData(kind))
        assert page.table_source.currentText() == labels[1]
        legend = page.figure.axes[0].get_legend()
        assert [item.get_text() for item in legend.get_texts()] == ["A", "B"]
        current, kept = page.figure.axes[0].lines
        assert current.get_linestyle() != kept.get_linestyle()
        assert page.points.series == b["plots"][kind]
        assert a["plots"][kind]["x"][-1] != b["plots"][kind]["x"][-1]
        for line, report in ((kept, a), (current, b)):
            series = report["plots"][kind]
            np.testing.assert_array_equal(line.get_xdata(), series["x"])
            np.testing.assert_array_equal(line.get_ydata(), series["y"])
        page.table_source.setCurrentIndex(0)
        assert page.points.series == a["plots"][kind]
    page.show_result(b)
    assert "音響測定　完了" in page.details.toPlainText()
    assert "測定2" in page.details.toPlainText()
    assert page.table_source.isHidden()
    assert page.points.series == b["plots"]["raw"]
    assert len(page.figure.axes[0].lines) == 1
    assert before == {item: item.read_bytes() for item in tmp_path.rglob("*") if item.is_file()}


def test_long_paths_stay_copyable_without_widening_results(page, tmp_path, apparatus, monkeypatch):
    _install_capture(monkeypatch)
    first = read_result(_run(tmp_path / "a", apparatus, wav=False).path)
    second = read_result(_run(tmp_path / "b", apparatus, wav=False).path)
    # 保存先の長さ制限はOSによって異なる。ここでは表示に渡る文字列だけを長くする。
    first["path"] = "測定/<img src='missing.png'>/" + "a" * 250
    second["path"] = "測定/" + "b" * 250
    page.show_result(first)
    assert first["path"] in page.details.toPlainText()
    assert page.summary.isHidden()
    assert "<img" not in page.details.toHtml()
    assert page.minimumSizeHint().width() < 680
    page.show_results([(0, first), (1, second)], second)
    for i, report in enumerate((first, second), start=1):
        item = page.conditions.table.item(0, i)
        assert report["path"] == item.text()
        assert "<img" not in item.toolTip()
    assert page.minimumSizeHint().width() < 680
    page.show_result(second)
    assert second["path"] in page.details.toPlainText()
    assert page.minimumSizeHint().width() < 680
    page.open_failed(first["path"], f"読み込めません　{first['path']}")
    assert first["path"] in page.summary.accessibleDescription()
    assert page.minimumSizeHint().width() < 680


def test_compare_spectra_ready_without_separate_action(page, tmp_path, apparatus, monkeypatch):
    _install_capture(monkeypatch, lambda r: replace(r, samples=np.zeros_like(r.samples)))
    first = _run(tmp_path / "silent", apparatus, wav=False)
    _install_capture(monkeypatch)
    second = _run(tmp_path / "sound", apparatus, wav=False)
    a, b = read_display(first.path), read_display(second.path)
    page.show_results([(0, a), (1, b)], b)
    page.plot_choice.setCurrentIndex(2)
    assert page.figure.axes[0].get_xscale() == "log"
    assert set(page.figure.axes[0].lines[1].get_ydata()) == {-120}
    page.table_source.setCurrentIndex(0)
    assert page.points.data(page.points.index(0, 1)) == "−∞"
    page.plot_choice.setCurrentIndex(page.plot_choice.findData("phase"))
    assert all(line.get_linestyle() == "None" for line in page.figure.axes[0].lines)
    page.table_source.setCurrentIndex(0)
    assert page.points.data(page.points.index(0, 1)) == "未定義"


def test_compare_only_common_quantities_and_clear_after_open_error(
    page, tmp_path, apparatus, monkeypatch
):
    _install_capture(monkeypatch)
    level = _run(tmp_path / "level", apparatus, mode="level_check", wav=False)
    measure = _run(tmp_path / "measure", apparatus, wav=False)
    a, b = read_display(level.path), read_display(measure.path)
    page.show_results([(0, a), (1, b)], b)
    assert page.plot_choice.currentData() == "raw"
    assert len(page.figure.axes[0].lines) == 2
    page.plot_choice.setCurrentIndex(page.plot_choice.findData("ir"))
    assert page.table_source.isHidden()
    assert "A はインパルス応答がない" in page.comparison_note.text()
    assert len(page.figure.axes[0].lines) == 1
    page.plot_choice.setCurrentIndex(page.plot_choice.findData("raw"))
    assert len(page.figure.axes[0].lines) == 2
    page.table_source.setCurrentIndex(0)
    page.open_failed("別のフォルダ", "読めません")
    assert not page.figure.axes and page.points.rowCount() == 0
    assert page.comparison_note.isHidden()
    assert page.tabs.indexOf(page.conditions) < 0
    assert page.table_source.count() == 0


def test_table_follows_session_across_renumber_and_detail_selection(
    page, tmp_path, apparatus, monkeypatch
):
    _install_capture(monkeypatch)
    a, b, c = [read_display(_run(tmp_path / name, apparatus, wav=False).path) for name in "123"]
    page.show_results(list(enumerate([a, b, c])), c)
    page.tabs.setCurrentWidget(page.table)
    page.table_source.setCurrentIndex(1)
    assert page.points.series is b["plots"]["ir"]
    page.show_results([(0, b), (1, c)], c)
    assert page.table_source.currentData() == "A"
    assert page.points.series is b["plots"]["ir"]
    page.show_results([(0, b), (1, c)], b)
    page.show_results([(0, b), (1, c)], c)
    assert page.table_source.currentData() == "B"
    assert page.points.series is c["plots"]["ir"]


def test_spectrum_failure_keeps_time_domain_tabs(page, tmp_path, apparatus, monkeypatch):
    _install_capture(monkeypatch)
    run = _run(tmp_path / "波形", apparatus, wav=False)

    def fail(*args, **kwargs):
        raise MemoryError()

    monkeypatch.setattr(results_data, "frequency_response", fail)
    page.show_result(read_display(run.path))
    assert page.plot_choice.currentData() == "ir"
    assert page.plot_choice.findData("magnitude") < 0
    assert page.plot_choice.findData("phase") < 0
    assert "メモリ" in page.comparison_note.text()
    page.plot_choice.setCurrentIndex(page.plot_choice.findData("raw"))
    assert page.points.rowCount() > 0


def test_correction_status_distinguishes_selection_and_application(
    page, tmp_path, apparatus, monkeypatch, saved_calibration
):
    _, selected, setup = saved_calibration
    # 電気ループバックとマイクで経路が異なることを、補正の成否と区別する。
    setup = replace(setup, input_mode="microphone")
    options = {"setup": setup.to_dict(), "calibration_selection": selected, "wav": False}
    _capture_delayed(monkeypatch, 8)
    applied = _run(tmp_path / "applied", apparatus, **options)
    page.show_result(read_result(applied.path))
    assert "主ピークの時刻からI/O遅延を差し引きました（暫定）" in page.details.toPlainText()
    assert "I/O遅延を含む元の波形" in page.plot_note.text()
    page.show_result(read_display(applied.path))
    page.plot_choice.setCurrentIndex(page.plot_choice.findData("phase"))
    assert "I/O遅延測定時と経路の記録が異なります" in page.phase.note.text()
    assert "I/O遅延測定時と経路の記録が異なる" in page.details.toPlainText()
    page.phase.toggle.click()
    assert "暫定補正" in page.phase.state.text()
    assert "I/O遅延測定時と経路の記録が異なります" in page.phase.note.text()
    _install_capture(monkeypatch, lambda r: replace(r, reported_input_latency_s=0.03))
    failed = _run(tmp_path / "failed", apparatus, **options)
    page.show_result(read_result(failed.path))
    assert (
        "I/O遅延測定の結果を選びましたが、I/O遅延を補正できませんでした。"
        in page.details.toPlainText()
    )
    page.show_result(read_display(failed.path))
    page.plot_choice.setCurrentIndex(page.plot_choice.findData("phase"))
    assert not page.phase.toggle.isEnabled()
    assert "I/O遅延を補正できませんでした" in page.phase.note.text()


def test_missing_wav_and_corrupt_master_are_separate(page, tmp_path, apparatus, monkeypatch):
    _install_capture(monkeypatch)
    run = _run(tmp_path / "level", apparatus, mode="level_check")
    next((run.path / "result").rglob("*.wav")).unlink()
    report = read_result(run.path)
    report["source_warnings"] = [{"code": "source_issue", "message": "励振元のWAV"}]
    page.show_result(report)
    assert set(report["plots"]) == {"raw"}
    assert "WAV ファイルを確認できませんでした" in page.details.toPlainText()
    assert "今回読み込んだ測定信号" in page.details.toPlainText()
    assert report["document"]["result_verified"]
    assert page.plot_choice.findData("magnitude") < 0
    next((run.path / "raw").rglob("*.npy")).unlink()
    with pytest.raises((OSError, ValueError)):
        read_result(run.path)
    page.open_failed(str(run.path), "必須NPYの欠落")
    assert page.plot_choice.isHidden() and page.plot_choice.currentData() is None
    assert page.points.rowCount() == 0
    assert "保存データを確認できませんでした" in page.summary.text() and not page.summary.isHidden()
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
    assert "中断" in page.details.toPlainText()
    assert "全長IR 保存なし" in page.details.toPlainText()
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
    (entry,) = read_history(tmp_path)["entries"]
    assert entry["kind"] == "level_check" and entry["has_raw"]
    page.show_result(read_result(run.path))
    assert "品質診断の記録なし" in page.details.toPlainText()
    assert "参照したI/O遅延測定・代表候補の記録ID　記録なし" in page.details.toPlainText()


def test_stable_io_delay_still_reports_provisional_correction(
    page, tmp_path, loopback_apparatus, monkeypatch
):
    test_loopback._install_capture(monkeypatch)
    run = test_loopback._run(tmp_path / "stable", loopback_apparatus, bounded=True, wav=False)
    opened = read_result(run.path)
    page.show_result(opened)
    details = page.details.toPlainText()
    assert opened["document"]["calibration"]["status"] == "stable_provisional"
    assert "全試行の判定 安定" in details and "安定（暫定）" not in details
    assert "補正値は暫定です" in details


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
    assert "全試行の判定 不安定" in page.details.toPlainText()
    details = page.details.toPlainText()
    assert "I/O遅延測定の結果" in details and "各試行と保存ファイル" in details
    assert f"I/O遅延測定の保存先　{opened['document']['result_bundle']['path']}" in details
    assert "校正" not in details
    assert "遅延の最大値と最小値の差" in details and "サンプル" in details
    assert "代表候補 8 / 10" in details
    assert details.count("RIR測定前に測ったI/O遅延だけを使うため") == 1
    assert "provisional_pre_only" not in details and "代表候補の記録ID" in details
    for trial in run.attempts:
        assert trial.trial_id in details
    assert not page.calibration_button.isHidden()
    assert page.calibration_button.text() == "このI/O遅延測定の結果を測定画面で確認"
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
    assert "I/O遅延測定結果の保存なし" in page.details.toPlainText()
    assert "録音信号 trial-005" in page.details.toPlainText()
    assert page.calibration_button.isHidden()
