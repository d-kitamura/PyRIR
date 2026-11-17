"""P4.3の中断・部分保存と、その後の新規stream取得を原記録から点検する。

音声機器は開かず、逆FIR・IR・遅延を計算しない。中断は期待するinvalid/
partialとして評価し、成功した録音へ変更しない。保存実励振は参照正本と
ビット比較するが、別環境での再生成は行わない。API時刻の診断は標本
カウンタと分け、音声欠損・物理クロック精度の判定や時刻補正に使わない。
"""

import argparse
import hashlib
import json
import subprocess
from collections import Counter
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path

import numpy as np

from pyrir.config import MeasurementConfig
from pyrir.storage import Recording, load_bundle


def file_hashes(directory):
    """解析前後に原ファイルを照合する。原本へ書き込む処理は持たない。"""
    return {
        str(path.relative_to(directory)): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(directory.rglob("*"))
        if path.is_file()
    }


def read_recording(directory):
    bundle = load_bundle(directory)
    if len(bundle.roots) != 1 or not isinstance(bundle.roots[0], Recording):
        raise ValueError("exactly one root Recording is required")
    recording = bundle.roots[0]
    if recording.samples is None or recording.excitation is None:
        raise ValueError("original recording and excitation arrays are required")
    diagnostic = json.loads(recording.acquisition["flags"]["pyrir_acquisition_v1"])
    if not diagnostic["callbacks"]:
        raise ValueError("callback diagnostics are required")
    return bundle, recording, diagnostic


def levels(samples):
    """1 FS基準。DC除去・正規化をしない。クリップ候補は既存の−0.1 dBFS。"""
    values = samples.astype(np.float64)
    peak = float(np.max(np.abs(values)))
    rms = float(np.sqrt(np.mean(values * values)))
    return {
        "samples": values.size,
        "peak_fs": peak,
        "peak_dbfs": float(20 * np.log10(peak)) if peak else None,
        "rms_dbfs": float(20 * np.log10(rms)) if rms else None,
        "mean_fs": float(values.mean()),
        "nonfinite_samples": int(np.count_nonzero(~np.isfinite(values))),
        "clip_candidate_samples": int(np.count_nonzero(np.abs(values) >= 10 ** (-0.1 / 20))),
    }


def zero_summary(samples):
    """ゼロ連続を保存する。短いゼロ列だけで欠損と判定しない。"""
    zeros = samples == 0
    edges = np.flatnonzero(np.diff(np.r_[False, zeros, False].astype(np.int8)))
    starts, stops = edges[::2], edges[1::2]
    lengths = stops - starts
    nonzero = np.flatnonzero(~zeros)
    return {
        "zero_sample_count": int(zeros.sum()),
        "prefix_zero_samples": int(nonzero[0]) if nonzero.size else samples.size,
        "suffix_zero_samples": int(samples.size - 1 - nonzero[-1])
        if nonzero.size
        else samples.size,
        "max_zero_run_samples": int(lengths.max()) if lengths.size else 0,
        "run_length_counts": {str(int(k)): v for k, v in Counter(lengths).items()},
        "runs_longer_than_one_sample": [
            {"start_sample": int(a), "stop_sample": int(b), "length_samples": int(b - a)}
            for a, b in zip(starts, stops, strict=True)
            if b - a > 1
        ],
    }


def callback_counters(callbacks, planned_samples):
    """全行の連番・offset・採用数を確認し、失敗した行も記録する。"""
    frames_total = captured = submitted = 0
    mismatches = []
    for sequence, callback in enumerate(callbacks):
        frames = callback["frames"]
        expected_taken = min(frames, planned_samples - captured)
        if not (
            frames > 0
            and expected_taken >= 0
            and callback["sequence"] == sequence
            and callback["sample_offset"] == frames_total
            and callback["captured_offset"] == captured
            and callback["submitted_offset"] == submitted
            and callback["captured_frames"] == expected_taken
            and callback["submitted_frames"] == expected_taken
        ):
            mismatches.append(sequence)
        frames_total += frames
        captured += callback["captured_frames"]
        submitted += callback["submitted_frames"]
    return {
        "mismatch_sequences": mismatches,
        "callback_frames_sum": frames_total,
        "captured_frames_sum": captured,
        "submitted_frames_sum": submitted,
    }


def timestamp_summary(callbacks, sample_rate):
    """欠測を補わず、時刻差を観測値として集計する。合否には使わない。"""
    offsets = np.array([callback["sample_offset"] for callback in callbacks]) / sample_rate
    result = {}
    for key in ("input_buffer_adc_time", "output_buffer_dac_time", "current_time"):
        times = np.array([callback[key] for callback in callbacks], dtype=np.float64)
        finite = np.isfinite(times)
        if not finite.all():
            result[key] = {"missing_or_nonfinite_count": int((~finite).sum())}
            continue
        intervals = np.diff(times)
        residual = times - times[0] - offsets
        result[key] = {
            "missing_or_nonfinite_count": 0,
            "nonpositive_steps": int(np.count_nonzero(intervals <= 0)),
            "step_ms_counts_rounded_6dp": dict(Counter(np.round(intervals * 1000, 6))),
            "counter_residual_min_ms": float(residual.min() * 1000),
            "counter_residual_max_ms": float(residual.max() * 1000),
            "counter_residual_final_ms": float(residual[-1] * 1000),
            # 長い間隔を見つけるための表示条件であり、取得の合否閾値ではない。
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


def reference_checks(recording, diagnostic, reference, reference_diagnostic):
    """同条件の過去の正本と照合。cancelでは保存した計画励振全長を比べる。"""
    actual = recording.excitation.samples
    expected = reference.excitation.samples
    checks = {
        "measurement_config_equal": recording.excitation.measurement_config
        == reference.excitation.measurement_config,
        "saved_planned_excitation_bits_equal": actual.dtype == expected.dtype
        and actual.shape == expected.shape
        and actual.tobytes() == expected.tobytes(),
        "inventory_catalog_fingerprint_equal": diagnostic["inventory"]["catalog_fingerprint"]
        == reference_diagnostic["inventory"]["catalog_fingerprint"],
    }
    for key in (
        "selection",
        "config",
        "transport",
        "reported_sample_rate_hz",
        "reported_input_latency_s",
        "reported_output_latency_s",
    ):
        checks[f"{key}_equal"] = diagnostic[key] == reference_diagnostic[key]
    for collection, selector in (
        ("hostapis", "host_api"),
        ("devices", "input_device"),
        ("devices", "output_device"),
    ):
        checks[f"selected_{selector}_descriptor_equal"] = (
            diagnostic["inventory"][collection][diagnostic["selection"][selector]]
            == reference_diagnostic["inventory"][collection][
                reference_diagnostic["selection"][selector]
            ]
        )
    return checks


def review_trial(directory, reference_directory, *, cancelled):
    bundle, recording, diagnostic = read_recording(directory)
    reference_bundle, reference, reference_diagnostic = read_recording(reference_directory)
    x, y = recording.excitation.samples, recording.samples
    if y.size == 0:
        raise ValueError("these hardware trials require nonempty captured samples")
    expected_config = MeasurementConfig(sweep_duration_s=55 if cancelled else 10)
    planned_samples = expected_config.sample_counts().total_samples
    callbacks = diagnostic["callbacks"]
    counters = callback_counters(callbacks, planned_samples)
    fs = recording.sample_rate_hz
    output_levels, input_levels = levels(x), levels(y)
    expected_reasons = ["keyboard_interrupt"] if cancelled else []
    checks = {
        "loader_warnings_empty": not bundle.warnings,
        "reference_loader_warnings_empty": not reference_bundle.warnings,
        "planned_configuration": recording.excitation.measurement_config == expected_config,
        "original_float32": x.dtype == y.dtype == np.dtype("float32"),
        "expected_recording_state": recording.acquisition["status"]
        == ("invalid" if cancelled else "valid")
        and recording.acquisition["completion"] == ("partial" if cancelled else "complete"),
        "expected_diagnostic_state": diagnostic["status"] == ("invalid" if cancelled else "valid")
        and diagnostic["outcome"] == ("cancelled" if cancelled else "completed"),
        "expected_reasons": recording.acquisition["reasons"]
        == diagnostic["reasons"]
        == expected_reasons,
        "expected_recording_length": 0 < y.size < planned_samples
        if cancelled
        else y.size == planned_samples,
        "planned_sample_counts_match": x.size
        == planned_samples
        == diagnostic["expected_samples"]
        == recording.acquisition["expected_samples"],
        "all_callback_counters_continuous": not counters["mismatch_sequences"],
        "captured_and_submitted_counts_match": counters["captured_frames_sum"]
        == counters["submitted_frames_sum"]
        == diagnostic["captured_samples"]
        == diagnostic["submitted_samples"]
        == y.size,
        "callback_frame_sum_matches": counters["callback_frames_sum"]
        == diagnostic["callback_frames"],
        "expected_start_and_finish": diagnostic["start_attempted"]
        and diagnostic["stream_started"]
        and diagnostic["finished_callback_received"]
        and diagnostic["playback_completed"] == (not cancelled),
        "errors_and_callback_flags_empty": not diagnostic["errors"]
        and not any(callback["flags"] for callback in callbacks),
        "sample_rates_match": fs
        == diagnostic["selection"]["sample_rate_hz"]
        == diagnostic["reported_sample_rate_hz"]
        == 48000,
        "no_nonfinite_or_clip_candidates": all(
            item["nonfinite_samples"] == item["clip_candidate_samples"] == 0
            for item in (output_levels, input_levels)
        ),
        "wav_absent_as_requested": not bundle.manifest["artifacts"]
        and not list(directory.rglob("*.wav")),
    }
    comparisons = reference_checks(recording, diagnostic, reference, reference_diagnostic)
    windows = {
        "pre_0_to_0_8_s": levels(y[: int(0.8 * fs)]),
        "last_0_1_s": levels(y[-int(0.1 * fs) :]),
    }
    if not cancelled:
        windows["tail_12_to_15_s"] = levels(y[int(12 * fs) :])
    return {
        "trial": directory.name,
        "source_bundle_id": bundle.bundle_id,
        "source_record_id": bundle.manifest["roots"][0],
        "loader_warnings": [asdict(warning) for warning in bundle.warnings],
        "reference_bundle_id": reference_bundle.bundle_id,
        "checks": checks,
        "reference_checks": comparisons,
        "recording_acquisition": {k: v for k, v in recording.acquisition.items() if k != "flags"},
        "acquisition": {k: v for k, v in diagnostic.items() if k not in ("callbacks", "inventory")},
        "measurement_config": asdict(recording.excitation.measurement_config),
        "callback_count": len(callbacks),
        "callback_frame_counts": dict(Counter(callback["frames"] for callback in callbacks)),
        "callback_counters": counters,
        "callback_flags": dict(Counter(flag for c in callbacks for flag in c["flags"])),
        "timing_issues": dict(Counter(issue for c in callbacks for issue in c["timing_issues"])),
        "first_callback": callbacks[0],
        "last_callback": callbacks[-1],
        "timestamp_diagnostics": timestamp_summary(callbacks, fs),
        "nominal_recorded_duration_s": y.size / fs,
        "output_levels": output_levels,
        "input_levels": input_levels,
        "input_window_levels": windows,
        "input_zero_runs": zero_summary(y),
        "recording_quality": list(recording.quality),
        "scope": "raw acquisition only; full saved planned excitation is not proof of full playback",
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path, help="cancel/reopenの原bundleを含む展開先")
    parser.add_argument("--long-reference", type=Path, required=True, help="完了済み60秒の原bundle")
    parser.add_argument(
        "--short-reference", type=Path, required=True, help="完了済み15秒の原bundle"
    )
    parser.add_argument(
        "--output-json", type=Path, required=True, help="新規の集計JSON。上書き不可"
    )
    args = parser.parse_args()
    originals = (args.directory, args.long_reference, args.short_reference)
    if any(args.output_json.resolve().is_relative_to(p.resolve()) for p in originals):
        raise ValueError("the output must be outside all original and reference directories")
    if args.output_json.exists():
        raise FileExistsError(args.output_json)
    before = {str(path): file_hashes(path) for path in originals}
    cancel = review_trial(
        args.directory / "school-loopback-cancel-01", args.long_reference, cancelled=True
    )
    reopen = review_trial(
        args.directory / "school-loopback-reopen-01", args.short_reference, cancelled=False
    )
    cancelled_acquisition, reopened_acquisition = cancel["acquisition"], reopen["acquisition"]
    finished = datetime.fromisoformat(cancelled_acquisition["finished_at"].replace("Z", "+00:00"))
    started = datetime.fromisoformat(
        reopened_acquisition["start_requested_at"].replace("Z", "+00:00")
    )
    pair_checks = {
        "different_bundle_ids": cancel["source_bundle_id"] != reopen["source_bundle_id"],
        "different_stream_ids": cancelled_acquisition["stream_id"]
        != reopened_acquisition["stream_id"],
        "cancel_finished_before_reopen_started": finished < started,
    }
    for key in ("selection", "config", "transport"):
        pair_checks[f"{key}_equal"] = cancelled_acquisition[key] == reopened_acquisition[key]
    unchanged = all(file_hashes(path) == before[str(path)] for path in originals)
    summary = {
        "created_at": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        "script_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        "implementation_revision": subprocess.check_output(
            ["git", "-C", str(Path(__file__).resolve().parents[2]), "rev-parse", "HEAD"], text=True
        ).strip(),
        "source_and_reference_sha256": before,
        "trials": [cancel, reopen],
        "pair_checks": pair_checks,
        "gap_cancel_finish_to_reopen_start_s": (started - finished).total_seconds(),
        "original_and_reference_files_unchanged": unchanged,
        "process_identity_note": "Separate Python invocation follows the procedure; no process ID is stored.",
        "scope": "No inverse, IR or delay estimation. Timestamp diagnostics do not certify physical sample continuity.",
    }
    summary["all_checks_passed"] = (
        unchanged
        and all(pair_checks.values())
        and all(
            all(trial["checks"].values()) and all(trial["reference_checks"].values())
            for trial in (cancel, reopen)
        )
    )
    # 原本外の新しいJSONだけを排他的に作る。失敗した検査も診断へ残す。
    payload = json.dumps(summary, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    args.output_json.parent.mkdir(parents=True, exist_ok=True)
    with args.output_json.open("x", encoding="utf-8", newline="\n") as output:
        output.write(payload)
    print(
        json.dumps(
            {"all_checks_passed": summary["all_checks_passed"], "pair_checks": pair_checks},
            indent=2,
        )
    )
    if not summary["all_checks_passed"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
