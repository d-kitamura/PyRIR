"""P4.1 CLIの境界。音声機器を操作せず、引数・記録・失敗の区別を検査する。

core側の機器・チャンネル判定は別試験へ分け、ここでは保存した列挙結果と
明示した選択がAPIへ渡ること、診断JSONを上書きしないことを確認する。
"""

import json
import os
import subprocess
import sys
from dataclasses import replace
from types import SimpleNamespace

import pytest

from pyrir import audio_devices as audio
from pyrir._audio_models import AudioDeviceInfo, AudioInventory, HostApiInfo
from pyrir.cli import main


@pytest.fixture
def inventory():
    return AudioInventory(
        collected_at="2026-11-11T00:00:00Z",
        sounddevice_version="0.5.6",
        portaudio_version=1246976,
        portaudio_version_text="synthetic PortAudio fixture; not a device test",
        platform="synthetic test platform",
        asio_requested=False,
        asio_available=False,
        hostapis=(
            HostApiInfo(
                index=0,
                name="Windows WASAPI",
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
                host_api_name="Windows WASAPI",
                max_input_channels=8,
                max_output_channels=8,
                default_sample_rate_hz=48000,
                default_low_input_latency_s=0.01,
                default_high_input_latency_s=0.1,
                default_low_output_latency_s=0.01,
                default_high_output_latency_s=0.1,
            ),
        ),
    )


@pytest.fixture
def inventory_file(inventory, tmp_path):
    path = tmp_path / "inventory.json"
    path.write_text(json.dumps(inventory.to_dict(), ensure_ascii=False), encoding="utf-8")
    return path


def _arguments(inventory_file, *extra):
    return [
        "audio",
        "check",
        "--inventory",
        str(inventory_file),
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
        "--wasapi-mode",
        "shared",
        *extra,
    ]


def _check_report(status="passed"):
    # 判定そのものを複製しない。CLIがcoreの成否と未検証状態を保つことを検査する。
    return {
        "status": status,
        "clock_status": "unknown",
        "physical_clock_verified": False,
        "streaming_verified": False,
        "duplex_probe": {"status": "not_requested"},
        "fixture_note": "synthetic CLI result; no device was opened",
    }


def _install_check(monkeypatch, report, calls):
    def check(inventory, selection, **kwargs):
        calls.append((inventory, selection, kwargs))
        return SimpleNamespace(status=report["status"], to_dict=lambda: report)

    monkeypatch.setattr(audio, "check_audio_configuration", check)


def test_audio_help_and_import_do_not_load_sounddevice():
    code = """
import sys
from pyrir.cli import main
assert 'sounddevice' not in sys.modules
for arguments in (["--help"], ["audio", "--help"],
                  ["audio", "devices", "--help"], ["audio", "check", "--help"]):
    try:
        main(arguments)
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
    assert "--inventory" in completed.stdout
    assert "--enable-asio" in completed.stdout
    assert "--probe-duplex" in completed.stdout


@pytest.mark.parametrize("enable_asio", [False, True])
def test_devices_json_preserves_unknowns_and_explicit_asio(
    inventory, monkeypatch, capsys, tmp_path, enable_asio
):
    calls = []

    def discover(**kwargs):
        calls.append(kwargs)
        return inventory

    monkeypatch.setattr(audio, "discover_audio_devices", discover)
    path = tmp_path / "機器一覧.json"
    arguments = ["audio", "devices", "--output", str(path)]
    if enable_asio:
        arguments.append("--enable-asio")
    assert main(arguments) == 0
    captured = capsys.readouterr()
    assert captured.out.isascii()
    report = json.loads(captured.out)
    assert report == inventory.to_dict()
    assert report["devices"][0]["driver_version"] is None
    assert report["devices"][0]["physical_clock"] is None
    assert calls == [{"enable_asio": enable_asio}]
    raw = path.read_bytes()
    assert not raw.startswith(b"\xef\xbb\xbf")
    assert "合成機器①" in raw.decode("utf-8")
    assert json.loads(raw.decode("utf-8")) == report


def test_check_keeps_no_probe_and_unknown_clock_explicit(
    inventory_file, inventory, monkeypatch, capsys, tmp_path
):
    calls = []
    report = _check_report()
    _install_check(monkeypatch, report, calls)
    output = tmp_path / "check.json"
    before = inventory_file.read_bytes()
    assert main(_arguments(inventory_file, "--output", str(output))) == 0
    assert json.loads(capsys.readouterr().out) == report
    assert json.loads(output.read_text(encoding="utf-8")) == report
    received, selection, options = calls[0]
    assert received.to_dict() == inventory.to_dict()
    assert selection.sample_rate_hz == 48000
    assert selection.clock_evidence is None
    assert selection.input_stream_channels is None
    assert selection.output_stream_channels is None
    assert options == {"probe_duplex": False, "enable_asio": False}
    assert inventory_file.read_bytes() == before


def test_check_forwards_explicit_transport_mode_rate_and_clock_declaration(
    inventory_file, monkeypatch, capsys
):
    calls = []
    _install_check(monkeypatch, _check_report(), calls)
    arguments = _arguments(
        inventory_file,
        "--sample-rate",
        "44100",
        "--input-channel",
        "3",
        "--output-channel",
        "2",
        "--input-stream-channels",
        "4",
        "--output-stream-channels",
        "6",
        "--wasapi-mode",
        "exclusive",
        "--clock-evidence",
        "合成の同一機器という利用者申告",
        "--probe-duplex",
        "--enable-asio",
    )
    assert main(arguments) == 0
    capsys.readouterr()
    _, selection, options = calls[0]
    assert selection.to_dict() == {
        "host_api": 0,
        "input_device": 0,
        "output_device": 0,
        "input_channel": 3,
        "output_channel": 2,
        "sample_rate_hz": 44100.0,
        "wasapi_mode": "exclusive",
        "input_stream_channels": 4,
        "output_stream_channels": 6,
        "clock_evidence": "合成の同一機器という利用者申告",
    }
    assert options == {"probe_duplex": True, "enable_asio": True}


def test_failed_check_is_saved_and_returns_nonzero(inventory_file, monkeypatch, capsys, tmp_path):
    report = _check_report("failed")
    report["individual_input"] = {"status": "failed", "message": "unsupported synthetic rate"}
    calls = []
    _install_check(monkeypatch, report, calls)
    output = tmp_path / "failed-check.json"
    assert main(_arguments(inventory_file, "--output", str(output))) == 3
    assert json.loads(capsys.readouterr().out) == report
    assert json.loads(output.read_text(encoding="utf-8")) == report


@pytest.mark.parametrize("command", ["devices", "check"])
def test_output_never_replaces_existing_file(
    command, inventory_file, inventory, tmp_path, monkeypatch, capsys
):
    output = tmp_path / "keep.json"
    output.write_bytes(b"existing unrelated result")
    monkeypatch.setattr(audio, "discover_audio_devices", lambda **kwargs: inventory)
    _install_check(monkeypatch, _check_report(), [])
    arguments = (
        ["audio", "devices", "--output", str(output)]
        if command == "devices"
        else _arguments(inventory_file, "--output", str(output))
    )
    assert main(arguments) == 1
    assert output.read_bytes() == b"existing unrelated result"
    assert json.loads(capsys.readouterr().err)


def test_inventory_cannot_be_overwritten_by_check(inventory_file, monkeypatch, capsys):
    before = inventory_file.read_bytes()
    _install_check(monkeypatch, _check_report(), [])
    assert main(_arguments(inventory_file, "--output", str(inventory_file))) == 1
    assert inventory_file.read_bytes() == before
    assert json.loads(capsys.readouterr().err)


@pytest.mark.parametrize(
    "contents",
    [
        b"not JSON",
        b'{"schema_version":"1.0.0","schema_version":"2.0.0"}',
        b'{"number":NaN}',
        b'{"number":Infinity}',
        b"\xff\xfe\x00",
        b"[]",
        b" " * (4 * 2**20 + 1),
    ],
    ids=["syntax", "duplicate-key", "nan", "infinity", "invalid-utf8", "array", "size-limit"],
)
def test_invalid_inventory_rejected_before_backend(contents, tmp_path, monkeypatch, capsys):
    source = tmp_path / "invalid.json"
    source.write_bytes(contents)

    def must_not_check(*args, **kwargs):
        pytest.fail("invalid inventory must not reach the device backend")

    monkeypatch.setattr(audio, "check_audio_configuration", must_not_check)
    assert main(_arguments(source)) == 2
    assert json.loads(capsys.readouterr().err)


@pytest.mark.parametrize(
    "field,value", [("schema_version", "99.0.0"), ("catalog_fingerprint", "0" * 64)]
)
def test_inventory_schema_and_fingerprint_are_checked(
    field, value, inventory, tmp_path, monkeypatch, capsys
):
    payload = inventory.to_dict()
    payload[field] = value
    source = tmp_path / "changed.json"
    source.write_text(json.dumps(payload), encoding="utf-8")

    def must_not_check(*args, **kwargs):
        pytest.fail("invalid inventory must not reach the device backend")

    monkeypatch.setattr(audio, "check_audio_configuration", must_not_check)
    assert main(_arguments(source)) == 2
    assert json.loads(capsys.readouterr().err)


@pytest.mark.parametrize(
    "option,value",
    [("--input-channel", "0"), ("--host-api", "-1"), ("--sample-rate", "nan")],
)
def test_invalid_selection_is_input_error(inventory_file, monkeypatch, capsys, option, value):
    def must_not_check(*args, **kwargs):
        pytest.fail("invalid selection must not reach the device backend")

    monkeypatch.setattr(audio, "check_audio_configuration", must_not_check)
    assert main(_arguments(inventory_file, option, value)) == 2
    assert json.loads(capsys.readouterr().err)


def test_missing_inventory_is_input_error(tmp_path, monkeypatch, capsys):
    def must_not_check(*args, **kwargs):
        pytest.fail("missing inventory must not reach the device backend")

    monkeypatch.setattr(audio, "check_audio_configuration", must_not_check)
    assert main(_arguments(tmp_path / "missing.json")) == 2
    assert json.loads(capsys.readouterr().err)


def test_check_requires_explicit_inventory_and_channels(capsys):
    with pytest.raises(SystemExit) as error:
        main(["audio", "check"])
    assert error.value.code == 2
    message = capsys.readouterr().err
    assert "--inventory" in message
    assert "--input-channel" in message and "--output-channel" in message


def test_backend_unavailable_has_actionable_nonzero_error(monkeypatch, capsys):
    def unavailable(**kwargs):
        raise audio.AudioBackendError("PortAudio unavailable; install requirements-audio.lock")

    monkeypatch.setattr(audio, "discover_audio_devices", unavailable)
    assert main(["audio", "devices"]) == 1
    report = json.loads(capsys.readouterr().err)
    assert "PortAudio" in json.dumps(report)
    assert "requirements-audio.lock" in json.dumps(report)


def test_stale_inventory_configuration_error_is_not_backend_success(
    inventory_file, monkeypatch, capsys
):
    def stale(*args, **kwargs):
        raise audio.AudioConfigurationError("inventory changed; select devices again")

    monkeypatch.setattr(audio, "check_audio_configuration", stale)
    assert main(_arguments(inventory_file)) == 2
    report = json.loads(capsys.readouterr().err)
    assert "inventory changed" in json.dumps(report)


def test_discovery_without_output_returns_snapshot_without_creating_file(
    inventory, tmp_path, monkeypatch, capsys
):
    # 一覧の取得そのものが、現在のディレクトリに診断ファイルを作ることはない。
    monkeypatch.chdir(tmp_path)
    empty = replace(inventory, hostapis=(), devices=())
    monkeypatch.setattr(audio, "discover_audio_devices", lambda **kwargs: empty)
    assert main(["audio", "devices"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["devices"] == []
    assert report["hostapis"] == []
    assert list(tmp_path.iterdir()) == []
