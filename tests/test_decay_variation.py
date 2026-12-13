"""暗騒音の変動に対して、各回帰の成立と、推定できた値の正しさを別々に検査する。"""

import numpy as np
import pytest
from scipy.signal import butter, sosfilt

from pyrir._decay_fit import fit_decay
from pyrir._decay_noise import estimate_noise

_RATE = 16_000


@pytest.mark.parametrize(
    "snr_db, expected", [(38, ()), (56, (20,)), (59, (20, 30)), (78, (20, 30)), (90, (20, 30, 60))]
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
            assert 0 <= fit.endpoint_change_pct <= 5
            assert 0 <= fit.post_change_pct <= 5
            assert any("後半の音の強さ" in note for note in fit.warnings)
        else:
            assert fit.reason and fit.time_s is None and fit.slope_db_s is None
    if snr_db == 56:
        # 実際には雑音だけが増えた例でも、これを響きと仮定すると5%を超える。
        # T30は安全側に保留する。わずかに静かな59 dBの例で採用側も確認する。
        f = curve.fits[1]
        assert "交点より後" in f.reason and 5.1 < f.post_change_pct < 5.2
    if snr_db == 59:
        assert curve.fits[1].post_energy_pct > 10
        assert curve.fits[1].tail_change_pct > 5  # 全長無補正だけでT30を棄却しない
    if snr_db == 78:
        # ±1 dBだけなら成立しうる。観測された約+6 dBの変化にも耐える必要がある。
        assert "雑音の見積もり" in curve.fits[2].reason
    # 開始位置の感度検査でも、本計算なら保留する値を復活させない。
    shifted = fit_decay(power, _RATE, 705, estimate, check_noise=False)
    assert shifted.fits == curve.fits


def test_faint_slow_decay_requires_a_second_trial_for_underestimated_energy():
    # 初めの響きは0.2秒、−40 dBからの弱い響きは4秒。記録は0.8秒しかない。
    t = np.arange(12_800) / _RATE
    power = 10.0 ** (-30 * t) + 10.0 ** (-4 - 1.5 * t)
    estimate = estimate_noise(power, _RATE, 1000, 705)
    t20 = fit_decay(power, _RATE, 705, estimate).fits[0]
    assert t20.time_s is None and "交点より後" in t20.reason
    assert t20.endpoint_change_pct < 1 and t20.post_energy_pct > 10
    assert t20.noise_change_pct < 2 and t20.tail_change_pct > 8
    # 試算量だけなら時間差は約2.9%。2倍の仮定では約6.8%で保留する。
    assert 6.8 < t20.post_change_pct < 6.9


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


def test_small_post_energy_can_change_the_end_of_a_stepped_decay():
    # 検証報告「弱い尾と上昇」の2件目。−25 dB付近の段差の影響で、
    # 末尾を少し変えただけでT20の回帰範囲が動く。T30は独立に判定する。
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
    assert t20.time_s is None and "交点より後" in t20.reason
    assert t20.post_energy_pct < 0.1 and 5.08 < t20.post_change_pct < 5.10
    assert t20.tail_change_pct > 9 and t20.endpoint_change_pct < 0.01
    assert t30.time_s == pytest.approx(0.32988, abs=0.001)  # 無雑音の同じ実現を別経路で回帰
    assert t30.post_change_pct < 0.1
    assert t30.tail_change_pct < 1 and t30.warnings
    assert t60.time_s is None


def test_extending_stationary_background_does_not_disqualify_the_same_decay():
    # 自宅の測定の代わりに既知の期待パワーを使う。交点のそばで雑音を一時的に増やす。
    rate = 48_000
    t = np.arange(5 * rate) / rate
    power = 10.0 ** (-6 * t / 0.396) + 10**-8.45 * np.where((t >= 0.56) & (t < 0.62), 3, 1)
    raw_changes = []
    for end in (1, 2, 2.5, 3, 4, 4.903729):
        data = power[: round(end * rate)]
        estimate = estimate_noise(data, rate, 500, 353)
        fit = fit_decay(data, rate, 353, estimate).fits[2]
        assert fit.time_s == pytest.approx(0.396, abs=2e-5)
        assert fit.endpoint_change_pct < 0.2 and fit.noise_change_pct < 0.2
        assert fit.post_energy_pct < 10 and fit.warnings
        raw_changes.append(fit.tail_change_pct)
    assert raw_changes[0] < 1 and raw_changes[-1] > 1000


@pytest.mark.parametrize("center, bandwidth", [(125, 88), (250, 176)])
def test_only_supported_early_ranges_of_a_second_decay_are_recovered(center, bandwidth):
    # 初期の成分に、初期パワーが40 dB低く、ゆっくり消える成分を加える。
    t = np.arange(5 * _RATE) / _RATE
    clean = 10.0 ** (-6 * t / 0.396) + 10.0 ** (-4 - 6 * t / 1.5)
    data = clean + 10**-8.5
    est = estimate_noise(data, _RATE, center, bandwidth)
    assert est.late_start_s is not None and est.warnings and est.diagnostic is None
    assert est.intersection_s == pytest.approx((85 - 40) * 1.5 / 60, abs=0.02)
    curve = fit_decay(data, _RATE, bandwidth, est)
    # 無雑音の二つの無限等比和から初到達の区間を取り直し、別の回帰実装で比較する。
    energy = sum(
        10.0 ** (level - 6 * t / rt) / (1 - 10.0 ** (-6 / (_RATE * rt)))
        for level, rt in ((0, 0.396), (-4, 1.5))
    )
    db = 10 * np.log10(energy / energy[0])
    for fit in curve.fits[:2]:
        i, j = (np.flatnonzero(db <= -d)[0] for d in (5, 5 + fit.width_db))
        slope, _ = np.polyfit(t[i : j + 1], db[i : j + 1], 1)
        assert fit.time_s == pytest.approx(-60 / slope, abs=1e-4)
        assert fit.post_energy_pct <= 10 and fit.endpoint_change_pct <= 5
    assert curve.fits[2].time_s is None and "推定し直した区間" in curve.fits[2].reason

    # 低域でも、補完に使う後半の短い突出を長い平均区間で隠さない。
    data[round(0.8 * _RATE)] += 0.2
    rejected = estimate_noise(data, _RATE, center, bandwidth)
    assert rejected.reason and rejected.late_start_s is None
    assert all(f.time_s is None for f in fit_decay(data, _RATE, bandwidth, rejected).fits)


def test_sustained_sound_far_beyond_the_crossing_changes_only_deep_fit():
    # 0.4秒の単一指数に、交点の約1.5秒後から0.2秒間、雑音の5倍のパワーを追加。
    # 短区間では雑音込みでも+7.8 dBだが、この成分が反射なら、単一指数の
    # −65 dBに残る量を上回る。T60だけを保留し、早い減衰は利用できる。
    t = np.arange(5 * _RATE) / _RATE
    power = 10.0 ** (-15 * t) + 1e-8
    steady = estimate_noise(power, _RATE, 250, 177)
    assert steady.delayed_energy == 0 and steady.window is None
    assert fit_decay(power, _RATE, 177, steady).fits[2].time_s == pytest.approx(0.4, abs=0.001)
    power[2 * _RATE : 2 * _RATE + _RATE // 5] += 5e-8
    estimate = estimate_noise(power, _RATE, 250, 177)
    assert estimate.window and 9e-9 < estimate.delayed_energy < 1e-8
    t20, t30, t60 = fit_decay(power, _RATE, 177, estimate).fits
    for fit in (t20, t30):
        assert fit.time_s == pytest.approx(0.4, abs=0.001) and fit.warnings
    assert t60.time_s is None and "交点より後" in t60.reason
    assert t60.post_energy_pct > 100 and t60.post_change_pct is None


def test_delayed_energy_uses_one_complete_window_including_the_right_edge():
    from pyrir._decay_noise import _delayed_energy

    # 交点の後、最後の40標本だけが雑音の3倍。刻み5標本から3標本余る。
    power = np.ones(123)
    power[-40:] = 3
    assert _delayed_energy(power, 100, 0.4, 0.1, 1) == pytest.approx(0.8)
    assert _delayed_energy(power, 100, 0.8, 0.1, 1) == 0


def test_delayed_sound_is_measured_above_the_immediately_preceding_background():
    from pyrir._decay_noise import _delayed_energy

    # 雑音だけが5秒で12 dBかけて徐々に増える。0.4秒ずつ隣同士を比べると
    # 差は1 dB未満。開始時との大差を全て遅い反射として扱わない。
    power = 10.0 ** (1.2 * np.arange(500) / 500)
    assert _delayed_energy(power, 100, 0.4, 0.1, 1) == 0
    # 最後の0.4秒に局所的な強まりを追加。既に増えた背景音と区別する。
    power[-40:] += 50
    expected = (power[-40:].mean() - power[-80:-40].mean()) * 0.4
    assert _delayed_energy(power, 100, 0.4, 0.1, 1) == pytest.approx(expected)
