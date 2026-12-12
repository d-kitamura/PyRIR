"""測定履歴の選択・検索・比較。開くまで要求もファイル検査も発生しない。"""

from datetime import datetime

import pytest
from PySide6.QtCore import QEvent, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QFileDialog

from pyrir.gui.common import help_topic, install_theme
from pyrir.gui.guide import GuideDialog
from pyrir.gui.history import HistoryDialog
from pyrir.gui.history_data import history_entry
from pyrir.gui.results_data import read_result
from tests.test_measurement import _install_capture, _run
from tests.test_measurement import apparatus as apparatus


@pytest.fixture
def dialog(qapp):
    install_theme(qapp)
    view = HistoryDialog()
    view.open()
    view.activateWindow()
    qapp.processEvents()
    yield view
    view.close()
    view.deleteLater()
    qapp.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def _entry(name, **changes):
    return {
        "path": f"/測定/{name}",
        "session_id": name,
        "created_at": "2026-12-12T00:35:30Z",
        "kind": "measure",
        "status": "completed",
        "sample_rate_hz": 48000,
        "warning_count": 0,
        "has_raw": True,
        "has_ir": True,
        "issue": "",
        **changes,
    }


def _report(*entries, notice=""):
    return {"path": "/測定", "entries": list(entries), "notice": notice}


def test_recent_results_reopen_by_id_after_search_and_enter(
    qapp, dialog, monkeypatch, tmp_path, apparatus
):
    _install_capture(monkeypatch)
    first = read_result(_run(tmp_path / "音響Ａ", apparatus, wav=False).path)
    second = read_result(_run(tmp_path / "音響Ｂ", apparatus, wav=False).path)
    opened = []
    dialog.open_requested.connect(opened.append)
    assert not dialog.open_button.isEnabled()
    assert "保存先を選ぶ" in dialog.empty.text()
    for report in (first, second, first):
        dialog.add_result(report)
    assert dialog.table.rowCount() == 2 and not opened
    assert dialog.table.item(0, 0).text() == "音響Ｂ"
    row = history_entry(first["path"], first["document"])
    date = datetime.fromisoformat(row["created_at"]).astimezone().strftime("%Y-%m-%d %H:%M:%S")
    QTest.keyClick(dialog, Qt.Key.Key_F, Qt.KeyboardModifier.ControlModifier)
    qapp.processEvents()
    assert dialog.search.hasFocus()
    dialog.search.setText("見つからない")
    assert "一致" in dialog.empty.text() and not dialog.open_button.isEnabled()
    dialog.search.setText("音響a　完了")
    assert dialog.table.rowCount() == 1 and dialog.table.item(0, 1).text() == date
    assert dialog.table.item(0, 4).text() == f"{row['warning_count']} 件"
    QTest.keyClick(dialog.search, Qt.Key.Key_Return)
    assert not opened and dialog.table.hasFocus()
    QTest.keyClick(dialog.table, Qt.Key.Key_Return)
    assert opened == [row] and dialog.isHidden()


def test_scan_requires_explicit_choice_and_keeps_result_after_escape(dialog, monkeypatch):
    requests = []
    dialog.scan_requested.connect(requests.append)
    dialog.tabs.setCurrentIndex(1)
    assert not requests and not dialog.refresh_button.isEnabled()
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *_: "")
    dialog.choose_button.click()
    assert not requests
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *_: "/測定")
    dialog.choose_button.click()
    assert "確認しています" in dialog.empty.text()
    dialog.refresh_button.click()
    dialog.choose_button.click()
    assert requests == ["/測定"]
    QTest.keyClick(dialog, Qt.Key.Key_Escape)
    dialog.show_history(_report(_entry("測定"), notice="一部だけを表示しています。"))
    assert dialog.isHidden()
    dialog.open()
    assert "一部だけ" in dialog.hint.text() and "検査" in dialog.hint.text()
    dialog.refresh_button.click()
    assert requests == ["/測定", "/測定"]
    assert not dialog.open_button.isEnabled() and dialog.table.rowCount() == 0
    error = "読込失敗 <x>" + "a" * 1000
    dialog.scan_failed(error)
    assert "更新" in dialog.empty.text() and dialog.refresh_button.isEnabled()
    assert dialog.empty.accessibleDescription() == error
    assert dialog.minimumSizeHint().width() < 680
    dialog.show_history(_report())
    assert "ありません" in dialog.empty.text() and not dialog.empty.accessibleDescription()


def test_pin_across_folders_and_search_keeps_explicit_order_and_identity(dialog):
    first = _entry("基準")
    second = _entry("2回目", kind="level_check", has_ir=False)
    comparisons = []
    dialog.compare_requested.connect(lambda a, b: comparisons.append((a, b)))
    dialog.show_history(_report(first))
    dialog.pin_button.click()
    assert not dialog.compare_button.isEnabled()
    assert dialog.pin.text() == first["path"] and dialog.open_button.text() == "1件だけ開く"
    dialog.show_history(_report(_entry("複製", session_id="基準"), second))
    assert not dialog.compare_button.isEnabled()
    assert dialog.open_button.property("primary") and not dialog.compare_button.property("primary")
    dialog.search.setText("レベル確認")
    assert dialog.path.text() == second["path"]
    assert dialog.compare_button.property("primary") and not dialog.open_button.property("primary")
    assert "Bとして重ねます" in dialog.message.text()
    dialog.set_busy(True)
    dialog.compare_button.click()
    assert not comparisons
    dialog.set_busy(False)
    dialog.compare_button.click()
    assert comparisons == [(first, second)] and dialog.isHidden()


def test_seeded_reference_does_not_force_a_comparison(dialog, monkeypatch, tmp_path, apparatus):
    _install_capture(monkeypatch)
    checked = read_result(_run(tmp_path / "比較対象", apparatus, wav=False).path)
    dialog.set_reference(checked)
    assert dialog.pin.text() == checked["path"]
    opened = []
    dialog.open_requested.connect(opened.append)
    item = _entry("選択")
    dialog.show_history(_report(item))
    dialog.clear_button.click()
    assert not dialog.compare_button.isEnabled() and dialog.pin.isHidden()
    dialog.set_reference(checked)
    assert dialog.compare_button.isEnabled()
    dialog.open_button.click()
    assert opened == [item]
    dialog.set_reference(None)
    assert dialog.pin.isHidden() and dialog.open_button.text() == "開く"


def test_distinguish_incomplete_recordings_and_unreadable_indexes(dialog):
    dialog.show_history(
        _report(
            _entry("校正", kind="calibrate", has_raw=False, has_ir=False),
            _entry("中断", status="cancelled", has_ir=False),
            _entry("途中", status="running", has_raw=False, has_ir=False),
            _entry("失敗", status="failed", has_ir=False),
            _entry("未対応", issue="読めない形式です。"),
        )
    )
    for index, status in enumerate(("完了", "中断", "途中状態", "失敗", "読込不可")):
        dialog.table.setCurrentCell(index, 0)
        assert dialog.table.item(index, 3).text() == status
        assert dialog.pin_button.isEnabled() == (index in (1, 3))
        assert dialog.open_button.isEnabled() == (index != 4)
    assert "読めない形式" in dialog.message.text()
    assert dialog.message.textFormat() == Qt.TextFormat.PlainText


def test_long_paths_and_help_remain_accessible_in_narrow_dialog(qapp, dialog):
    entry = _entry("x" * 200 + "<a>")
    dialog.show_history(_report(entry))
    dialog.pin_button.click()
    dialog.resize(650, 440)
    qapp.processEvents()
    assert dialog.minimumSizeHint().width() < 650
    assert dialog.path.text() == dialog.pin.text() == entry["path"]
    assert "&lt;a&gt;" in dialog.table.item(0, 0).toolTip()
    assert dialog.table.accessibleName() and dialog.search.accessibleName()
    assert help_topic(dialog.search) == "history"
    dialog.table.setFocus()
    QTest.keyClick(dialog.table, Qt.Key.Key_F1)
    qapp.processEvents()
    guide = dialog.findChild(GuideDialog)
    assert guide.isVisible() and "測定履歴" in guide.body.toPlainText()
    QTest.keyClick(guide, Qt.Key.Key_Escape)
    qapp.processEvents()
    assert dialog.isVisible()
