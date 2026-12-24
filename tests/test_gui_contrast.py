"""保存IRの周波数応答を選んだ後の文字と背景を、実際に描画した画素で検査する。"""

import subprocess
import sys
from collections import Counter
from pathlib import Path

from PySide6.QtCore import QEvent, QItemSelectionModel, QRect, QSignalBlocker, Qt
from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import QApplication, QStyle, QStyleOptionComboBox

from pyrir.gui.common import install_theme
from pyrir.gui.results import ResultsPage
from pyrir.gui.results_data import read_display
from tests.test_measurement import _install_capture, _run
from tests.test_measurement import apparatus as apparatus


def _luminance(rgb):
    components = (QColor.fromRgb(rgb).getRgbF())[:3]
    linear = [
        value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4
        for value in components
    ]
    return sum(a * b for a, b in zip((0.2126, 0.7152, 0.0722), linear, strict=True))


def _assert_readable(widget, rect, *, contrast=4.5, ink_pixels=8):
    # 枠線、フォーカスリング、隣のタブを除いた内側。実際の倍率で切り出し、
    # アンチエイリアスの縁まで完全に同色になることは求めない。
    visible = rect.intersected(widget.rect())
    assert not visible.isEmpty(), (widget, rect, widget.rect())
    image = widget.grab(visible).toImage()
    assert not image.isNull(), (widget, visible, widget.devicePixelRatioF())
    counts = Counter(image.pixel(x, y) for y in range(image.height()) for x in range(image.width()))
    background = _luminance(counts.most_common(1)[0][0])
    ink = 0
    for color, count in counts.items():
        dark, light = sorted((_luminance(color), background))
        if (light + 0.05) / (dark + 0.05) >= contrast:
            ink += count
    assert ink >= ink_pixels, (widget, rect, background, ink)
    return background


def test_spectrum_tabs_and_table_selector_are_readable_with_dark_system(
    monkeypatch, tmp_path, apparatus
):
    _install_capture(monkeypatch)
    sessions = [_run(tmp_path / name, apparatus, wav=False) for name in ("測定1", "測定2")]
    # OSの配色とQApplicationはプロセス全体で共有する。既存GUI試験の
    # ウィジェット・遅延破棄イベントを巻き込まず、暗いOSからの初回起動を再現する。
    result = subprocess.run(
        [sys.executable, "-m", "tests.test_gui_contrast", *(str(s.path) for s in sessions)],
        cwd=Path(__file__).resolve().parents[1],
        capture_output=True,
        timeout=45,
    )
    assert result.returncode == 0, result.stderr.decode(errors="replace")


def _assert_tab_contrast(page):
    # 解析項目は下線で選択を示し、グラフ・数値表の切替は反転させる。
    parent = page.plot_choice
    current = parent.currentIndex()
    # OS固有の矢印ボタンに依存せず、Qtのタブ選択で表示範囲を移す。
    # 解析画面を切り替えないよう通知を止め、各項目の選択時と非選択時を検査する。
    with QSignalBlocker(parent):
        for i in range(parent.count()):
            neighbor = i - 1 if i else 1
            for selected in (i, neighbor):
                parent.setCurrentIndex(selected)
                assert parent.currentIndex() == selected
                rect = parent.tabRect(i).adjusted(5, 4, -6, -4)
                assert parent.rect().contains(rect), (parent.tabText(i), rect, parent.rect())
                for edge in (rect.left(), rect.right()):
                    assert parent.childAt(edge, rect.center().y()) is None, parent.tabText(i)
                assert _assert_readable(parent, rect) > 0.6
        parent.setCurrentIndex(current)
    assert parent.currentIndex() == current
    child = page.tabs.tabBar()
    for i in range(child.count()):
        background = _assert_readable(child, child.tabRect(i).adjusted(4, 3, -4, -3))
        assert background < 0.3 if i == child.currentIndex() else background > 0.6


def _render_result(*sessions):
    qapp = QApplication([])
    style_hints = qapp.styleHints()
    accessibility = style_hints.accessibility()
    style_hints.setColorScheme(Qt.ColorScheme.Dark)
    dark = QPalette(qapp.palette())
    for role in (QPalette.ColorRole.Window, QPalette.ColorRole.Button, QPalette.ColorRole.Base):
        dark.setColor(role, QColor("#202020"))
    for role in (
        QPalette.ColorRole.WindowText,
        QPalette.ColorRole.ButtonText,
        QPalette.ColorRole.Text,
    ):
        dark.setColor(role, QColor("#ffffff"))
    qapp.setPalette(dark)
    install_theme(qapp)
    page = ResultsPage()
    page.resize(1120, 580)
    try:
        page.show()
        reports = [read_display(path) for path in sessions]
        page.show_results(list(enumerate(reports)), reports[0])
        parent = page.plot_choice
        parent.setCurrentIndex(parent.findData("magnitude"))
        parent.setFocus()
        qapp.processEvents()
        assert parent.currentData() == "magnitude"
        _assert_tab_contrast(page)
        reset = page.reset_zoom
        assert reset.isVisible()
        assert _assert_readable(reset, reset.rect().adjusted(5, 3, -5, -3)) > 0.6

        # 測定量の切替は親タブ。複数件を重ねた数値表では対象をプルダウンで切り替える。
        page.tabs.setCurrentWidget(page.table)
        combo = page.table_source
        combo.setFocus()
        # 幅の広い実行環境でも、全タブが同時には収まらない状態を通す。
        original_width = parent.maximumWidth()
        parent.setMaximumWidth(parent.sizeHint().width() * 3 // 4)
        qapp.processEvents()
        assert combo.isVisible() and combo.count() == len(reports)
        assert not all(parent.rect().contains(parent.tabRect(i)) for i in range(parent.count()))
        _assert_tab_contrast(page)
        parent.setMaximumWidth(original_width)
        qapp.processEvents()
        option = QStyleOptionComboBox()
        combo.initStyleOption(option)
        style = combo.style()
        text = style.subControlRect(
            QStyle.ComplexControl.CC_ComboBox, option, QStyle.SubControl.SC_ComboBoxEditField, combo
        ).adjusted(3, 3, -3, -3)
        arrow = style.subControlRect(
            QStyle.ComplexControl.CC_ComboBox, option, QStyle.SubControl.SC_ComboBoxArrow, combo
        ).adjusted(3, 5, -3, -5)
        assert _assert_readable(combo, text) > 0.6
        _assert_readable(combo, arrow, contrast=3, ink_pixels=2)

        header = page.table.horizontalHeader()
        section = QRect(0, 0, header.sectionSize(0), header.height()).adjusted(5, 3, -5, -3)
        assert _assert_readable(header.viewport(), section) > 0.6

        combo.showPopup()
        view = combo.view()
        index = combo.model().index(combo.currentIndex(), 0)
        view.selectionModel().select(index, QItemSelectionModel.SelectionFlag.ClearAndSelect)
        qapp.processEvents()
        # 一覧を開くと上向きのSVGに切り替わる。配布物への同梱漏れも描画で検出する。
        _assert_readable(combo, arrow, contrast=3, ink_pixels=2)
        assert (
            _assert_readable(view.viewport(), view.visualRect(index).adjusted(4, 3, -4, -3)) < 0.3
        )
        combo.hidePopup()
        combo.setDisabled(True)
        qapp.processEvents()
        assert _assert_readable(combo, text) > 0.6
        _assert_readable(combo, arrow, contrast=3, ink_pixels=2)

        # OSの高コントラストへの切替・復帰も、結果が表示されている間に確かめる。
        accessibility.contrastPreferenceChanged.emit(Qt.ContrastPreference.HighContrast)
        qapp.processEvents()
        assert qapp.styleSheet() == ""
        accessibility.contrastPreferenceChanged.emit(Qt.ContrastPreference.NoPreference)
        qapp.processEvents()
        _assert_tab_contrast(page)
        assert _assert_readable(combo, text) > 0.6
    finally:
        page.close()
        page.deleteLater()
        qapp.sendPostedEvents(None, QEvent.Type.DeferredDelete)


if __name__ == "__main__":
    _render_result(*sys.argv[1:])
