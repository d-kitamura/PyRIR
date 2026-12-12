"""常設する測定履歴の一覧・絞り込み・チェック順と詳細の対象。"""

from datetime import datetime

import pytest
from PySide6.QtCore import QEvent, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QFileDialog, QPushButton

from pyrir.gui.common import help_topic, install_theme
from pyrir.gui.guide import GuideDialog
from pyrir.gui.history import HistoryPanel, series_style
from pyrir.gui.history_data import history_entry
from pyrir.gui.results_data import read_result
from tests.test_measurement import _install_capture, _run
from tests.test_measurement import apparatus as apparatus


@pytest.fixture
def panel(qapp):
    install_theme(qapp)
    view = HistoryPanel()
    view.resize(220, 680)
    view.show()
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
        "repetitions": 1,
        "has_raw": True,
        "has_ir": True,
        "issue": "",
        **changes,
    }


def _report(*entries, notice="", focus_path=None):
    return {"path": "/測定", "entries": list(entries), "notice": notice, "focus_path": focus_path}


def _click(panel, row, col):
    table = panel.table
    cell = table.visualItemRect(table.item(row, col))
    QTest.mouseClick(table.viewport(), Qt.MouseButton.LeftButton, pos=cell.center())


def test_explicit_scan_keeps_last_selection_if_refresh_fails(panel, monkeypatch):
    requests = []
    panel.scan_requested.connect(requests.append)
    assert not panel.refresh_button.isEnabled()
    assert "フォルダを開く" in panel.empty.text()
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *_: "")
    panel.choose_button.click()
    assert not requests
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *_: "/測定")
    panel.choose_button.click()
    assert "確認しています" in panel.message.text()
    panel.refresh_button.click()
    panel.choose_button.click()
    assert requests == ["/測定"]
    row = _entry("測定")
    panel.show_history(_report(row, notice="一部だけを表示しています。"))
    assert "一部だけ" in panel.message.text() and panel.checked_rows() == [row]
    panel.refresh_button.click()
    assert requests == ["/測定", "/測定"]
    assert not panel.table.isEnabled() and not panel.clear_button.isEnabled()
    # OSのフォントとボタンの余白で必要幅は変わる。長いエラー詳細が
    # 同じ操作に対する短い案内よりも履歴の幅を広げないことを調べる。
    panel.scan_failed("読込失敗")
    hint_width = panel.minimumSizeHint().width()
    panel.refresh_button.click()
    error = "読込失敗 <x>" + "a" * 1000
    panel.scan_failed(error)
    assert panel.refresh_button.isEnabled() and panel.checked_rows() == [row]
    assert panel.message.accessibleDescription() == error
    assert panel.minimumSizeHint().width() == hint_width
    panel.show_history(_report())
    assert "ありません" in panel.empty.text() and not panel.checked_rows()


def test_first_waveform_then_unlimited_checks_in_click_order(panel):
    rows = [_entry(f"測定{i}") for i in range(30)]
    changes = []
    panel.selection_changed.connect(lambda selected, current: changes.append((selected, current)))
    panel.show_history(_report(*rows))
    assert changes == [([rows[0]], rows[0])]
    _click(panel, 2, 0)
    _click(panel, 1, 0)
    assert changes[-1] == ([rows[0], rows[2], rows[1]], rows[1])
    assert "詳細 C" in panel.count.text()
    _click(panel, 2, 1)
    assert changes[-1] == ([rows[0], rows[2], rows[1]], rows[2])
    assert "詳細 B" in panel.count.text()
    _click(panel, 0, 0)
    assert changes[-1] == ([rows[2], rows[1]], rows[2])
    _click(panel, 0, 1)
    assert changes[-1] == ([rows[0]], rows[0])
    for row in range(1, len(rows)):
        panel.table.item(row, 0).setCheckState(Qt.CheckState.Checked)
        assert not panel.table.item(row, 1).icon().isNull()
    assert changes[-1] == (rows, rows[-1])
    assert panel.table.rowCount() == 30 and "詳細 AD" in panel.count.text()
    assert [series_style(i)[0] for i in (0, 1, 25, 26, 27)] == ["A", "B", "Z", "AA", "AB"]
    assert len({series_style(i)[1] for i in range(3)}) == 3
    panel.clear_button.click()
    assert changes[-1] == ([], None) and not panel.clear_button.isEnabled()
    assert all(panel.table.item(i, 1).icon().isNull() for i in range(len(rows)))


def test_search_and_keyboard_do_not_drop_hidden_checks(qapp, panel):
    a = _entry("音響Ａ", warning_count=2, repetitions=5)
    b = _entry("音響Ｂ")
    panel.show_history(_report(a, b))
    item = panel.table.item(0, 1)
    date = datetime.fromisoformat(a["created_at"]).astimezone().strftime("%Y-%m-%d %H:%M:%S")
    assert date in item.toolTip() and "通知あり 2 件" in item.toolTip()
    assert "5回平均" in item.text() and panel.table.rowCount() == 2
    QTest.keyClick(panel, Qt.Key.Key_F, Qt.KeyboardModifier.ControlModifier)
    qapp.processEvents()
    assert panel.search.hasFocus()
    panel.search.setText("見つからない")
    assert "一致" in panel.empty.text() and panel.checked_rows() == [a]
    panel.search.setText("音響b　完了")
    assert panel.table.isRowHidden(0) and not panel.table.isRowHidden(1)
    QTest.keyClick(panel.search, Qt.Key.Key_Return)
    assert panel.table.hasFocus() and panel.table.currentRow() == 1
    QTest.keyClick(panel.table, Qt.Key.Key_Space)
    assert panel.checked_rows() == [a, b] and panel.current_entry() == b
    QTest.keyClick(panel.table, Qt.Key.Key_Space)
    assert panel.checked_rows() == [a] and panel.current_entry() == a
    QTest.keyClick(panel.table, Qt.Key.Key_Return)
    assert panel.checked_rows() == [b] and panel.current_entry() == b


def test_refresh_matches_path_and_id_and_explicit_folder_focus(panel):
    a, b, c = (_entry(name) for name in ("中央", "左", "右"))
    panel.show_history(_report(a, b, c, focus_path=b["path"]))
    assert panel.checked_rows() == [b]
    _click(panel, 2, 0)
    _click(panel, 1, 1)
    panel.search.setText("左")
    panel.show_history(_report(c, b, a))
    assert panel.checked_rows() == [b, c] and panel.current_entry() == b
    assert panel.search.text() == "左"
    panel.show_history(_report(c, {**b, "session_id": "別の測定"}, a))
    assert panel.checked_rows() == [c] and panel.current_entry() == c
    panel.show_history(_report(c, a, focus_path=b["path"]))
    assert not panel.search.text() and not panel.checked_rows()
    assert "開けません" in panel.message.text()
    panel.show_history({"path": "/別の場所", "entries": [a]})
    assert panel.checked_rows() == [a]
    panel.clear_button.click()
    panel.show_history({"path": "/別の場所", "entries": [a, b]})
    assert not panel.checked_rows()


def test_same_measurement_cannot_be_checked_twice(panel):
    first, copy = _entry("基準"), _entry("複製", session_id="基準")
    panel.show_history(_report(first, copy))
    _click(panel, 1, 0)
    assert panel.checked_rows() == [first] and "同じ測定" in panel.message.text()
    assert panel.table.item(1, 0).checkState() == Qt.CheckState.Unchecked
    _click(panel, 1, 1)
    assert panel.checked_rows() == [copy]


def test_opened_and_just_measured_sessions_share_the_same_list(
    panel, monkeypatch, tmp_path, apparatus
):
    _install_capture(monkeypatch)
    first = read_result(_run(tmp_path / "音響Ａ", apparatus, wav=False).path)
    second = read_result(_run(tmp_path / "音響Ｂ", apparatus, wav=False).path)
    changes = []
    panel.selection_changed.connect(lambda selected, current: changes.append((selected, current)))
    for report in (first, second, first):
        panel.add_result(report)
    assert panel.table.rowCount() == 2 and len(changes) == 3
    assert panel.table.item(0, 1).text().startswith("音響Ｂ\n")
    row = history_entry(first["path"], first["document"])
    assert changes[-1] == ([row], row)
    panel.add_result({**second, "path": str(tmp_path / "別室" / "音響Ｂ")})
    assert panel.table.rowCount() == 1


def test_calibration_incomplete_and_unreadable_indexes(panel):
    calibration = _entry("校正", kind="calibrate", has_raw=False, has_ir=False)
    recording = _entry("中断", status="cancelled", has_ir=False)
    panel.show_history(
        _report(
            calibration,
            recording,
            _entry("途中", status="running", has_raw=False, has_ir=False),
            _entry("失敗", status="failed", has_ir=False),
            _entry("未対応", issue="読めない形式です。"),
        )
    )
    assert panel.checked_rows() == [recording]
    for index, status in enumerate(("完了", "中断", "途中状態", "失敗", "読めない形式")):
        assert status in panel.table.item(index, 1).toolTip()
        checkable = panel.table.item(index, 0).flags() & Qt.ItemFlag.ItemIsUserCheckable
        assert bool(checkable) == (index in (1, 3))
    _click(panel, 0, 0)
    assert panel.current_entry() == calibration
    _click(panel, 1, 0)
    assert panel.checked_rows() == [recording]
    _click(panel, 4, 1)
    assert panel.checked_rows() == [recording]


def test_long_paths_and_help_remain_accessible_in_narrow_panel(qapp, panel):
    panel.show_history(_report(_entry("測定")))
    qapp.processEvents()
    # 短い名前を表示できる最小幅に縮めてから、長いパスとファイル名に入れ替える。
    narrow_width = panel.minimumSizeHint().width()
    panel.resize(narrow_width, 480)
    qapp.processEvents()
    entry = _entry("x" * 200 + "<a>")
    panel.show_history({"path": "/" + "あ" * 200, "entries": [entry]})
    qapp.processEvents()
    assert panel.minimumSizeHint().width() == narrow_width
    assert panel.width() == narrow_width
    assert panel.path.text() != panel.path.accessibleDescription()
    assert "&lt;a&gt;" in panel.table.item(0, 0).toolTip()
    assert panel.table.accessibleName() and panel.search.accessibleName()
    assert (
        help_topic(panel.search) == "history" and help_topic(panel.choose_button) == "open-result"
    )
    button = next(b for b in panel.findChildren(QPushButton) if b.property("helpButton"))
    button.click()
    qapp.processEvents()
    guide = panel.findChild(GuideDialog)
    assert guide.isVisible() and "測定履歴" in guide.body.toPlainText()
    QTest.keyClick(guide, Qt.Key.Key_Escape)
    qapp.processEvents()
    assert panel.isVisible()
