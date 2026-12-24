"""進捗は受け取った作業段階と実時間。エラーの案内と検査用の原文は別々に検証する。"""

from types import SimpleNamespace

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QDialog, QPushButton, QTextEdit

from pyrir.gui import _activity, _display_loader
from pyrir.gui.window import MainWindow
from tests.test_gui_workflow import QueuedJob
from tests.test_measurement import _install_capture, _run
from tests.test_measurement import apparatus as apparatus


@pytest.fixture
def window(qapp):
    window = MainWindow(QueuedJob())
    window.resize(800, 600)
    window.show()
    window.activateWindow()
    qapp.processEvents()
    yield window
    window.close()
    window.deleteLater()


def test_results_use_the_footer_space_after_loading(window, qapp, tmp_path, apparatus, monkeypatch):
    _install_capture(monkeypatch)
    saved = _run(tmp_path / "実験", apparatus).path
    # 表示用の読込を一旦待たせ、短い測定でも計算中の案内を確認する。
    tasks = []
    pool = SimpleNamespace(start=tasks.append)
    monkeypatch.setattr(
        _display_loader, "QThreadPool", SimpleNamespace(globalInstance=lambda: pool)
    )
    window.navigation.button(2).click()
    assert not window.activity.isVisible() and not window.stop.isVisible()
    window.open_session(str(saved))
    assert window.activity.elapsed.isVisible() and not window.stop.isVisible()
    window.runner.complete()
    assert window.notice.isVisible() and "計算中" in window.notice.text()
    assert not window.stop.isVisible()
    tasks.pop().run()
    qapp.processEvents()
    assert window.display.current and not window.display.errors
    assert not window.activity.isVisible() and not window.stop.isVisible()
    assert not window.notice.text()
    # フッターのために空行を残さず、元からある外側の余白まで使う。
    body = window.pages.parentWidget()
    bottom = body.height() - body.layout().contentsMargins().bottom()
    assert window.pages.geometry().bottom() + 1 == bottom
    for index in (0, 1):
        window.navigation.button(index).click()
        assert window.stop.isVisible() and window.activity.isVisible()
        window.navigation.button(2).click()
        assert not window.activity.isVisible() and not window.stop.isVisible()


def test_elapsed_survives_navigation_and_stop_but_does_not_repeat_announcements(
    window, monkeypatch
):
    messages = []
    monkeypatch.setattr(
        _activity,
        "QAccessible",
        SimpleNamespace(
            isActive=lambda: True, updateAccessibility=lambda e: messages.append(e.message())
        ),
    )
    bar = window.activity
    assert bar.elapsed.isHidden()
    window._start("calibrate", {})
    assert bar.elapsed.isVisible() and bar._timer.isActive()
    assert "準備中" in bar.notice.text()
    jobs = window.runner
    jobs.progress.emit({"phase": "acquire", "trial": 6, "planned_trials": 10})
    stage = bar.notice.text()
    assert (
        "I/O遅延測定" in stage and "6 / 10" in stage and "再生・録音" in stage and "%" not in stage
    )
    assert messages[-1] == stage
    announcements = messages.copy()
    window.navigation.button(2).click()
    assert bar.isVisible() and window.stop.isVisible() and window.stop.isEnabled()
    # UIの更新が遅れても実時間に追い付く。各秒をナレーターに通知しない。
    monkeypatch.setattr(bar, "_clock", SimpleNamespace(elapsed=lambda: 65345))
    bar._timer.timeout.emit()
    assert bar.elapsed.text() == "経過 1:05" and messages == announcements
    window.stop.click()
    assert jobs.control.cancel_requested and bar._timer.isActive()
    jobs.progress.emit({"phase": "analyze", "trial": 6, "planned_trials": 10})
    assert "停止中" in messages[-1] == bar.notice.text()
    jobs.failed.emit("calibrate", "OSError: 保存エラー")
    assert bar.elapsed.isHidden() and not bar._timer.isActive()
    assert bar.details_button.isVisible() and not window.stop.isVisible()


def test_history_does_not_reserve_space_for_hidden_measurement_controls(window, qapp):
    # フォントによって測定ボタン列が長くても、一覧と並べるのは結果画面だけ。
    window.measurement.setMinimumWidth(720)
    qapp.processEvents()
    size = window.size()
    window.navigation.button(2).click()
    qapp.processEvents()
    qapp.processEvents()
    assert window.history.isVisible() and window.size() == size
    window.navigation.button(1).click()
    qapp.processEvents()
    assert window.measurement.isVisible() and window.measurement.width() >= 720


def test_failed_load_keeps_full_plain_text_in_copyable_details(window, qapp, monkeypatch):
    bar = window.activity
    window.navigation.button(2).click()
    path = "C:/測定/" + "a" * 500
    reason = "StorageError: <b>破損</b>\n" + "file_version" * 1000
    window.open_session(path)
    qapp.processEvents()
    size = window.size()
    window.runner.failed.emit("open", reason)
    qapp.processEvents()
    assert window.size() == size and not window.stop.isVisible()
    assert "session.json" in bar.notice.text() and "file_version" not in bar.notice.text()
    assert not bar.elapsed.isVisible() and bar.details_button.isVisible()
    bar.details_button.setFocus()
    QTest.keyClick(bar.details_button, Qt.Key.Key_Space)
    qapp.processEvents()
    dialog = bar.findChild(QDialog)
    assert dialog.isVisible()
    body = dialog.findChild(QTextEdit)
    assert body.isReadOnly() and body.toPlainText() == f"{path}\n{reason}"
    # 実際のクリップボードに書き込まず、明示操作のときに送られる内容を調べる。
    copied = []
    mock = SimpleNamespace(clipboard=lambda: SimpleNamespace(setText=copied.append))
    monkeypatch.setattr(_activity, "QApplication", mock)
    copy = next(b for b in dialog.findChildren(QPushButton) if "コピー" in b.text())
    copy.click()
    assert copied == [body.toPlainText()]
    QTest.keyClick(body, Qt.Key.Key_Escape)
    assert not dialog.isVisible()
    window.open_session("別の測定")
    assert bar.details_button.isHidden() and bar.elapsed.isVisible()
    window.runner.failed.emit("open", "PermissionError: 読込不可")
    assert "権限" in bar.notice.text()


def test_failed_check_report_is_distinct_from_successful_worker_exit(window):
    window._start("check", {})
    window.runner.succeeded.emit(
        "check",
        {
            "individual_input": {"status": "failed", "message": "Invalid sample rate"},
            "individual_output": {"status": "passed"},
            "duplex_probe": {"status": "not_attempted"},
        },
    )
    assert "失敗" in window.notice.text() and "サンプルレート" in window.notice.text()
    assert "Invalid sample rate" in window.activity._detail
    assert window.activity.details_button.isVisible() and not window.activity.elapsed.isVisible()


@pytest.mark.parametrize(
    "kind, message, hint",
    [
        ("measure", "FileExistsError: 同名の保存先があります。C:/results", "新しいセッション名"),
        (
            "level_check",
            "FileNotFoundError: 保存先の親フォルダが見つかりません。",
            "親フォルダ",
        ),
        ("monitor", "AudioConfigurationError: audio catalog changed", "デバイス情報を更新"),
        (
            "monitor",
            "AudioBackendError: ASIOの入出力を同時に開けませんでした。\nPortAudioError",
            "ASIO",
        ),
        (
            "measure",
            "ValueError: max_callback_records is too small for the requested fixed blocksize",
            "スイープ回数",
        ),
        (
            "measure",
            "MemoryError: acquisition requires an estimated 570000000 managed bytes",
            "メモリの上限",
        ),
        (
            "measure",
            "ValueError: calibration acquisition configuration mismatch: connection_id",
            "「位相応答」でI/O遅延を選べます",
        ),
        (
            "measure",
            "ValueError: calibration acquisition configuration mismatch: driver",
            "機器の設定が異なります",
        ),
        (
            "measure",
            "ValueError: actual excitation or measurement configuration differs from calibration",
            "測定信号が異なります",
        ),
        ("measure", "ValueError: inverse regularization differs from calibration", "正則化係数"),
        ("open", "StorageResourceError: exceeds memory budget", "メモリ"),
        ("measure", "帯域を確認してください。" + "入力値" * 40, "帯域を確認"),
    ],
)
def test_failure_hint_retains_a_short_action(kind, message, hint):
    guidance = _activity.failure_hint(kind, message)
    assert hint in guidance and "\n" not in guidance and len(guidance) <= 72
