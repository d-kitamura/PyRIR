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
        return position(page.plot_choice), position(bar), bar.height()

    initial = tab_positions()
    for name in ("測定02", "測定03"):
        _click(window.history, name)
    wait_for_display(window)
    page.gate.toggle.click()
    wait_gate(page.gate)
    table_positions = []
    for index in (1, 2, 3, 0):
        page.plot_choice.setCurrentIndex(index)
        views = [page.graph, page.table, page.details, page.conditions]
        if index in (0, 1):
            views.insert(1, page.spectrogram)
        if index == 1:
            views.insert(2, page.decay)
        for view in views:
            qapp.processEvents()
            tab = page.tabs.indexOf(view)
            assert tab >= 0
            QTest.mouseClick(bar, Qt.MouseButton.LeftButton, pos=bar.tabRect(tab).center())
            if view is page.spectrogram:
                wait_map(view)
            assert tab_positions() == initial
            assert bar.currentIndex() == page.tabs.currentIndex() == tab
            assert page.tabs.currentWidget() is view
            assert not page.summary.isVisible()
            assert not window.stop.isVisible() and not window.activity.isVisible()
            bottom = position(bar).y() + bar.height()
            assert position(view).y() >= bottom
            if view is page.table:
                assert page.table_source.isVisible() and page.table_source.count() == 3
                table_positions.append(position(page.table_source))
            elif view is not page.graph:
                assert not page.options.isVisible()
            for control in (page.table_source, page.gate, page.phase, page.comparison_note):
                if control.isVisible():
                    assert bottom <= position(control).y() < position(view).y()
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
    assert page.tabs.tabBar().currentIndex() == page.tabs.indexOf(page.table)
