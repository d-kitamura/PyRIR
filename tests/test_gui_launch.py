"""新しいプロセスで実際のGUI入口を使い、閉じた後の終了まで確認する。"""

import subprocess
import sys
import textwrap

from tests.test_measurement import _install_capture, _run
from tests.test_measurement import apparatus as apparatus


def test_installed_gui_opens_help_saved_ir_and_spectrum_before_exit(
    tmp_path, apparatus, monkeypatch
):
    _install_capture(monkeypatch)
    # 長いパスを折返す結果見出しと、FFT後の内容量の変化を実際のレイアウトで通す。
    session = _run(
        tmp_path / "学校のインパルス応答測定-2026-11-25-音響系の比較-第01試行", apparatus
    )
    # Qtは一つのPythonプロセス内で状態を共有する。通常のページ試験からは、
    # イベント配送中の再描画の再帰や、終了時のキャンバス破棄順序の異常が見えない。
    script = textwrap.dedent("""\
        from importlib.metadata import distribution
        import sys
        from unittest.mock import patch

        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QApplication
        from pyrir.gui.guide import open_guide
        from pyrir.gui.window import MainWindow

        qt_exec = QApplication.exec
        observed = []
        path = sys.argv[1]
        def open_saved_ir():
            app = QApplication.instance()
            window = next(w for w in app.topLevelWidgets() if isinstance(w, MainWindow))
            guide = open_guide(window, "p01")
            assert window.isVisible() and guide.body.toPlainText()
            observed.append("help")
            guide.reject()
            window.navigation.button(2).click()

            def show_response():
                try:
                    assert window.display.pending == 0
                    report = window.display.current
                    assert "ir" in report["plots"] and report["plots"]["phase"]["y"]
                    tabs = window.results.plot_choice
                    tabs.setCurrentIndex(tabs.findData("magnitude"))
                    assert tabs.currentData() == "magnitude"
                    assert window.results.points.series == report["plots"]["magnitude"]
                    observed.append("spectrum")
                finally:
                    QTimer.singleShot(0, window.close)

            window.runner.succeeded.connect(lambda kind, report: observed.append(kind))
            window.display.finished.connect(show_response)
            window.open_session(path)

        def operate(app):
            QTimer.singleShot(0, open_saved_ir)
            QTimer.singleShot(30000, app.quit)
            return qt_exec()

        entry, = (ep for ep in distribution("pyrir").entry_points if ep.group == "gui_scripts")
        with patch.object(QApplication, "exec", operate):
            assert entry.load()() == 0
        assert observed == ["help", "open", "spectrum"]
        assert "sounddevice" not in sys.modules
        """)
    completed = subprocess.run(
        [sys.executable, "-c", script, str(session.path)],
        cwd=tmp_path,
        capture_output=True,
        timeout=45,
    )
    assert completed.returncode == 0, completed.stderr.decode(errors="replace")
