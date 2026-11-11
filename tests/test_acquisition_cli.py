"""録再CLIの入力・保存境界。実機を操作せず、取得結果を実際の正本へ保存する。"""

import json
import os
import subprocess
import sys
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from pyrir._acquisition_models import AcquisitionConfig, AcquisitionResult, CallbackRecord
from pyrir._audio_models import AudioDeviceInfo, AudioInventory, HostApiInfo
from pyrir.audio_devices import AudioBackendError, _transport
from pyrir.cli import main
from pyrir.config import MeasurementConfig
from pyrir.excitation import generate_excitation
from pyrir.storage import Recording, StorageWriteError, StoredExcitation, load_bundle, save_bundle


@pytest.fixture
def source(tmp_path):
    config = MeasurementConfig(
        sweep_duration_s=0.01,
        pre_silence_s=0.001,
        post_silence_s=0.002,
        fade_in_s=0,
        fade_out_s=0,
    )
    excitation = StoredExcitation(generate_excitation(config), config)
    wrong_kind = Recording(np.zeros(4, dtype=np.float32), config.sample_rate_hz)
    source_path = tmp_path / "source"
    save_bundle(source_path, (excitation, wrong_kind), wav=False)
    bundle = load_bundle(source_path)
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
    return SimpleNamespace(
        path=source_path,
        excitation_id=excitation_id,
        wrong_id=wrong_id,
        inventory_path=inventory_path,
        output=tmp_path / "acquired",
    )


def _arguments(source, *extra):
    return [
        "audio",
        "acquire",
        "--excitation-bundle",
        str(source.path),
        "--excitation-record",
        source.excitation_id,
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
        "same synthetic interface; not a real device",
        "--output",
        str(source.output),
        *extra,
    ]


def _result(excitation, inventory, selection, config, outcome):
    full = len(excitation.samples)
    captured = full if outcome == "completed" else full // 2
    samples = np.linspace(0, 0.02, captured, dtype=np.float32)
    trace = CallbackRecord(0, 0, captured, 0, captured, 0, captured, 1.0, 1.02, 1.01)
    return AcquisitionResult(
        excitation=excitation,
        inventory=inventory,
        selection=selection,
        config=config,
        transport=replace(
            _transport(inventory, selection),
            blocksize=config.blocksize,
            requested_latency=config.latency,
        ),
        outcome=outcome,
        samples=samples,
        submitted_samples=captured,
        callback_frames=captured,
        callbacks=(trace,),
        errors=(),
        reasons=() if outcome == "completed" else ("synthetic interrupted capture",),
        stream_id="c39dc897-8921-4e41-9ed3-b4545a86de15",
        start_requested_at="2026-11-11T00:00:01Z",
        finished_at="2026-11-11T00:00:02Z",
        start_attempted=True,
        stream_started=True,
        playback_completed=outcome == "completed",
        finished_callback_received=outcome == "completed",
        effective_timeout_s=10.013,
        reported_sample_rate_hz=selection.sample_rate_hz,
        reported_input_latency_s=0.01,
        reported_output_latency_s=0.02,
    )


def _install_acquire(monkeypatch, calls, outcome="completed", error=None):
    from pyrir import acquisition

    def acquire(excitation, inventory, selection, **kwargs):
        calls.append((excitation, inventory, selection, kwargs))
        if error is not None:
            raise error
        return _result(excitation, inventory, selection, kwargs["config"], outcome)

    monkeypatch.setattr(acquisition, "acquire", acquire)


def test_acquire_help_is_lazy_and_warns_that_it_plays_audio():
    code = """
import sys
from pyrir.cli import main
assert 'sounddevice' not in sys.modules
try:
    main(['audio', 'acquire', '--help'])
except SystemExit as error:
    assert error.code == 0
assert 'sounddevice' not in sys.modules
"""
    environment = os.environ.copy()
    environment["PYTHONUTF8"] = "1"
    completed = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        encoding="utf-8",
        env=environment,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    assert "再生して録音" in completed.stdout
    assert "--excitation-record" in completed.stdout
    assert "--memory-budget-bytes" in completed.stdout
    assert "--probe-duplex" not in completed.stdout


@pytest.mark.parametrize("no_wav", [False, True])
def test_valid_result_saves_real_bundle_and_forwards_settings(source, monkeypatch, capsys, no_wav):
    calls = []
    _install_acquire(monkeypatch, calls)
    before = (source.path / "manifest.json").read_bytes()
    extra = ["--no-wav"] if no_wav else []
    code = main(
        _arguments(
            source,
            "--enable-asio",
            "--blocksize",
            "128",
            "--latency",
            "0.08",
            "--timeout",
            "5",
            "--max-callback-records",
            "500",
            "--memory-budget-bytes",
            "1048576",
            *extra,
        )
    )
    assert code == 0
    report = json.loads(capsys.readouterr().out)
    assert report["status"] == "valid" and report["outcome"] == "completed"
    assert "callbacks" not in report and "inventory" not in report
    assert len(calls) == 1
    excitation, _, selection, kwargs = calls[0]
    assert selection.input_channel == 2 and selection.output_channel == 3
    assert kwargs == {
        "config": AcquisitionConfig(
            blocksize=128,
            latency=0.08,
            timeout_s=5,
            max_callback_records=500,
            memory_budget_bytes=1048576,
        ),
        "enable_asio": True,
    }
    loaded = load_bundle(source.output)
    recording = loaded.roots[0]
    assert isinstance(recording, Recording)
    assert recording.acquisition["status"] == "valid"
    assert recording.acquisition["completion"] == "complete"
    assert len(recording.samples) == report["captured_samples"] == len(excitation.samples)
    assert recording.excitation.samples.tobytes() == excitation.samples.tobytes()
    source_manifest = json.loads(before)
    source_record = next(
        record for record in source_manifest["records"] if record["id"] == source.excitation_id
    )
    expected_provenance = dict(source_record["provenance"])
    expected_provenance.update(
        source_bundle_id=source_manifest["bundle_id"], source_record_id=source.excitation_id
    )
    stored_excitation_record = next(
        record for record in loaded.manifest["records"] if record["kind"] == "excitation"
    )
    assert stored_excitation_record["provenance"] == expected_provenance
    trace = json.loads(recording.acquisition["flags"]["pyrir_acquisition_v1"])
    assert trace["selection"]["input_channel"] == 2
    assert trace["callbacks"][0]["frames"] == len(excitation.samples)
    assert all(item["status"] == ("disabled" if no_wav else "written") for item in loaded.artifacts)
    assert (source.path / "manifest.json").read_bytes() == before


@pytest.mark.parametrize("outcome", ["stopped", "cancelled", "timed_out", "failed"])
def test_invalid_result_is_saved_with_partial_raw_samples(source, monkeypatch, capsys, outcome):
    calls = []
    _install_acquire(monkeypatch, calls, outcome=outcome)
    assert main(_arguments(source, "--no-wav")) == 3
    report = json.loads(capsys.readouterr().out)
    assert report["status"] == "invalid" and report["outcome"] == outcome
    recording = load_bundle(source.output).roots[0]
    assert recording.acquisition["completion"] == "partial"
    assert recording.acquisition["status"] == "invalid"
    assert recording.acquisition["reasons"] == ["synthetic interrupted capture"]
    assert len(recording.samples) == len(recording.excitation.samples) // 2


def test_clipping_warning_is_visible_and_persisted_without_invalidating_capture(
    source, monkeypatch, capsys
):
    from pyrir import acquisition

    def clipped_capture(excitation, inventory, selection, **kwargs):
        result = _result(excitation, inventory, selection, kwargs["config"], "completed")
        samples = result.samples.copy()
        samples[1] = np.float32(1.0)
        return replace(result, samples=samples)

    monkeypatch.setattr(acquisition, "acquire", clipped_capture)
    assert main(_arguments(source, "--no-wav")) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["status"] == "valid"
    assert report["quality"][0]["code"] == "input_clipping_candidate"
    assert report["quality"][0]["severity"] == "warning"
    recording = load_bundle(source.output).roots[0]
    assert list(recording.quality) == report["quality"]


@pytest.mark.parametrize(
    "extra",
    [
        ["--excitation-record", "missing-record"],
        ["--sample-rate", "44100"],
        ["--clock-evidence", " "],
        ["--blocksize", "-1"],
        ["--timeout", "0"],
        ["--timeout", "nan"],
        ["--max-callback-records", "0"],
        ["--memory-budget-bytes", "0"],
    ],
)
def test_invalid_input_does_not_start_acquisition(source, monkeypatch, capsys, extra):
    calls = []
    _install_acquire(monkeypatch, calls)
    assert main(_arguments(source, *extra)) == 2
    assert json.loads(capsys.readouterr().err)["status"] == "input_error"
    assert calls == [] and not source.output.exists()


def test_record_id_must_be_an_excitation(source, monkeypatch, capsys):
    calls = []
    _install_acquire(monkeypatch, calls)
    assert main(_arguments(source, "--excitation-record", source.wrong_id)) == 2
    assert "stored excitation" in json.loads(capsys.readouterr().err)["message"]
    assert calls == []


@pytest.mark.parametrize("kind", ["existing", "missing_parent", "symlink_parent"])
def test_unusable_destination_is_rejected_before_audio(source, monkeypatch, capsys, tmp_path, kind):
    calls = []
    _install_acquire(monkeypatch, calls)
    if kind == "existing":
        source.output.mkdir()
        sentinel = source.output / "keep.txt"
        sentinel.write_text("preserve", encoding="utf-8")
    elif kind == "missing_parent":
        source.output = tmp_path / "missing" / "result"
    else:
        parent = tmp_path / "linked"
        try:
            parent.symlink_to(source.path, target_is_directory=True)
        except OSError:
            pytest.skip("platform does not permit directory symlinks for this user")
        source.output = parent / "result"
    assert main(_arguments(source)) == 2
    assert json.loads(capsys.readouterr().err)["status"] == "input_error"
    assert calls == []
    if kind == "existing":
        assert sentinel.read_text() == "preserve"


@pytest.mark.parametrize(
    "error,code,status",
    [
        (AudioBackendError("synthetic missing backend"), 1, "backend_error"),
        (ValueError("synthetic changed inventory"), 2, "input_error"),
        (MemoryError("synthetic budget limit"), 2, "input_error"),
    ],
)
def test_preflight_api_error_keeps_its_category(source, monkeypatch, capsys, error, code, status):
    calls = []
    _install_acquire(monkeypatch, calls, error=error)
    assert main(_arguments(source)) == code
    assert json.loads(capsys.readouterr().err)["status"] == status
    assert not source.output.exists()


def test_save_failure_is_not_a_successful_acquisition_cli_exit(
    source, monkeypatch, capsys, tmp_path
):
    from pyrir import acquisition_storage

    calls = []
    _install_acquire(monkeypatch, calls, outcome="cancelled")
    staging = tmp_path / "pending-result"

    def fail_save(*args, **kwargs):
        raise StorageWriteError("synthetic disk failure", staging_path=staging)

    monkeypatch.setattr(acquisition_storage, "save_acquisition", fail_save)
    assert main(_arguments(source)) == 1
    report = json.loads(capsys.readouterr().err)
    assert report["status"] == "save_error"
    assert report["outcome"] == "cancelled" and report["acquisition_status"] == "invalid"
    assert Path(report["staging_path"]) == staging


@pytest.mark.parametrize("value", ["nan", "inf", "0", "-1", "fast"])
def test_invalid_latency_is_rejected_by_parser(value, capsys):
    with pytest.raises(SystemExit) as error:
        main(["audio", "acquire", "--latency", value])
    assert error.value.code == 2
    assert "latency" in capsys.readouterr().err


def test_acquire_requires_explicit_clock_declaration(source, capsys):
    arguments = _arguments(source)
    index = arguments.index("--clock-evidence")
    del arguments[index : index + 2]
    with pytest.raises(SystemExit) as error:
        main(arguments)
    assert error.value.code == 2
    assert "--clock-evidence" in capsys.readouterr().err
