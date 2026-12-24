"""測定・モニター・位相の状態欄を、機器を開かずに描画して確かめる。"""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLabel

from pyrir.gui._phase import PhaseControl
from pyrir.gui.common import install_theme
from pyrir.gui.monitor import MonitorPanel
from pyrir.gui.preparation import CalibrationFeedback
from tests.test_gui_contrast import _assert_readable


def test_states_have_a_heading_and_dark_text_on_the_panel(qapp):
    install_theme(qapp)
    feedback = CalibrationFeedback()
    monitor = MonitorPanel()
    phase = PhaseControl()
    try:
        feedback.blocked("保存先を選んでください。")
        phase.toggle.setEnabled(True)
        phase.toggle.click()
        phase.show_mode({"A": "12.500000 ms"}, multiple=False)
        for panel in (feedback, monitor, phase):
            panel.resize(670, panel.sizeHint().height())
            panel.show()
            qapp.processEvents()
            caption = panel.findChild(QLabel, "stateCaption")
            assert caption.text() == "状態"
            assert panel.state.text()
            assert caption.geometry().right() < panel.state.geometry().left()
            for label in (caption, panel.state):
                assert label.isVisible() and label.focusPolicy() == Qt.FocusPolicy.NoFocus
                # 透過したラベルを親の背景ごと描画し、濃い塗りのボタンと区別できること。
                rect = label.rect().translated(label.mapTo(panel, label.rect().topLeft()))
                assert _assert_readable(panel, rect) > 0.6

        # 入力欄を無効にしている間も、進行状況の文字は読める濃さを保つ。
        feedback.setEnabled(False)
        feedback.progress("信号を送っています。")
        qapp.processEvents()
        assert _assert_readable(feedback, feedback.state.geometry()) > 0.6
    finally:
        feedback.close()
        monitor.close()
        phase.close()
