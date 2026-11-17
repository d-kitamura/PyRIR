"""明示校正の境界検査。保存済み合成校正を使い、音声backendは開かない。"""

import json
from copy import deepcopy
from dataclasses import asdict, replace

import numpy as np
import pytest

import pyrir._measurement_calibration as module
from pyrir.acquisition import AcquisitionConfig
from pyrir.calibration import summarize_loopback
from pyrir.config import DelayConfig, InverseConfig
from pyrir.storage import (
    StorageError,
    StorageResourceError,
    StoredExcitation,
    load_bundle,
    save_bundle,
)
from tests.test_measurement import (
    _capture_delayed,
    _raw,
    _run,
)
from tests.test_measurement import (
    apparatus as apparatus,
)
from tests.test_measurement import (
    saved_calibration as saved_calibration,
)


def _prepare(selected, setup, apparatus, inverse=None):
    return module.prepare_measurement_calibration(
        selected, *apparatus, AcquisitionConfig(), inverse or InverseConfig(), setup
    )


def _settings(apparatus):
    return {
        "measurement": asdict(apparatus[0].measurement_config),
        "inverse": asdict(InverseConfig()),
        "delay": asdict(DelayConfig()),
    }


def test_selection_requires_loader_and_defensive_json_snapshot(saved_calibration):
    _, selected, _ = saved_calibration
    with pytest.raises(TypeError, match="load_measurement_calibration"):
        module.MeasurementCalibration()
    summary = selected.to_dict()
    summary["calibration"]["version"] += 1
    summary["source_graph"]["record_ids"].clear()
    assert selected.to_dict()["calibration"]["version"] == selected.calibration.version
    assert selected.to_dict()["source_graph"]["record_ids"]


@pytest.mark.parametrize("damage", ["wrong_block", "noncalibration", "missing_record"])
def test_selection_rejects_wrong_record_or_explicit_block(saved_calibration, damage):
    run, selected, _ = saved_calibration
    record_id = selected.record_id
    block_id = run.block_id
    if damage == "wrong_block":
        block_id += "-different"
    elif damage == "noncalibration":
        record_id = next(
            k for k, v in selected.source.records.items() if v is not selected.calibration
        )
    else:
        record_id = "absent-record"
    with pytest.raises(ValueError):
        module.load_measurement_calibration(
            selected.source.path, record_id, continue_block_id=block_id
        )


@pytest.mark.parametrize("damage", ["manifest", "array"])
def test_selection_detects_mutation_before_reusing_q(saved_calibration, apparatus, damage):
    _, selected, setup = saved_calibration
    if damage == "manifest":
        selected.source.manifest["notes"] = "changed after selection"
    else:
        array = next(iter(selected.source.arrays.values()))
        array.flags.writeable = True
        array[0] = np.nextafter(array[0], np.inf)
        array.flags.writeable = False
    with pytest.raises(ValueError, match="changed after selection"):
        _prepare(selected, setup, apparatus)


def test_preflight_preserves_saved_q_with_a_valid_changed_budget_and_roundtrip(
    saved_calibration, apparatus, tmp_path
):
    _, selected, setup = saved_calibration
    retained = selected.to_dict()["source_array_bytes"]
    reference = next(
        t
        for t in selected.calibration.trials
        if t.trial_id == selected.calibration.reference_trial_id
    )
    design = reference.estimate.source.design
    history_minimum = max(attempt.estimated_workspace_bytes for attempt in design.attempts)
    kernel_minimum = 64 * design.kernel_fft_length + 32 * (
        design.excitation.size + design.coefficients.size + design.effective_kernel.size
    )
    budget = InverseConfig(memory_budget_bytes=max(2 * retained, history_minimum, kernel_minimum))
    assert budget != design.inverse_config
    prepared = _prepare(selected, setup, apparatus, budget)
    assert prepared.design.coefficients is reference.estimate.source.design.coefficients
    assert prepared.design.effective_kernel is reference.estimate.source.design.effective_kernel
    assert prepared.design.inverse_config == budget
    assert prepared.retained_bytes == retained
    saved = save_bundle(tmp_path / "reused-design", [prepared.design], wav=False)
    loaded = load_bundle(saved.path, memory_budget_bytes=budget.memory_budget_bytes)
    restored = loaded.records[loaded.manifest["roots"][0]]
    assert restored.coefficients.tobytes() == design.coefficients.tobytes()
    assert restored.effective_kernel.tobytes() == design.effective_kernel.tobytes()
    assert restored.attempts == design.attempts
    assert restored.inverse_config == budget
    with pytest.raises(StorageResourceError, match="memory budget"):
        _prepare(selected, setup, apparatus, replace(budget, memory_budget_bytes=2 * retained - 1))


def test_preflight_rejects_budget_that_fits_new_ir_but_invalidates_design_history(
    monkeypatch, saved_calibration, apparatus, tmp_path
):
    _, selected, setup = saved_calibration
    prepared = _prepare(selected, setup, apparatus)
    design = prepared.design
    n = apparatus[0].samples.size
    nz = n + design.coefficients.size - 1
    # 元graph・今回IR/view保持・今回畳み込みは収まるが、元設計の受入評価に
    # 記録された作業予算には足りない。録音を始めてから保存失敗してはいけない。
    retained = (
        32 * n
        + 40 * nz
        + prepared.retained_bytes
        + sum(
            array.nbytes
            for array in (
                apparatus[0].samples,
                design.excitation,
                design.coefficients,
                design.effective_kernel,
            )
        )
    )
    kernel_workspace = 64 * design.kernel_fft_length + 32 * (n + design.coefficients.size + nz)
    enough_for_current = max(2 * prepared.retained_bytes, retained, kernel_workspace)
    history_minimum = max(attempt.estimated_workspace_bytes for attempt in design.attempts)
    assert enough_for_current < history_minimum
    budget = InverseConfig(memory_budget_bytes=history_minimum - 1)

    def no_audio(*args, **kwargs):
        pytest.fail("a known invalid saved design budget must be rejected before acquisition")

    monkeypatch.setattr("pyrir.measurement.acquire", no_audio)
    with pytest.raises(StorageResourceError, match="inverse design history"):
        _run(
            tmp_path / "rejected",
            apparatus,
            setup=setup.to_dict(),
            calibration_selection=selected,
            inverse_config=budget,
            wav=False,
        )
    assert not (tmp_path / "rejected").exists()


def test_known_manifest_budget_is_checked_without_audio(monkeypatch, saved_calibration, apparatus):
    _, selected, setup = saved_calibration
    prepared = _prepare(selected, setup, apparatus)
    monkeypatch.setattr(module, "_MANIFEST_LIMIT", prepared.manifest_estimate)
    _prepare(selected, setup, apparatus)
    monkeypatch.setattr(module, "_MANIFEST_LIMIT", prepared.manifest_estimate - 1)
    with pytest.raises(StorageResourceError, match="manifest budget"):
        _prepare(selected, setup, apparatus)


def test_signed_zero_actual_excitation_is_not_an_identical_output(saved_calibration, apparatus):
    _, selected, setup = saved_calibration
    excitation, inventory, selection = apparatus
    values = excitation.samples.copy()
    assert values[0] == 0 and not np.signbit(values[0])
    values[0] = np.float32(-0.0)
    changed = StoredExcitation(values, excitation.measurement_config)
    with pytest.raises(ValueError, match="actual excitation"):
        _prepare(selected, setup, (changed, inventory, selection))


@pytest.mark.parametrize(
    "path,value",
    [
        (("calibration",), None),
        (("calibration", "version"), True),
        (("calibration", "provisional"), 1),
        (("calibration", "median_samples"), False),
        (("calibration", "range_samples"), 0),
        (("calibration", "range_samples"), 0.10000001),
        (("calibration", "included_trial_ids"), ["one"]),
        (("calibration", "sample_std_samples"), None),
        (("analysis_signature",), {}),
        (("analysis_signature", "regularization_alpha"), True),
        (("analysis_signature", "fft_length"), 2048.0),
        (("analysis_signature", "excitation_sha256"), "not a digest"),
        (("reference_delay_config",), {}),
        (("reference_context", "restart_verified"), 0),
        (("source_array_bytes",), True),
        (("source_graph", "roots"), ["not-a-source-root"]),
    ],
)
def test_pending_selection_rejects_malformed_nested_metadata(saved_calibration, path, value):
    _, selected, _ = saved_calibration
    summary = selected.to_dict()
    target = summary
    for key in path[:-1]:
        target = target[key]
    target[path[-1]] = value
    with pytest.raises((TypeError, ValueError)):
        module.validate_measurement_selection(summary)


def test_one_valid_trial_remains_referenceable_with_insufficient_count_notice(
    saved_calibration, tmp_path
):
    _, selected, _ = saved_calibration
    original = selected.calibration
    calibration = summarize_loopback(
        original.trials[:1], config=original.config, calibration_id="one-trial", version=1
    )
    assert calibration.can_reference and calibration.status == "insufficient_count"
    saved = save_bundle(tmp_path / "one-trial", [calibration], wav=False)
    manifest = json.loads((saved.path / "manifest.json").read_text(encoding="utf-8"))
    restored = module.load_measurement_calibration(
        saved.path, manifest["roots"][0], continue_block_id=calibration.context.block_id
    )
    module.validate_measurement_selection(restored.to_dict())
    assert "insufficient_valid_trials" in restored.to_dict()["calibration"]["notices"]


@pytest.mark.parametrize("damage", ["measurement", "alpha", "x", "q"])
def test_childless_session_still_binds_selected_analysis_to_current_data(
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
    raw = _raw(result.path)
    summary = selected.to_dict()
    signature = summary["analysis_signature"]
    if damage == "measurement":
        signature["measurement_config"]["output_level_dbfs"] -= 1
    elif damage == "alpha":
        signature["regularization_alpha"] *= 2
    elif damage == "x":
        signature["excitation_sha256"] = "0" * 64
    else:
        signature["coefficients_sha256"] = "0" * 64
    with pytest.raises(StorageError, match="selected"):
        module.validate_measurement_delay(
            result.path, summary, None, raw, result.response, _settings(apparatus)
        )


@pytest.mark.parametrize("damage", ["missing_estimate", "old_root", "bool_alias"])
def test_child_report_rejects_dangling_or_nonacoustic_ids_and_bool_alias(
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
    summary = deepcopy(result.delay_analysis)
    if damage == "missing_estimate":
        summary["record_ids"]["estimate"] = "absent-record"
    elif damage == "old_root":
        summary["record_ids"]["estimate"] = selected.record_id
    else:
        summary["compatibility"]["can_apply"] = 1
    with pytest.raises(StorageError):
        module.validate_measurement_delay(
            result.path,
            selected.to_dict(),
            summary,
            _raw(result.path),
            result.response,
            _settings(apparatus),
        )
