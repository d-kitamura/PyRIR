"""デスクトップGUIの入口。音声処理の子プロセスでも、このimportでQtを起動しない。"""

import sys


def main() -> int:
    """GUIを明示した場合にだけQtと表示用の依存を読み込む。"""
    try:
        from PySide6.QtCore import QEvent
        from PySide6.QtWidgets import QApplication

        from .common import install_theme
        from .window import MainWindow
    except ImportError as error:
        if getattr(sys, "frozen", False):
            advice = "配布用のZIPを新しいフォルダにすべて展開してから、PyRIR.exeを開いてください。"
        else:
            advice = "Python 3.12の仮想環境に requirements-gui.lock の依存を導入してください。"
        message = f"PyRIRのGUIを起動できません。{advice}\n{error}"
        if sys.stderr is not None:
            print(message, file=sys.stderr)
        elif sys.platform == "win32":
            # gui-scriptのpythonwにはコンソールがない。Qt自体が無くても理由を表示する。
            import ctypes

            ctypes.windll.user32.MessageBoxW(None, message, "PyRIR", 0x10)
        return 2
    app = QApplication(["PyRIR"])
    app.setApplicationName("PyRIR")
    install_theme(app)
    window = MainWindow()
    window.show()
    code = app.exec()
    # Qtが生きているうちにキャンバスと子ウィジェットを解放する。
    # Python終了時のGC任せでは、描画側の破棄がQApplicationの破棄より遅れ得る。
    window.deleteLater()
    app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    return code
