"""D044の候補を明示選択する測定経路。実機取得や将来の安定性は検証しない。"""

import json
import shutil
from copy import deepcopy
from dataclasses import replace

import numpy as np
import pytest

import pyrir._measurement_calibration as selection_module
import pyrir.loopback as loopback_module
import pyrir.measurement as measurement_module
from pyrir._loopback_context import LoopbackSetup
from pyrir.calibration_policy import assess_existing_loopback
from pyrir.cli import main
from pyrir.config import CalibrationConfig
from pyrir.measurement import load_measurement_calibration, load_measurement_session
from pyrir.storage import (
    StorageError,
    StoredExcitation,
    load_bundle,
    save_bundle,
    save_derived_bundle,
)
from tests.test_measurement import _capture_delayed, _install_capture, _raw, _run
from tests.test_measurement import apparatus as apparatus
from tests.test_measurement import saved_calibration as saved_calibration
from tests.test_measurement_calibration import _settings


@pytest.fixture
def bounded_source(monkeypatch, tmp_path, apparatus):
    """既知の短い2タップ系を10回。親中央値と主群中央値を意図的に異ならせる。"""
    setup = LoopbackSetup(
        driver="generic synthetic driver",
        driver_version="1",
        driver_buffer="declared 64 samples",
        input_mode="line",
        input_gain="0 dB",
        output_gain="0 dB",
        dsp="bypassed",
        connection_id="synthetic-bounded-connection",
    )
    positions = iter((2, 3, 3.01, 3.02, 3.03, 3.04, 3.05, 2.02, 3.06, 3.07))
    count = 0

    def delayed(capture):
        nonlocal count
        count += 1
        delay = next(positions)
        integer, fraction = int(delay), np.float32(delay - int(delay))
        x = capture.excitation.samples
        first = np.pad(x[:-integer], (integer, 0))
        second = np.pad(x[: -integer - 1], (integer + 1, 0))
        y = np.float32(0.5) * ((np.float32(1) - fraction) * first + fraction * second)
        return replace(capture, samples=y, stream_id=f"bounded-stream-{count}")

    _install_capture(monkeypatch, delayed)
    monkeypatch.setattr(loopback_module, "acquire", measurement_module.acquire)
    run = loopback_module.run_loopback(
        tmp_path / "ten-trials",
        *apparatus,
        setup=setup,
        calibration_config=CalibrationConfig(repetitions=10),
        enable_asio=True,
        wav=False,
    )
    assert run.status == "completed", run.reasons
    source = load_bundle(run.calibration_bundle_path)
    parent = source.records[run.calibration_record_id]
    assessment = assess_existing_loopback(parent)
    assert assessment.status == "representative_candidate"
    assert parent.status == "unstable" and not parent.can_reference
    assert abs(assessment.representative_samples - parent.median_samples) > 0.001
    saved = save_derived_bundle(tmp_path / "candidate-source", source, (assessment,), wav=False)
    loaded = load_bundle(saved.path)
    record_id = next(
        row["id"]
        for row in loaded.manifest["records"]
        if row["kind"] == "bounded_calibration_assessment"
    )
    selected = load_measurement_calibration(saved.path, record_id, continue_block_id=run.block_id)
    return selected, setup


def _measure(monkeypatch, tmp_path, apparatus, bounded_source):
    selected, setup = bounded_source
    _capture_delayed(monkeypatch, 8)
    result = _run(
        tmp_path / "measurement",
        apparatus,
        setup=setup.to_dict(),
        calibration_selection=selected,
        wav=False,
    )
    assert result.status == "completed", result.reasons
    return result


def test_explicit_candidate_uses_representative_and_preserves_strict_parent_and_graph(
    monkeypatch, tmp_path, apparatus, bounded_source
):
    selected, _ = bounded_source
    before = {
        p.relative_to(selected.source.path): p.read_bytes()
        for p in selected.source.path.rglob("*")
        if p.is_file()
    }
    result = _measure(monkeypatch, tmp_path, apparatus, bounded_source)
    summary = result.delay_analysis
    assert selected.record_id in selected.source.records
    assert selected.assessment is selected.source.records[selected.record_id]
    assert selected.assessment.calibration is selected.calibration
    assert summary["reference"]["status"] == "unstable"
    assert summary["reference"]["median_samples"] == selected.calibration.median_samples
    assert summary["reference_delay_samples"] == selected.assessment.representative_samples
    assert summary["residual_delay_samples"] == (
        summary["estimate"]["lag_samples"] - selected.assessment.representative_samples
    )
    assert summary["residual_delay_samples"] != (
        summary["estimate"]["lag_samples"] - selected.calibration.median_samples
    )
    assert "representative_delay_selected" in summary["compatibility"]["notices"]
    child = load_bundle(result.path / "delay-analysis")
    ids = summary["record_ids"]
    correction = child.records[ids["correction"]]
    assert correction.assessment is child.records[ids["assessment"]]
    assert correction.calibration is child.records[ids["calibration"]]
    assert correction.assessment.calibration is correction.calibration
    assert correction.calibration.status == "unstable"
    assert len(correction.calibration.trials) == 10
    assert correction.calibration.exclusions == ()
    assert len(correction.assessment.nonrepresentative_trial_ids) == 2
    assert correction.samples.tobytes() == result.response.samples.tobytes()
    for identifier, values in selected.source.arrays.items():
        assert child.arrays[identifier].tobytes() == values.tobytes()
    assert before == {
        p.relative_to(selected.source.path): p.read_bytes()
        for p in selected.source.path.rglob("*")
        if p.is_file()
    }
    # 外部の選択元が無くても、childの全graphだけで選択・補正を検査できる。
    shutil.rmtree(selected.source.path)
    restored = load_measurement_session(result.path)
    assert restored["schema_version"] == "1.3.0"
    assert restored["calibration_selection"] == selected.to_dict()
    assert restored["delay_analysis"] == summary


def test_unstable_parent_is_not_automatically_upgraded_when_candidate_exists(bounded_source):
    selected, _ = bounded_source
    with pytest.raises(ValueError, match="cannot be referenced"):
        load_measurement_calibration(
            selected.source.path,
            selected.to_dict()["calibration_record_id"],
            continue_block_id=selected.continue_block_id,
        )


def test_stable_assessment_record_does_not_select_the_candidate_path(saved_calibration, tmp_path):
    _, selected, _ = saved_calibration
    assessment = assess_existing_loopback(selected.calibration)
    assert assessment.status == "stable_provisional"
    saved = save_bundle(tmp_path / "stable-assessment", (assessment,), wav=False)
    bundle = load_bundle(saved.path)
    with pytest.raises(ValueError, match="not a representative candidate"):
        load_measurement_calibration(
            saved.path, bundle.manifest["roots"][0], continue_block_id=selected.continue_block_id
        )


@pytest.mark.parametrize("fail_before_estimate", [False, True])
def test_failed_candidate_application_preserves_selected_assessment_identity(
    monkeypatch, tmp_path, apparatus, bounded_source, fail_before_estimate
):
    selected, setup = bounded_source
    _install_capture(monkeypatch, lambda capture: replace(capture, reported_input_latency_s=0.03))
    if fail_before_estimate:

        def stop(*args, **kwargs):
            raise RuntimeError("synthetic peak estimation failure")

        monkeypatch.setattr(selection_module, "estimate_peak_delay", stop)
    result = _run(
        tmp_path / "failed-measurement",
        apparatus,
        setup=setup.to_dict(),
        calibration_selection=selected,
        wav=False,
    )
    assert result.status == "failed" and result.response is not None
    assert result.delay_analysis["status"] == "unavailable"
    assert result.delay_analysis["residual_delay_samples"] is None
    child = load_bundle(result.path / "delay-analysis")
    ids = result.delay_analysis["record_ids"]
    failure = child.records[ids["failure"]]
    assert failure.inputs[1] is child.records[ids["calibration"]]
    assert failure.inputs[2] is child.records[ids["assessment"]]
    restored = load_measurement_session(result.path)
    assert restored["schema_version"] == "1.3.0"
    assert restored["delay_analysis"] == result.delay_analysis
    # 同値の別容器でも、選択したassessmentを参照しない失敗記録は受け付けない。
    object.__setattr__(failure, "inputs", (*failure.inputs[:2], replace(failure.inputs[2])))
    monkeypatch.setattr(selection_module, "load_bundle", lambda *args, **kwargs: child)
    with pytest.raises(StorageError, match="failure inputs"):
        selection_module.validate_measurement_delay(
            result.path,
            selected.to_dict(),
            result.delay_analysis,
            _raw(result.path),
            result.response,
            _settings(apparatus),
        )


@pytest.mark.parametrize(
    "damage", ["schema", "selected_id", "child_id", "representative", "parent"]
)
def test_candidate_session_rejects_wrong_selection_or_reference_snapshot(
    monkeypatch, tmp_path, apparatus, bounded_source, damage
):
    result = _measure(monkeypatch, tmp_path, apparatus, bounded_source)
    path = result.path / "session.json"
    document = json.loads(path.read_text(encoding="utf-8"))
    selected = document["calibration_selection"]
    if damage == "schema":
        document["schema_version"] = "1.2.0"
    elif damage == "selected_id":
        selected["record_id"] = selected["calibration_record_id"]
    elif damage == "child_id":
        document["delay_analysis"]["record_ids"]["assessment"] = selected["calibration_record_id"]
    elif damage == "representative":
        document["delay_analysis"]["reference_delay_samples"] += 1
    else:
        selected["calibration"]["status"] = "stable_provisional"
    path.write_text(json.dumps(document, ensure_ascii=False), encoding="utf-8")
    with pytest.raises(StorageError):
        load_measurement_session(result.path)


@pytest.mark.parametrize(
    "key,value",
    [
        ("status", "stable_provisional"),
        ("notices", []),
        ("representative_samples", True),
        ("additional_trials", False),
        ("initial_range_samples", 0.0),
        ("representative_range_samples", 0.11),
        ("representative_trial_ids", []),
        ("nonrepresentative_trial_ids", []),
    ],
)
def test_pending_candidate_selection_checks_snapshot_without_loading_source(
    bounded_source, key, value
):
    selected, _ = bounded_source
    summary = deepcopy(selected.to_dict())
    summary["assessment"][key] = value
    with pytest.raises(StorageError):
        selection_module.validate_measurement_selection(summary)


def test_successful_child_must_bind_exact_selected_assessment(
    monkeypatch, tmp_path, apparatus, bounded_source
):
    result = _measure(monkeypatch, tmp_path, apparatus, bounded_source)
    selected, _ = bounded_source
    child = load_bundle(result.path / "delay-analysis")
    ids = result.delay_analysis["record_ids"]
    correction = child.records[ids["correction"]]
    object.__setattr__(correction, "assessment", replace(correction.assessment))
    monkeypatch.setattr(selection_module, "load_bundle", lambda *args, **kwargs: child)
    with pytest.raises(StorageError, match="correction reference"):
        selection_module.validate_measurement_delay(
            result.path,
            selected.to_dict(),
            result.delay_analysis,
            _raw(result.path),
            result.response,
            _settings(apparatus),
        )


def test_mutated_candidate_is_rejected_before_acquisition(
    monkeypatch, tmp_path, apparatus, bounded_source
):
    selected, setup = bounded_source
    object.__setattr__(
        selected.assessment,
        "representative_samples",
        selected.assessment.representative_samples + 1,
    )

    def forbidden(*args, **kwargs):
        pytest.fail("invalid candidate must fail before acquisition")

    monkeypatch.setattr(measurement_module, "acquire", forbidden)
    with pytest.raises(ValueError):
        _run(
            tmp_path / "not-created",
            apparatus,
            setup=setup.to_dict(),
            calibration_selection=selected,
            wav=False,
        )
    assert not (tmp_path / "not-created").exists()


def test_cli_selects_saved_candidate_id_and_info_preserves_the_new_session(
    monkeypatch, tmp_path, apparatus, bounded_source, capsys
):
    selected, setup = bounded_source
    inventory_path, setup_path = tmp_path / "inventory.json", tmp_path / "setup.json"
    inventory_path.write_text(json.dumps(apparatus[1].to_dict()), encoding="utf-8")
    setup_path.write_text(json.dumps(setup.to_dict()), encoding="utf-8")
    excitation_id = next(
        key for key, value in selected.source.records.items() if isinstance(value, StoredExcitation)
    )
    output = tmp_path / "cli-candidate"
    captures = _capture_delayed(monkeypatch, 8)
    arguments = [
        "audio",
        "measure",
        "--inventory",
        str(inventory_path),
        "--host-api",
        "0",
        "--input-device",
        "0",
        "--output-device",
        "0",
        "--input-channel",
        "1",
        "--output-channel",
        "1",
        "--sample-rate",
        "1024",
        "--clock-evidence",
        apparatus[2].clock_evidence,
        "--excitation-bundle",
        str(selected.source.path),
        "--excitation-record",
        excitation_id,
        "--calibration-bundle",
        str(selected.source.path),
        "--calibration-record",
        selected.record_id,
        "--continue-block",
        selected.continue_block_id,
        "--setup-json",
        str(setup_path),
        "--output",
        str(output),
        "--enable-asio",
        "--no-wav",
    ]
    assert main(arguments) == 0
    report = json.loads(capsys.readouterr().out)
    assert len(captures) == 1
    assert report["calibration_selection"]["record_id"] == selected.record_id
    assert report["delay_analysis"]["reference"]["status"] == "unstable"
    assert report["delay_analysis"]["assessment"]["status"] == "representative_candidate"
    assert main(["audio", "measurement-info", str(output)]) == 0
    restored = json.loads(capsys.readouterr().out)
    assert restored["schema_version"] == "1.3.0"
    assert restored["delay_analysis"] == report["delay_analysis"]
    assert len(captures) == 1
