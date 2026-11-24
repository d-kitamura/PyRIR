"""励振2水準またはマイク再配置前後の比較JSONから、全15組の振幅差と分位点を描く。

実行例: python docs/research/p6_1_plot_level_repeats.py comparison.json comparison.png
"""

import argparse
import json
import os
from operator import itemgetter
from pathlib import Path
from tempfile import TemporaryDirectory
from textwrap import fill

import matplotlib
import numpy as np
from matplotlib.figure import Figure
from matplotlib.patches import Patch


def comparison_figure(report: dict) -> Figure:
    """各行を同じペアとし、符号付きの差と絶対値の分布を対応付ける。"""
    if report["status"] != "compared":
        raise ValueError("See the report's reasons for the incomplete comparison")
    grid = report["grid"]
    spacing = grid["sample_rate_hz"] / grid["fft_length"]
    bins = np.asarray(grid["display_bins"], dtype=int)
    if bins.size == 0 or np.any(bins <= 0) or np.any(np.diff(bins) <= 0):
        raise ValueError("Expected increasing positive display bins")
    frequency = bins * spacing
    # 表示点は間引いたDFTビン。対数軸上の隣接点の中間までを1セルとし、補間しない。
    edges = np.r_[
        (bins[0] - 0.5) * spacing,
        np.sqrt(frequency[:-1] * frequency[1:]),
        (bins[-1] + 0.5) * spacing,
    ]

    # D049の旧JSONにはmodeがない。比較の種類は測定数や出力レベルから推測しない。
    mode = report.get("mode", "level")
    if mode == "placement":
        (level,) = report["levels"]
        names = (
            ("within_before", "Before repositioning", 3),
            ("within_after", "After repositioning", 3),
            ("between", "Across placements", 9),
        )
        caption = (
            f"{level:g} dBFS   |   Later minus earlier within each placement"
            "   |   After minus before across placements"
        )
    elif mode == "level":
        low, high = report["levels"]
        names = (
            ("within_low", f"Within {low:g} dBFS", 3),
            ("within_high", f"Within {high:g} dBFS", 3),
            ("between", "Between levels", 9),
        )
        caption = "Later minus earlier within each level   |   Higher minus lower between levels"
    else:
        raise ValueError(f"Unknown comparison mode: {mode}")
    pairs = []
    labels = []
    for key, group, count in names:
        # 条件間では、差の左辺が同じ回をまとめて右辺の3回と順に比較する。
        subset = sorted(
            (pair for pair in report["pairs"] if pair["group"] == key),
            key=itemgetter("minuend_run", "subtrahend_run"),
        )
        if len(subset) != count:
            raise ValueError(f"Expected {count} pairs in {key}")
        for index, pair in enumerate(subset):
            label = f"{pair['minuend_run']} − {pair['subtrahend_run']}"
            labels.append(f"{group}     {label}" if index == 0 else label)
        pairs.extend(subset)

    # JSONのnullは灰色の欠測として表示する。0 dBのセルと区別する。
    signed = np.asarray([pair["display_signed_db"] for pair in pairs], dtype=float)
    if signed.shape != (len(pairs), len(bins)) or np.any(np.isinf(signed)):
        raise ValueError("Unexpected shape or infinite display values")
    finite = np.isfinite(signed)
    maximum = np.max(np.abs(signed[finite])) if finite.any() else 0
    scale = maximum if maximum > 0 else 1
    colors = matplotlib.colormaps["RdBu_r"].with_extremes(bad="#92979e")
    figure = Figure(figsize=(10.8, 6.5), layout="constrained")
    heat, summary = figure.subplots(1, 2, sharey=True, width_ratios=[2.4, 1])
    y = np.arange(len(pairs))
    cells = heat.pcolormesh(
        edges,
        np.arange(len(pairs) + 1) - 0.5,
        np.ma.masked_invalid(signed),
        cmap=colors,
        vmin=-scale,
        vmax=scale,
        shading="flat",
    )
    heat.set_xscale("log")
    heat.set_xlabel("Sampled frequency [Hz]")
    heat.set_yticks(y, labels)
    heat.set_ylim(len(pairs) - 0.5, -0.5)
    heat.set_title("Signed IR magnitude difference", loc="left")
    heat.tick_params(axis="y", length=0, pad=6)
    bar = figure.colorbar(cells, ax=heat, location="bottom", pad=0.04, shrink=0.77, aspect=35)
    bar.set_label("Difference [dB]")
    if not finite.all():
        heat.legend(
            handles=[Patch(facecolor="#92979e", label="Undefined at displayed bin")],
            loc="upper center",
            bbox_to_anchor=(0.5, -0.18),
            frameon=False,
        )

    # 分位点は表示用に間引く前の等間隔ビンで集計済み。右図では差の絶対値を使う。
    for field, shift, marker, color, label in (
        ("absolute_median_db", -0.13, "o", "#26768a", "Median"),
        ("absolute_p95_db", 0.13, "D", "#b15b26", "95th percentile"),
    ):
        values = np.asarray([pair[field] for pair in pairs], dtype=float)
        if not np.all(np.isfinite(values) & (values >= 0)):
            raise ValueError(f"Expected finite, nonnegative {field}")
        summary.scatter(values, y + shift, marker=marker, color=color, s=24, label=label)
    # 0 dBの点も記号全体が見えるよう、左端に表示幅だけ余白を設ける。
    upper = max(summary.get_xlim()[1], 0.01)
    summary.set_xlim(-0.035 * upper, upper)
    summary.set_xlabel("Absolute difference [dB]")
    summary.set_title("All valid passband bins", loc="left")
    summary.grid(axis="x", alpha=0.2)
    summary.legend(loc="upper center", bbox_to_anchor=(0.5, -0.13), frameon=False, fontsize=9)
    summary.tick_params(axis="y", left=False)
    for axis in (heat, summary):
        axis.spines[["top", "right"]].set_visible(False)
        for boundary in (2.5, 5.5):
            axis.axhline(boundary, color="#404449", linewidth=0.9)
    figure.suptitle(fill(str(report["block"]), width=83) + "\n" + caption, fontsize=12)
    return figure


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path, help="励振2水準またはマイク再配置前後の比較JSON")
    parser.add_argument("output", type=Path, help="新しく作成するPNG")
    args = parser.parse_args()
    figure = comparison_figure(json.loads(args.report.read_bytes()))
    with TemporaryDirectory(dir=args.output.parent) as directory:
        staged = Path(directory) / "comparison.png"
        figure.savefig(staged, dpi=180, format="png")
        if os.name == "nt":
            staged.rename(args.output)
        else:
            os.link(staged, args.output)


if __name__ == "__main__":
    main()
