"""画面・音声機器のない環境でもGUI部品を操作するためのpytest用の設定。"""

import os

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
