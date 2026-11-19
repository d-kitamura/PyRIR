"""既知の伝達ゲインを持つ6回の模擬測定を保存し、2水準の比較を予行する。

実行例: python docs/research/p6_1_rehearse_level_repeats.py new-rehearsal
--school-profile は前1秒・有音10秒・後4秒の学校で予定する収録長を使う。
実際の入出力機器へのアクセスは行わない。
"""

import argparse
import hashlib
import json
import math
from collections import Counter
from dataclasses import asdict, replace
from datetime import UTC, datetime, timedelta
from itertools import combinations
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import numpy as np
from p6_1_compare_level_repeats import compare_block

import pyrir.measurement as measurement
from pyrir.acquisition import AcquisitionResult, CallbackRecord
from pyrir.audio_devices import (
    AudioDeviceInfo,
    AudioInventory,
    AudioSelection,
    HostApiInfo,
    _transport,
)
from pyrir.config import MeasurementConfig
from pyrir.excitation import generate_excitation
from pyrir.storage import StoredExcitation

CONFIG = MeasurementConfig(pre_silence_s=0.5, sweep_duration_s=1, post_silence_s=0.5)
SCHOOL_CONFIG = MeasurementConfig(pre_silence_s=1, sweep_duration_s=10, post_silence_s=4)
DELAY_SAMPLES = 48
BASE_GAIN = 0.5
# 各行は（出力レベルdBFS、既知の伝達ゲインの基準からの差dB）。
# 同じラウンドの高水準には意図して+1 dBを加え、異なるラウンド間には差0・負も作る。
TRIALS = ((-36, 0), (-30, 1), (-36, -1), (-30, 0), (-36, 1), (-30, 2))
TOLERANCE_DB = 1e-3


def synthetic_interface(sample_rate):
    """同じPC・同じ模擬入出力を6回選んだという実験条件を明示する。"""
    host = HostApiInfo(
        index=0,
        name="Synthetic",
        device_indices=(0,),
        default_input_device=0,
        default_output_device=0,
    )
    device = AudioDeviceInfo(
        index=0,
        name="P6.1 synthetic duplex",
        host_api=0,
        host_api_name=host.name,
        max_input_channels=1,
        max_output_channels=1,
        default_sample_rate_hz=sample_rate,
        default_low_input_latency_s=0.01,
        default_high_input_latency_s=0.01,
        default_low_output_latency_s=0.01,
        default_high_output_latency_s=0.01,
    )
    inventory = AudioInventory(
        collected_at="2026-11-19T00:00:00Z",
        sounddevice_version="synthetic",
        portaudio_version=1,
        portaudio_version_text="synthetic",
        platform="synthetic",
        asio_requested=False,
        asio_available=False,
        hostapis=(host,),
        devices=(device,),
    )
    selection = AudioSelection(
        host_api=0,
        input_device=0,
        output_device=0,
        input_channel=1,
        output_channel=1,
        sample_rate_hz=sample_rate,
        clock_evidence="single simulated sample clock",
    )
    return inventory, selection


def create_session(path, level_dbfs, gain_db, run, *, config=CONFIG, setup=None, mode="measure"):
    """取得関数だけを模擬し、励振生成・逆設計・IR・診断・保存は製品APIで実行する。"""
    measurement_config = replace(config, output_level_dbfs=level_dbfs)
    output = StoredExcitation(generate_excitation(measurement_config), measurement_config)
    inventory, selection = synthetic_interface(config.sample_rate_hz)
    start = datetime(2026, 11, 19, tzinfo=UTC) + timedelta(minutes=run)
    simulated_gain = BASE_GAIN * 10 ** (gain_db / 20)

    def capture(excitation, inventory, selection, *, config, control, enable_asio):
        # 保存・逆処理で励振に使うfloat32をそのまま遅延し、最後にADC相当のfloat32に丸める。
        x = excitation.samples
        if np.any(x[-DELAY_SAMPLES:]):
            raise ValueError("synthetic delay would truncate nonzero response")
        y = np.zeros_like(x)
        y[DELAY_SAMPLES:] = simulated_gain * x[:-DELAY_SAMPLES].astype(np.float64)
        size = x.size
        duration = size / selection.sample_rate_hz
        return AcquisitionResult(
            excitation=excitation,
            inventory=inventory,
            selection=selection,
            config=config,
            transport=replace(
                _transport(inventory, selection),
                blocksize=config.blocksize,
                requested_latency=config.latency,
            ),
            outcome="completed",
            samples=y,
            submitted_samples=size,
            callback_frames=size,
            callbacks=(CallbackRecord(0, 0, size, 0, size, 0, size, 1, 1.02, 1.01),),
            errors=(),
            reasons=(),
            stream_id=f"synthetic-{uuid4()}",
            start_requested_at=start.isoformat().replace("+00:00", "Z"),
            finished_at=(start + timedelta(seconds=duration)).isoformat().replace("+00:00", "Z"),
            start_attempted=True,
            stream_started=True,
            playback_completed=True,
            finished_callback_received=True,
            effective_timeout_s=duration + 10,
            reported_sample_rate_hz=selection.sample_rate_hz,
            reported_input_latency_s=0.01,
            reported_output_latency_s=0.01,
        )

    if setup is None:
        setup = {"study": "P6.1 two-level rehearsal", "path": "fixed synthetic path"}
    with patch.object(measurement, "acquire", capture):
        result = measurement.run_measurement(
            path, output, inventory, selection, mode=mode, setup=setup
        )
    if result.status != "completed":
        raise RuntimeError(f"synthetic measurement failed: {result.to_dict()}")


def expected_pairs():
    """正負の向きと15組の網羅性を、ゲイン・試行順の表から独立に決める。"""
    pairs = {}
    for earlier, later in combinations(range(len(TRIALS)), 2):
        level_a, gain_a = TRIALS[earlier]
        level_b, gain_b = TRIALS[later]
        if level_a == level_b:
            group = "within_low" if level_a == -36 else "within_high"
            key = group, later + 1, earlier + 1
            expected = gain_b - gain_a
        elif level_a < level_b:
            key = "between", later + 1, earlier + 1
            expected = gain_b - gain_a
        else:
            key = "between", earlier + 1, later + 1
            expected = gain_a - gain_b
        pairs[key] = expected
    return pairs


def check_predictions(report, config, paths):
    """全組の符号・絶対値と、図に使う周波数点も既知の単一タップの振幅比と比較する。"""
    if report["status"] != "compared" or report["reasons"] or len(report["runs"]) != 6:
        raise ValueError(f"comparison not complete: {report['reasons']}")
    # セッションの原索引に由来する識別子・警告を照合する。予行記録には再実行で変わるUUIDを含めない。
    warning_codes = []
    peak_errors = []
    for row, path, (level, _) in zip(report["runs"], paths, TRIALS, strict=True):
        payload = (path / "session.json").read_bytes()
        original = json.loads(payload)
        for field in ("session_id", "stream_id", "warnings", "levels", "result_bundle"):
            if row[field] != original[field]:
                raise ValueError(f"{path.name}: {field} lost during comparison")
        if (
            row["level_dbfs"] != level
            or row["session_json_sha256"] != hashlib.sha256(payload).hexdigest()
            or row["peak_delay"]["integer_lag_samples"] != DELAY_SAMPLES
        ):
            raise ValueError(f"{path.name}: incorrect provenance or peak location")
        error = abs(row["peak_delay"]["lag_samples"] - DELAY_SAMPLES)
        if not math.isfinite(error) or error > 0.01:
            raise ValueError(f"{path.name}: incorrect fractional peak")
        peak_errors.append(error)
        warning_codes.append([w["code"] for w in original["warnings"]])
    # 短い条件では最後の0.5秒窓の先頭に48標本遅れの応答がはみ出す。原録音は全長を収録済み。
    if config == CONFIG and any(
        "recording_tail_without_reference" not in codes for codes in warning_codes
    ):
        raise ValueError("expected the saved tail-window warning in the short profile")
    expected = expected_pairs()
    evidence = []
    max_summary_error = max_display_error = 0.0
    for pair in report["pairs"]:
        key = (pair["group"], pair["minuend_run"], pair["subtrahend_run"])
        predicted = expected.pop(key)
        if pair["valid_bins"] != report["grid"]["total_bins"] or pair["excluded_bins"] != 0:
            raise ValueError("pure gain model lost in-band bins")
        if abs(pair["peak_difference_samples"]) > 0.02:
            raise ValueError(f"unexpected peak lag difference in pair {key}")
        errors = [
            abs(pair["signed_median_db"] - predicted),
            abs(pair["absolute_median_db"] - abs(predicted)),
            abs(pair["absolute_p95_db"] - abs(predicted)),
        ]
        # 表示格子でも全点が同じゲイン差になる。深いディップや雑音は今回のモデルに含めない。
        display_error = max(abs(value - predicted) for value in pair["display_signed_db"])
        if not all(math.isfinite(e) and e <= TOLERANCE_DB for e in [*errors, display_error]):
            raise ValueError(f"wrong signed or absolute frequency difference in pair {key}")
        max_summary_error = max(max_summary_error, *errors)
        max_display_error = max(max_display_error, display_error)
        evidence.append(
            {
                "group": key[0],
                "minuend_run": key[1],
                "subtrahend_run": key[2],
                "expected_db": predicted,
                "signed_median_db": pair["signed_median_db"],
                "absolute_median_db": pair["absolute_median_db"],
                "absolute_p95_db": pair["absolute_p95_db"],
            }
        )
    if expected:
        raise ValueError(f"missing expected pairs: {expected}")
    counts = Counter(row["group"] for row in evidence)
    for group, count in counts.items():
        members = [r for r in evidence if r["group"] == group]
        stored = report["groups"][group]
        if stored["pair_count"] != count:
            raise ValueError("wrong group count")
        for field in ("signed_median_db", "absolute_median_db", "absolute_p95_db"):
            values = [r[field] for r in members]
            if stored[field] != {"min": min(values), "max": max(values)}:
                raise ValueError(f"wrong group summary: {group}, {field}")
    return {
        "scope": "synthetic saved-session rehearsal; six known gains, no hardware",
        "measurement_template": {
            k: v for k, v in asdict(config).items() if k != "output_level_dbfs"
        },
        "delay_samples": DELAY_SAMPLES,
        "reference_gain": BASE_GAIN,
        "trial_levels_dbfs": [t[0] for t in TRIALS],
        "gain_offsets_db": [t[1] for t in TRIALS],
        "warning_codes_by_run": warning_codes,
        "maximum_peak_error_samples": max(peak_errors),
        "frequency_bins": report["grid"]["total_bins"],
        "pair_counts": dict(counts),
        "pairs": evidence,
        "tolerance_db": TOLERANCE_DB,
        "maximum_summary_error_db": max_summary_error,
        "maximum_display_error_db": max_display_error,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="新しく作る予行フォルダー")
    parser.add_argument("--school-profile", action="store_true", help="15秒の収録条件を使う")
    args = parser.parse_args()

    config = SCHOOL_CONFIG if args.school_profile else CONFIG
    args.output.mkdir()
    paths = []
    for run, (level, gain) in enumerate(TRIALS, 1):
        path = args.output / f"{run:02d}"
        create_session(path, level, gain, run, config=config)
        paths.append(path)
    report = compare_block("Synthetic rehearsal of two excitation levels", paths)
    with (args.output / "comparison.json").open("x", encoding="utf-8") as target:
        target.write(json.dumps(report, ensure_ascii=False, allow_nan=False, indent=2) + "\n")
    evidence = check_predictions(report, config, paths)
    with (args.output / "rehearsal.json").open("x", encoding="utf-8") as target:
        target.write(json.dumps(evidence, ensure_ascii=False, allow_nan=False, indent=2) + "\n")
    print(args.output / "rehearsal.json")


if __name__ == "__main__":
    main()
