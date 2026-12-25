"""スペクトログラムの設定欄を、広い画面から狭い画面へ往復して確認する。"""

from itertools import pairwise

from PySide6.QtCore import QEvent

from pyrir.gui._spectrogram import SpectrogramView
from pyrir.gui.common import install_theme


def test_fields_stay_in_pairs_when_maximized_and_reflow_when_narrow(qapp):
    install_theme(qapp)
    view = SpectrogramView()
    controls = view.controls
    controls.configure(48_000)
    controls.setEnabled(True)

    def resize(width):
        view.resize(width, 540)
        # 設定欄が段組みを変えた後、外側のスクロール領域にも新しい最小幅を反映する。
        qapp.processEvents()
        qapp.sendPostedEvents(None, QEvent.Type.LayoutRequest)
        qapp.processEvents()
        assert not view.horizontalScrollBar().isVisible()
        # 画面幅を変えてもカラーバーと同じ上下順を保ち、窓長の注記と重ねない。
        upper, lower = view.color_ceiling.geometry(), view.color_floor.geometry()
        auto = view.auto_color.geometry()
        assert view.canvas.geometry().bottom() < auto.top()
        assert view.note.geometry().right() < auto.left()
        assert auto.width() >= view.auto_color.sizeHint().width()
        assert auto.bottom() < upper.top()
        assert upper.bottom() < lower.top()
        assert view.note.geometry().right() < upper.left() == lower.left()
        assert upper.width() == lower.width()

    try:
        view.show()
        resize(1920)
        pairs = [(label, box) for _, label, box in controls._pairs]
        assert [label.text() for label, _ in pairs] == ["FFT長", "シフト長", "窓関数", "周波数軸"]
        positions = []
        for label, box in pairs:
            # ラベル自体が伸びると枠同士の距離だけでは検出できない。文字の必要幅を使う。
            gap = box.x() - label.x() - label.sizeHint().width()
            assert 3 <= gap <= 5
            assert box.width() == box.sizeHint().width()
            positions.append((label.x(), box.x()))
        for (_, box), (label, _) in pairwise(pairs):
            assert 10 <= label.x() - box.geometry().right() - 1 <= 14
        assert controls._help.geometry().right() < controls.width() - 100

        # OSの書体と倍率で異なる必要幅から、見出しを上に置ける4列幅と2列幅を作る。
        widths = [max(label.sizeHint().width(), box.sizeHint().width()) for label, box in pairs]
        extra = controls._help.width() + 40
        two_columns = max(widths[::2]) + max(widths[1::2])
        for width, columns in ((sum(widths) + extra, 4), (two_columns + extra, 2)):
            resize(width)
            assert len({box.x() for _, box in pairs}) == columns
            for label, box in pairs:
                assert label.x() == box.x() and label.geometry().bottom() < box.y()
                assert controls.rect().contains(box.geometry())
            assert controls._help.geometry().right() == controls.width() - 1

        resize(2300)
        assert [(label.x(), box.x()) for label, box in pairs] == positions
    finally:
        view.close()
        view.deleteLater()
        qapp.sendPostedEvents(None, QEvent.Type.DeferredDelete)
