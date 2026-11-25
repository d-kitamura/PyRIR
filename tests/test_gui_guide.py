"""Windows/Linuxの製品と同じQt部品で、日本語ヘルプの参照先と復帰を確認する。"""

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QFontInfo, QRawFont
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QLineEdit, QSpinBox, QVBoxLayout, QWidget

from pyrir.gui.common import (
    attach_help,
    brand_icon,
    font_path,
    help_button,
    help_topic,
    install_theme,
)
from pyrir.gui.guide import GuideDialog, guide_topics, open_guide


def test_installed_topic_anchors_match_guide():
    topics = guide_topics()
    assert {f"p{i:02d}" for i in range(1, 56)} <= topics.keys()
    assert topics["p37"] is topics["p38"]
    assert "小さすぎる場合" in topics["p07"].markdown
    assert "大きすぎる場合" in topics["p07"].markdown
    assert "float32" in topics["bit-depth"].markdown
    assert "MLS" in topics["excitation-method"].markdown
    assert topics["p07"].markdown != topics["p08"].markdown
    assert "<a name=" not in topics["p07"].markdown
    assert "このオプション選択はI/O遅延の事前測定が必要です" in topics["p33"].markdown


def test_actual_bundled_japanese_font_and_logo(qapp):
    install_theme(qapp)
    assert QFontInfo(qapp.font()).family() == "Noto Sans JP"
    raw_font = QRawFont(str(font_path()), 18)
    assert raw_font.isValid()
    assert all(raw_font.supportsCharacter(ord(c)) for c in "測定環境周波数東京0123456789−.")
    assert not brand_icon().pixmap(40).isNull()


def test_topic_search_and_keyboard_return_to_editor(qapp):
    window = QWidget()
    layout = QVBoxLayout(window)
    field = QLineEdit("4.0")
    attach_help(field, "P07")
    layout.addWidget(field)
    button = help_button(field, "p07")
    layout.addWidget(button)
    window.show()
    window.activateWindow()
    field.setFocus()
    qapp.processEvents()
    try:
        button.click()
        dialog = window.findChild(GuideDialog)
        assert dialog is not None
        assert "後無音" in dialog.topics_list.currentItem().text()
        dialog.search.setText("p38")
        assert dialog.topics_list.count() == 1
        assert "P37 / P38" in dialog.body.toPlainText()
        dialog.search.setText("存在しない設定名")
        assert dialog.topics_list.count() == 0
        assert "該当する項目がありません" in dialog.body.toPlainText()
        assert open_guide(field, "P07") is dialog
        dialog.body.anchorClicked.emit(QUrl("#p05"))
        assert "P05" in dialog.topics_list.currentItem().text()
        QTest.keyClick(dialog, Qt.Key.Key_Escape)
        qapp.processEvents()
        assert field.text() == "4.0"
        assert field.hasFocus()
    finally:
        window.close()


def test_composite_editor_and_disabled_choice_have_context(qapp):
    spin = QSpinBox()
    attach_help(spin, "p17")
    assert help_topic(spin.findChild(QLineEdit)) == "p17"
    spin.setDisabled(True)
    button = help_button(spin, "p17")
    assert button.isEnabled()
    assert "ループバック" in button.accessibleName()
