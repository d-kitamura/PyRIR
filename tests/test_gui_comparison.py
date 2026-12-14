"""2件の測定条件・品質表示。実際の録再や再解析を行わない。"""

from copy import deepcopy
from dataclasses import replace

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest

from pyrir.gui._comparison import ComparisonPanel
from pyrir.gui.common import help_topic
from pyrir.gui.results_data import read_result
from tests.test_measurement import _capture_delayed, _install_capture, _run
from tests.test_measurement import apparatus as apparatus
from tests.test_measurement import saved_calibration as saved_calibration


@pytest.fixture
def panel(qapp):
    widget = ComparisonPanel()
    yield widget
    widget.close()
    widget.deleteLater()


def _visible(panel):
    table = panel.table
    return {
        table.item(i, 0).text(): tuple(table.item(i, j).text() for j in (1, 2, 3))
        for i in range(table.rowCount())
        if not table.isRowHidden(i)
    }


def test_conditions_filter_and_keyboard_access_to_full_cell(
    panel, qapp, tmp_path, apparatus, monkeypatch
):
    _install_capture(monkeypatch)
    a = read_result(_run(tmp_path / "測定1", apparatus, setup={"placement": "正面"}).path)
    b = read_result(_run(tmp_path / "測定2", apparatus, setup={"placement": "側面"}).path)
    a["path"] = "測定/<img src='missing.png'>/" + "a" * 250
    b["document"]["setup"]["input_gain"] = "2 dB"
    before = deepcopy((a, b))
    panel.show_pair(a, b)
    panel.resize(540, 225)
    panel.show()
    qapp.processEvents()
    assert panel.minimumSizeHint().width() < 540
    # 集計行を置かず、表の下の同じ行でセルの全文と絞り込みを操作できる。
    table_area = panel.table.geometry()
    assert table_area.top() == panel.layout().contentsMargins().top()
    assert table_area.bottom() < panel.filter.y()
    assert panel.value.geometry().right() < panel.filter.x()
    assert (
        panel.value.y() <= panel.filter.geometry().center().y() <= panel.value.geometry().bottom()
    )
    assert help_topic(panel.table) == "compare-conditions"
    assert help_topic(panel.filter) == "compare-filter"
    assert help_topic(panel.value) == "compare-value"
    assert panel.value.isReadOnly() and panel.value.text() == a["path"]
    assert "<img" not in panel.table.currentItem().toolTip()
    QTest.keyClick(panel.table, Qt.Key.Key_Right)
    assert panel.value.text() == b["path"]
    assert _visible(panel)["サンプルレート"] == ("1024 Hz", "1024 Hz", "同じ")
    QTest.keyClick(panel.filter, Qt.Key.Key_Space)
    rows = _visible(panel)
    assert rows == {
        "保存先": (a["path"], b["path"], "—"),
        "音響配置メモ": ("正面", "側面", "異なる"),
        "入力ゲインのメモ": ("記録なし", "2 dB", "不明"),
    }
    # 一覧の末尾にある差を選び、全件表示に戻しても選択セルを見失わない。
    table = panel.table
    table.setCurrentCell(table.rowCount() - 1, 2)
    assert panel.value.text() == "2 dB"
    panel.filter.click()
    qapp.processEvents()
    assert table.geometry() == table_area
    assert table.viewport().rect().intersects(table.visualItemRect(table.currentItem()))
    assert panel.value.text() == "2 dB"
    panel.filter.click()
    assert (a, b) == before

    # 表示の違いがない組に切り替えたら絞り込みも前のセルも引き継がない。
    b["document"]["setup"] = {"placement": "正面"}
    panel.show_pair(b, a)
    assert not panel.filter.isChecked() and not panel.filter.isEnabled()
    assert "サンプルレート" in _visible(panel)
    assert panel.value.text() == b["path"]
    panel.clear()
    assert not panel.value.text() and not _visible(panel) and not panel.filter.isEnabled()


def test_missing_record_and_zero_are_not_treated_as_the_same_level(
    panel, tmp_path, apparatus, monkeypatch
):
    _install_capture(monkeypatch)
    a = read_result(_run(tmp_path / "A", apparatus).path)
    b = read_result(_run(tmp_path / "B", apparatus).path)
    # 旧版で存在しない記録や中断した録音の表示を、読戻し後の形式で再現する。
    for report in (a, b):
        doc = report["document"]
        doc.pop("quality_diagnostics")
        doc.pop("calibration_selection")
        doc.pop("delay_analysis")
    a["document"]["levels"]["input"] = {"state": "nonfinite"}
    a["document"]["status"] = "cancelled"
    a["document"]["acquisition_status"] = "invalid"
    b["document"]["levels"]["input"] = {"state": "zero"}
    panel.show_pair(a, b)
    panel.filter.click()
    rows = _visible(panel)
    assert rows["実行状態"] == ("中断", "完了", "異なる")
    assert rows["録音"] == ("無効", "有効", "異なる")
    assert rows["録音のピーク"] == ("無効な値あり（NaN・∞）", "無音（全ゼロ）　−∞ dBFS", "不明")
    assert rows["録音のRMS"] == rows["録音のピーク"]
    assert rows["クリップ候補"] == ("記録なし", "記録なし", "不明")
    assert rows["I/O遅延（保存時）"] == rows["クリップ候補"]


def test_optional_setup_preserves_distinct_automatic_connection_ids(
    panel, tmp_path, apparatus, monkeypatch
):
    _install_capture(monkeypatch)
    a = read_result(_run(tmp_path / "A", apparatus).path)
    b = read_result(_run(tmp_path / "B", apparatus).path)
    for report, suffix in ((a, "a"), (b, "b")):
        report["document"]["setup"] = {
            "connection_id": "未記録・自動識別 " + suffix * 32,
            "driver_version": "未記録",
        }
    panel.show_pair(a, b)
    panel.filter.click()
    rows = _visible(panel)
    assert rows["今回の接続名"] == (
        "測定時の接続のみ（自動識別） " + "a" * 32,
        "測定時の接続のみ（自動識別） " + "b" * 32,
        "異なる",
    )
    assert rows["ドライバのバージョン"] == ("未記録", "未記録", "不明")


def test_saved_delay_keeps_path_notice_and_distinguishes_level_check(
    panel, tmp_path, apparatus, monkeypatch, saved_calibration
):
    _, selected, setup = saved_calibration
    _capture_delayed(monkeypatch, 8)
    measured = _run(
        tmp_path / "測定",
        apparatus,
        calibration_selection=selected,
        setup=replace(setup, input_mode="microphone").to_dict(),
    )
    level = _run(tmp_path / "確認", apparatus, mode="level_check")
    panel.show_pair(read_result(measured.path), read_result(level.path))
    rows = _visible(panel)
    assert rows["種類"] == ("音響測定", "レベル確認", "異なる")
    assert rows["全長IR"] == ("保存済み", "保存なし", "異なる")
    assert "I/O遅延測定の参照元" in rows
    reference = measured.delay_analysis["reference"]["delay_s"] * 1000
    assert rows["I/O遅延（保存時）"] == (
        f"暫定補正　{reference:.6f} ms　I/O遅延測定時と経路の記録が異なります",
        "対象外",
        "異なる",
    )
