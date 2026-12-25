"""画面に並ぶ「?」と、入力欄から開くヘルプの対応を確かめる。"""

from html import escape

import pytest
from PySide6.QtCore import QEvent, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QCheckBox, QFormLayout, QPushButton

from pyrir.gui.common import help_topic
from pyrir.gui.forms import FieldBox
from pyrir.gui.guide import GuideDialog, guide_topics
from pyrir.gui.window import MainWindow
from tests.test_audio_devices import backend as backend
from tests.test_audio_devices import inventory as inventory
from tests.test_gui_connection import _wasapi


@pytest.fixture
def window(qapp):
    widget = MainWindow()
    yield widget
    widget.close()
    widget.deleteLater()
    qapp.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def _help_buttons(parent):
    # 未選択のタブや折りたたまれた設定のボタンも含める。
    return [b for b in parent.findChildren(QPushButton) if b.property("helpButton")]


def test_each_question_mark_has_its_own_explanation(window):
    topics = guide_topics()
    buttons = _help_buttons(window)
    keys = [help_topic(button) for button in buttons]
    assert keys and len(keys) == len(set(keys))
    entries = [topics[key] for key in keys]
    # 別のキーでも、同じ原稿を参照したり冒頭のヒントだけが共通になったりしない。
    assert len({id(entry) for entry in entries}) == len(entries)
    assert len({entry.title for entry in entries}) == len(entries)
    assert len({entry.summary[0] for entry in entries}) == len(entries)
    details = [entry.markdown for entry in entries if entry.markdown]
    assert len(set(details)) == len(details)
    for button, entry in zip(buttons, entries, strict=True):
        assert button.toolTip() == entry.summary[0]
        assert entry.title in button.accessibleName()


def test_form_fields_and_browse_actions_match_their_own_question_mark(window):
    role = QFormLayout.ItemRole
    by_field = {}
    for field in window.findChildren(FieldBox):
        assert field.label.buddy() is field.widget
        assert field.help_button.property("helpButton") and field.help_button.isEnabled()
        by_field[field.widget] = help_topic(field.help_button)
        assert by_field[field.widget] == help_topic(field.widget)
        if field.action:
            assert by_field[field.widget] == help_topic(field.action)

    for form in window.findChildren(QFormLayout):
        for index in range(form.rowCount()):
            field = form.itemAt(index, role.FieldRole)
            # 説明図のように、左右を結合した行にはラベルも入力欄もない。
            name = form.itemAt(index, role.LabelRole)
            if name is None or field is None or field.layout() is None:
                continue
            row = field.layout()
            label = name.widget()
            controls = [row.itemAt(i).widget() for i in range(row.count())]
            assert label.buddy() is controls[0]
            button = controls[-1]
            assert button.property("helpButton") and button.isEnabled(), label.text()
            by_field[label.buddy()] = help_topic(button)
            assert all(help_topic(control) == help_topic(button) for control in controls), (
                label.text()
            )

    # 未選択の方式で無効な欄、用途の違う「選択…」、通常は隠れている欄も検査する。
    assert by_field[window.connection.mode] == "wasapi-mode"
    page = window.measurement
    assert by_field[page.directory] == "p29"
    assert by_field[page.calibration_parent] == "calibration-parent"
    assert by_field[page.calibration_name] == "calibration-name"
    assert help_topic(page.show_details) == "advanced"
    assert by_field[page.source_bundle] == "signal-folder"
    assert by_field[page.ref_bundle] == "calibration-folder"
    assert by_field[page.reference_clock] == "calibration-clock"


def test_connection_hints_f1_and_question_marks_follow_each_field(qapp, window, inventory):
    page = window.connection
    _wasapi(page, inventory)
    next(b for b in page.findChildren(QCheckBox) if help_topic(b) == "stream-settings").click()
    window.show()
    window.activateWindow()
    qapp.processEvents()
    buttons = {help_topic(button): button for button in _help_buttons(page)}
    for field, key in (
        (page.host, "p12"),
        (page.rate, "p01"),
        (page.mode, "wasapi-mode"),
        (page.input.device, "p13"),
        (page.output.device, "output-device"),
        (page.input.channel, "p14"),
        (page.output.channel, "output-channel"),
        (page.input.stream_channels, "p37"),
        (page.output.stream_channels, "p38"),
    ):
        entry = guide_topics()[key]
        field.setFocus()
        qapp.processEvents()
        assert field.hasFocus() and help_topic(field) == key
        assert escape(entry.title.partition("（")[0]) in window.tip_title.text()
        assert escape(entry.summary[0]) in window.field_tip.text()
        QTest.keyClick(field, Qt.Key.Key_F1)
        qapp.processEvents()
        dialog = window.findChild(GuideDialog)
        short = dialog.body.toPlainText()
        assert entry.summary[0] in short
        QTest.keyClick(dialog, Qt.Key.Key_Escape)
        qapp.processEvents()
        assert field.hasFocus()
        buttons[key].click()
        qapp.processEvents()
        dialog = window.findChild(GuideDialog)
        assert dialog.body.toPlainText() == short
        dialog.close()
        qapp.processEvents()


def test_loopback_help_displays_local_diagram_and_steps_at_narrow_width(qapp, window):
    from PySide6.QtCore import QUrl
    from PySide6.QtGui import QTextDocument

    window.show()
    window.navigation.button(1).click()
    window.measurement.tabs.setCurrentIndex(2)
    qapp.processEvents()
    buttons = {help_topic(button): button for button in _help_buttons(window.measurement)}
    assert {"p49", "loopback"} <= buttons.keys()
    buttons["loopback"].click()
    dialog = window.findChild(GuideDialog)
    dialog.resize(620, 540)
    qapp.processEvents()
    body = dialog.body
    text = body.toPlainText()
    for term in ("LINE OUT", "LINE IN", "ダイレクトモニター", "+48 V", "I/O遅延測定を開始"):
        assert term in text
    # 代替文だけが描かれている場合、または配布用wheelに図がない場合も検出する。
    doc = body.document()
    cursor = doc.find("\ufffc")
    assert not cursor.isNull()
    src = QUrl(cursor.charFormat().toImageFormat().name())
    assert src.isLocalFile() and src.fileName() == "loopback.svg"
    image = doc.resource(QTextDocument.ResourceType.ImageResource, src)
    assert image and not image.isNull()
    assert body.horizontalScrollBar().maximum() == 0
    dialog.select_topic("p49")
    assert doc.find("\ufffc").isNull()
    dialog.close()


def test_measurement_tab_hint_tracks_arrow_keys(qapp, window):
    window.show()
    window.activateWindow()
    window.navigation.button(1).click()
    bar = window.measurement.tabs.tabBar()
    bar.setFocus()
    qapp.processEvents()
    for i, key in enumerate(("conditions", "p56", "delay")):
        if i:
            QTest.keyClick(bar, Qt.Key.Key_Right)
            qapp.processEvents()
        assert help_topic(bar) == key
        assert escape(guide_topics()[key].summary[0]) in window.field_tip.text()


def test_navigation_and_preparation_have_their_own_help(qapp, window):
    window.show()
    for index in range(3):
        button = window.navigation.button(index)
        button.click()
        qapp.processEvents()
        topic = guide_topics()[help_topic(button)]
        assert topic.title == button.text()
        assert escape(topic.summary[0]) in window.field_tip.text()
    assert help_topic(window.activity.details_button) == "error-details"
    assert help_topic(window.measurement.preparation.path) == "destination"
    assert guide_topics()["waveform"].summary != guide_topics()["plot"].summary
