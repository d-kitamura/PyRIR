"""スペクトログラムのカラー下限をQtから変更し、実際に描画する色と目盛を確かめる。"""

from unittest.mock import Mock

import numpy as np
import pytest
from PySide6.QtCore import QEvent, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QLabel

from pyrir.gui import _stft
from pyrir.gui._spectrogram import SpectrogramView
from tests.test_gui_spectrogram import _wait
from tests.test_gui_zoom import _wheel


@pytest.fixture
def view(qapp):
    # 初期FFT長128の格子に合う2音。−65 dBで見分けられなくなる成分と、
    # そのまま強弱を読める成分を同じ時刻に含める。
    t = np.arange(1024) / 1024
    weak = 10 ** (-90 / 20) * np.sin(2 * np.pi * 64 * t)
    strong = 10 ** (-30 / 20) * np.sin(2 * np.pi * 160 * t)
    report = {
        "document": {"settings": {"measurement": {"sample_rate_hz": 1024}}},
        "_zoom": {"raw": weak + strong},
    }
    view = SpectrogramView()
    try:
        view.resize(840, 540)
        view.show()
        view.activateWindow()
        qapp.processEvents()
        view.select(report, "raw", True)
        _wait(view)
        yield view
    finally:
        view.close()
        view.deleteLater()
        qapp.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def _enter(view, text, key=Qt.Key.Key_Return):
    field = view.color_floor
    field.setFocus()
    field.selectAll()
    QTest.keyClicks(field, text)
    QTest.keyClick(field, key)
    _wait(view)


def _check_scale(view, floor):
    assert view.color_floor.text() == str(floor)
    assert view._mesh.get_clim() == (floor, 0)
    bar = view._bar.ax
    assert bar.get_ylim() == (floor, 0)
    ticks = bar.get_yticks()
    assert ticks[0] == floor and ticks[-1] == 0 and np.all(np.diff(ticks) > 0)
    labels = [label.get_text().replace("−", "-") for label in bar.get_yticklabels()]
    assert float(labels[0]) == floor and float(labels[-1]) == 0


def test_floor_recolors_cells_reversibly_without_fft_or_zoom_change(qapp, view, monkeypatch):
    (label,) = [item for item in view.findChildren(QLabel) if item.buddy() is view.color_floor]
    assert label.text() == view.color_floor.accessibleName() == "カラー下限"
    assert view.color_floor.geometry().top() > view.canvas.geometry().bottom()
    _check_scale(view, -120)
    axes = view._axes
    _wheel(qapp, view.canvas, axes.transAxes.transform((0.5, 0.5)), ctrl=True)
    _wait(view)
    limits = axes.get_xlim(), axes.get_ylim()
    transform = Mock(wraps=_stft.spectrogram)
    monkeypatch.setattr(_stft, "spectrogram", transform)
    original = view._mesh.get_facecolors().copy()
    levels = view._mesh.get_array()
    # 信号中央の同時刻に、2音の間の空いた格子、弱い音、強い音の3セルを追う。
    # カラーバーの数値だけが変わる場合や、切り詰め前の弱い音を失う場合も検出する。
    edges = view._mesh.get_coordinates()[:, 0, 1]
    rows = np.searchsorted(edges, [96, 64, 160]) - 1
    middle = levels.shape[1] // 2
    np.testing.assert_allclose(levels[rows, middle], [-120, -90, -30], atol=1e-6)
    quiet, weak, strong = rows * levels.shape[1] + middle
    assert not np.array_equal(original[quiet], original[weak])

    _enter(view, "-65")
    _check_scale(view, -65)
    colors = view._mesh.get_facecolors()
    np.testing.assert_array_equal(colors[quiet], colors[weak])
    assert not np.array_equal(colors[weak], colors[strong])
    assert not np.array_equal(colors[strong], original[strong])
    _enter(view, "-120")
    _check_scale(view, -120)
    np.testing.assert_array_equal(view._mesh.get_facecolors(), original)
    assert view.zoom.active and (axes.get_xlim(), axes.get_ylim()) == limits
    transform.assert_not_called()


def test_unsigned_entry_on_focus_change_survives_settings_and_reset(qapp, view):
    _enter(view, "65", Qt.Key.Key_Tab)
    assert not view.color_floor.hasFocus()
    _check_scale(view, -65)
    _wheel(qapp, view.canvas, view._axes.transAxes.transform((0.5, 0.5)))
    _wait(view)
    view.controls.fft.setCurrentIndex(1)
    _wait(view)
    assert view._overview.window_size == 64
    view.controls.frequency.setCurrentText("線形")
    view.reset_zoom.click()
    _wait(view)
    assert not view.zoom.active
    _check_scale(view, -65)
    # 別の測定でカラーバーを新しく作るときにも、比較の基準を揃える。
    view.select(
        {
            "document": {"settings": {"measurement": {"sample_rate_hz": 2048}}},
            "_zoom": {"ir": np.ones(2048)},
            "offset_samples": 512,
        },
        "ir",
        True,
    )
    _wait(view)
    _check_scale(view, -65)


def test_invalid_floor_restores_previous_value_and_warns(view):
    _enter(view, "-65")
    for text in ("0", "nan", "abc"):
        _enter(view, text)
        assert view._floor_warning.isVisible()
        _check_scale(view, -65)
    _enter(view, "65.125")
    _check_scale(view, -65.125)
    _enter(view, "90")
    assert not view._floor_warning.isVisible()
    _check_scale(view, -90)
