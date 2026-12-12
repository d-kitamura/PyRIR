"""上昇ESSの次数間隔、時間原点、窓の端、残響との重なりを確認する。"""

from dataclasses import asdict, replace

import numpy as np
import pytest

from pyrir.analysis import frequency_response
from pyrir.config import DelayConfig, IRWindowConfig, MeasurementConfig, SpectrumConfig
from pyrir.excitation import generate_excitation
from pyrir.fundamental import propose_gate, taper_alpha
from pyrir.inverse import design_inverse, estimate_impulse_response
from pyrir.windowing import prepare_impulse_response


def test_gate_uses_uncorrected_lag_and_preserves_the_recorded_tail():
    # 負の時刻にある強い成分、逆極性の主ピーク、1秒を過ぎた強い反射。
    offset = 55_000
    samples = np.zeros(offset + 200_000)
    samples[offset - 47_000] = 1.0
    samples[offset + 1600] = -0.6
    samples[offset + 50_000] = 0.9
    samples.flags.writeable = False
    gate = propose_gate(samples, offset, asdict(MeasurementConfig()))
    assert gate.peak_lag_samples == 1600
    assert gate.second_harmonic_lag_samples == pytest.approx(1600 - 48_164.7993, abs=1e-3)
    assert gate.start_lag_samples == 1600 - 24_082
    assert gate.stop_lag_samples == 192_001  # 4秒の後無音に主ピークの遅れは足さない。
    assert not gate.warning


def test_saved_peak_has_priority_over_the_search_and_absolute_maximum():
    samples = np.zeros(200)
    samples[90], samples[110], samples[120] = 0.2, -0.25, 0.8
    config = MeasurementConfig()
    search = DelayConfig(search_start_s=-10 / 48000, search_stop_s=10 / 48000)
    gate = propose_gate(samples, 100, config, search=asdict(search))
    assert gate.peak_lag_samples == 10  # 指定した探索範囲は両端を含む。
    gate = propose_gate(samples, 100, config, peak_lag_samples=-9.76, search=search)
    assert gate.peak_lag_samples == -10
    assert gate.start_lag_samples == -100 and gate.stop_lag_samples == 100


def test_actual_sweep_length_controls_the_interval_even_without_post_silence():
    config = MeasurementConfig(
        sample_rate_hz=1024,
        start_frequency_hz=32,
        stop_frequency_hz=128,
        passband_start_hz=40,
        passband_stop_hz=110,
        sweep_duration_s=125.5 / 1024,
        post_silence_s=0,
    )
    samples = np.zeros(300)
    samples[104] = -0.25
    gate = propose_gate(samples, 100, config)
    # 実際の有音長は126標本。2オクターブなので各1オクターブは63標本。
    assert gate.second_harmonic_lag_samples == pytest.approx(4 - 63)
    assert (gate.start_lag_samples, gate.stop_lag_samples) == (4 - 32, 4 + 32 + 1)
    assert "録音が短い" in gate.warning
    narrow = replace(config, stop_frequency_hz=60, passband_stop_hz=55)
    gate = propose_gate(samples, 100, narrow)
    assert gate.start_lag_samples == 4 - 63
    assert "1オクターブ" in gate.warning


def test_silence_empty_search_and_short_ir_keep_an_editable_interval():
    search = DelayConfig(search_start_s=1, search_stop_s=2)
    for samples, offset, bounds in ((np.zeros(2), 0, None), (np.ones(2), 1, search)):
        gate = propose_gate(samples, offset, MeasurementConfig(), search=bounds)
        assert (gate.start_lag_samples, gate.stop_lag_samples) == (-offset, 2 - offset)
        assert "0秒" in gate.warning
    with pytest.raises(ValueError):
        propose_gate(np.zeros(1), 0, MeasurementConfig())
    with pytest.raises(ValueError):
        propose_gate(np.zeros(2), 0, MeasurementConfig(), peak_lag_samples=2)
    with pytest.raises(ValueError):
        propose_gate(np.array([0.0, np.nan]), 1, MeasurementConfig())


def test_taper_keeps_short_windows_and_the_peak_at_full_weight():
    assert taper_alpha(-20, 81, 1000, 0) == 0.2  # 片側10 ms
    assert taper_alpha(-20, 81, 48000, 30) == 0.5  # 片側は100区間の1/4まで
    assert taper_alpha(-20, 81, 48000, 0) == 0.4  # 左端から20標本
    assert taper_alpha(-20, 81, 48000, 79) == 0.02  # 右端まで1標本
    assert taper_alpha(-20, 81, 48000, 80) == 0
    assert taper_alpha(-20, 81, 48000, 81) == 0.5  # 手動でピークを除外した場合
    assert taper_alpha(-1, 1, 48000, 0) == 0
    with pytest.raises(ValueError):
        taper_alpha(-1, 0, 48000, 0)


def test_ess_gate_reduces_harmonics_but_a_late_reflection_can_overlap():
    # 2次成分の上限3,200 Hzはナイキスト周波数4,096 Hzより低い。
    config = MeasurementConfig(
        sample_rate_hz=8192,
        start_frequency_hz=64,
        stop_frequency_hz=1600,
        passband_start_hz=96,
        passband_stop_hz=1440,
        sweep_duration_s=1,
        pre_silence_s=0.125,
        post_silence_s=0.5,
    )
    x = generate_excitation(config)
    design = design_inverse(x, config, recording_samples=x.size)
    u = x.astype(float)
    delay = 37

    def complex_error(response, reflection, window):
        # 同じ周波数格子で比較する。既知の2経路のゲインと遅れから直接期待値を作る。
        view = prepare_impulse_response(response, window)
        result = frequency_response(view, SpectrumConfig(fft_length=131072))
        f = result.frequencies_hz
        mask = (f >= 256) & (f <= 1200)
        factor = -2j * np.pi * f[mask] / 8192
        target = 0.6 * (np.exp(factor * delay) + 0.2 * np.exp(factor * reflection))
        return np.sqrt(np.mean(np.abs(result.values[mask] - target) ** 2))

    def compare(reflection, quadratic):
        distorted = 0.6 * u + quadratic * u**2
        recording = np.zeros_like(u)
        recording[delay:] += distorted[:-delay]
        recording[reflection:] += 0.2 * distorted[:-reflection]
        response = estimate_impulse_response(recording, design)
        gate = propose_gate(response.samples, response.offset_samples, config)
        assert gate.peak_lag_samples == delay
        assert (gate.start_lag_samples, gate.stop_lag_samples) == (-845, 4097)

        def window(start):
            stop = gate.stop_lag_samples
            return IRWindowConfig(
                start_lag_samples=start,
                stop_lag_samples=stop,
                taper_alpha=taper_alpha(start, stop, config.sample_rate_hz, gate.peak_lag_samples),
            )

        full = complex_error(response, reflection, None)
        automatic = complex_error(response, reflection, window(gate.start_lag_samples))
        manual = complex_error(response, reflection, window(-300))
        return full, automatic, manual

    # 線形な場合は切り出し自体でわずかに誤差が増える。既定の全長も残す。
    full, automatic, _ = compare(335, 0)
    assert full < automatic < 1e-5
    full, automatic, _ = compare(335, 2)
    assert full > 0.05 and automatic < 1e-4
    # 遅い反射の第2高調波は約−631標本。手動で開始を遅らせると除ける。
    full, automatic, manual = compare(1133, 2)
    assert full > automatic > 0.01 and manual < 1e-4
