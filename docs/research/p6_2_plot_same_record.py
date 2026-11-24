"""D052の比較JSONから、同じ録音に対するIRの振幅差を帯域別に描く。"""

import argparse
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory

import matplotlib as mpl
import numpy as np
from matplotlib.figure import Figure
from matplotlib.ticker import FixedLocator, FuncFormatter, NullFormatter

COMPARISONS = (
    ("matlab_minus_full", "MATLAB と PyRIR全長", "#176996", "o"),
    ("matlab_minus_crop", "MATLAB と PyRIRの0〜4秒", "#bc5330", "s"),
    ("crop_minus_full", "PyRIRの0〜4秒 と PyRIR全長", "#277c68", "D"),
)
STATISTICS = (("absolute_median_db", "中央値"), ("absolute_p95_db", "95パーセンタイル"))
BANDS = ((25, 100), (100, 1000), (1000, 10000), (10000, 18000))


def plot_values(report):
    """録音順・周波数帯・比較種別・統計の順に整理する。周波数ビンの再集計は行わない。"""
    rows = report["rows"]
    if len(rows) != 3 or len({row["row"] for row in rows}) != 3:
        raise ValueError("異なる3録音を含む比較JSONが必要です")
    values = np.empty((len(rows), 1 + len(BANDS), len(COMPARISONS), len(STATISTICS)))
    for index, row in enumerate(rows):
        bands = row["exploratory_bands"]
        if [(b["lower_hz"], b["upper_hz"]) for b in bands] != list(BANDS):
            raise ValueError("部分帯域がD052の集計と異なります")
        for band, pairs in enumerate([row["pairs"], *(b["pairs"] for b in bands)]):
            by_group = {pair["group"]: pair for pair in pairs}
            for group, (name, *_) in enumerate(COMPARISONS):
                values[index, band, group] = [by_group[name][key] for key, _ in STATISTICS]
    if not np.all(np.isfinite(values) & (values > 0)):
        raise ValueError("対数目盛に描けない値があります")
    return values


def comparison_figure(report):
    values = plot_values(report)
    figure = Figure(figsize=(10.9, 6.45))
    axes = figure.subplots(1, 2, sharey=True, sharex=True)
    figure.subplots_adjust(left=0.135, right=0.969, top=0.735, bottom=0.195, wspace=0.13)
    figure.text(0.055, 0.943, "同じ録音で比較したインパルス応答の振幅差", size=20, weight="bold")
    figure.text(
        0.055,
        0.881,
        "各回の励振と録音を共通にして再解析。PyRIRの全長IRと、ラグ0から4秒分を切り出したIRを比較。",
        size=10.8,
        color="#445760",
    )
    # 同じ録音の二つのIRから周波数別に得た絶対差 (dB)。対数軸により大小の差を同じ図で読む。
    left = values.min() / 1.45
    right = values.max() * 1.38
    powers = range(int(np.floor(np.log10(left))), int(np.ceil(np.log10(right))) + 1)
    ticks = [m * 10.0**k for k in powers for m in (1, 3) if left <= m * 10.0**k <= right]
    centers = np.arange(1 + len(BANDS))
    labels = ["全帯域\n25–18,000", *(f"{lo:,}–{hi:,}" for lo, hi in BANDS)]
    handles = []
    for stat, (axis, (_, name)) in enumerate(zip(axes, STATISTICS, strict=True)):
        axis.set_title(f"振幅差の絶対値の{name}", loc="left", pad=7, fontsize=13, weight="bold")
        axis.set_xscale("log")
        axis.set_xlim(left, right)
        axis.set_ylim(len(centers) - 0.54, -0.56)
        axis.axhspan(-0.53, 0.47, color="#edf3f6", zorder=-3)
        for edge in centers[:-1] + 0.5:
            axis.axhline(edge, color="#d5dfe4", lw=0.6)
        axis.grid(axis="x", color="#d3dce2", linewidth=0.65)
        axis.set_axisbelow(True)
        axis.spines[["top", "right", "left"]].set_visible(False)
        axis.spines["bottom"].set_color("#7c8d98")
        axis.tick_params(axis="y", length=0, pad=7)
        axis.xaxis.set_major_locator(FixedLocator(ticks))
        axis.xaxis.set_major_formatter(FuncFormatter(lambda x, _: f"{x:g}"))
        axis.xaxis.set_minor_formatter(NullFormatter())
        axis.set_xlabel("絶対差（dB、対数目盛）", labelpad=6)
        axis.set_yticks(centers, labels)
        # 1•2•3回目を上からこの順で描く。同じ数値の点も見えるよう、縦方向だけ少し離す。
        for group, (_, legend, color, marker) in enumerate(COMPARISONS):
            for capture in range(values.shape[0]):
                y = centers + (group - 1) * 0.25 + (capture - 1) * 0.062
                dots = axis.scatter(
                    values[capture, :, group, stat],
                    y,
                    color=color,
                    marker=marker,
                    linewidth=0,
                    alpha=0.87,
                    s=20,
                    label=legend,
                    zorder=2,
                )
                if stat == 0 and capture == 0:
                    handles.append(dots)
    axes[0].set_ylabel("周波数帯（Hz）", labelpad=8)
    figure.legend(
        handles=handles,
        loc="upper left",
        bbox_to_anchor=(0.047, 0.857),
        ncol=3,
        frameon=False,
        fontsize=10.3,
        handletextpad=0.35,
        columnspacing=1.8,
    )
    figure.text(
        0.055,
        0.074,
        "各色の3点は上から録音1・2・3回目。全帯域は25 Hz〜18 kHzの等間隔周波数ビンで集計。",
        size=9.7,
        color="#40535d",
    )
    figure.text(
        0.055,
        0.035,
        "下の4行は帯域別の補助集計。時間切り出しはラグ0を含む4秒間で、主ピークによる位置合わせは行っていない。",
        size=9.7,
        color="#40535d",
    )
    return figure


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path, help="D052の同一録音比較JSON")
    parser.add_argument("--output", type=Path, required=True, help="新しく作るPNG")
    args = parser.parse_args()
    report = json.loads(args.report.read_bytes())
    style = {
        "font.family": ["Noto Sans CJK JP", "DejaVu Sans"],
        "font.size": 11,
        "text.color": "#263741",
        "axes.labelcolor": "#283e4a",
        "xtick.color": "#42545e",
        "ytick.color": "#42545e",
    }
    with mpl.rc_context(style), TemporaryDirectory(dir=args.output.parent) as directory:
        figure = comparison_figure(report)
        staged = Path(directory) / "figure.png"
        figure.savefig(staged, format="png", dpi=175, facecolor="white")
        if os.name == "nt":
            staged.rename(args.output)
        else:
            os.link(staged, args.output)


if __name__ == "__main__":
    main()
