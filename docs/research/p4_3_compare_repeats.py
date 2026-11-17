"""P4.3の単発解析フォルダー群を比較し、除外なしの反復統計を保存する。

p4_3_review_capture.pyが作成したsummary.jsonとderived正本を照合する。
取得状態・推定状態・励振・逆FIR・選択ASIO等を確認する研究用集計で、
未記録の実機条件を補完した校正オブジェクトや補正波形は作成しない。
"""

import argparse
import hashlib
import json
from dataclasses import asdict
from pathlib import Path

import numpy as np

from pyrir.storage import load_bundle


def array_hash(values):
    """little-endianの実配列を識別し、型と長さも比較に含める。"""
    canonical = values.astype(values.dtype.newbyteorder("<"), copy=False)
    return {
        "dtype": canonical.dtype.str,
        "samples": canonical.size,
        "sha256": hashlib.sha256(canonical.tobytes()).hexdigest(),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path)
    parser.add_argument("reviews", type=Path, nargs="+")
    args = parser.parse_args()
    if len(args.reviews) < 5:
        raise ValueError("at least five reviews are required")
    if any(args.destination.resolve().is_relative_to(p.resolve()) for p in args.reviews):
        raise ValueError("destination must be outside input review folders")
    rows, signatures, stream_ids = [], [], []
    for path in args.reviews:
        summary = json.loads((path / "summary.json").read_text(encoding="utf-8"))
        bundle = load_bundle(path / "derived")
        estimate = bundle.roots[-1]
        raw = bundle.records[summary["source_record_id"]]
        diagnostic = json.loads(raw.acquisition["flags"]["pyrir_acquisition_v1"])
        if estimate.lag_samples != summary["delay"]["lag_samples"]:
            raise ValueError("summary delay disagrees with stored estimate")
        if raw.acquisition["status"] != "valid" or raw.acquisition["completion"] != "complete":
            raise ValueError("an invalid or incomplete trial cannot be silently omitted")
        if (
            estimate.status != "success"
            or summary["raw_levels"]["input_full"]["clip_candidate_samples"]
        ):
            raise ValueError("an unresolved or clipping trial needs explicit review")
        inventory = diagnostic["inventory"]
        selection = diagnostic["selection"]
        host = next(v for v in inventory["hostapis"] if v["index"] == selection["host_api"])
        device = next(v for v in inventory["devices"] if v["index"] == selection["input_device"])
        if selection["input_device"] != selection["output_device"]:
            raise ValueError("this study uses the same ASIO device entry")
        signatures.append(
            {
                "actual_excitation": array_hash(raw.excitation.samples),
                "inverse_fir": array_hash(estimate.source.design.coefficients),
                "measurement": asdict(raw.excitation.measurement_config),
                "inverse_config": asdict(estimate.source.design.inverse_config),
                "inverse_offset_samples": estimate.source.offset_samples,
                "delay_config": asdict(estimate.config),
                "delay_method": estimate.method_version,
                "selection": selection,
                "host": host,
                "device": device,
                "acquisition_config": diagnostic["config"],
                "transport": diagnostic["transport"],
                "reported_rate": diagnostic["reported_sample_rate_hz"],
                "reported_input_latency": diagnostic["reported_input_latency_s"],
                "reported_output_latency": diagnostic["reported_output_latency_s"],
                "acquisition_environment": {
                    k: inventory[k]
                    for k in (
                        "platform",
                        "python_version",
                        "sounddevice_version",
                        "portaudio_version",
                        "portaudio_version_text",
                    )
                },
            }
        )
        stream_ids.append(diagnostic["stream_id"])
        rows.append(
            {
                "trial": len(rows) + 1,
                "source_bundle_id": summary["source_bundle_id"],
                "stream_id": diagnostic["stream_id"],
                "start_requested_at": diagnostic["start_requested_at"],
                "summary_sha256": hashlib.sha256((path / "summary.json").read_bytes()).hexdigest(),
                "analysis_revision": summary["implementation_revision"],
                "analysis_script_sha256": summary["script_sha256"],
                "source_sha256": summary["source_sha256"],
                "inventory_fingerprint": inventory["catalog_fingerprint"],
                "status": diagnostic["status"],
                "completion": raw.acquisition["completion"],
                "delay_samples": estimate.lag_samples,
                "delay_ms": estimate.delay_s * 1000,
                "raw_levels": summary["raw_levels"],
                "callback_count": summary["callback_count"],
                "callback_frame_counts": summary["callback_frame_counts"],
                "callback_flags": summary["callback_flags"],
                "leading_exact_zero_samples": summary["leading_exact_zero_samples"],
                "timing_issues": summary["timing_issues"],
                "timestamp_diagnostics": summary["timestamp_diagnostics"],
                "loader_warnings": [asdict(w) for w in bundle.warnings],
            }
        )
    values = np.array([r["delay_samples"] for r in rows])
    median = float(np.median(values))
    same = all(s == signatures[0] for s in signatures)
    distinct = len(set(stream_ids)) == len(stream_ids)
    # 校正APIへ不足したハードウェア情報を推測で渡さず、観測群の統計だけを示す。
    stats = {
        "count": len(rows),
        "median_samples": median,
        "minimum_samples": float(values.min()),
        "maximum_samples": float(values.max()),
        "range_samples": float(np.ptp(values)),
        "mad_samples": float(np.median(abs(values - median))),
        "sample_std_samples": float(np.std(values, ddof=1)),
        "criterion_range_samples": 0.1,
        "criterion_met": bool(same and distinct and np.ptp(values) <= 0.1),
    }
    result = {
        "format": "pyrir-p4-3-repeat-study",
        "script_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        "same_recorded_measurement_and_selected_asio": same,
        "all_stream_ids_distinct": distinct,
        "reference_signature": signatures[0],
        "statistics": stats,
        "trials": rows,
        "limits": "Observed repeatability only. Physical gain/routing are user-declared; "
        "API timestamps are not used to shift data. No absolute accuracy or calibration application.",
    }
    args.destination.mkdir(parents=True, exist_ok=False)
    (args.destination / "summary.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8"
    )
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    fig, axes = plt.subplots(2, 1, figsize=(9, 6), constrained_layout=True)
    trials = np.arange(1, len(rows) + 1)
    axes[0].plot(trials, values - values[0], "o-")
    axes[0].set(ylabel="Lag difference vs trial 01 (samples)")
    axes[0].ticklabel_format(axis="y", style="sci", scilimits=(0, 0))
    axes[0].set_title(f"Observed range = {np.ptp(values):.6g} samples; criterion <= 0.1")
    axes[1].plot(trials, [r["raw_levels"]["input_full"]["peak_dbfs"] for r in rows], "o-")
    axes[1].set(ylabel="Recorded peak (dBFS)")
    for ax in axes:
        ax.set_xticks(trials)
        ax.set_xlabel("Trial")
        ax.grid(True, alpha=0.25)
    fig.suptitle(
        "URX44V / five independent 15 s captures\nZoomed axes; repeatability is not absolute accuracy"
    )
    fig.savefig(args.destination / "repeatability.png", dpi=150)
    plt.close(fig)
    print(json.dumps(stats, indent=2))


if __name__ == "__main__":
    main()
