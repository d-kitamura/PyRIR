"""機器を開かずに、レベルモニターの表示、操作と停止後の集計を確かめる。"""

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QPushButton

from pyrir.gui.common import help_topic
from pyrir.gui.monitor import MonitorPanel


@pytest.fixture
def panel(qapp):
    widget = MonitorPanel()
    widget.resize(670, 410)
    widget.show()
    qapp.processEvents()
    try:
        yield widget
    finally:
        widget.close()


def _levels(peak=None, rms=None, *, maximum=None, count=0):
    return {
        "state": "zero" if peak is None else "finite",
        "peak_dbfs": peak,
        "rms_dbfs": rms,
        "max_peak_dbfs": maximum if maximum is not None else peak,
        "clip_count": count,
    }


def test_explicit_controls_and_help(panel):
    requests = []
    panel.start_requested.connect(requests.append)
    panel.stop_requested.connect(lambda: requests.append("stop"))
    assert panel.input.peak.text() == panel.output.rms.text() == "未取得"
    assert not panel.stop.isEnabled()
    assert help_topic(panel.silent) == "monitor"
    assert help_topic(panel.repeat) == "monitor-repeat" and "音が出ます" in panel.repeat.text()
    assert help_topic(panel.stop) == "monitor-stop"
    assert any(help_topic(b) == "p56" for b in panel.findChildren(QPushButton))
    assert requests == []

    QTest.keyClick(panel.silent, Qt.Key.Key_Space)
    panel.begin(False)
    assert "無音" in panel.status.text()
    assert panel.stop.isEnabled()
    panel.repeat.click()
    panel.stop.click()
    panel.stopping()
    panel.stop.click()
    panel.repeat.click()
    panel.silent.click()
    assert requests == [False, "stop"]
    panel.finish()
    panel.repeat.click()
    assert requests == [False, "stop", True]


def test_zero_is_distinct_from_missing_and_does_not_clear_peaks(panel):
    panel.begin(True)
    missing = {**_levels(), "state": "missing"}
    panel.update_levels({"input": missing, "output": missing})
    assert panel.input.peak.text() == panel.output.rms.text() == "未取得"
    assert "準備中" in panel.state.text()
    assert "未取得" in panel.output.clipping.text()

    panel.update_levels({"input": _levels(-11, -15), "output": _levels(-20, -23)})
    assert panel.state.text() == "動作中"
    assert panel.input.peak.text() == "-11.0 dBFS" and panel.output.rms.text() == "-23.0 dBFS"
    # 表示の間に候補が発生し、次の窓が無音でも開始以来の最大値と累計を示す。
    event = {"input": _levels(maximum=0, count=3), "output": _levels(maximum=-20)}
    panel.update_levels(event)
    assert panel.input.peak.text() == panel.output.rms.text() == "無音"
    assert "0.0 dBFS" in panel.input.maximum.text() and "-20.0 dBFS" in panel.output.maximum.text()
    assert "注意" in panel.input.clipping.text() and "3 標本" in panel.input.clipping.text()
    assert "注意" not in panel.output.clipping.text() and "0 標本" in panel.output.clipping.text()
    assert panel.warning.isVisible() and "入力ゲイン" in panel.warning.text()
    assert "出力レベル" not in panel.warning.text()
    assert panel.input.peak_bar.level_dbfs is None and panel.output.rms_bar.level_dbfs is None

    panel.stopping()
    panel.update_levels({"input": _levels(-6, -9), "output": _levels(-20, -23)})
    assert panel.input.peak.text() == panel.output.rms.text() == "停止中"
    # 最後の100 ms未満の集計も、終了通知から反映する。
    panel.finish({**event, "output": _levels(0, -6, count=1)})
    assert "最後の表示更新" not in panel.status.text()
    assert panel.output.peak.text() == "停止中" and "1 標本" in panel.output.clipping.text()
    assert "3 標本" in panel.input.clipping.text()
    assert "入力ゲインと測定信号の出力レベル" in panel.warning.text()
    panel.begin(False)
    assert "未取得" in panel.output.maximum.text() and "未取得" in panel.input.clipping.text()
    assert not panel.input.clipping.property("attention")
    assert not panel.warning.isVisible()


def test_error_and_settings_change(panel):
    panel.begin(False)
    event = {"input": _levels(-0.01, -3, count=2), "output": _levels()}
    panel.update_levels(event)
    assert "無音" in panel.output.maximum.text()
    panel.finish(error="中断　<機器名>")
    panel.update_levels(event)
    assert panel.status.textFormat() == Qt.TextFormat.PlainText
    assert "<機器名>" in panel.status.text()
    assert "最大ピークとクリップ候補は最後の表示更新まで" in panel.status.text()
    assert panel.input.peak.text() == "停止中" and panel.input.peak_bar.level_dbfs is None
    assert "2 標本" in panel.input.clipping.text()
    panel.reset()
    assert panel.input.peak.text() == "未取得" and "未取得" in panel.input.clipping.text()


def test_display_reset_cannot_erase_peaks_while_monitoring(panel):
    starts = []
    panel.start_requested.connect(starts.append)
    panel.begin(False)
    event = {"input": _levels(-10, -15, maximum=0, count=2), "output": _levels()}
    panel.update_levels(event)
    assert not panel.clear_display.isEnabled()
    panel.clear_display.click()
    assert panel.input.peak_bar.maximum_dbfs == 0
    panel.stopping()
    assert not panel.clear_display.isEnabled()
    panel.finish(event)
    assert "2 標本" in panel.input.clipping.text() and panel.clear_display.isEnabled()
    panel.clear_display.click()
    assert panel.input.peak_bar.maximum_dbfs is None
    assert "未取得" in panel.input.clipping.text()
    assert not panel.clear_display.isEnabled() and not starts


def test_dbfs_bars_share_the_scale_without_limiting_the_numbers(panel, qapp):
    panel.begin(True)
    # -36 dBFSは棒の中央。範囲を超える値は棒だけが端で止まる。
    panel.update_levels({"input": _levels(-36, -82), "output": _levels(1.5, -36, count=1)})
    qapp.processEvents()
    assert panel.input.rms.text() == "-82.0 dBFS" and panel.output.peak.text() == "1.5 dBFS"
    for bar, expected in (
        (panel.input.peak_bar, (True, False)),
        (panel.input.rms_bar, (False, False)),
        (panel.output.peak_bar, (True, True)),
        (panel.output.rms_bar, (True, False)),
    ):
        image = bar.grab().toImage()
        # OSの配色を使い、12 dB刻みの区切り線と重ならない場所で検査する。
        for fraction, filled in zip((0.25, 0.75), expected, strict=True):
            color = image.pixelColor(int(image.width() * fraction), image.height() // 2)
            assert (color != bar.palette().alternateBase().color()) == filled


def test_peak_marker_survives_stop_and_clears_on_restart(panel):
    # -18 dBFS は左から3/4の場所。-72 dBFS未満の信号では目印を描かない。
    bar = panel.input.peak_bar

    def marker_visible():
        image = bar.grab().toImage()
        color = image.pixelColor(round(image.width() * 0.75), image.height() // 2)
        return color == bar.palette().text().color()

    panel.begin(False)
    panel.update_levels({"input": _levels(-45, -48, maximum=-18), "output": _levels()})
    assert marker_visible()
    panel.finish()
    assert marker_visible() and panel.input.peak.text() == "停止中"
    panel.begin(False)
    assert not marker_visible()
    before = bar.grab().toImage()
    panel.update_levels({"input": _levels(-90, -95), "output": _levels()})
    assert bar.grab().toImage() == before and "-90.0 dBFS" in panel.input.maximum.text()
