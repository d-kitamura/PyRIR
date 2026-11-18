"""診断の回数・同一PID・停止を疑似CLIで検査する。音声機器は呼ばない。"""

import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).with_name("p5_4_acquire_same_process.py")
spec = importlib.util.spec_from_file_location("same_process_diagnostic", SCRIPT)
diagnostic = importlib.util.module_from_spec(spec)
spec.loader.exec_module(diagnostic)


@pytest.fixture
def arguments():
    return [
        "--excitation-bundle",
        "saved-source",
        "--excitation-record",
        "r_000002",
        "--inventory",
        "inventory.json",
        "--host-api",
        "2",
        "--input-device",
        "28",
        "--output-device",
        "28",
        "--input-channel",
        "1",
        "--output-channel",
        "1",
        "--sample-rate",
        "48000",
        "--clock-evidence",
        "declared same interface",
        "--enable-asio",
        "--blocksize",
        "0",
        "--latency",
        "high",
    ]


def _fake_cli(monkeypatch, *, stop=None):
    from pyrir import cli

    calls = []

    def fake(argv):
        calls.append((os.getpid(), list(argv)))
        print("diagnostic stderr", file=sys.stderr)
        if len(calls) == 2 and stop == "interrupt":
            raise KeyboardInterrupt
        if len(calls) == 2 and stop == "exception":
            raise RuntimeError("synthetic failure")
        report = {
            "status": "valid",
            "outcome": "completed",
            "playback_completed": True,
            "captured_samples": 720000,
            "submitted_samples": 720000,
            "quality": [],
            "reasons": [],
            "warnings": [],
            "source_warnings": [],
        }
        if len(calls) == 2 and stop in report:
            report[stop] = ["synthetic notice"]
        print(json.dumps(report))
        return 3 if len(calls) == 2 and stop == "exit" else 0

    monkeypatch.setattr(cli, "main", fake)
    return calls


def test_five_calls_one_pid_keep_logs_and_fixed_destinations(tmp_path, monkeypatch, arguments):
    calls = _fake_cli(monkeypatch)
    root = tmp_path / "new-group"
    assert diagnostic.run_group(root, arguments) == 0
    document = json.loads((root / "group.json").read_text())
    assert document["status"] == "completed"
    assert document["not_run_trials"] == 0
    assert len(calls) == 5
    assert {pid for pid, _ in calls} == {os.getpid()} == {document["pid"]}
    for number, ((_, argv), attempt) in enumerate(zip(calls, document["attempts"], strict=True), 1):
        name = f"trial-{number:03d}"
        assert argv == ["audio", "acquire", *arguments, "--output", str(root / name)]
        assert attempt["pid"] == os.getpid()
        assert attempt["status"] == "completed"
        assert json.loads((root / f"{name}.stdout.txt").read_text())["status"] == "valid"
        assert (root / f"{name}.stderr.txt").read_text() == "diagnostic stderr\n"
    assert len(document["software"]["script_sha256"]) == 64


@pytest.mark.parametrize(
    ("stop", "expected_code"),
    [
        ("exit", 3),
        ("quality", 3),
        ("warnings", 3),
        ("source_warnings", 3),
        ("reasons", 3),
        ("interrupt", 130),
        ("exception", 1),
    ],
)
def test_second_failure_stops_without_retry(tmp_path, monkeypatch, arguments, stop, expected_code):
    calls = _fake_cli(monkeypatch, stop=stop)
    root = tmp_path / "group"
    assert diagnostic.run_group(root, arguments) == expected_code
    document = json.loads((root / "group.json").read_text())
    assert len(calls) == 2
    assert document["not_run_trials"] == 3
    assert document["status"] == ("interrupted" if stop == "interrupt" else "stopped")
    assert document["attempts"][0]["status"] == "completed"
    assert document["attempts"][1]["status"] != "completed"
    assert "stop_reason" in document["attempts"][1]
    assert (root / "trial-002.stderr.txt").exists()
    assert not (root / "trial-003.stdout.txt").exists()


def test_existing_root_is_refused_before_cli(tmp_path, monkeypatch, arguments):
    calls = _fake_cli(monkeypatch)
    root = tmp_path / "existing"
    root.mkdir()
    (root / "keep").write_text("original")
    with pytest.raises(FileExistsError):
        diagnostic.run_group(root, arguments)
    assert calls == []
    assert list(root.iterdir()) == [root / "keep"]
    assert (root / "keep").read_text() == "original"


@pytest.mark.parametrize("error", [KeyboardInterrupt(), OSError("synthetic log open failure")])
def test_failure_before_cli_finalizes_the_attempt(tmp_path, monkeypatch, arguments, error):
    calls = _fake_cli(monkeypatch)
    root = tmp_path / "new"
    original_open = Path.open

    def fail_log_open(path, *args, **kwargs):
        if path.name == "trial-001.stdout.txt":
            raise error
        return original_open(path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", fail_log_open)
    if isinstance(error, KeyboardInterrupt):
        assert diagnostic.run_group(root, arguments) == 130
    else:
        with pytest.raises(OSError, match="log open"):
            diagnostic.run_group(root, arguments)
    document = json.loads((root / "group.json").read_text())
    assert calls == []
    assert document["attempts"][0]["status"] == document["status"]
    assert document["attempts"][0]["finished_at"] is not None
    assert document["not_run_trials"] == 4


def test_parser_rejects_bad_arguments_before_root_or_cli(tmp_path, monkeypatch, arguments):
    calls = _fake_cli(monkeypatch)
    root = tmp_path / "new"
    with pytest.raises(SystemExit):
        diagnostic.run_group(root, arguments + ["--unknown-option"])
    assert not root.exists()
    assert calls == []


def test_output_argument_cannot_override_managed_trial_paths(tmp_path, monkeypatch, arguments):
    calls = _fake_cli(monkeypatch)
    with pytest.raises(ValueError, match="managed"):
        diagnostic.run_group(tmp_path / "new", arguments + ["--output=elsewhere"])
    assert calls == []


def test_import_does_not_load_product_or_audio_backend():
    code = (
        "import runpy,sys; runpy.run_path(sys.argv[1]); "
        "assert 'sounddevice' not in sys.modules; assert 'pyrir' not in sys.modules"
    )
    subprocess.run([sys.executable, "-c", code, str(SCRIPT)], check=True)
