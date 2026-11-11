"""保存グラフの型・全フィールド・参照同一性を独立な形式例とも照合する。

数値演算の精度試験ではなく、保存済みの結果・診断を改変しない境界の試験。
読込中に逆設計・FFT・ピーク探索を呼ばないことも明示して確認する。
"""

import json
import math
from copy import deepcopy
from dataclasses import fields, is_dataclass, replace
from pathlib import Path

import numpy as np
import pytest

from pyrir._storage_codec import (
    _same_sample_bits,
    decode_graph,
    encode_graph,
    validate_graph_structure,
)
from pyrir._storage_models import OperationFailure, Recording, StoredExcitation
from pyrir.analysis import frequency_response
from pyrir.calibration import AcquisitionContext, LoopbackTrial, summarize_loopback
from pyrir.config import MeasurementConfig
from pyrir.correction import apply_delay_correction, correct_frequency_response
from pyrir.delay import estimate_peak_delay
from pyrir.excitation import generate_excitation
from pyrir.inverse import InverseDesignError, design_inverse, estimate_impulse_response
from pyrir.windowing import prepare_impulse_response


def _context(stream):
    configuration = dict.fromkeys(
        (
            "os",
            "driver",
            "driver_version",
            "audio_library",
            "audio_library_version",
            "host_api",
            "host_mode",
            "device",
            "input_channel",
            "output_channel",
            "buffer",
            "lifecycle",
            "clock",
            "conversion",
        ),
        "declared synthetic",
    )
    path = dict.fromkeys(("input_mode", "input_gain", "output_gain", "dsp"), "synthetic")
    return AcquisitionContext(
        block_id="block-1",
        stream_id=stream,
        configuration=tuple(configuration.items()),
        path=tuple(path.items()),
    )


@pytest.fixture(scope="module")
def results():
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
    design = design_inverse(output, config, recording_samples=output.size)
    impulse = estimate_impulse_response(output, design)
    view = prepare_impulse_response(impulse)
    response = frequency_response(view)
    peak = estimate_peak_delay(impulse)
    assert peak.status == "success"
    trials = tuple(
        LoopbackTrial(
            trial_id=f"trial-{index}",
            estimate=peak,
            context=_context(f"stream-{index}"),
            acquisition_status="valid",
        )
        for index in range(5)
    )
    calibration = summarize_loopback(trials, calibration_id="calibration-1", version=7)
    correction = apply_delay_correction(view, peak, calibration, _context("acoustic"))
    corrected = correct_frequency_response(response, correction)
    return (corrected, correction, response, view, peak, impulse, design, calibration)


def _assert_values(original, restored):
    """ndarrayを持つdataclassの==に依存せず、実フィールドを漏れなく照合する。"""
    if isinstance(original, np.ndarray):
        assert isinstance(restored, np.ndarray)
        assert restored.dtype == original.dtype
        assert restored.shape == original.shape
        assert restored.tobytes() == original.tobytes()
        assert not restored.flags.writeable
    elif is_dataclass(original):
        assert type(restored) is type(original)
        for field in fields(original):
            _assert_values(getattr(original, field.name), getattr(restored, field.name))
    elif isinstance(original, (tuple, list)):
        assert type(restored) is type(original)
        assert len(restored) == len(original)
        for before, after in zip(original, restored, strict=True):
            _assert_values(before, after)
    elif isinstance(original, dict):
        assert restored.keys() == original.keys()
        for key, value in original.items():
            _assert_values(value, restored[key])
    elif isinstance(original, float):
        assert isinstance(restored, float)
        if math.isnan(original):
            assert math.isnan(restored)
        else:
            assert restored.hex() == original.hex()
    else:
        assert restored == original


def test_all_result_fields_roundtrip_without_numerical_reexecution(results, monkeypatch):
    encoded = encode_graph(results)
    assert validate_graph_structure(encoded.records, encoded.roots) == encoded.roles
    wire = json.loads(json.dumps(encoded.records, allow_nan=False))

    def forbid(*args, **kwargs):
        raise AssertionError("load must not rerun a numerical algorithm")

    monkeypatch.setattr("pyrir.inverse.design_inverse", forbid)
    monkeypatch.setattr("pyrir.inverse.estimate_impulse_response", forbid)
    monkeypatch.setattr("pyrir.delay.estimate_peak_delay", forbid)
    monkeypatch.setattr("pyrir.analysis.frequency_response", forbid)
    monkeypatch.setattr("numpy.fft.rfft", forbid)
    restored = decode_graph(wire, encoded.arrays, encoded.roots)
    for source, identifier in zip(results, encoded.roots, strict=True):
        _assert_values(source, restored[identifier])
    corrected, correction, response, view, peak, impulse, design, calibration = (
        restored[identifier] for identifier in encoded.roots
    )
    assert corrected.response is response
    assert corrected.correction is correction
    assert correction.view is response.view is view
    assert view.source is peak.source is impulse
    assert impulse.design is design
    assert correction.calibration is calibration
    assert all(trial.estimate is peak for trial in calibration.trials)
    assert calibration.version == 7
    assert calibration.trials[0].context.configuration == _context("stream-0").configuration
    kinds = {record["kind"] for record in encoded.records}
    assert kinds == {
        "excitation",
        "recording",
        "inverse_design",
        "impulse_response",
        "ir_view",
        "frequency_response",
        "peak_delay_estimate",
        "loopback_trial",
        "loopback_calibration",
        "delay_correction",
        "corrected_frequency_response",
    }
    assert all(record["provenance"]["processed_at"] is None for record in encoded.records)


def test_field_map_uses_documented_explicit_record_names(results):
    graph = encode_graph([results[5]])
    records = {record["kind"]: record for record in graph.records}
    common = {"id", "kind", "provenance"}
    assert records["impulse_response"].keys() == common | {
        "samples_array_id",
        "recording_id",
        "design_id",
        "fft_length",
        "estimated_workspace_bytes",
    }
    assert records["inverse_design"].keys() == common | {
        "measurement_config",
        "inverse_config",
        "excitation_array_id",
        "coefficients_array_id",
        "effective_kernel_array_id",
        "fft_length",
        "offset_samples",
        "kernel_fft_length",
        "excitation_energy",
        "regularization_lambda",
        "planned_recording_samples",
        "attempts",
        "coefficient_l1_norm",
        "coefficient_l2_norm",
        "kernel_tail_l1_norm",
        "kernel_tail_l2_norm",
        "excitation_id",
        "method_version",
        "acceptance_criteria_version",
    }
    assert records["excitation"]["source"] == "recovered_from_design"
    assert records["recording"]["acquisition"]["source_dtype"] is None
    assert records["recording"]["acquisition"]["captured_at"] is None


def test_preimplementation_fixture_loads_with_noninteger_rate_and_signed_zero():
    directory = Path(__file__).resolve().parents[1] / "docs/examples/storage-v1/raw-only"
    manifest = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
    samples = np.load(directory / "arrays/a_recording.npy", allow_pickle=False)
    restored = decode_graph(manifest["records"], {"a_recording": samples}, manifest["roots"])
    recording = restored["r_recording"]
    assert type(recording) is Recording
    assert recording.sample_rate_hz == 48000.5
    assert recording.samples.tobytes() == samples.tobytes()
    assert recording.acquisition["status"] == "unknown"
    assert recording.acquisition["source_dtype"] == "<f8"
    assert recording.excitation is None


def test_excitation_recovery_preserves_negative_zero_and_never_regenerates(results, monkeypatch):
    design = results[6]
    reference = design.excitation.copy()
    reference[0] = -0.0
    monkeypatch.setattr(
        "pyrir.excitation.generate_excitation", lambda *_: pytest.fail("regeneration")
    )
    graph = encode_graph([replace(design, excitation=reference)])
    record = next(record for record in graph.records if record["kind"] == "excitation")
    output = graph.arrays[record["output_array_id"]]
    assert output.dtype == np.float32
    assert np.signbit(output[0])
    assert output.astype(np.float64).tobytes() == reference.tobytes()
    reference[10] = 1 / 3
    with pytest.raises(ValueError, match="exact float32"):
        encode_graph([replace(design, excitation=reference)])


def test_recording_retains_partial_nonfinite_bits_and_unacquired_state():
    # NaN payloadと符号付き零はJSON scalarへ変換せずNPY相当の配列を通す。
    samples = np.array([0x8000000000000000, 0x7FF8000000000123], dtype=np.uint64).view(np.float64)
    recording = Recording(samples, 48000.5)
    acquisition = dict(
        recording.acquisition,
        status="invalid",
        completion="partial",
        expected_samples=10,
        reasons=["callback stopped"],
    )
    recording = replace(recording, acquisition=acquisition)
    missing = Recording(None, 48000.5)
    graph = encode_graph([recording, missing])
    restored = decode_graph(graph.records, graph.arrays, graph.roots)
    _assert_values(recording, restored[graph.roots[0]])
    assert restored[graph.roots[1]].samples is None
    assert restored[graph.roots[1]].acquisition["completion"] == "not_started"


def test_failed_attempt_history_and_nonfinite_diagnostics_retain_types(results):
    design = results[6]
    attempt = replace(design.attempts[0], small_imaginary_residual_ratio=math.inf)
    failure = OperationFailure.from_exception(
        "design_inverse",
        InverseDesignError("failed", attempts=(attempt,)),
        inputs=(StoredExcitation(design.excitation.astype(np.float32), design.measurement_config),),
        requested_settings={"regularization_alpha": -0.0},
    )
    failure.diagnostics["additional"] = {"nan": math.nan, "minus": -math.inf}
    graph = encode_graph([failure])
    wire = json.loads(json.dumps(graph.records, allow_nan=False))
    record = next(record for record in wire if record["kind"] == "operation_failure")
    assert record["diagnostics"]["attempts"][0]["small_imaginary_residual_ratio"] == {
        "nonfinite": "positive_infinity",
    }
    restored = decode_graph(wire, graph.arrays, graph.roots)[graph.roots[0]]
    _assert_values(failure, restored)


def test_explicit_recording_binding_keeps_metadata_and_shared_source(results):
    impulse = results[5]
    raw = impulse.recording.astype(np.float32)
    recording = Recording(impulse.recording, impulse.sample_rate_hz, acquired_samples=raw)
    recording = replace(recording, acquisition=dict(recording.acquisition, source_dtype="<f4"))
    graph = encode_graph([impulse, recording], recording_sources={id(impulse): recording})
    by_id = {record["id"]: record for record in graph.records}
    assert by_id[graph.roots[0]]["recording_id"] == graph.roots[1]
    restored = decode_graph(graph.records, graph.arrays, graph.roots)
    assert restored[graph.roots[0]].recording is restored[graph.roots[1]].samples
    _assert_values(recording, restored[graph.roots[1]])
    with pytest.raises(ValueError, match="differ"):
        encode_graph(
            [impulse], recording_sources={id(impulse): replace(recording, sample_rate_hz=1)}
        )
    with pytest.raises(ValueError, match="outside"):
        encode_graph([recording], recording_sources={id(impulse): recording})


def test_equal_distinct_records_are_not_deduplicated():
    first = Recording(np.array([0.0]), 48000)
    second = Recording(np.array([0.0]), 48000)
    graph = encode_graph([first, first, second])
    assert graph.roots[0] == graph.roots[1]
    assert graph.roots[0] != graph.roots[2]
    restored = decode_graph(graph.records, graph.arrays, graph.roots)
    assert restored[graph.roots[0]] is not restored[graph.roots[2]]


@pytest.mark.parametrize(
    "change",
    [
        lambda record: record.update(unknown=1),
        lambda record: record.pop("quality"),
        lambda record: record.update(kind="pickle"),
        lambda record: record.update(sample_rate_hz=True),
        lambda record: record["acquisition"].update(expected_samples=True),
        lambda record: record["acquisition"].update(captured_at="2026-11-11"),
        lambda record: record["provenance"].update(software={}),
        lambda record: record.update(excitation_id="r_absent"),
    ],
)
def test_malformed_record_schema_rejected(change):
    graph = encode_graph([Recording(np.zeros(2), 48000)])
    records = deepcopy(graph.records)
    change(records[0])
    # 配列を渡す前のmanifest検査だけで、scalar/config不正も拒否する。
    with pytest.raises(ValueError):
        validate_graph_structure(records, graph.roots)
    with pytest.raises(ValueError):
        decode_graph(records, graph.arrays, graph.roots)


@pytest.mark.parametrize(
    "field,value",
    [
        ("fft_length", True),
        ("method_version", "future-inverse-v2"),
        ("acceptance_criteria_version", "permissive"),
        ("offset_samples", {"nonfinite": "nan"}),
    ],
)
def test_typed_inverse_fields_and_versions_rejected(results, field, value):
    graph = encode_graph([results[6]])
    records = deepcopy(graph.records)
    record = next(record for record in records if record["kind"] == "inverse_design")
    record[field] = value
    with pytest.raises(ValueError):
        validate_graph_structure(records, graph.roots)
    with pytest.raises(ValueError):
        decode_graph(records, graph.arrays, graph.roots)


def test_graph_cycle_wrong_kind_orphan_and_array_closure_rejected(results):
    failure = OperationFailure("operation", "ValueError", "bad")
    graph = encode_graph([failure])
    graph.records[0]["input_ids"] = graph.roots
    with pytest.raises(ValueError, match="cyclic"):
        decode_graph(graph.records, graph.arrays, graph.roots)
    graph = encode_graph([results[5]])
    records = deepcopy(graph.records)
    inverse = next(record for record in records if record["kind"] == "inverse_design")
    impulse = next(record for record in records if record["kind"] == "impulse_response")
    impulse["design_id"] = inverse["excitation_id"]
    with pytest.raises(ValueError, match="must have kind"):
        decode_graph(records, graph.arrays, graph.roots)
    with pytest.raises(ValueError, match="unreferenced records"):
        decode_graph(graph.records, graph.arrays, [inverse["excitation_id"]])
    with pytest.raises(ValueError, match="array closure"):
        decode_graph(graph.records, {**graph.arrays, "a_orphan": np.zeros(2)}, graph.roots)
    arrays = dict(graph.arrays)
    arrays[inverse["coefficients_array_id"]] = np.zeros(2, dtype=np.float32)
    with pytest.raises(ValueError, match="dtype/shape"):
        decode_graph(graph.records, arrays, graph.roots)


def test_inline_missing_unknown_and_boolean_integer_are_not_defaulted(results):
    graph = encode_graph([results[6]])
    for field, value in [("sample_rate_hz", True), ("unknown", 1)]:
        records = deepcopy(graph.records)
        inverse = next(record for record in records if record["kind"] == "inverse_design")
        inverse["measurement_config"][field] = value
        with pytest.raises(ValueError):
            validate_graph_structure(records, graph.roots)
        with pytest.raises(ValueError):
            decode_graph(records, graph.arrays, graph.roots)
    records = deepcopy(graph.records)
    inverse = next(record for record in records if record["kind"] == "inverse_design")
    inverse["inverse_config"].pop("regularization_alpha")
    with pytest.raises(ValueError, match="missing keys"):
        validate_graph_structure(records, graph.roots)
    with pytest.raises(ValueError, match="missing keys"):
        decode_graph(records, graph.arrays, graph.roots)


def test_zero_response_nullable_peak_and_excluded_calibration_preserved(results):
    design = results[6]
    impulse = estimate_impulse_response(np.zeros(design.planned_recording_samples), design)
    response = frequency_response(prepare_impulse_response(impulse))
    peak = estimate_peak_delay(impulse)
    calibration = summarize_loopback(
        (
            LoopbackTrial(
                trial_id="failed",
                estimate=peak,
                context=_context("failed"),
                acquisition_status="invalid",
                rejection_reasons=("input disconnected",),
            ),
        ),
        calibration_id="empty-calibration",
        version=1,
    )
    assert peak.lag_samples is None
    assert np.isneginf(response.magnitude_db).all()
    assert np.isnan(response.phase_rad).all()
    graph = encode_graph([response, peak, calibration])
    restored = decode_graph(graph.records, graph.arrays, graph.roots)
    for original, key in zip((response, peak, calibration), graph.roots, strict=True):
        _assert_values(original, restored[key])


def test_extra_saved_parent_refs_validate_exact_excitation_and_recording_rate(results):
    graph = encode_graph([results[5]])
    records = deepcopy(graph.records)
    recording = next(record for record in records if record["kind"] == "recording")
    recording["sample_rate_hz"] += 1
    with pytest.raises(ValueError, match="samples/rate differ"):
        decode_graph(records, graph.arrays, graph.roots)
    excitation = next(record for record in graph.records if record["kind"] == "excitation")
    arrays = dict(graph.arrays)
    output = arrays[excitation["output_array_id"]].copy()
    output[3] += np.float32(0.1)
    arrays[excitation["output_array_id"]] = output
    with pytest.raises(ValueError, match="excitation differs"):
        decode_graph(graph.records, arrays, graph.roots)


def test_failed_inverse_attempts_require_both_fixed_versions(results):
    failure = OperationFailure.from_exception(
        "design_inverse", InverseDesignError("failed", attempts=results[6].attempts)
    )
    graph = encode_graph([failure])
    for name in ("method_version", "acceptance_criteria_version"):
        records = deepcopy(graph.records)
        records[0]["diagnostics"].pop(name)
        with pytest.raises(ValueError, match="unsupported inverse"):
            decode_graph(records, graph.arrays, graph.roots)


def test_masked_array_subclasses_are_not_silently_saved_as_plain_samples(results):
    design = results[6]
    masked = np.ma.array(design.coefficients, mask=False)
    masked.mask[0] = True
    with pytest.raises(ValueError, match="ndarray"):
        encode_graph([replace(design, coefficients=masked)])
    graph = encode_graph([design])
    record = next(record for record in graph.records if record["kind"] == "inverse_design")
    arrays = dict(graph.arrays)
    arrays[record["coefficients_array_id"]] = masked
    with pytest.raises(ValueError, match="dtype/shape"):
        decode_graph(graph.records, arrays, graph.roots)


def test_many_distinct_records_share_each_owned_array_once(results, monkeypatch):
    design = results[6]
    excitation = StoredExcitation(design.excitation.astype(np.float32), design.measurement_config)
    recording = Recording(design.excitation, design.measurement_config.sample_rate_hz)
    graph = encode_graph([excitation, recording])
    records = []
    for template in graph.records:
        for index in range(40):
            record = deepcopy(template)
            record["id"] = f"{template['id']}_{index}"
            if record["kind"] == "recording":
                # 同一descriptorを二つの録音属性から参照する場合も複製しない。
                record["acquired_samples_array_id"] = record["samples_array_id"]
            records.append(record)
    roots = [record["id"] for record in records]

    def forbid_copy(*args, **kwargs):
        pytest.fail("decoder must not call defensive-copy public wrapper constructors")

    monkeypatch.setattr(StoredExcitation, "__post_init__", forbid_copy)
    monkeypatch.setattr(Recording, "__post_init__", forbid_copy)
    restored = decode_graph(records, graph.arrays, roots)
    assert len({id(obj) for obj in restored.values()}) == 80
    for record in records:
        obj = restored[record["id"]]
        field = "output_array_id" if record["kind"] == "excitation" else "samples_array_id"
        assert obj.samples is graph.arrays[record[field]]
        assert obj.samples.flags.owndata and not obj.samples.flags.writeable
        if record["kind"] == "recording":
            assert obj.acquired_samples is obj.samples
            record["acquisition"]["reasons"].append("manifest changed after loading")
            record["acquisition"]["flags"]["mutated"] = "yes"
            assert obj.acquisition["reasons"] == []
            assert obj.acquisition["flags"] == {}


def test_chunked_reference_comparison_checks_the_final_chunk_and_signed_zero():
    output = np.arange(65_539, dtype=np.float32)
    output[-1] = -0.0
    reference = output.astype(np.float64)
    assert _same_sample_bits(output, reference, promote_float32=True)
    reference[-1] = 0.0
    assert not _same_sample_bits(output, reference, promote_float32=True)
    reference[-1] = -0.0
    reference[-2] = 1 / 3
    assert not _same_sample_bits(output, reference, promote_float32=True)
