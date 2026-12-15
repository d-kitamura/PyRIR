"""保存済みのRIRの選び直し、複数比較と遅延読込中の操作。"""

from time import monotonic, sleep

from PySide6.QtWidgets import QApplication, QFileDialog

from pyrir.gui import _phase_delay, results_data
from pyrir.gui._delay_reference import DelayReference
from pyrir.gui.common import help_topic
from pyrir.gui.results_data import read_display
from tests.test_gui_phase import _check_series, _select_phase
from tests.test_gui_phase import plain as plain
from tests.test_gui_phase_data import _check_response
from tests.test_gui_phase_data import applied as applied
from tests.test_gui_results import page as page
from tests.test_measurement import apparatus as apparatus
from tests.test_measurement import saved_calibration as saved_calibration


def _activate(phase, index):
    combo = phase.source
    combo.setCurrentIndex(index)
    combo.activated.emit(index)
    end = monotonic() + 10
    while phase.delays.pending:
        assert monotonic() < end
        sleep(0.01)
        QApplication.processEvents()


def _delay(path, block_id):
    return DelayReference(path, "block", "record", 1.25 / 1024, "安定")


def test_replace_saved_reference_from_folder_and_restore(page, applied, monkeypatch, tmp_path):
    original = read_display(applied.path)
    page.show_result(original)
    _select_phase(page)
    phase = page.phase
    assert help_topic(phase.source) == "phase-delay"
    assert phase.target.isHidden()
    assert phase.source.itemText(1) == "別のフォルダを選択…"
    external = str(tmp_path / "後から測った遅延")
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *_: external)
    monkeypatch.setattr(_phase_delay, "load_delay_reference", _delay)
    _activate(phase, 1)
    assert phase.source.currentData() == external and phase.toggle.isChecked()
    assert "1.220703 ms" in phase.note.text() and external in page.details.toPlainText()
    _check_response(page.points.series, applied.response, 1.25)
    phase.toggle.click()
    _check_response(page.points.series, applied.response, 0)
    phase.toggle.click()
    _activate(phase, 0)
    _check_series(page, {"A": original["plots"]["phase_corrected"]})
    assert (
        phase.source.currentText() == "測定時の設定" and external not in page.details.toPlainText()
    )


def test_comparison_selects_delay_per_rir_and_handles_cancel_and_error(
    page, applied, plain, monkeypatch, tmp_path
):
    other = read_display(applied.path)
    page.show_results([(0, other), (1, plain)], other)
    _select_phase(page)
    phase = page.phase
    assert not phase.target.isHidden() and help_topic(phase.target) == "phase-target"
    phase.target.setCurrentIndex(1)
    assert phase.target.currentText() == "B"
    external = str(tmp_path / "I-O")
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *_: external)
    monkeypatch.setattr(_phase_delay, "load_delay_reference", _delay)
    _activate(phase, 1)
    assert phase.toggle.isChecked()
    corrected = page._plotted["B"]["plots"]["phase_corrected"]
    _check_series(page, {"A": other["plots"]["phase_corrected"], "B": corrected})
    phase.target.setCurrentIndex(0)
    assert phase.source.currentText() == "測定時の設定"
    phase.target.setCurrentIndex(1)
    assert phase.source.currentData() == external
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *_: "")
    _activate(phase, 2)
    assert phase.source.currentData() == external and phase.feedback.isHidden()
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *_: "broken")

    def bad(*args):
        raise ValueError("保存結果を確認できません。")

    monkeypatch.setattr(_phase_delay, "load_delay_reference", bad)
    _activate(phase, 2)
    assert phase.source.currentData() == external and not phase.feedback.isHidden()
    assert "保存結果を確認できません" in phase.feedback.text()
    _check_series(page, {"A": other["plots"]["phase_corrected"], "B": corrected})
    _activate(phase, 0)
    _check_series(page, {"A": other["plots"]["phase_corrected"]})
    assert "B" in page.comparison_note.text()


def test_late_result_does_not_apply_to_new_rir_or_reopened_file(page, applied, plain, monkeypatch):
    tasks = []

    class Pool:
        def start(self, task):
            tasks.append(task)

    monkeypatch.setattr(_phase_delay.QThreadPool, "globalInstance", lambda: Pool())
    monkeypatch.setattr(_phase_delay, "load_delay_reference", _delay)
    page.show_result(plain)
    _select_phase(page)
    phase = page.phase
    phase.set_sources([{"path": "source", "session_id": "id"}])
    phase.source.activated.emit(1)
    assert not phase.source.isEnabled()
    page.show_result(read_display(applied.path))
    assert phase.source.isEnabled()
    tasks.pop().run()
    assert not phase.toggle.isChecked() and phase.source.currentIndex() == 0
    page.show_result(read_display(plain["path"]))
    assert not phase.toggle.isEnabled() and phase.source.currentIndex() == 0


def test_no_fallback_to_saved_delay_when_selected_correction_fails(page, applied, monkeypatch):
    original = read_display(applied.path)
    page.show_result(original)
    _select_phase(page)
    phase = page.phase
    phase.set_sources([{"path": "source", "session_id": "id"}])
    monkeypatch.setattr(_phase_delay, "load_delay_reference", _delay)

    def no_memory(*args):
        raise MemoryError

    monkeypatch.setattr(results_data, "with_phase_delay", no_memory)
    _activate(phase, 1)
    assert not phase.toggle.isEnabled() and "メモリ" in phase.note.text()
    _check_series(page, {"A": original["plots"]["phase"]})
    _activate(phase, 0)
    _check_series(page, {"A": original["plots"]["phase_corrected"]})


def test_many_rirs_show_selected_delay_on_target_change(page, applied, plain):
    first = read_display(applied.path)
    others = [{**plain, "path": f"RIR{i}"} for i in range(3)]
    page.show_results(list(enumerate([first, *others])), first)
    _select_phase(page)
    focus = []
    page.phase.target_chosen.connect(focus.append)
    expected = f"A {applied.delay_analysis['reference']['delay_s'] * 1000:.6f} ms"
    assert expected in page.phase.note.text()
    page.phase.target.setCurrentIndex(1)
    assert focus == ["RIR0"]
    assert "B 補正なし" in page.phase.note.text()
    assert expected in page.phase.note.toolTip()
    page.phase.target.setCurrentIndex(0)
    assert expected in page.phase.note.text()
