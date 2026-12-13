"""共通テーマでの入力欄の配置と、マウスで操作できる範囲を実際の画面で確認する。"""

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QCheckBox,
    QPushButton,
    QStyle,
    QStyleOptionSlider,
    QStyleOptionSpinBox,
)

from pyrir.gui.common import help_topic
from pyrir.gui.guide import GuideDialog, guide_topics
from pyrir.gui.results_data import read_display
from tests.test_audio_devices import backend as backend
from tests.test_audio_devices import inventory as inventory
from tests.test_gui_connection import _wasapi
from tests.test_gui_dropdown import window as window
from tests.test_measurement import _install_capture, _run
from tests.test_measurement import apparatus as apparatus


def _assert_similar_heights(combo, *controls):
    # 書体やOSによる寸法の差は許し、同じ画面の選択欄から大きく外れた場合を拾う。
    tolerance = combo.fontMetrics().height() / 3
    for control in controls:
        assert abs(control.height() - combo.height()) <= tolerance, control


def test_numeric_field_keeps_its_text_in_place_on_focus(qapp, window):
    window.navigation.button(1).click()
    page = window.measurement
    field = page.sweep["post_silence_s"]
    page.method.setFocus()
    qapp.processEvents()
    _assert_similar_heights(page.method, field, page.level, page.measure, window.stop)
    assert not field.hasFocus()
    before = field.geometry(), field.cursorRect()
    field.setFocus()
    qapp.processEvents()
    assert field.hasFocus()
    assert (field.geometry(), field.cursorRect()) == before


def test_help_target_and_f1_open_the_same_field(qapp, window):
    window.navigation.button(1).click()
    page = window.measurement
    field = page.sweep["post_silence_s"]
    button = next(b for b in page.findChildren(QPushButton) if help_topic(b) == "p07")
    page.tabs.currentWidget().ensureWidgetVisible(button)
    qapp.processEvents()
    # 表示倍率によらず少なくとも一辺24論理ピクセルの操作領域を確保する。
    assert min(button.width(), button.height()) >= 24
    assert window.childAt(button.mapTo(window, button.rect().center())) is button
    QTest.mouseClick(button, Qt.MouseButton.LeftButton)
    qapp.processEvents()
    dialog = window.findChild(GuideDialog)
    summary = guide_topics()["p07"].summary[0]
    assert dialog.isVisible() and summary in dialog.body.toPlainText()
    QTest.keyClick(dialog, Qt.Key.Key_Escape)
    qapp.processEvents()
    assert field.hasFocus()
    QTest.keyClick(field, Qt.Key.Key_F1)
    qapp.processEvents()
    dialog = window.findChild(GuideDialog)
    assert dialog.isVisible() and summary in dialog.body.toPlainText()


def test_stream_channel_arrows_step_in_both_directions(qapp, window, inventory):
    page = window.connection
    _wasapi(page, inventory)
    toggle = next(c for c in page.findChildren(QCheckBox) if "ストリーム設定" in c.text())
    toggle.click()
    qapp.processEvents()
    spin = page.input.stream_channels
    _assert_similar_heights(page.latency, spin, page.rate, page.check)
    assert spin.value() == 0
    for arrow, expected in (
        (QStyle.SubControl.SC_SpinBoxUp, 1),
        (QStyle.SubControl.SC_SpinBoxDown, 0),
    ):
        option = QStyleOptionSpinBox()
        spin.initStyleOption(option)
        rect = spin.style().subControlRect(QStyle.ComplexControl.CC_SpinBox, option, arrow, spin)
        assert rect.isValid() and spin.rect().contains(rect)
        QTest.mouseClick(spin, Qt.MouseButton.LeftButton, pos=rect.center())
        assert spin.value() == expected


def test_dragging_scrollbars_moves_the_page_in_both_directions(qapp, window):
    area = window.pages.currentWidget()
    # 画面サイズや文言にかかわらず両方向のスクロールが必要な状態にする。
    area.widget().setMinimumSize(area.viewport().size() * 3)
    qapp.processEvents()
    for bar in (area.horizontalScrollBar(), area.verticalScrollBar()):
        assert bar.isVisible()
        bar.setValue(0)
        option = QStyleOptionSlider()
        bar.initStyleOption(option)
        thumb = bar.style().subControlRect(
            QStyle.ComplexControl.CC_ScrollBar, option, QStyle.SubControl.SC_ScrollBarSlider, bar
        )
        QTest.mousePress(bar, Qt.MouseButton.LeftButton, pos=thumb.center())
        QTest.mouseMove(bar, bar.rect().center())
        QTest.mouseRelease(bar, Qt.MouseButton.LeftButton, pos=bar.rect().center())
        assert bar.value() > 0
    assert area.widget().x() < 0 and area.widget().y() < 0


def test_one_click_changes_quantity_without_switching_the_child_tab(
    window, qapp, monkeypatch, tmp_path, apparatus
):
    _install_capture(monkeypatch)
    window.resize(1320, 860)
    window.navigation.button(2).click()
    page = window.results
    page.show_result(read_display(_run(tmp_path / "測定", apparatus, wav=False).path))
    qapp.processEvents()
    parent = page.plot_choice
    child = page.tabs.tabBar()
    # 親は上段、子はその下。表示だけでなく、実際にクリックできる位置を検査する。
    assert (
        parent.mapTo(page, parent.rect().bottomLeft()).y()
        < child.mapTo(page, child.rect().topLeft()).y()
    )
    reset = page.reset_zoom
    assert reset.geometry().bottom() < page.canvas.geometry().top()
    assert reset.geometry().right() == page.canvas.geometry().right()
    assert help_topic(reset) == "zoom-reset"
    assert help_topic(parent) == "impulse" and help_topic(child) == "waveform"
    assert help_topic(page.graph) == "plot"
    QTest.mouseClick(
        child, Qt.MouseButton.LeftButton, pos=child.tabRect(page.tabs.indexOf(page.table)).center()
    )
    qapp.processEvents()
    assert page.tabs.currentWidget() is page.table
    for kind in ("magnitude", "phase", "raw", "ir"):
        rect = parent.tabRect(parent.findData(kind))
        assert parent.rect().contains(rect)
        assert window.childAt(parent.mapTo(window, rect.center())) is parent
        QTest.mouseClick(parent, Qt.MouseButton.LeftButton, pos=rect.center())
        qapp.processEvents()
        assert parent.currentData() == page.points.kind == kind
        assert (
            help_topic(parent)
            == {"magnitude": "spectrum", "phase": "phase", "raw": "recording", "ir": "impulse"}[
                kind
            ]
        )
        assert help_topic(child) == "numeric-table"
        assert page.tabs.currentWidget() is page.table


def test_small_plot_area_can_reach_axis_without_moving_child_tabs(
    window, qapp, monkeypatch, tmp_path, apparatus
):
    _install_capture(monkeypatch)
    window.navigation.button(2).click()
    page = window.results
    page.show_result(read_display(_run(tmp_path / "測定", apparatus).path))
    # OSの最小ウィンドウ寸法に依存しないよう、グラフ表示領域の高さだけを制約する。
    page.tabs.setFixedHeight(page.canvas.minimumHeight() // 2)
    qapp.processEvents()
    graph = page.tabs.currentWidget()
    scroll = graph.verticalScrollBar()
    assert scroll.maximum() > 0
    assert page.canvas.geometry().bottom() < page.plot_note.y()
    assert page.plot_note.height() >= page.plot_note.heightForWidth(page.plot_note.width())
    tabs = page.tabs.tabBar().geometry()
    for item in (page.canvas, page.plot_note):
        end = item.rect().bottomLeft()
        scroll.setValue(item.mapTo(graph.widget(), end).y() - graph.viewport().height() + 1)
        qapp.processEvents()
        assert graph.viewport().rect().contains(item.mapTo(graph.viewport(), end))
    assert page.tabs.tabBar().geometry() == tabs and not window.stop.isVisible()


def test_measurement_tabs_stay_at_the_top_with_or_without_fixed_controls(qapp, window):
    window.navigation.button(1).click()
    tabs = window.measurement.tabs
    bar = tabs.tabBar()
    qapp.processEvents()
    top = bar.mapTo(window, bar.rect().topLeft())
    for index in (*range(1, tabs.count()), 0):
        tabs.setCurrentIndex(index)
        qapp.processEvents()
        assert bar.mapTo(window, bar.rect().topLeft()) == top
