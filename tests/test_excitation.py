"""通常ESSを、瞬時周波数の数値積分という独立な経路で検査する。

生成側のexpm1式を期待値として再実装しない。積分誤差の推定値、事前に
定めたfloat64丸め予算、float32最近接丸めの半ULPを分けて比較する。
これは指定した有限個の条件の数値確認で、連続全域の誤差証明ではない。
"""

import math
from dataclasses import replace

import numpy as np
import pytest
from scipy.integrate import quad

from pyrir.arrays import excitation_reference
from pyrir.config import MeasurementConfig
from pyrir.excitation import _phase_radians, generate_excitation

_EPS64 = np.finfo(np.float64).eps


def _small_config(**changes: float) -> MeasurementConfig:
    """64 Hz・16標本の例。各標本と設定の対応を全点で確認する。"""
    values = {
        "sample_rate_hz": 64.0,
        "start_frequency_hz": 1.0,
        "passband_start_hz": 2.0,
        "passband_stop_hz": 6.0,
        "stop_frequency_hz": 8.0,
        "sweep_duration_s": 16 / 64,
        "pre_silence_s": 3 / 64,
        "post_silence_s": 5 / 64,
        "fade_in_s": 0.0,
        "fade_out_s": 0.0,
    }
    return MeasurementConfig(**(values | changes))


def _integrated_phase(
    config: MeasurementConfig, start_sample: int, stop_sample: int
) -> tuple[float, float]:
    """f(t)を適応求積し、位相差と求積器の誤差推定をradで返す。"""
    duration = config.sample_counts().sweep_samples / config.sample_rate_hz
    ratio = config.stop_frequency_hz / config.start_frequency_hz

    def frequency(time_s: float) -> float:
        return config.start_frequency_hz * ratio ** (time_s / duration)

    cycles, error = quad(
        frequency,
        start_sample / config.sample_rate_hz,
        stop_sample / config.sample_rate_hz,
        epsabs=2e-13,
        epsrel=2e-13,
    )
    return math.tau * cycles, math.tau * error


def _ideal_sample(config: MeasurementConfig, index: int) -> tuple[float, float]:
    """位相は求積、窓は(1−cos)/2で生成し、標本値と算術予算を返す。"""
    counts = config.sample_counts()
    phase, quadrature_error = _integrated_phase(config, 0, index)
    envelope = 1.0
    if index < counts.fade_in_samples:
        envelope *= (1 - math.cos(math.pi * index / (counts.fade_in_samples - 1))) / 2
    if index >= counts.sweep_samples - counts.fade_out_samples:
        from_end = counts.sweep_samples - 1 - index
        envelope *= (1 - math.cos(math.pi * from_end / (counts.fade_out_samples - 1))) / 2
    value = config.amplitude * envelope * math.sin(phase)
    # |sin(a)−sin(b)|≤|a−b|を利用する。64 epsの予算は長時間で
    # 大きくなる位相の丸めを含み、結果を見て許容値を緩めるものではない。
    arithmetic_budget = config.amplitude * (quadrature_error + 64 * _EPS64 * max(1.0, abs(phase)))
    return value, arithmetic_budget


def _assert_waveform_samples(
    config: MeasurementConfig, output: np.ndarray, indices: list[int]
) -> None:
    offset = config.sample_counts().pre_silence_samples
    for index in indices:
        expected, arithmetic_budget = _ideal_sample(config, index)
        half_ulp = float(np.spacing(np.float32(abs(expected)))) / 2
        error = abs(float(output[offset + index]) - expected)
        assert error <= half_ulp + arithmetic_budget, (index, error, half_ulp, arithmetic_budget)


@pytest.mark.parametrize(
    "changes,expected_sweep,expected_pre,expected_post",
    [
        ({}, 480_000, 48_000, 192_000),
        ({"sample_rate_hz": 44_100.0}, 441_000, 44_100, 176_400),
        ({"sample_rate_hz": 96_000.0}, 960_000, 96_000, 384_000),
        ({"sweep_duration_s": 6.0}, 288_000, 48_000, 192_000),
        ({"sweep_duration_s": 30.0}, 1_440_000, 48_000, 192_000),
        ({"output_level_dbfs": -40.0}, 480_000, 48_000, 192_000),
        ({"output_level_dbfs": -6.0}, 480_000, 48_000, 192_000),
    ],
    ids=["default", "44k1", "96k", "6s", "30s", "minus40dBFS", "minus6dBFS"],
)
def test_generation_matrix_against_frequency_integral(
    changes: dict[str, float], expected_sweep: int, expected_pre: int, expected_post: int
) -> None:
    config = MeasurementConfig(**changes)
    output = generate_excitation(config)
    counts = config.sample_counts()
    assert type(output) is np.ndarray
    assert output.dtype == np.dtype(np.float32)
    assert output.dtype.isnative
    assert output.shape == (expected_pre + expected_sweep + expected_post,)
    assert output.flags.c_contiguous and output.flags.owndata
    assert np.all(np.isfinite(output))
    assert np.any(output != 0)
    assert np.count_nonzero(output[:expected_pre]) == 0
    assert np.count_nonzero(output[expected_pre + expected_sweep :]) == 0
    assert output[expected_pre] == 0
    assert output[expected_pre + expected_sweep - 1] == 0
    # Aは量子化前の上限。float32への丸めでAより僅かに大きくなる
    # 場合を許容するが、出力後の再正規化は要求しない。
    assert float(np.max(np.abs(output))) <= float(np.float32(config.amplitude))
    indices = sorted(
        {
            0,
            1,
            counts.fade_in_samples // 2,
            counts.fade_in_samples - 1,
            counts.fade_in_samples,
            expected_sweep // 7,
            expected_sweep // 3,
            expected_sweep // 2,
            expected_sweep * 5 // 6,
            expected_sweep - counts.fade_out_samples - 1,
            expected_sweep - counts.fade_out_samples,
            expected_sweep - counts.fade_out_samples // 2,
            expected_sweep - 2,
            expected_sweep - 1,
        }
    )
    _assert_waveform_samples(config, output, indices)


def test_phase_and_interval_frequency_against_independent_quadrature() -> None:
    config = MeasurementConfig(sweep_duration_s=0.5)
    size = 24_000
    phase = _phase_radians(config, size)
    assert phase.dtype == np.float64
    assert phase.shape == (size,)
    assert phase[0] == 0
    assert np.all(np.diff(phase) > 0)
    assert np.all(np.diff(phase) < math.pi)
    for index in (1, 2, size // 7, size // 2, size - 2, size - 1):
        expected, quadrature_error = _integrated_phase(config, 0, index)
        budget = quadrature_error + 64 * _EPS64 * max(1.0, abs(expected))
        assert abs(phase[index] - expected) <= budget

    # 微分近似の単純累積と区別するため、標本間の位相増分そのものを積分する。
    for index in (0, 1, size // 7, size // 2, size - 2):
        expected, quadrature_error = _integrated_phase(config, index, index + 1)
        budget = quadrature_error + 64 * _EPS64 * max(
            1.0, abs(phase[index]) + abs(phase[index + 1])
        )
        assert abs((phase[index + 1] - phase[index]) - expected) <= budget


@pytest.mark.parametrize("fade_in,fade_out", [(0, 0), (2, 2), (3, 5), (7, 9), (16, 0), (0, 16)])
def test_fade_boundaries_and_asymmetry_against_cosine_envelope(fade_in: int, fade_out: int) -> None:
    config = _small_config(fade_in_s=fade_in / 64, fade_out_s=fade_out / 64)
    output = generate_excitation(config)
    assert output.shape == (24,)
    assert np.count_nonzero(output[:3]) == 0
    assert np.count_nonzero(output[19:]) == 0
    if fade_out:
        assert output[18] == 0
    else:
        assert output[18] != 0
    _assert_waveform_samples(config, output, list(range(16)))


def test_half_sample_duration_uses_rounded_length_and_excludes_end_time() -> None:
    config = _small_config(
        sweep_duration_s=16.5 / 64, pre_silence_s=2.5 / 64, post_silence_s=0.49 / 64
    )
    output = generate_excitation(config)
    assert output.shape == (20,)  # 3無音＋17標本。終端t=Tを追加しない。
    assert config.sweep_duration_s == 16.5 / 64
    assert config.sample_counts().sweep_samples / config.sample_rate_hz == 17 / 64
    _assert_waveform_samples(config, output, list(range(17)))


def test_actual_output_reference_keeps_padding_and_exact_quantized_values() -> None:
    config = _small_config(fade_in_s=3 / 64, fade_out_s=5 / 64)
    output = generate_excitation(config)
    reference = excitation_reference(output)
    assert reference.dtype == np.float64
    assert reference.shape == output.shape
    np.testing.assert_array_equal(reference, output.astype(np.float64))
    assert not np.shares_memory(reference, output)
    output[4] = 0
    assert reference[4] != 0


def test_each_generation_owns_its_output() -> None:
    config = _small_config()
    first = generate_excitation(config)
    second = generate_excitation(config)
    np.testing.assert_array_equal(first, second)
    assert not np.shares_memory(first, second)
    first[:] = 0
    assert np.any(second != 0)


def test_analysis_passband_does_not_change_excitation() -> None:
    config = _small_config()
    changed = replace(config, passband_start_hz=3, passband_stop_hz=5)
    np.testing.assert_array_equal(generate_excitation(config), generate_excitation(changed))


def test_short_waveform_is_not_peak_rms_or_dc_normalized() -> None:
    config = _small_config(sweep_duration_s=2 / 64, pre_silence_s=0, post_silence_s=0)
    output = generate_excitation(config)
    assert output.shape == (2,)
    assert output[0] == 0
    assert 0 < output[1] < config.amplitude / 2
    assert np.mean(output) > 0
    _assert_waveform_samples(config, output, [0, 1])


@pytest.mark.parametrize("level", [-40.0, -20.0, -6.0, 0.0])
def test_level_scales_without_renormalization(level: float) -> None:
    config = _small_config(output_level_dbfs=level)
    _assert_waveform_samples(config, generate_excitation(config), list(range(16)))


@pytest.mark.parametrize(
    "changes",
    [
        {"output_level_dbfs": -1000.0},
        {"sweep_duration_s": 2 / 64, "fade_out_s": 2 / 64},
    ],
    ids=["float32-underflow", "fade-erases-only-nonzero-sample"],
)
def test_actual_zero_excitation_is_rejected(changes: dict[str, float]) -> None:
    config = _small_config(**changes)
    assert config.amplitude > 0  # 設定が有限・正でも実際の出力が零なら不成立。
    with pytest.raises(ValueError):
        generate_excitation(config)


@pytest.mark.parametrize("invalid", [None, {}, 48_000, True, np.zeros(2)])
def test_wrong_configuration_type_rejected(invalid: object) -> None:
    with pytest.raises(TypeError):
        generate_excitation(invalid)
