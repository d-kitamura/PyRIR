"""取得終了後の正本。中断・欠損とcallback時刻を保存で成功へ変えない。"""

import json
from dataclasses import replace

import numpy as np
import pytest

from pyrir._acquisition_models import (
    AcquisitionConfig,
    AcquisitionControl,
    AcquisitionError,
    AcquisitionResult,
    CallbackRecord,
)
from pyrir._audio_models import AudioDeviceInfo, AudioOperationCheck, HostApiInfo
from pyrir.acquisition_storage import save_acquisition
from pyrir.audio_devices import AudioInventory, AudioSelection, _transport
from pyrir.config import MeasurementConfig
from pyrir.excitation import generate_excitation
from pyrir.storage import Recording, StoredExcitation, load_bundle


@pytest.fixture
def completed():
    config = MeasurementConfig(
        sample_rate_hz=8000,
        start_frequency_hz=100,
        stop_frequency_hz=2000,
        passband_start_hz=200,
        passband_stop_hz=1800,
        sweep_duration_s=0.02,
        pre_silence_s=0,
        post_silence_s=0,
        fade_in_s=0.001,
        fade_out_s=0.001,
    )
    excitation = StoredExcitation(generate_excitation(config), config)
    inventory = AudioInventory(
        collected_at="2026-11-11T00:00:00Z",
        sounddevice_version="test",
        portaudio_version=1,
        portaudio_version_text="test",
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
                name="synthetic",
                host_api=0,
                host_api_name="ASIO",
                max_input_channels=1,
                max_output_channels=1,
                default_sample_rate_hz=8000,
                default_low_input_latency_s=0.01,
                default_high_input_latency_s=0.1,
                default_low_output_latency_s=0.01,
                default_high_output_latency_s=0.1,
            ),
        ),
    )
    selection = AudioSelection(
        host_api=0,
        input_device=0,
        output_device=0,
        input_channel=1,
        output_channel=1,
        sample_rate_hz=8000,
        clock_evidence="synthetic common device",
    )
    n = excitation.samples.size
    y = np.linspace(-0.5, 0.5, n, dtype=np.float32)
    y[0] = -0.0
    return AcquisitionResult(
        excitation=excitation,
        inventory=inventory,
        selection=selection,
        config=AcquisitionConfig(),
        transport=_transport(inventory, selection),
        outcome="completed",
        samples=y,
        submitted_samples=n,
        callback_frames=n + 3,
        callbacks=(
            CallbackRecord(
                0,
                0,
                n + 3,
                0,
                n,
                0,
                n,
                0.0,
                1.02,
                None,
                timing_issues=("zero_adc", "missing_current_time"),
            ),
        ),
        errors=(),
        reasons=(),
        stream_id="synthetic-stream",
        start_requested_at="2026-11-11T00:00:01Z",
        finished_at="2026-11-11T00:00:02Z",
        start_attempted=True,
        stream_started=True,
        playback_completed=True,
        finished_callback_received=True,
        effective_timeout_s=10.02,
        reported_sample_rate_hz=8000,
        reported_input_latency_s=0.01,
        reported_output_latency_s=0.02,
    )


@pytest.mark.parametrize(
    "outcome,length",
    [
        ("completed", 160),
        ("cancelled", 13),
        ("stopped", 13),
        ("timed_out", 0),
        ("failed", 160),
        ("cancelled", None),
    ],
)
def test_raw_data_diagnostics_and_invalid_state_survive_save(completed, tmp_path, outcome, length):
    is_complete = outcome == "completed"
    samples = None if length is None else completed.samples[:length]
    result = replace(
        completed,
        outcome=outcome,
        samples=samples,
        submitted_samples=0 if length is None else length,
        reasons=() if is_complete else ("synthetic stop reason",),
        start_attempted=length is not None,
        stream_started=length is not None,
        start_requested_at=None if length is None else completed.start_requested_at,
        playback_completed=is_complete,
        finished_callback_received=is_complete,
    )
    saved = save_acquisition(tmp_path / "capture", result, wav=False)
    bundle = load_bundle(saved.path)
    recording = next(v for v in bundle.records.values() if isinstance(v, Recording))
    assert recording.acquisition["status"] == ("valid" if is_complete else "invalid")
    assert recording.acquisition["completion"] == (
        "not_started" if length is None else "complete" if length == 160 else "partial"
    )
    if samples is None:
        assert recording.samples is None
    else:
        assert recording.samples.dtype == np.float32
        assert recording.samples.tobytes() == samples.tobytes()
        assert not recording.samples.flags.writeable
    assert recording.excitation.samples.tobytes() == completed.excitation.samples.tobytes()
    diagnostic = json.loads(recording.acquisition["flags"]["pyrir_acquisition_v1"])
    assert diagnostic == result.to_dict()
    assert diagnostic["physical_clock_verified"] is False
    assert diagnostic["callbacks"][0]["frames"] == 163
    assert diagnostic["callbacks"][0]["captured_frames"] == 160


def test_nonfinite_failed_recording_keeps_payload_and_wav_failure(completed, tmp_path):
    raw = completed.samples.copy()
    raw.view(np.uint32)[2] = 0x7FC00123
    failed = replace(completed, samples=raw, outcome="failed", reasons=("nonfinite_input",))
    saved = save_acquisition(tmp_path / "nonfinite", failed)
    restored = load_bundle(saved.path)
    recording = next(v for v in restored.records.values() if isinstance(v, Recording))
    assert recording.samples.tobytes() == raw.tobytes()
    assert recording.acquisition["status"] == "invalid"
    assert saved.warnings


def test_clipping_is_warning_without_rewriting_or_invalidating_capture(completed):
    raw = completed.samples.copy()
    raw[1] = 1.125
    result = replace(completed, samples=raw)
    recording = result.to_recording()
    assert result.status == recording.acquisition["status"] == "valid"
    assert recording.samples[1] == 1.125
    assert recording.quality[0]["code"] == "input_clipping_candidate"
    assert recording.quality[0]["severity"] == "warning"
    raw[1] = 0
    assert result.samples[1] == 1.125


def test_cleanup_failure_cannot_be_constructed_as_success(completed):
    error = AcquisitionError("close", AudioOperationCheck("failed", "OSError", "lost device"))
    with pytest.raises(ValueError, match="completed acquisition"):
        replace(completed, errors=(error,))
    invalid = replace(completed, outcome="failed", errors=(error,), reasons=("close_failed",))
    assert invalid.to_recording().acquisition["completion"] == "complete"
    assert invalid.status == "invalid"


@pytest.mark.parametrize(
    "change",
    [
        {"start_attempted": False},
        {"reported_sample_rate_hz": 4000},
        {"reported_sample_rate_hz": None},
        {"submitted_samples": 160.0},
        {"submitted_samples": True},
        {"callback_frames": 999},
        {"callbacks": ()},
    ],
)
def test_inconsistent_completed_evidence_is_rejected(completed, change):
    with pytest.raises((TypeError, ValueError)):
        replace(completed, **change)


def test_dropout_in_callback_cannot_be_labelled_completed(completed):
    callback = replace(completed.callbacks[0], flags=("input_overflow",))
    with pytest.raises(ValueError, match="completed acquisition"):
        replace(completed, callbacks=(callback,))


@pytest.mark.parametrize(
    "kwargs",
    [
        {"blocksize": -1},
        {"blocksize": True},
        {"blocksize": 2.5},
        {"latency": "automatic"},
        {"latency": 0},
        {"latency": True},
        {"latency": np.inf},
        {"timeout_s": 0},
        {"timeout_s": np.nan},
        {"max_callback_records": 0},
        {"max_callback_records": True},
        {"memory_budget_bytes": 0},
    ],
)
def test_invalid_settings_rejected(kwargs):
    with pytest.raises((ValueError, TypeError)):
        AcquisitionConfig(**kwargs)


def test_control_requests_are_independent_and_persist():
    control = AcquisitionControl()
    assert not control.cancel_requested and not control.stop_requested
    control.request_stop()
    assert control.stop_requested and not control.cancel_requested
    control.cancel()
    assert control.cancel_requested and control.stop_requested
