"""P6.1の非線形モデルで、励振レベルによるIRの変化と高調波ピークの位置を図にする。

実行例: python docs/research/p6_1_plot_nonlinearity.py result.json figure.png
"""

import argparse
import json
import math
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from matplotlib.figure import Figure
from matplotlib.ticker import MultipleLocator


def comparison_figure(report: dict) -> Figure:
    """同じ励振レベルの線形IRを基準に、各次数の寄与を個別に描く。"""
    rows = sorted(report["levels"], key=lambda row: row["level_dbfs"])
    levels = [row["level_dbfs"] for row in rows]
    if levels != [-42, -36, -30]:
        raise ValueError("Expected the three excitation levels of the nonlinearity experiment")
    if not report["passed"] or not all(row["passed"] for row in rows):
        raise ValueError("Inspect the numerical report before drawing the comparison")
    sample_rate = report["reference_measurement_config"]["sample_rate_hz"]
    linear_lag = report["delay_samples"]
    figure = Figure(figsize=(10, 4.2), layout="constrained")
    amplitude, timing = figure.subplots(1, 2)
    # 縦軸は全長IRのL2ノルム比を20 log10で表す。ピーク値やTHDとは区別する。
    terms = (
        ("quadratic", "Quadratic term", "2nd harmonic", "#386b8c", "o"),
        ("cubic", "Cubic term", "3rd harmonic", "#b1512b", "D"),
    )
    for row_index, (key, label, harmonic, color, marker) in enumerate(terms):
        ratios = [row["models"][key]["ir_relative_l2_deviation"] for row in rows]
        if not all(math.isfinite(value) and value > 0 for value in ratios):
            raise ValueError(f"Invalid full-IR norm ratio for {key}")
        amplitude.plot(
            levels,
            [20 * math.log10(value) for value in ratios],
            marker=marker,
            color=color,
            label=label,
        )

        # 最も強い励振で、線形IRを引いた波形の探索窓内の絶対値最大位置を示す。
        # 時刻は既知の線形経路を原点とする。行の縦位置は振幅を表さない。
        peak = rows[-1]["harmonic_windows"][key]
        observed = peak["peak_lag_samples"]
        predicted = peak["predicted_lag_samples"]
        relative_seconds = (observed - linear_lag) / sample_rate
        offset_samples = observed - predicted
        timing.hlines(row_index, relative_seconds, 0, color=color, linewidth=1.6)
        timing.plot(relative_seconds, row_index, marker, color=color, ms=7)
        timing.annotate(
            f"{harmonic}   {abs(relative_seconds):.3f} s early",
            (relative_seconds, row_index),
            xytext=(0, 10),
            textcoords="offset points",
            color=color,
            fontsize=10,
            fontweight="semibold",
        )
        timing.annotate(
            f"Peak minus prediction  {offset_samples:+.2f} samples",
            (relative_seconds, row_index),
            xytext=(0, -17),
            textcoords="offset points",
            color="#424242",
            fontsize=9,
        )
    amplitude.set_title("Deviation from the linear IR", fontsize=12)
    amplitude.set_xlabel("Excitation level [dBFS]")
    amplitude.set_ylabel("Full-IR relative L2 norm [dB]")
    amplitude.set_xticks(levels)
    amplitude.margins(x=0.12, y=0.15)
    amplitude.grid(alpha=0.23)
    amplitude.legend(frameon=False)
    timing.axvline(0, color="#525252", linestyle=":", linewidth=1)
    timing.set_title(f"Peaks of the isolated terms at {levels[-1]:g} dBFS", fontsize=12)
    timing.set_xlabel("Time relative to the linear path [s]")
    timing.xaxis.set_major_locator(MultipleLocator(0.5))
    timing.set_ylim(1.5, -0.55)
    timing.set_yticks([])
    timing.spines["left"].set_visible(False)
    timing.grid(axis="x", alpha=0.23)
    for axis in (amplitude, timing):
        axis.set_axisbelow(True)
        axis.spines[["right", "top"]].set_visible(False)
    figure.suptitle("Nonlinearity in a noiseless sweep measurement", fontsize=15, fontweight="bold")
    return figure


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path, help="非線形実験の結果JSON")
    parser.add_argument("output", type=Path, help="新しく保存するPNG")
    args = parser.parse_args()
    figure = comparison_figure(json.loads(args.report.read_bytes()))
    # 図全体を書き終えてから公開し、既に同名の出力がある場合は保持する。
    with TemporaryDirectory(dir=args.output.parent) as folder:
        staged = Path(folder) / "figure.png"
        figure.savefig(staged, format="png", dpi=180)
        if os.name == "nt":
            staged.rename(args.output)
        else:
            os.link(staged, args.output)


if __name__ == "__main__":
    main()
