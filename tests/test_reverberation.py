"""全長IRからの開始・観測上限、帯域分け、感度と統合後の採否を検査する。"""

from dataclasses import replace

import numpy as np
import pytest
from scipy.signal import butter, lfilter

from pyrir.config import DelayConfig, MeasurementConfig
from pyrir.reverberation import DEFAULT_BANDS, analyze_reverberation


def _room(noise_db=55, *, delay=2000, offset=28_000):
    """1秒に60 dB下がる拡散音を独立な定常雑音に重ねる。"""
    rng = np.random.default_rng(123)
    n = 192_001
    data = rng.normal(size=n) * 10 ** (-noise_db / 20)
    data[delay:] += rng.normal(size=n - delay) * 10 ** (-3 * np.arange(n - delay) / 48_000)
    data[delay] = 5.0
    return np.r_[np.zeros(offset), data]


def test_arrival_and_physical_recording_end_do_not_follow_earlier_harmonics_or_fir_tail():
    offset = 56_000
    samples = _room(offset=offset)
    peak = 2_000
    samples[offset + peak - 48_165] = -10  # 主応答より強い第2高調波
    samples[offset + peak - 320] = 0.51  # 強い反射より先に、小さい直接音が届く
    samples.flags.writeable = False
    original = samples.copy()
    result = analyze_reverberation(samples, offset, MeasurementConfig(), bands=(1000,))
    assert result.start_lag_samples == peak - 320 - 48
    assert result.stop_lag_samples == 192_001
    assert result.rate_hz == 48_000
    assert result.reference_amplitude == 5
    band = result.bands[0]
    assert band.curve.corrected and not band.curve.levels_db.flags.writeable
    assert band.curve.fits[1].time_s == pytest.approx(1, abs=0.06)
    np.testing.assert_array_equal(samples, original)

    # 評価の外を任意に変え、極性と倍率も反転。時間を合わせるためにゼロ詰めしない。
    changed = np.r_[-8 * samples, np.full(48_000, 1e6)]
    other = analyze_reverberation(changed, offset, MeasurementConfig(), bands=(1000,))
    assert other.start_lag_samples == result.start_lag_samples
    assert other.stop_lag_samples == result.stop_lag_samples
    np.testing.assert_array_equal(other.bands[0].curve.levels_db, band.curve.levels_db)
    assert other.bands[0].curve.fits == band.curve.fits


@pytest.mark.parametrize("noise_db", [55, 85])
def test_octaves_filtered_before_squaring_and_three_independent_ranges(noise_db):
    result = analyze_reverberation(_room(noise_db), 28_000, MeasurementConfig())
    assert tuple(b.band_hz for b in result.bands) == DEFAULT_BANDS
    assert result.start_lag_samples == 2_000 - 48
    assert result.bands[0].estimate.intersection_s != result.bands[-1].estimate.intersection_s
    # 1本の有限な拡散音では、特に帯域分割後の傾きが母集団の1秒から外れる。
    # 同じ乱数列から雑音だけを除き、別形式のIIRと無補正の全区間和で検算する。
    clean = _room(np.inf)[28_000 + 1952 :]
    for band in (result.bands[3], result.bands[-1]):
        fits = band.curve.fits
        assert [fit.width_db for fit in fits] == [20, 30, 60]
        if band.band_hz:
            edges = 1_000 * 10 ** np.array([-0.15, 0.15])
            wave = lfilter(*butter(3, edges, fs=48_000, btype="bandpass"), clean)
        else:
            wave = clean
        energy = np.cumsum(np.square(wave[::-1]))[::-1]
        db = 10 * np.log10(energy / energy[0])
        for fit in fits:
            if noise_db == 55 and fit.width_db == 60:
                assert fit.time_s is None and fit.reason
                continue
            a, b = (np.flatnonzero(db <= -d)[0] for d in (5, 5 + fit.width_db))
            slope = np.polyfit(np.arange(a, b + 1) / 48_000, db[a : b + 1], 1)[0]
            assert fit.time_s == pytest.approx(-60 / slope, abs=0.005)
            if not band.band_hz:
                assert fit.time_s == pytest.approx(1, abs=0.06)


def test_band_edges_must_fit_inside_evaluation_range():
    config = replace(MeasurementConfig(), passband_start_hz=715, passband_stop_hz=4000)
    result = analyze_reverberation(_room(), 28_000, config)
    # 1 kHzの下端は約708 Hz。中心だけが入っていても帯域全体を測定できていない。
    for band in result.bands:
        if band.band_hz in (2000, 0):
            assert band.curve.fits[1].time_s is not None
        else:
            assert not band.curve.levels_db.size
            assert all(fit.time_s is None and "評価帯域" in fit.reason for fit in band.curve.fits)


def test_no_peak_or_no_post_recording_cannot_be_rescued_by_fft_gate():
    config = MeasurementConfig()
    samples = _room()
    with pytest.raises(ValueError, match="主ピーク"):
        analyze_reverberation(np.zeros(50), 0, config)
    with pytest.raises(ValueError, match="主ピーク"):
        analyze_reverberation(
            samples, 28_000, config, search=DelayConfig(search_start_s=100, search_stop_s=101)
        )
    with pytest.raises(ValueError, match="再生後"):
        analyze_reverberation(samples, 28_000, replace(config, post_silence_s=0.03))
    with pytest.raises(ValueError, match="主ピーク"):
        analyze_reverberation(samples, 28_000, config, peak_lag_samples=-120)
    with pytest.raises(MemoryError):
        analyze_reverberation(samples, 28_000, config, memory_budget_bytes=100)
    for bands in ((), (123,), (1000, 1000)):
        with pytest.raises(ValueError):
            analyze_reverberation(samples, 28_000, config, bands=bands)
    samples[-1] = np.nan
    with pytest.raises(ValueError, match="finite"):
        analyze_reverberation(samples, 28_000, config)


def test_direct_sound_without_reverberation_is_not_a_room_decay():
    samples = np.zeros(200_000)
    samples[480] = 1
    for data in (samples, samples + np.random.default_rng(8).normal(size=samples.size) * 1e-6):
        result = analyze_reverberation(data, 0, MeasurementConfig())
        for band in result.bands:
            assert all(f.time_s is None and f.reason for f in band.curve.fits)


def test_broadband_abrupt_initial_drop_cannot_be_rescued_by_a_long_tail():
    """実効カーネルで見つけた急落の反例。後段だけ直線でも三つの値を出さない。"""
    from pyrir._decay_models import WIDTHS_DB, DecayCurve, DecayFit
    from pyrir.reverberation import _check_broadband

    config = MeasurementConfig()
    fits = tuple(DecayFit(width, time_s=1.0) for width in WIDTHS_DB)
    # 48 kHzで48標本が1 ms。ちょうどこの長さなら急落判定では保留しない。
    for length in (8, 47, 48):
        levels = np.r_[0, np.linspace(-5, -25, length + 1), np.linspace(-26, -85, 48000)]
        curve = DecayCurve(levels, fits, True)
        checked = _check_broadband(curve, config)
        if length == 48:
            assert checked is curve
        else:
            assert all(f.time_s is None and "急に" in f.reason for f in checked.fits)
        assert checked.levels_db is levels


def test_exclude_padding_before_filtering_and_check_remaining_noise():
    data = _room()
    stop = 28_000 + 192_001 - 9_600
    data[stop:] = 0
    result = analyze_reverberation(data, 28_000, MeasurementConfig(), bands=(1000, 0))
    actual = analyze_reverberation(data[:stop], 28_000, MeasurementConfig(), bands=(1000, 0))
    assert result.stop_lag_samples == actual.stop_lag_samples == stop - 28_000
    assert any("ゼロ" in note for note in result.warnings)
    for band, expected in zip(result.bands, actual.bands, strict=True):
        assert band.curve.fits[1].time_s is not None
        np.testing.assert_array_equal(band.curve.levels_db, expected.curve.levels_db)

    data[28_000 + 36_000 :] = 0
    short = analyze_reverberation(data, 28_000, MeasurementConfig(), bands=(1000, 0))
    assert all(f.time_s is None for band in short.bands for f in band.curve.fits)
