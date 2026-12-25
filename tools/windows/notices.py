"""Windows版の同梱物に、ビルドに使った実際のwheelの通知と版情報を添える。"""

import argparse
import re
import shutil
import sys
import sysconfig
from importlib import metadata
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
QT_VERSION = "6.12.0"


def _copy(source: Path, target: Path) -> None:
    if not source.is_file() or not source.stat().st_size:
        raise FileNotFoundError(source)
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source, target)


def _wheel_notices(folder: Path, name: str, version: str) -> None:
    dist = metadata.distribution(name)
    if dist.version != version:
        raise ValueError(f"{name}: {dist.version} != {version}")
    # dist-info 以外にもフォントや数値計算ライブラリの通知がある。wheel側の
    # 相対パスを出力先に使わず、同名の LICENSE があっても上書きしない。
    count = 0
    for item in sorted(dist.files or ()):
        if not (
            re.match(r"(licen[cs]e|copying|notice|copyright|authors)", item.name, re.I)
            or item.as_posix() == "_sounddevice_data/portaudio-binaries/README.md"
        ):
            continue
        count += 1
        _copy(Path(dist.locate_file(item)), folder / name / f"{count:02}-{item.name}")
    # Qtのwheelは商用ライセンスの参照のみ、または本文なし。LGPL等は別途添付。
    if not count and name not in ("pyside6-essentials", "shiboken6"):
        raise FileNotFoundError(f"{name} のライセンスがありません。")


def write_notices(app: Path) -> None:
    if not app.is_dir():
        raise NotADirectoryError(app)
    folder = app / "licenses"
    for name in (
        "LGPL-3.0-only.txt",
        "GPL-3.0-only.txt",
        "Qt-Third-Party.txt",
        "PortAudio.txt",
        "libffi.txt",
    ):
        _copy(HERE / "licenses" / name, folder / name)
    for name in ("BIZUDPGothic-OFL.txt", "BIZUDPGothic-source.txt"):
        _copy(ROOT / "src/pyrir/gui/assets" / name, folder / name)

    python_license = Path(sys.base_prefix) / "LICENSE.txt"
    if not python_license.is_file():
        python_license = Path(sysconfig.get_path("stdlib")) / "LICENSE.txt"
    _copy(python_license, folder / "Python.txt")

    # 研究室内のテスト配布に開発用パッケージ一式は含めない。実行時依存に加え、
    # 起動に使うPyInstallerと、収集され得るsetuptoolsの通知を残す。
    lock = (ROOT / "requirements-gui.lock").read_text(encoding="utf-8")
    versions = dict(re.findall(r"^([\w.-]+)==([^\s;]+)", lock, re.MULTILINE))
    if not versions or versions.get("pyside6-essentials") != QT_VERSION:
        raise ValueError("Qtの同梱通知とソースの版を再確認してください。")
    for name in ("pyinstaller", "setuptools"):
        versions[name] = metadata.version(name)
    for name, version in versions.items():
        _wheel_notices(folder, name, version)

    inventory = "\n".join(f"{name} {version}" for name, version in sorted(versions.items()))
    notices = f"""PyRIR {metadata.version("pyrir")} | Windows x64

本アプリは下記の第三者ソフトウェアを利用しています。
各ライセンスは対応するライブラリ、フォント等に適用されます。
配布物には各パッケージの一部だけを使用する場合もあります。

CPython {sys.version.split()[0]} — Python.txt
https://www.python.org/

【依存パッケージとビルド時の版】
各フォルダにwheelの通知を収録しています。PyInstallerは起動部分の例外規定を参照してください。
{inventory}

【Qt、Qt for Python（PySide6、Shiboken6）】
Copyright The Qt Company Ltd. and other contributors.
Qt {QT_VERSION} を GNU Lesser General Public License version 3 の下で利用しています。
LGPL-3.0-only.txt と GPL-3.0-only.txt、関連する第三者の表示は Qt-Third-Party.txt を参照してください。
wheelに含まれる商用契約の参照は本アプリのQt利用には適用していません。
ライブラリは動的に読み込みます。互換ライブラリへの交換や、変更のデバッグに必要な
リバースエンジニアリングを制限しません。
ソースとライセンス
https://download.qt.io/archive/qt/6.12/{QT_VERSION}/submodules/
https://code.qt.io/cgit/pyside/pyside-setup.git/tree/?h=v{QT_VERSION}
https://github.com/qt/qtbase/tree/v{QT_VERSION}/LICENSES
https://doc.qt.io/qt-6/licenses-used-in-qt.html

【音声入出力】
CFFIで使用するlibffiの通知は libffi.txt に収録しています。
PortAudio V19.7.0-devel（DLLの報告値、リビジョン不明） — PortAudio.txt および sounddevice 内の README.md
https://github.com/PortAudio/portaudio/blob/v19.7.0/LICENSE.txt
Steinberg Audio Stream I/O API by Steinberg Media Technologies GmbH.
ASIO is a trademark of Steinberg Media Technologies GmbH.
ASIO対応のPortAudio DLLを含みます。機器メーカーのドライバは付属しません。
https://github.com/spatialaudio/portaudio-binaries

【フォント】
BIZ UDPGothic — BIZUDPGothic-OFL.txt、BIZUDPGothic-source.txt
図の表示に使うフォントの通知は matplotlib フォルダも参照してください。
"""
    (folder / "THIRD-PARTY-NOTICES.txt").write_text(notices, encoding="utf-8-sig")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("app", type=Path)
    write_notices(parser.parse_args().app)
