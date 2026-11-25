"""新しいプロセスで実際のGUI入口を使い、閉じた後の終了まで確認する。"""

import subprocess
import sys
import textwrap


def test_installed_gui_entry_opens_and_closes_without_audio(tmp_path):
    # Qtは一つのPythonプロセス内で状態を共有する。通常のページ試験からは、
    # インタープリター終了時にキャンバスの破棄順序が逆転する不具合が見えない。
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
        def inspect_and_close():
            app = QApplication.instance()
            window = next(w for w in app.topLevelWidgets() if isinstance(w, MainWindow))
            guide = open_guide(window, "p01")
            observed.append(window.isVisible() and bool(guide.body.toPlainText()))
            guide.reject()
            window.close()

        def operate(app):
            QTimer.singleShot(0, inspect_and_close)
            QTimer.singleShot(5000, app.quit)
            return qt_exec()

        entry, = (ep for ep in distribution("pyrir").entry_points if ep.group == "gui_scripts")
        with patch.object(QApplication, "exec", operate):
            assert entry.load()() == 0
        assert observed == [True]
        assert "sounddevice" not in sys.modules
        """)
    completed = subprocess.run(
        [sys.executable, "-c", script],
        cwd=tmp_path,
        capture_output=True,
        timeout=45,
    )
    assert completed.returncode == 0, completed.stderr.decode(errors="replace")
