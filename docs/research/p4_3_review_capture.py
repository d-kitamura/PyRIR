"""P4.3実録音を既存APIで点検する研究用スクリプト。音声機器は開かない。

入力は展開済みの正本bundle。出力は新規フォルダーのみとし、原録音を
書き換えない。逆設計・遅延推定の既定条件と受入基準は製品APIを使う。
この単発解析で反復安定性、物理クロック、アナログ非飽和は認定しない。
"""

import argparse
import hashlib
import json
import subprocess
from collections import Counter
from dataclasses import asdict, fields
from datetime import UTC, datetime
from pathlib import Path

import numpy as np

from pyrir.analysis import frequency_response
from pyrir.config import MeasurementConfig
from pyrir.delay import estimate_peak_delay
from pyrir.inverse import design_inverse, estimate_impulse_response
from pyrir.storage import Recording, RecordMetadata, load_bundle, save_derived_bundle
from pyrir.windowing import prepare_impulse_response


def levels(samples):
    """1 FSを基準とする無補正のpeak/RMS。RMSはDCを除かない。"""
    values = samples.astype(np.float64)
    peak = float(np.max(np.abs(values)))
    rms = float(np.sqrt(np.mean(values * values)))
    return {
        "samples": values.size,
        "peak_fs": peak,
        "peak_dbfs": float(20 * np.log10(peak)) if peak else None,
        "rms_dbfs": float(20 * np.log10(rms)) if rms else None,
        "mean_fs": float(np.mean(values)),
        "nonfinite_samples": int(np.count_nonzero(~np.isfinite(values))),
        "clip_candidate_samples": int(np.count_nonzero(np.abs(values) >= 10 ** (-0.1 / 20))),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bundle", type=Path)
    parser.add_argument("destination", type=Path)
    parser.add_argument("--record", default="r_000001")
    args = parser.parse_args()
    if args.destination.resolve().is_relative_to(args.bundle.resolve()):
        raise ValueError("the destination must be outside the original bundle")
    bundle = load_bundle(args.bundle)
    recording = bundle.records[args.record]
    if not isinstance(recording, Recording) or recording.samples is None:
        raise ValueError("a recording with samples is required")
    if recording.excitation is None:
        raise ValueError("the actual excitation is required")
    if recording.acquisition["status"] != "valid":
        raise ValueError("this first-capture analysis requires a valid acquisition")
    if recording.excitation.measurement_config != MeasurementConfig():
        raise ValueError("this study uses the default 48 kHz / 15 s measurement only")
    if recording.samples.size != 720000 or recording.sample_rate_hz != 48000:
        raise ValueError("a complete default 15 s recording is required")
    args.destination.mkdir(parents=True, exist_ok=False)
    original_hashes = {
        str(p.relative_to(args.bundle)): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(args.bundle.rglob("*"))
        if p.is_file()
    }
    x = recording.excitation.samples
    y = recording.samples
    fs = recording.sample_rate_hz
    config = recording.excitation.measurement_config
    diagnostic = json.loads(recording.acquisition["flags"]["pyrir_acquisition_v1"])
    callbacks = diagnostic["callbacks"]
    nonzero_indices = np.flatnonzero(y)
    summary = {
        "source_bundle_id": bundle.bundle_id,
        "source_record_id": args.record,
        "source_sha256": original_hashes,
        "script_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        "implementation_revision": subprocess.check_output(
            ["git", "-C", str(Path(__file__).resolve().parents[2]), "rev-parse", "HEAD"], text=True
        ).strip(),
        "measurement_config": asdict(config),
        "original_loader_warnings": [asdict(w) for w in bundle.warnings],
        "raw_levels": {
            "output_full": levels(x),
            "input_full": levels(y),
            "input_pre_0_to_0_8_s": levels(y[: int(0.8 * fs)]),
            "input_active_1_1_to_11_s": levels(y[int(1.1 * fs) : int(11 * fs)]),
            "input_tail_12_to_15_s": levels(y[int(12 * fs) : int(15 * fs)]),
        },
        "acquisition": {
            k: diagnostic[k]
            for k in (
                "status",
                "outcome",
                "selection",
                "config",
                "expected_samples",
                "captured_samples",
                "submitted_samples",
                "callback_frames",
                "errors",
                "reasons",
                "start_requested_at",
                "finished_at",
                "stream_started",
                "playback_completed",
                "finished_callback_received",
                "reported_sample_rate_hz",
                "reported_input_latency_s",
                "reported_output_latency_s",
            )
        },
        "callback_count": len(callbacks),
        "callback_frame_counts": dict(Counter(c["frames"] for c in callbacks)),
        "callback_flags": dict(Counter(v for c in callbacks for v in c["flags"])),
        "timing_issues": dict(Counter(v for c in callbacks for v in c["timing_issues"])),
        "leading_exact_zero_samples": int(nonzero_indices[0]) if nonzero_indices.size else y.size,
    }
    # API時刻と標本カウンタを比較するだけで、原列の移動・補償には使わない。
    offsets = np.array([c["sample_offset"] for c in callbacks]) / fs
    summary["timestamp_diagnostics"] = {}
    for key in ("input_buffer_adc_time", "output_buffer_dac_time", "current_time"):
        times = np.array([c[key] for c in callbacks], dtype=np.float64)
        finite = np.isfinite(times)
        if not finite.all():
            # 欠測を補間したり、欠測区間をまたいで隣接時刻として比較しない。
            summary["timestamp_diagnostics"][key] = {
                "finite_count": int(finite.sum()),
                "missing_or_nonfinite_count": int((~finite).sum()),
                "interval_analysis": "not evaluated because timestamps are incomplete",
            }
            continue
        residual = times - times[0] - offsets
        summary["timestamp_diagnostics"][key] = {
            "step_ms_counts_rounded_6dp": dict(Counter(np.round(np.diff(times) * 1000, 6))),
            "counter_residual_min_ms": float(residual.min() * 1000),
            "counter_residual_max_ms": float(residual.max() * 1000),
            "counter_residual_final_ms": float(residual[-1] * 1000),
            "intervals_over_1_5_times_nominal": [
                {
                    "from_sequence": int(i),
                    "to_sequence": int(i + 1),
                    "interval_ms": float((times[i + 1] - times[i]) * 1000),
                }
                for i in np.flatnonzero(np.diff(times) > 1.5 * np.diff(offsets))
            ],
        }
    print("Designing inverse from saved float32 excitation...", flush=True)
    design = design_inverse(x, config, recording_samples=y.size)
    ir = estimate_impulse_response(y, design)
    estimate = estimate_peak_delay(ir)
    summary["inverse"] = {
        "fft_length": design.fft_length,
        "offset_samples": design.offset_samples,
        "ir_samples": ir.samples.size,
        "attempts": [asdict(a) for a in design.attempts],
        "accepted": design.attempts[-1].evaluation.passed,
    }
    summary["delay"] = {
        f.name: getattr(estimate, f.name)
        for f in fields(estimate)
        if f.name not in ("source", "config", "candidates")
    }
    summary["delay"]["config"] = asdict(estimate.config)
    summary["delay"]["candidates"] = [asdict(c) for c in estimate.candidates]
    # 原float32を保ち、IRが参照するfloat64解析列を明示して別recordにする。
    analysis_recording = Recording(
        samples=ir.recording,
        sample_rate_hz=fs,
        excitation=recording.excitation,
        acquired_samples=y,
        acquisition=recording.acquisition,
        quality=recording.quality,
    )
    provenance = {
        "origin": "computed",
        "processed_at": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        "software": None,
        "source_bundle_id": bundle.bundle_id,
        "source_record_id": args.record,
    }
    saved = save_derived_bundle(
        args.destination / "derived",
        bundle,
        [estimate],
        recording_sources=[(ir, analysis_recording)],
        metadata=[
            RecordMetadata(obj, provenance) for obj in (design, ir, estimate, analysis_recording)
        ],
        notes="P4.3 single electrical loopback; full IR; no alignment or loopback correction. "
        "Processing revision and script hash are in the adjacent summary.json.",
    )
    restored = load_bundle(saved.path)
    assert restored.records[args.record].samples.tobytes() == y.tobytes()
    assert restored.roots[-1].source.samples.tobytes() == ir.samples.tobytes()
    summary["derived_loader_warnings"] = [asdict(w) for w in restored.warnings]
    summary["derived_bundle_id"] = saved.bundle_id
    response = frequency_response(prepare_impulse_response(ir))
    summary["response_samples_db"] = {
        str(f): float(response.magnitude_db[np.argmin(abs(response.frequencies_hz - f))])
        for f in (25, 50, 100, 1000, 10000, 18000)
    }
    # 描画は診断用。解析列の正規化、窓、時間原点変更は行わない。
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    fig, axes = plt.subplots(3, 1, figsize=(11, 9), constrained_layout=True)
    block = 2400  # 表示だけ50 msブロックのpeak。標本は省略せず最大値を使う。
    for name, values in (("Output", x), ("Recorded input", y)):
        peaks = np.array([np.max(abs(values[i : i + block])) for i in range(0, len(values), block)])
        axes[0].plot(
            np.arange(peaks.size) * block / fs, 20 * np.log10(np.maximum(peaks, 1e-7)), label=name
        )
    axes[0].set(xlabel="Recording time (s)", ylabel="50 ms peak (dBFS)", ylim=(-125, 0))
    axes[0].legend()
    center = estimate.integer_lag_samples
    if center is not None:
        lo = max(0, design.offset_samples + center - 48)
        hi = min(ir.samples.size, design.offset_samples + center + 49)
        axes[1].plot(
            (np.arange(lo, hi) - design.offset_samples) / fs * 1000, ir.samples[lo:hi], ".-"
        )
    if estimate.delay_s is not None:
        axes[1].axvline(
            estimate.delay_s * 1000,
            color="tab:orange",
            linestyle="--",
            label=f"Peak delay {estimate.delay_s * 1000:.6f} ms",
        )
        axes[1].legend()
    else:
        axes[1].text(
            0.02, 0.95, f"Delay unresolved: {estimate.status}", transform=axes[1].transAxes
        )
    axes[1].set(xlabel="Lag after inverse offset removal (ms)", ylabel="IR amplitude")
    # 密なFFT格子から表示点を選ぶだけで、周波数平滑化はしない。
    indices = np.unique(np.searchsorted(response.frequencies_hz, np.geomspace(25, 18000, 2500)))
    axes[2].semilogx(response.frequencies_hz[indices], response.magnitude_db[indices])
    axes[2].set(xlabel="Frequency (Hz)", ylabel="Relative response (dB, ref. 1)", xlim=(25, 18000))
    for ax in axes:
        ax.grid(True, alpha=0.25)
    fig.suptitle(f"{args.bundle.name}: 15 s capture\nSingle trial; no latency correction")
    fig.savefig(args.destination / "overview.png", dpi=150)
    plt.close(fig)
    assert original_hashes == {
        str(p.relative_to(args.bundle)): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(args.bundle.rglob("*"))
        if p.is_file()
    }
    (args.destination / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8"
    )
    print(
        json.dumps(
            {"delay": summary["delay"], "response_samples_db": summary["response_samples_db"]},
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
