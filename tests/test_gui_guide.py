"""Windows/Linuxの製品と同じQt部品で、日本語ヘルプの参照先と復帰を確認する。"""

import sys

import matplotlib.font_manager as fm
import pytest
from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QFontDatabase, QFontInfo, QRawFont
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QLineEdit, QSpinBox, QVBoxLayout, QWidget

from pyrir.gui import common
from pyrir.gui.common import (
    attach_help,
    brand_icon,
    help_button,
    help_topic,
    install_theme,
    plot_font_path,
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


def test_screen_and_plot_fonts_render_japanese_and_digits(qapp):
    install_theme(qapp)
    qt_family = QFontInfo(qapp.font()).family()
    raw_font = QRawFont.fromFont(qapp.font())
    assert raw_font.isValid()
    expected_chars = "測定環境周波数東京0123456789−."
    assert all(raw_font.supportsCharacter(ord(c)) for c in expected_chars)
    face = fm.get_font(plot_font_path())
    assert all(face.get_char_index(ord(c)) for c in expected_chars)
    print(f"Qt {qt_family}, {qapp.font().pointSizeF():g} pt / Matplotlib {face.family_name}")
    if sys.platform == "win32" and any(QFontDatabase.hasFamily(f) for f in ("Meiryo", "メイリオ")):
        assert qt_family in ("Meiryo", "メイリオ")
        # 一部の導入環境ではAggから同じTTCを見つけられず、図のみ同梱書体になる。
        assert face.family_name in ("Meiryo", "メイリオ", "BIZ UDPGothic")
        assert qapp.font().pointSizeF() >= 11
    else:
        assert qt_family in ("BIZ UDPGothic", "BIZ UDPゴシック")
        assert face.family_name == "BIZ UDPGothic"
    assert not brand_icon().pixmap(40).isNull()


@pytest.mark.parametrize("other_face", [True, False], ids=["wrong-face", "missing"])
def test_plot_uses_bundled_japanese_fallback_when_meiryo_is_unavailable(monkeypatch, other_face):
    path = fm.findfont(fm.FontProperties(family="DejaVu Sans"), fallback_to_default=False)

    def find_meiryo(prop, *, fallback_to_default):
        assert not fallback_to_default and "Meiryo" in prop.get_family()
        if other_face:
            return path
        raise ValueError("no matching family")

    monkeypatch.setattr(fm, "findfont", find_meiryo)
    face = fm.get_font(common._meiryo_plot_path())
    assert face.family_name == "BIZ UDPGothic"
    assert face.get_char_index(ord("測"))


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
