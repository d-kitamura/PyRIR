"""表示中の全系列をまとめて、ポインタを中心に拡大・縮小し、ドラッグで移動する。"""

import math
import sys

from matplotlib.backend_bases import MouseButton
from matplotlib.ticker import MaxNLocator, NullFormatter, ScalarFormatter
from PySide6.QtCore import QObject, Qt, Signal

from ._gate_handles import GateHandles

_PHASES = ("phase", "phase_corrected")
# 両端だけでなく上限 / 下限も浮動小数点で表せる範囲に収める。
_LOG_LIMIT = math.log(sys.float_info.max) / 2


def plot_values(kind: str, series: dict) -> list:
    """描画だけに適用する下限。数値表では振幅0と有限な値を区別し続ける。"""
    values = series["y"]
    if kind == "magnitude":
        return [max(y, -120) if y is not None else -120 for y in values]
    return values


def _view(bounds, home, logarithmic, *, centre=None, factor=1.0, shift=0.0):
    """軸の表示幅を単位に移動するか、中心から両端までの距離を同じ割合で変える。"""
    if centre is None and not shift:
        return bounds
    low, high = bounds
    first, last = home
    # 周波数軸は横向きでも縦向きでも、画面の距離に比例する log(Hz) で扱う。
    if logarithmic:
        low, high, first, last = map(math.log, (low, high, first, last))
    span = high - low
    if centre is None:
        low, high = low + shift * span, high + shift * span
    else:
        if not 1e-9 <= factor * span / (last - first) <= 8:
            return None
        if logarithmic:
            centre = math.log(centre)
        low, high = centre + (low - centre) * factor, centre + (high - centre) * factor
    if logarithmic:
        # 極端に大きなドラッグでも、指数変換と軸外の目盛の計算を発散させない。
        if not -_LOG_LIMIT < low < high < _LOG_LIMIT:
            return None
        low, high = math.exp(low), math.exp(high)
    # ほぼ一定の振幅を深く拡大したときは、元の幅に対する比率だけでは
    # 上端と下端の差の有効桁が尽き、ポインタ直下の値が動いてしまう。
    if not low < high or (factor <= 1 and math.isclose(low, high, rel_tol=1e-11)):
        return None
    return low, high


class PlotZoom(QObject):
    """1つのキャンバスで軸を作り直しても、マウス操作の接続は一度だけ行う。"""

    changed = Signal()
    axes_changed = Signal()
    gate_moved = Signal(float, float)
    gate_released = Signal(float, float)

    def __init__(self, canvas):
        super().__init__(canvas)
        self.canvas = canvas
        self._gate = None
        if canvas.figure.get_constrained_layout():
            # 拡大時も枠の位置を保てるよう、小数の桁や指数表示が増える分を
            # 最初から左右と上下に確保する。余白の単位はインチ。
            canvas.figure.get_layout_engine().set(w_pad=0.28, h_pad=0.15)
        self.clear()
        canvas.mpl_connect("scroll_event", self._scroll)
        canvas.mpl_connect("resize_event", self._resize)
        canvas.mpl_connect("button_press_event", self._press)
        canvas.mpl_connect("motion_notify_event", self._move)
        canvas.mpl_connect("button_release_event", self._release)
        canvas.mpl_connect("figure_leave_event", self._leave)

    def clear(self, *, keep_limits=False):
        self.clear_gate()
        self._drag = None
        self.canvas.unsetCursor()
        self._axes = None
        self._reports = ()
        self._points = {}
        self._ticks = None
        # FFTを待つ間は古い系列を破棄し、同じ周波数帯を見比べるための倍率と位置だけ残す。
        if not keep_limits:
            self._zoom_frame = None
            self._kind = None
            self._limits = None
            self._magnitude_sources = frozenset()
            self.held_scale = False
        self.axes_changed.emit()

    @property
    def active(self):
        return self._axes is not None and self._limits is not None

    def bind(self, axes, kind: str, reports, *, keep=False):
        """描画直後の範囲を記憶する。reportsは描画線と同順。位相の切替時は範囲を保てる。"""
        same_axis = self._kind == kind or (self._kind in _PHASES and kind in _PHASES)
        limits = self._limits if keep and same_axis and not self.held_scale else None
        zoom_frame = self._zoom_frame
        # 同じ測定なら初めて切り出したときも縦軸を固定する。全長と切り出しは
        # _fft_source を共有するので、2本を重ねたときも測定の集合は変わらない。
        sources = (
            frozenset(id(r.get("_fft_source", r)) for r in reports)
            if kind == "magnitude"
            else frozenset()
        )
        previous_y = None
        if keep and sources and sources == self._magnitude_sources and limits is None:
            previous_y = (self._limits or self._home)[1]
        self.clear()
        self._magnitude_sources = sources
        self._axes = axes
        self._kind = kind
        self._reports = tuple(reports)
        self._home = (axes.get_xlim(), axes.get_ylim())
        self._ticks = {
            axis: (axis.get_major_locator(), axis.get_major_formatter(), axis.get_minor_formatter())
            for axis in (axes.xaxis, axes.yaxis)
        }
        if previous_y is not None and previous_y != self._home[1]:
            # 表示から外れる新しい極値はリセット操作で見られるようにする。
            # 横軸には手を触れず、拡大前の目盛と表示点をそのまま使う。
            self.held_scale = True
            self._limits = self._home[0], previous_y
            axes.set_ylim(previous_y)
        # 線形軸を移動・縮小すると左端が0 Hz以下になり得る。対数に戻すときは
        # その場合だけ横軸を全域に戻し、縦方向の拡大や移動は保つ。
        if limits is not None and axes.get_xscale() == "log" and limits[0][0] <= 0:
            limits = (self._home[0], limits[1]) if limits[1] != self._home[1] else None
        if limits is not None:
            if zoom_frame is not None:
                # 目盛の桁数が拡大前と違っても、再描画で枠を左右に動かさない。
                axes.set_position(zoom_frame)
                self._zoom_frame = zoom_frame
            self._apply(limits)
        self.axes_changed.emit()

    def set_gate(
        self,
        start_seconds: float,
        stop_seconds: float,
        *,
        bounds: tuple[float, float],
        step: float,
    ):
        """IRの時間波形に標本境界を描く。終端は切り出しに含めない。"""
        self.clear_gate()
        if self._kind == "ir":
            self._gate = GateHandles(self._axes, start_seconds, stop_seconds, bounds, step)
            self.canvas.draw_idle()

    def focus_gate(self):
        """両端の外も見えるようにして、切り出し境界の前後を確認する。"""
        if self._gate is not None:
            start, stop = self._gate.seconds
            margin = (stop - start) * 0.2
            self._update(((start - margin, stop + margin), self._home[1]))

    def clear_gate(self):
        if self._gate is not None:
            self._gate.remove()
            self._gate = None
            self.canvas.unsetCursor()
            self.canvas.draw_idle()

    def update_vertical_range(self, bounds, *, scale_changed):
        """周波数軸の全域を更新する。尺度を変えたときは横方向の拡大・移動だけを保つ。"""
        self._home = self._home[0], tuple(bounds)
        limits = self._limits
        if scale_changed:
            axis = self._axes.yaxis
            # set_yscale が設定した新しい目盛を、リセット後にも使う。
            self._ticks[axis] = (
                axis.get_major_locator(),
                axis.get_major_formatter(),
                axis.get_minor_formatter(),
            )
            if limits is not None:
                limits = (limits[0], self._home[1]) if limits[0] != self._home[0] else None
            self._axes.set_in_layout(True)
        self._apply(limits)

    def series(self, report: dict, kind: str) -> dict:
        """数値表にもグラフに使ったのと同じ標本を渡す。"""
        if kind == self._kind and id(report) in self._points:
            return self._points[id(report)]
        if self._axes is not None and kind in ("magnitude", *_PHASES):
            from .results_data import frequency_series

            return frequency_series(report, kind, logarithmic=self._axes.get_xscale() == "log")
        return report["plots"][kind]

    def _resize(self, event):
        self._zoom_frame = None
        if self._axes is not None:
            self._axes.set_in_layout(True)

    def _cursor(self, event):
        if self._drag is not None:
            shape = Qt.CursorShape.ClosedHandCursor
        elif self._gate and (self._gate.dragging or self._gate.hit(event) is not None):
            shape = Qt.CursorShape.SizeHorCursor
        elif self._axes is not None and event.inaxes is self._axes:
            shape = Qt.CursorShape.OpenHandCursor
        else:
            self.canvas.unsetCursor()
            return
        if self.canvas.cursor().shape() != shape:
            self.canvas.setCursor(shape)

    def _leave(self, event):
        if self._drag is None and not (self._gate and self._gate.dragging):
            self.canvas.unsetCursor()

    def _relative_position(self, event):
        # Matplotlibのevent.x, yは整数。高DPIでも移動量を丸めないように、Qtのときは
        # 元の座標を軸の描画枠と同じ左下原点の物理ピクセルに変換する。
        if event.guiEvent is not None:
            x, y = self.canvas.mouseEventCoords(event.guiEvent)
        else:
            x, y = event.x, event.y
        # 注記の折返し等で枠の位置や大きさが変わっても、枠に対する比率で追従する。
        return self._axes.transAxes.inverted().transform((x, y))

    def _gate_time(self, event):
        # 軸外で離すとevent.xdataはNone。軸枠での相対位置から範囲外の時刻も求める。
        left, right = self._axes.get_xlim()
        return left + self._relative_position(event)[0] * (right - left)

    def _press(self, event):
        if self._axes is None or event.inaxes is not self._axes or event.button != MouseButton.LEFT:
            return
        edge = self._gate.hit(event) if self._gate else None
        if edge is not None:
            self._gate.press(edge, self._gate_time(event))
        else:
            self._drag = self._relative_position(event), self._limits
        self._cursor(event)

    def _move_gate(self, event, *, release=False):
        gate = self._gate
        if event is not None and gate.move(self._gate_time(event)):
            self.canvas.draw_idle()
            self.gate_moved.emit(*gate.seconds)
        # ドラッグ中の表示更新と、確定時のFFTの要求を分ける。
        if release and gate.release():
            self.gate_released.emit(*gate.seconds)

    def _move(self, event):
        # ウィンドウを切り替えたなどの理由でボタンを離した通知が届かなくても、
        # 次の移動でグラフや境界がポインタに付いてきてしまわないようにする。
        lost = event.guiEvent is not None and MouseButton.LEFT not in event.buttons
        if self._gate and self._gate.dragging:
            self._move_gate(None if lost else event, release=lost)
        elif self._drag is not None:
            if lost:
                self._drag = None
            else:
                self._pan(event)
        self._cursor(event)

    def _release(self, event):
        if event.button != MouseButton.LEFT:
            return
        if self._gate and self._gate.dragging:
            self._move_gate(event, release=True)
        elif self._drag is not None:
            self._pan(event)
            self._drag = None
        self._cursor(event)

    def _pan(self, event):
        # 直前の移動からの差を積み上げず、押した時点の範囲と位置を使い続ける。
        # グラフを右へ動かすには、横軸の表示区間を逆向き（左）へ移す。
        start, limits = self._drag
        dx, dy = start - self._relative_position(event)
        # 高DPIで描画枠を再計算すると、同じ画素でも軸内の比率に丸め誤差が出る。
        if abs(dx) <= 1e-12 and abs(dy) <= 1e-12:
            self._update(limits)
            return
        axes = self._axes
        xlim, ylim = limits or self._home
        xlim = _view(xlim, self._home[0], axes.get_xscale() == "log", shift=dx)
        ylim = _view(ylim, self._home[1], axes.get_yscale() == "log", shift=dy)
        if xlim is not None and ylim is not None:
            self._update((xlim, ylim))

    def _scroll(self, event):
        if self._gate and self._gate.dragging:
            return
        if self._axes is None or event.inaxes is not self._axes or self._drag is not None:
            return
        if event.xdata is None or event.ydata is None:
            return
        step = event.step
        both = "ctrl" in event.modifiers or event.key in ("control", "ctrl")
        if event.guiEvent is not None:
            # タッチパッドではMatplotlibが1ピクセルをホイール1目盛として渡すことがある。
            # Qtの角度が得られるときは、通常のホイールと同じ120単位を1目盛として扱う。
            wheel = event.guiEvent
            step = wheel.angleDelta().y() / 120 or wheel.pixelDelta().y() / 40
            both = bool(wheel.modifiers() & Qt.KeyboardModifier.ControlModifier)
            wheel.accept()
        if not step:
            return
        factor = 1.25 ** (-max(-8, min(step, 8)))
        xlim, ylim = self._limits or self._home
        xlim = _view(
            xlim, self._home[0], self._axes.get_xscale() == "log", centre=event.xdata, factor=factor
        )
        if both:
            ylim = _view(
                ylim,
                self._home[1],
                self._axes.get_yscale() == "log",
                centre=event.ydata,
                factor=factor,
            )
        if xlim is not None and ylim is not None:
            self._update((xlim, ylim))

    @property
    def horizontal_scale(self) -> float | None:
        """初期表示に対する倍率。対数軸でも画面上の距離の比で示す。"""
        if self._axes is None:
            return None
        low, high = (self._limits or self._home)[0]
        first, last = self._home[0]
        if self._axes.get_xscale() == "log":
            low, high, first, last = map(math.log, (low, high, first, last))
        return (last - first) / (high - low)

    def _step_limits(self, inward: bool):
        scale = self.horizontal_scale
        if scale is None or (not inward and scale <= 1 + 1e-12):
            return None
        xlim, ylim = self._limits or self._home
        logarithmic = self._axes.get_xscale() == "log"
        left, right = xlim
        midpoint = math.sqrt(left) * math.sqrt(right) if logarithmic else (left + right) / 2
        # ホイール倍率や縦軸の移動を保持する。縮小ボタンは初期幅までとする。
        factor = 0.5 if inward else min(2.0, scale)
        bounds = _view(xlim, self._home[0], logarithmic, centre=midpoint, factor=factor)
        if bounds is None:
            return None
        return bounds, ylim

    def can_step(self, inward: bool) -> bool:
        return self._step_limits(inward) is not None

    def step(self, inward: bool):
        """拡大・縮小ボタンでは表示中の横軸の中央を固定する。"""
        if self._drag is not None or (self._gate and self._gate.dragging):
            return
        limits = self._step_limits(inward)
        if limits is None:
            return
        # 拡大してすぐ元の範囲へ戻った場合、変換の丸めだけで操作中の状態を残さない。
        xlim, ylim = limits
        first, last = self._home[0]
        tolerance = (last - first) * 1e-12
        if (
            ylim == self._home[1]
            and abs(xlim[0] - first) <= tolerance
            and abs(xlim[1] - last) <= tolerance
        ):
            self._update(None)
        else:
            self._update(limits)

    def reset(self):
        if self._axes is None:
            self._limits = None
            return
        if self._gate and self._gate.dragging:
            self._move_gate(None, release=True)
        self._drag = None
        self.canvas.unsetCursor()
        self._update(None)

    def _update(self, limits):
        if limits == self._limits:
            return
        # 操作中に目盛文字の長さで軸枠が動くと、ポインタの直下がずれてしまう。
        # 画面サイズを変えた時とリセット時には自動配置に戻す。
        self.held_scale = False
        self._axes.set_in_layout(limits is None)
        if self._kind in ("magnitude", *_PHASES):
            self._zoom_frame = self._axes.get_position().frozen() if limits is not None else None
        self._apply(limits)
        self.changed.emit()
        self.canvas.draw_idle()

    def _set_ticks(self, axis, bounds):
        # 横軸では小数の桁が増えても隣の数字と重ならないようにする。対数軸では
        # 10のべき乗の目盛がなくなる狭い範囲でも軸の値を読めるようにする。
        ticks, labels, minor = self._ticks[axis]
        log = axis.get_scale() == "log"
        if self.active and (not log or bounds[1] / bounds[0] < 10):
            if axis is self._axes.xaxis:
                ticks = MaxNLocator(nbins=max(3, min(10, axis.get_tick_space() // 2)))
            elif log or (self._kind in _PHASES and bounds != self._home[1]):
                ticks = MaxNLocator(nbins=6)
            if log:
                labels = ScalarFormatter()
                minor = NullFormatter()
        axis.set_major_locator(ticks)
        axis.set_major_formatter(labels)
        axis.set_minor_formatter(minor)

    def _apply(self, limits):
        previous = self._limits
        self._limits = limits
        xlim, ylim = limits or self._home
        axes = self._axes
        axes.set_xlim(xlim)
        axes.set_ylim(ylim)
        if self._gate:
            self._gate.update_visibility()
        self._set_ticks(axes.xaxis, xlim)
        self._set_ticks(axes.yaxis, ylim)
        # 色で表す図の更新は、表示範囲を確定した後のchanged通知で描画側に任せる。
        if not self._reports:
            return
        # 縦方向だけ動かした場合、極値を選ぶ横軸の区間は変わらない。
        if previous is not None and limits is not None and previous[0] == xlim:
            return
        from .results_data import visible_series

        self._points.clear()
        for report, line in zip(self._reports, axes.lines, strict=True):
            if self.active:
                self._points[id(report)] = visible_series(
                    report, self._kind, xlim, logarithmic=axes.get_xscale() == "log"
                )
            points = self.series(report, self._kind)
            line.set_data(points["x"], plot_values(self._kind, points))
