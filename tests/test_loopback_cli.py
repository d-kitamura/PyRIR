"""P4.4 CLIの設定・保存境界。録再APIだけを差し替え、実機は開かない。"""

import json
import os
import subprocess
import sys
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from pyrir._audio_models import AudioDeviceInfo, AudioInventory, HostApiInfo
from pyrir.audio_devices import AudioBackendError
from pyrir.cli import main
from pyrir.config import MeasurementConfig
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
    # 設定からの再生成と異なる実配列を保存し、その値の維持を確認する。
    samples = samples.copy()
    samples[100] = np.nextafter(samples[100], np.float32(1))
    excitation = StoredExcitation(samples, config)
    provenance = {
        "origin": "synthetic",
        "processed_at": "2026-01-02T03:04:05Z",
        "software": None,
        "source_bundle_id": None,
        "source_record_id": None,
    }
    path = tmp_path / "source"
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
        collected_at="2026-11-11T00:00:00Z",
        sounddevice_version="0.5.6",
        portaudio_version=1246976,
        portaudio_version_text="synthetic CLI fixture; no hardware test",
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
    inventory_path = tmp_path / "inventory.json"
    inventory_path.write_text(json.dumps(inventory.to_dict()), encoding="utf-8")
    setup = {
        "driver": "合成ドライバ",
        "driver_version": "1.2.3",
        "driver_buffer": "512 Samples",
        "input_mode": "LINE",
        "input_gain": "表示値 −8（単位未確認）",
        "output_gain": "0 dB",
        "dsp": "入力の全send OFF、DSP OFF",
        "connection_id": "synthetic-connected-once",
    }
    setup_path = tmp_path / "setup.json"
    setup_path.write_text(json.dumps(setup, ensure_ascii=False), encoding="utf-8")
    return SimpleNamespace(
        path=path,
        bundle=bundle,
        excitation_id=excitation_id,
        wrong_id=wrong_id,
        inventory_path=inventory_path,
        setup=setup,
        setup_path=setup_path,
        output=tmp_path / "session",
    )


def _arguments(source, *extra, saved=True):
    args = [
        "audio",
        "calibrate",
        "--inventory",
        str(source.inventory_path),
        "--host-api",
        "0",
        "--input-device",
        "0",
        "--output-device",
        "0",
        "--input-channel",
        "2",
        "--output-channel",
        "3",
        "--clock-evidence",
        "same synthetic interface; no hardware test",
        "--setup-json",
        str(source.setup_path),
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
    # 他のテストで必要な数値層のimportと、実機backendの初期化を混同しない。
    import pyrir.loopback as loopback

    state = SimpleNamespace(
        calls=[],
        status="completed",
        stable=True,
        assessment=None,
        assessment_record_id=None,
        error=None,
        reasons=(),
    )

    def run(*args, **kwargs):
        state.calls.append((args, kwargs))
        if state.error is not None:
            raise state.error
        report = {"status": state.status, "synthetic": True, "reasons": list(state.reasons)}
        kwargs["progress"]({"stage": "synthetic", "trial": 1})
        return SimpleNamespace(
            status=state.status,
            reasons=state.reasons,
            assessment=state.assessment,
            assessment_record_id=state.assessment_record_id,
            calibration=None if state.stable is None else SimpleNamespace(stable=state.stable),
            to_dict=lambda: report.copy(),
        )

    monkeypatch.setattr(loopback, "run_loopback", run)
    return state


def _error(capsys, code):
    captured = capsys.readouterr()
    assert captured.out == ""
    report = json.loads(captured.err)
    assert report["status"] == code
    assert report["error_type"]
    assert report["message"]
    return report


@pytest.mark.parametrize("sample_rate", [44100, 48000])
def test_default_generation_and_provisional_five_trials(source, runner, capsys, sample_rate):
    assert main(_arguments(source, "--sample-rate", str(sample_rate), saved=False)) == 0
    args, kwargs = runner.calls[0]
    destination, excitation, inventory, selection = args
    assert destination == source.output
    expected = MeasurementConfig(sample_rate_hz=sample_rate)
    assert excitation.measurement_config == expected
    np.testing.assert_array_equal(excitation.samples, generate_excitation(expected))
    assert selection.sample_rate_hz == sample_rate
    assert inventory.devices[0].name == "合成機器①"
    assert kwargs["setup"].to_dict() == source.setup
    assert kwargs["bounded"] is False
    assert kwargs["calibration_config"].repetitions == 5
    assert kwargs["wav"] is True
    assert kwargs["enable_asio"] is False
    provenance = kwargs["excitation_provenance"]
    assert provenance["origin"] == "computed"
    assert provenance["source_bundle_id"] is None
    assert provenance["source_record_id"] is None
    assert datetime.fromisoformat(provenance["processed_at"]).tzinfo == UTC
    captured = capsys.readouterr()
    assert json.loads(captured.out)["source_warnings"] == []
    assert json.loads(captured.err) == {"progress": {"stage": "synthetic", "trial": 1}}


def test_calibrate_cli_accepts_independently_unreported_gain_notes(source, runner, capsys):
    setup = source.setup.copy()
    del setup["input_gain"]
    setup["output_gain"] = None
    source.setup_path.write_text(json.dumps(setup), encoding="utf-8")
    assert main(_arguments(source)) == 0
    forwarded = runner.calls[0][1]["setup"]
    assert forwarded.input_gain is None and forwarded.output_gain is None
    assert set(forwarded.to_dict()) == set(source.setup) - {"input_gain", "output_gain"}
    assert json.loads(capsys.readouterr().out)["source_warnings"] == []


def test_saved_actual_excitation_and_original_provenance_are_forwarded(
    source, runner, monkeypatch, capsys
):
    def no_regeneration(*args, **kwargs):
        pytest.fail("saved actual excitation must not be regenerated")

    monkeypatch.setattr("pyrir.excitation.generate_excitation", no_regeneration)
    assert main(_arguments(source)) == 0
    args, kwargs = runner.calls[0]
    expected = source.bundle.records[source.excitation_id]
    assert args[1].samples.dtype == expected.samples.dtype
    assert args[1].samples.tobytes() == expected.samples.tobytes()
    assert kwargs["excitation_provenance"] == {
        "origin": "synthetic",
        "processed_at": "2026-01-02T03:04:05Z",
        "software": None,
        "source_bundle_id": source.bundle.bundle_id,
        "source_record_id": source.excitation_id,
    }
    assert json.loads(capsys.readouterr().out)["source_warnings"] == []


def test_missing_exchange_wav_keeps_master_excitation_and_reports_warning(source, runner, capsys):
    excitation = source.bundle.records[source.excitation_id]
    saved = save_bundle(source.path.parent / "with-wav", (excitation,))
    (saved.path / saved.artifacts[0]["path"]).unlink()
    loaded = load_bundle(saved.path)
    source.path = saved.path
    source.excitation_id = loaded.manifest["roots"][0]
    assert main(_arguments(source)) == 0
    args, _ = runner.calls[0]
    assert args[1].samples.tobytes() == excitation.samples.tobytes()
    report = json.loads(capsys.readouterr().out)
    assert report["source_warnings"] == [asdict(warning) for warning in loaded.warnings]
    assert report["source_warnings"]


def test_bom_settings_and_explicit_options_reach_api(source, runner, capsys):
    source.setup_path.write_text(json.dumps(source.setup), encoding="utf-8-sig")
    config_path = source.path.parent / "measurement.json"
    config_path.write_text(
        json.dumps(
            {
                "sweep_duration_s": 0.02,
                "pre_silence_s": 0.001,
                "post_silence_s": 0.002,
                "fade_in_s": 0,
                "fade_out_s": 0,
            }
        ),
        encoding="utf-8-sig",
    )
    assert (
        main(
            _arguments(
                source,
                "--measurement-config",
                str(config_path),
                "--sample-rate",
                "44100",
                "--repetitions",
                "2",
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
                "4000000",
                "--analysis-memory-budget-bytes",
                "8000000",
                "--regularization-alpha",
                "1e-7",
                "--search-start-s",
                "0.01",
                "--search-stop-s",
                "0.8",
                "--input-stream-channels",
                "4",
                "--output-stream-channels",
                "4",
                "--no-wav",
                saved=False,
            )
        )
        == 0
    )
    args, kwargs = runner.calls[0]
    assert args[1].measurement_config.sweep_duration_s == 0.02
    assert args[1].measurement_config.sample_rate_hz == 44100
    assert args[3].input_stream_channels == args[3].output_stream_channels == 4
    config = kwargs["acquisition_config"]
    assert (config.blocksize, config.latency, config.timeout_s) == (512, 0.03, 20)
    assert (config.max_callback_records, config.memory_budget_bytes) == (50, 4000000)
    assert kwargs["inverse_config"].regularization_alpha == 1e-7
    assert kwargs["inverse_config"].memory_budget_bytes == 8000000
    assert kwargs["delay_config"].search_start_s == 0.01
    assert kwargs["delay_config"].search_stop_s == 0.8
    assert kwargs["calibration_config"].repetitions == 2
    assert kwargs["enable_asio"] is True
    assert kwargs["wav"] is False
    assert json.loads(capsys.readouterr().out)["status"] == "completed"


@pytest.mark.parametrize(
    "payload",
    [
        '{"driver":"one","driver":"two"}',
        '{"driver":NaN}',
        '{"driver":Infinity}',
        "[]",
        "null",
        "{}" + " " * 65536,
        "{",
    ],
)
@pytest.mark.parametrize("kind", ["setup", "measurement"])
def test_settings_json_rejected_before_acquisition(source, runner, capsys, payload, kind):
    path = source.path.parent / "invalid.json"
    path.write_text(payload, encoding="utf-8")
    option = "--setup-json" if kind == "setup" else "--measurement-config"
    assert main(_arguments(source, option, str(path), saved=False)) == 2
    _error(capsys, "input_error")
    assert runner.calls == []
    assert not source.output.exists()


@pytest.mark.parametrize("mutation", ["unknown", "missing", "empty", "null", "number"])
def test_required_setup_fields_must_be_explicit_strings(source, runner, capsys, mutation):
    setup = source.setup.copy()
    if mutation == "unknown":
        setup["extra"] = "not silently ignored"
    elif mutation == "missing":
        del setup["driver_version"]
    else:
        setup["driver_version"] = {"empty": " \t", "null": None, "number": 1}[mutation]
    source.setup_path.write_text(json.dumps(setup), encoding="utf-8")
    assert main(_arguments(source)) == 2
    _error(capsys, "input_error")
    assert runner.calls == []


@pytest.mark.parametrize("settings", [{"unknown_field": True}, {"sample_rate_hz": 44100}])
def test_measurement_unknown_fields_and_sample_rate_conflict(source, runner, capsys, settings):
    path = source.path.parent / "measurement.json"
    path.write_text(json.dumps(settings), encoding="utf-8")
    assert main(_arguments(source, "--measurement-config", str(path), saved=False)) == 2
    _error(capsys, "input_error")
    assert runner.calls == []


@pytest.mark.parametrize(
    ("settings", "extra"),
    [
        ({"sweep_duration_s": 1e6}, []),
        ({}, ["--memory-budget-bytes", "1000"]),
    ],
)
def test_generation_budget_rejected_before_excitation_allocation(
    source, runner, monkeypatch, capsys, settings, extra
):
    def no_generation(*args, **kwargs):
        pytest.fail("oversized excitation must be rejected before allocation")

    monkeypatch.setattr("pyrir.excitation.generate_excitation", no_generation)
    path = source.path.parent / "measurement.json"
    path.write_text(json.dumps(settings), encoding="utf-8")
    assert main(_arguments(source, "--measurement-config", str(path), *extra, saved=False)) == 2
    report = _error(capsys, "input_error")
    assert report["error_type"] == "MemoryError"
    assert runner.calls == []
    assert not source.output.exists()


@pytest.mark.parametrize(
    "case", ["bundle_only", "record_only", "config_conflict", "wrong_kind", "missing", "rate"]
)
def test_saved_source_contract_rejected_without_acquisition(source, runner, capsys, case):
    options = {
        "bundle_only": ["--excitation-bundle", str(source.path)],
        "record_only": ["--excitation-record", source.excitation_id],
        "config_conflict": ["--measurement-config", str(source.setup_path)],
        "wrong_kind": ["--excitation-record", source.wrong_id],
        "missing": ["--excitation-record", "not-a-record"],
        "rate": ["--sample-rate", "44100"],
    }[case]
    assert main(_arguments(source, *options, saved=case not in {"bundle_only", "record_only"})) == 2
    _error(capsys, "input_error")
    assert runner.calls == []
    assert not source.output.exists()


@pytest.mark.parametrize(
    "options",
    [
        ["--repetitions", "0"],
        ["--blocksize", "-1"],
        ["--timeout", "nan"],
        ["--memory-budget-bytes", "0"],
        ["--analysis-memory-budget-bytes", "0"],
        ["--regularization-alpha", "nan"],
        ["--search-start-s", "2", "--search-stop-s", "1"],
        ["--sample-rate", "0"],
        ["--clock-evidence", " "],
    ],
)
def test_invalid_options_do_not_start_recording(source, runner, capsys, options):
    assert main(_arguments(source, *options)) == 2
    _error(capsys, "input_error")
    assert runner.calls == []


@pytest.mark.parametrize("kind", ["existing_file", "existing_directory", "missing_parent"])
def test_unusable_destination_rejected_before_acquisition(source, runner, capsys, kind):
    if kind == "existing_file":
        source.output.write_text("keep me", encoding="utf-8")
    elif kind == "existing_directory":
        source.output.mkdir()
        (source.output / "sentinel").write_text("keep me", encoding="utf-8")
    else:
        source.output = source.output / "missing" / "session"
    assert main(_arguments(source)) == 2
    _error(capsys, "input_error")
    assert runner.calls == []
    if kind == "existing_file":
        assert source.output.read_text(encoding="utf-8") == "keep me"
    elif kind == "existing_directory":
        assert (source.output / "sentinel").read_text(encoding="utf-8") == "keep me"


def test_symlink_output_parent_rejected_without_recording(source, runner, capsys):
    parent = source.path.parent / "linked-parent"
    try:
        parent.symlink_to(source.path.parent, target_is_directory=True)
    except OSError as error:
        pytest.skip(f"symlink creation unavailable: {error}")
    source.output = parent / "session"
    assert main(_arguments(source)) == 2
    _error(capsys, "input_error")
    assert runner.calls == []
    assert not source.output.exists()


@pytest.mark.parametrize(
    ("status", "stable", "expected"),
    [
        ("completed", True, 0),
        ("completed", False, 3),
        ("completed", None, 3),
        ("cancelled", None, 3),
        ("failed", None, 3),
    ],
)
def test_saved_outcome_exit_codes(source, runner, capsys, status, stable, expected):
    runner.status, runner.stable = status, stable
    assert main(_arguments(source)) == expected
    assert json.loads(capsys.readouterr().out)["status"] == status
    assert len(runner.calls) == 1


@pytest.mark.parametrize(
    ("status", "reason", "expected"),
    [
        ("failed", "save_raw: synthetic disk full", 1),
        ("failed", "save_result: synthetic permission denied", 1),
        ("failed", "save_initial: synthetic disk full", 1),
        ("failed", "save_index: synthetic device unavailable", 1),
        ("cancelled", "save_result: KeyboardInterrupt", 3),
    ],
)
def test_incomplete_save_is_execution_error_but_cancel_remains_cancelled(
    source, runner, capsys, status, reason, expected
):
    runner.status = status
    runner.stable = None
    runner.reasons = (reason,)
    assert main(_arguments(source)) == expected
    report = json.loads(capsys.readouterr().out)
    assert report["status"] == status
    assert report["reasons"] == [reason]
    assert len(runner.calls) == 1


@pytest.mark.parametrize(
    ("error", "expected", "status"),
    [
        (AudioBackendError("synthetic backend unavailable"), 1, "backend_error"),
        (
            StorageWriteError("synthetic disk full", staging_path=Path("retained-partial")),
            1,
            "save_error",
        ),
        (ValueError("synthetic invalid request"), 2, "input_error"),
        (MemoryError("synthetic resource limit"), 2, "input_error"),
    ],
)
def test_api_error_exit_codes_and_retained_path(source, runner, capsys, error, expected, status):
    runner.error = error
    assert main(_arguments(source)) == expected
    report = _error(capsys, status)
    if isinstance(error, StorageWriteError):
        assert report["staging_path"] == "retained-partial"
    assert len(runner.calls) == 1


def test_calibration_info_returns_saved_report_without_acquisition(
    source, runner, monkeypatch, capsys
):
    report = {"status": "cancelled", "note": "保存済みの中断をそのまま表示"}
    calls = []

    def load(path):
        calls.append(path)
        return report

    monkeypatch.setattr("pyrir.loopback.load_loopback_session", load)
    assert main(["audio", "calibration-info", str(source.output)]) == 0
    assert json.loads(capsys.readouterr().out) == report
    assert calls == [str(source.output)]
    assert runner.calls == []


@pytest.mark.parametrize("error", [ValueError("invalid session"), OSError("unreadable session")])
def test_calibration_info_rejects_unreadable_session(runner, monkeypatch, capsys, error):
    def load(path):
        raise error

    monkeypatch.setattr("pyrir.loopback.load_loopback_session", load)
    assert main(["audio", "calibration-info", "missing-session"]) == 2
    _error(capsys, "input_error")
    assert runner.calls == []


@pytest.mark.parametrize("action", ["calibrate", "calibration-info"])
def test_help_does_not_import_sounddevice(action):
    code = """
import sys
from pyrir.cli import main
assert 'sounddevice' not in sys.modules
try:
    main(['audio', sys.argv[1], '--help'])
except SystemExit as error:
    assert error.code == 0
assert 'sounddevice' not in sys.modules
assert 'pyrir.loopback' not in sys.modules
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
    if action == "calibrate":
        assert "--setup-json" in completed.stdout
        assert "--no-wav" in completed.stdout


def test_calibration_info_error_path_does_not_import_sounddevice(tmp_path):
    code = """
import sys
from pyrir.cli import main
assert main(['audio', 'calibration-info', sys.argv[1]]) == 2
assert 'sounddevice' not in sys.modules
"""
    completed = subprocess.run(
        [sys.executable, "-c", code, str(tmp_path / "missing-session")],
        env=dict(os.environ, PYTHONUTF8="1"),
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    assert completed.stdout == ""
    assert json.loads(completed.stderr)["status"] == "input_error"


@pytest.mark.parametrize(
    ("stable", "assessment_status", "saved", "expected"),
    [
        (False, "representative_candidate", True, 0),
        (True, "stable_provisional", True, 0),
        (False, "rejected", True, 3),
        (False, "additional_trials_required", True, 3),
        (False, "representative_candidate", False, 3),
    ],
)
def test_bounded_exit_depends_on_saved_assessment(
    source, runner, capsys, stable, assessment_status, saved, expected
):
    runner.stable = stable
    runner.assessment = SimpleNamespace(status=assessment_status)
    runner.assessment_record_id = "r_000002" if saved else None
    assert main(_arguments(source, "--bounded")) == expected
    assert runner.calls[0][1]["bounded"] is True
    assert runner.calls[0][1]["calibration_config"].repetitions == 5
    assert json.loads(capsys.readouterr().out)["status"] == "completed"


@pytest.mark.parametrize("count", ["0", "4", "6", "10"])
def test_bounded_rejects_custom_count_before_excitation_or_device(source, runner, capsys, count):
    assert main(_arguments(source, "--bounded", "--repetitions", count)) == 2
    assert "--bounded requires --repetitions 5" in _error(capsys, "input_error")["message"]
    assert not runner.calls
    assert not source.output.exists()
