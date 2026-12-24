"""実際の測定データ一覧から表示を切り替え、タブと操作欄の位置を確認する。"""

from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QFileDialog

from tests.test_acquisition import setup as setup
from tests.test_gui_gate_workflow import _wait as wait_gate
from tests.test_gui_history_workflow import _click, _scan
from tests.test_gui_history_workflow import sessions as sessions
from tests.test_gui_history_workflow import window as window
from tests.test_gui_spectrogram import _wait as wait_map
from tests.test_gui_workflow import wait_for_display
from tests.test_measurement import apparatus as apparatus
from tests.test_measurement import saved_calibration as saved_calibration


def test_tabs_stay_above_each_views_controls(qapp, window, sessions, monkeypatch):
    window.resize(1300, 830)
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *_: str(sessions / "測定01"))
    _scan(window)
    wait_for_display(window)
    page = window.results
    bar = page.tabs.tabBar()

    def position(widget):
        return widget.mapTo(window, QPoint())

    def tab_positions():
        qapp.processEvents()
        return position(page.plot_choice), page.plot_choice.height()

    initial = tab_positions()
    for name in ("測定02", "測定03"):
        _click(window.history, name)
    wait_for_display(window)
    page.gate.toggle.click()
    wait_gate(page.gate)
    table_positions = []
    primary = page.plot_choice
    for key, view in (
        ("decay", page.decay),
        ("ir", page.graph),
        ("spectrogram", page.spectrogram),
        ("details", page.details),
        ("conditions", page.conditions),
        ("magnitude", page.graph),
        ("phase", page.graph),
        ("raw", page.graph),
    ):
        tab = primary.findData(key)
        assert tab >= 0
        QTest.mouseClick(primary, Qt.MouseButton.LeftButton, pos=primary.tabRect(tab).center())
        if view is page.spectrogram:
            wait_map(view)
            assert page.map_source.isVisible()
        assert tab_positions() == initial
        assert primary.currentIndex() == tab
        assert page.tabs.currentWidget() is view
        assert not page.summary.isVisible()
        assert not window.stop.isVisible() and not window.activity.isVisible()
        bottom = position(primary).y() + primary.height()
        assert position(view).y() >= bottom
        for control in (page.map_source, page.gate, page.phase, page.comparison_note):
            if control.isVisible():
                assert bottom <= position(control).y() < position(view).y()
        if view is not page.graph:
            assert not bar.isVisible() and not page.options.isVisible()
            continue
        assert bar.isVisible() and bar.currentIndex() == 0
        QTest.mouseClick(bar, Qt.MouseButton.LeftButton, pos=bar.tabRect(1).center())
        qapp.processEvents()
        assert page.tabs.currentWidget() is page.table
        assert page.table_source.isVisible() and page.table_source.count() == 3
        table_positions.append(position(page.table_source))
        QTest.mouseClick(bar, Qt.MouseButton.LeftButton, pos=bar.tabRect(0).center())
    assert all(pos == table_positions[0] for pos in table_positions)


def test_child_tab_shortcuts_work_from_numeric_table(qapp, window, sessions, monkeypatch):
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *_: str(sessions / "測定01"))
    _scan(window)
    wait_for_display(window)
    page = window.results
    page.plot_choice.setCurrentIndex(2)
    page.tabs.setCurrentWidget(page.table)
    page.table.setFocus()
    qapp.processEvents()
    ctrl = Qt.KeyboardModifier.ControlModifier
    QTest.keyClick(page.table, Qt.Key.Key_Tab, ctrl)
    assert page.tabs.currentWidget() is page.details
    page.details.setFocus()
    QTest.keyClick(page.details, Qt.Key.Key_Tab, ctrl | Qt.KeyboardModifier.ShiftModifier)
    assert page.tabs.currentWidget() is page.table
    assert page.tabs.tabBar().currentIndex() == 1


def test_help_moves_to_field_without_changing_values_or_starting_audio(window, qapp):
    from pyrir.gui.guide import open_guide

    page = window.measurement
    original = {name: field.text() for name, field in page.sweep.items()}
    for key, dest, toggle in (
        ("p08", 0, page.show_details),
        ("driver-name", 2, page.record_toggle),
        ("p20", 2, page.search_toggle),
        ("calibration-id", 2, page.reference_toggle),
        ("p56", 1, None),
    ):
        dialog = open_guide(window, key)
        qapp.processEvents()
        assert dialog.jump.isVisible()
        dialog.jump.click()
        qapp.processEvents()
        assert window.pages.currentWidget() is page
        assert page.tabs.currentIndex() == dest
        if toggle:
            assert toggle.isChecked()
    dialog = open_guide(window, "p43")
    dialog.jump.click()
    qapp.processEvents()
    assert window.pages.currentWidget() is window.connection
    assert window.connection.details_toggle.isChecked()
    assert not window.runner.requests
    assert original == {name: field.text() for name, field in page.sweep.items()}


def test_compare_and_select_when_list_hidden(window, sessions, monkeypatch, qapp):
    from pyrir.gui.guide import open_guide

    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *_: str(sessions / "測定01"))
    _scan(window)
    wait_for_display(window)
    header = window.session_header
    header.compare.click()
    assert window.history.isVisible()
    _click(window.history, "測定02", 1)
    _click(window.history, "測定03", 1)
    wait_for_display(window)
    header.list_button.click()
    assert not window.history.isVisible()
    assert header.target.isVisible() and header.target.count() == 3
    header.target.activated.emit(1)
    assert window.history.current_entry()["path"] == str(sessions / "測定02")
    assert [row["path"] for row in window.history.checked_rows()] == [
        str(sessions / name) for name in ("測定01", "測定02", "測定03")
    ]
    open_guide(window, "phase-delay").jump.click()
    qapp.processEvents()
    assert window.results.plot_choice.currentData() == "phase"
    assert window.results.phase.isVisible()
    window.results.expand.click()
    assert window.expanded and not window.toolbar.isVisible() and not window.header.isVisible()
    QTest.keyClick(window, Qt.Key.Key_Escape)
    assert not window.expanded and window.toolbar.isVisible() and not window.history.isVisible()
    header.compare.click()
    assert not header.target.isVisible()
    assert [row["path"] for row in window.history.checked_rows()] == [str(sessions / "測定02")]
