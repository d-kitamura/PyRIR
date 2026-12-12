"""保存IRの周波数応答を選んだ後の文字と背景を、実際に描画した画素で検査する。"""

import subprocess
import sys
from collections import Counter
from pathlib import Path

from PySide6.QtCore import QEvent, QItemSelectionModel, QRect, Qt
from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import QApplication, QStyle, QStyleOptionComboBox

from pyrir.gui.common import install_theme
from pyrir.gui.results import ResultsPage
from pyrir.gui.results_data import read_result, read_spectrum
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
    pixmap = widget.grab(rect.intersected(widget.rect()))
    image = pixmap.toImage()
    counts = Counter(image.pixel(x, y) for y in range(image.height()) for x in range(image.width()))
    background = _luminance(counts.most_common(1)[0][0])
    ink = 0
    for color, count in counts.items():
        dark, light = sorted((_luminance(color), background))
        if (light + 0.05) / (dark + 0.05) >= contrast:
            ink += count
    assert ink >= ink_pixels, (widget, rect, background, ink)
    return background


def test_spectrum_controls_have_legible_text_and_arrow_with_dark_system(
    monkeypatch, tmp_path, apparatus
):
    _install_capture(monkeypatch)
    saved = _run(tmp_path / "スペクトルの表示", apparatus)
    # OSの配色とQApplicationはプロセス全体で共有する。既存GUI試験の
    # ウィジェット・遅延破棄イベントを巻き込まず、暗いOSからの初回起動を再現する。
    result = subprocess.run(
        [sys.executable, "-m", "tests.test_gui_contrast", str(saved.path)],
        cwd=Path(__file__).resolve().parents[1],
        capture_output=True,
        timeout=45,
    )
    assert result.returncode == 0, result.stderr.decode(errors="replace")


def _render_result(session):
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
    page.resize(850, 580)
    try:
        page.show()
        page.show_result(read_result(session))
        page.show_spectrum(read_spectrum(session))
        combo = page.plot_choice
        assert combo.currentData() == "magnitude"
        combo.setFocus()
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

        bar = page.tabs.tabBar()
        for i in range(bar.count()):
            assert _assert_readable(bar, bar.tabRect(i).adjusted(4, 3, -4, -4)) > 0.6
        page.tabs.setCurrentIndex(1)
        qapp.processEvents()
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
        assert _assert_readable(combo, text) > 0.6
    finally:
        page.close()
        page.deleteLater()
        qapp.sendPostedEvents(None, QEvent.Type.DeferredDelete)


if __name__ == "__main__":
    _render_result(sys.argv[1])
