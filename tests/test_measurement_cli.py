"""音響測定CLIの境界。取得APIを差し替え、実機を開かず正本の入出力を使う。"""

import json
import os
import subprocess
import sys
from copy import deepcopy
from dataclasses import asdict, replace
from pathlib import Path
from types import ModuleType, SimpleNamespace

import numpy as np
import pytest

from pyrir._audio_models import AudioDeviceInfo, AudioInventory, HostApiInfo
from pyrir.audio_devices import AudioBackendError
from pyrir.cli import main
from pyrir.config import DelayConfig, MeasurementConfig
from pyrir.excitation import generate_excitation
from pyrir.storage import (
    Recording,
    RecordMetadata,
    StorageWriteError,
    StoredExcitation,
    load_bundle,
    save_bundle,
)


@pytest.fixture
def source(tmp_path):
    config = MeasurementConfig(
        sweep_duration_s=0.01,
        pre_silence_s=0.001,
        post_silence_s=0.002,
        fade_in_s=0,
        fade_out_s=0,
    )
    samples = generate_excitation(config)
    # 再生成で置換すると1 ULPを失う実励振。configだけの比較にしない。
    samples[100] = np.nextafter(samples[100], np.float32(1))
    excitation = StoredExcitation(samples, config)
    provenance = {
        "origin": "synthetic",
        "processed_at": "2026-01-02T03:04:05Z",
        "software": None,
        "source_bundle_id": None,
        "source_record_id": None,
    }
    path = tmp_path / "保存励振"
    save_bundle(
        path,
        (excitation, Recording(np.zeros(4, dtype=np.float32), 48000)),
        wav=False,
        metadata=(RecordMetadata(excitation, provenance),),
    )
    bundle = load_bundle(path)
    excitation_id = next(
        key for key, value in bundle.records.items() if isinstance(value, StoredExcitation)
    )
    wrong_id = next(key for key, value in bundle.records.items() if isinstance(value, Recording))
    inventory = AudioInventory(
        collected_at="2026-11-17T00:00:00Z",
        sounddevice_version="0.5.6",
        portaudio_version=1246976,
        portaudio_version_text="synthetic fixture; no hardware test",
        platform="synthetic platform",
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
                name="合成機器①",
                host_api=0,
                host_api_name="ASIO",
                max_input_channels=4,
                max_output_channels=4,
                default_sample_rate_hz=48000,
                default_low_input_latency_s=0.01,
                default_high_input_latency_s=0.1,
                default_low_output_latency_s=0.01,
                default_high_output_latency_s=0.1,
            ),
        ),
    )
    inventory_path = tmp_path / "機器一覧.json"
    inventory_path.write_text(json.dumps(inventory.to_dict()), encoding="utf-8")
    return SimpleNamespace(
        path=path,
        bundle=bundle,
        excitation_id=excitation_id,
        wrong_id=wrong_id,
        inventory_path=inventory_path,
        output=tmp_path / "測定結果",
    )


def _arguments(source, action="measure", *extra, saved=True):
    args = [
        "audio",
        action,
        "--inventory",
        str(source.inventory_path),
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
        "--clock-evidence",
        "合成機器の同一入出力・実機ではない",
        "--output",
        str(source.output),
    ]
    if saved:
        args += [
            "--excitation-bundle",
            str(source.path),
            "--excitation-record",
            source.excitation_id,
        ]
    return args + list(extra)


@pytest.fixture
def runner(monkeypatch):
    # CLIだけの責務を調べる境界stub。coreの取得・保存試験とは独立させる。
    module = ModuleType("pyrir.measurement")
    state = SimpleNamespace(
        calls=[],
        status="completed",
        reasons=(),
        warnings=[],
        error=None,
        load_calls=[],
        loaded={"status": "cancelled"},
        load_error=None,
        failure=None,
        quality_diagnostics=None,
        report_fields={},
    )

    def run(*args, **kwargs):
        state.calls.append((args, kwargs))
        if state.error is not None:
            raise state.error
        kwargs["progress"]({"stage": "synthetic", "message": "取得終了"})
        return SimpleNamespace(
            status=state.status,
            reasons=state.reasons,
            to_dict=lambda: {
                "status": state.status,
                "reasons": list(state.reasons),
                "warnings": state.warnings.copy(),
                "failure": state.failure,
                "quality_diagnostics": deepcopy(state.quality_diagnostics),
                **deepcopy(state.report_fields),
            },
        )

    def load(path):
        state.load_calls.append(path)
        if state.load_error is not None:
            raise state.load_error
        return state.loaded.copy()

    module.run_measurement = run
    module.load_measurement_session = load
    monkeypatch.setitem(sys.modules, "pyrir.measurement", module)
    return state


@pytest.fixture
def calibration_source(source, monkeypatch):
    """校正loader境界を差し替え、現在の申告JSONを独立して用意する。"""
    setup = {
        "driver": "current synthetic driver",
        "driver_version": "1.2.3",
        "driver_buffer": "512 Samples",
        "input_mode": "今回のマイク入力",
        "input_gain": "今回のゲイン表示 12",
        "output_gain": "今回の出力ゲイン表示 0",
        "dsp": "現在のDSP申告",
        "connection_id": "explicit-current-connection",
    }
    setup_path = source.path.parent / "今回の設定.json"
    setup_path.write_text(json.dumps(setup, ensure_ascii=False), encoding="utf-8-sig")
    state = SimpleNamespace(
        setup=setup,
        setup_path=setup_path,
        path=source.path.parent / "選択した校正" / "result",
        record_id="r_explicit_calibration",
        block_id="declared-continuing-block",
        selection=object(),
        calls=[],
        error=None,
    )
    module = ModuleType("pyrir._measurement_calibration")

    def load(path, record_id, *, continue_block_id):
        state.calls.append((path, record_id, continue_block_id))
        if state.error is not None:
            raise state.error
        return state.selection

    module.load_measurement_calibration = load
    monkeypatch.setitem(sys.modules, "pyrir._measurement_calibration", module)
    return state


def _calibration_arguments(calibration):
    return [
        "--calibration-bundle",
        str(calibration.path),
        "--calibration-record",
        calibration.record_id,
        "--continue-block",
        calibration.block_id,
        "--setup-json",
        str(calibration.setup_path),
    ]


def _input_error(capsys):
    captured = capsys.readouterr()
    assert captured.out == ""
    report = json.loads(captured.err)
    assert report["status"] == "input_error"
    return report


@pytest.mark.parametrize("action", ["level-check", "measure"])
def test_one_default_capture_preserves_defaults_and_reports_progress(
    source, runner, capsys, action
):
    assert main(_arguments(source, action, saved=False)) == 0
    assert len(runner.calls) == 1
    args, options = runner.calls[0]
    assert args[0] == source.output
    assert args[1].measurement_config == MeasurementConfig()
    np.testing.assert_array_equal(args[1].samples, generate_excitation(MeasurementConfig()))
    assert args[2].devices[0].name == "合成機器①"
    assert args[3].sample_rate_hz == 48000
    assert options["mode"] == action.replace("-", "_")
    assert options["setup"] is None
    assert options["wav"] is True
    assert options["ir_wav_format"] == "full"
    assert options["enable_asio"] is False
    assert "calibration_selection" not in options
    assert "delay_config" not in options
    assert options["excitation_provenance"]["origin"] == "computed"
    if action == "level-check":
        assert options["inverse_config"] is None
        assert "repetitions" not in options
    else:
        assert options["inverse_config"].regularization_alpha == 1e-8
        assert options["repetitions"] == 1
    assert options["acquisition_config"].blocksize == 0
    assert options["acquisition_config"].latency == "high"
    captured = capsys.readouterr()
    assert json.loads(captured.out)["source_warnings"] == []
    assert json.loads(captured.err) == {"progress": {"stage": "synthetic", "message": "取得終了"}}


@pytest.mark.parametrize("count", [1, 2, 3, 5, 7, 12])
def test_repeated_measurement_keeps_one_excitation_and_one_session(source, runner, count):
    assert main(_arguments(source, "measure", "--repetitions", str(count))) == 0
    assert len(runner.calls) == 1
    args, options = runner.calls[0]
    assert options["mode"] == "measure" and options["repetitions"] == count
    assert args[0] == source.output
    np.testing.assert_array_equal(
        args[1].samples, source.bundle.records[source.excitation_id].samples
    )


@pytest.mark.parametrize("count", ["-1", "0", "3.5", "1e2", "1_0", "9" * 100])
def test_unsupported_repetition_counts_never_start_audio(source, runner, count):
    with pytest.raises(SystemExit) as raised:
        main(_arguments(source, "measure", "--repetitions", count))
    assert raised.value.code == 2
    assert not runner.calls and not source.output.exists()


def test_repeated_measurement_preserves_selected_calibration(source, runner, calibration_source):
    options = _calibration_arguments(calibration_source)
    assert main(_arguments(source, "measure", *options, "--repetitions", "4")) == 0
    assert len(runner.calls) == 1
    _, settings = runner.calls[0]
    assert settings["calibration_selection"] is calibration_source.selection
    assert settings["repetitions"] == 4


@pytest.mark.parametrize("action", ["level-check", "measure"])
def test_saved_actual_excitation_and_provenance_are_not_regenerated(
    source, runner, monkeypatch, capsys, action
):
    def no_generation(*args, **kwargs):
        pytest.fail("saved actual excitation must not be regenerated")

    monkeypatch.setattr("pyrir.excitation.generate_excitation", no_generation)
    assert main(_arguments(source, action)) == 0
    args, options = runner.calls[0]
    assert (
        args[1].samples.tobytes() == source.bundle.records[source.excitation_id].samples.tobytes()
    )
    assert options["excitation_provenance"] == {
        "origin": "synthetic",
        "processed_at": "2026-01-02T03:04:05Z",
        "software": None,
        "source_bundle_id": source.bundle.bundle_id,
        "source_record_id": source.excitation_id,
    }
    assert json.loads(capsys.readouterr().out)["source_warnings"] == []


def test_missing_source_wav_preserves_master_and_reports_warning(source, runner, capsys):
    excitation = source.bundle.records[source.excitation_id]
    saved = save_bundle(source.path.parent / "with-wav", (excitation,))
    (saved.path / saved.artifacts[0]["path"]).unlink()
    loaded = load_bundle(saved.path)
    source.path = saved.path
    source.excitation_id = loaded.manifest["roots"][0]
    assert main(_arguments(source)) == 0
    assert runner.calls[0][0][1].samples.tobytes() == excitation.samples.tobytes()
    assert json.loads(capsys.readouterr().out)["source_warnings"] == [
        asdict(warning) for warning in loaded.warnings
    ]
    assert loaded.warnings


def test_explicit_low_level_config_setup_bom_and_options_forwarded(source, runner, capsys):
    config_path = source.path.parent / "小音量設定.json"
    config_path.write_text(json.dumps({"output_level_dbfs": -40}), encoding="utf-8-sig")
    setup_path = source.path.parent / "設置.json"
    setup = {"マイク": "位置①", "HA": "表示値 −8（単位未確認）"}
    setup_path.write_text(json.dumps(setup, ensure_ascii=False), encoding="utf-8-sig")
    assert (
        main(
            _arguments(
                source,
                "measure",
                "--measurement-config",
                str(config_path),
                "--setup-json",
                str(setup_path),
                "--sample-rate",
                "44100",
                "--enable-asio",
                "--blocksize",
                "512",
                "--latency",
                "0.03",
                "--timeout",
                "20",
                "--max-callback-records",
                "50",
                "--memory-budget-bytes",
                "40000000",
                "--analysis-memory-budget-bytes",
                "8000000",
                "--regularization-alpha",
                "1e-7",
                "--no-wav",
                "--ir-wav-format",
                "lag_zero",
                saved=False,
            )
        )
        == 0
    )
    args, options = runner.calls[0]
    assert args[1].measurement_config.sample_rate_hz == 44100
    assert args[1].measurement_config.output_level_dbfs == -40
    assert np.max(np.abs(args[1].samples)) == pytest.approx(0.01, abs=1e-9)
    assert options["setup"] == setup
    assert options["wav"] is False
    assert options["ir_wav_format"] == "lag_zero"
    assert options["enable_asio"] is True
    acquisition = options["acquisition_config"]
    assert (acquisition.blocksize, acquisition.latency, acquisition.timeout_s) == (512, 0.03, 20)
    assert acquisition.max_callback_records == 50
    assert acquisition.memory_budget_bytes == 40000000
    assert options["inverse_config"].regularization_alpha == 1e-7
    assert options["inverse_config"].memory_budget_bytes == 8000000
    assert json.loads(capsys.readouterr().out)["status"] == "completed"


@pytest.mark.parametrize(
    ("extra", "expected"),
    [
        ([], DelayConfig()),
        (["--delay-search-start", "0.02"], DelayConfig(search_start_s=0.02)),
        (["--delay-search-stop", "0.8"], DelayConfig(search_stop_s=0.8)),
        (
            ["--delay-search-start", "0.02", "--delay-search-stop", "0.8"],
            DelayConfig(search_start_s=0.02, search_stop_s=0.8),
        ),
    ],
)
def test_explicit_calibration_and_current_setup_reach_api(
    source, runner, calibration_source, capsys, extra, expected
):
    assert (
        main(_arguments(source, "measure", *_calibration_arguments(calibration_source), *extra))
        == 0
    )
    assert calibration_source.calls == [
        (str(calibration_source.path), calibration_source.record_id, calibration_source.block_id)
    ]
    _, options = runner.calls[0]
    assert options["calibration_selection"] is calibration_source.selection
    assert options["delay_config"] == expected
    assert options["setup"] == calibration_source.setup
    assert options["ir_wav_format"] == "full"
    assert len(runner.calls) == 1
    assert json.loads(capsys.readouterr().out)["status"] == "completed"


@pytest.mark.parametrize("present", [(0,), (1,), (2,), (0, 1), (0, 2), (1, 2)])
def test_calibration_references_require_all_three_before_loader_or_audio(
    source, runner, calibration_source, capsys, present
):
    pairs = [
        ("--calibration-bundle", str(calibration_source.path)),
        ("--calibration-record", calibration_source.record_id),
        ("--continue-block", calibration_source.block_id),
    ]
    options = [part for index in present for part in pairs[index]]
    assert main(_arguments(source, "measure", *options)) == 2
    assert "supplied together" in _input_error(capsys)["message"]
    assert calibration_source.calls == []
    assert runner.calls == []
    assert not source.output.exists()


@pytest.mark.parametrize("option", ["--delay-search-start", "--delay-search-stop"])
def test_delay_bounds_without_calibration_do_not_select_a_calibration(
    source, runner, calibration_source, capsys, option
):
    assert main(_arguments(source, "measure", option, "0.1")) == 2
    assert "require explicit calibration" in _input_error(capsys)["message"]
    assert calibration_source.calls == []
    assert runner.calls == []


@pytest.mark.parametrize("case", ["absent", "missing", "extra", "empty"])
def test_selected_calibration_requires_current_six_field_setup(
    source, runner, calibration_source, capsys, case
):
    options = _calibration_arguments(calibration_source)
    setup = calibration_source.setup.copy()
    if case == "absent":
        options = options[:-2]
    elif case == "missing":
        del setup["input_mode"]
    elif case == "extra":
        setup["unrecognized"] = "not copied or ignored"
    else:
        setup["connection_id"] = " "
    calibration_source.setup_path.write_text(json.dumps(setup), encoding="utf-8")
    assert main(_arguments(source, "measure", *options)) == 2
    _input_error(capsys)
    assert calibration_source.calls == []
    assert runner.calls == []


def test_measurement_accepts_unreported_gain_notes(source, runner, calibration_source, capsys):
    setup = dict(calibration_source.setup, output_gain=None)
    del setup["input_gain"]
    calibration_source.setup_path.write_text(json.dumps(setup), encoding="utf-8")
    assert main(_arguments(source, "measure", *_calibration_arguments(calibration_source))) == 0
    assert runner.calls[0][1]["setup"] == setup
    assert json.loads(capsys.readouterr().out)["status"] == "completed"


@pytest.mark.parametrize(
    "extra",
    [
        ["--delay-search-start", "nan"],
        ["--delay-search-stop", "inf"],
        ["--delay-search-start", "1", "--delay-search-stop", "1"],
        ["--delay-search-start", "2", "--delay-search-stop", "1"],
        ["--calibration-record", " "],
        ["--continue-block", ""],
    ],
)
def test_invalid_calibration_options_do_not_load_or_acquire(
    source, runner, calibration_source, capsys, extra
):
    assert (
        main(_arguments(source, "measure", *_calibration_arguments(calibration_source), *extra))
        == 2
    )
    _input_error(capsys)
    assert calibration_source.calls == []
    assert runner.calls == []


@pytest.mark.parametrize(
    "error", [ValueError("unstable calibration"), OSError("unreadable calibration")]
)
def test_calibration_load_error_is_input_error_before_acquisition(
    source, runner, calibration_source, capsys, error
):
    calibration_source.error = error
    assert main(_arguments(source, "measure", *_calibration_arguments(calibration_source))) == 2
    assert _input_error(capsys)["error_type"] == type(error).__name__
    assert len(calibration_source.calls) == 1
    assert runner.calls == []
    assert not source.output.exists()


@pytest.mark.parametrize(
    "payload",
    [
        '{"speaker":"one","speaker":"two"}',
        '{"HA":NaN}',
        "[]",
        '{"HA":null}',
        '{"HA":1}',
        '{"HA":" "}',
        '{" ":"one"}',
        "{}" + " " * 65536,
    ],
)
def test_invalid_optional_setup_is_rejected_before_audio(source, runner, capsys, payload):
    path = source.path.parent / "setup.json"
    path.write_text(payload, encoding="utf-8")
    assert main(_arguments(source, "measure", "--setup-json", str(path))) == 2
    _input_error(capsys)
    assert runner.calls == []
    assert not source.output.exists()


def test_empty_optional_setup_does_not_invent_values(source, runner, capsys):
    path = source.path.parent / "setup.json"
    path.write_text("{}", encoding="utf-8")
    assert main(_arguments(source, "level-check", "--setup-json", str(path))) == 0
    assert runner.calls[0][1]["setup"] == {}
    assert json.loads(capsys.readouterr().out)["status"] == "completed"


@pytest.mark.parametrize(
    "payload",
    [
        '{"output_level_dbfs":-40,"output_level_dbfs":-20}',
        '{"sweep_duration_s":Infinity}',
        '{"unknown":1}',
        '{"sample_rate_hz":44100}',
        "null",
        "{}" + " " * 65536,
    ],
)
def test_invalid_measurement_config_rejected_before_audio(source, runner, capsys, payload):
    path = source.path.parent / "measurement.json"
    path.write_text(payload, encoding="utf-8")
    assert main(_arguments(source, "measure", "--measurement-config", str(path), saved=False)) == 2
    _input_error(capsys)
    assert runner.calls == []


@pytest.mark.parametrize("action", ["level-check", "measure"])
def test_huge_generation_rejected_before_allocation(source, runner, monkeypatch, capsys, action):
    def no_generation(*args, **kwargs):
        pytest.fail("oversized signal must not be allocated")

    monkeypatch.setattr("pyrir.excitation.generate_excitation", no_generation)
    path = source.path.parent / "measurement.json"
    path.write_text('{"sweep_duration_s":1000000}', encoding="utf-8")
    assert main(_arguments(source, action, "--measurement-config", str(path), saved=False)) == 2
    assert _input_error(capsys)["error_type"] == "MemoryError"
    assert runner.calls == []


@pytest.mark.parametrize(
    "case", ["bundle_only", "record_only", "config_conflict", "wrong_kind", "missing", "rate"]
)
def test_saved_source_contract_is_explicit(source, runner, capsys, case):
    options = {
        "bundle_only": ["--excitation-bundle", str(source.path)],
        "record_only": ["--excitation-record", source.excitation_id],
        "config_conflict": ["--measurement-config", str(source.inventory_path)],
        "wrong_kind": ["--excitation-record", source.wrong_id],
        "missing": ["--excitation-record", "not-a-record"],
        "rate": ["--sample-rate", "44100"],
    }[case]
    assert (
        main(
            _arguments(
                source, "measure", *options, saved=case not in {"bundle_only", "record_only"}
            )
        )
        == 2
    )
    _input_error(capsys)
    assert runner.calls == []


@pytest.mark.parametrize(
    "options",
    [
        ["--blocksize", "-1"],
        ["--timeout", "nan"],
        ["--memory-budget-bytes", "0"],
        ["--analysis-memory-budget-bytes", "0"],
        ["--regularization-alpha", "nan"],
        ["--clock-evidence", " "],
        ["--sample-rate", "0"],
    ],
)
def test_invalid_options_rejected_before_audio(source, runner, capsys, options):
    assert main(_arguments(source, "measure", *options)) == 2
    _input_error(capsys)
    assert runner.calls == []


@pytest.mark.parametrize(
    "option",
    [
        ["--regularization-alpha", "1e-7"],
        ["--analysis-memory-budget-bytes", "8000000"],
        ["--ir-wav-format", "full"],
        ["--repetitions", "5"],
        ["--calibration-bundle", "校正/result"],
        ["--calibration-record", "r_calibration"],
        ["--continue-block", "block"],
        ["--delay-search-start", "0"],
        ["--delay-search-stop", "1"],
    ],
)
def test_level_check_rejects_analysis_and_repetition_options(source, runner, capsys, option):
    with pytest.raises(SystemExit) as raised:
        main(_arguments(source, "level-check", *option))
    assert raised.value.code == 2
    assert "unrecognized arguments" in capsys.readouterr().err
    assert runner.calls == []


@pytest.mark.parametrize("kind", ["file", "folder", "missing_parent"])
def test_output_rejected_before_audio_without_overwrite(source, runner, capsys, kind):
    if kind == "file":
        source.output.write_text("keep", encoding="utf-8")
    elif kind == "folder":
        source.output.mkdir()
    else:
        source.output = source.output / "missing" / "session"
    assert main(_arguments(source)) == 2
    _input_error(capsys)
    assert runner.calls == []
    if kind == "file":
        assert source.output.read_text(encoding="utf-8") == "keep"


@pytest.mark.parametrize(
    ("status", "reasons", "expected"),
    [
        ("completed", (), 0),
        ("failed", ("acquire: invalid",), 3),
        ("failed", ("estimate: synthetic failure",), 3),
        ("cancelled", (), 3),
        ("failed", ("save_raw: synthetic disk full",), 1),
        ("failed", ("save_result: synthetic disk full",), 1),
        ("cancelled", ("save_result: KeyboardInterrupt",), 3),
        ("failed", ("save_delay_analysis: synthetic disk full",), 1),
        ("cancelled", ("save_delay_analysis: KeyboardInterrupt",), 3),
        ("failed", ("delay_analysis: unresolved acoustic peak",), 3),
    ],
)
def test_result_exit_codes_preserve_report(source, runner, capsys, status, reasons, expected):
    runner.status, runner.reasons = status, reasons
    assert main(_arguments(source)) == expected
    report = json.loads(capsys.readouterr().out)
    assert report["status"] == status
    assert report["reasons"] == list(reasons)
    assert len(runner.calls) == 1


@pytest.mark.parametrize("applied", [True, False])
def test_selected_delay_summary_and_notices_are_preserved_in_measure_and_info(
    source, runner, calibration_source, capsys, applied
):
    # CLIは主ピーク・基準・差分を再計算せず、負の差分や未適用の理由も保持する。
    delay = {
        "status": "applied" if applied else "unavailable",
        "estimate": {"status": "success", "lag_samples": 960.0, "delay_s": 0.02},
        "reference": {"status": "stable_provisional", "provisional": True, "delay_s": 0.033},
        "compatibility": {
            "can_apply": applied,
            "path_difference": True,
            "notices": ["synthetic restart remains unverified", "synthetic path differs"],
            "reasons": [] if applied else ["synthetic incompatible context"],
        },
        "residual_delay_samples": -624.0 if applied else None,
        "residual_delay_s": -0.013 if applied else None,
        "failure": None
        if applied
        else {
            "operation": "measurement_delay",
            "error_type": "CorrectionError",
            "message": "incompatible",
        },
    }
    selection = {
        "record_id": calibration_source.record_id,
        "continue_block_id": calibration_source.block_id,
    }
    runner.report_fields = {"calibration_selection": selection, "delay_analysis": delay}
    runner.status = "completed" if applied else "failed"
    runner.reasons = () if applied else ("delay_analysis: synthetic incompatible context",)
    assert main(_arguments(source, "measure", *_calibration_arguments(calibration_source))) == (
        0 if applied else 3
    )
    report = json.loads(capsys.readouterr().out)
    assert report["calibration_selection"] == selection
    assert report["delay_analysis"] == delay
    assert report["failure"] is None
    assert runner.calls[0][1]["ir_wav_format"] == "full"
    runner.loaded = {"schema_version": "1.2.0", **report}
    assert main(["audio", "measurement-info", str(source.output)]) == 0
    assert json.loads(capsys.readouterr().out) == runner.loaded
    assert len(runner.calls) == 1


def test_calibration_selection_does_not_enable_loopback_corrected_wav(
    source, runner, calibration_source, capsys
):
    with pytest.raises(SystemExit) as raised:
        main(
            _arguments(
                source,
                "measure",
                *_calibration_arguments(calibration_source),
                "--ir-wav-format",
                "loopback_corrected",
            )
        )
    assert raised.value.code == 2
    assert "invalid choice" in capsys.readouterr().err
    assert runner.calls == []
    assert calibration_source.calls == []


def test_clip_warning_does_not_convert_completed_result_to_failure(source, runner, capsys):
    runner.warnings = [{"code": "clipping_candidate", "message": "原録音の警告"}]
    assert main(_arguments(source)) == 0
    assert json.loads(capsys.readouterr().out)["warnings"] == runner.warnings


@pytest.mark.parametrize("action", ["level-check", "measure"])
@pytest.mark.parametrize(
    ("status", "expected"), [("completed", 0), ("failed", 3), ("cancelled", 3)]
)
def test_quality_report_is_transparent_and_does_not_replace_operational_status(
    source, runner, capsys, action, status, expected
):
    # CLIは診断の数式やschemaを再実装せず、APIのJSON値を透過的に表示する。
    # 下のsentinelは実診断の代替schemaではなく、改変検出専用の境界値。
    diagnostic = {"sentinel": "評価不可の理由を保持", "value": None, "values": [0, 0.002]}
    warning = {"code": "synthetic_quality_warning", "message": "診断の警告を保持"}
    runner.status = status
    runner.quality_diagnostics = deepcopy(diagnostic)
    runner.warnings = [warning]
    if status != "completed":
        runner.reasons = ("acquire: synthetic failure",)
        runner.failure = {
            "operation": "acquire",
            "error_type": "KeyboardInterrupt" if status == "cancelled" else "ValueError",
            "message": "synthetic failure retained",
        }
    assert main(_arguments(source, action)) == expected
    report = json.loads(capsys.readouterr().out)
    assert report["quality_diagnostics"] == diagnostic
    assert report["warnings"] == [warning]
    assert report["status"] == status
    assert report["reasons"] == list(runner.reasons)
    assert report["failure"] == runner.failure
    assert runner.quality_diagnostics == diagnostic
    assert len(runner.calls) == 1


@pytest.mark.parametrize(
    ("status", "error_type", "expected"),
    [
        ("failed", "AudioBackendError", 1),
        ("failed", "ValueError", 3),
        ("cancelled", "KeyboardInterrupt", 3),
    ],
)
def test_saved_backend_failure_and_invalid_capture_have_distinct_exit_codes(
    source, runner, capsys, status, error_type, expected
):
    runner.status = status
    runner.failure = {
        "operation": "acquire",
        "error_type": error_type,
        "message": "synthetic failure retained in session",
    }
    assert main(_arguments(source)) == expected
    assert json.loads(capsys.readouterr().out)["failure"] == runner.failure


@pytest.mark.parametrize(
    ("error", "expected", "status"),
    [
        (AudioBackendError("synthetic unavailable backend"), 1, "backend_error"),
        (
            StorageWriteError("synthetic disk full", staging_path=Path("retained-partial")),
            1,
            "save_error",
        ),
        (ValueError("synthetic invalid input"), 2, "input_error"),
        (MemoryError("synthetic budget"), 2, "input_error"),
    ],
)
def test_api_exceptions_have_structured_errors(source, runner, capsys, error, expected, status):
    runner.error = error
    assert main(_arguments(source)) == expected
    captured = capsys.readouterr()
    assert captured.out == ""
    report = json.loads(captured.err)
    assert report["status"] == status
    assert report["error_type"] == type(error).__name__
    if isinstance(error, StorageWriteError):
        assert report["staging_path"] == "retained-partial"


def test_info_read_success_has_no_capture_even_for_cancelled_session(runner, capsys):
    assert main(["audio", "measurement-info", "保存済み測定"]) == 0
    assert json.loads(capsys.readouterr().out) == runner.loaded
    assert runner.load_calls == ["保存済み測定"]
    assert runner.calls == []


@pytest.mark.parametrize("version", ["1.0.0", "1.1.0"])
def test_info_preserves_legacy_absence_and_new_quality_report(runner, capsys, version):
    saved = {"schema_version": version, "status": "completed"}
    if version == "1.1.0":
        saved["quality_diagnostics"] = {"sentinel": "診断を補完・正規化せずに表示", "value": None}
    runner.loaded = deepcopy(saved)
    assert main(["audio", "measurement-info", "保存済み測定"]) == 0
    assert json.loads(capsys.readouterr().out) == saved
    assert runner.loaded == saved
    assert runner.calls == []


def test_real_level_check_quality_survives_cli_save_and_info(source, monkeypatch, capsys):
    """CLI→実API→保存→実loader。取得だけを合成し、音声backendを開かない。"""
    import pyrir.measurement as measurement
    from pyrir import quality
    from pyrir._acquisition_models import AcquisitionResult, CallbackRecord
    from pyrir.audio_devices import _transport

    captures = []

    def no_backend(*args, **kwargs):
        pytest.fail("software CLI integration must not initialize an audio backend")

    monkeypatch.setattr("pyrir.audio_devices._load_sounddevice", no_backend)

    def capture(excitation, inventory, selection, *, config, control, enable_asio):
        assert enable_asio
        n = excitation.samples.size
        counts = excitation.measurement_config.sample_counts()
        # 前区間に明示DC、予定末尾に大きいRMS。波形を補正せず警告付きで保存する。
        samples = np.full(n, 0.002, dtype=np.float32)
        samples[-counts.post_silence_samples :] = np.float32(0.01)
        result = AcquisitionResult(
            # 実acquireと同じく、受け取った励振とは別の取得snapshotを返す。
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
            samples=samples,
            submitted_samples=n,
            callback_frames=n,
            callbacks=(CallbackRecord(0, 0, n, 0, n, 0, n, 1.0, 1.02, 1.01),),
            errors=(),
            reasons=(),
            stream_id="synthetic-measurement-cli-stream",
            start_requested_at="2026-11-17T00:00:01Z",
            finished_at="2026-11-17T00:00:02Z",
            start_attempted=True,
            stream_started=True,
            playback_completed=True,
            finished_callback_received=True,
            effective_timeout_s=12,
            reported_sample_rate_hz=selection.sample_rate_hz,
            reported_input_latency_s=0.01,
            reported_output_latency_s=0.02,
        )
        captures.append(result)
        return result

    monkeypatch.setattr(measurement, "acquire", capture)
    config_path = source.path.parent / "診断区間あり.json"
    config_path.write_text(
        json.dumps(
            {
                "sweep_duration_s": 0.01,
                "pre_silence_s": 0.5,
                "post_silence_s": 0.5,
                "fade_in_s": 0,
                "fade_out_s": 0,
            }
        ),
        encoding="utf-8",
    )
    assert (
        main(
            _arguments(
                source,
                "level-check",
                "--measurement-config",
                str(config_path),
                "--enable-asio",
                "--no-wav",
                saved=False,
            )
        )
        == 0
    )
    report = json.loads(capsys.readouterr().out)
    assert len(captures) == 1
    assert report["status"] == "completed"
    assert report["acquisition_status"] == "valid"
    raw_bundle = load_bundle(source.output / "raw")
    raw = next(record for record in raw_bundle.roots if isinstance(record, Recording))
    assert raw.samples.tobytes() == captures[0].samples.tobytes()
    expected = quality.assess_recording_quality(raw)
    assert {item["code"] for item in expected["warnings"]} == {
        "pre_mean_bias_candidate",
        "recording_tail_level_elevated",
    }
    assert report["quality_diagnostics"] == expected
    for warning in expected["warnings"]:
        assert report["warnings"].count(warning) == 1
    session = json.loads((source.output / "session.json").read_text(encoding="utf-8"))
    assert session["schema_version"] == "1.4.0"
    assert session["quality_diagnostics"] == expected
    assert main(["audio", "measurement-info", str(source.output)]) == 0
    restored = json.loads(capsys.readouterr().out)
    assert restored["quality_diagnostics"] == expected
    assert restored["warnings"] == report["warnings"]
    assert len(captures) == 1


@pytest.mark.parametrize("error", [ValueError("invalid session"), OSError("unreadable")])
def test_info_failure_does_not_capture(runner, capsys, error):
    runner.load_error = error
    assert main(["audio", "measurement-info", "missing"]) == 2
    assert _input_error(capsys)["error_type"] == type(error).__name__
    assert runner.calls == []


@pytest.mark.parametrize("action", ["level-check", "measure", "measurement-info"])
def test_help_is_lazy_and_lists_only_relevant_options(action):
    code = """
import sys
from pyrir.cli import main
assert 'sounddevice' not in sys.modules
try:
    main(['audio', sys.argv[1], '--help'])
except SystemExit as error:
    assert error.code == 0
assert 'sounddevice' not in sys.modules
assert 'pyrir.measurement' not in sys.modules
"""
    completed = subprocess.run(
        [sys.executable, "-c", code, action],
        env=dict(os.environ, PYTHONUTF8="1"),
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    assert action in completed.stdout
    help_text = "".join(completed.stdout.split())
    assert "0.5秒" in help_text
    assert "区間不足・未取得・非有限等" in help_text
    assert "SNRや応答尾部の収録完了を保証しません" in help_text
    assert "自動DC除去は行いません" in help_text
    assert ("--repetitions" in completed.stdout) == (action == "measure")
    if action == "measurement-info":
        assert "旧保存形式1.0には診断値を補いません" in help_text
    if action in {"level-check", "measure"}:
        assert "--setup-json" in completed.stdout
        assert "--no-wav" in completed.stdout
        assert ("--ir-wav-format" in completed.stdout) == (action == "measure")
        assert ("--calibration-bundle" in completed.stdout) == (action == "measure")
    if action == "measure":
        assert "同期加算平均" in help_text and "1以上の整数" in help_text
        assert "--calibration-record" in completed.stdout
        assert "--continue-block" in completed.stdout
        assert "--delay-search-start" in completed.stdout
        assert "--delay-search-stop" in completed.stdout
        assert "総主ピーク遅延" in help_text
        assert "補正は暫定" in help_text
        assert "stream再開始の原点一致は未検証" in help_text
        assert "純粋な空気中の伝搬遅延と断定しません" in help_text


def test_real_info_error_path_does_not_import_sounddevice(tmp_path):
    # 境界stubだけでなく、実loaderのエラー経路も別processで確認する。
    code = """
import sys
from pyrir.cli import main
assert main(['audio', 'measurement-info', sys.argv[1]]) == 2
assert 'sounddevice' not in sys.modules
"""
    completed = subprocess.run(
        [sys.executable, "-c", code, str(tmp_path / "未存在の測定")],
        env=dict(os.environ, PYTHONUTF8="1"),
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    assert completed.stdout == ""
    assert json.loads(completed.stderr)["status"] == "input_error"
