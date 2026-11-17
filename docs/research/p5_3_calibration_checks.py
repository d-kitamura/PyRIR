"""保存校正を明示選択するP5.3を、既知整数FIRと独立な時刻計算で確認する。

acquireだけを合成の取得結果へ置換する。独立stream識別子はモデル上の宣言で、
実機の開閉や開始同期を検証した意味ではない。原IRを移動・補間しない。
"""

import argparse
import hashlib
import json
import platform
import subprocess
import sys
from dataclasses import asdict, replace
from datetime import UTC, datetime, timedelta
from fractions import Fraction
from pathlib import Path
from unittest.mock import patch

import numpy as np
import scipy
from scipy.io import wavfile

import pyrir.loopback as loopback
import pyrir.measurement as measurement
from pyrir._acquisition_models import AcquisitionResult, CallbackRecord
from pyrir._audio_models import AudioDeviceInfo, HostApiInfo
from pyrir.audio_devices import AudioInventory, AudioSelection, _transport
from pyrir.config import DelayConfig, MeasurementConfig
from pyrir.correction import DelayCorrection
from pyrir.excitation import generate_excitation
from pyrir.inverse import ImpulseResponse
from pyrir.storage import Recording, StoredExcitation, load_bundle

_DELAY_TOLERANCE_SAMPLES = 1e-3


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def folder_hashes(path):
    return {str(p.relative_to(path)): digest(p) for p in sorted(path.rglob("*")) if p.is_file()}


def same_bits(a, b):
    return a.dtype == b.dtype and a.shape == b.shape and a.tobytes() == b.tobytes()


def apparatus():
    config = MeasurementConfig(
        sample_rate_hz=1024,
        start_frequency_hz=32,
        stop_frequency_hz=450,
        passband_start_hz=64,
        passband_stop_hz=400,
        sweep_duration_s=0.25,
        pre_silence_s=0.5,
        post_silence_s=1,
        fade_in_s=2 / 1024,
        fade_out_s=2 / 1024,
    )
    excitation = StoredExcitation(generate_excitation(config), config)
    inventory = AudioInventory(
        collected_at="2026-11-17T00:00:00Z",
        sounddevice_version="synthetic",
        portaudio_version=1,
        portaudio_version_text="synthetic",
        platform="synthetic",
        asio_requested=True,
        asio_available=True,
        hostapis=(
            HostApiInfo(
                index=0,
                name="ASIO",
                device_indices=(0,),
                default_input_device=0,
                default_output_device=0,
            ),
        ),
        devices=(
            AudioDeviceInfo(
                index=0,
                name="synthetic common-clock interface",
                host_api=0,
                host_api_name="ASIO",
                max_input_channels=1,
                max_output_channels=1,
                default_sample_rate_hz=1024,
                default_low_input_latency_s=0.01,
                default_high_input_latency_s=0.1,
                default_low_output_latency_s=0.01,
                default_high_output_latency_s=0.1,
            ),
        ),
    )
    selected_audio = AudioSelection(
        host_api=0,
        input_device=0,
        output_device=0,
        input_channel=1,
        output_channel=1,
        sample_rate_hz=1024,
        clock_evidence="synthetic common-clock declaration, not physical evidence",
    )
    setup = loopback.LoopbackSetup(
        driver="synthetic driver",
        driver_version="1",
        driver_buffer="synthetic 64 samples",
        input_mode="synthetic line",
        input_gain="0 dB",
        output_gain="0 dB",
        dsp="off",
        connection_id="synthetic connection; not a real attachment",
    )
    return excitation, inventory, selected_audio, setup


def capture_factory(delays, prefix, *, reported_input_latency=0.01, reused_stream=None):
    """y[n]=.5*x[n-d]を添字だけで作る。補間・推定器から正解を作らない。"""
    captures = []

    def acquire(excitation, inventory, selection, *, config, control, enable_asio):
        index = len(captures)
        assert index < len(delays) and not control.cancel_requested and enable_asio
        delay = delays[index]
        y = np.zeros_like(excitation.samples)
        if delay is not None:
            y[delay:] = np.float32(0.5) * excitation.samples[:-delay]
        n = y.size
        start = datetime(2026, 11, 17, tzinfo=UTC) + timedelta(seconds=3 * index)
        result = AcquisitionResult(
            excitation=StoredExcitation(excitation.samples, excitation.measurement_config),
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
            submitted_samples=n,
            callback_frames=n,
            callbacks=(
                CallbackRecord(
                    0, 0, n, 0, n, 0, n, 3.0 * index, 3.0 * index + 0.02, 3.0 * index + 0.01
                ),
            ),
            errors=(),
            reasons=(),
            stream_id=reused_stream or f"{prefix}-{index + 1}",
            start_requested_at=start.isoformat().replace("+00:00", "Z"),
            finished_at=(start + timedelta(seconds=n / selection.sample_rate_hz))
            .isoformat()
            .replace("+00:00", "Z"),
            start_attempted=True,
            stream_started=True,
            playback_completed=True,
            finished_callback_received=True,
            effective_timeout_s=n / selection.sample_rate_hz + 10,
            reported_sample_rate_hz=selection.sample_rate_hz,
            reported_input_latency_s=reported_input_latency,
            reported_output_latency_s=0.02,
        )
        captures.append(result)
        return result

    return acquire, captures


def expect_rejected(call):
    try:
        call()
    except (ValueError, TypeError, OSError, MemoryError) as error:
        return {"rejected": True, "error_type": type(error).__name__, "message": str(error)}
    raise AssertionError("invalid selection/request was accepted")


def forbid_design(*args, **kwargs):
    raise AssertionError("a selected saved inverse must not be redesigned")


def exercise_measurement(
    destination,
    apparatus_values,
    selected,
    *,
    name,
    delay,
    setup,
    expected_applied,
    wav=False,
    **capture_options,
):
    excitation, inventory, audio_selection, _ = apparatus_values
    fake, captures = capture_factory([delay], name, **capture_options)
    with (
        patch.object(measurement, "acquire", fake),
        patch.object(measurement, "design_inverse", forbid_design),
    ):
        result = measurement.run_measurement(
            destination / name,
            excitation,
            inventory,
            audio_selection,
            setup=setup.to_dict(),
            calibration_selection=selected,
            enable_asio=True,
            wav=wav,
        )
    assert len(captures) == 1 and result.response is not None
    index = measurement.load_measurement_session(result.path)
    assert index["schema_version"] == "1.2.0" and not index.get("bundle_warnings")
    final = load_bundle(result.path / "result")
    response = final.records[result.response_record_id]
    assert isinstance(response, ImpulseResponse)
    saved_design = selected.calibration.trials[0].estimate.source.design
    assert same_bits(response.design.coefficients, saved_design.coefficients)
    assert same_bits(response.recording, captures[0].samples.astype(np.float64))
    assert same_bits(response.samples, result.response.samples)
    raw = load_bundle(result.path / "raw")
    raw_record = next(v for v in raw.records.values() if isinstance(v, Recording))
    assert same_bits(raw_record.samples, captures[0].samples)
    assert raw_record.acquisition["status"] == "valid"
    assert index["calibration_selection"]["source_bundle_id"] == selected.source.bundle_id
    assert index["calibration_selection"]["record_id"] == selected.record_id
    delayed = load_bundle(result.path / "delay-analysis")
    analysis = index["delay_analysis"]
    assert analysis == result.delay_analysis
    ids = analysis["record_ids"]
    imported = delayed.records[ids["calibration"]]
    assert (
        imported.calibration_id == selected.calibration.calibration_id
        and imported.version == selected.calibration.version
    )
    assert len(imported.trials) == 5
    assert same_bits(delayed.records[ids["response"]].samples, response.samples)
    for identifier in selected.source.arrays:
        assert same_bits(delayed.arrays[identifier], selected.source.arrays[identifier])
    row = {
        "status": result.status,
        "acquisition_status": raw_record.acquisition["status"],
        "analysis": analysis,
        "capture_count": len(captures),
        "saved_q_bit_match": True,
        "raw_and_full_ir_preserved": True,
        "all_selected_source_arrays_preserved": True,
        "ir_samples": response.samples.size,
        "ir_offset_samples": response.offset_samples,
    }
    if expected_applied:
        assert result.status == "completed" and analysis["status"] == "applied"
        correction = delayed.records[ids["correction"]]
        assert isinstance(correction, DelayCorrection)
        assert same_bits(correction.samples, response.samples)
        assert same_bits(correction.view.source.samples, response.samples)
        estimate = correction.estimate.lag_samples
        reference = correction.calibration.median_samples
        expected_residual = delay - 12
        assert abs(estimate - delay) <= _DELAY_TOLERANCE_SAMPLES
        assert abs(reference - 12) <= _DELAY_TOLERANCE_SAMPLES
        assert (
            abs(correction.residual_delay_samples - expected_residual) <= _DELAY_TOLERANCE_SAMPLES
        )
        assert correction.residual_delay_samples == estimate - reference
        # fs=1024では未補正標本時刻は厳密な二進有理数。保存参照値との差を
        # Fractionで一度正確に計算してfloat64へ丸め、NumPyの時間列と照合する。
        reference_seconds = Fraction.from_float(correction.calibration.delay_s)
        expected_times = np.array(
            [
                float(Fraction(i - response.offset_samples, 1024) - reference_seconds)
                for i in range(response.samples.size)
            ]
        )
        assert same_bits(correction.times_s, expected_times)
        assert correction.context.restart_verified is False
        row.update(
            oracle_total_samples=delay,
            oracle_reference_samples=12,
            oracle_residual_samples=expected_residual,
            total_error_samples=estimate - delay,
            reference_error_samples=reference - 12,
            residual_error_samples=correction.residual_delay_samples - expected_residual,
            fraction_time_coordinates_bit_match=True,
            correction_samples_unmodified=True,
        )
        if wav:
            artifacts = [a for a in final.artifacts if a["source_id"] == result.response_record_id]
            assert len(artifacts) == 1 and artifacts[0]["quantity"] == "full_ir"
            fs, values = wavfile.read(final.path / artifacts[0]["path"])
            assert fs == 1024 and same_bits(values, response.samples.astype(np.float32))
            assert artifacts[0]["parameters"]["waveform_delay_correction_applied"] is False
            row["single_uncorrected_full_ir_wav_bit_match"] = True
    else:
        assert result.status == "failed" and analysis["status"] == "unavailable"
        assert ids["correction"] is None and ids["failure"] is not None
        row["failure_retains_normal_ir"] = True
    return row


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path, help="new research directory")
    args = parser.parse_args()
    args.destination.mkdir(parents=True, exist_ok=False)
    sources = [
        Path("src/pyrir") / name
        for name in (
            "_measurement_calibration.py",
            "measurement.py",
            "_measurement_session.py",
            "_loopback_context.py",
            "calibration.py",
            "correction.py",
            "delay.py",
            "inverse.py",
        )
    ]
    code_hashes = {str(path): digest(path) for path in sources}
    values = apparatus()
    excitation, inventory, audio_selection, setup = values
    fake, captures = capture_factory([12] * 5, "loopback")
    with patch.object(loopback, "acquire", fake):
        calibration_run = loopback.run_loopback(
            args.destination / "calibration",
            excitation,
            inventory,
            audio_selection,
            setup=setup,
            enable_asio=True,
            wav=False,
        )
    assert calibration_run.status == "completed" and calibration_run.calibration.stable
    assert len(captures) == len({capture.stream_id for capture in captures}) == 5
    source_path = calibration_run.calibration_bundle_path
    source_hashes = folder_hashes(args.destination / "calibration")
    selected = measurement.load_measurement_calibration(
        source_path,
        calibration_run.calibration_record_id,
        continue_block_id=calibration_run.block_id,
    )
    cases = {}
    changed_path = replace(
        setup, input_mode="synthetic microphone path", input_gain="synthetic changed gain"
    )
    cases["positive_path_difference"] = exercise_measurement(
        args.destination,
        values,
        selected,
        name="positive",
        delay=27,
        setup=changed_path,
        expected_applied=True,
        wav=True,
    )
    assert (
        "path_difference_reference_only"
        in cases["positive_path_difference"]["analysis"]["compatibility"]["notices"]
    )
    cases["negative_difference"] = exercise_measurement(
        args.destination,
        values,
        selected,
        name="negative",
        delay=7,
        setup=setup,
        expected_applied=True,
    )
    assert cases["negative_difference"]["analysis"]["residual_delay_samples"] < 0
    cases["dynamic_latency_mismatch"] = exercise_measurement(
        args.destination,
        values,
        selected,
        name="dynamic-latency",
        delay=27,
        setup=setup,
        expected_applied=False,
        reported_input_latency=0.012,
    )
    assert (
        "configuration_mismatch"
        in cases["dynamic_latency_mismatch"]["analysis"]["compatibility"]["reasons"]
    )
    cases["reused_stream_id"] = exercise_measurement(
        args.destination,
        values,
        selected,
        name="reused-stream",
        delay=27,
        setup=setup,
        expected_applied=False,
        reused_stream=captures[0].stream_id,
    )
    assert (
        "acoustic_stream_reuses_loopback"
        in cases["reused_stream_id"]["analysis"]["compatibility"]["reasons"]
    )
    cases["unresolved_peak"] = exercise_measurement(
        args.destination,
        values,
        selected,
        name="unresolved",
        delay=None,
        setup=setup,
        expected_applied=False,
    )
    assert cases["unresolved_peak"]["analysis"]["estimate"]["status"] != "success"
    rejections = {}
    rejections["missing_block"] = expect_rejected(
        lambda: measurement.load_measurement_calibration(
            source_path, selected.record_id, continue_block_id=""
        )
    )
    rejections["wrong_block"] = expect_rejected(
        lambda: measurement.load_measurement_calibration(
            source_path, selected.record_id, continue_block_id="other-block"
        )
    )
    rejections["wrong_record"] = expect_rejected(
        lambda: measurement.load_measurement_calibration(
            source_path, "missing-record", continue_block_id=calibration_run.block_id
        )
    )
    other_id = next(
        key for key, value in selected.source.records.items() if isinstance(value, StoredExcitation)
    )
    rejections["wrong_record_kind"] = expect_rejected(
        lambda: measurement.load_measurement_calibration(
            source_path, other_id, continue_block_id=calibration_run.block_id
        )
    )
    fake, rejected_captures = capture_factory([27], "must-not-start")
    changed_x = excitation.samples.copy()
    nonzero = int(np.flatnonzero(changed_x)[0])
    changed_x[nonzero] = np.nextafter(changed_x[nonzero], np.float32(np.inf))
    with (
        patch.object(measurement, "acquire", fake),
        patch.object(measurement, "design_inverse", forbid_design),
    ):
        for name, changes in (
            ("missing_current_setup", {"setup": None}),
            (
                "static_driver_version",
                {"setup": replace(setup, driver_version="different").to_dict()},
            ),
            (
                "different_connection",
                {"setup": replace(setup, connection_id="different").to_dict()},
            ),
            (
                "different_actual_excitation",
                {"excitation": StoredExcitation(changed_x, excitation.measurement_config)},
            ),
            (
                "delay_without_selection",
                {"calibration_selection": None, "delay_config": DelayConfig()},
            ),
        ):
            keywords = {
                "setup": setup.to_dict(),
                "calibration_selection": selected,
                "enable_asio": True,
                "wav": False,
            }
            keywords.update(changes)
            current_x = keywords.pop("excitation", excitation)
            rejections[name] = expect_rejected(
                lambda name=name, current_x=current_x, keywords=keywords: (
                    measurement.run_measurement(
                        args.destination / name, current_x, inventory, audio_selection, **keywords
                    )
                )
            )
    assert rejected_captures == []
    fake, unstable_captures = capture_factory([12, 13, 12, 12, 12], "unstable-loopback")
    with patch.object(loopback, "acquire", fake):
        unstable = loopback.run_loopback(
            args.destination / "unstable-calibration",
            excitation,
            inventory,
            audio_selection,
            setup=setup,
            enable_asio=True,
            wav=False,
        )
    assert unstable.calibration.status == "unstable" and unstable.calibration.valid_count == 5
    assert len(unstable_captures) == 5
    rejections["unstable_all_five_retained"] = expect_rejected(
        lambda: measurement.load_measurement_calibration(
            unstable.calibration_bundle_path,
            unstable.calibration_record_id,
            continue_block_id=unstable.block_id,
        )
    )
    assert source_hashes == folder_hashes(args.destination / "calibration")
    historical = {}
    for suffix in ("01", "02"):
        path = Path(__file__).with_name(f"p4-4-school-calibration-{suffix}-session.json")
        document = json.loads(path.read_text(encoding="utf-8"))
        historical[suffix] = {
            "session_sha256": digest(path),
            "calibration_status": document["calibration"]["status"],
            "range_samples": document["calibration"]["range_samples"],
            "used_for_correction": False,
            "scope": "Summary inspection only; full saved result arrays not supplied locally.",
        }
    assert historical["01"]["calibration_status"] == "unstable"
    assert "sounddevice" not in sys.modules
    implementation_unchanged = code_hashes == {str(path): digest(path) for path in sources}
    assert implementation_unchanged
    summary = {
        "format": "pyrir-p5-3-synthetic-calibration-study",
        "scope": "Synthetic independent acquisition identifiers and integer FIR; no real audio, physical start synchronization or acoustic propagation guarantee; no waveform interpolation or WAV format 2.",
        "script_sha256": digest(Path(__file__)),
        "command": [
            ".venv/bin/python",
            "docs/research/p5_3_calibration_checks.py",
            str(args.destination),
        ],
        "executed_at_utc": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        "implementation_base_revision": subprocess.check_output(
            ["git", "rev-parse", "HEAD"], text=True
        ).strip(),
        "implementation_file_sha256": code_hashes,
        "implementation_files_unchanged_during_study": implementation_unchanged,
        "environment": {
            "platform": platform.platform(),
            "python": platform.python_version(),
            "numpy": np.__version__,
            "scipy": scipy.__version__,
        },
        "measurement_config": asdict(excitation.measurement_config),
        "delay_tolerance_samples": _DELAY_TOLERANCE_SAMPLES,
        "calibration": {
            "status": calibration_run.calibration.status,
            "independent_stream_ids": [c.stream_id for c in captures],
            "median_samples": calibration_run.calibration.median_samples,
            "range_samples": calibration_run.calibration.range_samples,
            "all_five_retained": True,
            "source_files_unchanged": True,
            "source_file_sha256": source_hashes,
        },
        "cases": cases,
        "pre_acquisition_rejections": rejections,
        "rejected_request_capture_count": len(rejected_captures),
        "historical_calibrations_not_applied": historical,
        "sounddevice_not_imported": True,
    }
    (args.destination / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8"
    )
    print(
        json.dumps(
            {
                "calibration": calibration_run.calibration.status,
                "cases": {name: value["status"] for name, value in cases.items()},
                "rejections": len(rejections),
                "implementation_files_unchanged": summary[
                    "implementation_files_unchanged_during_study"
                ],
            }
        )
    )


if __name__ == "__main__":
    main()
