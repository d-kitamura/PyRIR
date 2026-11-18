"""別プロセスの5原録音を、同群01と旧校正03のtrial-001に対して比較する。

再現例（リポジトリ直下）::

    .venv/bin/python docs/research/p5_4_compare_process_raw.py \
        /workspace/analysis/p5-4-school-loopback-process-01-05 \
        /workspace/analysis/p5-4-school-calibration-03-review/school-calibration-03/trial-001 \
        docs/research/p5-4-school-loopback-process-raw-comparison

既存の整数標本比較を再使用する研究用スクリプト。原録音・校正には補正を適用せず、
正規化、平均除去、ゲイン最適化、再標本化もしない。±3標本の探索結果と全候補を保持し、
探索端点が最良なら自動で範囲を拡大せず、解析範囲の再検討を要求する。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import platform
from pathlib import Path

import matplotlib
import numpy as np
from p4_4_compare_raw import compare_window, read_recording

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def input_hashes(group: Path, old_reference: Path) -> dict:
    return {
        f"{label}/{path.relative_to(folder)}": digest(path)
        for label, folder in [("new_group", group), ("old_reference", old_reference)]
        for path in sorted(folder.rglob("*"))
        if path.is_file()
    }


def plot_raw_slices(output: Path, recordings: dict, rate_hz: float) -> None:
    """全系列を元の配列位置・振幅で描画。比較用の時間移動も行わない。"""
    start = round(9.0 * rate_hz)
    stop = start + 40
    t_ms = np.arange(stop - start) / rate_hz * 1000
    fig, axes = plt.subplots(1, 2, figsize=(12, 4), sharey=True, layout="constrained")
    for number in range(1, 6):
        name = f"process-{number:02d}"
        axes[0].plot(t_ms, recordings[name][start:stop], ".-", ms=4, label=name)
    axes[0].set_title("New process 01-05: original sample positions")
    axes[1].plot(
        t_ms,
        recordings["calibration-03-trial-001"][start:stop],
        "o-",
        ms=4,
        label="Old calibration 03 trial 001",
    )
    axes[1].plot(t_ms, recordings["process-01"][start:stop], "s--", ms=3, label="New process 01")
    axes[1].set_title("Old reference / new 01: original sample positions")
    axes[0].set_ylabel("Recorded amplitude (FS)")
    for ax in axes:
        ax.set_xlabel("Time from original array 9.000 s (ms)")
        ax.grid(alpha=0.25)
        ax.legend(fontsize=8)
    fig.suptitle("Diagnostic raw slices only: no waveform or calibration correction", fontsize=12)
    fig.savefig(output, dpi=170)
    plt.close(fig)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("group", type=Path)
    parser.add_argument("old_reference", type=Path)
    parser.add_argument("output_prefix", type=Path)
    args = parser.parse_args()
    output_json = args.output_prefix.with_suffix(".json")
    output_png = args.output_prefix.with_suffix(".png")
    for output in (output_json, output_png):
        if any(
            output.resolve().is_relative_to(folder.resolve())
            for folder in (args.group, args.old_reference)
        ):
            raise ValueError("outputs must stay outside the original source directories")
        if output.exists():
            raise ValueError(f"output already exists: {output}")
    before = input_hashes(args.group, args.old_reference)
    recordings, levels = {}, {}
    paths = {
        f"process-{number:02d}": args.group / f"school-loopback-process-{number:02d}"
        for number in range(1, 6)
    }
    paths["calibration-03-trial-001"] = args.old_reference
    for name, folder in paths.items():
        samples, record = read_recording(folder)
        if record["sample_rate_hz"] != 48000 or samples.shape != (720000,):
            raise ValueError("this comparison expects 48 kHz / 15 s recordings")
        if not np.any(samples):
            raise ValueError("a zero recording is not a usable comparison reference")
        recordings[name] = samples
        tail = samples[12 * 48000 :]
        levels[name] = {
            "leading_exact_zero_samples": int(np.flatnonzero(samples)[0]),
            "peak_dbfs": float(20 * np.log10(np.max(np.abs(samples)))),
            "tail_12_to_15_s_rms_dbfs": float(20 * np.log10(np.sqrt(np.mean(tail**2)))),
        }
    comparisons = {}
    for reference_name in ("process-01", "calibration-03-trial-001"):
        windows = []
        for number in range(20):
            start = round((1.1 + 0.5 * number) * 48000)
            stop = start + 24000
            rows = []
            for index in range(1, 6):
                target_name = f"process-{index:02d}"
                if target_name == reference_name:
                    continue
                result = compare_window(
                    recordings[reference_name], recordings[target_name], start, stop
                )
                if abs(result["best_lag_samples"]) == 3:
                    raise ValueError("minimum at search boundary: review the comparison range")
                rows.append({"target": target_name, **result})
            windows.append({"start_s": start / 48000, "stop_s": stop / 48000, "targets": rows})
        comparisons[reference_name] = windows
    output_json.parent.mkdir(parents=True, exist_ok=True)
    plot_raw_slices(output_png, recordings, 48000)
    if before != input_hashes(args.group, args.old_reference):
        raise ValueError("source files changed during review")
    script = Path(__file__)
    summary = {
        "method": "raw-window-relative-rms-integer-offset-v1",
        "script_sha256": digest(script),
        "reused_helper_sha256": digest(script.with_name("p4_4_compare_raw.py")),
        "sample_rate_hz": 48000,
        "lag_definition": "compare other[n+k] with reference[n]; k<0 means other is earlier",
        "search_samples": [-3, 3],
        "search_expanded": False,
        "source_hashes": before,
        "original_files_unchanged": True,
        "levels": levels,
        "comparisons": comparisons,
        "limits": [
            "Relative RMS is an error metric; no waveform amplitude normalization is applied",
            "Best integer offset in half-second windows does not exclude finer drift or transients",
            "Last comparison window includes a short part after excitation ends",
            "No IR estimation, calibration correction, trial rejection, or cause attribution",
            "Figure preserves original array positions and amplitudes",
        ],
        "analysis_versions": {
            "python": platform.python_version(),
            "numpy": np.__version__,
            "matplotlib": matplotlib.__version__,
        },
    }
    output_json.write_text(
        json.dumps(summary, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8"
    )
    print("Original files unchanged; 20 windows compared against each reference.")
    for reference, windows in comparisons.items():
        for target in [row["target"] for row in windows[0]["targets"]]:
            rows = [next(row for row in w["targets"] if row["target"] == target) for w in windows]
            print(
                reference,
                target,
                "lags",
                sorted({row["best_lag_samples"] for row in rows}),
                "relative RMS range",
                min(row["best_relative_rms_error"] for row in rows),
                max(row["best_relative_rms_error"] for row in rows),
            )


if __name__ == "__main__":
    main()
