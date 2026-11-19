"""音響IR01の後無音区間の時間推移と、警告に用いた2区間の周波数分布を確認する。

入力は session.json と raw/ があるディレクトリ。共有ZIPを使う場合は対応する
session.json もそこに置く。出力は図と小さな数値表で、録再やIR再推定は行わない。
"""

import argparse
import json
from pathlib import Path

import matplotlib
import numpy as np
from p5_4_acoustic_comparison import FIXED_WINDOWS, analyze_windows, inspect_run

from pyrir.levels import signal_levels

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    run = inspect_run(args.input, "ORANGE")
    stats, spectra = analyze_windows(run)

    # 固定窓と同じ0.5秒で出力停止後の4秒間を区切る。再生配列の時刻を基準にし、
    # 総遅延のシフト・ピーク整列・平均除去は行わない。最初の区間には伝達の遅れも入る。
    start_s = 11.0
    width_s = 0.5
    post = run.y[round(run.rate_hz * start_s) :]
    if np.any(run.x[round(run.rate_hz * start_s) :]):
        raise ValueError("Expected zero excitation after 11 s")
    frames = post.reshape(-1, round(width_s * run.rate_hz))
    rms_dbfs = [signal_levels(frame)["rms_dbfs"] for frame in frames]
    edges = start_s + width_s * np.arange(len(frames) + 1)
    pre_rms = stats["pre"]["unwindowed_rms_dbfs"]
    tail_rms = stats["tail"]["unwindowed_rms_dbfs"]
    metrics = {
        "raw_bundle_id": run.metadata["bundle_id"],
        "post_edges_s": edges.tolist(),
        "post_rms_dbfs": rms_dbfs,
        "fixed_windows": stats,
    }
    args.output.mkdir(parents=True, exist_ok=True)
    (args.output / "tail-metrics.json").write_text(
        json.dumps(metrics, indent=2, allow_nan=False) + "\n", encoding="utf-8"
    )

    fig, axes = plt.subplots(2, 1, figsize=(8.4, 6.8), layout="constrained")
    pre_color, post_color = "#72518a", "#006c71"
    time_ax, psd_ax = axes
    time_ax.stairs(rms_dbfs, edges, baseline=None, color=post_color, linewidth=2.4)
    time_ax.axhline(pre_rms, color=pre_color, linestyle="--", linewidth=1.4)
    time_ax.text(11.05, pre_rms + 0.2, f"First 0.5 s: {pre_rms:.2f} dBFS", color=pre_color)
    time_ax.axvspan(*FIXED_WINDOWS["tail"], color=post_color, alpha=0.08)
    time_ax.text(
        14.98, tail_rms - 0.3, f"Last 0.5 s: {tail_rms:.2f}", ha="right", va="top", color=post_color
    )
    time_ax.set(
        title="Input level after the sweep ends at 11 s",
        xlabel="Time from start of recording (s)",
        ylabel="0.5 s RMS (dBFS)",
        xlim=(edges[0], edges[-1]),
        ylim=(min(min(rms_dbfs), pre_rms) - 0.8, max(max(rms_dbfs), pre_rms) + 1.0),
    )
    time_ax.set_xticks(edges)
    time_ax.grid(axis="y", alpha=0.18)

    for key, color, label in [
        ("pre", pre_color, "First 0.5 s"),
        ("tail", post_color, "Last 0.5 s"),
    ]:
        frequencies, psd = spectra[key]
        selected = frequencies <= 500
        psd_ax.plot(frequencies[selected], 10 * np.log10(psd[selected]), color=color, label=label)
    psd_ax.axvspan(80, 160, color=post_color, alpha=0.08)
    peak_hz = stats["tail"]["welch_peak_hz"]
    psd_ax.annotate(
        f"{peak_hz:g} Hz",
        (peak_hz, 10 * np.log10(max(spectra["tail"][1]))),
        xytext=(8, -2),
        textcoords="offset points",
        color=post_color,
    )
    psd_ax.set(
        title="Recorded low-frequency spectrum",
        xlabel="Frequency (Hz)",
        ylabel="Welch PSD (dB re 1 FS²/Hz)",
        xlim=(0, 500),
    )
    psd_ax.legend(loc="upper right", frameon=False)
    psd_ax.grid(axis="y", alpha=0.18)
    fig.savefig(args.output / "tail-diagnostics.png", dpi=160)
    plt.close(fig)


if __name__ == "__main__":
    main()
