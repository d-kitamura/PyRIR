"""設定変更時の録音時間の模式図と平坦帯域の数値。"""

import math
import sys
from unittest.mock import Mock

from pyrir.config import MeasurementConfig
from pyrir.gui.overview import MeasurementOverview


def test_overview_uses_sample_counts_and_shows_only_passband_frequencies(qapp):
    overview = MeasurementOverview()
    overview.set_config(
        MeasurementConfig(
            start_frequency_hz=10,
            passband_start_hz=100,
            passband_stop_hz=1000,
            stop_frequency_hz=10000,
            pre_silence_s=0.75 / 48000,
            sweep_duration_s=3.25 / 48000,
            post_silence_s=0.49 / 48000,
            fade_in_s=0,
            fade_out_s=0,
        ),
        repetitions=5,
    )
    # 前無音・スイープ・後無音は 1, 3, 0 標本。
    assert overview.time_bar._span == (0.25, 1.0)
    assert overview.time_bar.total_seconds == 5 * 4 / 48000
    assert overview.band_label.text() == "平坦帯域 100～1000 Hz"
    description = overview.accessibleDescription()
    assert "スイープ 0.0625 ms" in description
    assert "再生後の録音 0 秒" in description
    assert "10～10000 Hz" not in description
    assert "平坦帯域 100～1000 Hz" in description


def test_overview_clears_timeline_and_passband_and_recovers(qapp):
    overview = MeasurementOverview()
    overview.set_config(MeasurementConfig())
    overview.set_config(None)
    assert not overview.accessibleDescription()
    assert not overview.band_label.text()
    assert overview.band_label.isHidden()
    assert overview.time_bar.isHidden() and overview.time_bar._span is None
    overview.set_config(MeasurementConfig(pre_silence_s=0, post_silence_s=0))
    assert not overview.time_bar.isHidden()
    assert not overview.band_label.isHidden()
    assert overview.band_label.text() == "平坦帯域 25～18000 Hz"
    assert overview.layout().count() == 2  # 録音時間の図と平坦帯域の数値のみ。
    assert overview.time_bar._span == (0.0, 1.0)
    assert overview.time_bar.repetitions == 1


def test_overview_draws_each_sweep_and_labels_total_recording_time(qapp):
    overview = MeasurementOverview()
    overview.setFixedWidth(750)
    overview.set_config(MeasurementConfig(sweep_duration_s=5), repetitions=5)
    assert "5回、合計 50 秒" in overview.accessibleDescription()
    overview.show()
    qapp.processEvents()
    try:
        timeline = overview.time_bar
        pixels = timeline.grab().toImage()
        y = round(2 * pixels.devicePixelRatio())
        # 1秒の無音、5秒のスイープ、4秒の録音を5回描く。番号にかからない上端を調べる。
        for i in range(5):
            for second in (0.5, 3, 8):
                x = round((i * 10 + second) / 50 * pixels.width())
                filled = all(
                    pixels.pixelColor(x + dx, y) == timeline.palette().highlight().color()
                    for dx in range(-3, 4)
                )
                assert filled == (second == 3)
        _assert_ruler(timeline, "50 秒")

        # 端数があるときは丸い目盛りより右端の正確な合計秒数を優先する。
        overview.set_config(MeasurementConfig(sweep_duration_s=5.25), repetitions=7)
        _assert_ruler(timeline, "71.75 秒")
    finally:
        overview.close()


def _assert_ruler(timeline, expected_end):
    painter = Mock()
    timeline._draw_ruler(painter, top=25)
    labels = sorted(call.args for call in painter.drawText.call_args_list)
    assert labels[0][0] == 0 and labels[0][2] == "0 秒"
    assert labels[-1][2] == expected_end
    advance = timeline.fontMetrics().horizontalAdvance
    assert labels[-1][0] + advance(expected_end) == timeline.width()
    assert len(labels) > 2
    for (left, _, text), (right, _, _) in zip(labels, labels[1:], strict=False):
        assert left + advance(text) < right


def test_overview_invalid_repetitions_hide_only_timeline_and_large_count_is_bounded(qapp):
    overview = MeasurementOverview()
    config = MeasurementConfig(sweep_duration_s=5)
    overview.set_config(config, repetitions=5)
    overview.set_config(config, repetitions=None)
    assert overview.time_bar.isHidden()
    assert not overview.time_bar.accessibleDescription()
    assert "合計" not in overview.accessibleDescription()
    assert not overview.band_label.isHidden()
    assert "平坦帯域" in overview.accessibleDescription()

    overview.set_config(config, repetitions=sys.maxsize)
    assert not overview.time_bar.isHidden()
    assert overview.time_bar.total_seconds == float(sys.maxsize * 10)
    assert not overview.time_bar.grab().isNull()


def test_overview_preserves_nearby_edges_and_reflows(qapp):
    overview = MeasurementOverview()
    # 隣接した浮動小数点数でも、両端で異なる値を表示する。
    low = math.nextafter(20.0, math.inf)
    high = math.nextafter(low, math.inf)
    stop = math.nextafter(high, math.inf)
    overview.set_config(
        MeasurementConfig(passband_start_hz=low, passband_stop_hz=high, stop_frequency_hz=stop)
    )
    assert overview.band_label.text() == f"平坦帯域 {low}～{high} Hz"
    overview.setFixedWidth(420)
    overview.show()
    qapp.processEvents()
    try:
        label = overview.band_label
        assert label.height() >= label.heightForWidth(label.width())
    finally:
        overview.close()
