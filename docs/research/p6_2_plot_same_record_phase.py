"""D053の同一録音比較の集計JSONから、帯域別の位相差と各回の最大点を描く。"""

import argparse
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory

import matplotlib as mpl
import numpy as np
from matplotlib.figure import Figure
from matplotlib.lines import Line2D
from matplotlib.ticker import LogFormatterMathtext, LogLocator, NullLocator

COLORS = ("#226b93", "#b44f25", "#287863")


def phase_figure(report):
    rows = report["rows"]
    passband = report["passband_hz"]
    bands = [(b["lower_hz"], b["upper_hz"]) for b in rows[0]["exploratory_bands"]]
    band_labels = [
        f"全帯域\n{passband[0]:,}–{passband[1]:,}",
        *(f"{low:,}–{high:,}" for low, high in bands),
    ]

    fig = Figure(figsize=(10.1, 7.25))
    fig.text(0.060, 0.942, "同じ録音から求めた MATLAB と PyRIR の位相差", size=19, weight="bold")
    fig.text(0.060, 0.897, "48 kHz・3録音。両方のIRを元の時間軸の0〜4秒で比較。", size=11.5)

    axis = fig.add_axes([0.165, 0.430, 0.788, 0.325])
    fig.text(0.060, 0.835, "周波数帯ごとの絶対位相差", size=13.4, weight="bold")
    handles = [
        Line2D([], [], c=color, lw=2.5, label=f"録音{i}") for i, color in enumerate(COLORS, start=1)
    ]
    handles += [
        Line2D([], [], c="#283f4b", ls="", marker="o", mfc="white", label="中央値"),
        Line2D([], [], c="#283f4b", ls="", marker="D", label="95パーセンタイル"),
    ]
    fig.legend(
        handles=handles,
        loc="center left",
        bbox_to_anchor=(0.055, 0.795),
        frameon=False,
        ncol=len(handles),
        columnspacing=1.5,
        handlelength=1.3,
        handletextpad=0.4,
    )

    centers = np.arange(len(band_labels))
    axis.axhspan(-0.50, 0.50, color="#edf3f6", zorder=0)
    for edge in centers[:-1] + 0.5:
        axis.axhline(edge, lw=0.65, c="#d5dfe4", zorder=1)
    for capture, (row, color) in enumerate(zip(rows, COLORS, strict=True)):
        partial = row["exploratory_bands"]
        if [(b["lower_hz"], b["upper_hz"]) for b in partial] != bands:
            raise ValueError("各録音の集計帯域が一致しません")
        stats = [row["phase"], *partial]
        median = np.array([b["absolute_median_deg"] for b in stats])
        p95 = np.array([b["absolute_p95_deg"] for b in stats])
        if not np.all((0 < median) & (median <= p95) & (p95 <= 180)):
            raise ValueError("図の対数目盛に表示できない位相統計があります")
        # 各線は同じ録音の分位点を結ぶ。縦位置だけずらし、録音間の差も見えるようにする。
        y = centers + (capture - 1) * 0.21
        axis.hlines(y, median, p95, colors=color, lw=1.5)
        axis.scatter(median, y, s=22, edgecolors=color, facecolors="white", lw=1.3, zorder=3)
        axis.scatter(p95, y, s=24, marker="D", c=color, lw=0, zorder=3)
    axis.set_xscale("log")
    axis.xaxis.set_major_locator(LogLocator(base=10, numticks=15))
    axis.xaxis.set_major_formatter(LogFormatterMathtext())
    axis.xaxis.set_minor_locator(NullLocator())
    axis.margins(x=0.045)
    axis.set_ylim(len(centers) - 0.5, -0.5)
    axis.set_yticks(centers, labels=band_labels)
    axis.set_xlabel("絶対位相差（度、対数目盛）", labelpad=2)
    axis.set_ylabel("周波数帯（Hz）", labelpad=8)
    axis.grid(axis="x", color="#c2cfd5", lw=0.7)
    axis.set_axisbelow(True)
    axis.spines[["top", "left", "right"]].set_visible(False)
    axis.tick_params(axis="y", length=0, pad=5)

    # 最大の差が生じたビンにおける両方式の振幅も併記し、低振幅での位相を解釈できるようにする。
    fig.text(0.060, 0.292, "各録音で絶対位相差が最大だった周波数", size=13.4, weight="bold")
    table_axis = fig.add_axes([0.060, 0.115, 0.89, 0.155])
    table_axis.axis("off")
    entries = []
    for capture, row in enumerate(rows, start=1):
        worst = row["phase"]["worst"]
        entries.append(
            [
                f"録音{capture}",
                f"{worst['frequency_hz']:.2f}",
                f"{worst['signed_deg']:+.2f}",
                f"{worst['matlab_db']:.2f}",
                f"{worst['pyrir_db']:.2f}",
            ]
        )
    table = table_axis.table(
        cellText=entries,
        colLabels=[
            "",
            "周波数（Hz）",
            "MATLAB − PyRIR（度）",
            "MATLAB 振幅（dB）",
            "PyRIR 振幅（dB）",
        ],
        cellLoc="center",
        colLoc="center",
        bbox=[0, 0, 1, 1],
        colWidths=[0.12, 0.15, 0.28, 0.225, 0.225],
    )
    table.auto_set_font_size(False)
    table.set_fontsize(10.5)
    for (r, c), cell in table.get_celld().items():
        cell.set_linewidth(0)
        cell.set_facecolor("#eaf0f3" if r == 0 else "white")
        if r > 0 and c == 0:
            cell.get_text().set_color(COLORS[r - 1])
            cell.get_text().set_weight("bold")
    count = report["grid"]["total_bins"]
    fig.text(
        0.060,
        0.060,
        f"全帯域は等間隔の{count:,}周波数ビン。位相差は360度の周期を考慮した最短の角度。",
        size=10,
    )
    return fig


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path, help="D053の同一録音比較JSON")
    parser.add_argument("--output", type=Path, required=True, help="新しく作るPNG")
    args = parser.parse_args()
    report = json.loads(args.report.read_bytes())
    style = {
        "font.family": ["Noto Sans CJK JP", "DejaVu Sans"],
        "font.size": 10.8,
        "text.color": "#253b46",
        "axes.labelcolor": "#314650",
        "xtick.color": "#415560",
        "ytick.color": "#415560",
    }
    with mpl.rc_context(style), TemporaryDirectory(dir=args.output.parent) as directory:
        staged = Path(directory) / "phase.png"
        phase_figure(report).savefig(staged, format="png", dpi=180, facecolor="white")
        if os.name == "nt":
            staged.rename(args.output)
        else:
            os.link(staged, args.output)


if __name__ == "__main__":
    main()
