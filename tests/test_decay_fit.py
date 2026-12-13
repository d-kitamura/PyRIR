"""交点の推定誤差を除いたシュレーダー積分・残余補完・回帰の検算（D081）。"""

import math
from dataclasses import replace

import numpy as np
import pytest

from pyrir._decay_fit import _fit_interval, _integrate, _levels, fit_decay
from pyrir._decay_models import NoiseEstimate


def _single_exponential(rate, snr_db):
    """開始パワー1、真の残響時間1秒の単一指数。雑音の期待値と交点を与える。"""
    noise = 10 ** (-snr_db / 10)
    estimate = NoiseEstimate(
        times_s=np.empty(0),
        levels_db=np.empty(0),
        noise_power=noise,
        intersection_s=snr_db / 60,
        slope_db_s=-60.0,
        intercept_db=0.0,
    )
    return 10.0 ** (-6 * np.arange(2 * rate) / rate) + noise, estimate


@pytest.mark.parametrize("rate", [16_000, 48_000, 96_000])
@pytest.mark.parametrize("factor", [1, 2])
def test_discrete_tail_matches_long_sum_and_all_three_intervals(rate, factor):
    # 雑音を2倍にしても補正後の傾きは同一。16 kHzでは丸め前の交点が標本の間。
    snr = 85 - 10 * math.log10(factor)
    power, estimate = _single_exponential(rate, snr)
    power.flags.writeable = False
    result = fit_decay(power, rate, None, estimate)
    cutoff = math.floor(rate * snr / 60 + 0.5)
    assert result.corrected and result.levels_db.size == cutoff
    assert not result.levels_db.flags.writeable
    assert result.levels_db[0] == 0.0
    # 無限和の基準は等比和の実装から取らず、残余比10⁻³⁶以下まで独立に直接加算する。
    reference = np.exp(-math.log(1e6) * np.arange(6 * rate) / rate)
    assert result.tail_energy == pytest.approx(reference[cutoff:].sum() / rate, rel=1e-12, abs=0)
    assert result.margin_db == pytest.approx(60 * cutoff / rate, abs=1e-10)
    np.testing.assert_allclose(result.levels_db, -60 * np.arange(cutoff) / rate, atol=1e-10, rtol=0)
    for width, fit in zip((20, 30, 60), result.fits, strict=True):
        assert fit.width_db == width
        assert fit.start == math.ceil(5 * rate / 60)
        assert fit.stop == math.ceil((5 + width) * rate / 60) + 1
        assert fit.time_s == pytest.approx(1, rel=1e-9)
        assert fit.slope_db_s == pytest.approx(-60, abs=1e-9)
        assert fit.intercept_db == pytest.approx(0, abs=1e-10)
        assert fit.tail_fraction == pytest.approx(reference[cutoff] / reference[fit.stop - 1])
        assert fit.r_squared == pytest.approx(1, abs=1e-12)
        assert fit.residual_rms_db < 1e-10
        assert not fit.reason and not fit.warnings


def test_cutoff_excludes_first_model_sample_but_keeps_the_previous_sample_once():
    rate = 16_000
    power, estimate = _single_exponential(rate, 45)
    cutoff = 12_000
    baseline = fit_decay(power, rate, None, estimate, check_noise=False)
    power[cutoff : cutoff + 2] += 123
    result = fit_decay(power, rate, None, estimate, check_noise=False)
    np.testing.assert_array_equal(result.levels_db, baseline.levels_db)
    power[cutoff - 1] += 1
    changed = fit_decay(power, rate, None, estimate, check_noise=False)
    # 補完分は不変で、1標本の増分が全ての時点の積分に1回ずつ入る。
    for curve in (baseline, changed):
        assert curve.tail_energy == result.tail_energy

    def energy(curve):
        return curve.tail_energy * 10 ** ((curve.margin_db + curve.levels_db) / 10)

    np.testing.assert_allclose(energy(changed) - energy(baseline), 1 / rate, rtol=1e-10)


def test_signed_subtraction_retains_rises_and_stops_at_first_nonpositive_energy():
    power = np.array([4.0, 1.0, 2.0, 1.0])
    energy = _integrate(power, 4, noise_power=2, tail_energy=1)
    np.testing.assert_array_equal(energy, [1, 0.5, 0.75, 0.75])
    assert _levels(energy)[1] < 10 * math.log10(0.75)
    energy = _integrate(power, 4, noise_power=2, tail_energy=0.5)
    np.testing.assert_array_equal(energy, [0.5, 0, 0.25, 0.25])
    np.testing.assert_array_equal(_levels(energy), [0.0])
    np.testing.assert_array_equal(_levels(np.array([1.0, np.inf, 3.0])), [0.0])


def test_every_sample_between_first_crossings_counts_including_the_last():
    levels = np.array([0, -4.99, -6, -4, -15, -25.2, -24.99, -30])
    fit = _fit_interval(levels, 20, 10, None, 80, 1.0, -60)
    assert (fit.start, fit.stop) == (2, 6)
    # −5／−25 dBに最も近いのは1番と6番。回帰は最初に下回る2番～5番を使う。
    t = np.array([0.2, 0.3, 0.4, 0.5])
    slope, intercept = np.polyfit(t, levels[2:6], 1)
    residual = levels[2:6] - (slope * t + intercept)
    assert fit.slope_db_s == pytest.approx(slope)
    assert fit.intercept_db == pytest.approx(intercept)
    assert fit.residual_rms_db == pytest.approx(np.sqrt(np.mean(residual**2)))
    assert fit.r_squared == pytest.approx(1 - np.mean(residual**2) / np.var(levels[2:6]))
    assert fit.r_squared < 0.99 and fit.warnings
    assert f"R² {fit.r_squared:.5f}" in fit.warnings[0] and "0.99" in fit.warnings[0]


@pytest.mark.parametrize(
    "snr,available", [(34.99, 0), (35, 1), (44.99, 1), (45, 2), (74.99, 2), (75, 3)]
)
def test_only_supported_depths_report_times_and_check_noise_sensitivity(snr, available):
    power, estimate = _single_exponential(48_000, snr)
    result = fit_decay(power, 48_000, None, estimate)
    for i, fit in enumerate(result.fits):
        if i < available:
            assert fit.time_s == pytest.approx(1)
            # 閾値ぴったりなら雑音を1 dB増やすと算出できなくなる。
            on_boundary = snr == 5 + fit.width_db + 10
            assert bool(fit.warnings) == on_boundary
        else:
            assert fit.reason and fit.time_s is None and fit.start is None and fit.stop is None


def test_last_sample_headroom_and_forward_filter_limits_are_independent():
    levels = -np.arange(32, dtype=float)

    def t20(*, margin=35, crossing=35 / 60, bandwidth=17):
        return _fit_interval(levels, 20, 60, bandwidth, margin, crossing, -60)

    assert t20().tail_fraction == pytest.approx(0.1)
    assert t20(bandwidth=16).time_s is None  # B×T > 16
    assert t20(bandwidth=16.001).time_s == pytest.approx(1)
    assert t20(margin=80, crossing=34 / 60).time_s is None
    levels[25] = -26  # −25 dBを飛び越して、補完分が10%を超える。
    assert t20(crossing=1).time_s is None
    assert t20(crossing=1, margin=36).time_s is not None


@pytest.mark.parametrize("levels", [[0, -5, -25], [0, -6, -24, -24, 15, 15, -25]])
def test_too_few_samples_or_rising_slope_do_not_report_a_time(levels):
    fit = _fit_interval(np.array(levels), 20, 20, None, 80, 1.0, -60)
    assert fit.reason and fit.time_s is None


def test_unusable_correction_is_diagnostic_only():
    power, estimate = _single_exponential(16_000, 85)
    failed = replace(estimate, reason="交点が安定しません。")
    result = fit_decay(power, 16_000, None, failed)
    assert not result.corrected and result.levels_db.size == power.size
    assert result.levels_db[-1] < -65
    assert all(fit.reason == failed.reason and fit.time_s is None for fit in result.fits)
    # 補正後の先頭エネルギーが負なら、時間を出さずに無補正の有限積分を返す。
    empty = fit_decay(np.zeros_like(power), 16_000, None, estimate)
    assert not empty.corrected and empty.levels_db.size == 0
    assert len(empty.fits) == 3 and all(fit.reason for fit in empty.fits)


def test_two_exponential_example_reports_curvature_despite_good_t20_linearity():
    # 調査報告§5.4の基準EDCから隣接差で信号パワーを求める。後期は1.5秒の成分が支配的。
    rate = 48_000
    t = np.arange(3 * rate + 1) / rate
    energy = 0.99 * 10 ** (-12 * t) + 0.01 * 10 ** (-4 * t)
    late_power = 0.01 * rate * (1 - 10 ** (-4 / rate))
    noise = late_power * 1e-8
    estimate = NoiseEstimate(
        times_s=np.empty(0),
        levels_db=np.empty(0),
        noise_power=noise,
        intersection_s=2.0,
        slope_db_s=-40.0,
        intercept_db=10 * math.log10(late_power),
    )
    result = fit_decay(-np.diff(energy) * rate + noise, rate, None, estimate)
    t20, t30, t60 = result.fits
    # 連続時間の積分回帰との差は、初到達時刻を離散化した分を許す。
    assert [fit.time_s for fit in result.fits] == pytest.approx(
        [0.5465512, 0.6715747, 1.2276898], abs=5e-5
    )
    assert t20.r_squared > 0.99 and t30.r_squared < 0.99 and t60.r_squared < 0.99
    assert t20.warnings and any(note in t30.warnings for note in t20.warnings)


def test_noise_sensitivity_warns_for_change_in_time_even_if_both_fits_succeed():
    # 交点直後の突発音は、雑音の見積もりを1 dB下げた場合だけ積分される。
    power, estimate = _single_exponential(48_000, 50)
    power[40_005] += 0.5
    baseline = fit_decay(power, 48_000, None, estimate)
    changed = replace(estimate, noise_power=10**-5.1, intersection_s=51 / 60)
    trial = fit_decay(power, 48_000, None, changed, check_noise=False)
    assert baseline.fits[1].time_s == pytest.approx(1)
    assert trial.fits[0].time_s < 1.05 < trial.fits[1].time_s
    assert not baseline.fits[0].warnings and baseline.fits[1].warnings


@pytest.mark.parametrize(
    ("endpoint_s", "snr_db", "subtract", "complete", "expected_t30_s"),
    [
        (2.00, 45, False, False, 2.697),
        (0.60, math.inf, False, False, 0.949),
        (0.75, 45, False, False, 1.017),
        (0.75, 45, False, True, 1.027),
        (0.75, 45, True, False, 0.992),
        (0.75, 45, True, True, 1.000),
    ],
)
def test_unchecked_bias_examples(endpoint_s, snr_db, subtract, complete, expected_t30_s):
    # 調査報告§3.2の期待パワーの実験。偏りを比べるため意図的に採否判定を通さない。
    rate = 48_000
    end = round(endpoint_s * rate)
    signal = 10.0 ** (-6 * np.arange(6 * rate) / rate)
    noise = 10 ** (-snr_db / 10)
    tail = signal[end:].sum() / rate if complete else 0.0
    power = signal[:end] + noise
    levels = _levels(_integrate(power, rate, noise if subtract else 0.0, tail))
    indices = np.flatnonzero((levels <= -5) & (levels >= -35))
    slope, _ = np.polyfit(indices / rate, levels[indices], 1)
    # 連続回帰の結果を小数第3位に丸めた値と照合する。
    assert -60 / slope == pytest.approx(expected_t30_s, abs=0.0005)


def test_changing_only_the_cutoff_keeps_the_same_discrete_tail_model():
    from pyrir._decay_fit import _endpoint_trials, _post_energy

    # 終端を±10 dB分移す。どちらの端でも同じ無限等比和が得られること。
    rate = 16_000
    power, estimate = _single_exponential(rate, 84.5)
    estimates = _endpoint_trials(power, rate, estimate)
    post = _post_energy(power, rate, estimate)
    for levels, depth in zip(estimates, (74.5, 94.5), strict=True):
        assert len(levels) == round(rate * depth / 60)
        np.testing.assert_allclose(levels, -60 * np.arange(len(levels)) / rate, atol=1e-10)
    first = round(rate * 84.5 / 60)
    exact = 10 ** (-6 * first / rate) / (1 - 10 ** (-6 / rate)) / rate
    assert post == pytest.approx(exact, rel=1e-9, abs=0)


def test_late_peak_beyond_six_drop_times_is_checked_without_adding_the_silent_gap():
    from pyrir._decay_models import NoiseWindow

    rate = 16_000
    power, estimate = _single_exponential(rate, 82)
    power = np.r_[power, np.full(2 * rate, estimate.noise_power)]
    # 早い交点の直後だけを調べると通る。3秒の短区間の平均は雑音を12 dB上回る。
    power[3 * rate : 3 * rate + 480] *= 10**1.2
    estimate = replace(
        estimate,
        times_s=np.array([3.015]),
        levels_db=np.array([-70.0]),
        window=NoiseWindow(1.6, 4, -0.1, 0.1),
    )
    t20, t30, t60 = fit_decay(power, rate, 705, estimate).fits
    assert t20.time_s == pytest.approx(1) and t30.time_s == pytest.approx(1)
    # 12%を超えても時間への影響は1%未満。元の無雑音の指数減衰は1秒。
    assert t60.time_s == pytest.approx(1) and t60.warnings
    assert 12 < t60.post_energy_pct < 13
    assert 0.7 < t60.post_change_pct < 0.72
    assert t60.endpoint_change_pct < 0.01

    # さらに長く大きい成分が同じ時刻にあれば、1秒のT60をそのまま報告しない。
    power[3 * rate : 3 * rate + 2400] = estimate.noise_power * 10**1.2
    t20, t30, t60 = fit_decay(power, rate, 705, estimate).fits
    assert t20.time_s == pytest.approx(1) and t30.time_s == pytest.approx(1)
    assert t60.time_s is None and t60.post_change_pct is None
    assert "交点より後" in t60.reason and "−65 dB" in t60.reason


def test_post_sensitivity_replaces_tail_once_and_refits_new_crossings():
    from pyrir._decay_models import NoiseWindow

    # 自宅の表示値を参考にした合成例。公称の時間は1秒で、元の部屋の再現はしない。
    rate = 48_000
    power, estimate = _single_exponential(rate, 84.5)
    estimate = replace(estimate, window=NoiseWindow(1.6, 2, -1, 1))
    t = np.arange(power.size) / rate
    # 解析解は初期エネルギー1に正規化。交点より10 dB分以上遅い時刻に、
    # 交点後の総エネルギーが−65 dB地点の14.57%になるように1回だけ成分を足す。
    energy = 10.0 ** (-6 * t)
    nominal = 10**-8.45
    post = 0.1457 * 10**-6.5
    power[round(1.78 * rate)] += (post - nominal) / (1 - 10 ** (-6 / rate))
    curve = fit_decay(power, rate, None, estimate)
    np.testing.assert_allclose(curve.levels_db, -60 * t[: curve.levels_db.size], atol=1e-10)
    for fit in curve.fits:
        assert fit.time_s == pytest.approx(1)
        assert fit.post_energy_pct == pytest.approx(14.57 * 10 ** ((fit.width_db - 60) / 10))
        changes = []
        for tail in (post, 2 * post):
            # 製品とは別に、解析的な積分値の補完項を入れ替えて直線を当てる。
            trial = energy - nominal + tail
            levels = 10 * np.log10(trial / trial[0])
            start, end = [np.flatnonzero(levels <= -d)[0] for d in (5, 5 + fit.width_db)]
            section = slice(start, end + 1)
            slope, _ = np.polyfit(t[section], levels[section], 1)
            changes.append(abs(-60 / slope - 1) * 100)
        assert fit.post_change_pct == pytest.approx(max(changes), abs=1e-9)
    assert curve.fits[2].warnings and curve.fits[2].post_change_pct < 1
