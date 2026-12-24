"""残響時間の図。積分後の減衰曲線と、雑音の推定に使った局所パワーを分ける。"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import TYPE_CHECKING

import numpy as np

from .history import series_style

if TYPE_CHECKING:
    from matplotlib.axes import Axes
    from matplotlib.lines import Line2D

    from pyrir._decay_models import BandDecay, DecayFit, NoiseEstimate, ReverberationResult

    from ._plot_area import PlotArea

_FIT = "#b42c52"
_CROSSING = "#526879"
_NOISE = "#13725b"
_GUIDE = "#ad5108"
_RETRY = "#74439c"


@dataclass(eq=False, slots=True)
class _Trace:
    """時間軸はEDCでは個々の測定の標本時刻、雑音診断では短区間の中央時刻。"""

    line: Line2D
    levels: np.ndarray
    rate: float
    times: np.ndarray | None = None
    endpoints: tuple[int, ...] = ()

    def show(self, limits: tuple[float, float] | None = None) -> None:
        from .results_data import _DISPLAY_BINS, _extrema_indices

        first, stop = 0, self.levels.size
        if limits is not None:
            # 軸の端まで線を引けるよう、隣の点も残す。窓外へ移動したら線を消す。
            if self.times is None:
                first = math.floor(limits[0] * self.rate)
                stop = math.ceil(limits[1] * self.rate) + 1
            else:
                first = int(np.searchsorted(self.times, limits[0])) - 1
                stop = int(np.searchsorted(self.times, limits[1], side="right")) + 1
            first, stop = max(0, first), min(stop, self.levels.size)
        if stop <= first:
            self.line.set_data([], [])
            return

        # 間引くのは描画点だけ。回帰に使った両端の元の値も必ず含める。
        window = self.levels[first:stop]
        edges = np.linspace(0, window.size, _DISPLAY_BINS + 1, dtype=np.intp)
        indices = _extrema_indices(window, edges) + first
        for index in self.endpoints:
            if first <= index < stop:
                indices = np.union1d(indices, index)
        seconds = indices / self.rate if self.times is None else self.times[indices]
        self.line.set_data(seconds, self.levels[indices])


def _crossing(axes: Axes, estimate: NoiseEstimate, label: str) -> None:
    if not estimate.reason and estimate.intersection_s is not None:
        axes.axvline(estimate.intersection_s, color=_CROSSING, linestyle=":", label=label)


def _fit(axes: Axes, fit: DecayFit, rate: float, letter: str) -> tuple[int, ...]:
    if (
        fit.time_s is None
        or fit.start is None
        or fit.stop is None
        or fit.intercept_db is None
        or fit.slope_db_s is None
    ):
        return ()
    # stopは排他端。間引いた曲線からしきい値を読み直したり、0 dBや−60 dBまで
    # 延長したりすると、実際に観測して直線を当てた範囲を見分けられなくなる。
    endpoints = (fit.start, fit.stop - 1)
    seconds = np.array(endpoints) / rate
    axes.axvspan(*seconds, color=_FIT, alpha=0.065, linewidth=0)
    axes.plot(
        seconds,
        fit.intercept_db + fit.slope_db_s * seconds,
        "--o",
        color=_FIT,
        linewidth=2,
        markersize=4,
        label=f"{letter} T{fit.width_db} 回帰",
        zorder=5,
    )
    return endpoints


def _decay(
    axes: Axes, band: BandDecay, rate: float, index: int, selected: bool, count: int, width: int
) -> _Trace:
    letter, color = series_style(index)
    curve = band.curve
    label = letter
    style = "-"
    if not curve.corrected:
        label += " 未補正"
        style = ":"
    elif count == 1:
        label += " 減衰曲線"
    # 多数の測定の凡例が図を覆うときは左の一覧を使う。未補正の点線だけは
    # 算出済みの曲線と誤解しないよう、測定の記号とは別に区別する。
    if count > 4 and not selected:
        label = "_nolegend_" if curve.corrected else "未補正"
    (line,) = axes.plot(
        [],
        [],
        style,
        color=color,
        label=label,
        linewidth=1.7 if selected else 1.2,
        marker="." if curve.levels_db.size == 1 else None,
        zorder=3 if selected else 2,
    )
    endpoints = ()
    if selected and curve.corrected:
        fit = next((item for item in curve.fits if item.width_db == width), None)
        if fit is not None and fit.time_s is None:
            # 交点を採用できても必要な深さや余裕が不足することがある。回帰線は引かない。
            depth = 5 + width
            axes.axhline(-depth, color=_GUIDE, linestyle="--", label=f"T{width} −{depth} dB")
        elif fit is not None:
            endpoints = _fit(axes, fit, rate, letter)
        if band.estimate is not None:
            _crossing(axes, band.estimate, f"{letter} 交点")
    return _Trace(line, curve.levels_db, rate, endpoints=endpoints)


def in_observation(result: ReverberationResult, seconds: float) -> bool:
    # 点は平均区間の中心にしかないため、最後の点の時刻は観測の終端ではない。
    return 0 <= seconds < (result.stop_lag_samples - result.start_lag_samples) / result.rate_hz


def _diagnostic_marks(
    axes: Axes, result: ReverberationResult, estimate: NoiseEstimate, reference: float
) -> None:
    """不成立の理由を示す。試算の目印を採用した交点・雑音と区別する。"""
    diagnostic = estimate.diagnostic
    if diagnostic is None:
        return
    if diagnostic.interval_s is not None:
        label = "通常の区間" if diagnostic.retry_detail else "確認区間"
        axes.axvspan(*diagnostic.interval_s, color=_GUIDE, alpha=0.15, linewidth=0, label=label)
    if diagnostic.retry_interval_s is not None:
        # 2つの区間が完全に重なっても、最初の帯の上に斜線が残る。
        axes.axvspan(
            *diagnostic.retry_interval_s,
            facecolor="none",
            edgecolor=_RETRY,
            linewidth=0.8,
            hatch="///",
            alpha=0.6,
            label="再推定の区間",
        )
    candidate = diagnostic.candidate_s
    if candidate is not None and in_observation(result, candidate):
        axes.axvline(candidate, color=_GUIDE, linestyle="--", label="交点候補")
    if diagnostic.point_indices:
        # 表示点の間引きや拡大にかかわらず、判定に使った区間の実際の時刻に置く。
        indices = list(diagnostic.point_indices)
        axes.plot(
            estimate.times_s[indices],
            estimate.levels_db[indices] - reference,
            "o",
            markeredgecolor="#b32524",
            markeredgewidth=1.6,
            markerfacecolor="none",
            markersize=7,
            zorder=5,
            label="強い点",
        )


def _noise(
    axes: Axes, estimate: NoiseEstimate, result: ReverberationResult, index: int
) -> _Trace | None:
    letter, color = series_style(index)
    # 帯域ごとの短区間の最大パワーを0 dBとする。残響の開始エネルギーで
    # 正規化したEDCとは基準が異なる。無音の区間には線を引かない。
    finite = np.isfinite(estimate.levels_db)
    if not finite.any():
        return None
    reference = estimate.levels_db[finite].max()
    (line,) = axes.plot(
        [], [], ".-", color=color, markersize=3, linewidth=1, label=f"{letter} 最大 0 dB"
    )
    provisional = bool(estimate.reason) or estimate.diagnostic is not None
    window = estimate.window if not provisional else None
    if window is not None:
        # 変動時に局所的に雑音を見積もった時間帯。点の中心時刻で端を丸めない。
        axes.axvspan(
            window.start_s,
            window.stop_s,
            color=_NOISE,
            alpha=0.15,
            linewidth=0,
            label="雑音を測った区間",
        )
    if provisional:
        _diagnostic_marks(axes, result, estimate, reference)
    noise = estimate.diagnostic.noise_power if estimate.diagnostic else estimate.noise_power
    if noise is not None and noise > 0:
        label = "雑音の推定値" if window is not None else "雑音"
        axes.axhline(
            10 * math.log10(noise) - reference,
            color=_GUIDE if provisional else _NOISE,
            linestyle="-.",
            label="雑音（仮）" if provisional else label,
        )
    if (
        not provisional
        and estimate.intersection_s is not None
        and estimate.intercept_db is not None
        and estimate.slope_db_s is not None
        and estimate.slope_db_s < 0
    ):
        # 後期の傾きは雑音との交点を探すためのもの。T20等の回帰線を流用しない。
        end = estimate.intersection_s
        # 遅い減衰を追い直した場合、再推定の開始より前の響きには当てはめない。
        start = max(estimate.late_start_s or 0.0, end - 30 / abs(estimate.slope_db_s))
        seconds = np.array([start, end])
        axes.plot(
            seconds,
            estimate.intercept_db + estimate.slope_db_s * seconds - reference,
            "--",
            color=_FIT,
            linewidth=1.8,
            label="後期の傾き",
        )
        _crossing(axes, estimate, "交点")
    return _Trace(line, estimate.levels_db - reference, result.rate_hz, times=estimate.times_s)


def style_decay_axes(axes: Axes) -> None:
    """開始点、減衰曲線、雑音の3つの図で目盛りと補助線をそろえる。"""
    axes.grid(True, color="#dbe5ed", linewidth=0.8)
    axes.set_axisbelow(True)
    for spine in axes.spines.values():
        spine.set_visible(False)
    axes.tick_params(colors="#435b71", length=0, pad=5)
    axes.xaxis.label.set_color("#435b71")
    axes.yaxis.label.set_color("#435b71")


def _format_graph(area: PlotArea, axes: Axes, diagnostics: bool) -> None:
    axes.set_xlabel("解析開始からの時間 [s]")
    axes.set_ylabel("区間パワー [dB]" if diagnostics else "残響エネルギー [dB]")
    style_decay_axes(axes)
    axes.margins(x=0.025, y=0.08)
    axes.relim()
    axes.autoscale_view()
    if diagnostics and axes.get_xlim()[0] > 0:
        axes.set_xlim(left=0)
    handles, labels = axes.get_legend_handles_labels()
    entries = dict(zip(labels, handles, strict=True))
    if entries:
        # 狭い画面でも回帰や判定箇所を隠さないよう、両方の図で凡例を上に分ける。
        axes.legend(
            entries.values(),
            entries.keys(),
            prop=area.plot_font(),
            loc="lower center",
            bbox_to_anchor=(0.5, 1.01),
            ncols=3 if len(entries) == 3 else 2,
            frameon=False,
            borderpad=0,
            borderaxespad=0.2,
            labelspacing=0.2,
            columnspacing=0.8,
            handlelength=1.6,
            handletextpad=0.4,
        )
    area.style_axes(axes)


class DecayPlot:
    """回帰線や交点は固定したまま、拡大範囲の曲線を元の計算結果から再描画する。"""

    def __init__(self, area: PlotArea):
        self._area = area
        self._traces: list[_Trace] = []
        area.zoom.changed.connect(self._refresh)

    def clear(self) -> None:
        self._traces.clear()
        self._area.zoom.clear()
        self._area.update_reset()
        self._area.figure.clear()
        self._area.canvas.draw_idle()

    def draw(
        self,
        series: list[tuple[int, ReverberationResult]],
        focus: int,
        band_hz: int,
        width_db: int,
        *,
        diagnostics: bool,
        keep: bool,
    ) -> None:
        if not series:
            self.clear()
            return

        area = self._area
        self._traces.clear()
        area.figure.clear()
        axes = area.figure.subplots()
        for index, result in series:
            band = next((b for b in result.bands if b.band_hz == band_hz), None)
            if band is None:
                continue
            if diagnostics:
                if index != focus or band.estimate is None:
                    continue
                trace = _noise(axes, band.estimate, result, index)
            elif band.curve.levels_db.size:
                trace = _decay(
                    axes, band, result.rate_hz, index, index == focus, len(series), width_db
                )
            else:
                continue
            if trace is not None:
                trace.show()
                self._traces.append(trace)

        if self._traces:
            _format_graph(area, axes, diagnostics)
            # PlotZoomの共通のマウス操作だけを使う。診断図とEDCは軸を共有しない。
            area.zoom.bind(axes, "noise" if diagnostics else "decay", [], keep=keep)
            if area.zoom.active:
                self._refresh()
        else:
            area.zoom.clear()
            axes.set_axis_off()
            axes.text(
                0.5,
                0.5,
                "区間ごとの音の強さを表示できません。"
                if diagnostics
                else "表示できる減衰曲線がありません。",
                transform=axes.transAxes,
                horizontalalignment="center",
                verticalalignment="center",
                color=_CROSSING,
                fontproperties=area.plot_font(),
            )
        area.update_reset()
        area.canvas.draw_idle()

    def _refresh(self) -> None:
        for trace in self._traces:
            trace.show(trace.line.axes.get_xlim() if self._area.zoom.active else None)
