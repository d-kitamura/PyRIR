# PyInstaller が渡す SPECPATH はこのファイルを含むディレクトリ。
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, copy_metadata

here = Path(SPECPATH)
guide = here.parents[1] / "docs" / "parameter-guide.md"
analysis = Analysis(
    [str(here / "entry.py")],
    datas=[
        (str(guide), "share/pyrir"),
        *collect_data_files("pyrir.gui", includes=["assets/*"]),
        *copy_metadata("pyrir"),
    ],
    # sounddevice は音声操作時に初めてロード。PortAudio DLL は同梱hookで収集。
    hiddenimports=["sounddevice", "_sounddevice", "_cffi_backend", "PySide6.QtSvg"],
    hooksconfig={"matplotlib": {"backends": ["QtAgg"]}},
    excludes=["tkinter", "pytest", "IPython", "PyQt5", "PyQt6", "PySide2"],
)
# 別のOSやCPU向けのPortAudioは配布しない。PyInstallerはdylibをデータに分類する。
files = [
    item for item in analysis.binaries + analysis.datas
    if not Path(item[0]).name.startswith("libportaudio")
    or Path(item[0]).name in {"libportaudio64bit.dll", "libportaudio64bit-asio.dll"}
]
pyz = PYZ(analysis.pure)
# 起動するのは PyRIR.exe だけ。標準入出力が必要な測定用exeはDLLと同じ場所に置く。
gui = EXE(
    pyz, analysis.scripts, [], exclude_binaries=True,
    name="PyRIR", console=False, upx=False, icon=str(Path(workpath).parent / "PyRIR.ico"),
)
worker = EXE(
    pyz, analysis.scripts, [], exclude_binaries=True,
    name="PyRIR-worker.exe", console=True, upx=False, contents_directory=".",
)
COLLECT(
    gui,
    [("PyRIR-worker.exe", worker.name, "BINARY")],
    files,
    name="PyRIR",
    upx=False,
)
