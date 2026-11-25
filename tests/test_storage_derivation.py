"""再解析を追記した正本の独立性・来歴・参照共有を実ファイルで検査する。"""

import json
from copy import deepcopy
from dataclasses import replace

import numpy as np
import pytest

from pyrir.config import MeasurementConfig
from pyrir.excitation import generate_excitation
from pyrir.inverse import design_inverse, estimate_impulse_response
from pyrir.storage import (
    AnalysisRun,
    OperationFailure,
    Recording,
    RecordMetadata,
    StorageError,
    StoredExcitation,
    load_bundle,
    save_bundle,
    save_derived_bundle,
)


def _provenance(origin="synthetic"):
    return {
        "origin": origin,
        "processed_at": "2026-11-11T12:00:00Z",
        "software": None,
        "source_bundle_id": None,
        "source_record_id": None,
    }


@pytest.fixture(scope="module")
def source(tmp_path_factory):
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
    excitation = StoredExcitation(output, config)
    recording = Recording(
        output.astype(np.float64),
        config.sample_rate_hz,
        excitation,
        acquired_samples=output,
        acquisition={
            "status": "valid",
            "completion": "complete",
            "expected_samples": output.size,
            "captured_at": None,
            "source_dtype": "<f4",
            "encoding": "synthetic float32",
            "context": None,
            "reasons": [],
            "flags": {"underflow": "not reported"},
        },
        quality=({"code": "synthetic", "severity": "info", "origin": "caller", "message": "test"},),
    )
    impulse = estimate_impulse_response(recording.samples, design)
    # 選択したIRの親ではない別rootも、派生先から欠落させない。
    unrelated = OperationFailure("capture", "InterruptedError", "independent prior failure")
    path = tmp_path_factory.mktemp("derive-source") / "original"
    save_bundle(
        path,
        [impulse, unrelated],
        wav=False,
        notes="original measurement notes",
        extensions={"laboratory": {"unknown_field": None}},
        metadata=[RecordMetadata(recording, _provenance())],
        recording_sources=[(impulse, recording)],
    )
    return load_bundle(path)


def _new_run(source):
    original = source.roots[0]
    original_record = next(
        record for record in source.manifest["records"] if record["kind"] == "impulse_response"
    )
    recording = source.records[original_record["recording_id"]]
    impulse = estimate_impulse_response(recording.samples, original.design)
    run = AnalysisRun(
        "reuse_inverse",
        (original,),
        (impulse,),
        None,
        {"use_saved_inverse": True},
        {"ir": {"max_absolute_error": 0.0, "relative_error": None}},
    )
    return run, impulse, recording


def _files(path):
    # manifestの相対pathは全OSでPOSIX表記。比較キーも同じ規約へ揃える。
    return {
        item.relative_to(path).as_posix(): item.read_bytes()
        for item in path.rglob("*")
        if item.is_file()
    }


def test_derivation_preserves_all_original_bytes_ids_metadata_and_shared_parents(source, tmp_path):
    before_files = _files(source.path)
    before_manifest = deepcopy(source.manifest)
    run, impulse, recording = _new_run(source)
    saved = save_derived_bundle(
        tmp_path / "derived",
        source,
        [run],
        wav=False,
        metadata=[
            RecordMetadata(impulse, _provenance("computed")),
            RecordMetadata(run, _provenance("computed")),
        ],
        recording_sources=[(impulse, recording)],
    )
    loaded = load_bundle(saved.path)
    assert _files(source.path) == before_files
    assert source.manifest == before_manifest
    assert loaded.manifest["schema_version"] == "1.1.0"
    assert loaded.manifest["notes"] == source.manifest["notes"]
    assert loaded.manifest["extensions"] == source.manifest["extensions"]
    assert loaded.manifest["roots"][: len(source.roots)] == source.manifest["roots"]
    by_id = {record["id"]: record for record in loaded.manifest["records"]}
    for original in source.manifest["records"]:
        expected = deepcopy(original)
        expected["provenance"]["source_bundle_id"] = source.bundle_id
        expected["provenance"]["source_record_id"] = original["id"]
        assert by_id[original["id"]] == expected
    for identifier, array in source.arrays.items():
        assert loaded.arrays[identifier].dtype == array.dtype
        assert loaded.arrays[identifier].tobytes() == array.tobytes()
        assert not loaded.arrays[identifier].flags.writeable
    for descriptor in source.manifest["arrays"]:
        assert (loaded.path / descriptor["path"]).read_bytes() == before_files[descriptor["path"]]
    restored = loaded.roots[-1]
    assert restored.status == "success"
    assert restored.inputs[0] is loaded.roots[0]
    assert restored.outputs[0].design is loaded.roots[0].design
    assert restored.outputs[0].recording is loaded.roots[0].recording
    new_record = next(record for record in by_id.values() if record["kind"] == "analysis_run")
    assert new_record["provenance"] == _provenance("computed")
    output_record = by_id[new_record["output_ids"][0]]
    old_record = by_id[new_record["input_ids"][0]]
    assert output_record["recording_id"] == old_record["recording_id"]
    saved_recording = loaded.records[output_record["recording_id"]]
    assert saved_recording.acquisition == recording.acquisition
    assert saved_recording.quality == recording.quality
    assert saved_recording.acquired_samples.tobytes() == recording.acquired_samples.tobytes()


def test_repeated_derivation_and_resave_preserve_analysis_graph_and_chain(source, tmp_path):
    run, impulse, recording = _new_run(source)
    first = save_derived_bundle(
        tmp_path / "first", source, [run], wav=False, recording_sources=[(impulse, recording)]
    )
    first_loaded = load_bundle(first.path)
    prior_run = first_loaded.roots[-1]
    second_run = AnalysisRun("reuse_inverse", (prior_run,), (prior_run.outputs[0],), None, {}, {})
    second = save_derived_bundle(
        tmp_path / "second", first_loaded, [second_run, prior_run], wav=False
    )
    second_loaded = load_bundle(second.path)
    assert len(second_loaded.roots) == len(first_loaded.roots) + 1
    assert second_loaded.roots[-1].inputs[0] is second_loaded.roots[-2]
    old_ids = set(first_loaded.records)
    for record in second_loaded.manifest["records"]:
        if record["id"] in old_ids:
            assert record["provenance"]["source_bundle_id"] == first.bundle_id
    resaved = load_bundle(save_bundle(tmp_path / "resaved", second_loaded, wav=False).path)
    assert resaved.manifest["schema_version"] == "1.1.0"
    assert resaved.roots[-1].inputs[0] is resaved.roots[-2]
    assert source.manifest["schema_version"] == "1.0.0"


@pytest.mark.parametrize("partial", [False, True])
def test_failed_run_roundtrip_retains_failure_inputs_and_partial_results(source, tmp_path, partial):
    run, impulse, recording = _new_run(source)
    failure = OperationFailure("frequency_response", "MemoryError", "", inputs=(impulse,))
    failed = replace(run, outputs=(impulse,) if partial else (), failure=failure)
    saved = save_derived_bundle(
        tmp_path / "failed", source, [failed], wav=False, recording_sources=[(impulse, recording)]
    )
    restored = load_bundle(saved.path).roots[-1]
    assert restored.status == "failed"
    assert restored.failure.error_type == "MemoryError"
    assert restored.failure.message == ""
    assert len(restored.outputs) == int(partial)
    if partial:
        assert restored.failure.inputs[0] is restored.outputs[0]


def test_distinct_equal_recordings_are_not_coalesced(source, tmp_path):
    run, impulse, original = _new_run(source)
    separate = Recording(
        original.samples,
        original.sample_rate_hz,
        original.excitation,
        acquisition={**original.acquisition, "flags": {"separate": "capture"}},
    )
    saved = save_derived_bundle(
        tmp_path / "different", source, [run], wav=False, recording_sources=[(impulse, separate)]
    )
    loaded = load_bundle(saved.path)
    old_ir, new_ir = loaded.roots[0], loaded.roots[-1].outputs[0]
    assert new_ir.recording.tobytes() == old_ir.recording.tobytes()
    assert new_ir.recording is not old_ir.recording
    assert any(
        isinstance(obj, Recording) and obj.acquisition["flags"] == {"separate": "capture"}
        for obj in loaded.records.values()
    )


def test_new_metadata_cannot_overwrite_original_or_be_duplicated(source, tmp_path):
    run, impulse, recording = _new_run(source)
    with pytest.raises(StorageError, match="original record provenance"):
        save_derived_bundle(
            tmp_path / "overwrite",
            source,
            [run],
            metadata=[RecordMetadata(source.roots[0], _provenance("computed"))],
        )
    with pytest.raises(StorageError, match="occur once"):
        save_derived_bundle(
            tmp_path / "duplicate",
            source,
            [run],
            metadata=[RecordMetadata(run, _provenance()), RecordMetadata(run, _provenance())],
            recording_sources=[(impulse, recording)],
        )
    assert not (tmp_path / "overwrite").exists()
    assert not (tmp_path / "duplicate").exists()


@pytest.mark.parametrize(
    "field,value",
    [
        ("operation", "arbitrary_import"),
        ("method_version", "future-v2"),
        ("inputs", ()),
        ("outputs", ()),
        ("inputs", []),
        ("failure", "failure object"),
        ("settings", []),
        ("comparisons", {"error": float("nan")}),
        ("comparisons", {"error": float("inf")}),
        ("comparisons", {"metric": np.float64(1)}),
        ("settings", {"tuple": (1, 2)}),
    ],
)
def test_analysis_run_rejects_unknown_semantics_and_non_json_values(field, value):
    recording = Recording(np.array([0.0]), 48000)
    values = dict(
        operation="reuse_inverse",
        inputs=(recording,),
        outputs=(recording,),
        failure=None,
        settings={},
        comparisons={},
    )
    values[field] = value
    with pytest.raises(ValueError):
        AnalysisRun(**values)


@pytest.mark.parametrize(
    "field,value",
    [
        ("method_version", "offline-reanalysis-v2"),
        ("operation", "future_operation"),
        ("input_ids", []),
        ("output_ids", []),
        ("failure_id", "r_missing"),
        ("comparisons", []),
        ("settings", []),
    ],
)
def test_loader_rejects_corrupted_analysis_record(tmp_path, field, value):
    recording = Recording(np.array([0.0]), 48000)
    run = AnalysisRun("reuse_inverse", (recording,), (recording,), None, {}, {})
    saved = save_bundle(tmp_path / "corrupt", [run], wav=False)
    manifest_path = saved.path / "manifest.json"
    manifest = json.loads(manifest_path.read_text())
    next(record for record in manifest["records"] if record["kind"] == "analysis_run")[field] = (
        value
    )
    manifest_path.write_text(json.dumps(manifest))
    with pytest.raises(StorageError):
        load_bundle(saved.path)


@pytest.mark.parametrize("schema", ["1.0.0", "1.4.0", "2.0.0"])
def test_analysis_records_require_supported_schema(tmp_path, schema):
    recording = Recording(np.array([0.0]), 48000)
    run = AnalysisRun("reuse_inverse", (recording,), (recording,), None, {}, {})
    saved = save_bundle(tmp_path / "version", [run], wav=False)
    manifest_path = saved.path / "manifest.json"
    manifest = json.loads(manifest_path.read_text())
    manifest["schema_version"] = schema
    manifest_path.write_text(json.dumps(manifest))
    with pytest.raises(StorageError):
        load_bundle(saved.path)


def test_ordinary_save_remains_schema_1_0_and_derived_save_refuses_existing_destination(
    source, tmp_path
):
    destination = tmp_path / "ordinary"
    save_bundle(destination, [Recording(np.array([0.0]), 48000)], wav=False)
    assert load_bundle(destination).manifest["schema_version"] == "1.0.0"
    contents = _files(destination)
    with pytest.raises(FileExistsError):
        save_derived_bundle(destination, source, [source.roots[0]])
    assert _files(destination) == contents
