"""Windows x64 で依存を隔離してビルドし、展開したZIPを実行してから引き渡す。"""

import hashlib
import json
import os
import shutil
import subprocess
import sys
import sysconfig
import tempfile
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
PDF = ROOT / "docs/handouts/PyRIR-Field-Guide-ja.pdf"
APP = "PyRIR"


def _freeze(work: Path) -> Path:
    # 開発用環境の追加モジュールやローカルの設定を取り込まない。
    env = work / "venv"
    subprocess.run([sys.executable, "-I", "-m", "venv", env], check=True)
    python = env / "Scripts/python.exe"

    def run(*args):
        subprocess.run([python, "-I", *args], cwd=ROOT, check=True)

    run(
        "-m",
        "pip",
        "install",
        "--require-hashes",
        "--only-binary=:all:",
        "-r",
        "requirements-gui.lock",
        "-r",
        HERE / "requirements.lock",
    )
    run("-m", "pip", "install", "--no-deps", "--no-build-isolation", "--no-index", ".")
    run("-m", "pip", "check")
    run(HERE / "icon.py", work / "PyRIR.ico")
    run(
        "-m",
        "PyInstaller",
        "--distpath",
        work / "dist",
        "--workpath",
        work,
        HERE / "PyRIR.spec",
    )
    app = work / "dist" / APP
    run(HERE / "notices.py", app)
    return app


def _check_files(app: Path) -> None:
    core = app / "_internal"
    audio = core / "_sounddevice_data/portaudio-binaries"
    for path in (
        app / "PyRIR.exe",
        core / "PyRIR-worker.exe",
        core / "python312.dll",
        core / "PySide6/plugins/platforms/qwindows.dll",
        core / "pyrir/gui/assets/BIZUDPGothic-Regular.ttf",
        core / "pyrir/gui/assets/theme.qss",
        audio / "libportaudio64bit.dll",
        audio / "libportaudio64bit-asio.dll",
        app / "licenses/THIRD-PARTY-NOTICES.txt",
        app / "はじめに.txt",
    ):
        if not path.is_file() or not path.stat().st_size:
            raise FileNotFoundError(path)
    for source, target in (
        (PDF, app / PDF.name),
        (ROOT / "docs/parameter-guide.md", core / "share/pyrir/parameter-guide.md"),
    ):
        if source.read_bytes() != target.read_bytes():
            raise ValueError(f"同梱ファイルの不一致 {target}")


def _test_zip(archive: Path, work: Path) -> None:
    # ユーザーの展開先に日本語・空白があっても動き、開発環境に頼らないことを確認。
    dest = work / "展開 テスト"
    with zipfile.ZipFile(archive) as bundle:
        bundle.extractall(dest)
    app = dest / APP
    _check_files(app)
    system = Path(os.environ["SystemRoot"])
    env = {
        name: value
        for name, value in os.environ.items()
        if not name.upper().startswith(("PYTHON", "QT_", "VIRTUAL_ENV", "SD_ENABLE_ASIO"))
    }
    env.update(
        PATH=os.pathsep.join(map(str, [system / "System32", system])),
        QT_QPA_PLATFORM="windows",
        MPLCONFIGDIR=str(work / "mpl"),
    )
    if shutil.which("python.exe", path=env["PATH"]):
        raise RuntimeError("自己検査のPATHにPythonが残っています。")
    report = work / "smoke.json"
    result = subprocess.run(
        [app / "PyRIR.exe", "--self-test", report], cwd=work, env=env, timeout=200
    )
    output = report.read_text(encoding="utf-8") if report.exists() else ""
    print(output, flush=True)
    result.check_returncode()
    if not json.loads(output)["ok"]:
        raise RuntimeError("自己検査に失敗しました。")


def _build_id() -> str:
    if shutil.which("git"):
        revision = subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=ROOT, text=True, capture_output=True
        )
        if revision.returncode == 0:
            return revision.stdout.strip()
    return "local"


def _archive(app: Path, work: Path, revision: str) -> Path:
    shutil.copyfile(PDF, app / PDF.name)
    text = (HERE / "readme-ja.txt").read_text(encoding="utf-8")
    (app / "はじめに.txt").write_text(text.replace("{revision}", revision), encoding="utf-8-sig")
    _check_files(app)
    archive = work / f"PyRIR-Windows-x64-{revision[:7]}.zip"
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as bundle:
        for path in sorted(app.rglob("*")):
            if path.is_file():
                bundle.write(path, path.relative_to(app.parent))
    return archive


def main() -> None:
    if sysconfig.get_platform() != "win-amd64" or sys.version_info[:2] != (3, 12):
        raise SystemExit("ビルドにはWindows版のPython 3.12 x64を使ってください。")
    revision = _build_id()
    with tempfile.TemporaryDirectory(prefix="pyrir-") as tmp:
        work = Path(tmp)
        app = _freeze(work)
        archive = _archive(app, work, revision)
        _test_zip(archive, work)
        dist = ROOT / "dist"
        dist.mkdir(exist_ok=True)
        with archive.open("rb") as file:
            digest = hashlib.file_digest(file, "sha256").hexdigest()
        shutil.copyfile(archive, dist / archive.name)
        checksum = f"{digest}  {archive.name}\n"
        (dist / (archive.name + ".sha256")).write_text(checksum, encoding="ascii")
        print(checksum)


if __name__ == "__main__":
    main()
