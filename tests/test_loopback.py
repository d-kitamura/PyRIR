"""P4.4の状態遷移・原保存・校正接続。音声backendを開かない合成試験。

短い実ESSと製品の逆設計・全長畳込み・推定を通し、既知の同じ入力列を
反復する。これは装置の物理同期・実測遅延・Windows動作の証明ではない。
"""

import json
from dataclasses import replace

import numpy as np
import pytest

import pyrir.loopback as module
from pyrir._acquisition_models import (
    AcquisitionControl,
    AcquisitionResult,
    CallbackRecord,
)
from pyrir._audio_models import AudioDeviceInfo, HostApiInfo
from pyrir.audio_devices import AudioInventory, AudioSelection, _transport
from pyrir.calibration import LoopbackCalibration
from pyrir.config import CalibrationConfig, InverseConfig, MeasurementConfig
from pyrir.excitation import generate_excitation
from pyrir.inverse import ImpulseResponse
from pyrir.loopback import LoopbackSetup, load_loopback_session, run_loopback
from pyrir.storage import OperationFailure, Recording, StorageError, StoredExcitation, load_bundle


@pytest.fixture
def apparatus():
    measurement = MeasurementConfig(
        sample_rate_hz=1024,
        start_frequency_hz=32,
        passband_start_hz=64,
        passband_stop_hz=400,
        stop_frequency_hz=450,
        sweep_duration_s=256 / 1024,
        pre_silence_s=0,
        post_silence_s=0,
        fade_in_s=2 / 1024,
        fade_out_s=2 / 1024,
    )
    excitation = StoredExcitation(generate_excitation(measurement), measurement)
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
                name="synthetic",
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
    selection = AudioSelection(
        host_api=0,
        input_device=0,
        output_device=0,
        input_channel=1,
        output_channel=1,
        sample_rate_hz=1024,
        clock_evidence="synthetic common clock declaration",
    )
    setup = LoopbackSetup(
        driver="synthetic",
        driver_version="1",
        driver_buffer="64 samples",
        input_mode="line",
        input_gain="0 dB",
        output_gain="0 dB",
        dsp="off",
        connection_id="synthetic attachment 1",
    )
    return excitation, inventory, selection, setup


def _install_capture(monkeypatch, transform=None):
    calls = []

    def capture(excitation, inventory, selection, *, config, control, enable_asio):
        assert not control.cancel_requested
        calls.append(len(calls) + 1)
        n = excitation.samples.size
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
            samples=excitation.samples * np.float32(0.5),
            submitted_samples=n,
            callback_frames=n,
            callbacks=(CallbackRecord(0, 0, n, 0, n, 0, n, 1.0, 1.02, 1.01),),
            errors=(),
            reasons=(),
            stream_id=f"synthetic-stream-{len(calls)}",
            start_requested_at="2026-11-17T00:00:01Z",
            finished_at="2026-11-17T00:00:02Z",
            start_attempted=True,
            stream_started=True,
            playback_completed=True,
            finished_callback_received=True,
            effective_timeout_s=10.25,
            reported_sample_rate_hz=1024,
            reported_input_latency_s=0.01,
            reported_output_latency_s=0.02,
        )
        return result if transform is None else transform(result, len(calls))

    monkeypatch.setattr(module, "acquire", capture)
    return calls


def _run(path, apparatus, **kwargs):
    excitation, inventory, selection, setup = apparatus
    return run_loopback(
        path, excitation, inventory, selection, setup=setup, enable_asio=True, **kwargs
    )


def _recording(bundle):
    return bundle.records[bundle.manifest["roots"][0]]


def test_five_independent_trials_keep_float32_raw_and_float64_analysis(
    monkeypatch, tmp_path, apparatus
):
    calls = _install_capture(monkeypatch)
    result = _run(tmp_path / "session", apparatus)
    assert result.status == "completed", result.reasons
    assert len(calls) == 5
    assert result.calibration.stable
    assert result.calibration.provisional
    assert result.calibration.version == 1
    assert result.calibration.valid_count == 5
    assert result.calibration.median_samples == pytest.approx(0, abs=1e-9)
    assert result.calibration.range_samples == 0
    assert all(not trial.context.restart_verified for trial in result.calibration.trials)
    assert len({trial.context.stream_id for trial in result.calibration.trials}) == 5
    assert {trial.context.block_id for trial in result.calibration.trials} == {result.block_id}
    index = load_loopback_session(result.path)
    assert (
        index["planned_trials"],
        index["attempted_trials"],
        index["analyzed_trials"],
        index["included_trials"],
        index["not_run_trials"],
    ) == (5, 5, 5, 5, 0)
    assert index["result_bundle"]["path"] == "result"
    final = load_bundle(result.calibration_bundle_path)
    assert isinstance(final.records[result.calibration_record_id], LoopbackCalibration)
    responses = [v for v in final.records.values() if isinstance(v, ImpulseResponse)]
    assert len(responses) == 5
    assert all(response.samples.dtype == np.float64 for response in responses)
    records = [v for v in final.records.values() if isinstance(v, Recording)]
    assert len(records) == 10
    analyzed = [v for v in records if v.samples.dtype == np.float64]
    assert len(analyzed) == 5
    expected = apparatus[0].samples * np.float32(0.5)
    assert all(v.acquired_samples.tobytes() == expected.tobytes() for v in analyzed)
    for attempt in result.attempts:
        raw = _recording(load_bundle(attempt.raw_bundle_path))
        assert raw.samples.dtype == np.float32
        assert raw.samples.tobytes() == expected.tobytes()
        assert raw.acquisition["status"] == "valid"
        diagnostic = json.loads(raw.acquisition["flags"]["pyrir_acquisition_v1"])
        assert diagnostic["callbacks"][0]["captured_frames"] == expected.size
        assert raw.acquisition["context"].stream_id == diagnostic["stream_id"]
        assert raw.acquisition["context"].block_id == result.block_id


def test_loopback_session_keeps_optional_output_note_and_omits_unreported_input_gain(
    monkeypatch, tmp_path, apparatus
):
    _install_capture(monkeypatch)
    *audio, setup = apparatus
    setup = replace(setup, input_gain=None, output_gain="  −8（表示値） ")
    result = _run(
        tmp_path / "session",
        (*audio, setup),
        wav=False,
        calibration_config=CalibrationConfig(repetitions=1),
    )
    assert result.status == "completed", result.reasons
    document = load_loopback_session(result.path)
    assert document["schema_version"] == "1.2.0" and document["settings"]["bounded"] is False
    assert document["setup"] == setup.to_dict()
    path = dict(result.calibration.trials[0].context.path)
    assert "input_gain" not in path and path["output_gain"] == setup.output_gain
    document = json.loads((result.path / "session.json").read_text())
    document["setup"]["input_gain"] = "0 dB"
    (result.path / "session.json").write_text(json.dumps(document))
    with pytest.raises(StorageError, match="path mismatch"):
        load_loopback_session(result.path)


def test_imported_excitation_keeps_unknown_original_producer(monkeypatch, tmp_path, apparatus):
    _install_capture(monkeypatch)
    provenance = {
        "origin": "unknown",
        "processed_at": None,
        "software": None,
        "source_bundle_id": "93bba32a-0914-4f27-bba7-1a6e8e409b1c",
        "source_record_id": "r000001",
    }
    result = _run(
        tmp_path / "session",
        apparatus,
        wav=False,
        calibration_config=CalibrationConfig(repetitions=1),
        excitation_provenance=provenance,
    )
    assert result.status == "completed", result.reasons
    for path in (result.attempts[0].raw_bundle_path, result.calibration_bundle_path):
        bundle = load_bundle(path)
        records = [
            r
            for r in bundle.manifest["records"]
            if r["kind"] == "excitation" and r["provenance"]["source_bundle_id"] is not None
        ]
        assert records
        assert all(r["provenance"] == provenance for r in records)


@pytest.mark.parametrize("problem", ["existing", "fs", "metadata", "type"])
def test_static_inputs_fail_before_audio_or_session_creation(
    monkeypatch, tmp_path, apparatus, problem
):
    calls = _install_capture(monkeypatch)
    destination = tmp_path / "session"
    kwargs = {}
    if problem == "existing":
        destination.mkdir()
    elif problem == "fs":
        excitation, inventory, selection, setup = apparatus
        apparatus = excitation, inventory, replace(selection, sample_rate_hz=2048), setup
    elif problem == "metadata":
        kwargs["excitation_provenance"] = {"origin": "unknown"}
    else:
        kwargs["inverse_config"] = {}
    with pytest.raises((ValueError, TypeError, StorageError, FileExistsError)):
        _run(destination, apparatus, **kwargs)
    assert calls == []
    if problem != "existing":
        assert not destination.exists()


def test_inverse_failure_preserves_attempts_before_audio(monkeypatch, tmp_path, apparatus):
    calls = _install_capture(monkeypatch)
    result = _run(
        tmp_path / "session",
        apparatus,
        wav=False,
        inverse_config=InverseConfig(memory_budget_bytes=1),
    )
    assert result.status == "failed"
    assert calls == []
    assert result.calibration is None
    index = load_loopback_session(result.path)
    assert index["not_run_trials"] == 5
    bundle = load_bundle(result.path / "result")
    failure = next(v for v in bundle.records.values() if isinstance(v, OperationFailure))
    assert failure.operation == "design_inverse"
    assert failure.error_type == "InverseResourceError"
    assert failure.diagnostics["attempts"] == ()  # 最初の設計配列を確保する前に拒否。
    assert failure.diagnostics["budget_bytes"] == 1


@pytest.mark.parametrize("kind", ["cancelled", "partial", "open", "nonfinite", "empty", "clipped"])
def test_invalid_capture_is_checkpointed_and_never_retried(monkeypatch, tmp_path, apparatus, kind):
    captured = []

    def invalid(result, index):
        if index == 1:
            return result
        options = dict(outcome="failed", reasons=("synthetic failure",), playback_completed=False)
        if kind == "cancelled":
            options.update(outcome="cancelled", samples=result.samples[:13], submitted_samples=13)
        elif kind == "partial":
            options.update(samples=result.samples[:13], submitted_samples=13)
        elif kind == "open":
            options.update(
                samples=None,
                submitted_samples=0,
                start_attempted=False,
                stream_started=False,
                start_requested_at=None,
            )
        elif kind == "empty":
            options.update(samples=result.samples[:0], submitted_samples=0)
        elif kind == "nonfinite":
            samples = result.samples.copy()
            samples.view(np.uint32)[2] = 0x7FC00123
            options.update(samples=samples)
        else:
            samples = result.samples.copy()
            samples[3] = np.float32(1.125)
            options = dict(samples=samples)
        value = replace(result, **options)
        captured.append(value)
        return value

    calls = _install_capture(monkeypatch, invalid)
    result = _run(tmp_path / "session", apparatus, wav=False)
    assert len(calls) == 2
    assert result.status == ("cancelled" if kind == "cancelled" else "failed"), result.reasons
    assert result.calibration is None
    assert result.attempts[-1].trial is None
    index = load_loopback_session(result.path)
    assert (index["attempted_trials"], index["analyzed_trials"], index["not_run_trials"]) == (
        2,
        1,
        3,
    )
    raw = _recording(load_bundle(result.attempts[-1].raw_bundle_path))
    assert raw.acquisition["status"] == ("valid" if kind == "clipped" else "invalid")
    if captured[0].samples is None:
        assert raw.samples is None
    else:
        assert raw.samples.tobytes() == captured[0].samples.tobytes()
    assert result.attempts[-1].failure.operation == "validate_acquisition"
    bundle = load_bundle(result.path / "result")
    assert any(isinstance(v, OperationFailure) for v in bundle.records.values())
    assert not any(isinstance(v, LoopbackCalibration) for v in bundle.records.values())


@pytest.mark.parametrize("interrupt", [False, True])
def test_analysis_failure_or_interrupt_leaves_original_checkpoint(
    monkeypatch, tmp_path, apparatus, interrupt
):
    calls = _install_capture(monkeypatch)

    def fail(*args):
        if interrupt:
            raise KeyboardInterrupt("synthetic interrupt")
        raise RuntimeError("synthetic analysis exception")

    monkeypatch.setattr(module, "estimate_peak_delay", fail)
    result = _run(tmp_path / "session", apparatus, wav=False)
    assert len(calls) == 1
    assert result.status == ("cancelled" if interrupt else "failed")
    assert result.calibration is None
    assert result.attempts[0].raw_bundle_path.is_dir()
    assert result.attempts[0].failure.operation == "analyze"
    raw = _recording(load_bundle(result.attempts[0].raw_bundle_path))
    assert raw.acquisition["status"] == "valid"
    final = load_bundle(result.path / "result")
    assert any(isinstance(v, ImpulseResponse) for v in final.records.values())
    assert any(isinstance(v, OperationFailure) for v in final.records.values())


@pytest.mark.parametrize("where", ["trial-002", "result"])
def test_save_failure_keeps_completed_raw_checkpoints(monkeypatch, tmp_path, apparatus, where):
    calls = _install_capture(monkeypatch)
    real_save = module.save_bundle

    def fail(path, *args, **kwargs):
        if path.name == where:
            raise OSError("synthetic disk full")
        return real_save(path, *args, **kwargs)

    monkeypatch.setattr(module, "save_bundle", fail)
    result = _run(tmp_path / "session", apparatus, wav=False)
    assert result.status == "failed"
    expected = 2 if where == "trial-002" else 5
    assert len(calls) == expected
    assert result.attempts[0].raw_bundle_path.is_dir()
    index = load_loopback_session(result.path)
    assert index["status"] == "failed"
    if where == "result":
        assert index["result_bundle"] is None
        assert result.calibration_record_id is None
    else:
        assert result.calibration is None
        assert result.attempts[-1].recording is not None
        final = load_bundle(result.path / "result")
        assert len([v for v in final.records.values() if isinstance(v, Recording)]) == 3


def test_progress_callback_failure_stops_before_next_stream(monkeypatch, tmp_path, apparatus):
    calls = _install_capture(monkeypatch)

    def progress(event):
        if event["phase"] == "acquire" and event["trial"] == 2:
            raise RuntimeError("synthetic progress error")

    result = _run(tmp_path / "session", apparatus, wav=False, progress=progress)
    assert len(calls) == 1
    assert result.status == "failed"
    assert result.calibration is None
    assert load_loopback_session(result.path)["not_run_trials"] == 4


def test_external_cancel_after_raw_save_stops_before_analysis_and_next_stream(
    monkeypatch, tmp_path, apparatus
):
    calls = _install_capture(monkeypatch)
    control = AcquisitionControl()

    def progress(event):
        if event["phase"] == "analyze":
            control.cancel()

    result = _run(tmp_path / "session", apparatus, wav=False, control=control, progress=progress)
    assert len(calls) == 1
    assert result.status == "cancelled"
    assert result.calibration is None
    assert result.attempts[0].raw_bundle_path.is_dir()


@pytest.mark.parametrize("change", ["outlier", "duplicate_stream", "configuration"])
def test_all_valid_values_are_retained_and_incompatibility_is_visible(
    monkeypatch, tmp_path, apparatus, change
):
    def vary(result, index):
        if index != 5:
            return result
        if change == "duplicate_stream":
            return replace(result, stream_id="synthetic-stream-1")
        if change == "configuration":
            return replace(result, reported_input_latency_s=0.04)
        # 完全な励振を保持したまま短い時間移動を検査するため、末尾2標本が
        # フェードで零になる当fixtureで2標本遅らせる。外れ値を除かないことを確認。
        return replace(result, samples=np.pad(result.samples[:-2], (2, 0)))

    calls = _install_capture(monkeypatch, vary)
    result = _run(tmp_path / "session", apparatus, wav=False)
    assert result.status == "completed", result.reasons
    assert len(calls) == 5
    assert not result.calibration.stable
    assert result.calibration.valid_count == 5
    assert len(result.calibration.trials) == 5
    assert not result.calibration.exclusions
    if change == "outlier":
        assert result.calibration.range_samples > 1.9
        assert result.calibration.status == "unstable"
    else:
        assert result.calibration.status == "incompatible"
        assert result.calibration.median_samples is None
    assert load_loopback_session(result.path)["included_trials"] == 5


@pytest.mark.parametrize(
    "damage",
    [
        "raw_path",
        "bundle_id",
        "record_id",
        "count",
        "duplicate_key",
        "analyzed_count",
        "included_count",
        "median",
        "stream",
        "completed_without_result",
        "setup",
        "measurement",
        "inverse",
        "delay",
        "acquisition",
        "selection",
        "missing_setting",
    ],
)
def test_session_loader_rejects_tampered_references(monkeypatch, tmp_path, apparatus, damage):
    _install_capture(monkeypatch)
    result = _run(
        tmp_path / "session",
        apparatus,
        wav=False,
        calibration_config=CalibrationConfig(repetitions=1),
    )
    index_path = result.path / "session.json"
    document = json.loads(index_path.read_text())
    if damage == "raw_path":
        document["attempts"][0]["raw_bundle"]["path"] = "../outside"
    elif damage == "bundle_id":
        document["attempts"][0]["raw_bundle"]["bundle_id"] = "other"
    elif damage == "record_id":
        document["attempts"][0]["raw_bundle"]["record_id"] = "absent"
    elif damage == "count":
        document["attempted_trials"] = 99
    elif damage == "analyzed_count":
        document["analyzed_trials"] = 0
    elif damage == "included_count":
        document["included_trials"] = 0
    elif damage == "median":
        document["calibration"]["median_samples"] = 1.25
    elif damage == "stream":
        document["attempts"][0]["stream_id"] = "different"
    elif damage == "completed_without_result":
        document["result_bundle"] = None
        document["calibration_record_id"] = None
    elif damage == "setup":
        document["setup"]["driver_version"] = "different"
    elif damage == "measurement":
        document["settings"]["measurement"]["output_level_dbfs"] = -40
    elif damage == "inverse":
        document["settings"]["inverse"]["regularization_alpha"] = 1e-6
    elif damage == "delay":
        document["settings"]["delay"]["search_stop_s"] = 0.5
    elif damage == "acquisition":
        document["settings"]["acquisition"]["blocksize"] = 64
    elif damage == "selection":
        document["settings"]["selection"]["clock_evidence"] = "different"
    elif damage == "missing_setting":
        del document["settings"]["calibration"]["repetitions"]
    text = json.dumps(document)
    if damage == "duplicate_key":
        text = '{"status":"completed",' + text[1:]
    index_path.write_text(text)
    with pytest.raises(StorageError):
        load_loopback_session(result.path)


def test_cumulative_array_budget_rejects_before_audio(monkeypatch, tmp_path, apparatus):
    calls = _install_capture(monkeypatch)
    result = _run(
        tmp_path / "session",
        apparatus,
        wav=False,
        calibration_config=CalibrationConfig(repetitions=1_000_000),
    )
    assert calls == []
    assert result.status == "failed"
    index = load_loopback_session(result.path)
    assert (
        index["planned_retained_array_bytes"] > index["settings"]["inverse"]["memory_budget_bytes"]
    )
    assert index["not_run_trials"] == 1_000_000


def test_completed_is_published_only_after_result_bundle(monkeypatch, tmp_path, apparatus):
    _install_capture(monkeypatch)
    save = module.save_bundle
    observed = []

    def save_with_index_check(path, *args, **kwargs):
        if path.name == "result":
            document = load_loopback_session(path.parent)
            observed.append(document["status"])
            assert document["calibration"] is not None
            assert document["calibration_verified"] is False
        return save(path, *args, **kwargs)

    monkeypatch.setattr(module, "save_bundle", save_with_index_check)
    result = _run(tmp_path / "session", apparatus, wav=False)
    assert result.status == "completed", result.reasons
    assert observed == ["running"]
    assert load_loopback_session(result.path)["calibration_verified"] is True


def test_cancel_during_final_estimate_keeps_estimate_but_no_calibration(
    monkeypatch, tmp_path, apparatus
):
    calls = _install_capture(monkeypatch)
    control = AcquisitionControl()
    estimate = module.estimate_peak_delay

    def cancel_last(*args):
        result = estimate(*args)
        if len(calls) == 5:
            control.cancel()
        return result

    monkeypatch.setattr(module, "estimate_peak_delay", cancel_last)
    result = _run(tmp_path / "session", apparatus, wav=False, control=control)
    assert len(calls) == 5
    assert result.status == "cancelled"
    assert result.calibration is None
    index = load_loopback_session(result.path)
    assert index["analyzed_trials"] == 5
    assert index["not_run_trials"] == 0


@pytest.mark.parametrize("zero_at", [1, 5])
def test_unresolved_peak_stops_without_fabrication_or_preserves_final_exclusion(
    monkeypatch, tmp_path, apparatus, zero_at
):
    def zero(result, index):
        return (
            replace(result, samples=np.zeros_like(result.samples)) if index == zero_at else result
        )

    calls = _install_capture(monkeypatch, zero)
    result = _run(tmp_path / "session", apparatus, wav=False)
    assert len(calls) == zero_at
    assert result.attempts[-1].trial.estimate.lag_samples is None
    assert result.attempts[-1].trial.estimate.status == "zero_search_signal"
    if zero_at == 1:
        assert result.status == "failed"
        assert result.calibration is None
    else:
        assert result.status == "completed", result.reasons
        assert result.calibration.status == "insufficient_count"
        assert result.calibration.valid_count == 4
        assert result.calibration.exclusions[0].trial_id == "trial-005"
    assert load_loopback_session(result.path)["analyzed_trials"] == zero_at
