"""導入済みCLIの契約: 明示ID、保存条件の継承、失敗の終了コードを検査する。"""

import json
import os
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

from pyrir.analysis import frequency_response
from pyrir.cli import main
from pyrir.config import IRWindowConfig, MeasurementConfig, SpectrumConfig
from pyrir.excitation import generate_excitation
from pyrir.inverse import design_inverse, estimate_impulse_response
from pyrir.storage import load_bundle, save_bundle
from pyrir.windowing import prepare_impulse_response


@pytest.fixture(scope="module")
def response():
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
    impulse = estimate_impulse_response(np.pad(output, (7, 0)), design)
    view = prepare_impulse_response(
        impulse, IRWindowConfig(start_lag_samples=-2, stop_lag_samples=64, taper_alpha=0.25)
    )
    return frequency_response(view, SpectrumConfig(fft_length=128, phase_min_magnitude=0.005))


@pytest.fixture
def saved(tmp_path, response):
    path = tmp_path / "original"
    save_bundle(path, (response,), wav=False)
    bundle = load_bundle(path)
    return path, bundle.manifest["roots"][0]


def _command(*arguments):
    # installed wheelを使うCIでも、cwdからソースを偶然importしない同じ入口で実行。
    environment = os.environ.copy()
    environment["PYTHONUTF8"] = "1"
    return subprocess.run(
        [sys.executable, "-m", "pyrir", *map(str, arguments)],
        capture_output=True,
        encoding="utf-8",
        env=environment,
        check=False,
    )


def test_module_help_and_subcommand_help():
    top = _command("--help")
    assert top.returncode == 0
    assert "inspect" in top.stdout and "reanalyze" in top.stdout
    analyze = _command("reanalyze", "--help")
    assert analyze.returncode == 0
    assert "reuse_inverse" in analyze.stdout
    assert "redesign_inverse" in analyze.stdout
    assert "--load-memory-budget-bytes" in analyze.stdout
    assert "未実装" in analyze.stdout


def test_inspect_reports_ids_and_roots_without_reanalysis(saved, capsys, monkeypatch):
    import pyrir.inverse

    def must_not_compute(*args, **kwargs):
        pytest.fail("inspect must not rerun the numerical core")

    monkeypatch.setattr(pyrir.inverse, "design_inverse", must_not_compute)
    monkeypatch.setattr(pyrir.inverse, "estimate_impulse_response", must_not_compute)
    source, target_id = saved
    assert main(["inspect", str(source)]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["warnings"] == []
    assert {entry["id"] for entry in result["records"] if entry["root"]} == {target_id}
    assert any(entry["kind"] == "frequency_response" for entry in result["records"])


def test_reanalysis_requires_explicit_record(saved, tmp_path):
    source, _ = saved
    result = _command("reanalyze", source, tmp_path / "derived", "--no-wav")
    assert result.returncode == 2
    assert "--record" in result.stderr
    assert not (tmp_path / "derived").exists()


def test_reanalysis_module_entrypoint_preserves_unspecified_conditions(saved, tmp_path):
    source, target_id = saved
    before = (source / "manifest.json").read_bytes()
    destination = tmp_path / "derived"
    result = _command(
        "reanalyze",
        source,
        destination,
        "--record",
        target_id,
        "--taper-alpha",
        "0.5",
        "--no-wav",
    )
    assert result.returncode == 0, result.stderr
    summary = json.loads(result.stdout)
    assert summary["status"] == "success"
    assert "FrequencyResponse" in summary["outputs"]
    assert summary["failure"] is None
    assert (source / "manifest.json").read_bytes() == before
    derived = load_bundle(destination)
    runs = [record for record in derived.records.values() if type(record).__name__ == "AnalysisRun"]
    assert len(runs) == 1
    new = runs[0].outputs[-1]
    assert new.view.config.taper_alpha == 0.5
    assert new.view.config.start_lag_samples == -2
    assert new.view.config.stop_lag_samples == 64
    assert new.config.fft_length == 128
    assert new.config.phase_min_magnitude == 0.005
    old = derived.records[target_id]
    assert old.view.config.taper_alpha == 0.25
    assert new.view.source.design is old.view.source.design
    assert not list(destination.rglob("*.wav"))


@pytest.mark.parametrize(
    "options",
    [
        ["--regularization-alpha", "1e-7"],
        ["--memory-budget-bytes", "1000000"],
        ["--taper-alpha", "2"],
        ["--fft-length", "0"],
        ["--calibration-record", "nonexistent"],
    ],
)
def test_invalid_overrides_are_input_errors_without_output(saved, tmp_path, capsys, options):
    source, target_id = saved
    destination = tmp_path / "invalid"
    code = main(["reanalyze", str(source), str(destination), "--record", target_id, *options])
    assert code == 2
    result = json.loads(capsys.readouterr().err)
    assert result["status"] == "input_error"
    assert not destination.exists()


def test_unknown_record_is_input_error(saved, tmp_path, capsys):
    source, _ = saved
    assert main(["reanalyze", str(source), str(tmp_path / "derived"), "--record", "missing"]) == 2
    assert json.loads(capsys.readouterr().err)["status"] == "input_error"


@pytest.mark.parametrize("budget", ["0", "1"])
def test_load_budget_failure_is_input_error(saved, capsys, budget):
    source, _ = saved
    assert main(["inspect", str(source), "--load-memory-budget-bytes", budget]) == 2
    assert json.loads(capsys.readouterr().err)["status"] == "input_error"


def test_missing_bundle_is_input_error(tmp_path, capsys):
    assert main(["inspect", str(tmp_path / "missing")]) == 2
    assert json.loads(capsys.readouterr().err)["status"] == "input_error"


def test_calculation_failure_is_saved_with_nonzero_status(saved, tmp_path, capsys):
    source, target_id = saved
    destination = tmp_path / "failure"
    assert (
        main(
            [
                "reanalyze",
                str(source),
                str(destination),
                "--record",
                target_id,
                "--inverse-mode",
                "redesign_inverse",
                "--memory-budget-bytes",
                "1",
                "--no-wav",
            ]
        )
        == 3
    )
    result = json.loads(capsys.readouterr().out)
    assert result["status"] == "failed"
    assert result["failure"]["error_type"] == "InverseResourceError"
    bundle = load_bundle(destination)
    failures = [
        record for record in bundle.records.values() if type(record).__name__ == "OperationFailure"
    ]
    assert failures
    assert bundle.records[target_id].view.config.taper_alpha == 0.25


def test_existing_destination_is_save_failure_not_success(saved, capsys):
    source, target_id = saved
    before = (source / "manifest.json").read_bytes()
    assert main(["reanalyze", str(source), str(source), "--record", target_id, "--no-wav"]) == 1
    assert json.loads(capsys.readouterr().err)["status"] == "save_error"
    assert (source / "manifest.json").read_bytes() == before


def test_inspect_reports_missing_wav_warning(tmp_path, response, capsys):
    destination = tmp_path / "wav-warning"
    result = save_bundle(destination, (response,))
    written = next(artifact for artifact in result.artifacts if artifact["status"] == "written")
    # artifactの公開pathを使い、正本NPYへは触れず交換ファイルだけの失敗を検査する。
    (destination / Path(written["path"])).unlink()
    assert main(["inspect", str(destination)]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["warnings"]


def test_assess_loopback_cli_retains_parent_records_and_distinguishes_outcomes(
    response, tmp_path, capsys
):
    """新しい結果だけを既存の取得履歴へ追加し、明示選択に使うrecord IDを返す。"""
    from dataclasses import replace

    from pyrir.calibration import (
        REQUIRED_CONFIGURATION_KEYS,
        REQUIRED_PATH_KEYS,
        AcquisitionContext,
        LoopbackTrial,
        summarize_loopback,
    )
    from pyrir.delay import estimate_peak_delay
    from pyrir.inverse import estimate_impulse_response

    source = tmp_path / "source"
    output = tmp_path / "assessment"
    impulse = response.view.source
    design = impulse.design
    original = estimate_peak_delay(impulse)
    early = estimate_peak_delay(estimate_impulse_response(np.roll(impulse.recording, -1), design))
    context = AcquisitionContext(
        block_id="cli-test",
        stream_id="first",
        configuration=tuple((key, "test") for key in REQUIRED_CONFIGURATION_KEYS),
        path=tuple((key, "test") for key in REQUIRED_PATH_KEYS),
    )
    trials = tuple(
        LoopbackTrial(
            trial_id=f"trial-{i}",
            estimate=early if i == 1 else original,
            context=replace(context, stream_id=f"stream-{i}"),
            acquisition_status="valid",
        )
        for i in range(5)
    )
    calibration = summarize_loopback(trials, calibration_id="cli-test", version=2)
    save_bundle(source, [calibration, response], wav=False)
    before = (source / "manifest.json").read_bytes()
    source_manifest = json.loads(before)
    parent_id = source_manifest["roots"][0]
    args = ["assess-loopback", str(source), str(output), "--record", parent_id, "--no-wav"]
    assert main(args) == 0
    report = json.loads(capsys.readouterr().out)
    restored = load_bundle(output)
    assessment = restored.records[report["assessment_record_id"]]
    assert assessment.calibration is restored.records[parent_id]
    assert assessment.calibration.version == 2
    assert assessment.status == report["status"] == "additional_trials_required"
    assert report["additional_trials"] == 5
    assert report["representative_samples"] is None
    assert report["strict_status"] == "unstable"
    assert restored.manifest["roots"] == [*source_manifest["roots"], report["assessment_record_id"]]
    assert restored.manifest["arrays"] == source_manifest["arrays"]
    assert restored.manifest["records"][-1]["provenance"]["source_record_id"] == parent_id
    assert main(args) == 1
    assert json.loads(capsys.readouterr().err)["status"] == "save_error"
    assert (source / "manifest.json").read_bytes() == before
    assert main(["assess-loopback", str(source), str(output), "--record", "missing"]) == 2
    assert json.loads(capsys.readouterr().err)["status"] == "input_error"
