"""Windows版のライセンス収集は、音声・GUI・PyInstallerの起動なしで検査できる。"""

import runpy
from importlib import metadata
from pathlib import Path
from types import SimpleNamespace

import pytest

_SCRIPT = Path(__file__).resolve().parents[1] / "tools/windows/notices.py"


def test_notices_keep_same_named_licenses_and_audio_readme(tmp_path, monkeypatch):
    files = {
        "package.dist-info/licenses/LICENSE": b"one",
        "package/third-party/LICENSE": b"two",
        "_sounddevice_data/portaudio-binaries/README.md": b"ASIO",
        "package/README.md": b"skip",
    }
    for name, data in files.items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    dist = SimpleNamespace(version="1", files=list(map(Path, files)), locate_file=tmp_path.joinpath)
    monkeypatch.setattr(metadata, "distribution", lambda _: dist)
    copy = runpy.run_path(str(_SCRIPT))["_wheel_notices"]
    with pytest.raises(ValueError):
        copy(tmp_path, "sounddevice", "2")
    copy(tmp_path, "sounddevice", "1")
    assert {p.read_bytes() for p in (tmp_path / "sounddevice").iterdir()} == {
        b"one",
        b"two",
        b"ASIO",
    }
    dist.files = []
    with pytest.raises(FileNotFoundError):
        copy(tmp_path, "sounddevice", "1")


def test_windows_notices_include_runtime_libraries_and_fonts(tmp_path, monkeypatch):
    # 通常のテスト環境はPyInstallerを必要としない。この1件だけ代替の通知で検査する。
    script = runpy.run_path(str(_SCRIPT))
    real = metadata.distribution
    monkeypatch.setattr(
        metadata, "distribution", lambda name: real("setuptools" if name == "pyinstaller" else name)
    )
    script["write_notices"](tmp_path)
    notices = tmp_path / "licenses"
    summary = (notices / "THIRD-PARTY-NOTICES.txt").read_text(encoding="utf-8-sig")
    for library in ("numpy", "scipy", "pyside6-essentials", "shiboken6", "sounddevice"):
        assert f"{library} {real(library).version}" in summary
    for text in ("Python", "BIZUDPGothic-OFL", "LGPL-3.0-only", "GPL-3.0-only", "Qt-Third-Party"):
        assert (notices / f"{text}.txt").stat().st_size > 1000
    assert "Phil Burk" in (notices / "PortAudio.txt").read_text(encoding="utf-8")
    assert any((notices / "matplotlib").glob("*LICENSE_STIX"))
