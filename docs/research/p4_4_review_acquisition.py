"""保存済みP4.4原録音の取得診断と、現在のcallbackコピー処理を確認する。

音声backendを開かず、原本を変更しない。API時刻の不連続を音声欠損に
読み替えない。再演は保存列を模擬入力へ渡す検査であり、元のドライバが
同じ列を返した経緯や、利用者PCで実行したソース版を証明するものではない。
"""

from __future__ import annotations

import argparse
import hashlib
import json
from collections import Counter
from dataclasses import asdict
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import numpy as np

import pyrir.acquisition
from pyrir._acquisition_callback import _CallbackState
from pyrir._acquisition_models import AcquisitionControl
from pyrir._audio_models import AudioTransport
from pyrir.loopback import _session_structure
from pyrir.storage import Recording, load_bundle

_FLAGS = (
    "input_underflow",
    "input_overflow",
    "output_underflow",
    "output_overflow",
    "priming_output",
)
_CODE_FILES = (
    "acquisition.py",
    "_acquisition_callback.py",
    "_acquisition_models.py",
    "loopback.py",
    "inverse.py",
    "convolution.py",
    "arrays.py",
    "_storage_models.py",
)


def _time_summary(callbacks: list[dict], sample_rate: float) -> dict:
    results = {}
    for key in ("input_buffer_adc_time", "output_buffer_dac_time", "current_time"):
        values = np.asarray([record[key] for record in callbacks], dtype=np.float64)
        if not np.isfinite(values).all():
            raise ValueError(
                "this review expects finite timestamps; missing values need separate review"
            )
        differences = np.diff(values)
        expected = np.asarray([record["frames"] for record in callbacks[:-1]]) / sample_rate
        results[key] = {
            "first_values": values[:6].tolist(),
            "first_steps_s": differences[:6].tolist(),
            "first_steps_ms_rounded": np.round(differences[:6] * 1000, 6).tolist(),
            "min_step_s": float(differences.min()),
            "max_step_s": float(differences.max()),
            "max_step_into_sequences": (
                np.flatnonzero(differences == differences.max()) + 1
            ).tolist(),
            # 観測API時刻の粗さを表示するだけで、音声標本をmsへ丸めない。
            "rounded_ms_step_histogram": dict(
                Counter(str(int(v)) for v in np.rint(differences * 1000))
            ),
            "negative_step_count": int(np.count_nonzero(differences < 0)),
            "discontinuities_vs_sample_period": int(
                np.count_nonzero(np.abs(differences - expected) > max(1 / sample_rate, 1e-9))
            ),
            "span_s": float(values[-1] - values[0]),
        }
    return results


def _counters(callbacks: list[dict], raw_length: int, output_length: int) -> tuple[list, dict]:
    errors = []
    frames_total = captured = submitted = 0
    for sequence, record in enumerate(callbacks):
        expected = {
            "sequence": sequence,
            "sample_offset": frames_total,
            "captured_offset": captured,
            "submitted_offset": submitted,
            "captured_frames": min(record["frames"], raw_length - captured),
            "submitted_frames": min(record["frames"], output_length - submitted),
        }
        for field, value in expected.items():
            if record[field] != value:
                errors.append(
                    {"row": sequence, "field": field, "expected": value, "actual": record[field]}
                )
        frames_total += record["frames"]
        captured += record["captured_frames"]
        submitted += record["submitted_frames"]
    return errors, {"frames": frames_total, "captured": captured, "submitted": submitted}


class _Stop(Exception):
    pass


class _Abort(Exception):
    pass


def _replay(raw: Recording, diagnostic: dict, trial: str) -> dict:
    """保存入力と実出力を、整数コピー処理の独立した比較対象にする。"""
    x, y = raw.excitation.samples, raw.samples
    state = _CallbackState(
        x,
        AudioTransport(**diagnostic["transport"]),
        raw.sample_rate_hz,
        len(diagnostic["callbacks"]) + 1,
        AcquisitionControl(),
    )
    state.backend = SimpleNamespace(CallbackStop=_Stop, CallbackAbort=_Abort)
    output, stops, aborts = [], [], []
    for record in diagnostic["callbacks"]:
        frames = record["frames"]
        indata = np.zeros((frames, state.transport.input_stream_channels), dtype=np.float32)
        start, count = record["captured_offset"], record["captured_frames"]
        # 最終callbackで保存対象外だった入力は、この検査内だけゼロを使う。
        # その領域は製品の所定長コピーの対象外で、原録音へ追加しない。
        indata[:count, state.transport.input_buffer_channel] = y[start : start + count]
        outdata = np.empty((frames, state.transport.output_stream_channels), dtype=np.float32)
        timing = SimpleNamespace(
            inputBufferAdcTime=record["input_buffer_adc_time"],
            outputBufferDacTime=record["output_buffer_dac_time"],
            currentTime=record["current_time"],
        )
        flags = SimpleNamespace(**{name: name in record["flags"] for name in _FLAGS})
        try:
            state(indata, outdata, frames, timing, flags)
        except _Stop:
            stops.append(record["sequence"])
        except _Abort:
            aborts.append(record["sequence"])
        output.append(outdata[:, state.transport.output_buffer_channel].copy())
    submitted = np.concatenate(output)
    recreated = json.loads(json.dumps([asdict(record) for record in state.callback_records()]))
    return {
        "trial": trial,
        "full_recording_bit_equal": state.recording.tobytes() == y.tobytes(),
        "submitted_prefix_bit_equal": submitted[: len(x)].tobytes() == x.tobytes(),
        "unused_output_tail_count": int(submitted.size - x.size),
        "unused_output_tail_all_zero": bool((submitted[len(x) :] == 0).all()),
        "callback_records_equal_original": recreated == diagnostic["callbacks"],
        "stop_sequences": stops,
        "abort_sequences": aborts,
        "termination": state.termination,
    }


def _trial(path: Path) -> tuple[dict, dict]:
    bundle = load_bundle(path)
    raw = next(value for value in bundle.roots if isinstance(value, Recording))
    diagnostic = json.loads(raw.acquisition["flags"]["pyrir_acquisition_v1"])
    callbacks = diagnostic["callbacks"]
    y, x, fs = raw.samples, raw.excitation.samples, raw.sample_rate_hz
    if diagnostic["outcome"] != "completed" or len(callbacks) < 2:
        raise ValueError("this review is scoped to completed acquisitions with multiple callbacks")
    errors, totals = _counters(callbacks, len(y), len(x))
    nonzero = np.flatnonzero(y != 0)
    leading = int(nonzero[0]) if nonzero.size else len(y)
    transitions = np.diff(np.r_[False, y == 0, False].astype(np.int8))
    starts, stops = np.flatnonzero(transitions == 1), np.flatnonzero(transitions == -1)
    adc = np.asarray([record["input_buffer_adc_time"] for record in callbacks])
    dac = np.asarray([record["output_buffer_dac_time"] for record in callbacks])
    reported_difference = (dac - adc) * fs
    start = datetime.fromisoformat(diagnostic["start_requested_at"].replace("Z", "+00:00"))
    finished = datetime.fromisoformat(diagnostic["finished_at"].replace("Z", "+00:00"))
    peak = float(np.max(np.abs(y)))
    report = {
        "trial": path.name,
        "bundle_id": bundle.bundle_id,
        "original_producer": bundle.manifest["producer"],
        "source_manifest_sha256": hashlib.sha256((path / "manifest.json").read_bytes()).hexdigest(),
        "array_sha256": {item["id"]: item["sha256"] for item in bundle.manifest["arrays"]},
        "raw_bytes_sha256": hashlib.sha256(memoryview(y)).hexdigest(),
        "excitation_bytes_sha256": hashlib.sha256(memoryview(x)).hexdigest(),
        "raw_dtype": str(y.dtype),
        "raw_samples": len(y),
        "finite": bool(np.isfinite(y).all()),
        "exact_zero_count": int(np.count_nonzero(y == 0)),
        "leading_zeros": leading,
        "leading_zero_bit_patterns": np.unique(y[:leading].view(np.uint32)).tolist(),
        "zero_runs_length_ge_2": [
            {"start": int(s), "length": int(t - s)}
            for s, t in zip(starts, stops, strict=True)
            if t - s >= 2
        ],
        "first_nonzero_values": y[leading : leading + 8].tolist(),
        "raw_peak_dbfs": None if peak == 0 else float(20 * np.log10(peak)),
        "quality": raw.quality,
        "diagnostic_summary": {
            key: value for key, value in diagnostic.items() if key not in ("callbacks", "inventory")
        },
        "inventory_fingerprint": diagnostic["inventory"]["catalog_fingerprint"],
        "callback_count": len(callbacks),
        "frame_count_histogram": dict(Counter(record["frames"] for record in callbacks)),
        "captured_count_histogram": dict(
            Counter(record["captured_frames"] for record in callbacks)
        ),
        "submitted_count_histogram": dict(
            Counter(record["submitted_frames"] for record in callbacks)
        ),
        "counter_errors": errors,
        "counter_sums": totals,
        "status_flags": dict(Counter(flag for record in callbacks for flag in record["flags"])),
        "timing_issues": dict(
            Counter(flag for record in callbacks for flag in record["timing_issues"])
        ),
        "timing": _time_summary(callbacks, fs),
        "dac_minus_adc_samples": {
            "min": float(reported_difference.min()),
            "max": float(reported_difference.max()),
            "median": float(np.median(reported_difference)),
        },
        "wall_duration_start_to_result_s": (finished - start).total_seconds(),
        # 故意に省いたWAVの警告は残し、実行環境の絶対パスは記録しない。
        "bundle_warnings": [
            dict(asdict(item), message=item.message.replace(str(path.parent), "<source>"))
            for item in bundle.warnings
        ],
    }
    return report, _replay(raw, diagnostic, path.name)


def review(source: Path) -> dict:
    session_bytes = (source / "session.json").read_bytes()
    session = json.loads(session_bytes)
    # 完全なresult配列がない抜粋なので、セッション全体loaderは呼ばない。
    # 先にtrial名の厳密形式を含む索引構造を検査してから、その子だけを読む。
    _session_structure(session)
    trials, replay = [], []
    for attempt in session["attempts"]:
        result, copied = _trial(source / attempt["trial_id"])
        trials.append(result)
        replay.append(copied)
    if not trials:
        raise ValueError("at least one completed trial is required")
    first, comparisons = trials[0], {}
    for key in (
        "inventory_fingerprint",
        "excitation_bytes_sha256",
        "frame_count_histogram",
        "captured_count_histogram",
        "submitted_count_histogram",
        "counter_sums",
        "leading_zeros",
        "timing_issues",
    ):
        comparisons[key + "_all_equal"] = all(trial[key] == first[key] for trial in trials)
    for key in (
        "selection",
        "config",
        "transport",
        "reported_sample_rate_hz",
        "reported_input_latency_s",
        "reported_output_latency_s",
    ):
        comparisons[key + "_all_equal"] = all(
            trial["diagnostic_summary"][key] == first["diagnostic_summary"][key] for trial in trials
        )
    package = Path(pyrir.acquisition.__file__).resolve().parent
    return {
        "source_session_sha256": hashlib.sha256(session_bytes).hexdigest(),
        "scope": "read-only raw bundle integrity, acquisition diagnostics and current Python callback copy replay; no hardware acquisition",
        "trials": trials,
        "cross_trial": comparisons,
        "current_code_offline_callback_replay": {
            "scope": "Saved raw blocks and callback metadata are fed to current _CallbackState. The unrecorded final input tail is zero only in this local fixture and never added to the original data. This does not reconstruct driver delivery or identify the original binary.",
            "results": replay,
        },
        "reviewed_current_source_sha256": {
            "src/pyrir/" + name: hashlib.sha256((package / name).read_bytes()).hexdigest()
            for name in _CODE_FILES
        },
        "interpretation_limits": [
            "No callback counter gap or status flag is not proof that no sample was lost/inserted before reaching the callback.",
            "ADC/DAC timestamp discontinuities are diagnostics, not proof of physical audio dropout; millisecond-rounded timestamp statistics do not alter sample values.",
            "This review cannot locate the one-sample relative shift at DAC, ADC, internal DSP or stream start; no hardware sample-counter reference is recorded.",
            "The current Python copy/index implementation is reviewed separately from the original capture; original_producer records the manifest metadata without inferring any missing source revision or dependency lock.",
            "Missing WAV artifacts in this deliberately reduced archive do not establish WAV creation failure in the original full session.",
        ],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="session.jsonと各trialの原保存があるフォルダー")
    parser.add_argument("output", type=Path, help="原本の外に作る新しい確認JSON")
    args = parser.parse_args()
    source, output = args.source.resolve(), args.output.resolve()
    if output == source or source in output.parents:
        parser.error("output must be outside the original source directory")
    if output.exists():
        parser.error("output already exists; choose a new path")
    report = review(source)
    with output.open("x", encoding="utf-8") as stream:
        json.dump(report, stream, ensure_ascii=False, allow_nan=False, indent=2)
        stream.write("\n")
    print(json.dumps({"trials": len(report["trials"]), "output": str(output)}, ensure_ascii=False))


if __name__ == "__main__":
    main()
