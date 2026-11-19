"""スイープ途中で変わる利得・遅延を、初期状態と最終状態を固定した応答と比較する。

実行例: python docs/research/p6_1_plot_time_variation.py result.json figure.png
"""

import argparse
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
from matplotlib.axes import Axes
from matplotlib.figure import Figure
from matplotlib.ticker import NullFormatter


def plot_responses(
    axis: Axes,
    frequency: np.ndarray,
    transition_band: np.ndarray,
    cases: dict,
    field: str,
    final: str,
    varying: str,
) -> None:
    """横軸は全長IRの共通DFT格子から抽出した実際のビン周波数。"""
    axis.set_xscale("log")
    axis.axvspan(
        *transition_band, facecolor="#ddd4a5", alpha=0.55, label="Sweep frequency during transition"
    )
    for key, label, color, style in (
        ("baseline", "Fixed initial state", "#3a5260", ":"),
        (final, "Fixed final state", "#aa502d", "--"),
        (varying, "Changing state", "#226b90", "none"),
    ):
        values = np.asarray(cases[key][field], dtype=float)
        if values.shape != frequency.shape or not np.all(np.isfinite(values)):
            raise ValueError(f"Invalid {field} series for {key}")
        # 実際の数値点を丸で示す。固定条件と重なる帯域でも両方を追えるよう塗りつぶさない。
        axis.plot(
            frequency,
            values,
            linestyle=style,
            color=color,
            linewidth=1.7,
            marker="o" if key == varying else "",
            markerfacecolor="none",
            markeredgewidth=0.8,
            markersize=3.4,
            label=label,
        )
    axis.grid(which="major", alpha=0.20)
    axis.set_axisbelow(True)


def comparison_figure(report: dict) -> Figure:
    cases = report["cases"]
    if not report["passed"] or not all(case["passed"] for case in cases.values()):
        raise ValueError("Inspect the numerical report before drawing the figure")
    config = report["measurement_config"]
    frequency = np.asarray(report["frequency_bins"]) * (
        config["sample_rate_hz"] / report["fft_length"]
    )
    if (
        not np.all(np.isfinite(frequency))
        or np.any(frequency <= 0)
        or np.any(np.diff(frequency) <= 0)
    ):
        raise ValueError("Expected distinct, increasing positive frequencies")

    # 遷移時刻は基準経路の遅延を引いたスイープ内時刻。網掛けはこの時刻の公称瞬時周波数。
    start_hz = config["start_frequency_hz"]
    stop_hz = config["stop_frequency_hz"]
    times = np.asarray(report["transition_s"])
    transition_band = start_hz * (stop_hz / start_hz) ** (times / config["sweep_duration_s"])
    figure = Figure(figsize=(10.4, 4.7), layout="constrained")
    magnitude, phase = figure.subplots(1, 2)
    initial_gain, final_gain = report["gains"]
    initial_delay, final_delay = report["delay_samples"]
    magnitude.set_title(f"Gain from {initial_gain:g} to {final_gain:g}")
    phase.set_title(f"Crossfade from {initial_delay} to {final_delay} samples of delay")
    magnitude.set_ylabel("Magnitude relative to initial state [dB]")
    phase.set_ylabel("Phase relative to initial state [°]")
    plot_responses(
        magnitude, frequency, transition_band, cases, "magnitude_db", "fixed_gain", "varying_gain"
    )
    plot_responses(
        phase, frequency, transition_band, cases, "phase_deg", "fixed_delay", "varying_delay"
    )
    for axis in (magnitude, phase):
        axis.set_xlabel("Frequency [Hz]")
        axis.set_xlim(frequency[0], frequency[-1])
        axis.spines[["right", "top"]].set_visible(False)

    # 低周波で1標本の位相差は数度。全帯域と同じ座標の一部を拡大する。
    detail = phase.inset_axes([0.12, 0.15, 0.48, 0.37])
    plot_responses(
        detail, frequency, transition_band, cases, "phase_deg", "fixed_delay", "varying_delay"
    )
    detail.set_xlim(300, 1200)
    detail.set_ylim(-10, 1.5)
    detail.set_xticks([300, 600, 1200], ["300", "600", "1200"])
    detail.xaxis.set_minor_formatter(NullFormatter())
    detail.set_yticks([-8, -4, 0], ["−8°", "−4°", "0°"])
    detail.tick_params(which="both", labelsize=8)
    detail.set_title("Transition detail [Hz]", fontsize=9)

    handles, labels = magnitude.get_legend_handles_labels()
    figure.legend(handles, labels, loc="outside lower center", ncols=4, frameon=False, fontsize=9)
    figure.suptitle(
        f"Path changes during a {config['output_level_dbfs']:g} dBFS ascending sweep",
        fontsize=15,
        fontweight="bold",
    )
    return figure


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path, help="時間変化実験の結果JSON")
    parser.add_argument("output", type=Path, help="新規のPNGファイル")
    args = parser.parse_args()
    figure = comparison_figure(json.loads(args.report.read_bytes()))
    # 途中までの図を公開せず、先に同じファイル名が使われたときはその図を保持する。
    with TemporaryDirectory(dir=args.output.parent) as directory:
        staged = Path(directory) / "figure.png"
        figure.savefig(staged, format="png", dpi=180)
        if os.name == "nt":
            staged.rename(args.output)
        else:
            os.link(staged, args.output)


if __name__ == "__main__":
    main()
