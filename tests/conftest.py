"""画面・音声機器のない環境でもGUI部品を操作するためのpytest用の設定。"""

import os
import sys

import pytest

# Qtは最初のQApplication生成時に描画先を決める。実画面での試験時は環境側で選べる。
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


@pytest.fixture(scope="session")
def qapp():
    """プロセスに一つだけ許されるQApplicationをGUI試験間で共有する。"""
    from PySide6.QtCore import QEvent
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    yield app
    # Matplotlibのキャンバスを含む残存画面も、QtとPythonが動いている間に破棄する。
    for widget in app.topLevelWidgets():
        widget.deleteLater()
    app.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def pytest_runtest_logreport(report):
    """Actionsの検査結果から、失敗した試験と原因の末尾へ直接たどれるようにする。"""
    if not report.failed or os.environ.get("GITHUB_ACTIONS") != "true":
        return
    # 失敗時の出力にはファイル名や複数行の例外が含まれる。Actionsのコマンドを
    # 組み立てる前に、表示に使う部分だけを切り出して制御文字をエスケープする。
    path, line, _ = report.location
    reason = str(report.longrepr)[-1500:]
    text = f"{report.nodeid} ({report.when})\n{reason}"
    text = text.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
    path = path.replace("%", "%25").replace(":", "%3A").replace(",", "%2C")
    # Windowsで標準出力がCP1252でも、日本語の例外で報告処理を失敗させない。
    command = f"\n::error file={path},line={(line or 0) + 1}::{text}\n"
    sys.stdout.flush()
    sys.stdout.buffer.write(command.encode("utf-8", errors="backslashreplace"))
    sys.stdout.buffer.flush()
