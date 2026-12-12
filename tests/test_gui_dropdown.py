"""実際の3画面で、プルダウンの操作が測定条件や表示に反映されることを確かめる。"""

import pytest
from PySide6.QtCore import QEvent, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QCheckBox, QStyle, QStyleOptionComboBox

from pyrir.gui.common import install_theme
from pyrir.gui.results_data import read_result
from pyrir.gui.window import MainWindow
from tests.test_audio_devices import backend as backend
from tests.test_audio_devices import inventory as inventory
from tests.test_gui_connection import _wasapi
from tests.test_gui_workflow import QueuedJob
from tests.test_measurement import _install_capture, _run
from tests.test_measurement import apparatus as apparatus


@pytest.fixture
def window(qapp):
    install_theme(qapp)
    # OS側で高コントラストを使っている場合にも、通常表示の寸法を同じ条件で調べる。
    hints = qapp.styleHints().accessibility()
    original = hints.contrastPreference()
    if original == Qt.ContrastPreference.HighContrast:
        hints.contrastPreferenceChanged.emit(Qt.ContrastPreference.NoPreference)
    widget = MainWindow(QueuedJob())
    widget.show()
    widget.activateWindow()
    qapp.processEvents()
    try:
        yield widget
    finally:
        widget.close()
        widget.deleteLater()
        qapp.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        if original == Qt.ContrastPreference.HighContrast:
            hints.contrastPreferenceChanged.emit(original)


def _popup(box, *keys):
    box.setFocus()
    QApplication.processEvents()
    QTest.keyClick(box, Qt.Key.Key_Down, Qt.KeyboardModifier.AltModifier)
    QApplication.processEvents()
    view = box.view()
    assert view.isVisible()
    for key in keys:
        QTest.keyClick(view, key)
    QApplication.processEvents()
    assert not view.isVisible()


def _text_rect(box):
    option = QStyleOptionComboBox()
    box.initStyleOption(option)
    return box.style().subControlRect(
        QStyle.ComplexControl.CC_ComboBox, option, QStyle.SubControl.SC_ComboBoxEditField, box
    )


def test_focus_keeps_text_in_place_and_popup_rows_have_space(qapp, window, inventory):
    page = window.connection
    page.set_inventory(inventory)
    page.refresh.setFocus()
    qapp.processEvents()
    box = page.host
    assert not box.hasFocus()
    before = _text_rect(box)
    box.setFocus()
    qapp.processEvents()
    assert box.hasFocus() and _text_rect(box) == before
    box.showPopup()
    qapp.processEvents()
    view = box.view()
    # 固定のピクセル数を仮定せず、現在の書体と倍率に対して余白があるかを調べる。
    row = view.visualRect(box.model().index(0, 0))
    assert row.height() > view.fontMetrics().height()
    box.hidePopup()


def test_cancel_preserves_connection_and_typed_latency(window, inventory):
    page = window.connection
    _wasapi(page, inventory)
    page.clock_confirmed.click()
    previous = page.request_settings()
    _popup(page.mode, Qt.Key.Key_Down, Qt.Key.Key_Escape)
    assert page.request_settings() == previous
    _popup(page.mode, Qt.Key.Key_Down, Qt.Key.Key_Return)
    assert page.mode.currentData() == "exclusive" and not page.clock_confirmed.isChecked()

    page.clock_confirmed.click()
    toggle = next(c for c in page.findChildren(QCheckBox) if "ストリーム設定" in c.text())
    toggle.click()
    _popup(page.latency, Qt.Key.Key_Down, Qt.Key.Key_Return)
    assert page.request_settings()["acquisition"]["latency"] == "low"
    editor = page.latency.lineEdit()
    editor.selectAll()
    QTest.keyClicks(editor, "0.02")
    _popup(page.latency, Qt.Key.Key_Up, Qt.Key.Key_Escape)
    assert page.request_settings()["acquisition"]["latency"] == 0.02


def test_keyboard_cannot_select_unavailable_signal_or_wav_format(window):
    window.navigation.button(1).click()
    page = window.measurement
    _popup(page.method, Qt.Key.Key_Down, Qt.Key.Key_Return)
    assert page.method.currentText() == "対数サインスイープ"
    page.tabs.setCurrentIndex(1)
    # 全長から①に移動できるが、さらに下を押しても未対応の②には進まない。
    _popup(page.wav_mode, Qt.Key.Key_Down, Qt.Key.Key_Down, Qt.Key.Key_Return)
    assert page.wav_mode.currentData() == "lag_zero"


def test_plot_choice_survives_switch_to_system_contrast(
    qapp, window, apparatus, tmp_path, monkeypatch
):
    _install_capture(monkeypatch)
    session = _run(tmp_path / "測定", apparatus, wav=False)
    window.navigation.button(2).click()
    page = window.results
    report = read_result(session.path)
    page.show_result(report)
    assert page.plot_choice.currentData() == "ir"
    hints = qapp.styleHints().accessibility()
    try:
        hints.contrastPreferenceChanged.emit(Qt.ContrastPreference.HighContrast)
        _popup(page.plot_choice, Qt.Key.Key_Up, Qt.Key.Key_Return)
        assert page.points.series == report["plots"]["raw"]
    finally:
        hints.contrastPreferenceChanged.emit(Qt.ContrastPreference.NoPreference)
    assert page.plot_choice.currentData() == "raw"
    _popup(page.plot_choice, Qt.Key.Key_Down, Qt.Key.Key_Return)
    assert page.points.series == report["plots"]["ir"]
