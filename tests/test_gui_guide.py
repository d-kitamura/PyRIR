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
from pyrir.gui.guide import GuideDialog, guide_topics, open_guide, search_topics


def test_installed_topic_anchors_match_guide():
    topics = guide_topics()
    assert {f"p{i:02d}" for i in range(1, 58)} <= topics.keys()
    assert topics["p37"] is topics["p38"]
    assert topics["p37"].numbers == "P37 / P38"
    assert not topics["plot"].numbers
    assert "小さすぎる場合" in topics["p07"].markdown
    assert "大きすぎる場合" in topics["p07"].markdown
    assert "float32" in topics["bit-depth"].markdown
    assert "MLS" in topics["excitation-method"].markdown
    assert topics["p07"].markdown != topics["p08"].markdown
    assert "<a name=" not in topics["p07"].markdown
    assert "このオプション選択はI/O遅延の事前測定が必要です" in topics["p33"].markdown
    for topic in topics.values():
        assert topic.title and len(topic.summary) >= 2
        assert all(key in topics for key in topic.related)
        assert all("**" not in line and "`" not in line for line in topic.summary)
        if topic.heading:
            assert topic.markdown and topic.summary[0] not in topic.markdown


@pytest.mark.parametrize(
    ("query", "first"),
    [
        ("接続テスト", "check"),
        ("希望レイテンシ", "p44"),
        ("希望レイテンシ（high / low / 秒）", "p44"),
        ("スイープ開始（Hz）", "p02"),
        ("測定信号の選び方", "p48"),
        ("入力ゲインのメモ（任意）", "p49"),
        ("レベル確認", "level-check"),
        ("レベルモニター", "monitor"),
        ("無音で開始", "monitor"),
        ("測定信号を反復（音が出ます）", "monitor-repeat"),
        ("モニター停止", "stop"),
        ("I/O遅延を除いて表示", "p22"),
        ("位相補正", "p22"),
        ("位相応答", "p22"),
        ("最大ピーク", "p56"),
        ("未取得", "p56"),
        ("音が出ない", "monitor-repeat"),
        ("クリップ候補", "p56"),
        ("後無音", "p07"),
        ("ホストapi", "p12"),
        ("要求ブロック長", "p43"),
        ("残響", "p07"),
        ("マイク", "p13"),
        ("クリップ", "level-check"),
        ("音量", "p05"),
        ("音が小さい　dBFS", "p05"),
        ("Npost", "p07"),
        ("測定履歴", "history"),
        ("測定結果", "history"),
        ("全解除", "history"),
        ("Ctrl+F", "history"),
        ("フォルダを開く", "open-result"),
        ("重ねる", "compare"),
        ("比較", "compare"),
        ("条件を比較", "compare-conditions"),
        ("違い・不明のみ", "compare-conditions"),
        ("録音信号", "plot"),
        ("インパルス応答", "plot"),
        ("振幅応答", "spectrum"),
        ("ズームをリセット", "plot"),
        ("ホイール", "plot"),
        ("本測定のスイープ回数", "p57"),
        ("同期加算平均", "p57"),
        ("平均", "p57"),
        ("ノイズ低減", "p57"),
    ],
)
def test_search_prioritizes_controls_and_everyday_words(query, first):
    topics = guide_topics()
    matches = search_topics(query, topics)
    assert matches[0] is topics[first]
    assert len(matches) == len(set(matches))


def test_number_search_ignores_cross_references():
    topics = guide_topics()
    for number in range(1, 58):
        assert search_topics(f"P{number}", topics) == [topics[f"p{number:02d}"]]
    assert search_topics(" Ｐ０７ ", topics) == [topics["p07"]]
    assert search_topics("P 38", topics) == [topics["p37"]]
    assert search_topics("P99", topics) == []


def test_sweep_help_explains_how_to_average_and_which_limits_apply():
    topics = guide_topics()
    assert "p57" in topics["measure"].related
    assert "#p57" in topics["p51"].markdown
    brief = "".join(topics["p57"].summary)
    assert "1以上の整数" in brief and "初期設定の1回" in brief
    assert "2回以上" in brief and "1件" in brief and "動かさず" in brief
    details = topics["p57"].markdown
    assert "同期加算平均" in details and "逆フィルタ" in details
    assert "約4.8 dB" in details and "約7.0 dB" in details
    assert "クリップ候補" in details and "停止" in details
    assert "30,000件" in details and "10,000件" in details
    for target in ("p17", "p45", "p46", "p47", "p56"):
        assert f"#{target}" in details


def test_result_help_covers_history_automatic_spectrum_and_zoom():
    topics = guide_topics()
    history = "".join(topics["history"].summary)
    assert "チェック" in history and "全解除" in history and "Ctrl+H" in history
    comparison = "".join(topics["compare"].summary)
    assert "3件以上" in comparison and "数値表" in comparison
    spectrum = "".join(topics["spectrum"].summary)
    assert "自動" in spectrum and "振幅応答" in spectrum and "位相応答" in spectrum
    plot = "".join(topics["plot"].summary)
    assert "ホイール" in plot and "横方向" in plot
    assert "Ctrl" in plot and "同じ倍率" in plot and "ズームをリセット" in plot


def test_monitor_actions_distinguish_playback_from_silent_input_and_recording():
    topics = guide_topics()
    assert "鳴らさず" in topics["monitor"].summary[0]
    assert "準備中" in "".join(topics["monitor"].summary)
    assert "初回表示までの目安" in topics["p56"].markdown
    assert "繰り返し" in topics["monitor-repeat"].summary[0]
    assert "保存しません" in "".join(topics["monitor-repeat"].summary)
    assert "モニター停止" in "".join(topics["stop"].summary)
    for key in ("monitor", "monitor-repeat", "stop"):
        assert "p56" in topics[key].related
    details = topics["p56"].markdown
    assert "100 ms" in details and "−0.1 dBFS" in details
    assert "標本の数" in details and "#p51" in details
    assert "#p56" in topics["p51"].markdown


def test_phase_help_distinguishes_calibration_from_display(qapp):
    window = QWidget()
    dialog = open_guide(window, "spectrum")
    try:
        topics = guide_topics()
        for key in ("plot", "spectrum", "compare"):
            assert "p22" in topics[key].related
        assert topics["p22"].title in dialog.body.toPlainText()
        dialog.body.anchorClicked.emit(QUrl("#p22"))
        short = dialog.body.toPlainText()
        assert "未補正" in short and "グラフと数値表" in short and "校正" in short
        assert "I/O遅延を除いて表示" in short and "exp(" not in short
        dialog.details.click()
        details = dialog.body.toPlainText()
        assert "exp(+j2πfτ)" in details and "未定義" in details
        assert "1件でも補正できれば" in details
        assert "補正できる測定だけ" in details and "注記" in details
        assert "未実装" not in details and "GUIスイッチはない" not in details
        dialog.body.anchorClicked.emit(QUrl("#p21"))
        assert topics["p21"].title in dialog.body.toPlainText()
    finally:
        dialog.close()
        window.close()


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


def test_short_help_then_details_and_related_actions(qapp):
    window = QWidget()
    window.show()
    dialog = open_guide(window, "")
    qapp.processEvents()
    try:
        topics = guide_topics()
        assert topics["start"].title in dialog.body.toPlainText()
        assert dialog.details.isHidden()
        dialog.body.anchorClicked.emit(QUrl("#level-check"))
        assert topics["level-check"].summary[0] in dialog.body.toPlainText()
        dialog.body.anchorClicked.emit(QUrl("#p05"))
        assert topics["p05"].summary[0] in dialog.body.toPlainText()
        assert not dialog.details.isHidden()
        dialog.select_topic("p07")
        short = dialog.body.toPlainText()
        assert "4秒" in short and "Npost" not in short
        dialog.details.click()
        assert "Npost" in dialog.body.toPlainText()
        assert dialog.body.verticalScrollBar().value() == 0
        dialog.details.click()
        assert short == dialog.body.toPlainText()
        dialog.details.click()
        dialog.select_topic("p07")
        assert short == dialog.body.toPlainText()
        dialog.search.setText("残響")
        QTest.keyClick(dialog.search, Qt.Key.Key_Return)
        assert dialog.topics_list.hasFocus()
        QTest.keyClick(dialog.topics_list, Qt.Key.Key_F, Qt.KeyboardModifier.ControlModifier)
        assert dialog.search.hasFocus()
        assert dialog.search.selectedText() == "残響"
    finally:
        dialog.close()
        window.close()


def test_long_names_wrap_in_narrow_list(qapp):
    window = QWidget()
    dialog = GuideDialog(window)
    dialog.show()
    try:
        dialog.resize(580, 420)
        dialog.split.setSizes([155, 425])
        qapp.processEvents()
        listing = dialog.topics_list
        for row in range(listing.count()):
            rect = listing.visualItemRect(listing.item(row))
            assert rect.width() <= listing.viewport().width()
        assert listing.horizontalScrollBar().maximum() == 0
    finally:
        dialog.close()
        window.close()


def test_composite_editor_and_disabled_choice_have_context(qapp):
    spin = QSpinBox()
    attach_help(spin, "p17")
    assert help_topic(spin.findChild(QLineEdit)) == "p17"
    spin.setDisabled(True)
    button = help_button(spin, "p17")
    assert button.isEnabled()
    assert "ループバック" in button.accessibleName()
