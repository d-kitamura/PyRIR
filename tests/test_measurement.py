"""単一音響測定・レベル確認の統合境界。実機や音声backendは開かない。

短い実ESSと製品逆設計を用いる。録音は既知の模擬入力であり、測定器の
物理同期や音響測定の精度を証明する試験とは区別する。
"""

import json
import shutil
import subprocess
import sys
from dataclasses import replace

import numpy as np
import pytest
from scipy.io import wavfile

import pyrir._measurement_calibration as calibration_module
import pyrir._measurement_session as session_module
import pyrir._storage_wav as storage_wav
import pyrir.loopback as loopback_module
import pyrir.measurement as module
from pyrir._acquisition_models import (
    AcquisitionConfig,
    AcquisitionControl,
    AcquisitionResult,
    CallbackRecord,
)
from pyrir._audio_models import AudioDeviceInfo, HostApiInfo
from pyrir._loopback_context import LoopbackSetup
from pyrir.audio_devices import AudioInventory, AudioSelection, _transport
from pyrir.calibration import LoopbackCalibration
from pyrir.config import DelayConfig, InverseConfig, MeasurementConfig
from pyrir.correction import DelayCorrection
from pyrir.delay import PeakDelayEstimate
from pyrir.excitation import generate_excitation
from pyrir.inverse import ImpulseResponse, InverseDesign
from pyrir.measurement import (
    load_measurement_calibration,
    load_measurement_session,
    run_measurement,
)
from pyrir.storage import OperationFailure, Recording, StorageError, StoredExcitation, load_bundle


@pytest.fixture
def apparatus():
    config = MeasurementConfig(
        sample_rate_hz=1024,
        start_frequency_hz=32,
        stop_frequency_hz=450,
        passband_start_hz=64,
        passband_stop_hz=400,
        sweep_duration_s=256 / 1024,
        pre_silence_s=8 / 1024,
        post_silence_s=16 / 1024,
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
        clock_evidence="one synthetic common-clock interface",
    )
    return excitation, inventory, selection


def _install_capture(monkeypatch, transform=None):
    captures = []

    def capture(excitation, inventory, selection, *, config, control, enable_asio):
        assert not control.cancel_requested
        n = excitation.samples.size
        output = excitation.samples
        # 独立な有限系の模擬録音。float32に丸めた実入力を正本へ保持する。
        y = output * np.float32(0.5) + np.pad(output[:-3] * np.float32(0.125), (3, 0))
        y[0] = np.float32(-0.0)
        result = AcquisitionResult(
            excitation=StoredExcitation(output, excitation.measurement_config),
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
            callbacks=(CallbackRecord(0, 0, n, 0, n, 0, n, 1.0, 1.02, 1.01),),
            errors=(),
            reasons=(),
            stream_id="synthetic-measurement-stream",
            start_requested_at="2026-11-17T00:00:01Z",
            finished_at="2026-11-17T00:00:02Z",
            start_attempted=True,
            stream_started=True,
            playback_completed=True,
            finished_callback_received=True,
            effective_timeout_s=10.3,
            reported_sample_rate_hz=1024,
            reported_input_latency_s=0.01,
            reported_output_latency_s=0.02,
        )
        if transform is not None:
            result = transform(result)
        captures.append(result)
        return result

    monkeypatch.setattr(module, "acquire", capture)
    return captures


def _run(path, apparatus, **kwargs):
    return run_measurement(path, *apparatus, enable_asio=kwargs.pop("enable_asio", True), **kwargs)


def _raw(path):
    bundle = load_bundle(path / "raw")
    return next(value for value in bundle.roots if isinstance(value, Recording))


def _document(path):
    return json.loads((path / "session.json").read_text(encoding="utf-8"))


def test_measurement_keeps_full_raw_ir_and_explicit_acquisition_binding(
    monkeypatch, tmp_path, apparatus
):
    captures = _install_capture(monkeypatch)
    setup = {"microphone": "利用者申告の任意機材", "position": "位置A"}
    result = _run(tmp_path / "session", apparatus, setup=setup)
    assert result.status == "completed", result.reasons
    assert result.mode == "measure"
    assert len(captures) == 1
    raw = _raw(result.path)
    assert raw.samples.dtype == np.float32
    assert raw.samples.tobytes() == captures[0].samples.tobytes()
    assert raw.excitation.samples.tobytes() == apparatus[0].samples.tobytes()
    assert raw.acquisition["status"] == "valid"
    assert raw.acquisition["context"] is None
    assert json.loads(raw.acquisition["flags"]["pyrir_measurement_setup_v1"]) == setup
    assert json.loads(raw.acquisition["flags"]["pyrir_acquisition_v1"]) == captures[0].to_dict()
    response = result.response
    assert isinstance(response, ImpulseResponse)
    assert response.samples.size == raw.samples.size + response.design.coefficients.size - 1
    # 完全な直接畳み込みを比較対象にして、端の切落しや時間整列を検出する。
    expected = np.convolve(raw.samples.astype(np.float64), response.design.coefficients)
    np.testing.assert_allclose(response.samples, expected, rtol=5e-12, atol=5e-12)
    final = load_bundle(result.path / "result")
    recordings = [value for value in final.records.values() if isinstance(value, Recording)]
    assert len(recordings) == 2
    analyzed = next(value for value in recordings if value.samples.dtype == np.float64)
    assert analyzed.acquired_samples.tobytes() == raw.samples.tobytes()
    assert analyzed.samples.tobytes() == raw.samples.astype(np.float64).tobytes()
    assert not any(
        isinstance(value, (LoopbackCalibration, PeakDelayEstimate))
        for value in final.records.values()
    )
    index = load_measurement_session(result.path)
    assert index["format"] == "pyrir-measurement-session"
    assert index["schema_version"] == "1.4.0"
    assert index["status"] == "completed"
    assert index["setup"] == setup
    assert index["levels"]["input"]["sample_count"] == raw.samples.size
    assert index["levels"]["output"]["sample_count"] == apparatus[0].samples.size
    assert result.quality_diagnostics == module.assess_recording_quality(raw)
    assert index["quality_diagnostics"] == result.quality_diagnostics


@pytest.mark.parametrize("setup", [None, {}])
def test_level_check_keeps_optional_setup_and_never_designs_inverse(
    monkeypatch, tmp_path, apparatus, setup
):
    captures = _install_capture(monkeypatch)

    def forbidden(*args, **kwargs):
        pytest.fail("level check must not calculate inverse or IR")

    monkeypatch.setattr(module, "design_inverse", forbidden)
    monkeypatch.setattr(module, "estimate_impulse_response", forbidden)
    result = _run(tmp_path / "session", apparatus, mode="level_check", setup=setup, wav=False)
    assert result.status == "completed", result.reasons
    assert len(captures) == 1
    assert result.response is None
    raw = _raw(result.path)
    assert json.loads(raw.acquisition["flags"]["pyrir_measurement_setup_v1"]) == setup
    assert raw.acquisition["context"] is None
    final = load_bundle(result.path / "result")
    assert not any(
        isinstance(value, (ImpulseResponse, InverseDesign)) for value in final.records.values()
    )
    index = load_measurement_session(result.path)
    assert index["setup"] == setup
    assert index["mode"] == "level_check"
    # 前後無音も含む全取得区間を独立に集計する。
    y = raw.samples.astype(np.float64)
    assert index["levels"]["input"]["rms_fs"] == pytest.approx(np.sqrt(np.mean(y * y)), rel=2e-15)


@pytest.mark.parametrize("form", ["full", "lag_zero"])
def test_single_ir_wav_choice_preserves_full_npy(monkeypatch, tmp_path, apparatus, form):
    _install_capture(monkeypatch)
    result = _run(tmp_path / "session", apparatus, ir_wav_format=form)
    assert result.status == "completed", result.reasons
    final = load_bundle(result.path / "result")
    identifier, response = next(
        (key, value) for key, value in final.records.items() if isinstance(value, ImpulseResponse)
    )
    artifacts = [item for item in final.artifacts if item["source_id"] == identifier]
    assert len(artifacts) == 1
    artifact = artifacts[0]
    assert artifact["status"] == "written"
    fs, wav = wavfile.read(final.path / artifact["path"])
    start = 0 if form == "full" else response.offset_samples
    assert fs == 1024
    assert wav.dtype == np.float32
    assert wav.tobytes() == response.samples[start:].astype(np.float32).tobytes()
    assert response.samples.tobytes() == result.response.samples.tobytes()
    assert (
        response.samples.size == apparatus[0].samples.size + response.design.coefficients.size - 1
    )


@pytest.mark.parametrize("mode", ["measure", "level_check"])
def test_clipping_is_warning_and_preserves_valid_finite_recording(
    monkeypatch, tmp_path, apparatus, mode
):
    def clipped(capture):
        values = capture.samples.copy()
        values[20] = np.float32(1.125)
        return replace(capture, samples=values)

    captures = _install_capture(monkeypatch, clipped)
    result = _run(tmp_path / "session", apparatus, mode=mode, wav=False)
    assert result.status == "completed", result.reasons
    assert len(captures) == 1
    raw = _raw(result.path)
    assert raw.acquisition["status"] == "valid"
    assert raw.samples[20] == np.float32(1.125)
    assert raw.quality[0]["code"] == "input_clipping_candidate"
    assert (result.response is not None) == (mode == "measure")
    index = load_measurement_session(result.path)
    assert index["levels"]["input"]["peak_fs"] == 1.125


@pytest.mark.parametrize("mode", ["measure", "level_check"])
def test_zero_input_is_explicit_without_fabricated_nonzero_response(
    monkeypatch, tmp_path, apparatus, mode
):
    _install_capture(
        monkeypatch, lambda capture: replace(capture, samples=np.zeros_like(capture.samples))
    )
    result = _run(tmp_path / "session", apparatus, mode=mode, wav=False)
    assert result.status == "completed", result.reasons
    if mode == "measure":
        assert np.all(result.response.samples == 0)
    index = load_measurement_session(result.path)
    assert index["levels"]["input"]["state"] == "zero"
    assert index["levels"]["input"]["peak_dbfs"] is None
    assert index["levels"]["input"]["rms_dbfs"] is None


@pytest.mark.parametrize("kind", ["partial", "cancelled", "open", "nonfinite", "empty"])
def test_invalid_acquisition_is_saved_without_normal_ir(monkeypatch, tmp_path, apparatus, kind):
    def invalid(capture):
        options = dict(
            outcome="failed",
            reasons=("synthetic acquisition failure",),
            playback_completed=False,
            finished_callback_received=False,
        )
        if kind in ("partial", "cancelled"):
            options.update(
                samples=capture.samples[:13],
                submitted_samples=13,
                callback_frames=13,
                callbacks=(CallbackRecord(0, 0, 13, 0, 13, 0, 13, 1.0, 1.02, 1.01),),
            )
            if kind == "cancelled":
                options["outcome"] = "cancelled"
        elif kind == "open":
            options.update(
                samples=None,
                submitted_samples=0,
                start_attempted=False,
                stream_started=False,
                start_requested_at=None,
                callbacks=(),
                callback_frames=0,
            )
        elif kind == "empty":
            options.update(
                samples=capture.samples[:0], submitted_samples=0, callbacks=(), callback_frames=0
            )
        else:
            values = capture.samples.copy()
            values.view(np.uint32)[3] = 0x7FC00123
            options["samples"] = values
        return replace(capture, **options)

    captures = _install_capture(monkeypatch, invalid)
    result = _run(tmp_path / "session", apparatus, wav=False)
    assert len(captures) == 1
    assert result.status == ("cancelled" if kind == "cancelled" else "failed")
    assert result.response is None
    raw = _raw(result.path)
    assert raw.acquisition["status"] == "invalid"
    if captures[0].samples is None:
        assert raw.samples is None
    else:
        assert raw.samples.tobytes() == captures[0].samples.tobytes()
    final = load_bundle(result.path / "result")
    assert any(isinstance(value, OperationFailure) for value in final.records.values())
    assert not any(isinstance(value, ImpulseResponse) for value in final.records.values())
    index = load_measurement_session(result.path)
    assert index["status"] == result.status
    assert index["quality_diagnostics"] == module.assess_recording_quality(raw)


@pytest.mark.parametrize(
    "problem",
    [
        "existing",
        "sample_rate",
        "mode",
        "setup_type",
        "setup_empty_key",
        "setup_empty_value",
        "setup_nonstr",
        "setup_size",
        "provenance",
        "level_wav",
        "level_inverse",
        "delay_without_calibration",
        "unsupported_wav",
    ],
)
def test_invalid_request_fails_before_audio_and_session_creation(
    monkeypatch, tmp_path, apparatus, problem
):
    captures = _install_capture(monkeypatch)
    path = tmp_path / "session"
    kwargs = {}
    if problem == "existing":
        path.mkdir()
    elif problem == "sample_rate":
        apparatus = apparatus[:2] + (replace(apparatus[2], sample_rate_hz=2048),)
    elif problem == "mode":
        kwargs["mode"] = "other"
    elif problem == "setup_type":
        kwargs["setup"] = []
    elif problem == "setup_empty_key":
        kwargs["setup"] = {" ": "value"}
    elif problem == "setup_empty_value":
        kwargs["setup"] = {"speaker": " "}
    elif problem == "setup_nonstr":
        kwargs["setup"] = {"speaker": 1}
    elif problem == "setup_size":
        kwargs["setup"] = {"note": "あ" * (64 * 2**10)}
    elif problem == "provenance":
        kwargs["excitation_provenance"] = {"origin": "unknown"}
    elif problem == "level_wav":
        kwargs.update(mode="level_check", ir_wav_format="lag_zero")
    elif problem == "level_inverse":
        kwargs.update(mode="level_check", inverse_config=InverseConfig())
    elif problem == "delay_without_calibration":
        kwargs["delay_config"] = DelayConfig()
    else:
        kwargs["ir_wav_format"] = "loopback_corrected"
    with pytest.raises((ValueError, TypeError, StorageError, MemoryError, FileExistsError)):
        _run(path, apparatus, **kwargs)
    assert captures == []
    if problem != "existing":
        assert not path.exists()


def test_inverse_resource_failure_occurs_before_capture_and_is_preserved(
    monkeypatch, tmp_path, apparatus
):
    captures = _install_capture(monkeypatch)
    result = _run(
        tmp_path / "session",
        apparatus,
        inverse_config=InverseConfig(memory_budget_bytes=1),
        wav=False,
    )
    assert captures == []
    assert result.status == "failed"
    assert result.response is None
    final = load_bundle(result.path / "result")
    failure = next(value for value in final.records.values() if isinstance(value, OperationFailure))
    assert failure.operation == "design_inverse"
    assert failure.error_type == "InverseResourceError"
    assert failure.diagnostics["budget_bytes"] == 1
    assert load_measurement_session(result.path)["status"] == "failed"


@pytest.mark.parametrize("interrupt", [False, True])
def test_analysis_failure_retains_checkpoint_without_retry(
    monkeypatch, tmp_path, apparatus, interrupt
):
    captures = _install_capture(monkeypatch)

    def fail(*args, **kwargs):
        assert (tmp_path / "session" / "raw" / "manifest.json").is_file()
        if interrupt:
            raise KeyboardInterrupt("synthetic interrupt")
        raise RuntimeError("synthetic FFT failure")

    monkeypatch.setattr(module, "estimate_impulse_response", fail)
    result = _run(tmp_path / "session", apparatus, wav=False)
    assert len(captures) == 1
    assert result.status == ("cancelled" if interrupt else "failed")
    assert result.response is None
    raw = _raw(result.path)
    assert raw.acquisition["status"] == "valid"
    final = load_bundle(result.path / "result")
    failure = next(value for value in final.records.values() if isinstance(value, OperationFailure))
    assert failure.operation == "analyze"
    assert load_measurement_session(result.path)["status"] == result.status


@pytest.mark.parametrize("where", ["raw", "result"])
@pytest.mark.parametrize("clipped", [False, True])
def test_save_failure_does_not_claim_completion(monkeypatch, tmp_path, apparatus, where, clipped):
    def prepare(result):
        if clipped:
            samples = result.samples.copy()
            samples[20] = np.float32(1.125)
            return replace(result, samples=samples)
        return result

    captures = _install_capture(monkeypatch, prepare)
    save = module.save_bundle

    def fail(path, *args, **kwargs):
        if path.name == where:
            raise OSError("synthetic disk full")
        return save(path, *args, **kwargs)

    monkeypatch.setattr(module, "save_bundle", fail)
    result = _run(tmp_path / "session", apparatus, wav=False)
    assert len(captures) == 1
    assert result.status == "failed"
    assert any(reason.startswith("save_" + where + ":") for reason in result.reasons)
    if where == "result":
        assert _raw(result.path).samples.tobytes() == captures[0].samples.tobytes()
        assert result.quality_diagnostics is not None
    else:
        final = load_bundle(result.path / "result")
        assert any(isinstance(value, Recording) for value in final.records.values())
        assert result.quality_diagnostics is None
    if clipped:
        assert any(item.get("code") == "input_clipping_candidate" for item in result.warnings)
    assert load_measurement_session(result.path)["status"] == "failed"


@pytest.mark.parametrize("stage", ["acquire", "analyze"])
def test_progress_cancel_is_observed_at_phase_boundary(monkeypatch, tmp_path, apparatus, stage):
    captures = _install_capture(monkeypatch)
    control = AcquisitionControl()

    def progress(event):
        if event["phase"] == stage:
            control.cancel()

    result = _run(tmp_path / "session", apparatus, control=control, progress=progress, wav=False)
    assert result.status == "cancelled"
    assert len(captures) == (0 if stage == "acquire" else 1)
    assert result.response is None
    assert load_measurement_session(result.path)["status"] == "cancelled"


def test_source_provenance_is_not_replaced_by_current_producer(monkeypatch, tmp_path, apparatus):
    _install_capture(monkeypatch)
    provenance = {
        "origin": "unknown",
        "processed_at": None,
        "software": None,
        "source_bundle_id": "93bba32a-0914-4f27-bba7-1a6e8e409b1c",
        "source_record_id": "r000001",
    }
    result = _run(tmp_path / "session", apparatus, excitation_provenance=provenance, wav=False)
    assert result.status == "completed", result.reasons
    for path in (result.path / "raw", result.path / "result"):
        bundle = load_bundle(path)
        records = [
            record
            for record in bundle.manifest["records"]
            if record["kind"] == "excitation"
            and record["provenance"]["source_bundle_id"] is not None
        ]
        assert records
        assert all(record["provenance"] == provenance for record in records)


def test_loader_does_not_run_numerical_analysis(monkeypatch, tmp_path, apparatus):
    _install_capture(monkeypatch)
    result = _run(tmp_path / "session", apparatus, wav=False)

    def forbidden(*args, **kwargs):
        pytest.fail("loading must not redesign or reanalyze")

    monkeypatch.setattr(module, "design_inverse", forbidden)
    monkeypatch.setattr(module, "estimate_impulse_response", forbidden)
    assert load_measurement_session(result.path)["status"] == "completed"


def test_import_does_not_initialize_sounddevice():
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            "import sys; import pyrir.measurement; assert 'sounddevice' not in sys.modules",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr


def test_result_is_completed_only_after_final_bundle_is_saved(monkeypatch, tmp_path, apparatus):
    _install_capture(monkeypatch)
    save = module.save_bundle
    observed = []

    def inspect_before_save(path, *args, **kwargs):
        if path.name == "result":
            document = load_measurement_session(path.parent)
            observed.append(document["status"])
            assert document["result_verified"] is False
        return save(path, *args, **kwargs)

    monkeypatch.setattr(module, "save_bundle", inspect_before_save)
    result = _run(tmp_path / "session", apparatus, wav=False)
    assert result.status == "completed", result.reasons
    assert observed == ["running"]
    assert load_measurement_session(result.path)["result_verified"] is True


@pytest.mark.parametrize(
    "damage",
    [
        "raw_path",
        "raw_bundle_id",
        "raw_record_id",
        "result_path",
        "result_bundle_id",
        "response_record_id",
        "missing_result",
        "missing_raw",
        "attempted",
        "sample_count",
        "stream_id",
        "acquisition_status",
        "setup",
        "measurement",
        "inverse",
        "selection",
        "acquisition",
        "levels",
        "missing_settings",
        "provenance",
        "duplicate_key",
        "wav",
        "retained_bytes",
        "phase",
    ],
)
def test_loader_rejects_modified_index_references_and_summaries(
    monkeypatch, tmp_path, apparatus, damage
):
    _install_capture(monkeypatch)
    result = _run(tmp_path / "session", apparatus, setup={"position": "original"}, wav=False)
    assert result.status == "completed", result.reasons
    document = _document(result.path)
    if damage == "raw_path":
        document["raw_bundle"]["path"] = "../outside"
    elif damage == "raw_bundle_id":
        document["raw_bundle"]["bundle_id"] = "93bba32a-0914-4f27-bba7-1a6e8e409b1c"
    elif damage == "raw_record_id":
        document["raw_bundle"]["record_id"] = "r_absent"
    elif damage == "result_path":
        document["result_bundle"]["path"] = "raw"
    elif damage == "result_bundle_id":
        document["result_bundle"]["bundle_id"] = "93bba32a-0914-4f27-bba7-1a6e8e409b1c"
    elif damage == "response_record_id":
        document["result_bundle"]["response_record_id"] = "r_absent"
        document["response_record_id"] = "r_absent"
    elif damage == "missing_result":
        document["result_bundle"] = None
        document["response_record_id"] = None
    elif damage == "missing_raw":
        document["raw_bundle"] = None
    elif damage == "attempted":
        document["attempted"] = False
    elif damage == "sample_count":
        document["captured_samples"] -= 1
    elif damage == "stream_id":
        document["stream_id"] = "different-stream"
    elif damage == "acquisition_status":
        document["acquisition_status"] = "invalid"
    elif damage == "setup":
        document["setup"]["position"] = "changed"
    elif damage == "measurement":
        document["settings"]["measurement"]["output_level_dbfs"] = -40
    elif damage == "inverse":
        document["settings"]["inverse"]["regularization_alpha"] = 1e-6
    elif damage == "selection":
        document["settings"]["selection"]["clock_evidence"] = "different"
    elif damage == "acquisition":
        document["settings"]["acquisition"]["blocksize"] = 64
    elif damage == "levels":
        document["levels"]["input"]["peak_fs"] *= 2
    elif damage == "missing_settings":
        del document["settings"]["measurement"]["pre_silence_s"]
    elif damage == "provenance":
        document["excitation_provenance"] = {
            "origin": "imported",
            "processed_at": None,
            "software": None,
            "source_bundle_id": None,
            "source_record_id": None,
        }
    elif damage == "wav":
        document["settings"]["wav"] = True
    elif damage == "retained_bytes":
        document["planned_retained_array_bytes"] += 1
    elif damage == "phase":
        document["phase"] = "acquire"
    text = json.dumps(document)
    if damage == "duplicate_key":
        text = '{"status":"completed",' + text[1:]
    (result.path / "session.json").write_text(text, encoding="utf-8")
    with pytest.raises(StorageError):
        load_measurement_session(result.path)


def test_loader_rejects_wav_format_that_differs_from_saved_artifact(
    monkeypatch, tmp_path, apparatus
):
    _install_capture(monkeypatch)
    result = _run(tmp_path / "session", apparatus, ir_wav_format="full")
    assert result.status == "completed", result.reasons
    document = _document(result.path)
    document["settings"]["ir_wav_format"] = "lag_zero"
    (result.path / "session.json").write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(StorageError):
        load_measurement_session(result.path)


def test_loader_rejects_inverse_from_different_excitation_with_same_settings(
    monkeypatch, tmp_path, apparatus
):
    _install_capture(monkeypatch)
    result = _run(tmp_path / "session", apparatus, wav=False)
    assert result.status == "completed", result.reasons
    raw = _raw(result.path)
    original = load_bundle(result.path / "result")
    planned = next(value for value in original.roots if isinstance(value, StoredExcitation))
    other = StoredExcitation(planned.samples * np.float32(0.5), planned.measurement_config)
    design = module.design_inverse(
        other.samples,
        other.measurement_config,
        result.response.design.inverse_config,
        recording_samples=raw.samples.size,
    )
    response = module.estimate_impulse_response(raw.samples, design)
    analyzed = Recording(
        samples=response.recording,
        acquired_samples=raw.samples,
        sample_rate_hz=raw.sample_rate_hz,
        excitation=other,
        acquisition=raw.acquisition,
        quality=raw.quality,
    )
    # 通常bundleとしては整合する別の解析である。sessionの実励振とは異なり、
    # 同じ設定値や録音を持つことだけでは、このIRを測定結果として採用できない。
    replacement = module.save_bundle(
        tmp_path / "replacement",
        (response, raw, planned, design),
        wav=False,
        recording_sources=((response, analyzed),),
    )
    bundle = load_bundle(replacement.path)
    assert response.design.measurement_config == planned.measurement_config
    assert np.linalg.norm(response.samples) > 1.5 * np.linalg.norm(result.response.samples)
    (result.path / "result").rename(result.path / "original-result")
    replacement.path.rename(result.path / "result")
    document = _document(result.path)
    document["result_bundle"]["bundle_id"] = bundle.bundle_id
    document["result_bundle"]["response_record_id"] = bundle.manifest["roots"][0]
    document["response_record_id"] = bundle.manifest["roots"][0]
    (result.path / "session.json").write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(StorageError):
        load_measurement_session(result.path)


def test_loader_detects_missing_final_numeric_data(monkeypatch, tmp_path, apparatus):
    _install_capture(monkeypatch)
    result = _run(tmp_path / "session", apparatus, wav=False)
    next((result.path / "result" / "arrays").glob("*.npy")).unlink()
    with pytest.raises((StorageError, OSError)):
        load_measurement_session(result.path)


@pytest.mark.parametrize("stage", ["acquire", "level_summary"])
def test_progress_exception_stops_and_retains_acquired_data(
    monkeypatch, tmp_path, apparatus, stage
):
    captures = _install_capture(monkeypatch)

    def progress(event):
        if event["phase"] == stage:
            raise RuntimeError("synthetic display callback failure")

    result = _run(tmp_path / "session", apparatus, progress=progress, wav=False)
    assert result.status == "failed"
    assert len(captures) == (0 if stage == "acquire" else 1)
    assert result.response is None
    if captures:
        assert _raw(result.path).samples.tobytes() == captures[0].samples.tobytes()
    final = load_bundle(result.path / "result")
    failure = next(value for value in final.records.values() if isinstance(value, OperationFailure))
    assert failure.error_type == "RuntimeError"
    assert load_measurement_session(result.path)["status"] == "failed"


def test_setup_is_snapshotted_before_capture(monkeypatch, tmp_path, apparatus):
    setup = {"microphone": "original declaration"}

    def mutate(capture):
        setup["microphone"] = "changed after start"
        return capture

    _install_capture(monkeypatch, mutate)
    result = _run(tmp_path / "session", apparatus, setup=setup, wav=False)
    assert result.status == "completed", result.reasons
    expected = {"microphone": "original declaration"}
    assert load_measurement_session(result.path)["setup"] == expected
    raw = _raw(result.path)
    assert json.loads(raw.acquisition["flags"]["pyrir_measurement_setup_v1"]) == expected


def test_wav_failure_does_not_discard_numeric_result(monkeypatch, tmp_path, apparatus):
    _install_capture(monkeypatch)

    def fail(*args, **kwargs):
        raise OSError("synthetic WAV exporter failure")

    monkeypatch.setattr(storage_wav.wavfile, "write", fail)
    result = _run(tmp_path / "session", apparatus)
    assert result.status == "completed", result.reasons
    assert result.response is not None
    assert result.warnings
    final = load_bundle(result.path / "result")
    assert any(isinstance(value, ImpulseResponse) for value in final.records.values())
    assert all(item["status"] == "failed" for item in final.artifacts)
    index = load_measurement_session(result.path)
    assert index["status"] == "completed"
    assert index["bundle_warnings"]


def test_generic_non_asio_channels_and_common_clock_declaration_are_preserved(
    monkeypatch, tmp_path, apparatus
):
    excitation, inventory, selection = apparatus
    host = replace(inventory.hostapis[0], name="WASAPI")
    device = replace(
        inventory.devices[0],
        name="generic duplex interface",
        host_api_name="WASAPI",
        max_input_channels=4,
        max_output_channels=4,
    )
    inventory = replace(
        inventory, hostapis=(host,), devices=(device,), asio_requested=False, asio_available=False
    )
    selection = replace(
        selection,
        input_channel=2,
        output_channel=3,
        wasapi_mode="exclusive",
        clock_evidence="same generic physical interface; common clock declared",
    )
    captures = _install_capture(monkeypatch)
    result = _run(
        tmp_path / "session",
        (excitation, inventory, selection),
        mode="level_check",
        enable_asio=False,
        wav=False,
    )
    assert result.status == "completed", result.reasons
    assert len(captures) == 1
    index = load_measurement_session(result.path)
    assert index["settings"]["selection"] == selection.to_dict()
    diagnostic = json.loads(_raw(result.path).acquisition["flags"]["pyrir_acquisition_v1"])
    assert diagnostic["inventory"]["devices"][0]["name"] == "generic duplex interface"
    assert diagnostic["transport"]["input_stream_channels"] == 2
    assert diagnostic["transport"]["output_stream_channels"] == 3
    assert diagnostic["transport"]["input_buffer_channel"] == 1
    assert diagnostic["transport"]["output_buffer_channel"] == 2
    assert diagnostic["physical_clock_verified"] is False


@pytest.mark.parametrize("mode", ["measure", "level_check"])
def test_quality_warnings_preserve_valid_recording_and_optional_full_ir(
    monkeypatch, tmp_path, apparatus, mode
):
    excitation, inventory, selection = apparatus
    config = replace(excitation.measurement_config, pre_silence_s=0.75, post_silence_s=0.75)
    excitation = StoredExcitation(generate_excitation(config), config)

    def measured(capture):
        values = capture.samples.copy()
        values += np.float32(0.005)
        values[-512:] += np.tile(np.array([0.03, -0.03], dtype=np.float32), 256)
        values[800:803] = np.float32(1.125)
        return replace(capture, samples=values)

    captures = _install_capture(monkeypatch, measured)
    assess = module.assess_recording_quality
    assessed = []

    def after_raw_checkpoint(raw):
        assert (tmp_path / "session" / "raw" / "manifest.json").is_file()
        assert not (tmp_path / "session" / "result").exists()
        assessed.append(raw)
        return assess(raw)

    monkeypatch.setattr(module, "assess_recording_quality", after_raw_checkpoint)
    result = _run(tmp_path / "session", (excitation, inventory, selection), mode=mode, wav=False)
    assert result.status == "completed", result.reasons
    assert len(captures) == len(assessed) == 1
    raw = _raw(result.path)
    assert raw.samples.tobytes() == captures[0].samples.tobytes()
    assert raw.excitation.samples.tobytes() == excitation.samples.tobytes()
    assert raw.quality == captures[0].to_recording().quality
    assert raw.acquisition["status"] == "valid"
    assert (result.response is not None) == (mode == "measure")
    report = result.quality_diagnostics
    assert report == assess(raw)
    assert report["format"] == "pyrir-measurement-quality"
    assert report["schema_version"] == "1.0.0"
    assert {item["code"] for item in report["warnings"]} == {
        "input_out_of_range",
        "pre_mean_bias_candidate",
        "recording_tail_level_elevated",
    }
    assert all(item["code"] != "input_clipping_candidate" for item in report["warnings"])
    assert all(result.warnings.count(item) == 1 for item in report["warnings"])
    assert sum(item["code"] == "input_clipping_candidate" for item in result.warnings) == 1
    if result.response is not None:
        assert (
            result.response.samples.size
            == raw.samples.size + result.response.design.coefficients.size - 1
        )
    assert load_measurement_session(result.path)["quality_diagnostics"] == report


def test_quality_exception_retains_original_without_claiming_analysis_success(
    monkeypatch, tmp_path, apparatus
):
    captures = _install_capture(monkeypatch)

    def fail(raw):
        assert (tmp_path / "session" / "raw" / "manifest.json").is_file()
        raise RuntimeError("synthetic quality diagnosis failure")

    monkeypatch.setattr(module, "assess_recording_quality", fail)
    result = _run(tmp_path / "session", apparatus, wav=False)
    assert result.status == "failed"
    assert len(captures) == 1
    assert result.quality_diagnostics is None
    assert result.response is None
    assert result.levels["input"]["state"] == "finite"
    assert result.failure.error_type == "RuntimeError"
    raw = _raw(result.path)
    assert raw.samples.tobytes() == captures[0].samples.tobytes()
    assert raw.acquisition["status"] == "valid"
    index = load_measurement_session(result.path)
    assert index["status"] == "failed"
    assert index["quality_diagnostics"] is None


@pytest.mark.parametrize("outcome", ["cancelled", "stopped"])
def test_capture_cancellation_preserves_available_diagnostics_without_ir(
    monkeypatch, tmp_path, apparatus, outcome
):
    control = AcquisitionControl()

    def cancelled(capture):
        if outcome == "cancelled":
            control.cancel()
        else:
            control.request_stop()
        return replace(
            capture,
            outcome=outcome,
            reasons=("synthetic user interruption",),
            samples=capture.samples[:13],
            submitted_samples=13,
            callback_frames=13,
            callbacks=(CallbackRecord(0, 0, 13, 0, 13, 0, 13, 1.0, 1.02, 1.01),),
            playback_completed=False,
            finished_callback_received=False,
        )

    captures = _install_capture(monkeypatch, cancelled)
    result = _run(tmp_path / "session", apparatus, control=control, wav=False)
    assert result.status == "cancelled"
    assert len(captures) == 1
    assert result.response is None
    raw = _raw(result.path)
    assert raw.samples.tobytes() == captures[0].samples.tobytes()
    assert raw.acquisition["status"] == "invalid"
    assert result.levels["input"]["sample_count"] == 13
    assert result.quality_diagnostics == module.assess_recording_quality(raw)
    assert (
        load_measurement_session(result.path)["quality_diagnostics"] == result.quality_diagnostics
    )


def test_legacy_session_remains_readable_without_retroactive_quality_diagnostics(
    monkeypatch, tmp_path, apparatus
):
    _install_capture(monkeypatch)
    result = _run(tmp_path / "session", apparatus, wav=False)
    document = _document(result.path)
    report = document.pop("quality_diagnostics")
    document.pop("calibration_selection")
    document.pop("delay_analysis")
    document["settings"].pop("delay")
    document["schema_version"] = "1.0.0"
    for warning in report["warnings"]:
        document["warnings"].remove(warning)
    (result.path / "session.json").write_text(json.dumps(document), encoding="utf-8")

    def forbidden(*args, **kwargs):
        pytest.fail("legacy session must not be reinterpreted by new quality diagnostics")

    monkeypatch.setattr(session_module, "validate_quality_report", forbidden)
    restored = load_measurement_session(result.path)
    assert restored["schema_version"] == "1.0.0"
    assert "quality_diagnostics" not in restored
    assert restored["status"] == "completed"
    assert restored["result_verified"] is True


@pytest.mark.parametrize(
    "damage", ["missing", "null", "old_with_report", "warning_missing", "warning_duplicate"]
)
def test_loader_requires_new_report_and_exactly_once_report_warnings(
    monkeypatch, tmp_path, apparatus, damage
):
    _install_capture(monkeypatch)
    result = _run(tmp_path / "session", apparatus, wav=False)
    assert result.status == "completed", result.reasons
    document = _document(result.path)
    if damage == "missing":
        del document["quality_diagnostics"]
    elif damage == "null":
        document["quality_diagnostics"] = None
    elif damage == "old_with_report":
        document["schema_version"] = "1.0.0"
    elif damage == "warning_missing":
        document["warnings"].remove(document["quality_diagnostics"]["warnings"][0])
    else:
        document["warnings"].append(document["quality_diagnostics"]["warnings"][0])
    (result.path / "session.json").write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(StorageError):
        load_measurement_session(result.path)


@pytest.mark.parametrize("damage", ["rms", "count", "bounds", "warning"])
def test_loader_validates_saved_quality_against_raw_not_only_warning_copy(
    monkeypatch, tmp_path, apparatus, damage
):
    _install_capture(monkeypatch)
    result = _run(tmp_path / "session", apparatus, wav=False)
    document = _document(result.path)
    report = document["quality_diagnostics"]
    if damage == "rms":
        report["input_levels"]["rms_fs"] *= 1.01
    elif damage == "count":
        report["input_levels"]["sample_count"] += 1
    elif damage == "bounds":
        report["windows"]["pre"]["stop_sample"] += 1
    else:
        warning = report["warnings"][0]
        index = document["warnings"].index(warning)
        warning["code"] = "invented_quality_warning"
        document["warnings"][index] = dict(warning)
    (result.path / "session.json").write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(StorageError):
        load_measurement_session(result.path)


def test_loader_accepts_declared_rms_rounding_tolerance_without_altering_saved_report(
    monkeypatch, tmp_path, apparatus
):
    _install_capture(monkeypatch)
    result = _run(tmp_path / "session", apparatus, wav=False)
    document = _document(result.path)
    report = document["quality_diagnostics"]
    report["input_levels"]["rms_fs"] *= 1 + 2e-13
    (result.path / "session.json").write_text(json.dumps(document), encoding="utf-8")
    loaded = load_measurement_session(result.path)
    assert loaded["quality_diagnostics"] == report
    assert loaded["status"] == "completed"


def test_missing_portable_wav_reports_warning_without_invalidating_quality_or_numeric_data(
    monkeypatch, tmp_path, apparatus
):
    _install_capture(monkeypatch)
    result = _run(tmp_path / "session", apparatus)
    assert result.status == "completed", result.reasons
    final = load_bundle(result.path / "result")
    artifact = next(
        item for item in final.artifacts if item["source_id"] == result.response_record_id
    )
    (final.path / artifact["path"]).unlink()
    loaded = load_measurement_session(result.path)
    assert loaded["status"] == "completed"
    assert loaded["result_verified"] is True
    assert loaded["bundle_warnings"]
    assert loaded["quality_diagnostics"] == result.quality_diagnostics
    restored = load_bundle(final.path)
    assert (
        restored.records[result.response_record_id].samples.tobytes()
        == result.response.samples.tobytes()
    )


@pytest.fixture
def saved_calibration(monkeypatch, tmp_path, apparatus, request):
    """同じ実励振で3標本遅延を5回取得した、実保存形式の合成校正。"""
    setup = LoopbackSetup(
        driver="generic synthetic driver",
        driver_version="1",
        driver_buffer="declared 64 samples",
        input_mode="line",
        input_gain="0 dB",
        output_gain="0 dB",
        dsp="bypassed",
        connection_id="synthetic-connection-1",
    )
    counter = 0

    def delayed(capture):
        nonlocal counter
        counter += 1
        values = np.pad(capture.excitation.samples[:-3] * np.float32(0.5), (3, 0))
        return replace(capture, samples=values, stream_id=f"calibration-stream-{counter}")

    _install_capture(monkeypatch, delayed)
    monkeypatch.setattr(loopback_module, "acquire", module.acquire)
    run = loopback_module.run_loopback(
        tmp_path / "loopback",
        *apparatus,
        setup=setup,
        enable_asio=True,
        wav=getattr(request, "param", False),
    )
    assert run.status == "completed", run.reasons
    assert run.calibration.stable
    selected = load_measurement_calibration(
        run.calibration_bundle_path,
        run.calibration_record_id,
        continue_block_id=run.block_id,
    )
    return run, selected, setup


def _capture_delayed(monkeypatch, delay):
    def delayed(capture):
        values = np.pad(capture.excitation.samples[:-delay] * np.float32(0.5), (delay, 0))
        return replace(capture, samples=values)

    return _install_capture(monkeypatch, delayed)


@pytest.mark.parametrize("acoustic_delay", [1, 8])
def test_selected_calibration_preserves_raw_ir_and_all_reference_history(
    monkeypatch, tmp_path, apparatus, saved_calibration, acoustic_delay
):
    run, selected, setup = saved_calibration
    before = {
        item.relative_to(run.path).as_posix(): item.read_bytes()
        for item in run.path.rglob("*")
        if item.is_file()
    }
    captures = _capture_delayed(monkeypatch, acoustic_delay)

    def no_redesign(*args, **kwargs):
        pytest.fail("explicit saved calibration must reuse its actual inverse coefficients")

    monkeypatch.setattr(module, "design_inverse", no_redesign)
    result = _run(
        tmp_path / "measurement",
        apparatus,
        setup=setup.to_dict(),
        calibration_selection=selected,
    )
    assert result.status == "completed", result.reasons
    assert len(captures) == 1
    assert result.failure is None
    summary = result.delay_analysis
    assert summary["status"] == "applied"
    assert summary["estimate"]["lag_samples"] == pytest.approx(acoustic_delay, abs=1e-8)
    assert summary["reference"]["median_samples"] == pytest.approx(3, abs=1e-8)
    assert summary["residual_delay_samples"] == pytest.approx(acoustic_delay - 3, abs=1e-8)
    assert summary["residual_delay_s"] == pytest.approx((acoustic_delay - 3) / 1024, abs=1e-11)
    raw = _raw(result.path)
    assert raw.samples.tobytes() == captures[0].samples.tobytes()
    assert raw.acquisition["context"].block_id == run.block_id
    assert raw.acquisition["context"].stream_id == captures[0].stream_id
    assert raw.acquisition["context"].restart_verified is False
    child = load_bundle(result.path / "delay-analysis")
    ids = summary["record_ids"]
    correction = child.records[ids["correction"]]
    assert isinstance(correction, DelayCorrection)
    assert correction.calibration is child.records[ids["calibration"]]
    assert correction.estimate is child.records[ids["estimate"]]
    assert correction.view.source is child.records[ids["response"]]
    assert correction.samples.tobytes() == result.response.samples.tobytes()
    np.testing.assert_allclose(
        correction.times_s,
        correction.view.times_s - correction.calibration.delay_s,
        rtol=0,
        atol=2e-17,
    )
    assert correction.calibration.provisional is True
    assert correction.calibration.valid_count == 5
    assert len(correction.calibration.trials) == 5
    assert "restart_unverified" in correction.compatibility.notices
    assert child.artifacts == ()
    for identifier, values in selected.source.arrays.items():
        assert child.arrays[identifier].dtype == values.dtype
        assert child.arrays[identifier].tobytes() == values.tobytes()
    assert {
        item.relative_to(run.path).as_posix(): item.read_bytes()
        for item in run.path.rglob("*")
        if item.is_file()
    } == before
    original = load_bundle(result.path / "result")
    artifact = next(
        item for item in original.artifacts if item["source_id"] == result.response_record_id
    )
    _, wav = wavfile.read(original.path / artifact["path"])
    assert wav.tobytes() == result.response.samples.astype(np.float32).tobytes()
    # 派生bundleは選択元の全数値graphを持ち、後日の外部source参照を必要としない。
    shutil.rmtree(run.path)
    loaded = load_measurement_session(result.path)
    assert loaded["delay_analysis"] == summary
    assert loaded["calibration_selection"] == selected.to_dict()


def test_unselected_measurement_does_not_infer_a_peak_or_calibration(
    monkeypatch, tmp_path, apparatus
):
    _install_capture(monkeypatch)

    def forbidden(*args, **kwargs):
        pytest.fail("unselected measurement must not infer or apply a calibration")

    monkeypatch.setattr(calibration_module, "estimate_peak_delay", forbidden)
    result = _run(tmp_path / "session", apparatus, wav=False)
    assert result.status == "completed"
    assert result.calibration_selection is None
    assert result.delay_analysis is None
    assert not (result.path / "delay-analysis").exists()
    assert _raw(result.path).acquisition["context"] is None


@pytest.mark.parametrize(
    "change",
    [
        "missing_setup",
        "partial_setup",
        "connection",
        "driver",
        "buffer",
        "excitation",
        "alpha",
        "level_check",
    ],
)
def test_selected_calibration_request_mismatch_is_rejected_before_audio(
    monkeypatch, tmp_path, apparatus, saved_calibration, change
):
    _, selected, setup = saved_calibration
    calls = _install_capture(monkeypatch)
    options = {"setup": setup.to_dict(), "calibration_selection": selected, "wav": False}
    if change == "missing_setup":
        options["setup"] = None
    elif change == "partial_setup":
        del options["setup"]["driver_buffer"]
    elif change == "connection":
        options["setup"]["connection_id"] = "new physical attachment declaration"
    elif change == "driver":
        options["setup"]["driver_version"] = "changed"
    elif change == "buffer":
        options["acquisition_config"] = AcquisitionConfig(blocksize=64)
    elif change == "excitation":
        original = apparatus[0]
        altered = StoredExcitation(original.samples * np.float32(0.5), original.measurement_config)
        apparatus = (altered, *apparatus[1:])
    elif change == "alpha":
        options["inverse_config"] = InverseConfig(regularization_alpha=1e-5)
    else:
        options["mode"] = "level_check"
    with pytest.raises((TypeError, ValueError)):
        _run(tmp_path / "measurement", apparatus, **options)
    assert calls == []
    assert not (tmp_path / "measurement").exists()


@pytest.mark.parametrize(
    "change,reason",
    [
        ("reported", "configuration_mismatch"),
        ("live_inventory", "configuration_mismatch"),
        ("stream", "acoustic_stream_reuses_loopback"),
    ],
)
def test_postcapture_incompatibility_keeps_raw_and_ir_without_correction(
    monkeypatch, tmp_path, apparatus, saved_calibration, change, reason
):
    _, selected, setup = saved_calibration

    def changed(capture):
        if change == "reported":
            return replace(capture, reported_input_latency_s=0.03)
        if change == "live_inventory":
            # acquire は同じ機器一覧でも、実際に再列挙した OS・ライブラリ版を返す。
            live = replace(capture.inventory, platform="updated OS", portaudio_version=2)
            assert live.catalog_fingerprint == capture.inventory.catalog_fingerprint
            return replace(capture, inventory=live)
        return replace(capture, stream_id=selected.calibration.trials[0].context.stream_id)

    calls = _install_capture(monkeypatch, changed)
    result = _run(
        tmp_path / "measurement",
        apparatus,
        setup=setup.to_dict(),
        calibration_selection=selected,
        wav=False,
    )
    assert len(calls) == 1
    assert result.status == "failed"
    assert result.response is not None
    assert _raw(result.path).acquisition["status"] == "valid"
    assert result.delay_analysis["status"] == "unavailable"
    assert reason in result.delay_analysis["compatibility"]["reasons"]
    assert result.delay_analysis["record_ids"]["correction"] is None
    assert result.delay_analysis["failure"] is not None
    assert load_measurement_session(result.path)["status"] == "failed"


@pytest.mark.parametrize(
    "gain_notes",
    [{}, {"input_gain": None}, {"output_gain": "0 dB"}, {"input_gain": "+35", "output_gain": "−6"}],
)
def test_measure_with_optional_gain_notes_preserves_delay_and_actual_setup(
    monkeypatch, tmp_path, apparatus, saved_calibration, gain_notes
):
    _, selected, setup = saved_calibration
    declared = setup.to_dict()
    del declared["input_gain"], declared["output_gain"]
    declared.update(gain_notes)
    _capture_delayed(monkeypatch, 8)
    result = _run(
        tmp_path / "measurement",
        apparatus,
        setup=declared,
        calibration_selection=selected,
        wav=False,
    )
    loaded = load_measurement_session(result.path)
    assert loaded["status"] == "completed"
    assert loaded["setup"] == declared
    delay = loaded["delay_analysis"]
    assert delay["residual_delay_samples"] == pytest.approx(5, abs=1e-8)
    assert delay["compatibility"]["path_difference"] is False
    assert "path_difference_reference_only" not in delay["compatibility"]["notices"]
    raw = _raw(result.path)
    assert json.loads(raw.acquisition["flags"]["pyrir_measurement_setup_v1"]) == declared
    assert dict(raw.acquisition["context"].path) == {
        "input_mode": setup.input_mode,
        "dsp": setup.dsp,
        **{k: v for k, v in gain_notes.items() if v is not None},
    }


def test_path_and_acoustic_search_differences_are_notices_not_silent_rejection(
    monkeypatch, tmp_path, apparatus, saved_calibration
):
    _, selected, setup = saved_calibration
    _capture_delayed(monkeypatch, 8)
    setup = replace(setup, input_mode="microphone", input_gain="declared microphone gain")
    search = DelayConfig(search_start_s=4 / 1024, search_stop_s=12 / 1024)
    result = _run(
        tmp_path / "measurement",
        apparatus,
        setup=setup.to_dict(),
        calibration_selection=selected,
        delay_config=search,
        wav=False,
    )
    assert result.status == "completed", result.reasons
    compatibility = result.delay_analysis["compatibility"]
    assert compatibility["path_difference"] is True
    assert "path_difference_reference_only" in compatibility["notices"]
    assert "acoustic_search_differs" in compatibility["notices"]
    assert result.delay_analysis["residual_delay_samples"] == pytest.approx(5, abs=1e-8)
    assert load_measurement_session(result.path)["delay_analysis"] == result.delay_analysis


def test_unavailable_correction_does_not_waive_declared_request_match(
    monkeypatch, tmp_path, apparatus, saved_calibration
):
    _, selected, setup = saved_calibration
    _install_capture(monkeypatch, lambda capture: replace(capture, reported_input_latency_s=0.03))
    result = _run(
        tmp_path / "measurement",
        apparatus,
        setup=setup.to_dict(),
        calibration_selection=selected,
        wav=False,
    )
    assert result.delay_analysis["status"] == "unavailable"
    document = _document(result.path)
    reference = document["calibration_selection"]["reference_context"]["configuration"]
    next(entry for entry in reference if entry[0] == "driver_version")[1] = "edited"
    (result.path / "session.json").write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(StorageError, match="acoustic request differs from selected calibration"):
        load_measurement_session(result.path)


def test_unresolved_peak_retains_zero_ir_and_explicit_unavailable_difference(
    monkeypatch, tmp_path, apparatus, saved_calibration
):
    _, selected, setup = saved_calibration
    _install_capture(
        monkeypatch, lambda capture: replace(capture, samples=np.zeros_like(capture.samples))
    )
    result = _run(
        tmp_path / "measurement",
        apparatus,
        setup=setup.to_dict(),
        calibration_selection=selected,
        wav=False,
    )
    assert result.status == "failed"
    assert np.all(result.response.samples == 0)
    assert _raw(result.path).acquisition["status"] == "valid"
    summary = result.delay_analysis
    assert summary["status"] == "unavailable"
    assert summary["estimate"]["status"] == "zero_search_signal"
    assert summary["estimate"]["lag_samples"] is None
    assert summary["residual_delay_samples"] is None
    assert summary["failure"] is not None
    assert load_measurement_session(result.path)["delay_analysis"] == summary


@pytest.mark.parametrize(
    "interruption", ["save_failure", "progress_cancel", "progress_failure", "peak_interrupt"]
)
def test_late_delay_failure_or_cancellation_preserves_normal_result(
    monkeypatch, tmp_path, apparatus, saved_calibration, interruption
):
    _, selected, setup = saved_calibration
    calls = _capture_delayed(monkeypatch, 8)
    control = AcquisitionControl()

    def fail(*args, **kwargs):
        assert (tmp_path / "measurement" / "result" / "manifest.json").is_file()
        if interruption == "peak_interrupt":
            raise KeyboardInterrupt("synthetic interrupt during delay estimation")
        raise OSError("synthetic failure while saving delay analysis")

    def progress(event):
        if event["phase"] == "save_delay_analysis":
            if interruption == "progress_cancel":
                control.cancel()
            elif interruption == "progress_failure":
                raise ValueError("synthetic delay progress callback failure")

    if interruption == "save_failure":
        monkeypatch.setattr(module, "save_measurement_delay", fail)
    elif interruption == "peak_interrupt":
        monkeypatch.setattr(calibration_module, "estimate_peak_delay", fail)
    result = _run(
        tmp_path / "measurement",
        apparatus,
        setup=setup.to_dict(),
        calibration_selection=selected,
        control=control,
        progress=progress,
        wav=False,
    )
    assert len(calls) == 1
    assert result.status == (
        "failed" if interruption in ("save_failure", "progress_failure") else "cancelled"
    )
    assert result.response is not None
    assert result.failure is None
    raw = _raw(result.path)
    assert raw.samples.tobytes() == calls[0].samples.tobytes()
    assert raw.acquisition["status"] == "valid"
    final = load_bundle(result.path / "result")
    assert not any(isinstance(item, OperationFailure) for item in final.records.values())
    if interruption == "peak_interrupt":
        assert result.delay_analysis["failure"]["error_type"] == "KeyboardInterrupt"
        assert result.delay_analysis["status"] == "unavailable"
    else:
        assert result.delay_analysis is None
        assert not (result.path / "delay-analysis").exists()
        prefix = "save_delay_analysis:" if interruption == "save_failure" else "delay_analysis:"
        assert any(item.startswith(prefix) for item in result.reasons)
        if interruption in ("progress_cancel", "progress_failure"):
            assert not any(item.startswith("save_delay_analysis:") for item in result.reasons)
    assert load_measurement_session(result.path)["status"] == result.status


def test_quality_schema_1_1_remains_readable_without_calibration_fields(
    monkeypatch, tmp_path, apparatus
):
    _install_capture(monkeypatch)
    result = _run(tmp_path / "session", apparatus, wav=False)
    document = _document(result.path)
    document["schema_version"] = "1.1.0"
    document.pop("calibration_selection")
    document.pop("delay_analysis")
    document["settings"].pop("delay")
    (result.path / "session.json").write_text(json.dumps(document), encoding="utf-8")

    def forbidden(*args, **kwargs):
        pytest.fail("schema 1.1 must not infer a calibration")

    monkeypatch.setattr(session_module, "validate_measurement_delay", forbidden)
    loaded = load_measurement_session(result.path)
    assert loaded["quality_diagnostics"] == result.quality_diagnostics
    assert "calibration_selection" not in loaded
    assert "delay_analysis" not in loaded
    assert "delay" not in loaded["settings"]


def test_selected_source_budget_is_checked_before_audio(
    monkeypatch, tmp_path, apparatus, saved_calibration
):
    _, selected, setup = saved_calibration
    calls = _install_capture(monkeypatch)
    budget = 2 * selected.to_dict()["source_array_bytes"] - 1
    with pytest.raises(MemoryError):
        _run(
            tmp_path / "measurement",
            apparatus,
            setup=setup.to_dict(),
            calibration_selection=selected,
            inverse_config=InverseConfig(memory_budget_bytes=budget),
            wav=False,
        )
    assert calls == []
    assert not (tmp_path / "measurement").exists()


@pytest.mark.parametrize("interrupt", [False, True])
def test_context_construction_failure_saves_unmodified_acquisition_in_result(
    monkeypatch, tmp_path, apparatus, saved_calibration, interrupt
):
    _, selected, setup = saved_calibration
    calls = _capture_delayed(monkeypatch, 8)

    def fail(*args, **kwargs):
        if interrupt:
            raise KeyboardInterrupt("synthetic context interruption")
        raise ValueError("synthetic context construction failure")

    monkeypatch.setattr(module, "build_loopback_context", fail)
    result = _run(
        tmp_path / "measurement",
        apparatus,
        setup=setup.to_dict(),
        calibration_selection=selected,
        wav=False,
    )
    assert len(calls) == 1
    assert result.status == ("cancelled" if interrupt else "failed")
    assert result.response is None
    assert result.delay_analysis is None
    assert result.failure.operation == "calibration_context"
    assert result.raw_bundle_path is None
    final = load_bundle(result.path / "result")
    raw = next(item for item in final.roots if isinstance(item, Recording))
    assert raw.acquisition["context"] is None
    assert raw.acquisition["status"] == "valid"
    assert raw.samples.tobytes() == calls[0].samples.tobytes()
    assert load_measurement_session(result.path)["status"] == result.status


@pytest.mark.parametrize("saved_calibration", [True], indirect=True)
def test_selected_source_missing_wav_is_not_confused_with_failed_numeric_reference(
    monkeypatch, tmp_path, apparatus, saved_calibration
):
    run, selected, setup = saved_calibration
    original = selected.source
    artifact = next(item for item in original.artifacts if item["status"] == "written")
    (original.path / artifact["path"]).unlink()
    selected = load_measurement_calibration(
        original.path, run.calibration_record_id, continue_block_id=run.block_id
    )
    _capture_delayed(monkeypatch, 8)
    result = _run(
        tmp_path / "measurement",
        apparatus,
        setup=setup.to_dict(),
        calibration_selection=selected,
        wav=False,
    )
    assert result.status == "completed", result.reasons
    assert any(item.get("source_role") == "selected_calibration" for item in result.warnings)
    assert load_bundle(result.path / "delay-analysis").artifacts == ()
    assert load_measurement_session(result.path)["delay_analysis"] == result.delay_analysis


@pytest.mark.parametrize(
    "damage",
    [
        "selected_version",
        "applied_runtime",
        "residual",
        "setup",
        "child_path",
        "search",
        "numeric_file",
    ],
)
def test_measurement_loader_rejects_calibration_index_or_child_mismatch(
    monkeypatch, tmp_path, apparatus, saved_calibration, damage
):
    _, selected, setup = saved_calibration
    _capture_delayed(monkeypatch, 8)
    result = _run(
        tmp_path / "measurement",
        apparatus,
        setup=setup.to_dict(),
        calibration_selection=selected,
        wav=False,
    )
    assert result.status == "completed", result.reasons
    document = _document(result.path)
    if damage == "selected_version":
        document["calibration_selection"]["calibration"]["version"] += 1
    elif damage == "applied_runtime":
        reference = document["calibration_selection"]["reference_context"]["configuration"]
        next(entry for entry in reference if entry[0] == "os")[1] = "edited after correction"
    elif damage == "residual":
        document["delay_analysis"]["residual_delay_samples"] += 1
    elif damage == "setup":
        document["setup"]["input_gain"] = "changed after acquisition"
    elif damage == "child_path":
        document["delay_analysis"]["bundle"]["path"] = "../external"
    elif damage == "search":
        document["settings"]["delay"]["search_start_s"] = -0.05
    else:
        next((result.path / "delay-analysis" / "arrays").glob("*.npy")).unlink()
    (result.path / "session.json").write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(StorageError):
        load_measurement_session(result.path)
