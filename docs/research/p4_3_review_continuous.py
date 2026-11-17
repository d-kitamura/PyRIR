"""P4.3の60秒原録音と全callbackを点検する研究用スクリプト。

音声機器を開かず、正本を変更せず、逆FIR・IR・遅延推定は実行しない。
callback標本カウンタの連続性とAPI報告時刻は別々に評価する。
欠損通知がないことだけで物理的な標本欠損ゼロを保証するものではない。
"""

import argparse
import hashlib
import json
import math
import subprocess
from collections import Counter
from dataclasses import asdict
from pathlib import Path

import numpy as np
from scipy.integrate import quad

from pyrir.config import MeasurementConfig
from pyrir.excitation import generate_excitation
from pyrir.storage import Recording, load_bundle


def file_hashes(directory):
    return {
        str(p.relative_to(directory)): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(directory.rglob("*"))
        if p.is_file()
    }


def levels(samples):
    """DC除去・正規化を行わず、1 FS基準のpeak/RMSを求める。"""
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


def zero_runs(samples):
    """完全ゼロの連続区間。開始を含み終端を含まない標本番号で保持する。"""
    transitions = np.diff(np.r_[False, samples == 0, False].astype(np.int8))
    starts, stops = np.flatnonzero(transitions == 1), np.flatnonzero(transitions == -1)
    return [
        {"start_sample": int(a), "stop_sample": int(b), "length_samples": int(b - a)}
        for a, b in zip(starts, stops, strict=True)
    ]


def timestamp_summary(callbacks, sample_rate):
    """時刻の欠測を補間せず、カウンタとの差だけを保存する。"""
    offsets = np.array([c["sample_offset"] for c in callbacks]) / sample_rate
    result = {}
    for key in ("input_buffer_adc_time", "output_buffer_dac_time", "current_time"):
        times = np.array([c[key] for c in callbacks], dtype=np.float64)
        finite = np.isfinite(times)
        if not finite.all():
            result[key] = {"missing_or_nonfinite_count": int((~finite).sum())}
            continue
        residual = times - times[0] - offsets
        intervals = np.diff(times)
        result[key] = {
            "step_ms_counts_rounded_6dp": dict(Counter(np.round(intervals * 1000, 6))),
            "counter_residual_min_ms": float(residual.min() * 1000),
            "counter_residual_max_ms": float(residual.max() * 1000),
            "counter_residual_final_ms": float(residual[-1] * 1000),
            "intervals_over_1_5_times_nominal": [
                {
                    "from_sequence": int(i),
                    "to_sequence": int(i + 1),
                    "interval_ms": float(intervals[i] * 1000),
                }
                for i in np.flatnonzero(intervals > 1.5 * np.diff(offsets))
            ],
        }
    return result


def excitation_crosscheck(config, saved):
    """別環境での再生成差を記録し、選んだ点を独立な周波数積分と照合する。

    合否予算は既存tests/test_excitation.pyの64 eps位相丸め＋求積誤差＋
    float32半ULPをそのまま使用。保存往復のビット一致とは別の確認である。
    """
    generated = generate_excitation(config)
    differences = saved.astype(np.float64) - generated.astype(np.float64)
    changed = np.flatnonzero(differences)
    counts = config.sample_counts()
    indices = set(int(i - counts.pre_silence_samples) for i in changed)
    indices.update(int(i) for i in np.linspace(0, counts.sweep_samples - 1, 17))
    indices.update((1, counts.fade_in_samples - 1, counts.sweep_samples - counts.fade_out_samples))
    checks = []
    duration = counts.sweep_samples / config.sample_rate_hz
    ratio = config.stop_frequency_hz / config.start_frequency_hz
    for i in sorted(indices):
        if not 0 <= i < counts.sweep_samples:
            raise ValueError("regeneration differs outside the sweep interval")
        cycles, integration_error = quad(
            lambda t: config.start_frequency_hz * ratio ** (t / duration),
            0,
            i / config.sample_rate_hz,
            epsabs=2e-13,
            epsrel=2e-13,
        )
        phase = math.tau * cycles
        envelope = 1.0
        if i < counts.fade_in_samples:
            envelope *= (1 - math.cos(math.pi * i / (counts.fade_in_samples - 1))) / 2
        if i >= counts.sweep_samples - counts.fade_out_samples:
            from_end = counts.sweep_samples - 1 - i
            envelope *= (1 - math.cos(math.pi * from_end / (counts.fade_out_samples - 1))) / 2
        expected = config.amplitude * envelope * math.sin(phase)
        budget = (
            config.amplitude
            * (math.tau * integration_error + 64 * np.finfo(np.float64).eps * max(1.0, abs(phase)))
            + float(np.spacing(np.float32(abs(expected)))) / 2
        )
        actual = float(saved[counts.pre_silence_samples + i])
        error = abs(actual - expected)
        checks.append(
            {
                "sweep_sample": i,
                "error_fs": error,
                "budget_fs": budget,
                "passed": bool(error <= budget),
            }
        )
    return {
        "regenerated_bits_equal": saved.tobytes() == generated.tobytes(),
        "different_value_count": int(changed.size),
        "max_abs_difference_fs": float(np.max(abs(differences))),
        "rms_difference_fs": float(np.sqrt(np.mean(differences * differences))),
        "independent_frequency_integral_checks": checks,
        "independent_selected_points_passed": all(c["passed"] for c in checks),
        "scope": "Selected samples only; original saved excitation is never replaced.",
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bundle", type=Path)
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    if args.destination.resolve().is_relative_to(args.bundle.resolve()):
        raise ValueError("the destination must be outside the original bundle")
    original_hashes = file_hashes(args.bundle)
    bundle = load_bundle(args.bundle)
    if len(bundle.roots) != 1 or not isinstance(bundle.roots[0], Recording):
        raise ValueError("exactly one root recording is required")
    recording = bundle.roots[0]
    config = MeasurementConfig(sweep_duration_s=55)
    if recording.excitation is None or recording.excitation.measurement_config != config:
        raise ValueError("this study requires the planned 48 kHz / 60 s excitation")
    x, y = recording.excitation.samples, recording.samples
    if y is None or y.size != 2880000 or x.size != y.size:
        raise ValueError("complete 60 s arrays are required")
    if y.dtype != np.dtype("float32") or x.dtype != np.dtype("float32"):
        raise ValueError("original float32 arrays are required")
    diagnostic = json.loads(recording.acquisition["flags"]["pyrir_acquisition_v1"])
    callbacks = diagnostic["callbacks"]
    if not callbacks:
        raise ValueError("callback diagnostics are required")
    # カウンタは全行を照合する。最後の行や総標本数だけでは判定しない。
    total_frames = captured = submitted = 0
    counters_continuous = True
    for sequence, callback in enumerate(callbacks):
        frames = callback["frames"]
        remaining = min(frames, y.size - captured)
        counters_continuous &= (
            callback["sequence"] == sequence
            and callback["sample_offset"] == total_frames
            and callback["captured_offset"] == captured
            and callback["submitted_offset"] == submitted
            and callback["captured_frames"] == remaining
            and callback["submitted_frames"] == remaining
            and frames > 0
        )
        total_frames += frames
        captured += callback["captured_frames"]
        submitted += callback["submitted_frames"]
    checks = {
        "loader_warnings_empty": not bundle.warnings,
        "recording_valid_complete": recording.acquisition["status"] == "valid"
        and recording.acquisition["completion"] == "complete",
        "diagnostic_valid_completed": diagnostic["status"] == "valid"
        and diagnostic["outcome"] == "completed",
        "all_callback_counters_continuous": bool(counters_continuous),
        "all_sample_counts_match": captured
        == submitted
        == y.size
        == diagnostic["expected_samples"]
        == diagnostic["captured_samples"]
        == diagnostic["submitted_samples"]
        == recording.acquisition["expected_samples"],
        "callback_frames_match": total_frames == diagnostic["callback_frames"],
        "start_playback_and_finish_notified": all(
            diagnostic[key]
            for key in ("stream_started", "playback_completed", "finished_callback_received")
        ),
        "errors_reasons_and_callback_flags_empty": not diagnostic["errors"]
        and not diagnostic["reasons"]
        and not recording.acquisition["reasons"]
        and not any(c["flags"] for c in callbacks),
        "sample_rates_match": recording.sample_rate_hz
        == diagnostic["reported_sample_rate_hz"]
        == diagnostic["selection"]["sample_rate_hz"]
        == 48000,
        "wav_files_absent_as_requested": not list(args.bundle.rglob("*.wav")),
    }
    fs = recording.sample_rate_hz
    runs = zero_runs(y)
    active_runs = [r for r in runs if r["stop_sample"] > fs and r["start_sample"] < 56 * fs]
    summary = {
        "source_bundle_id": bundle.bundle_id,
        "source_root_record_id": bundle.manifest["roots"][0],
        "source_sha256": original_hashes,
        "script_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        "implementation_revision": subprocess.check_output(
            ["git", "-C", str(Path(__file__).resolve().parents[2]), "rev-parse", "HEAD"], text=True
        ).strip(),
        "measurement_config": asdict(config),
        "excitation_crosscheck": excitation_crosscheck(config, x),
        "checks": checks,
        "acquisition": {k: v for k, v in diagnostic.items() if k not in ("callbacks", "inventory")},
        "callback_count": len(callbacks),
        "callback_frame_counts": dict(Counter(c["frames"] for c in callbacks)),
        "callback_flags": dict(Counter(v for c in callbacks for v in c["flags"])),
        "timing_issues": dict(Counter(v for c in callbacks for v in c["timing_issues"])),
        "raw_levels": {
            "output_full": levels(x),
            "input_full": levels(y),
            "input_pre_0_to_0_8_s": levels(y[: int(0.8 * fs)]),
            "input_active_1_1_to_56_s": levels(y[int(1.1 * fs) : int(56 * fs)]),
            "input_tail_57_to_60_s": levels(y[int(57 * fs) :]),
            "input_final_callback": levels(y[-callbacks[-1]["captured_frames"] :]),
        },
        "input_per_second_levels": [
            {"start_s": second, **levels(y[int(second * fs) : int((second + 1) * fs)])}
            for second in range(60)
        ],
        "exact_zero_runs": {
            "count": len(runs),
            "longest_ten": sorted(runs, key=lambda r: r["length_samples"], reverse=True)[:10],
            "longest_in_output_sweep_interval_samples": max(
                (r["length_samples"] for r in active_runs), default=0
            ),
        },
        "timestamp_diagnostics": timestamp_summary(callbacks, fs),
        "scope": "raw acquisition only; no inverse, IR, delay estimate or calibration",
    }
    checks["no_nonfinite_or_clip_candidates"] = all(
        summary["raw_levels"][key]["nonfinite_samples"] == 0
        and summary["raw_levels"][key]["clip_candidate_samples"] == 0
        for key in ("output_full", "input_full")
    )
    checks["excitation_selected_points_within_existing_numerical_budget"] = summary[
        "excitation_crosscheck"
    ]["independent_selected_points_passed"]
    checks["original_files_unchanged"] = file_hashes(args.bundle) == original_hashes
    summary["all_checks_passed"] = all(checks.values())
    args.destination.mkdir(parents=True, exist_ok=False)
    (args.destination / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8"
    )
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    fig, axes = plt.subplots(2, 1, figsize=(11, 7), constrained_layout=True)
    block = 2400  # 描画だけ50 msごとの最大値。正本を間引かず全標本を集計する。
    for label, values in (("Output", x), ("Recorded input", y)):
        peaks = np.array([np.max(abs(values[i : i + block])) for i in range(0, values.size, block)])
        axes[0].plot(
            np.arange(peaks.size) * block / fs,
            20 * np.log10(np.maximum(peaks, 1e-7)),
            label=label,
        )
    axes[0].set(xlabel="Array time (s)", ylabel="50 ms peak (dBFS; display floor -140)")
    axes[0].legend()
    offsets = np.array([c["sample_offset"] for c in callbacks]) / fs
    times = np.array([c["current_time"] for c in callbacks], dtype=np.float64)
    if np.isfinite(times).all():
        axes[1].plot(offsets, (times - times[0] - offsets) * 1000)
    axes[1].set(
        xlabel="Callback sample counter / fs (s)",
        ylabel="API current_time residual (ms)",
        title="Reported clock diagnostic only; not an audio delay or drift estimate",
    )
    for axis in axes:
        axis.grid(alpha=0.25)
    fig.savefig(args.destination / "overview.png", dpi=160)
    plt.close(fig)
    print(json.dumps({"passed": summary["all_checks_passed"], "checks": checks}, indent=2))
    if not summary["all_checks_passed"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
