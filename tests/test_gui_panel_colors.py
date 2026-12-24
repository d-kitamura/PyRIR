"""測定の固定操作欄と測定データ一覧の背景を、描画した画素で照合する。"""

from PySide6.QtGui import QColor
from PySide6.QtWidgets import QWidget

from tests.test_gui_contrast import _assert_readable, _luminance
from tests.test_gui_dropdown import window as window


def test_measurement_actions_and_list_share_the_intermediate_background(qapp, window):
    window.navigation.button(1).click()
    page = window.measurement
    qapp.processEvents()
    # 画面の倍率に依存せず、実行ボタンより下の余白と「測定の準備」の背景を照合する。
    actions = page.actions
    image = actions.grab().toImage()
    color = image.pixelColor(
        image.width() // 2, image.height() - round(4 * image.devicePixelRatio())
    )
    assert color == QColor("#deedf6")
    level = page.preparation.level
    rect = level.geometry().translated(page.preparation.pos())
    assert _assert_readable(actions, rect) == _luminance(color.rgb())

    # 設定を下までスクロールしても、確認欄とボタンは移動しない。
    area = page.tabs.currentWidget()
    area.widget().setMinimumHeight(area.height() * 2)
    qapp.processEvents()
    before = actions.geometry()
    bar = area.verticalScrollBar()
    bar.setValue(bar.maximum())
    qapp.processEvents()
    assert bar.value() > 0 and actions.geometry() == before

    window.navigation.button(2).click()
    qapp.processEvents()
    # 一覧の外周だけでなく、空の表にも同じ色を使う。本文と上端の色は変えない。
    history = window.history
    assert history.grab().toImage().pixelColor(2, 2) == color
    viewport = history.table.viewport().grab().toImage()
    assert viewport.pixelColor(viewport.rect().center()) == color
    sidebar = window.findChild(QWidget, "navigationBar").grab().toImage().pixel(2, 2)
    body = window.results.palette().window().color().rgb()
    assert _luminance(sidebar) < _luminance(color.rgb()) < _luminance(body)
