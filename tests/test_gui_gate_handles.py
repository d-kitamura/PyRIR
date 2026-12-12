"""時間波形上の切り出し操作をQtのマウス入力で確認する。"""

from unittest.mock import Mock

import pytest
from PySide6.QtCore import QEvent, Qt

from pyrir.gui._zoom import PlotZoom
from tests.test_gui_zoom import _mouse, _wheel
from tests.test_gui_zoom import canvas as canvas

_PRESS = QEvent.Type.MouseButtonPress
_MOVE = QEvent.Type.MouseMove
_RELEASE = QEvent.Type.MouseButtonRelease


@pytest.fixture
def plot(canvas):
    axes = canvas.figure.subplots()
    series = {"x": [-2, 0, 2], "y": [0, 1, 0], "count": 3}
    axes.plot(series["x"], series["y"], label="A")
    axes.legend()
    zoom = PlotZoom(canvas)
    zoom.bind(axes, "ir", [{"plots": {"ir": series}}])
    canvas.draw()
    return axes, zoom


def test_resize_gate_at_zoomed_scale_emits_sample_boundaries_only(qapp, canvas, plot):
    axes, zoom = plot
    moved, released = Mock(), Mock()
    zoom.gate_moved.connect(moved)
    zoom.gate_released.connect(released)
    home = axes.get_xlim(), axes.get_ylim()
    zoom.set_gate(-0.1, 1.0, bounds=(-2, 2.01), step=0.01)
    canvas.draw()
    assert (axes.get_xlim(), axes.get_ylim()) == home
    assert [line.get_label() for line in axes.lines] == ["A"]
    assert axes.get_legend_handles_labels()[1] == ["A"]
    point = axes.get_xaxis_transform().transform
    _wheel(qapp, canvas, point((0.3, 0.5)), steps=2)
    zoomed = axes.get_xlim(), axes.get_ylim()

    start = point((-0.1, 0.5))
    end = point((-0.146, 0.8))
    _mouse(qapp, canvas, _MOVE, start, Qt.MouseButton.NoButton)
    assert canvas.cursor().shape() == Qt.CursorShape.SizeHorCursor
    _mouse(qapp, canvas, _PRESS, start)
    _wheel(qapp, canvas, start)
    _mouse(qapp, canvas, _MOVE, end)
    moved.assert_called_once_with(-0.15, 1.0)
    released.assert_not_called()
    _mouse(qapp, canvas, _RELEASE, end)
    released.assert_called_once_with(-0.15, 1.0)
    moved.assert_called_once()
    assert axes.patches[0].get_x() == -0.15
    assert axes.patches[0].get_width() == pytest.approx(1.15)
    assert (axes.get_xlim(), axes.get_ylim()) == zoomed
    assert list(axes.lines[0].get_xdata()) == [-2, 0, 2]
    zoom.reset()
    assert (axes.get_xlim(), axes.get_ylim()) == home
    assert axes.patches[0].get_x() == -0.15
    # ドラッグで表示範囲を移動しても、境界の時刻は動かさない。
    _mouse(qapp, canvas, _PRESS, point((0.3, 0.5)))
    _mouse(qapp, canvas, _RELEASE, point((0.7, 0.5)))
    assert zoom.active and axes.get_xlim() != home[0]
    assert axes.patches[0].get_x() == -0.15
    released.assert_called_once()
    # 片方の表示位置が画面のはるか外になっても描画できる。
    for _ in range(12):
        _wheel(qapp, canvas, point((-0.15, 0.4)), steps=8)
    canvas.draw()
    assert not axes.texts[1].get_visible()
    zoom.reset()
    assert all(handle.get_visible() for handle in axes.texts)


def test_gate_handles_stay_separate_at_two_samples_and_clamp_to_record(qapp, canvas, plot):
    axes, zoom = plot
    released = Mock()
    zoom.gate_released.connect(released)
    step = 1 / 48000
    zoom.set_gate(-step, step, bounds=(-2, 2), step=step)
    canvas.draw()
    # 1画素より短い区間でも、左右の矢印を選んで両側に広げられる。
    left, right = [t.get_transform().transform(t.get_position()) for t in axes.texts]
    assert left[0] < right[0]
    _mouse(qapp, canvas, _PRESS, left)
    _mouse(qapp, canvas, _RELEASE, left - [axes.bbox.width, 0])
    released.assert_called_once_with(-2, step)
    _mouse(qapp, canvas, _PRESS, right)
    _mouse(qapp, canvas, _RELEASE, right + [axes.bbox.width, 0])
    assert released.call_count == 2
    released.assert_called_with(-2, 2)
    # 端を交差させようとしても2標本を残す。
    point = axes.get_xaxis_transform().transform
    _mouse(qapp, canvas, _PRESS, point((2, 0.5)))
    _mouse(qapp, canvas, _RELEASE, point((-3, 0.5)))
    assert released.call_args.args == pytest.approx((-2, -2 + 2 * step))
    assert not zoom.active


def test_gate_click_interruption_and_rebind_do_not_leave_drag_or_artists(qapp, canvas, plot):
    axes, zoom = plot
    released = Mock()
    zoom.gate_released.connect(released)
    zoom.clear_gate()
    zoom.set_gate(0, 1, bounds=(-2, 2.01), step=0.01)
    canvas.draw()
    point = axes.get_xaxis_transform().transform
    start = point((0, 0.5)) + [2, 0]
    _mouse(qapp, canvas, _PRESS, start)
    _mouse(qapp, canvas, _RELEASE, start)
    released.assert_not_called()
    _mouse(qapp, canvas, _PRESS, start)
    _mouse(qapp, canvas, _MOVE, point((0.1, 0.5)) + [2, 0])
    _mouse(qapp, canvas, _MOVE, point((0.5, 0.5)), Qt.MouseButton.NoButton)
    released.assert_called_once_with(0.1, 1)
    zoom.clear_gate()
    assert not axes.patches and not axes.collections and not axes.texts
    zoom.set_gate(0, 1, bounds=(-2, 2.01), step=0.01)
    _mouse(qapp, canvas, _PRESS, start)
    canvas.figure.clear()
    other = canvas.figure.subplots()
    zoom.bind(other, "raw", [])
    _mouse(qapp, canvas, _RELEASE, start)
    assert not zoom.active and not other.patches and not other.collections
    released.assert_called_once()
    zoom.clear()
    zoom.clear_gate()
