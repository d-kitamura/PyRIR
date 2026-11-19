"""P6.1の有限収録実験で、録音の欠落量と全長IRの誤差を図にする。

実行例: python docs/research/p6_1_plot_finite_record.py result.json figure.png
"""

import argparse
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
from matplotlib.figure import Figure


def comparison_figure(report: dict) -> Figure:
    """モデルと収録条件を分け、どちらのL2ノルム比も線形の百分率で描く。"""
    models = (
        ("late_reflection", "Single reflection", "last tap at 0.75 s"),
        ("decaying_echoes", "Decaying echo train", "last tap at 1.50 s"),
    )
    durations = [0.0, 0.25, 0.75, 1.5, 4.0]
    positions = np.arange(len(durations))
    figure = Figure(figsize=(9.4, 4.4), layout="constrained")
    axes = figure.subplots(1, 2, sharey=True)
    for axis, (model, title, last_tap) in zip(axes, models, strict=True):
        cases = sorted(
            (row for row in report["cases"] if row["model"] == model),
            key=lambda row: row["post_silence_s"],
        )
        if [row["post_silence_s"] for row in cases] != durations:
            raise ValueError(f"{model}: expected one case for each post-sweep duration")
        if not all(row["passed"] for row in cases):
            raise ValueError(f"{model}: check failed; inspect the numerical report")
        # 離散的な実験条件を等間隔に並べる。点を結ぶ補間や誤差の床は導入しない。
        for field, label, color, shift, marker in (
            ("missing_y_relative_l2", "Omitted / full recording", "#386b8c", -0.18, "o"),
            ("ir_relative_l2_error", "IR error / complete IR", "#b1512b", 0.18, "D"),
        ):
            percent = np.array([row[field] for row in cases]) * 100
            if not np.all(np.isfinite(percent) & (percent >= 0)):
                raise ValueError(f"{model}: invalid L2 ratio in {field}")
            axis.bar(positions + shift, percent, width=0.32, color=color, alpha=0.78)
            # 完全収録では棒の高さがゼロ（または丸め誤差）なので端点も示す。
            axis.plot(
                positions + shift, percent, marker, ms=4, color=color, label=label, clip_on=False
            )
        axis.set_title(f"{title} ({last_tap})", fontsize=12)
        axis.set_xticks(positions, [f"{value:g}" for value in durations])
        axis.set_xlabel("Recording time after the sweep [s]")
        axis.grid(axis="y", alpha=0.22)
        axis.set_axisbelow(True)
        axis.spines[["right", "top"]].set_visible(False)
    axes[0].set_ylabel("Relative L2 norm [%]")
    axes[1].legend(loc="upper right", frameon=False)
    figure.suptitle("Recording-length error in a noiseless sweep", fontsize=15, fontweight="bold")
    figure.supxlabel(
        "At and beyond the last tap, the omitted recording is zero and only IR roundoff remains.",
        fontsize=9,
        color="#424242",
    )
    return figure


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path, help="有限収録実験の結果JSON")
    parser.add_argument("output", type=Path, help="新しく保存するPNG")
    args = parser.parse_args()
    figure = comparison_figure(json.loads(args.report.read_bytes()))
    # 図を最後まで描いてから公開し、同名の既存ファイルを保持する。
    with TemporaryDirectory(dir=args.output.parent) as folder:
        staged = Path(folder) / "figure.png"
        figure.savefig(staged, format="png", dpi=180)
        if os.name == "nt":
            staged.rename(args.output)
        else:
            os.link(staged, args.output)


if __name__ == "__main__":
    main()
