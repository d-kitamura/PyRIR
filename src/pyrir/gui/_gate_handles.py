"""IRの切り出し範囲を時間波形に重ねる。両端は未補正ラグの整数標本で扱う。"""

from matplotlib.collections import LineCollection
from matplotlib.patches import Rectangle
from matplotlib.transforms import ScaledTranslation

_EDGE = "#007568"


class GateHandles:
    def __init__(self, axes, start, stop, bounds, step):
        self._axes = axes
        self._step = step
        self._bounds = tuple(round(t / step) for t in bounds)
        self._indices = [round(start / step), round(stop / step)]
        self.dragging = False
        # 横は秒、縦は軸内の比率。測定線の本数・凡例や軸の自動範囲に影響させない。
        transform = axes.get_xaxis_transform()
        self._area = axes.add_artist(
            Rectangle(
                (0, 0), 0, 1, transform=transform, facecolor="#13ac9c", alpha=0.14, edgecolor="none"
            )
        )
        self._edges = axes.add_collection(
            LineCollection([], transform=transform, colors=_EDGE, linewidths=1.5, zorder=3),
            autolim=False,
        )
        # つまみは選択範囲の外に配置。両端が1ピクセルに収まっても左右でつかみ分ける。
        self._handles = [
            axes.text(
                0,
                1,
                "↔",
                transform=transform
                + ScaledTranslation(dx / 72, -11 / 72, axes.figure.dpi_scale_trans),
                clip_on=True,
                ha="center",
                va="center",
                color="white",
                fontfamily="DejaVu Sans",
                fontsize=11,
                bbox=dict(boxstyle="round,pad=0.15", fc=_EDGE, ec="white"),
                zorder=4,
            )
            for dx in (-7, 7)
        ]
        self._place()

    @property
    def seconds(self):
        start, stop = self._indices
        return start * self._step, stop * self._step

    def _place(self):
        start, stop = self.seconds
        self._area.set_bounds(start, 0, stop - start, 1)
        self._edges.set_segments([[(t, 0), (t, 1)] for t in self.seconds])
        for handle, t in zip(self._handles, self.seconds, strict=True):
            handle.set_x(t)
        self.update_visibility()

    def update_visibility(self):
        # 深く拡大すると、画面外の文字の座標が描画ライブラリの整数範囲を超え得る。
        left, right = self._axes.get_xlim()
        for handle in self._handles:
            handle.set_visible(left <= handle.get_position()[0] <= right)

    def remove(self):
        for artist in (self._area, self._edges, *self._handles):
            if artist.axes is not None:
                artist.remove()

    def hit(self, event):
        """矢印を優先し、縦線の近傍ならポインタに近い方を選ぶ。"""
        if event.inaxes is not self._axes:
            return None
        transform = self._axes.get_xaxis_transform()
        scale = self._axes.figure.dpi / 72
        closest = None
        distance = 5 * scale
        for i, t in enumerate(self.seconds):
            handle = self._handles[i]
            if not handle.get_visible():
                continue
            x, _ = transform.transform((t, 0.5))
            dx = abs(event.x - x)
            hx, hy = handle.get_transform().transform(handle.get_position())
            if abs(event.x - hx) <= 7 * scale and abs(event.y - hy) <= 8 * scale:
                return i
            if dx <= distance:
                closest, distance = i, dx
        return closest

    def press(self, edge, time):
        # 線の少し横で押しただけでは範囲を変えない。移動量を押下時から通算する。
        self._edge = edge
        self._anchor = time
        self._initial = self._indices[edge]
        self.dragging = True
        self._moved = False

    def move(self, time):
        start, stop = self._indices
        low, high = self._bounds
        if self._edge == 0:
            high = stop - 2
        else:
            low = start + 2
        target = self._initial + round((time - self._anchor) / self._step)
        index = max(low, min(target, high))
        if index == self._indices[self._edge]:
            return False
        self._indices[self._edge] = index
        self._moved = True
        self._place()
        return True

    def release(self):
        self.dragging = False
        return self._moved
