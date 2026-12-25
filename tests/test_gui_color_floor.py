"""スペクトログラムのカラー上下限をQtから変更し、実際に描画する色と目盛を確かめる。"""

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


def _enter(view, text, key=Qt.Key.Key_Return, *, upper=False):
    field = view.color_ceiling if upper else view.color_floor
    field.setFocus()
    field.selectAll()
    if text:
        QTest.keyClicks(field, text)
    else:
        QTest.keyClick(field, Qt.Key.Key_Backspace)
    QTest.keyClick(field, key)
    _wait(view)


def _check_scale(view, floor, ceiling=0):
    assert view.color_floor.text() == str(floor)
    assert view.color_ceiling.text() == str(ceiling)
    assert view._mesh.get_clim() == (floor, ceiling)
    bar = view._bar.ax
    assert bar.get_ylim() == (floor, ceiling)
    ticks = bar.get_yticks()
    assert ticks[0] == floor and ticks[-1] == ceiling and np.all(np.diff(ticks) > 0)
    labels = [label.get_text().replace("−", "-") for label in bar.get_yticklabels()]
    assert float(labels[0]) == floor and float(labels[-1]) == ceiling


def test_auto_range_follows_measurement_and_signal_including_quiet_ir(view):
    assert view.auto_color.isChecked()
    _check_scale(view, -110, -30)
    raw = view._samples * 10 ** (-33 / 20)
    # 同じ測定のIRは、旧下限−120 dBよりも小さい単発のピークだけを持つ。
    # N=128 のハン窓の中央で片側振幅は 2 × 10⁻⁵ / 64 ≈ −130.1 dB。
    ir = np.zeros(1024)
    ir[512] = 1e-5
    report = {
        "document": {"settings": {"measurement": {"sample_rate_hz": 1024}}},
        "_zoom": {"raw": raw, "ir": ir},
        "offset_samples": 512,
    }
    view.select(report, "raw", True)
    _wait(view)
    _check_scale(view, -140, -60)
    view.select(report, "ir", True)
    _wait(view)
    _check_scale(view, -210, -130)
    assert view._mesh.get_array().max() == pytest.approx(20 * np.log10(2e-5 / 64))
    assert np.ptp(view._mesh.get_array()) > 79
    view.controls.fft.setCurrentIndex(1)
    _wait(view)
    _check_scale(view, -200, -120)
    view.select({**report, "_zoom": {"raw": np.zeros(1024)}}, "raw", True)
    _wait(view)
    _check_scale(view, -120)
    assert np.all(view._mesh.get_array() == -120)


def test_auto_range_uses_entire_signal_even_when_only_silence_is_visible(qapp, view, monkeypatch):
    report = view._report
    # 1200列を超える長さ。先頭にだけ信号を置き、拡大して無音部分を再計算する。
    samples = np.zeros(128 * 400)
    samples[:1024] = view._samples
    view.select({**report, "_zoom": {"raw": samples}}, "raw", True)
    _wait(view)
    _wheel(qapp, view.canvas, view._axes.transAxes.transform((0.5, 0.5)), steps=5)
    _wait(view)
    assert view._visible is not view._overview
    assert np.isneginf(view._visible.amplitude_db).all()
    _check_scale(view, -110, -30)
    transform = Mock(wraps=_stft.spectrogram)
    monkeypatch.setattr(_stft, "spectrogram", transform)
    _enter(view, "0")
    assert view._color_warning.isVisible() and view.auto_color.isChecked()
    _enter(view, "-90")
    assert not view.auto_color.isChecked()
    _check_scale(view, -90, -30)
    view.auto_color.click()
    _check_scale(view, -110, -30)
    assert view.zoom.active
    view.controls.frequency.setCurrentText("線形")
    view.reset_zoom.click()
    _wait(view)
    _check_scale(view, -110, -30)
    transform.assert_not_called()


def test_floor_recolors_cells_reversibly_without_fft_or_zoom_change(qapp, view, monkeypatch):
    (label,) = [item for item in view.findChildren(QLabel) if item.buddy() is view.color_floor]
    assert label.text() == view.color_floor.accessibleName() == "カラー下限"
    assert view.color_floor.geometry().top() > view.canvas.geometry().bottom()
    _enter(view, "0", upper=True)
    _enter(view, "-120")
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
    _enter(view, "20", Qt.Key.Key_Tab, upper=True)
    assert view.color_floor.hasFocus()
    assert not view.auto_color.isChecked()
    _enter(view, "65", Qt.Key.Key_Tab)
    assert not view.color_floor.hasFocus()
    _check_scale(view, -65, -20)
    _wheel(qapp, view.canvas, view._axes.transAxes.transform((0.5, 0.5)))
    _wait(view)
    view.controls.fft.setCurrentIndex(1)
    _wait(view)
    assert view._overview.window_size == 64
    view.controls.frequency.setCurrentText("線形")
    view.reset_zoom.click()
    _wait(view)
    assert not view.zoom.active
    _check_scale(view, -65, -20)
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
    _check_scale(view, -65, -20)
    view.auto_color.click()
    _check_scale(view, -80, 0)
    view.auto_color.click()
    view.controls.window_function.setCurrentText("矩形窓")
    _wait(view)
    _check_scale(view, -80, 0)


def test_invalid_floor_restores_previous_value_and_warns(view):
    _enter(view, "0", upper=True)
    _enter(view, "-65")
    for text in ("0", "nan", "abc"):
        _enter(view, text)
        assert view._color_warning.isVisible()
        _check_scale(view, -65)
    _enter(view, "65.125")
    _check_scale(view, -65.125)
    _enter(view, "90")
    assert not view._color_warning.isVisible()
    _check_scale(view, -90)


def test_ceiling_recolors_clipped_peaks_reversibly_without_fft_or_zoom_change(
    qapp, view, monkeypatch
):
    (label,) = [item for item in view.findChildren(QLabel) if item.buddy() is view.color_ceiling]
    assert label.text() == view.color_ceiling.accessibleName() == "カラー上限"
    _enter(view, "0", upper=True)
    axes = view._axes
    _wheel(qapp, view.canvas, axes.transAxes.transform((0.5, 0.5)), ctrl=True)
    _wait(view)
    limits = axes.get_xlim(), axes.get_ylim()
    transform = Mock(wraps=_stft.spectrogram)
    monkeypatch.setattr(_stft, "spectrogram", transform)
    _enter(view, "-65")
    original = view._mesh.get_facecolors().copy()
    # −30 dBの音は、上限−20 dBではまだ強弱が読める。−40 dBに下げると上端の色になる。
    levels = view._mesh.get_array()
    peak = np.argmax(levels)
    yellow = view._mesh.get_cmap()(1.0)
    _enter(view, "-20", upper=True)
    _check_scale(view, -65, -20)
    colors = view._mesh.get_facecolors()
    assert not np.array_equal(colors[peak], original[peak])
    assert not np.array_equal(colors[peak], yellow)
    _enter(view, "40", upper=True)
    _check_scale(view, -65, -40)
    np.testing.assert_array_equal(view._mesh.get_facecolors()[peak], yellow)
    _enter(view, "0", upper=True)
    _check_scale(view, -65)
    np.testing.assert_array_equal(view._mesh.get_facecolors(), original)
    assert view.zoom.active and (axes.get_xlim(), axes.get_ylim()) == limits
    transform.assert_not_called()


def test_invalid_range_keeps_both_limits_and_all_cell_colors(view):
    _enter(view, "65")
    _enter(view, "20", upper=True)
    colors = view._mesh.get_facecolors().copy()
    for upper, text in (
        (True, "-65"),
        (True, "90"),
        (False, "20"),
        (False, "-12"),
        (True, "-64.99999999999999"),
        (True, "inf"),
        (True, "1e-500"),
        (True, "_1_2"),
        (True, "abc"),
        (True, ""),
    ):
        _enter(view, text, upper=upper)
        assert view._color_warning.isVisible()
        if text in ("-65", "90"):
            assert "下限（-65 dB）" in view._color_warning.text()
        elif text in ("20", "-12"):
            assert "上限（-20 dB）" in view._color_warning.text()
        _check_scale(view, -65, -20)
        np.testing.assert_array_equal(view._mesh.get_facecolors(), colors)
    view.color_ceiling.setText("－２１．１２５")
    QTest.keyClick(view.color_ceiling, Qt.Key.Key_Return)
    _wait(view)
    assert not view._color_warning.isVisible()
    _check_scale(view, -65, -21.125)
    _enter(view, "-0", upper=True)
    _check_scale(view, -65)
