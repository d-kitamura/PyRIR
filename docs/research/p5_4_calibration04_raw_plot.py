"""校正04の原録音を群間比較し、今回の差の向きに合う診断図を作る。

先にp4_4_compare_raw.pyを無変更で実行する。このスクリプトはそのJSONをバイト同一で
コピーし、別の群間比較JSONを保存する。既存スクリプトの図はy2[n-1]固定なので使用せず、
今回の全20窓で共通する比較位置y2[n+1]を明記した図を新たに生成する。

再現例（リポジトリ直下）::

    .venv/bin/python docs/research/p5_4_calibration04_raw_plot.py \
        /workspace/analysis/p5-4-school-calibration-04-review/school-calibration-04 \
        /workspace/analysis/p5-4-school-loopback-same-process-01/school-loopback-same-process-01/trial-001 \
        /workspace/analysis/p5-4-school-calibration-04-comparison/raw-comparison.json \
        docs/research/p5-4-school-calibration-04

比較用sliceの参照位置だけを変える。原録音の時間移動・正規化・ゲイン最適化・DC除去・
再標本化・校正値の補正は行わない。群間比較の探索は±3標本に固定する。
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

import matplotlib
import numpy as np
from p4_4_compare_raw import compare_window, read_recording

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def folder_hashes(folder: Path) -> dict:
    return {
        str(path.relative_to(folder)): digest(path)
        for path in sorted(folder.rglob("*"))
        if path.is_file()
    }


def plot_slices(destination: Path, recordings: list[np.ndarray], lag: int) -> None:
    """左は元の配列位置、右は診断に限った比較位置。縦軸は原振幅のまま。"""
    start, stop = 9 * 48000, 9 * 48000 + 40
    time_ms = np.arange(stop - start) / 48000 * 1000
    fig, axes = plt.subplots(1, 2, figsize=(10, 3.6), sharey=True, layout="constrained")
    for ax in axes:
        ax.plot(time_ms, recordings[0][start:stop], "o-", ms=3, label="Trial 1: y1[n]")
        ax.set_xlabel("Time from original array 9.000 s (ms)")
        ax.grid(alpha=0.25)
    axes[0].plot(time_ms, recordings[1][start:stop], "s--", ms=3, label="Trial 2: y2[n]")
    axes[0].set_title("Original sample positions")
    axes[1].plot(
        time_ms,
        recordings[1][start + lag : stop + lag],
        "s--",
        ms=3,
        label=f"Trial 2: y2[n{lag:+d}]",
    )
    axes[1].set_title(f"Diagnostic comparison only: {lag:+d} sample offset")
    axes[0].set_ylabel("Recorded amplitude (FS)")
    for ax in axes:
        ax.legend(fontsize=8)
    fig.suptitle("48 kHz loopback: original files and calibration remain unchanged", fontsize=11)
    fig.savefig(destination, dpi=170)
    plt.close(fig)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("previous_reference", type=Path)
    parser.add_argument("generic_json", type=Path)
    parser.add_argument("output_prefix", type=Path)
    args = parser.parse_args()
    paths = {
        "raw": Path(str(args.output_prefix) + "-raw-comparison.json"),
        "plot": Path(str(args.output_prefix) + "-raw-comparison.png"),
        "cross": Path(str(args.output_prefix) + "-cross-group.json"),
    }
    for output in paths.values():
        if output.exists():
            raise ValueError(f"output already exists: {output}")
        if any(
            output.resolve().is_relative_to(folder.resolve())
            for folder in (args.source, args.previous_reference)
        ):
            raise ValueError("outputs must stay outside the original source directories")
    before = {
        "calibration04": folder_hashes(args.source),
        "previous_same_process_trial001": folder_hashes(args.previous_reference),
    }
    generic_bytes = args.generic_json.read_bytes()
    generic = json.loads(generic_bytes)
    script = Path(__file__)
    helper_hash = digest(script.with_name("p4_4_compare_raw.py"))
    if (
        generic["source_hashes"] != before["calibration04"]
        or generic["script_sha256"] != helper_hash
        or generic["reference_trial"] != 1
        or generic["sample_rate_hz"] != 48000
        or not generic["original_files_unchanged"]
    ):
        raise ValueError("generic report does not match the unchanged source/helper")
    plot_lags = {
        next(row["best_lag_samples"] for row in window["trials"] if row["trial"] == 2)
        for window in generic["windows"]
    }
    if len(generic["windows"]) != 20 or plot_lags != {1}:
        raise ValueError("this plot expects trial 2 at +1 in all 20 comparison windows")
    lag = 1
    recordings = []
    for number in range(1, 6):
        samples, record = read_recording(args.source / f"trial-{number:03d}")
        if samples.shape != (720000,) or record["sample_rate_hz"] != 48000:
            raise ValueError("expected 15 s / 48 kHz recordings")
        recordings.append(samples)
    previous, previous_record = read_recording(args.previous_reference)
    if previous.shape != (720000,) or previous_record["sample_rate_hz"] != 48000:
        raise ValueError("expected 15 s / 48 kHz reference")
    windows = []
    for number in range(20):
        start = round((1.1 + 0.5 * number) * 48000)
        stop = start + 24000
        rows = []
        for trial, samples in enumerate(recordings, 1):
            result = compare_window(previous, samples, start, stop)
            if abs(result["best_lag_samples"]) == 3:
                raise ValueError("minimum at search boundary: review the comparison range")
            rows.append({"trial": trial, **result})
        windows.append({"start_s": start / 48000, "stop_s": stop / 48000, "trials": rows})
    paths["plot"].parent.mkdir(parents=True, exist_ok=True)
    plot_slices(paths["plot"], recordings, lag)
    after = {
        "calibration04": folder_hashes(args.source),
        "previous_same_process_trial001": folder_hashes(args.previous_reference),
    }
    if before != after or args.generic_json.read_bytes() != generic_bytes:
        raise ValueError("an input file changed during review")
    paths["raw"].write_bytes(generic_bytes)
    summary = {
        "method": "raw-window-relative-rms-integer-offset-v1",
        "script_sha256": digest(script),
        "reused_helper_sha256": helper_hash,
        "generic_report_sha256": hashlib.sha256(generic_bytes).hexdigest(),
        "generic_report_copy_byte_identical": paths["raw"].read_bytes() == generic_bytes,
        "generic_plot_used": False,
        "plot_comparison": "left: y2[n] vs y1[n]; right: diagnostic y2[n+1] vs y1[n]",
        "sample_rate_hz": 48000,
        "reference": "previous same-process group 01 / trial-001",
        "targets": "calibration04 / trial-001 through trial-005",
        "lag_definition": "compare other[n+k] with reference[n]; k<0 means other is earlier",
        "search_samples": [-3, 3],
        "search_expanded": False,
        "source_hashes": before,
        "original_files_unchanged": True,
        "windows": windows,
        "limits": [
            "No original waveform shift, amplitude normalization, gain fitting or resampling",
            "Best integer offsets do not exclude finer drift or short transients",
            "Last comparison window includes a short part after excitation ends",
            "No IR estimation, calibration correction, trial rejection or cause attribution",
        ],
    }
    paths["cross"].write_text(
        json.dumps(summary, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8"
    )
    print("Sources unchanged; generic JSON copied unchanged; diagnostic figure uses y2[n+1].")
    for trial in range(1, 6):
        rows = [window["trials"][trial - 1] for window in windows]
        print(
            "previous same-process trial001 -> calibration04 trial",
            trial,
            "lags",
            sorted({row["best_lag_samples"] for row in rows}),
            "relative RMS range",
            min(row["best_relative_rms_error"] for row in rows),
            max(row["best_relative_rms_error"] for row in rows),
        )


if __name__ == "__main__":
    main()
