"""P5.2の原録音診断を独立な有限和・合成反例・旧保存物で確認する。

音声機器を開かず、逆フィルタ・IRも再計算しない。保存済み取得の再使用は
新たな音響測定ではない。末尾の静かさを収録完了の証明にしない反例も残す。
"""

import argparse
import hashlib
import json
import math
import platform
import subprocess
import sys
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

import numpy as np
import scipy
from p4_4_replay_loopback import folder_hashes, restore_capture, same_bits

import pyrir.measurement as measurement
from pyrir._storage_models import unknown_acquisition
from pyrir.config import MeasurementConfig
from pyrir.excitation import generate_excitation
from pyrir.quality import assess_recording_quality, validate_quality_report
from pyrir.storage import Recording, StoredExcitation, load_bundle


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def finite_sum_stats(values):
    """小さい有限値の独立参照。製品の尺度付き平均・RMSを呼び出さない。"""
    values = values.astype(np.float64)
    return {
        "count": values.size,
        "mean_fs": math.fsum(float(v) for v in values) / values.size,
        "rms_fs": math.sqrt(math.fsum(float(v) * float(v) for v in values) / values.size),
        "peak_fs": float(np.max(abs(values))),
    }


def check_window(window, values, start, stop):
    expected = finite_sum_stats(values[start:stop])
    assert window["state"] == "available"
    assert (window["start_sample"], window["stop_sample"]) == (start, stop)
    assert window["levels"]["sample_count"] == expected["count"]
    assert window["levels"]["peak_fs"] == expected["peak_fs"]
    assert math.isclose(
        window["mean_fs"], expected["mean_fs"], rel_tol=1e-12, abs_tol=1e-12 * expected["peak_fs"]
    )
    assert math.isclose(window["levels"]["rms_fs"], expected["rms_fs"], rel_tol=1e-12, abs_tol=0)
    return dict(
        expected,
        mean_difference_fs=window["mean_fs"] - expected["mean_fs"],
        rms_difference_fs=window["levels"]["rms_fs"] - expected["rms_fs"],
    )


def check_events(report, samples, threshold, inclusive):
    """閾値を元dtypeへ丸めた後、Pythonの逐次走査で件数・連続長を照合する。"""
    boundary = float(samples.dtype.type(threshold))
    hits = [abs(float(v)) >= boundary if inclusive else abs(float(v)) > boundary for v in samples]
    count, longest, current, first = 0, 0, 0, None
    for index, hit in enumerate(hits):
        if hit:
            count += 1
            current += 1
            longest = max(longest, current)
            if first is None:
                first = index
        else:
            current = 0
    expected = {
        "count": count,
        "longest_run": longest,
        "first_index": first,
        "first_sign": None if first is None else "positive" if samples[first] > 0 else "negative",
    }
    assert report["state"] == "available"
    assert report["threshold_fs"] == boundary and report["comparison_dtype"] == str(samples.dtype)
    assert report["inclusive"] == inclusive
    assert all(report[key] == value for key, value in expected.items())
    return expected


def checked_report(recording):
    before = {
        name: None if getattr(recording, name) is None else getattr(recording, name).tobytes()
        for name in ("samples", "acquired_samples")
    }
    acquisition, quality = deepcopy(recording.acquisition), deepcopy(recording.quality)
    report = assess_recording_quality(recording)
    # JSON-safeの実出力をvalidatorへ戻す。Infinity/NaNを許容した保存はしない。
    validate_quality_report(json.loads(json.dumps(report, allow_nan=False)), recording)
    assert recording.acquisition == acquisition and recording.quality == quality
    assert before == {
        name: None if getattr(recording, name) is None else getattr(recording, name).tobytes()
        for name in before
    }
    assert not {"passed", "valid", "measurement_valid", "tail_complete", "snr"} & report.keys()
    assert not {"input_clipping_candidate", "zero_input_signal"} & {
        w["code"] for w in report["warnings"]
    }
    return report


def synthetic_excitation(**changes):
    config = MeasurementConfig(
        sample_rate_hz=1024,
        start_frequency_hz=16,
        stop_frequency_hz=450,
        passband_start_hz=32,
        passband_stop_hz=400,
        sweep_duration_s=1,
        pre_silence_s=1,
        post_silence_s=1,
        fade_in_s=1 / 128,
        fade_out_s=1 / 128,
    )
    config = replace(config, **changes)
    return StoredExcitation(generate_excitation(config), config)


def synthetic_recording(excitation, values, *, partial=False):
    acquisition = unknown_acquisition()
    acquisition.update(
        status="invalid" if partial else "valid",
        completion="partial" if partial else "complete",
        expected_samples=excitation.samples.size,
        source_dtype=values.dtype.str,
        encoding="float32_fs",
        reasons=["synthetic partial capture"] if partial else [],
    )
    return Recording(
        values, excitation.measurement_config.sample_rate_hz, excitation, acquisition=acquisition
    )


def model_cases():
    excitation = synthetic_excitation()
    n = excitation.samples.size
    background = np.resize(np.array([-0.001, 0.001], dtype=np.float32), n)
    base = np.float32(0.25) * excitation.samples + background
    cases = {}

    def add(name, values, *, source=excitation, partial=False):
        cases[name] = checked_report(synthetic_recording(source, values, partial=partial))
        return cases[name]

    quiet = add("stationary_background", base)
    assert quiet["tail"]["state"] == "evaluated" and quiet["tail"]["elevated"] is False
    raised = base.copy()
    raised[-512:] = 2 * background[-512:]
    noisy = add("background_change_without_reverberation", raised)
    assert noisy["tail"]["rms_ratio"] == 2 and noisy["tail"]["elevated"] is True
    assert "recording_tail_level_elevated" in {w["code"] for w in noisy["warnings"]}
    dc = add("constant_dc", np.full(n, 0.002, dtype=np.float32))
    assert dc["dc"]["candidate"] is True and dc["tail"]["elevated"] is False
    for name, pre_amplitude, tail_amplitude, state in (
        ("zero_reference", 0, 0.001, "zero_reference"),
        ("both_zero", 0, 0, "both_zero"),
        ("zero_tail", 0.001, 0, "zero_tail"),
    ):
        values = np.zeros(n, dtype=np.float32)
        values[:512] = pre_amplitude
        values[-512:] = tail_amplitude
        result = add(name, values)
        assert result["tail"]["state"] == state
        assert result["tail"]["level_difference_db"] is None
    clip = np.zeros(n, dtype=np.float32)
    boundary = np.float32(10 ** (-0.1 / 20))
    clip[10:13] = [-1.2, 1.05, boundary]
    clip[14], clip[15] = 1, np.nextafter(boundary, np.float32(0))
    clipped = add("clipping_and_over_range", clip)
    assert check_events(clipped["clipping"], clip, 10 ** (-0.1 / 20), True) == {
        "count": 4,
        "longest_run": 3,
        "first_index": 10,
        "first_sign": "negative",
    }
    assert check_events(clipped["over_range"], clip, 1, False) == {
        "count": 2,
        "longest_run": 2,
        "first_index": 10,
        "first_sign": "negative",
    }
    for name, settings, unavailable in (
        ("short_pre", {"pre_silence_s": 0.25}, "pre"),
        ("short_post", {"post_silence_s": 0.25}, "tail"),
    ):
        source = synthetic_excitation(**settings)
        result = add(name, np.zeros(source.samples.size, dtype=np.float32), source=source)
        assert result["windows"][unavailable]["state"] == "unavailable"
        assert result["windows"]["tail" if unavailable == "pre" else "pre"]["state"] == "available"
        assert result["tail"]["state"] == "unavailable"
    partial = add("partial_recording", base[:-1], partial=True)
    assert all(w["state"] == "unavailable" for w in partial["windows"].values())
    assert (
        partial["acquisition"]["status"] == "invalid"
        and partial["clipping"]["state"] == "available"
    )
    actual_x = excitation.samples.copy()
    actual_x[0] = np.float32(1e-6)
    altered = StoredExcitation(actual_x, excitation.measurement_config)
    nonzero = add("planned_pre_is_not_zero", base, source=altered)
    assert "planned_pre_window_not_zero" in nonzero["windows"]["pre"]["reasons"]

    # h_A=.25δ[n], h_B=.25δ[n]+.5δ[n-(N+1)]という異なる系を作る。
    # 同じ入力xと背景成分に対し、[0,N)の観測は完全に同一だが、その後は異なる。
    delay = n + 1
    a = np.resize(background, n + delay)
    a[:n] += np.float32(0.25) * excitation.samples
    b = a.copy()
    b[delay:] += np.float32(0.5) * excitation.samples
    assert same_bits(a[:n], b[:n]) and same_bits(a[:n], base)
    observed_b = checked_report(synthetic_recording(excitation, b[:n]))
    assert observed_b == quiet
    late_difference = b[n:].astype(np.float64) - a[n:].astype(np.float64)
    late_energy = math.fsum(float(v) ** 2 for v in late_difference)
    assert late_energy > 0
    return {
        "scope": "Declared synthetic acquisitions; not physical measurements or SNR certification.",
        "cases": cases,
        "unobserved_echo_counterexample": {
            "recorded_samples": n,
            "sample_rate_hz": 1024,
            "late_echo_delay_samples": delay,
            "late_echo_gain": 0.5,
            "observed_samples_bit_equal": True,
            "quality_reports_equal": True,
            "tail_rms_ratio": quiet["tail"]["rms_ratio"],
            "tail_elevated": quiet["tail"]["elevated"],
            "modeled_unobserved_difference_energy": late_energy,
            "interpretation": "Identical measured data cannot identify this later echo. No tail-completion or SNR conclusion is available.",
        },
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("capture", type=Path, help="P4.3初回原bundle")
    parser.add_argument("old_session", type=Path, help="変更しないP5.1 schema1.0.0 session")
    parser.add_argument("destination", type=Path, help="新規の研究出力フォルダー")
    args = parser.parse_args()
    if args.destination.exists() or any(
        args.destination.resolve().is_relative_to(p.resolve())
        for p in (args.capture, args.old_session)
    ):
        raise ValueError("destination must be new and outside source folders")
    original_hashes = {
        "capture": folder_hashes(args.capture),
        "old_session": folder_hashes(args.old_session),
    }
    source_files = [
        Path("src/pyrir") / name
        for name in ("quality.py", "measurement.py", "_measurement_session.py", "levels.py")
    ]
    code_hashes = {str(path): digest(path) for path in source_files}
    bundle = load_bundle(args.capture)
    original, capture, diagnostic = restore_capture(bundle)
    assert not bundle.warnings
    report = checked_report(original)
    assert report["definitions"]["window_samples"] == 24000
    assert report["leading_zero_samples"] == 1024
    references = {
        "pre": check_window(report["windows"]["pre"], original.samples, 0, 24000),
        "tail": check_window(report["windows"]["tail"], original.samples, 696000, 720000),
    }
    for key, threshold, inclusive in (
        ("clipping", 10 ** (-0.1 / 20), True),
        ("over_range", 1, False),
    ):
        assert check_events(report[key], original.samples, threshold, inclusive)["count"] == 0
    skipped = finite_sum_stats(original.samples[1024:24000])
    assert skipped["rms_fs"] != report["windows"]["pre"]["levels"]["rms_fs"]
    bound = replace(
        original, samples=original.samples.astype(np.float64), acquired_samples=original.samples
    )
    selected = checked_report(bound)
    assert selected["source"] == {"field": "acquired_samples", "dtype": "float32"}
    assert selected["windows"] == report["windows"] and selected["clipping"] == report["clipping"]
    old_index = measurement.load_measurement_session(args.old_session)
    assert old_index["schema_version"] == "1.0.0" and "quality_diagnostics" not in old_index
    models = model_cases()
    args.destination.mkdir()
    provenance = next(
        item["provenance"] for item in bundle.manifest["records"] if item["kind"] == "excitation"
    )
    calls = []

    def replay(excitation, inventory, selection, *, config, control, enable_asio):
        assert same_bits(excitation.samples, capture.excitation.samples)
        assert (
            inventory == capture.inventory
            and selection == capture.selection
            and config == capture.config
        )
        assert enable_asio and not control.cancel_requested
        calls.append("archived_acquisition")
        return capture

    def forbidden(*args, **kwargs):
        raise AssertionError("P5.2 quality verification must not recalculate inverse or IR")

    with (
        patch.object(measurement, "acquire", replay),
        patch.object(measurement, "design_inverse", forbidden),
        patch.object(measurement, "estimate_impulse_response", forbidden),
    ):
        result = measurement.run_measurement(
            args.destination / "new-session",
            capture.excitation,
            capture.inventory,
            capture.selection,
            mode="level_check",
            setup={"study": "P5.2 offline reuse of P4.3 electrical recording"},
            acquisition_config=capture.config,
            enable_asio=True,
            wav=False,
            excitation_provenance=provenance,
        )
    assert (
        result.status == "completed"
        and result.response is None
        and calls == ["archived_acquisition"]
    )
    index = measurement.load_measurement_session(result.path)
    assert index["schema_version"] == "1.1.0" and index["quality_diagnostics"] == report
    assert not index.get("bundle_warnings")
    raw = load_bundle(result.path / "raw")
    saved = next(value for value in raw.records.values() if isinstance(value, Recording))
    assert same_bits(saved.samples, original.samples)
    assert same_bits(saved.excitation.samples, original.excitation.samples)
    assert json.loads(saved.acquisition["flags"]["pyrir_acquisition_v1"]) == diagnostic
    assert saved.quality == original.quality
    assert "sounddevice" not in sys.modules
    assert original_hashes == {
        "capture": folder_hashes(args.capture),
        "old_session": folder_hashes(args.old_session),
    }
    summary = {
        "format": "pyrir-p5-2-quality-study",
        "scope": "Offline quality checks only; no new audio, inverse design or IR recomputation; fixed engineering thresholds, no SNR or physical tail-completion certification.",
        "script_sha256": digest(Path(__file__)),
        "capture_reconstruction_script_sha256": digest(
            Path(__file__).with_name("p4_4_replay_loopback.py")
        ),
        "implementation_base_revision": subprocess.check_output(
            ["git", "rev-parse", "HEAD"], text=True
        ).strip(),
        "implementation_file_sha256": code_hashes,
        "implementation_files_unchanged_during_study": code_hashes
        == {str(path): digest(path) for path in source_files},
        "environment": {
            "platform": platform.platform(),
            "python": platform.python_version(),
            "numpy": np.__version__,
            "scipy": scipy.__version__,
        },
        "source_bundle_id": bundle.bundle_id,
        "source_file_sha256": original_hashes,
        "source_files_unchanged": True,
        "raw_quality_report": report,
        "independent_window_references": references,
        "pre_if_startup_zeros_were_incorrectly_removed": skipped,
        "acquired_samples_preferred_over_analysis_samples": True,
        "models": models,
        "old_session": {
            "schema_version": old_index["schema_version"],
            "status": old_index["status"],
            "no_fabricated_quality_report": True,
        },
        "new_session": {
            "schema_version": index["schema_version"],
            "status": index["status"],
            "quality_matches_independent_assessment": True,
            "raw_bits_and_diagnostics_preserved": True,
            "acquisition_quality_unchanged": True,
            "calls": calls,
            "warnings": index["warnings"],
            "loader_warnings": index.get("bundle_warnings", []),
        },
        "sounddevice_not_imported": "sounddevice" not in sys.modules,
    }
    (args.destination / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8"
    )
    print(
        json.dumps(
            {
                "original_pre_rms_fs": references["pre"]["rms_fs"],
                "original_tail_rms_fs": references["tail"]["rms_fs"],
                "synthetic_cases": len(models["cases"]),
                "new_session_status": result.status,
                "source_files_unchanged": True,
                "implementation_files_unchanged": summary[
                    "implementation_files_unchanged_during_study"
                ],
            }
        )
    )


if __name__ == "__main__":
    main()
