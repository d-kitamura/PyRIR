"""設定変更時の録音時間と周波数の模式図。"""

import math

import pytest

from pyrir.config import MeasurementConfig
from pyrir.gui.overview import MeasurementOverview


def test_overview_uses_sample_counts_and_log_frequency(qapp):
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
        )
    )
    # 前無音・スイープ・後無音は 1, 3, 0 標本。周波数比が10倍の3区間は等幅。
    assert overview.time_bar._span == (0.25, 1.0)
    assert overview.band_bar._span == pytest.approx((1 / 3, 2 / 3))
    description = overview.accessibleDescription()
    assert "スイープ 0.0625 ms" in description
    assert "再生後の録音 0 秒" in description
    assert "10～10000 Hz" in description
    assert "平坦帯域 100～1000 Hz" in description


def test_overview_clears_both_bars_and_recovers(qapp):
    overview = MeasurementOverview()
    overview.set_config(MeasurementConfig())
    overview.set_config(None)
    assert not overview.accessibleDescription()
    for label in (overview.time_label, overview.band_label):
        assert not label.text()
    for bar in (overview.time_bar, overview.band_bar):
        assert bar.isHidden() and bar._span is None
    overview.set_config(MeasurementConfig(pre_silence_s=0, post_silence_s=0))
    assert not overview.time_bar.isHidden()
    assert not overview.band_bar.isHidden()
    assert overview.time_bar._span == (0.0, 1.0)


def test_overview_preserves_nearby_edges_and_reflows(qapp):
    overview = MeasurementOverview()
    # 隣接した浮動小数点数では端点の対数を直接引くと0になり得る。
    low = math.nextafter(20.0, math.inf)
    high = math.nextafter(low, math.inf)
    stop = math.nextafter(high, math.inf)
    overview.set_config(
        MeasurementConfig(passband_start_hz=low, passband_stop_hz=high, stop_frequency_hz=stop)
    )
    assert overview.band_bar._span == pytest.approx((1 / 3, 2 / 3))
    assert f"{low}～{high} Hz" in overview.band_label.text()
    overview.setFixedWidth(420)
    overview.show()
    qapp.processEvents()
    try:
        for label in (overview.time_label, overview.band_label):
            assert label.height() >= label.heightForWidth(label.width())
        # 色を固定せず、現在のテーマで中央が塗られ、両端は斜線になることを確かめる。
        pixels = overview.band_bar.grab().toImage()
        width, y = pixels.width(), pixels.height() // 2
        center = pixels.pixelColor(width // 2, y)
        for x in (width // 6, 5 * width // 6):
            assert any(pixels.pixelColor(x + dx, y) != center for dx in range(10))
    finally:
        overview.close()
