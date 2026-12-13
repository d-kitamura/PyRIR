"""二乗IRで求める交点の検査。積分後の残響時間の精度とは区別する。"""

import math

import numpy as np
import pytest
from scipy.signal import butter, sosfilt

from pyrir import _decay_noise
from pyrir._decay_noise import _blocks, estimate_noise


def _power(rate: int = 16_000) -> np.ndarray:
    # 単一指数の信号パワーと、雑音パワーを加えた期待値。T=1秒、交点は1秒。
    return 10.0 ** (-6 * np.arange(4 * rate) / rate) + 1e-6


def test_local_power_uses_complete_blocks_in_linear_units_before_log():
    power = np.array([99.0, 2, 6, 0, 0, 2, 0, 99])
    times, levels = _blocks(power, 10, 2, 0.1)
    np.testing.assert_allclose(times, [0.15, 0.35, 0.55])
    np.testing.assert_allclose(levels, [10 * math.log10(4), -np.inf, 0])


@pytest.mark.parametrize("rate", [16_000, 48_000, 96_000])
def test_intersection_on_expected_exponential_power_and_stationary_noise(rate):
    power = _power(rate)
    power.flags.writeable = False
    estimate = estimate_noise(power, rate, None, None)
    assert not estimate.reason and not estimate.warnings
    assert estimate.window is None
    assert 2 <= estimate.iterations <= 30
    assert not estimate.times_s.flags.writeable
    assert not estimate.levels_db.flags.writeable
    assert estimate.times_s.size == estimate.levels_db.size
    # 局所平均にはまだ雑音が含まれるので、傾きの大きさは僅かに小さくなる。
    assert estimate.intersection_s == pytest.approx(1.0, abs=0.01)
    assert estimate.noise_power == pytest.approx(1e-6, rel=0.005)
    assert estimate.slope_db_s == pytest.approx(-60, rel=0.02)
    assert estimate.intercept_db + estimate.slope_db_s * estimate.intersection_s == pytest.approx(
        10 * math.log10(estimate.noise_power), abs=1e-12
    )
    # ゲインで雑音も一緒に変わる。dBを引く前に値を切り上げない。
    scaled = estimate_noise(1e-80 * power, rate, None, None)
    assert scaled.intersection_s == pytest.approx(estimate.intersection_s)
    assert scaled.noise_power == pytest.approx(1e-80 * estimate.noise_power, abs=1e-97)


def test_one_octave_filtered_diffuse_decay_with_independent_noise():
    rate = 16_000
    t = np.arange(4 * rate) / rate
    rng = np.random.default_rng(20261213)
    response = rng.standard_normal(t.size) * 10 ** (-3 * t / 0.8)
    noise = rng.standard_normal(t.size) * 10 ** (-55 / 20)
    edges = 1000 * 10 ** np.array([-0.15, 0.15])
    sos = butter(3, edges, btype="bandpass", fs=rate, output="sos")
    power = sosfilt(sos, response + noise) ** 2
    estimate = estimate_noise(power, rate, 1000, edges[1] - edges[0])
    # 確率的な実現を一つ選び、概ね予測通りの値か確認する。全環境の保証ではない。
    assert not estimate.reason
    assert estimate.intersection_s == pytest.approx(55 * 0.8 / 60, abs=0.04)
    assert estimate.slope_db_s == pytest.approx(-60 / 0.8, rel=0.15)
    assert estimate.noise_power == pytest.approx(power[-rate:].mean(), rel=0.15)


def test_low_frequency_band_requires_more_time_to_observe_noise():
    # 交点から10 dB分過ぎた後に約0.33秒残る。同じ波形でも低域での検査には短い。
    power = _power()[:24_000]
    assert not estimate_noise(power, 16_000, 1000, 705).reason
    low = estimate_noise(power, 16_000, 125, 88)
    assert "録音時間" in low.reason
    assert low.intersection_s is None
    assert not estimate_noise(_power(), 16_000, 125, 88).reason


@pytest.mark.parametrize(
    "power",
    [
        np.zeros(100),
        np.zeros(16_000),
        np.ones(16_000),
        np.random.default_rng(22).standard_normal(16_000) ** 2,
        np.sin(2 * np.pi * 1000 * np.arange(16_000) / 16_000) ** 2,
        10.0 ** (-6 * np.arange(64_000) / 16_000),  # 末尾まで減衰中
        np.r_[_power()[:20_000], np.zeros(10_000)],  # 末尾をゼロで埋めた例
        np.r_[_power()[:60_800], np.zeros(3_200)],  # 末尾の一部だけゼロ
        np.r_[1, np.full(16_000, 1e-7)],  # 単発のピークの後は雑音のみ
    ],
)
def test_insufficient_or_absent_decay_does_not_produce_a_line(power):
    estimate = estimate_noise(power, 16_000, None, None)
    assert estimate.reason
    assert not estimate.times_s.flags.writeable
    assert not estimate.levels_db.flags.writeable
    assert estimate.intersection_s is None
    assert estimate.noise_power is None
    assert estimate.slope_db_s is None
    assert estimate.intercept_db is None


def test_nonstationary_noise_is_not_used_as_a_constant_floor():
    power = _power()
    power[-16_000:] *= 2.2  # 終盤に3 dB超の変化
    estimate = estimate_noise(power, 16_000, None, None)
    assert not estimate.reason
    assert estimate.intersection_s == pytest.approx(1, abs=0.01)
    assert estimate.noise_power == pytest.approx(1e-6, rel=0.05)
    window = estimate.window
    assert 1 < window.start_s < window.stop_s < 3
    assert window.stop_s - window.start_s == pytest.approx(0.18)
    assert window.check_bounds_db[0] == -1
    assert window.check_bounds_db[1] == pytest.approx(
        10 * math.log10(2.2e-6 / estimate.noise_power)
    )


def test_first_stable_window_is_used_even_when_a_later_part_is_quieter():
    # 先頭の変動が過ぎた後、2を採る。いちばん静かな末尾0.1を探すと過小になる。
    power = np.repeat([30.0, 2.0, 2.0, 2.0, 0.1, 0.1, 0.1], 100)
    noise, window, reason = _decay_noise._floor(power, 0, 300, 1000, local=False)
    assert not reason and noise == 2
    assert (window.start_s, window.stop_s) == (0.1, 0.4)
    assert window.lower_db < -10 and window.upper_db > 3


def test_continuous_variation_without_a_stable_interval_is_rejected():
    noise, window, reason = _decay_noise._floor(
        10.0 ** (-np.arange(950) / 200), 0, 300, 1000, local=False
    )
    assert noise is None and window is None
    assert "安定した区間" in reason


def test_late_reflection_close_to_intersection_is_not_hidden_by_the_tail_mean():
    power = _power()
    power[14_400] += 0.2  # 0.9秒。交点の直前に強い音
    before = estimate_noise(power, 16_000, 1000, 705)
    assert before.warnings and not before.reason

    power = _power()
    power[16_800] += 0.2  # 1.05秒。交点の後、雑音の再推定区間より前
    after = estimate_noise(power, 16_000, 1000, 705)
    assert "交点より後" in after.reason
    assert after.intersection_s is None


def test_iteration_limit_does_not_promote_an_unconfirmed_candidate(monkeypatch):
    monkeypatch.setattr(_decay_noise, "_MAX_ITERATIONS", 1)
    estimate = estimate_noise(_power(), 16_000, None, None)
    assert "安定しません" in estimate.reason
    assert estimate.iterations == 1
    assert estimate.times_s.size and estimate.intersection_s is None


def test_rejected_candidate_marks_the_actual_block_without_exposing_an_estimate():
    power = _power()
    power[16_800] += 0.2
    est = estimate_noise(power, 16_000, 1000, 705)
    assert est.reason and est.noise_power is None and est.intersection_s is None
    diag = est.diagnostic
    assert not diag.retry_detail and diag.retry_interval_s is None
    assert diag.candidate_s == pytest.approx(1, abs=0.015)
    assert diag.interval_s == (diag.candidate_s, 4.0)
    assert len(diag.point_indices) == 1
    index = diag.point_indices[0]
    assert est.times_s[index] == pytest.approx(1.05, abs=0.02)
    assert est.levels_db[index] - 10 * math.log10(diag.noise_power) > 15


def test_absent_and_short_tail_show_only_available_evidence():
    zero = estimate_noise(np.zeros(16_000), 16_000, 125, 88)
    assert zero.reason and zero.diagnostic is None
    short = estimate_noise(_power()[:24_000], 16_000, 125, 88)
    assert short.reason and short.intersection_s is None
    assert short.diagnostic.candidate_s == pytest.approx(1.0, abs=0.015)
    assert short.diagnostic.interval_s[1] == 1.5
    assert not short.diagnostic.retry_detail and short.diagnostic.retry_interval_s is None
    # 単発音では最初の回帰すら成立しない。仮の雑音は得られても交点は描けない。
    impulse = estimate_noise(np.r_[1, np.full(16_000, 1e-7)], 16_000, 250, 176)
    assert impulse.reason and impulse.diagnostic.candidate_s is None
    assert impulse.diagnostic.noise_power == pytest.approx(1e-7)
    assert "5点以上" in impulse.diagnostic.detail


def _beating_power(level_db: float, beat_hz: float, phase: float):
    """低音のうなりを模した二段減衰のパワー。特定の部屋の録音には依存しない。"""
    rate = 4000
    t = np.arange(3 * rate) / rate
    power = 10 ** (-6 * t / 0.33) + 10 ** (-level_db / 10 - 6 * t / 1.05)
    power *= 1 + 0.92 * np.sin(2 * np.pi * beat_hz * t + phase)
    center = 1000 * 10**-0.6
    return power + 10**-7.2, rate, center, center * (10**0.15 - 10**-0.15)


def test_low_band_recovery_requires_ordinary_convergence_and_sensitivity_checks(monkeypatch):
    # 初回の中心間では9.39 dB。手前に1区間加えた直線は収束した交点としては使えない。
    args = _beating_power(43, 2, 3 * np.pi / 4)
    est = estimate_noise(*args)
    assert not est.reason and est.diagnostic is None
    assert est.window is not None and est.iterations >= 3
    assert any("手前の1区間" in text for text in est.warnings)
    # 最後に得た直線は、追加点なしで雑音の30～10 dB手前の区間から再現できる。
    drop = -10 / est.slope_db_s
    left, right = est.intersection_s - 3 * drop, est.intersection_s - drop
    fit = (left <= est.times_s) & (est.times_s <= right)
    times = est.times_s[fit]
    slope, intercept = np.polyfit(times, est.levels_db[fit], 1)
    assert times.size >= 5 and -slope * (times[-1] - times[0]) >= 10
    assert slope == pytest.approx(est.slope_db_s)
    assert intercept == pytest.approx(est.intercept_db)

    monkeypatch.setattr(_decay_noise, "_MAX_ITERATIONS", 2)
    failed = estimate_noise(*args)
    assert failed.reason and failed.iterations == 2 and failed.intersection_s is None
    assert "9.39 dB" in failed.diagnostic.detail
    assert "1区間を加えても" in failed.diagnostic.detail
    assert failed.diagnostic.retry_detail and failed.diagnostic.retry_interval_s


def test_drop_of_9_97_db_does_not_round_up_or_hide_the_second_rejection():
    est = estimate_noise(*_beating_power(50.75, 9, np.pi))
    assert est.reason and est.intersection_s is None and est.noise_power is None
    diag = est.diagnostic
    assert "9.97 dB" in diag.detail and "手前の1点" in diag.detail
    assert "4点" in diag.retry_detail and "5点以上" in diag.retry_detail
    assert diag.candidate_s == pytest.approx(0.403, abs=0.001)
    assert diag.retry_interval_s == pytest.approx((0.2525, 0.5525))
    assert diag.interval_s != diag.retry_interval_s


def test_provisional_update_cannot_bridge_a_larger_gap_or_skip_an_outlier():
    t = np.arange(11) * 0.01
    levels = -9.97 / 0.09 * t
    fit = t > 0
    line = _decay_noise._line(t[fit], levels[fit])

    def check(peak=0, span=0.009):
        return _decay_noise._extended_line(t, levels, fit, line, peak, span)

    extended, note = check()
    assert extended and not note and extended.drop_s < t[-1]
    assert check(span=0.0001)[0] is None  # 実際の標本の全幅でも10 dB未満
    assert "ピーク" in check(peak=0.001)[1]
    levels[0] = -3
    assert "10 dB" in check()[1]
    levels[0] = 7
    assert "直線から外れ" in check()[1]


@pytest.mark.parametrize("when,text", [(0.8, "直線からのずれ"), (1.8, "予測より")])
def test_rejection_identifies_which_low_band_check_found_a_transient(when, text):
    rate = 8000
    t = np.arange(5 * rate) / rate
    power = 10 ** (-6 * t / 0.396) + 10 ** (-4 - 6 * t / 1.5) + 10**-8.5
    power[int(when * rate)] += 0.2
    est = estimate_noise(power, rate, 250, 176)
    assert est.reason and est.intersection_s is None
    assert text in est.diagnostic.retry_detail and "dB" in est.diagnostic.retry_detail
    a, b = est.diagnostic.retry_interval_s
    assert 0 <= a <= when < b <= 5
