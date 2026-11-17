"""P4.4の共有原録音を、IR推定と独立に整数標本のずれで比較する。

録音・励振のNPYを読み取り、窓ごとに基準trial-001との差を評価する。
ずらすのは比較用sliceの参照位置だけで、原録音も校正も補正しない。
これは今回の実機調査用であり、製品の外れ値除外や整列処理ではない。
"""

import argparse
import hashlib
import json
from pathlib import Path

import numpy as np


def read_recording(folder: Path) -> tuple[np.ndarray, dict]:
    """manifestが指す原録音のファイルhash・型・形を確認して読む。"""
    manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    record = next(r for r in manifest["records"] if r["kind"] == "recording")
    array = next(a for a in manifest["arrays"] if a["id"] == record["samples_array_id"])
    path = (folder / array["path"]).resolve()
    if not path.is_relative_to(folder.resolve()):
        raise ValueError("array path must stay inside its bundle")
    if hashlib.sha256(path.read_bytes()).hexdigest() != array["sha256"]:
        raise ValueError("recording file hash mismatch")
    samples = np.load(path, allow_pickle=False)
    if samples.dtype.str != array["dtype"] or list(samples.shape) != array["shape"]:
        raise ValueError("recording dtype/shape mismatch")
    if samples.ndim != 1 or not np.all(np.isfinite(samples)):
        raise ValueError("expected finite, one-dimensional samples")
    return samples.astype(np.float64), record


def compare_window(reference: np.ndarray, other: np.ndarray, start: int, stop: int) -> dict:
    """other[n+k]とreference[n]の差を比較。k<0ならotherが早い。

    RMS差は基準窓のRMSで割る。DC除去・ゲイン最適化・再標本化はしない。
    正規化内積も併記するが、最良kはRMS差が最小の整数と定義する。
    """
    window = reference[start:stop]
    power = float(np.mean(window**2))
    if power == 0 or start < 3 or stop + 3 > len(other):
        raise ValueError("window needs nonzero reference power and a three-sample margin")
    rows = []
    for lag in range(-3, 4):
        candidate = other[start + lag : stop + lag]
        rows.append(
            {
                "lag_samples": lag,
                "relative_rms_error": float(np.sqrt(np.mean((candidate - window) ** 2) / power)),
                "normalized_inner_product": float(
                    np.mean(candidate * window) / np.sqrt(power * np.mean(candidate**2))
                ),
            }
        )
    best = min(rows, key=lambda r: r["relative_rms_error"])
    return {
        "best_lag_samples": best["lag_samples"],
        "relative_rms_error_at_zero": rows[3]["relative_rms_error"],
        "best_relative_rms_error": best["relative_rms_error"],
        "candidates": rows,
    }


def make_plot(destination: Path, recordings: list[np.ndarray], sample_rate: float) -> None:
    """元の標本位置と診断用比較を分け、保存波形の補正と誤認させない。"""
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    start = round(9.0 * sample_rate)
    stop = start + 40
    t_ms = np.arange(stop - start) / sample_rate * 1000
    fig, axes = plt.subplots(1, 2, figsize=(10, 3.6), sharey=True, constrained_layout=True)
    for ax in axes:
        ax.plot(t_ms, recordings[0][start:stop], "o-", ms=3, label="Trial 1: y1[n]")
        ax.set_xlabel("Time from 9.000 s (ms)")
        ax.grid(alpha=0.25)
    axes[0].plot(t_ms, recordings[1][start:stop], "s--", ms=3, label="Trial 2: y2[n]")
    axes[0].set_title("Original sample positions")
    axes[1].plot(t_ms, recordings[1][start - 1 : stop - 1], "s--", ms=3, label="Trial 2: y2[n-1]")
    axes[1].set_title("Diagnostic comparison only: 1 sample offset")
    axes[0].set_ylabel("Recorded amplitude (FS)")
    for ax in axes:
        ax.legend(fontsize=8)
    fig.suptitle("48 kHz loopback: original files and calibration remain unchanged", fontsize=11)
    fig.savefig(destination / "raw-waveform-comparison.png", dpi=170)
    plt.close(fig)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    if args.destination.resolve().is_relative_to(args.source.resolve()):
        raise ValueError("destination must be outside the original source")
    session = json.loads((args.source / "session.json").read_text(encoding="utf-8"))
    sample_rate = session["settings"]["measurement"]["sample_rate_hz"]
    before = {
        str(p.relative_to(args.source)): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(args.source.rglob("*"))
        if p.is_file()
    }
    recordings, levels = [], []
    for index in range(1, 6):
        samples, record = read_recording(args.source / f"trial-{index:03d}")
        if record["sample_rate_hz"] != sample_rate or len(samples) != round(15 * sample_rate):
            raise ValueError("this investigation expects five 15 s recordings at the same rate")
        recordings.append(samples)
        tail = samples[round(12 * sample_rate) :]
        levels.append(
            {
                "trial": index,
                "leading_exact_zero_samples": int(np.flatnonzero(samples)[0]),
                "peak_dbfs": float(20 * np.log10(np.max(np.abs(samples)))),
                "tail_12_to_15_s_rms_dbfs": float(20 * np.log10(np.sqrt(np.mean(tail**2)))),
            }
        )
    windows = []
    # 1.1–11.1秒を20区間に分ける。末尾の一区間は励振終了後の短い尾部も含む。
    for number in range(20):
        start = round((1.1 + 0.5 * number) * sample_rate)
        stop = start + round(0.5 * sample_rate)
        rows = []
        for index, samples in enumerate(recordings[1:], 2):
            rows.append({"trial": index, **compare_window(recordings[0], samples, start, stop)})
        windows.append(
            {"start_s": start / sample_rate, "stop_s": stop / sample_rate, "trials": rows}
        )
    summary = {
        "method": "raw-window-relative-rms-integer-offset-v1",
        "script_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        "sample_rate_hz": sample_rate,
        "reference_trial": 1,
        "lag_definition": "compare other[n+k] with reference[n]; k<0 means other is earlier",
        "source_hashes": before,
        "levels": levels,
        "windows": windows,
    }
    args.destination.mkdir(parents=True, exist_ok=False)
    make_plot(args.destination, recordings, sample_rate)
    after = {
        str(p.relative_to(args.source)): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(args.source.rglob("*"))
        if p.is_file()
    }
    if before != after:
        raise ValueError("source files changed during review")
    summary["original_files_unchanged"] = True
    (args.destination / "raw-comparison.json").write_text(
        json.dumps(summary, indent=2, ensure_ascii=False, allow_nan=False) + "\n", encoding="utf-8"
    )
    print("Original files unchanged; 20 windows compared without applying calibration.")
    for trial in range(2, 6):
        rows = [w["trials"][trial - 2] for w in windows]
        print(
            "trial",
            trial,
            "lags",
            sorted({r["best_lag_samples"] for r in rows}),
            "largest relative RMS after comparison offset",
            max(r["best_relative_rms_error"] for r in rows),
        )


if __name__ == "__main__":
    main()
