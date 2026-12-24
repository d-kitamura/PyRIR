"""結果の切替操作を、模擬録音から保存・検査した実際の表示用データで確認する。"""

import json
from unittest.mock import Mock

import numpy as np
import pytest
from matplotlib.backend_bases import MouseEvent
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest

from pyrir.correction import CorrectionMemoryError
from pyrir.gui import results_data
from pyrir.gui.common import help_topic
from pyrir.gui.results_data import read_display
from pyrir.storage import StorageError
from tests.test_gui_phase_data import applied as applied
from tests.test_gui_results import page as page
from tests.test_measurement import _capture_delayed, _run
from tests.test_measurement import apparatus as apparatus
from tests.test_measurement import saved_calibration as saved_calibration
from tests.test_measurement_bounded import _measure
from tests.test_measurement_bounded import bounded_source as bounded_source


@pytest.fixture
def plain(monkeypatch, tmp_path, apparatus):
    _capture_delayed(monkeypatch, 6)
    return read_display(_run(tmp_path / "校正なし", apparatus, wav=False).path)


def _select_phase(page):
    tabs = page.plot_choice
    assert tabs.currentData() == "ir"
    assert page.phase.isHidden() and not page.phase.toggle.isChecked()
    # 補正の有無は同じ親タブ内で切り替える。
    assert [tabs.tabData(i) for i in range(tabs.count())] == [
        "decay",
        "ir",
        "magnitude",
        "phase",
        "spectrogram",
        "raw",
        "details",
        "conditions",
    ]
    assert tabs.isTabEnabled(3)
    tabs.setCurrentIndex(3)
    assert not page.phase.isHidden() and page.phase.state.text() == "未補正"


def _check_series(page, expected):
    """グラフの記号ごとに独自の周波数格子と位相を照合し、表にも同じ候補だけを許す。"""
    axes = page.figure.axes[0]
    assert len(axes.lines) == len(expected)
    assert {line.get_label() for line in axes.lines} == set(expected)
    for line in axes.lines:
        series = expected[line.get_label()]
        assert line.get_linestyle() == "None"
        np.testing.assert_array_equal(line.get_xdata(), series["x"])
        np.testing.assert_array_equal(line.get_ydata(), series["y"])
    source = page.table_source
    assert [source.itemData(i) for i in range(source.count())] == list(expected)
    assert page.points.series == expected[source.currentData()]


def test_phase_toggle_updates_graph_and_selected_row_without_new_fft(page, applied, monkeypatch):
    assert page.phase.isHidden() and not page.phase.toggle.isEnabled()
    fft = Mock(wraps=results_data.frequency_response)
    monkeypatch.setattr(results_data, "frequency_response", fft)
    report = read_display(applied.path)
    fft.assert_called_once()
    page.show_result(report)
    _select_phase(page)
    plots = report["plots"]
    assert help_topic(page.phase.toggle) == "p22"
    delay = applied.delay_analysis["reference"]["delay_s"]
    assert f"{delay * 1000:.6f} ms" in page.phase.note.text()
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
        _check_series(page, {"A": plots[kind]})
    page.phase.toggle.click()
    page.plot_choice.setCurrentIndex(page.plot_choice.findData("magnitude"))
    assert page.phase.isHidden() and page.points.series == plots["magnitude"]
    fft.assert_called_once()


def test_phase_toggle_keeps_zoomed_frequency_grid_and_both_axes(page, applied):
    report = read_display(applied.path)
    page.show_result(report)
    _select_phase(page)
    page.canvas.draw()
    axes = page.figure.axes[0]
    x, y = axes.transData.transform((200, 40))
    wheel = MouseEvent("scroll_event", page.canvas, x, y, step=4, key="control")
    page.canvas.callbacks.process("scroll_event", wheel)
    assert page.zoom.active and len(page.points.series["x"]) < len(report["plots"]["phase"]["x"])
    frequencies = page.points.series["x"]
    limits = axes.get_xlim(), axes.get_ylim()
    page.phase.toggle.click()
    corrected = page.figure.axes[0]
    assert (corrected.get_xlim(), corrected.get_ylim()) == limits
    assert page.points.series["x"] == frequencies
    np.testing.assert_array_equal(corrected.lines[0].get_ydata(), page.points.series["y"])
    page.reset_zoom.click()
    assert page.points.series == report["plots"]["phase_corrected"]


def test_corrected_comparison_keeps_each_reference_and_selected_table(
    page, applied, plain, tmp_path, apparatus, monkeypatch, bounded_source
):
    candidate = _measure(monkeypatch, tmp_path, apparatus, bounded_source)
    first = read_display(applied.path)
    third = read_display(candidate.path)
    page.show_result(first)
    _select_phase(page)
    page.tabs.setCurrentWidget(page.table)
    page.phase.toggle.click()
    # 追加読込が終わった後も、選んでいたAの数値表と補正状態を保つ。Bは校正なし。
    page.show_results([(0, first), (1, plain), (2, third)], first)
    assert page.tabs.currentWidget() is page.table and page.phase.toggle.isChecked()
    assert page.table_source.currentData() == "A"
    assert not page.table_source.isHidden() and "B" in page.comparison_note.text()
    _check_series(
        page, {"A": first["plots"]["phase_corrected"], "C": third["plots"]["phase_corrected"]}
    )
    original = applied.delay_analysis["reference"]["delay_s"]
    assert f"A {original * 1000:.6f} ms" in page.phase.note.text()
    delay = candidate.delay_analysis["reference_delay_s"]
    assert f"C {delay * 1000:.6f} ms" in page.phase.note.text()
    assert "代表候補 8/10 回、全体は不安定" in page.phase.note.text()
    # 未補正に戻して系列が増えても、数値表は選択中のCを示す。
    page.table_source.setCurrentIndex(page.table_source.findData("C"))
    page.phase.toggle.click()
    assert page.table_source.currentData() == "C"
    assert page.comparison_note.isHidden()
    _check_series(
        page,
        {"A": first["plots"]["phase"], "B": plain["plots"]["phase"], "C": third["plots"]["phase"]},
    )


@pytest.mark.parametrize("plain_first", [True, False])
def test_never_mix_corrected_and_uncorrected_phases(page, applied, plain, plain_first):
    calibrated = read_display(applied.path)
    first, second = (plain, calibrated) if plain_first else (calibrated, plain)
    missing, available = ("A", "B") if plain_first else ("B", "A")
    page.show_results([(0, first), (1, second)], second)
    _select_phase(page)
    page.tabs.setCurrentWidget(page.table)
    uncorrected = {"A": first["plots"]["phase"], "B": second["plots"]["phase"]}
    _check_series(page, uncorrected)
    # 詳細や数値表の対象に補正がなくても、他の測定の補正を表示できる。
    page.table_source.setCurrentIndex(page.table_source.findData(missing))
    assert page.phase.toggle.isEnabled()
    page.phase.toggle.click()
    _check_series(page, {available: calibrated["plots"]["phase_corrected"]})
    assert page.table_source.isHidden()
    assert not page.comparison_note.isHidden() and missing in page.comparison_note.text()
    page.phase.toggle.click()
    _check_series(page, uncorrected)
    assert not page.table_source.isHidden() and page.comparison_note.isHidden()
    # 最後の補正可能な系列を外すと、チェックを残さず未補正へ戻る。
    page.phase.toggle.click()
    page.show_result(plain)
    assert not page.phase.toggle.isEnabled() and not page.phase.toggle.isChecked()
    assert "I/O遅延が「未選択」" in page.phase.note.text()
    _check_series(page, {"A": plain["plots"]["phase"]})


def test_correction_error_explained_without_hiding_uncorrected_phase(page, applied, monkeypatch):
    def no_budget(*args):
        raise CorrectionMemoryError(1024, 512)

    monkeypatch.setattr(results_data, "correct_frequency_response", no_budget)
    report = read_display(applied.path)
    page.show_result(report)
    _select_phase(page)
    assert report["phase_issue"] and report["phase_issue"] == page.phase.note.text()
    assert not page.phase.toggle.isEnabled()
    _check_series(page, {"A": report["plots"]["phase"]})


def test_changed_source_rejected_without_reusing_previous_plot(page, applied):
    page.show_result(read_display(applied.path))
    _select_phase(page)
    page.phase.toggle.click()
    # FFTも正本検査と同じ読込で作る。再選択時に参照値の改変を受け入れない。
    index = applied.path / "session.json"
    doc = json.loads(index.read_bytes())
    doc["delay_analysis"]["reference"]["median_samples"] += 1
    index.write_text(json.dumps(doc), encoding="utf-8")
    with pytest.raises(StorageError) as error:
        read_display(applied.path)
    page.open_failed(str(applied.path), str(error.value))
    assert page.phase.isHidden() and not page.phase.toggle.isChecked()
    assert page.plot_choice.findData("phase") == -1
    assert not page.figure.axes and page.points.rowCount() == 0
