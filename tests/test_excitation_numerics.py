"""極端な数値条件の停止と、狭帯域・微小な実出力の境界を検証する。

巨大配列は実際には確保しない。設定として有効な値を渡し、確保関数を
禁止したまま表現上限の検査に到達することを確認する。
"""

import math
import sys

import numpy as np
import pytest

from pyrir import excitation
from pyrir.arrays import excitation_reference
from pyrir.config import MeasurementConfig


def _compact_config(**changes: float) -> MeasurementConfig:
    values = {
        "sample_rate_hz": 8.0,
        "start_frequency_hz": 0.25,
        "passband_start_hz": 0.5,
        "passband_stop_hz": 2.0,
        "stop_frequency_hz": 3.0,
        "sweep_duration_s": 1.0,
        "pre_silence_s": 0.0,
        "post_silence_s": 0.0,
        "fade_in_s": 0.0,
        "fade_out_s": 0.0,
    }
    return MeasurementConfig(**(values | changes))


@pytest.fixture
def forbid_allocations(monkeypatch: pytest.MonkeyPatch) -> None:
    """事前検査より先に配列生成を試みたら、例外の種類を問わず失敗させる。"""

    def unexpected_allocation(*args: object, **kwargs: object) -> None:
        raise AssertionError("array allocation attempted before rejecting configuration")

    monkeypatch.setattr(excitation.np, "arange", unexpected_allocation)
    monkeypatch.setattr(excitation.np, "zeros", unexpected_allocation)


def test_overflowing_frequency_ratio_fails_before_allocation(forbid_allocations: None) -> None:
    config = _compact_config(start_frequency_hz=1e-310)
    assert math.isinf(config.stop_frequency_hz / config.start_frequency_hz)
    with pytest.raises(ValueError, match="frequency ratio"):
        excitation.generate_excitation(config)


@pytest.mark.parametrize(
    "start,stop",
    [(1e-10, 1e298), (1e-30, 1e278)],
    ids=["subnormal-normalized-frequency", "zero-normalized-frequency"],
)
def test_underresolved_normalized_frequency_fails_before_allocation(
    start: float, stop: float, forbid_allocations: None
) -> None:
    config = _compact_config(
        sample_rate_hz=1e308,
        start_frequency_hz=start,
        passband_start_hz=1.0,
        passband_stop_hz=stop / 10,
        stop_frequency_hz=stop,
        sweep_duration_s=8e-307,
    )
    assert config.sample_counts().sweep_samples == 80
    assert math.isfinite(stop / start)
    assert start / config.sample_rate_hz < np.finfo(np.float64).tiny
    with pytest.raises(ValueError, match="too small for float64 phase"):
        excitation.generate_excitation(config)


@pytest.mark.parametrize("array", ["float64-sweep", "float32-output"])
def test_byte_count_limit_fails_before_allocation(array: str, forbid_allocations: None) -> None:
    if array == "float64-sweep":
        # sys.maxsize=2**k−1なので境界を一つ越えた値は2の冪で正確に表せる。
        samples = sys.maxsize // 8 + 1
        config = _compact_config(sweep_duration_s=samples / 8)
        assert config.sample_counts().sweep_samples == samples
    else:
        pre_samples = sys.maxsize // 4 + 1
        config = _compact_config(pre_silence_s=pre_samples / 8)
        assert config.sample_counts().pre_silence_samples == pre_samples
    with pytest.raises(MemoryError, match="byte count"):
        excitation.generate_excitation(config)


def test_inexact_float64_indices_fail_before_allocation(forbid_allocations: None) -> None:
    samples = 2**53 + 2  # floatで正確に設定できる、整数列の連続表現限界より大きい値。
    if samples > sys.maxsize // 8:
        pytest.skip("platform byte limit is below the float64 integer-index limit")
    config = _compact_config(sweep_duration_s=samples / 8)
    assert config.sample_counts().sweep_samples == samples
    with pytest.raises(ValueError, match="exact float64 integer representation"):
        excitation.generate_excitation(config)


def test_allocator_failure_propagates_without_shortening(monkeypatch: pytest.MonkeyPatch) -> None:
    requested_lengths = []

    def refuse_allocation(samples: int, **kwargs: object) -> None:
        requested_lengths.append(samples)
        raise MemoryError("simulated allocator refusal")

    monkeypatch.setattr(excitation.np, "arange", refuse_allocation)
    config = _compact_config()
    with pytest.raises(MemoryError, match="simulated allocator refusal"):
        excitation.generate_excitation(config)
    assert requested_lengths == [config.sample_counts().sweep_samples]


def test_narrow_band_phase_obeys_integrated_frequency_bounds() -> None:
    # 隣り合うfloatを4個使い、帯域の大小条件を保ったままrを1へ近付ける。
    frequencies = [1000.0]
    for _ in range(3):
        frequencies.append(math.nextafter(frequencies[-1], math.inf))
    config = _compact_config(
        sample_rate_hz=8000.0,
        start_frequency_hz=frequencies[0],
        passband_start_hz=frequencies[1],
        passband_stop_hz=frequencies[2],
        stop_frequency_hz=frequencies[3],
        sweep_duration_s=0.01,
    )
    phase = excitation._phase_radians(config, config.sample_counts().sweep_samples)
    for index, actual in enumerate(phase):
        time_s = index / config.sample_rate_hz
        base = math.tau * config.start_frequency_hz * time_s
        # flo≤f(t)≤fhiより、位相と定周波数floの積分との差はこの幅以下。
        # 期待値にlog/expm1を使わない。64 epsは他の位相試験と同じ事前予算。
        frequency_bound = math.tau * (frequencies[-1] - frequencies[0]) * time_s
        rounding_budget = 64 * np.finfo(np.float64).eps * max(1.0, abs(base))
        assert -rounding_budget <= actual - base <= frequency_bound + rounding_budget


def test_nonzero_subnormal_float32_output_is_preserved() -> None:
    config = _compact_config(output_level_dbfs=-880.0)
    with np.errstate(all="raise"):
        output = excitation.generate_excitation(config)
        reference = excitation_reference(output)
    assert np.any(output != 0)
    assert np.max(np.abs(output)) < np.finfo(np.float32).tiny
    np.testing.assert_array_equal(reference, output.astype(np.float64))
    assert float(np.dot(reference, reference)) > 0
