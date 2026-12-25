"""3画面でプルダウンとタブをキーボード操作し、測定条件と結果表示を確かめる。"""

from dataclasses import replace

import pytest
from PySide6.QtCore import QEvent, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QCheckBox, QStyle, QStyleOptionComboBox

from pyrir.gui.common import install_theme
from pyrir.gui.results_data import read_display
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


def test_rate_presets_and_custom_input_share_the_same_connection_setting(window, inventory):
    page = window.connection
    _wasapi(page, inventory)
    page.clock_confirmed.click()
    box = page.rate
    presets = ["16000", "44100", "48000", "88200", "96000", "176400", "192000"]
    assert [box.itemText(i) for i in range(box.count())] == presets
    assert box.currentText() == "48000"
    page.check.click()
    window.runner.complete()
    assert not page.check_status.isHidden()
    _popup(box, Qt.Key.Key_Down, Qt.Key.Key_Return)
    assert page.request_settings()["selection"]["sample_rate_hz"] == 88200
    assert page.check_status.isHidden() and "88.2 kHz" in page.format_label.text()
    editor = box.lineEdit()
    editor.selectAll()
    QTest.keyClicks(editor, "45000")
    QTest.keyClick(editor, Qt.Key.Key_Return)
    _popup(box, Qt.Key.Key_Up, Qt.Key.Key_Escape)
    assert page.request_settings()["selection"]["sample_rate_hz"] == 45000
    assert [box.itemText(i) for i in range(box.count())] == presets
    page.check.click()
    assert window.runner.requests[-1][1]["selection"]["sample_rate_hz"] == 45000
    window.runner.complete()
    page.reset_button.click()
    assert box.currentText() == "48000" and box.currentIndex() == presets.index("48000")


def test_16_khz_preset_keeps_sweep_settings_and_reports_the_new_limit(window, inventory):
    page = window.connection
    _wasapi(page, inventory)
    page.clock_confirmed.click()
    _popup(page.rate, Qt.Key.Key_Home, Qt.Key.Key_Return)
    assert page.request_settings()["selection"]["sample_rate_hz"] == 16000
    measurement = window.measurement
    assert "8000 Hz 未満" in measurement.preparation.issue.text()
    assert float(measurement.sweep["stop_frequency_hz"].text()) == 20000
    measurement.sweep["stop_frequency_hz"].setText("7500")
    measurement.sweep["passband_stop_hz"].setText("7000")
    params = measurement.excitation_parameters(page.sample_rate())["measurement"]
    assert params["sample_rate_hz"] == 16000 and params["passband_stop_hz"] == 7000
    assert not window.runner.requests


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
    page.show_details.click()
    assert page.wav_mode.isVisible()
    # 全長から①に移動できるが、さらに下を押しても未対応の②には進まない。
    _popup(page.wav_mode, Qt.Key.Key_Down, Qt.Key.Key_Down, Qt.Key.Key_Return)
    assert page.wav_mode.currentData() == "lag_zero"


def test_result_tabs_and_table_selector_survive_switch_to_system_contrast(
    qapp, window, apparatus, tmp_path, monkeypatch
):
    _install_capture(monkeypatch)
    first = read_display(_run(tmp_path / "測定1", apparatus, wav=False).path)
    _install_capture(monkeypatch, lambda take: replace(take, samples=take.samples * 0.5))
    second = read_display(_run(tmp_path / "測定2", apparatus, wav=False).path)
    window.navigation.button(2).click()
    page = window.results
    page.show_results([(0, first), (1, second)], first)
    parent = page.plot_choice
    parent.setFocus()
    qapp.processEvents()
    assert parent.hasFocus() and parent.currentData() == "ir"
    hints = qapp.styleHints().accessibility()
    try:
        hints.contrastPreferenceChanged.emit(Qt.ContrastPreference.HighContrast)
        for _ in range(4):
            QTest.keyClick(parent, Qt.Key.Key_Right)
        assert parent.currentData() == "raw"
        assert page.points.series == first["plots"]["raw"]
        QTest.keyClick(parent, Qt.Key.Key_Left)
        assert page.tabs.currentWidget() is page.spectrogram
        assert not page.table_source.isVisible()
        QTest.keyClick(parent, Qt.Key.Key_Right)
        child = page.tabs.tabBar()
        child.setFocus()
        QTest.keyClick(child, Qt.Key.Key_Right)
        assert page.tabs.currentWidget() is page.table
        assert page.table_source.isVisible()
        _popup(page.table_source, Qt.Key.Key_Down, Qt.Key.Key_Return)
        assert page.points.series == second["plots"]["raw"]
    finally:
        hints.contrastPreferenceChanged.emit(Qt.ContrastPreference.NoPreference)
    assert parent.currentData() == "raw" and page.table_source.currentIndex() == 1
    _popup(page.table_source, Qt.Key.Key_Up, Qt.Key.Key_Escape)
    assert page.points.series == second["plots"]["raw"]
    _popup(page.table_source, Qt.Key.Key_Up, Qt.Key.Key_Return)
    assert page.points.series == first["plots"]["raw"]
    parent.setFocus()
    for kind in ("ir", "magnitude", "phase"):
        if kind == "ir":
            parent.setCurrentIndex(parent.findData(kind))
        else:
            QTest.keyClick(parent, Qt.Key.Key_Right)
        assert parent.currentData() == kind
        assert page.tabs.currentWidget() is page.table
        assert page.points.series == first["plots"][kind]


def test_keyboard_keeps_level_check_on_recording_tab(window, apparatus, tmp_path, monkeypatch):
    _install_capture(monkeypatch)
    session = _run(tmp_path / "レベル確認", apparatus, mode="level_check", wav=False)
    window.navigation.button(2).click()
    page = window.results
    page.show_result(read_display(session.path))
    parent = page.plot_choice
    parent.setFocus()
    assert [
        parent.tabData(i)
        for i in range(parent.count())
        if parent.isTabEnabled(i) and parent.isTabVisible(i)
    ] == ["spectrogram", "raw", "details"]
    for key in (Qt.Key.Key_Right, Qt.Key.Key_Left):
        QTest.keyClick(parent, key)
        assert parent.currentData() == "raw"
        assert page.points.kind == "raw"
