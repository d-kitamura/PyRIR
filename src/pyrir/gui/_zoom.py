"""表示中の全系列を、マウスポインタの位置を保って拡大・縮小する。"""

import math

from matplotlib.ticker import MaxNLocator, ScalarFormatter
from PySide6.QtCore import QObject, Qt, Signal

_PHASES = ("phase", "phase_corrected")


def plot_values(kind: str, series: dict) -> list:
    """描画だけに適用する下限。数値表では振幅0と有限な値を区別し続ける。"""
    values = series["y"]
    if kind == "magnitude":
        return [max(y, -120) if y is not None else -120 for y in values]
    return values


def _scaled(bounds, centre, factor, *, logarithmic=False):
    """軸上で中心から両端までの距離を同じ割合で変える。対数軸はlog(Hz)で計算する。"""
    low, high = bounds
    if logarithmic:
        low, high, centre = map(math.log, (low, high, centre))
    limits = (centre + (low - centre) * factor, centre + (high - centre) * factor)
    return tuple(map(math.exp, limits)) if logarithmic else limits


class PlotZoom(QObject):
    """1つのキャンバスで軸を作り直しても、ホイールの接続は一度だけ行う。"""

    changed = Signal()

    def __init__(self, canvas):
        super().__init__(canvas)
        self.canvas = canvas
        if canvas.figure.get_constrained_layout():
            # 拡大時も枠の位置を保てるよう、小数の桁や指数表示が増える分を
            # 最初から左右と上下に確保する。余白の単位はインチ。
            canvas.figure.get_layout_engine().set(w_pad=0.28, h_pad=0.15)
        self.clear()
        canvas.mpl_connect("scroll_event", self._scroll)
        canvas.mpl_connect("resize_event", self._resize)

    def clear(self):
        self._axes = None
        self._kind = None
        self._reports = ()
        self._points = {}
        self._limits = None
        self._ticks = None

    @property
    def active(self):
        return self._limits is not None

    def bind(self, axes, kind: str, reports, *, keep=False):
        """描画直後の範囲を記憶する。reportsは描画線と同順。位相の切替時は範囲を保てる。"""
        same_axis = self._kind == kind or (self._kind in _PHASES and kind in _PHASES)
        limits = self._limits if keep and same_axis else None
        self.clear()
        self._axes = axes
        self._kind = kind
        self._reports = tuple(reports)
        self._home = (axes.get_xlim(), axes.get_ylim())
        self._ticks = (
            axes.xaxis.get_major_locator(),
            axes.xaxis.get_major_formatter(),
            axes.yaxis.get_major_locator(),
        )
        if limits is not None:
            self._apply(limits)

    def series(self, report: dict, kind: str) -> dict:
        """数値表にもグラフに使ったのと同じ標本を渡す。"""
        if kind == self._kind and id(report) in self._points:
            return self._points[id(report)]
        return report["plots"][kind]

    def _resize(self, event):
        if self._axes is not None:
            self._axes.set_in_layout(True)

    def _scroll(self, event):
        if self._axes is None or event.inaxes is not self._axes or not event.step:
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
        log_x = self._axes.get_xscale() == "log"
        # 軸が浮動小数点の丸めで潰れたり、極端な縮小で対数軸が発散するのを避ける。
        left, right = self._home[0]
        span = math.log(xlim[1] / xlim[0]) if log_x else xlim[1] - xlim[0]
        initial = math.log(right / left) if log_x else right - left
        if not 1e-9 <= factor * span / initial <= 8:
            return
        xlim = _scaled(xlim, event.xdata, factor, logarithmic=log_x)
        if both:
            low, high = self._home[1]
            if not 1e-9 <= factor * (ylim[1] - ylim[0]) / (high - low) <= 8:
                return
            ylim = _scaled(ylim, event.ydata, factor)
            # ほぼ一定の振幅を深く拡大したときは、元の幅に対する比率だけでは
            # 上端と下端の差の有効桁が尽き、カーソル位置が動いてしまう。
            if factor < 1 and math.isclose(*ylim, rel_tol=1e-11):
                return
        # ホイール中に目盛文字の長さで軸枠が動くと、ポインタの直下がずれてしまう。
        # 画面サイズを変えた時とリセット時には自動配置に戻す。
        self._axes.set_in_layout(False)
        self._apply((xlim, ylim))
        self.changed.emit()
        self.canvas.draw_idle()

    def reset(self):
        if not self.active:
            return
        self._axes.set_in_layout(True)
        self._apply(None)
        self.changed.emit()
        self.canvas.draw_idle()

    def _apply(self, limits):
        from .results_data import visible_series

        self._limits = limits
        xlim, ylim = limits or self._home
        axes = self._axes
        axes.set_xlim(xlim)
        axes.set_ylim(ylim)
        # 拡大時は小数の桁が増えても隣の数字と重ならないよう、軸幅に合わせて
        # 目盛を減らす。対数軸は10のべき乗の目盛がなくなる狭い範囲にも対応する。
        x_ticks, x_labels, y_ticks = self._ticks
        log_x = axes.get_xscale() == "log"
        if self.active and (not log_x or xlim[1] / xlim[0] < 10):
            x_ticks = MaxNLocator(nbins=max(3, min(10, axes.xaxis.get_tick_space() // 2)))
            if log_x:
                x_labels = ScalarFormatter()
        axes.xaxis.set_major_locator(x_ticks)
        axes.xaxis.set_major_formatter(x_labels)
        if self._kind in _PHASES:
            if ylim != self._home[1]:
                y_ticks = MaxNLocator(nbins=6)
            axes.yaxis.set_major_locator(y_ticks)

        self._points.clear()
        for report, line in zip(self._reports, axes.lines, strict=True):
            if self.active:
                self._points[id(report)] = visible_series(report, self._kind, xlim)
            points = self.series(report, self._kind)
            line.set_data(points["x"], plot_values(self._kind, points))
