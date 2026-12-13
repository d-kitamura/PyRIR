"""暗騒音の変動に対して、各回帰の成立と、推定できた値の正しさを別々に検査する。"""

import numpy as np
import pytest
from scipy.signal import butter, sosfilt

from pyrir._decay_fit import fit_decay
from pyrir._decay_noise import estimate_noise

_RATE = 16_000


@pytest.mark.parametrize(
    "snr_db, expected", [(38, ()), (56, (20,)), (78, (20, 30)), (90, (20, 30, 60))]
)
def test_noise_step_allows_only_the_supported_ranges(snr_db, expected):
    # 1秒に60 dB減衰する単一指数のパワー。3.3秒後に雑音だけ6 dB上げる。
    t = np.arange(_RATE * 5) / _RATE
    power = 10.0 ** (-6 * t) + 10.0 ** ((-snr_db + 6 * (t >= 3.3)) / 10)
    power.flags.writeable = False
    estimate = estimate_noise(power, _RATE, 1000, 705)
    assert estimate.window.upper_db > 5.5
    curve = fit_decay(power, _RATE, 705, estimate)
    assert curve.corrected
    assert tuple(f.width_db for f in curve.fits if f.time_s is not None) == expected
    for fit in curve.fits:
        if fit.width_db in expected:
            assert fit.time_s == pytest.approx(1, abs=0.005)
            assert 0 <= fit.noise_change_pct <= 5
            assert 0 <= fit.tail_change_pct <= 5
            assert any("雑音が変動" in note for note in fit.warnings)
        else:
            assert fit.reason and fit.time_s is None and fit.slope_db_s is None
    if snr_db == 78:
        # ±1 dBだけなら成立しうる。観測された約+6 dBの変化にも耐える必要がある。
        assert "雑音の見積もり" in curve.fits[2].reason
    # 開始位置の感度検査でも、本計算なら保留する値を復活させない。
    shifted = fit_decay(power, _RATE, 705, estimate, check_noise=False)
    assert shifted.fits == curve.fits


def test_faint_slow_decay_can_pass_noise_trials_but_fails_the_full_observation_check():
    # 初めの響きは0.2秒、−40 dBからの弱い響きは4秒。記録は0.8秒しかない。
    t = np.arange(12_800) / _RATE
    power = 10.0 ** (-30 * t) + 10.0 ** (-4 - 1.5 * t)
    estimate = estimate_noise(power, _RATE, 1000, 705)
    t20 = fit_decay(power, _RATE, 705, estimate).fits[0]
    assert t20.time_s is None and "末尾まで" in t20.reason
    assert t20.noise_change_pct < 2 and t20.tail_change_pct > 8


def test_low_band_with_a_faint_tail_and_rising_background():
    # 主な減衰は0.3秒。弱い響きが残り、雑音は2秒以降に合計8 dB上昇する。
    t = np.arange(5 * _RATE) / _RATE
    background_db = -78 + np.maximum(t - 2, 0) * 8 / 3
    power = 10.0 ** (-20 * t) + 10.0 ** (-6.3 - t) + 10.0 ** (background_db / 10)
    estimate = estimate_noise(power, _RATE, 125, 88)
    assert estimate.window.stop_s - estimate.window.start_s >= 90 / 88
    t20, t30, t60 = fit_decay(power, _RATE, 88, estimate).fits
    assert t20.time_s == pytest.approx(0.3, abs=0.001)
    assert t30.time_s == pytest.approx(0.3, abs=0.001)
    assert t20.warnings and t30.warnings
    assert t60.time_s is None and t60.reason


def test_quiet_tail_does_not_hide_a_louder_interval_immediately_after_crossing():
    # 雑音推定の3区間はどれも静かだが、交点直後の75 msだけ雑音が強い。
    t = np.arange(5 * _RATE) / _RATE
    burst = (t >= 40 / 60 + 0.005) & (t < 40 / 60 + 0.08)
    power = 10.0 ** (-6 * t) + 1e-4 * (1 + 4 * burst)
    estimate = estimate_noise(power, _RATE, 1000, 705)
    assert estimate.window.stop_s == 5
    assert estimate.window.upper_db > 3
    assert estimate.noise_power == pytest.approx(1e-4, rel=0.01)
    t20 = fit_decay(power, _RATE, 705, estimate).fits[0]
    assert t20.time_s is None and t20.tail_change_pct > 5


def test_unstable_t20_does_not_automatically_rule_out_t30():
    # 検証報告「弱い尾と上昇」の2件目。−25 dB付近の段差の影響で、
    # 終端の扱いを変えたときにT20の方がT30より大きく動いた実例を固定する。
    rate = 8000
    t = np.arange(5 * rate) / rate
    rng = np.random.default_rng(np.random.SeedSequence([20261213, 83, 0], spawn_key=(0, 1)))
    noise_db = -78 + np.interp(t, [2, 5], [0, 8])
    noise = 10.0 ** (noise_db / 20) * rng.standard_normal(t.size)
    signal = np.sqrt(10.0 ** (-20 * t) + 10.0 ** (-6.3 - t)) * rng.standard_normal(t.size)
    center = 1000 * 10.0**-0.9
    edges = center * 10.0 ** np.array([-0.15, 0.15])
    width = edges[1] - edges[0]
    sos = butter(3, edges, btype="bandpass", fs=rate, output="sos")
    power = sosfilt(sos, signal + noise) ** 2
    estimate = estimate_noise(power, rate, center, width)
    t20, t30, t60 = fit_decay(power, rate, width, estimate).fits
    assert t20.time_s is None and t20.tail_change_pct > 9
    assert t30.time_s == pytest.approx(0.32988, abs=0.001)  # 無雑音の同じ実現を別経路で回帰
    assert t30.tail_change_pct < 1 and t30.warnings
    assert t60.time_s is None
