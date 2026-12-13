"""振幅・位相の表示。切り出しと全長で横軸の範囲をそろえ、各FFTの周波数点は保つ。"""

import math

from matplotlib.ticker import NullFormatter, StrMethodFormatter

from ._zoom import plot_values
from .history import series_style


def _magnitude_limits(originals, gates):
    # 全長の極値に余白を取り、切替のたびに同じ山の高さが変わるのを防ぐ。
    # 切り出した曲線が余白を超える場合だけ両方式の範囲を広げ、谷も隠さない。
    low, high = math.inf, -math.inf
    for report in originals:
        if "magnitude" in report["plots"]:
            values = plot_values("magnitude", report["plots"]["magnitude"])
            low, high = min(low, min(values)), max(high, max(values))
    if low <= high:
        span = high - low
        step = 1 if span < 10 else 5 if span < 50 else 10
        margin = max(1.5, span * 0.12)
        low = max(-123, step * math.floor((low - margin) / step))
        high = step * math.ceil((high + margin) / step)
    for report in originals:
        gate = gates.get(id(report))
        if gate and gate.result is not None:
            values = plot_values("magnitude", gate.result["plots"]["magnitude"])
            if min(values) < low:
                low = min(values) - 1
            if max(values) > high:
                high = max(values) + 1
    return (low, high) if low < high else None


def set_response_axes(axes, kind, scale, originals, gates):
    # 各FFTの最初と最後の点はFFT長でわずかに異なる。共通の評価帯域を基準にする。
    bands = [
        (source.measurement.passband_start_hz, source.measurement.passband_stop_hz)
        for report in originals
        if (source := report.get("_fft_source")) is not None
    ]
    if scale == "log":
        axes.set_xscale("log")
        axes.xaxis.set_major_formatter(StrMethodFormatter("{x:g}"))
        axes.xaxis.set_minor_formatter(NullFormatter())
    if bands:
        first = min(start for start, _ in bands)
        last = max(stop for _, stop in bands)
        if scale == "log":
            factor = (last / first) ** 0.05
            axes.set_xlim(first / factor, last * factor)
        else:
            margin = (last - first) * 0.025
            axes.set_xlim(max(0, first - margin), last + margin)
    if kind == "magnitude":
        axes.ticklabel_format(axis="y", useOffset=False)
        if limits := _magnitude_limits(originals, gates):
            axes.set_ylim(*limits)
    else:
        axes.set_yticks([-180, -90, 0, 90, 180])
        axes.set_ylim(-185, 185)


def plot_gate_comparison(axes, original, cropped, logarithmic):
    """違う格子を行ごとに対応付けず、同じHz軸に2本の線として描く。"""
    from .results_data import frequency_series

    # 実線の上に破線を重ねると、完全に一致する箇所も2色で見える。
    for report, label, color, style in (
        (original, "切り出しなし", series_style(1)[1], "-"),
        (cropped, "切り出しあり", series_style(0)[1], "--"),
    ):
        points = frequency_series(report, "magnitude", logarithmic=logarithmic)
        x = points["x"]
        axes.plot(
            x,
            plot_values("magnitude", points),
            style if len(x) > 1 else ".",
            color=color,
            linewidth=1.25,
            label=label,
        )
