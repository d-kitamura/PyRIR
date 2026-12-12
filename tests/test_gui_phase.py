"""結果の切替操作を、模擬録音から保存・検査した実際の表示用データで確認する。"""

import numpy as np
import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest

from pyrir.gui.common import help_topic
from pyrir.gui.results_data import read_result, read_spectrum
from tests.test_gui_phase_data import applied as applied
from tests.test_gui_results import page as page
from tests.test_measurement import _capture_delayed, _run
from tests.test_measurement import apparatus as apparatus
from tests.test_measurement import saved_calibration as saved_calibration
from tests.test_measurement_bounded import _measure
from tests.test_measurement_bounded import bounded_source as bounded_source


def _open_phase(page, run, *, keep=False):
    page.show_result(read_result(run.path))
    assert page.phase.isHidden() and not page.phase.toggle.isChecked()
    if keep:
        page.keep_button.click()
    spectrum = read_spectrum(run.path)
    page.show_spectrum(spectrum)
    assert page.phase.isHidden()
    page.plot_choice.setCurrentIndex(page.plot_choice.findData("phase"))
    assert not page.phase.isHidden() and page.phase.state.text() == "未補正"
    return spectrum["plots"]


def test_phase_toggle_updates_graph_and_selected_row_without_new_fft(page, applied):
    requests = []
    page.spectrum_requested.connect(requests.append)
    plots = _open_phase(page, applied)
    assert help_topic(page.phase.toggle) == "p22"
    delay = applied.delay_analysis["reference"]["delay_s"]
    assert f"{delay * 1000:.6f} ms" in page.phase.note.text()
    assert page.plot_choice.findData("phase_corrected") == -1
    assert page.points.series == plots["phase"]
    page.tabs.setCurrentWidget(page.table)
    page.table.setCurrentIndex(page.points.index(732, 1))
    hz = page.points.index(732, 0).data()
    for kind, state in (("phase_corrected", "暫定補正"), ("phase", "未補正")):
        QTest.keyClick(page.phase.toggle, Qt.Key.Key_Space)
        assert page.phase.state.text() == state
        assert page.table.currentIndex().row() == 732
        assert page.points.index(732, 0).data() == hz
        assert page.table.currentIndex().data() == f"{plots[kind]['y'][732]:.12g}"
        axes = page.figure.axes[0]
        assert state in axes.get_ylabel() == page.points.headerData(1, Qt.Orientation.Horizontal)
        assert axes.get_xscale() == "log" and axes.get_ylim() == (-185, 185)
        (line,) = axes.lines
        assert line.get_linestyle() == "None"
        np.testing.assert_array_equal(line.get_xdata(), plots[kind]["x"])
        np.testing.assert_array_equal(line.get_ydata(), plots[kind]["y"])
    page.phase.toggle.click()
    page.plot_choice.setCurrentIndex(page.plot_choice.findData("magnitude"))
    assert page.phase.isHidden() and page.points.series == plots["magnitude"]
    page.open_failed("別の結果", "読込失敗")
    assert page.phase.isHidden() and not page.phase.toggle.isChecked()
    assert not requests


def test_corrected_comparison_keeps_each_reference_and_selected_table(
    page, applied, tmp_path, apparatus, monkeypatch, bounded_source
):
    candidate = _measure(monkeypatch, tmp_path, apparatus, bounded_source)
    first = _open_phase(page, applied, keep=True)
    page.phase.toggle.click()
    second = _open_phase(page, candidate)
    page.tabs.setCurrentWidget(page.table)
    page.table_source.setCurrentIndex(page.table_source.findData("A"))
    page.phase.toggle.click()
    original = applied.delay_analysis["reference"]["delay_s"]
    assert f"A {original * 1000:.6f} ms" in page.phase.note.text()
    delay = candidate.delay_analysis["reference_delay_s"]
    assert f"B {delay * 1000:.6f} ms" in page.phase.note.text()
    assert "代表候補 8/10 回、全体は不安定" in page.phase.note.text()
    assert page.table_source.currentData() == "A"
    assert page.points.series == first["phase_corrected"]
    current, kept = page.figure.axes[0].lines
    np.testing.assert_array_equal(current.get_ydata(), second["phase_corrected"]["y"])
    np.testing.assert_array_equal(kept.get_ydata(), first["phase_corrected"]["y"])
    page.phase.toggle.click()
    assert page.points.series == first["phase"]


@pytest.mark.parametrize("plain_first", [True, False])
def test_never_mix_corrected_and_uncorrected_phases(
    page, applied, tmp_path, apparatus, monkeypatch, plain_first
):
    _capture_delayed(monkeypatch, 6)
    plain = _run(tmp_path / "校正なし", apparatus, wav=False)
    first, second = (plain, applied) if plain_first else (applied, plain)
    _open_phase(page, first, keep=True)
    plots = _open_phase(page, second)
    page.tabs.setCurrentWidget(page.table)
    assert len(page.figure.axes[0].lines) == 2
    if plain_first:
        page.table_source.setCurrentIndex(page.table_source.findData("A"))
        page.phase.toggle.click()
        assert len(page.figure.axes[0].lines) == 1
        assert page.table_source.isHidden() and page.points.series == plots["phase_corrected"]
        assert "Bだけ" in page.comparison_note.text()
        page.phase.toggle.click()
    else:
        assert not page.phase.toggle.isEnabled()
        assert "校正を選んでいません" in page.phase.note.text()
    assert page.points.series == plots["phase"]
    assert len(page.figure.axes[0].lines) == 2 and not page.table_source.isHidden()


def test_changed_source_rejected_and_correction_error_explained(page, applied):
    page.show_result(read_result(applied.path))
    spectrum = read_spectrum(applied.path)
    for key in ("session_id", "result_bundle", "delay_analysis"):
        with pytest.raises(ValueError, match="取得元"):
            page.show_spectrum({**spectrum, key: None})
        assert page.plot_choice.findData("phase") == -1
    spectrum["plots"].pop("phase_corrected")
    spectrum["phase_issue"] = "位相の補正に必要なメモリが足りません。"
    page.show_spectrum(spectrum)
    page.plot_choice.setCurrentIndex(page.plot_choice.findData("phase"))
    assert not page.phase.toggle.isEnabled() and page.phase.note.text() == spectrum["phase_issue"]
    assert page.points.series == spectrum["plots"]["phase"]
