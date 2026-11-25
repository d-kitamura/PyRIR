"""P6.3の共有・排他レベル確認で、原波形とコールバック履歴を索引に照合する。"""

import hashlib
import json
from collections import Counter
from dataclasses import asdict
from pathlib import Path

import numpy as np
from scipy.io import wavfile

from pyrir.excitation import generate_excitation
from pyrir.storage import Recording, load_bundle


def _sha256(path):
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def _timestamp_deltas(callbacks, field, sample_rate_hz):
    """隣り合うAPI時刻の差。対応位置には後のcallbackの配列上の開始点を使う。"""
    times = np.asarray([row[field] for row in callbacks], dtype=np.float64)
    intervals = np.diff(times) * 1000
    if intervals.size == 0 or not np.all(np.isfinite(intervals)):
        return None

    def point(index):
        row = callbacks[index + 1]
        return {
            "delta_ms": float(intervals[index]),
            "sequence": row["sequence"],
            "array_offset_s": row["sample_offset"] / sample_rate_hz,
        }

    return {
        "minimum": point(int(np.argmin(intervals))),
        "median_ms": float(np.median(intervals)),
        "maximum": point(int(np.argmax(intervals))),
        "nonpositive_intervals": int(np.count_nonzero(intervals <= 0)),
    }


def _callback_timing(snapshot, sample_rate_hz):
    """配列の標本カウンターとAPI報告時刻は別に点検する。最後の余剰フレームを許す。"""
    rows = snapshot["callbacks"]
    captured = submitted = frames = 0
    for seq, row in enumerate(rows):
        if (
            (row["sequence"], row["sample_offset"], row["captured_offset"], row["submitted_offset"])
            != (seq, frames, captured, submitted)
            or not 0 <= row["captured_frames"] <= row["frames"]
            or not 0 <= row["submitted_frames"] <= row["frames"]
            or row["frames"] <= 0
        ):
            raise ValueError(f"callback {seq} の範囲または連番が不整合です")
        frames += row["frames"]
        captured += row["captured_frames"]
        submitted += row["submitted_frames"]
    if (frames, captured, submitted) != (
        snapshot["callback_frames"],
        snapshot["captured_samples"],
        snapshot["submitted_samples"],
    ):
        raise ValueError("callbackごとの標本数とストリーム全体の記録が一致しません")

    return {
        "callback_count": len(rows),
        "frame_counts": dict(Counter(row["frames"] for row in rows)),
        "callback_frames": frames,
        "captured_samples": captured,
        "submitted_samples": submitted,
        "contiguous_application_offsets": True,
        "status_flag_counts": dict(Counter(flag for row in rows for flag in row["flags"])),
        "timing_issue_counts": dict(Counter(flag for row in rows for flag in row["timing_issues"])),
        "timestamp_deltas_ms": {
            name: _timestamp_deltas(rows, name, sample_rate_hz)
            for name in ("input_buffer_adc_time", "output_buffer_dac_time", "current_time")
        },
    }


def load_capture(raw_dir, session_path):
    """レベル確認の元録音y、計画励振x（各float32）、照合結果を返す。ファイルは変更しない。"""
    raw_dir, session_path = Path(raw_dir), Path(session_path)
    session = json.loads(session_path.read_bytes())
    ref = session["raw_bundle"]
    bundle = load_bundle(raw_dir)
    recording = bundle.records[ref["record_id"]]
    if (
        bundle.warnings
        or bundle.bundle_id != ref["bundle_id"]
        or bundle.manifest["roots"] != [ref["record_id"]]
        or not isinstance(recording, Recording)
        or recording.samples is None
        or recording.excitation is None
    ):
        raise ValueError("指定した索引に対応する録音と励振が必要です")
    y, x = recording.samples, recording.excitation.samples
    acquisition = recording.acquisition
    snapshot = json.loads(acquisition["flags"]["pyrir_acquisition_v1"])
    settings = session["settings"]
    if (
        session["mode"] != "level_check"
        or session["outcome"] != snapshot["outcome"]
        or snapshot["outcome"] != "completed"
        or session["acquisition_status"] != acquisition["status"]
        or acquisition["status"] != snapshot["status"]
        or snapshot["status"] != "valid"
        or acquisition["completion"] != "complete"
        or session["stream_id"] != snapshot["stream_id"]
        or snapshot["selection"] != settings["selection"]
        or snapshot["config"] != settings["acquisition"]
        or asdict(recording.excitation.measurement_config) != settings["measurement"]
        or recording.sample_rate_hz != session["settings"]["measurement"]["sample_rate_hz"]
    ):
        raise ValueError("sessionとrawの取得状態・測定条件・識別子が一致しません")
    n = session["captured_samples"]
    if any(
        snapshot[name] != n
        for name in ("expected_samples", "captured_samples", "submitted_samples")
    ) or any(a.shape != (n,) or a.dtype != np.float32 or not np.isfinite(a).all() for a in (y, x)):
        raise ValueError("この比較に必要な有限float32の録音・励振を確認できません")

    # NPY・WAVのファイル指紋に加え、WAVに書いた実際の標本が正本と同じかも確認する。
    manifest = bundle.manifest
    hashes = {}
    waves = {"recording": y, "excitation": x}
    for entry in manifest["arrays"] + manifest["artifacts"]:
        path = raw_dir / entry["path"]
        digest = _sha256(path)
        if path.stat().st_size != entry["file_size"] or digest != entry["sha256"]:
            raise ValueError(f"{entry['path']} のサイズまたはSHA-256が不一致です")
        hashes[entry["path"]] = digest
    if Counter(entry["quantity"] for entry in manifest["artifacts"]) != Counter(waves.keys()):
        raise ValueError("録音・励振のWAVをそれぞれ1ファイル指定してください")
    for entry in manifest["artifacts"]:
        rate, wav = wavfile.read(raw_dir / entry["path"])
        expected = waves[entry["quantity"]]
        if (
            rate != recording.sample_rate_hz
            or wav.dtype != expected.dtype
            or wav.shape != expected.shape
            or wav.tobytes() != expected.tobytes()
        ):
            raise ValueError(f"{entry['path']} と対応する正本の標本が不一致です")
    generated = generate_excitation(recording.excitation.measurement_config)
    metadata = {
        "session_id": session["session_id"],
        "stream_id": snapshot["stream_id"],
        "raw_bundle_id": bundle.bundle_id,
        "raw_record_id": ref["record_id"],
        "wasapi_mode": settings["selection"]["wasapi_mode"],
        "sample_rate_hz": recording.sample_rate_hz,
        "session_sha256": _sha256(session_path),
        "manifest_sha256": _sha256(raw_dir / "manifest.json"),
        "verified_file_sha256": hashes,
        "wav_matches_saved_arrays_bitwise": True,
        "saved_excitation_matches_regeneration_bitwise": generated.tobytes() == x.tobytes(),
        "excitation_payload_sha256": hashlib.sha256(x.astype("<f4", copy=False)).hexdigest(),
        "recording_payload_sha256": hashlib.sha256(y.astype("<f4", copy=False)).hexdigest(),
        "playback_completed": snapshot["playback_completed"],
        "finished_callback_received": snapshot["finished_callback_received"],
        "stream_started": snapshot["stream_started"],
        "errors": snapshot["errors"],
        "reasons": snapshot["reasons"],
        "reported_input_latency_s": snapshot["reported_input_latency_s"],
        "reported_output_latency_s": snapshot["reported_output_latency_s"],
        "physical_clock_verified": snapshot["physical_clock_verified"],
        "callback_timing": _callback_timing(snapshot, recording.sample_rate_hz),
    }
    return y, x, metadata
