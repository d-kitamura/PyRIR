"""Python版でも配布版のパス選択と同梱漏れを検査する。"""

import runpy
import sys
from pathlib import Path

import pytest
from PySide6.QtCore import QProcess

from pyrir.gui._guide_topics import _guide_path
from pyrir.gui.runner import JobRunner

ROOT = Path(__file__).resolve().parents[1]


def test_frozen_worker_and_guide_use_bundle_not_working_directory(qapp, monkeypatch, tmp_path):
    core = tmp_path / "配布 先" / "_internal"
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "_MEIPASS", str(core), raising=False)
    assert _guide_path() == core / "share/pyrir/parameter-guide.md"

    calls = []
    monkeypatch.setattr(QProcess, "start", lambda self, name, args: calls.append((name, args)))
    runner = JobRunner()
    runner.start("inventory", {"enable_asio": True})
    assert calls == [(str(core / "PyRIR-worker.exe"), [])]


def test_windows_bundle_checks_both_drivers_and_original_handout(tmp_path):
    build = runpy.run_path(str(ROOT / "tools/windows/build_app.py"))
    app = tmp_path / "PyRIR"
    for name in (
        "PyRIR.exe",
        "はじめに.txt",
        "licenses/THIRD-PARTY-NOTICES.txt",
        "_internal/PyRIR-worker.exe",
        "_internal/python312.dll",
        "_internal/PySide6/plugins/platforms/qwindows.dll",
        "_internal/pyrir/gui/assets/BIZUDPGothic-Regular.ttf",
        "_internal/pyrir/gui/assets/theme.qss",
        "_internal/share/pyrir/parameter-guide.md",
        "_internal/_sounddevice_data/portaudio-binaries/libportaudio64bit.dll",
    ):
        target = app / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"x")
    (app / "_internal/share/pyrir/parameter-guide.md").write_bytes(
        (ROOT / "docs/parameter-guide.md").read_bytes()
    )
    check = build["_check_files"]
    with pytest.raises(FileNotFoundError, match="libportaudio64bit-asio.dll"):
        check(app)
    audio = app / "_internal/_sounddevice_data/portaudio-binaries"
    (audio / "libportaudio64bit-asio.dll").write_bytes(b"x")
    handout = app / "PyRIR-Field-Guide-ja.pdf"
    handout.write_bytes(b"%PDF")
    with pytest.raises(ValueError, match="PyRIR-Field-Guide-ja.pdf"):
        check(app)
    handout.write_bytes((ROOT / "docs/handouts" / handout.name).read_bytes())
    check(app)
