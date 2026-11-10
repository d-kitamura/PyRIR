"""設定の単位・既定値・整数化後の条件を、小さい独立な期待値で検査する。"""

import math
import sys
from dataclasses import FrozenInstanceError, replace

import pytest

from pyrir.config import (
    CalibrationConfig,
    DelayConfig,
    InverseConfig,
    MeasurementConfig,
    SampleCounts,
)


def small_config(**changes: float) -> MeasurementConfig:
    """8 Hzの例。小数時間と半標本を二進で正確に表せる条件を使う。"""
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


def test_approved_defaults_and_requested_units() -> None:
    config = MeasurementConfig()
    counts = config.sample_counts()
    assert counts == SampleCounts(
        sweep_samples=480_000,
        pre_silence_samples=48_000,
        post_silence_samples=192_000,
        fade_in_samples=480,
        fade_out_samples=480,
    )
    assert counts.total_samples == 720_000
    assert config.amplitude == pytest.approx(0.1)
    assert counts.sweep_samples / config.sample_rate_hz == 10.0
    assert InverseConfig().regularization_alpha == 1e-8
    assert InverseConfig().memory_budget_bytes == 4_294_967_296
    assert DelayConfig().search_start_s == -0.1
    assert DelayConfig().search_stop_s == 1.0
    assert CalibrationConfig().repetitions == 5


def test_half_sample_rounds_up_and_preserves_requested_seconds() -> None:
    # 2.5標本→3標本。Python roundの偶数丸め（2標本）ではない。
    config = small_config(sweep_duration_s=0.3125, pre_silence_s=0.0625)
    counts = config.sample_counts()
    assert counts.sweep_samples == 3
    assert counts.pre_silence_samples == 1
    assert counts.total_samples == 4
    assert config.sweep_duration_s == 0.3125
    assert counts.sweep_samples / config.sample_rate_hz == 0.375


def test_rounding_does_not_add_one_at_large_exact_integer() -> None:
    # +0.5を直接floatへ足すと、この値では整数が1増えてしまう。
    samples = 2**52 + 1
    if samples > sys.maxsize:
        pytest.skip("platform sample-index limit is smaller than this fixture")
    config = small_config(sweep_duration_s=samples / 8)
    assert config.sample_counts().sweep_samples == samples


@pytest.mark.parametrize("field", ["fade_in_s", "fade_out_s"])
def test_one_sample_fade_rejected_after_rounding(field: str) -> None:
    with pytest.raises(ValueError, match="fade lengths"):
        small_config(**{field: 0.125})


def test_fade_and_sweep_cross_constraints_after_rounding() -> None:
    config = small_config(sweep_duration_s=0.5, fade_in_s=0.25, fade_out_s=0.25)
    assert config.sample_counts().sweep_samples == 4
    with pytest.raises(ValueError, match="combined fade"):
        replace(config, sweep_duration_s=0.375)
    with pytest.raises(ValueError, match="at least 2"):
        small_config(sweep_duration_s=0.125)


@pytest.mark.parametrize(
    "changes",
    [
        {"sample_rate_hz": 0},
        {"sample_rate_hz": 40_000},
        {"start_frequency_hz": 0},
        {"start_frequency_hz": 25},
        {"passband_start_hz": 18_000},
        {"passband_stop_hz": 20_000},
        {"stop_frequency_hz": 24_000},
        {"pre_silence_s": -0.1},
        {"post_silence_s": -0.1},
        {"fade_in_s": -0.1},
        {"fade_out_s": -0.1},
        {"sweep_duration_s": -1},
        {"output_level_dbfs": 0.001},
        {"output_level_dbfs": -10_000},
    ],
)
def test_invalid_measurement_domains(changes: dict) -> None:
    with pytest.raises(ValueError):
        MeasurementConfig(**changes)


@pytest.mark.parametrize("value", [math.nan, math.inf, -math.inf, 10**1000])
def test_unrepresentable_measurement_values_rejected(value: float) -> None:
    with pytest.raises(ValueError):
        MeasurementConfig(sweep_duration_s=value)


@pytest.mark.parametrize("value", [True, "48000", 48_000 + 0j, None])
def test_non_real_measurement_inputs_are_not_silently_coerced(value: object) -> None:
    with pytest.raises(TypeError):
        MeasurementConfig(sample_rate_hz=value)


def test_count_overflow_is_configuration_error_without_allocation() -> None:
    with pytest.raises(ValueError, match="sample count"):
        MeasurementConfig(sweep_duration_s=1e308)
    with pytest.raises(ValueError, match="sample-index limit"):
        MeasurementConfig(sweep_duration_s=float(sys.maxsize))
    with pytest.raises(ValueError, match="total_samples"):
        SampleCounts(
            sweep_samples=2,
            pre_silence_samples=sys.maxsize,
            post_silence_samples=0,
            fade_in_samples=0,
            fade_out_samples=0,
        )


@pytest.mark.parametrize("value", [0, -1, math.nan, math.inf, -math.inf])
def test_regularization_requires_finite_positive_value(value: float) -> None:
    with pytest.raises(ValueError):
        InverseConfig(regularization_alpha=value)


@pytest.mark.parametrize(
    "factory,field",
    [(InverseConfig, "memory_budget_bytes"), (CalibrationConfig, "repetitions")],
)
def test_integer_settings_require_positive_integer(factory: type, field: str) -> None:
    for value in (0, -1):
        with pytest.raises(ValueError):
            factory(**{field: value})
    for value in (True, 5.0, "5"):
        with pytest.raises(TypeError):
            factory(**{field: value})


def test_delay_range_preserves_fraction_and_each_path_can_differ() -> None:
    electric = DelayConfig(search_start_s=-0.003, search_stop_s=0.0123)
    acoustic = replace(electric, search_start_s=0.02, search_stop_s=0.2)
    assert electric.search_stop_s == 0.0123
    assert acoustic.search_start_s == 0.02
    for changes in (
        {"search_start_s": 1.0},
        {"search_start_s": 1.1},
        {"search_stop_s": math.inf},
        {"search_start_s": math.nan},
    ):
        with pytest.raises(ValueError):
            DelayConfig(**changes)


def test_configuration_is_immutable_and_replacement_revalidates() -> None:
    config = MeasurementConfig()
    with pytest.raises(FrozenInstanceError):
        config.sample_rate_hz = 44_100
    updated = replace(config, sample_rate_hz=44_100)
    assert config.sample_counts().sweep_samples == 480_000
    assert updated.sample_counts().sweep_samples == 441_000
    with pytest.raises(ValueError, match="frequencies"):
        replace(config, sample_rate_hz=32_000)


def test_short_calibration_remains_valid_configuration_without_certification() -> None:
    # 1回は設定として許容されるが、反復安定性の認定をする機能ではない。
    assert CalibrationConfig(repetitions=1).repetitions == 1
