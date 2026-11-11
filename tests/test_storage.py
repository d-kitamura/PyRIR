"""公開保存APIの往復・共有参照・失敗分離を、実際の小さい解析結果で確認する。

保存前後の値はdtypeとpayload byteで照合する。理論値との近似一致を
保存時の精度損失の許可へ流用しない。逆設計・FFT・ピーク推定を再実行して
復元したように見せる実装は、読込み時の禁止呼出しで検出する。
"""

import dataclasses
import hashlib
import json
import math
import shutil
import struct
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from scipy.io import wavfile

from pyrir.analysis import frequency_response
from pyrir.calibration import AcquisitionContext, LoopbackTrial, summarize_loopback
from pyrir.config import IRWindowConfig, MeasurementConfig, SpectrumConfig
from pyrir.correction import apply_delay_correction, correct_frequency_response
from pyrir.delay import estimate_peak_delay
from pyrir.excitation import generate_excitation
from pyrir.inverse import InverseResourceError, design_inverse, estimate_impulse_response
from pyrir.storage import (
    OperationFailure,
    Recording,
    RecordMetadata,
    StorageError,
    StorageResourceError,
    StorageWriteError,
    StoredExcitation,
    ir_wav_formats,
    load_bundle,
    save_bundle,
)
from pyrir.windowing import prepare_impulse_response

_CONFIGURATION = (
    ("os", "synthetic-os"),
    ("driver", "synthetic-driver"),
    ("driver_version", "1"),
    ("audio_library", "synthetic-api"),
    ("audio_library_version", "1"),
    ("host_api", "synthetic-host"),
    ("host_mode", "exclusive"),
    ("device", "synthetic-interface"),
    ("input_channel", "0"),
    ("output_channel", "0"),
    ("buffer", "128 frames"),
    ("lifecycle", "open/start/stop/close each trial"),
    ("clock", "declared common synthetic clock"),
    ("conversion", "none"),
)
_PATH = (
    ("input_mode", "line"),
    ("input_gain", "0 dB"),
    ("output_gain", "0 dB"),
    ("dsp", "none"),
)


def _context(stream):
    return AcquisitionContext(
        block_id="storage-test-block",
        stream_id=stream,
        configuration=_CONFIGURATION,
        path=_PATH,
        restart_verified=False,
    )


def _assert_exact(before, after, seen=None):
    """オブジェクト全体のndarrayを含む==は使わず、各constructor値を照合する。"""
    if seen is None:
        seen = set()
    pair = (id(before), id(after))
    if pair in seen:
        return
    seen.add(pair)
    assert type(after) is type(before)
    if isinstance(before, np.ndarray):
        assert after.dtype == before.dtype
        assert after.shape == before.shape
        assert after.tobytes() == before.tobytes()
        assert not after.flags.writeable
        assert after.flags.c_contiguous
    elif dataclasses.is_dataclass(before):
        for field in dataclasses.fields(before):
            _assert_exact(getattr(before, field.name), getattr(after, field.name), seen)
    elif isinstance(before, dict):
        assert after.keys() == before.keys()
        for key, value in before.items():
            _assert_exact(value, after[key], seen)
    elif isinstance(before, (tuple, list)):
        assert len(after) == len(before)
        for first, second in zip(before, after, strict=True):
            _assert_exact(first, second, seen)
    elif isinstance(before, float):
        if math.isnan(before):
            assert math.isnan(after)
        else:
            assert struct.pack("<d", after) == struct.pack("<d", before)
    else:
        assert after == before


@pytest.fixture(scope="module")
def graph():
    config = MeasurementConfig(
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
    output = generate_excitation(config)
    design = design_inverse(output, config, recording_samples=output.size + 7)
    electrical_ir = estimate_impulse_response(output, design)
    electrical = estimate_peak_delay(electrical_ir)
    acoustic_ir = estimate_impulse_response(np.pad(output, (7, 0)), design)
    acoustic = estimate_peak_delay(acoustic_ir)
    assert electrical.status == acoustic.status == "success"
    trials = tuple(
        LoopbackTrial(
            trial_id=f"trial-{index}",
            estimate=electrical,
            context=_context(f"loopback-{index}"),
            acquisition_status="valid" if index < 5 else "unknown",
        )
        for index in range(6)
    )
    calibration = summarize_loopback(trials, calibration_id="storage-calibration", version=3)
    assert calibration.status == "stable_provisional"
    assert len(calibration.exclusions) == 1
    view = prepare_impulse_response(
        acoustic_ir,
        IRWindowConfig(start_lag_samples=-2, stop_lag_samples=64, taper_alpha=0.25),
    )
    response = frequency_response(view, SpectrumConfig(fft_length=128))
    correction = apply_delay_correction(view, acoustic, calibration, _context("acoustic"))
    corrected = correct_frequency_response(response, correction)
    roots = (corrected, correction, response, view, acoustic, calibration, trials[-1])
    return SimpleNamespace(
        config=config,
        output=output,
        design=design,
        acoustic_ir=acoustic_ir,
        calibration=calibration,
        roots=roots,
    )


@pytest.fixture(scope="module")
def saved_graph(graph, tmp_path_factory):
    destination = tmp_path_factory.mktemp("complete-graph") / "measurement"
    save_bundle(destination, graph.roots, wav=False, notes="合成データの保存試験")
    return destination


def _manifest(path):
    return json.loads((path / "manifest.json").read_text(encoding="utf-8"))


def _write_manifest(path, manifest):
    (path / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, allow_nan=False), encoding="utf-8"
    )


def _copy_bundle(source, tmp_path):
    destination = tmp_path / "copied"
    shutil.copytree(source, destination)
    return destination


def test_complete_pipeline_roundtrip_preserves_every_field_and_identity(graph, saved_graph):
    loaded = load_bundle(saved_graph)
    assert loaded.manifest["notes"] == "合成データの保存試験"
    assert loaded.warnings == ()
    _assert_exact(graph.roots, loaded.roots)
    corrected, correction, response, view, acoustic, calibration, excluded = loaded.roots
    assert corrected.response is response
    assert corrected.correction is correction
    assert response.view is correction.view is view
    assert view.source is acoustic.source
    assert correction.estimate is acoustic
    assert correction.calibration is calibration
    assert calibration.trials[-1] is excluded
    assert calibration.valid_count == 5
    assert calibration.provisional is True
    assert len({id(trial.estimate) for trial in calibration.trials}) == 1
    assert calibration.trials[0].estimate.source.design is acoustic.source.design


def test_loading_does_not_redesign_fft_or_reestimate(saved_graph, monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("reading must not recompute numerical analysis")

    monkeypatch.setattr("pyrir.inverse.design_inverse", forbidden)
    monkeypatch.setattr("pyrir.inverse.estimate_impulse_response", forbidden)
    monkeypatch.setattr("pyrir.delay.estimate_peak_delay", forbidden)
    monkeypatch.setattr("scipy.fft.rfft", forbidden)
    monkeypatch.setattr("scipy.fft.irfft", forbidden)
    loaded = load_bundle(saved_graph)
    assert len(loaded.roots) == 7


def test_raw_float64_retains_signed_zero_extremes_and_nan_payload(tmp_path):
    payload = np.array(
        [0, 0x8000000000000000, 1, 0x7FF8000000000042, 0xFFF0000000000000],
        dtype=np.uint64,
    )
    samples = payload.view(np.float64)
    acquisition = {
        "status": "invalid",
        "completion": "partial",
        "expected_samples": 128,
        "captured_at": None,
        "source_dtype": "<f8",
        "encoding": None,
        "context": None,
        "reasons": ["synthetic interrupted acquisition with nonfinite evidence"],
        "flags": {"overflow": "reported"},
    }
    recording = Recording(samples, 48000.5, acquisition=acquisition)
    saved = save_bundle(tmp_path / "raw", [recording])
    assert not saved.all_wavs_written
    assert saved.warnings
    loaded = load_bundle(saved.path)
    assert loaded.warnings
    _assert_exact(recording, loaded.roots[0])
    assert loaded.roots[0].samples.view(np.uint64).tolist() == payload.tolist()
    assert samples.view(np.uint64).tolist() == payload.tolist()


def test_acquired_float32_and_analysis_float64_stay_distinct(tmp_path, graph):
    output = StoredExcitation(graph.output, graph.config)
    acquired = np.array([-0.0, 0.5, -0.125], dtype=np.float32)
    recording = Recording(
        acquired.astype(np.float64),
        graph.config.sample_rate_hz,
        excitation=output,
        acquired_samples=acquired,
    )
    saved = save_bundle(tmp_path / "raw", [recording], wav=False)
    restored = load_bundle(saved.path).roots[0]
    _assert_exact(recording, restored)
    assert restored.samples.dtype == np.float64
    assert restored.acquired_samples.dtype == np.float32
    assert restored.acquisition["status"] == "unknown"
    assert restored.acquisition["source_dtype"] is None


def _identified_recording(impulse_response, stream):
    """実際の取得境界に相当する情報を、数値解析結果とは別の容器に保持する。"""
    acquired = impulse_response.recording.astype(np.float32)
    return Recording(
        impulse_response.recording,
        impulse_response.sample_rate_hz,
        acquired_samples=acquired,
        acquisition={
            "status": "valid",
            "completion": "complete",
            "expected_samples": acquired.size,
            "captured_at": "2026-01-02T03:04:05Z",
            "source_dtype": "<f4",
            "encoding": "float32",
            "context": _context(stream),
            "reasons": [],
            "flags": {"overflow": "not reported"},
        },
    )


def test_explicit_recording_binding_preserves_acquisition_through_resave(tmp_path, graph):
    impulse_response = graph.acoustic_ir
    recording = _identified_recording(impulse_response, "bound-stream")
    saved = save_bundle(
        tmp_path / "bound",
        [impulse_response],
        recording_sources=[(impulse_response, recording)],
        wav=False,
    )
    loaded = load_bundle(saved.path)
    ir_record = next(r for r in loaded.manifest["records"] if r["kind"] == "impulse_response")
    recording_id = ir_record["recording_id"]
    _assert_exact(recording, loaded.records[recording_id])
    _assert_exact(impulse_response, loaded.roots[0])
    assert len([r for r in loaded.manifest["records"] if r["kind"] == "recording"]) == 1

    # 再保存はIRから取得情報を再推測せず、取得時float32を含む元の正本を保つ。
    copied = save_bundle(tmp_path / "bound-again", loaded, wav=False)
    reloaded = load_bundle(copied.path)
    _assert_exact(recording, reloaded.records[recording_id])
    assert reloaded.arrays.keys() == loaded.arrays.keys()
    for identifier, original in loaded.arrays.items():
        _assert_exact(original, reloaded.arrays[identifier])


@pytest.mark.parametrize("bind", [False, True])
def test_equal_recording_values_do_not_merge_separate_measurements(tmp_path, graph, bind):
    first_ir = graph.acoustic_ir
    second_ir = estimate_impulse_response(first_ir.recording, graph.design)
    first = _identified_recording(first_ir, "first-stream")
    second = _identified_recording(second_ir, "second-stream")
    kwargs = {"recording_sources": [(first_ir, first), (second_ir, second)]} if bind else {}
    roots = [first_ir, second_ir] if bind else [first_ir, first, second]
    saved = save_bundle(tmp_path / "separate", roots, wav=False, **kwargs)
    loaded = load_bundle(saved.path)
    recordings = [
        loaded.records[r["id"]] for r in loaded.manifest["records"] if r["kind"] == "recording"
    ]
    assert len(recordings) == (2 if bind else 3)
    assert len({id(recording) for recording in recordings}) == len(recordings)
    assert len({id(recording.samples) for recording in recordings}) == len(recordings)
    contexts = {
        recording.acquisition["context"].stream_id
        for recording in recordings
        if recording.acquisition["context"] is not None
    }
    assert contexts == {"first-stream", "second-stream"}
    if not bind:
        # 配列の値が一致するだけではIR側のunknownを「取得済み」へ昇格させない。
        assert sum(r.acquisition["status"] == "unknown" for r in recordings) == 1


@pytest.mark.parametrize("mismatch", ["value", "signed-zero", "dtype", "rate", "unreferenced"])
def test_explicit_recording_binding_rejects_mismatched_evidence(tmp_path, graph, mismatch):
    impulse_response = graph.acoustic_ir
    samples = impulse_response.recording.copy()
    rate = impulse_response.sample_rate_hz
    bound_ir = impulse_response
    if mismatch == "value":
        samples[-1] += 0.125
    elif mismatch == "signed-zero":
        assert samples[0] == 0 and not np.signbit(samples[0])
        samples[0] = -0.0
    elif mismatch == "dtype":
        samples = samples.astype(np.float32)
    elif mismatch == "rate":
        rate += 1
    else:
        bound_ir = estimate_impulse_response(impulse_response.recording, graph.design)
    recording = Recording(samples, rate)
    destination = tmp_path / "invalid-binding"
    with pytest.raises(ValueError):
        save_bundle(
            destination,
            [impulse_response],
            recording_sources=[(bound_ir, recording)],
            wav=False,
        )
    assert not destination.exists()


@pytest.mark.parametrize("invalid", ["duplicate", "wrong-pair", "loaded-bundle"])
def test_recording_binding_rejects_ambiguous_or_replaced_relations(
    tmp_path, graph, saved_graph, invalid
):
    impulse_response = graph.acoustic_ir
    recording = _identified_recording(impulse_response, "binding-validation")
    roots = [impulse_response]
    bindings = [(impulse_response, recording)]
    exception = ValueError
    if invalid == "duplicate":
        bindings.append((impulse_response, recording))
    elif invalid == "wrong-pair":
        bindings = [(recording, impulse_response)]
        exception = TypeError
    else:
        roots = load_bundle(saved_graph)
        bindings = [(roots.roots[4].source, recording)]
    destination = tmp_path / "invalid-relations"
    with pytest.raises(exception):
        save_bundle(destination, roots, recording_sources=bindings, wav=False)
    assert not destination.exists()


def test_unacquired_recording_has_no_fabricated_waveform(tmp_path):
    recording = Recording(None, 48000.0)
    saved = save_bundle(tmp_path / "not-started", [recording])
    restored = load_bundle(saved.path).roots[0]
    assert restored.samples is None
    assert restored.acquisition["completion"] == "not_started"
    assert restored.acquisition["reasons"]
    assert saved.artifacts == ()
    assert saved.warnings == ()


def test_valid_zero_response_keeps_negative_infinity_and_undefined_phase(tmp_path, graph):
    zero_ir = estimate_impulse_response(np.zeros(graph.output.size), graph.design)
    view = prepare_impulse_response(
        zero_ir, IRWindowConfig(start_lag_samples=-2, stop_lag_samples=14)
    )
    response = frequency_response(view)
    peak = estimate_peak_delay(zero_ir)
    assert peak.lag_samples is None
    saved = save_bundle(tmp_path / "zero", [response, peak], wav=False)
    restored = load_bundle(saved.path).roots
    _assert_exact((response, peak), restored)
    assert np.all(np.isneginf(restored[0].magnitude_db))
    assert np.all(np.isnan(restored[0].phase_rad))
    assert not np.any(restored[0].phase_defined)


def test_resource_failure_retains_all_attempts_and_original_input(tmp_path, graph):
    error = InverseResourceError(
        "synthetic budget exhaustion after evaluated candidates",
        required_bytes=4096,
        budget_bytes=2048,
        attempts=graph.design.attempts,
    )
    output = StoredExcitation(graph.output, graph.config)
    failure = OperationFailure.from_exception(
        "design_inverse", error, inputs=(output,), requested_settings={"budget_bytes": 2048}
    )
    saved = save_bundle(tmp_path / "failed-operation", [failure], wav=False)
    restored = load_bundle(saved.path).roots[0]
    _assert_exact(failure, restored)
    assert restored.error_type == "InverseResourceError"
    assert restored.diagnostics["required_bytes"] == 4096
    assert len(restored.diagnostics["attempts"]) == len(graph.design.attempts)


@pytest.mark.parametrize("ir_format", ["full", "lag_zero"])
def test_one_ir_wav_uses_requested_origin_and_keeps_full_master(tmp_path, graph, ir_format):
    source = graph.acoustic_ir
    before = source.samples.tobytes()
    saved = save_bundle(tmp_path / ir_format, [source], ir_wav_format=ir_format)
    assert saved.all_wavs_written
    manifest = _manifest(saved.path)
    source_id = manifest["roots"][0]
    artifacts = [artifact for artifact in saved.artifacts if artifact["source_id"] == source_id]
    assert len(artifacts) == 1
    artifact = artifacts[0]
    rate, waveform = wavfile.read(saved.path / artifact["path"])
    first = 0 if ir_format == "full" else source.offset_samples
    expected = source.samples[first:].astype(np.float32)
    assert rate == source.sample_rate_hz
    assert waveform.dtype == np.float32
    assert waveform.tobytes() == expected.tobytes()
    assert artifact["parameters"]["source_start_index"] == first
    assert artifact["parameters"]["first_lag_samples"] == first - source.offset_samples
    restored = load_bundle(saved.path).roots[0]
    assert restored.samples.tobytes() == before
    assert source.samples.tobytes() == before
    assert len(restored.samples) == len(source.samples)


def test_unimplemented_loopback_waveform_fails_explicitly_without_fallback(tmp_path, graph):
    saved = save_bundle(
        tmp_path / "loopback-request", [graph.acoustic_ir], ir_wav_format="loopback_corrected"
    )
    manifest = _manifest(saved.path)
    ir_id = manifest["roots"][0]
    artifacts = [artifact for artifact in saved.artifacts if artifact["source_id"] == ir_id]
    assert len(artifacts) == 1
    assert artifacts[0]["status"] == "failed"
    assert artifacts[0]["path"] is None
    assert artifacts[0]["diagnostic"]["message"]
    assert saved.warnings
    assert any(artifact["status"] == "written" for artifact in saved.artifacts)
    restored = load_bundle(saved.path)
    _assert_exact(graph.acoustic_ir, restored.roots[0])
    assert restored.warnings


def test_loopback_choice_is_disabled_with_exact_missing_measurement_help(graph):
    choices = {choice.value: choice for choice in ir_wav_formats()}
    assert choices["full"].available
    assert choices["lag_zero"].available
    unavailable = choices["loopback_corrected"]
    assert not unavailable.available
    assert unavailable.reason == "このオプション選択はI/O遅延の事前測定が必要です"
    assert "ループバック遅延の事前計測が必要です" in unavailable.help_text
    calibrated = {choice.value: choice for choice in ir_wav_formats(graph.calibration)}
    assert not calibrated["loopback_corrected"].available
    assert calibrated["loopback_corrected"].reason


def test_complete_bundle_can_move_without_original_calibration_directory(saved_graph, tmp_path):
    moved = _copy_bundle(saved_graph, tmp_path)
    loaded = load_bundle(moved)
    corrected = loaded.roots[0]
    assert corrected.correction.calibration.calibration_id == "storage-calibration"
    assert corrected.correction.calibration.version == 3
    assert len(corrected.correction.calibration.trials) == 6
    assert loaded.path == moved


def test_missing_wav_warns_but_missing_npy_rejects(tmp_path):
    saved = save_bundle(tmp_path / "raw", [Recording(np.array([0.0, -0.0, 2.0]), 48000.0)])
    manifest = _manifest(saved.path)
    artifact = saved.artifacts[0]
    (saved.path / artifact["path"]).unlink()
    loaded = load_bundle(saved.path)
    assert loaded.warnings
    assert loaded.warnings[0].artifact_id == artifact["id"]
    assert loaded.artifacts[0]["status"] == "written"
    (saved.path / manifest["arrays"][0]["path"]).unlink()
    with pytest.raises(StorageError):
        load_bundle(saved.path)


def test_corrupt_wav_is_reported_without_mutating_stored_status(tmp_path):
    saved = save_bundle(tmp_path / "raw", [Recording(np.array([0.0, 0.125]), 48000.0)])
    artifact = saved.artifacts[0]
    wav_path = saved.path / artifact["path"]
    original = wav_path.read_bytes()
    wav_path.write_bytes(original[:-1] + bytes([original[-1] ^ 1]))
    loaded = load_bundle(saved.path)
    assert loaded.warnings
    assert loaded.artifacts[0]["status"] == "written"
    assert wav_path.read_bytes() != original


def test_raw_only_spec_fixture_is_readable():
    fixture = Path(__file__).parents[1] / "docs/examples/storage-v1/raw-only"
    loaded = load_bundle(fixture)
    assert loaded.roots[0].sample_rate_hz == 48000.5
    assert loaded.roots[0].samples.size == 8
    assert loaded.roots[0].acquisition["status"] == "unknown"
    assert loaded.warnings == ()


def test_processed_provenance_is_not_replaced_by_save_environment(tmp_path):
    recording = Recording(np.array([-0.0, 0.25]), 48000.0)
    provenance = {
        "origin": "synthetic",
        "processed_at": "2026-01-02T03:04:05Z",
        "software": None,
        "source_bundle_id": None,
        "source_record_id": None,
    }
    saved = save_bundle(
        tmp_path / "with-metadata",
        [recording],
        wav=False,
        metadata=[RecordMetadata(recording, provenance)],
    )
    loaded = load_bundle(saved.path)
    record = next(record for record in loaded.manifest["records"] if record["kind"] == "recording")
    assert record["provenance"] == provenance
    assert record["provenance"]["software"] is None
    assert loaded.manifest["producer"]["python"]
    copied = save_bundle(tmp_path / "resaved", loaded, wav=False)
    reloaded = load_bundle(copied.path)
    assert reloaded.bundle_id != loaded.bundle_id
    _assert_exact(loaded.roots, reloaded.roots)
    rerecord = next(
        record for record in reloaded.manifest["records"] if record["kind"] == "recording"
    )
    assert rerecord["provenance"]["source_bundle_id"] == loaded.bundle_id
    assert rerecord["provenance"]["source_record_id"] == record["id"]
    assert rerecord["provenance"]["processed_at"] == provenance["processed_at"]


@pytest.mark.parametrize("kind", ["file", "empty-directory", "bundle"])
def test_existing_destination_is_never_replaced(tmp_path, kind):
    path = tmp_path / "existing"
    recording = Recording(np.array([0.125]), 48000.0)
    if kind == "file":
        path.write_bytes(b"user-data")
    elif kind == "empty-directory":
        path.mkdir()
    else:
        save_bundle(path, [recording], wav=False)
    before = (
        path.read_bytes()
        if path.is_file()
        else {str(p.relative_to(path)): p.read_bytes() for p in path.rglob("*") if p.is_file()}
    )
    with pytest.raises((FileExistsError, StorageWriteError)):
        save_bundle(path, [recording], wav=False)
    after = (
        path.read_bytes()
        if path.is_file()
        else {str(p.relative_to(path)): p.read_bytes() for p in path.rglob("*") if p.is_file()}
    )
    assert after == before


def test_master_write_failure_does_not_publish_success(tmp_path, monkeypatch):
    def fail(*args, **kwargs):
        raise OSError("synthetic disk full while writing manifest")

    monkeypatch.setattr("pyrir._storage_io.write_manifest", fail)
    destination = tmp_path / "failed"
    with pytest.raises(StorageWriteError, match="synthetic disk full"):
        save_bundle(destination, [Recording(np.array([0.5]), 48000.0)], wav=False)
    assert not destination.exists()


@pytest.mark.parametrize(
    "mutation",
    ["schema", "unknown-key", "missing-parent", "wrong-parent-kind", "cycle", "orphan", "role"],
)
def test_structural_corruption_is_rejected_before_typed_load(saved_graph, tmp_path, mutation):
    path = _copy_bundle(saved_graph, tmp_path)
    manifest = _manifest(path)
    records = manifest["records"]
    ir = next(record for record in records if record["kind"] == "impulse_response")
    if mutation == "schema":
        manifest["schema_version"] = "999.0.0"
    elif mutation == "unknown-key":
        manifest["surprise"] = "must not be silently ignored"
    elif mutation == "missing-parent":
        ir["design_id"] = "r_missing"
    elif mutation == "wrong-parent-kind":
        ir["design_id"] = ir["recording_id"]
    elif mutation == "cycle":
        view = next(record for record in records if record["kind"] == "ir_view")
        view["source_id"] = view["id"]
    elif mutation == "orphan":
        copied = dict(next(record for record in records if record["kind"] == "recording"))
        copied["id"] = "r_unused"
        records.append(copied)
    else:
        manifest["arrays"][0]["role"] = "mask"
    _write_manifest(path, manifest)
    with pytest.raises(StorageError):
        load_bundle(path)


def test_rehashed_time_axis_with_wrong_reference_is_rejected(saved_graph, tmp_path):
    path = _copy_bundle(saved_graph, tmp_path)
    manifest = _manifest(path)
    view = next(record for record in manifest["records"] if record["kind"] == "ir_view")
    descriptor = next(
        array for array in manifest["arrays"] if array["id"] == view["times_s_array_id"]
    )
    array_path = path / descriptor["path"]
    times = np.load(array_path, allow_pickle=False)
    times[0] += 1.0
    with array_path.open("wb") as stream:
        np.lib.format.write_array(stream, times, version=(1, 0), allow_pickle=False)
    descriptor["file_size"] = array_path.stat().st_size
    descriptor["sha256"] = hashlib.sha256(array_path.read_bytes()).hexdigest()
    _write_manifest(path, manifest)
    with pytest.raises(StorageError):
        load_bundle(path)


def test_unsafe_artifact_path_is_manifest_error_not_optional_warning(tmp_path):
    saved = save_bundle(tmp_path / "raw", [Recording(np.array([0.5]), 48000.0)])
    manifest = _manifest(saved.path)
    manifest["artifacts"][0]["path"] = "../outside.wav"
    _write_manifest(saved.path, manifest)
    with pytest.raises(StorageError):
        load_bundle(saved.path)


def test_memory_budget_is_explicit_and_enforced_before_loading(saved_graph):
    with pytest.raises(StorageResourceError):
        load_bundle(saved_graph, memory_budget_bytes=1)
    for invalid in (True, 1024.0, -1, 0):
        with pytest.raises((TypeError, ValueError)):
            load_bundle(saved_graph, memory_budget_bytes=invalid)


@pytest.mark.parametrize("field", ["samples", "acquired_samples"])
def test_recording_rejects_masked_values_instead_of_discarding_mask(field):
    samples = np.ma.array([0.125, 0.5], mask=[False, True])
    arguments = {"samples": np.array([0.125, 0.5]), field: samples}
    with pytest.raises(TypeError, match="mask|plain"):
        Recording(sample_rate_hz=48000.0, **arguments)
    assert samples.mask.tolist() == [False, True]


def test_oversized_notes_fail_before_staging_or_array_write(tmp_path, monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("oversized metadata must fail before filesystem writes")

    monkeypatch.setattr("pyrir._storage_io.MAX_MANIFEST_BYTES", 8192)
    monkeypatch.setattr("pyrir._storage_io.write_array", forbidden)
    monkeypatch.setattr("pyrir.storage.tempfile.mkdtemp", forbidden)
    with pytest.raises(ValueError, match="manifest exceeds"):
        save_bundle(
            tmp_path / "oversized-notes",
            [Recording(np.array([0.125]), 48000.0)],
            notes="日本語の注記" * 2048,
        )
    assert list(tmp_path.iterdir()) == []


def test_insufficient_master_space_fails_before_staging(tmp_path, monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("known canonical space shortage must not start writes")

    disk_usage = shutil.disk_usage(tmp_path)._replace(free=0)
    monkeypatch.setattr("pyrir.storage.shutil.disk_usage", lambda path: disk_usage)
    monkeypatch.setattr("pyrir.storage.tempfile.mkdtemp", forbidden)
    monkeypatch.setattr("pyrir._storage_io.write_array", forbidden)
    with pytest.raises(StorageWriteError, match="insufficient free space") as failure:
        save_bundle(tmp_path / "too-full", [Recording(np.array([0.125]), 48000.0)])
    assert failure.value.staging_path is None
    assert list(tmp_path.iterdir()) == []


def test_optional_wav_space_estimate_does_not_prevent_master_save(tmp_path, monkeypatch):
    recording = Recording(np.zeros(4096), 48000.0)
    baseline = save_bundle(tmp_path / "baseline", [recording], wav=False)
    # 空き容量照会は予約ではない。交換用WAVの見積りまで収まらなくても、
    # 正本を先に断念せず実書込みの結果を返せることを確認する。
    available = baseline.size_estimate.npy_bytes + (baseline.path / "manifest.json").stat().st_size
    available += 8192
    disk_usage = shutil.disk_usage(tmp_path)._replace(free=available)
    monkeypatch.setattr("pyrir.storage.shutil.disk_usage", lambda path: disk_usage)
    saved = save_bundle(tmp_path / "with-wav", [recording])
    assert saved.size_estimate.available_bytes == available
    actual_master = saved.size_estimate.npy_bytes + (saved.path / "manifest.json").stat().st_size
    assert actual_master <= available < actual_master + saved.size_estimate.wav_bytes
    assert saved.size_estimate.total_bytes > available
    assert saved.all_wavs_written
    _assert_exact(recording, load_bundle(saved.path).roots[0])


@pytest.mark.parametrize("format", ["full", "lag_zero", "disabled"])
def test_size_estimate_matches_actual_npy_and_selected_wav_bytes(tmp_path, graph, format):
    saved = save_bundle(
        tmp_path / "estimated",
        [graph.acoustic_ir],
        wav=format != "disabled",
        ir_wav_format="full" if format == "disabled" else format,
    )
    manifest = _manifest(saved.path)
    npy_bytes = sum((saved.path / entry["path"]).stat().st_size for entry in manifest["arrays"])
    wav_bytes = sum((saved.path / entry["path"]).stat().st_size for entry in saved.artifacts)
    assert len(saved.artifacts) == (0 if format == "disabled" else 3)
    assert saved.size_estimate.npy_bytes == npy_bytes
    assert saved.size_estimate.wav_bytes == wav_bytes
    assert (
        saved.size_estimate.manifest_reserve_bytes >= (saved.path / "manifest.json").stat().st_size
    )


def test_oversized_manifest_is_rejected_before_hashing_payload(tmp_path, monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("oversized manifest must be rejected before hashing its contents")

    directory = tmp_path / "oversized-manifest"
    directory.mkdir()
    (directory / "manifest.json").write_bytes(b" " * 1025)
    monkeypatch.setattr("pyrir._storage_io.MAX_MANIFEST_BYTES", 1024)
    monkeypatch.setattr("pyrir._storage_io._hash_stream", forbidden)
    with pytest.raises(StorageError, match="exceeds 1024"):
        load_bundle(directory)


def test_reserved_staging_name_is_case_insensitive_for_save_and_load(tmp_path, monkeypatch):
    reserved = tmp_path / ".PYRIR-PENDING-user-data"
    with pytest.raises(ValueError, match="reserved staging prefix"):
        save_bundle(reserved, [Recording(np.array([0.125]), 48000.0)], wav=False)
    assert not reserved.exists()

    def forbidden(*args, **kwargs):
        raise AssertionError("reserved staging directories must be rejected before reading")

    reserved.mkdir()
    monkeypatch.setattr("pyrir._storage_io.sha256_file", forbidden)
    with pytest.raises(StorageError, match="unfinished staging"):
        load_bundle(reserved)


def test_symlink_destination_parent_is_rejected_before_staging(tmp_path, monkeypatch):
    real_parent = tmp_path / "real-parent"
    real_parent.mkdir()
    linked_parent = tmp_path / "linked-parent"
    try:
        linked_parent.symlink_to(real_parent, target_is_directory=True)
    except (OSError, NotImplementedError) as error:
        pytest.skip(f"symlink creation unavailable: {error}")

    def forbidden(*args, **kwargs):
        raise AssertionError("symlink parents must be rejected before creating temporary folders")

    monkeypatch.setattr("pyrir.storage.tempfile.mkdtemp", forbidden)
    with pytest.raises(StorageWriteError, match="symlink|reparse|loop") as failure:
        save_bundle(
            linked_parent / "measurement", [Recording(np.array([0.125]), 48000.0)], wav=False
        )
    assert failure.value.staging_path is None
    assert list(real_parent.iterdir()) == []
    assert linked_parent.is_symlink()
