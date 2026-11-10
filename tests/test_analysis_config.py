"""派生IRの範囲・窓と、周波数表示の設定境界を検査する。"""

import math
import sys
from dataclasses import FrozenInstanceError, replace

import numpy as np
import pytest

from pyrir.config import IRWindowConfig, SpectrumConfig


def test_defaults_preserve_full_ir_and_have_no_implicit_phase_floor() -> None:
    window = IRWindowConfig()
    spectrum = SpectrumConfig()
    assert window.start_lag_samples is None
    assert window.stop_lag_samples is None
    assert window.taper_alpha == 0.0
    assert spectrum.fft_length is None
    assert spectrum.phase_min_magnitude == 0.0


@pytest.mark.parametrize(
    "start,stop",
    [(None, None), (None, -1), (1, None), (-5, -1), (0, 1), (-sys.maxsize, sys.maxsize)],
)
def test_signed_lag_bounds_allow_open_ends_without_array_allocation(
    start: int | None, stop: int | None
) -> None:
    config = IRWindowConfig(start_lag_samples=start, stop_lag_samples=stop)
    assert config.start_lag_samples == start
    assert config.stop_lag_samples == stop


@pytest.mark.parametrize("start,stop", [(0, 0), (1, 0), (-2, -3)])
def test_empty_or_reversed_lag_interval_is_rejected(start: int, stop: int) -> None:
    with pytest.raises(ValueError, match="start_lag_samples"):
        IRWindowConfig(start_lag_samples=start, stop_lag_samples=stop)


@pytest.mark.parametrize("field", ["start_lag_samples", "stop_lag_samples"])
def test_lag_bounds_reject_coercion_and_platform_overflow(field: str) -> None:
    for value in (True, np.bool_(False), 2.0, "2"):
        with pytest.raises(TypeError, match=field):
            IRWindowConfig(**{field: value})
    for value in (-sys.maxsize - 1, sys.maxsize + 1):
        with pytest.raises(ValueError, match=field):
            IRWindowConfig(**{field: value})


@pytest.mark.parametrize("alpha", [0.0, 0.5, 1.0])
def test_taper_fraction_accepts_rectangular_through_hann_endpoints(alpha: float) -> None:
    assert IRWindowConfig(taper_alpha=alpha).taper_alpha == alpha


@pytest.mark.parametrize("alpha", [-0.01, 1.01, math.nan, math.inf, -math.inf])
def test_taper_fraction_requires_finite_closed_unit_interval(alpha: float) -> None:
    with pytest.raises(ValueError, match="taper_alpha"):
        IRWindowConfig(taper_alpha=alpha)


@pytest.mark.parametrize("length", [1, 64, sys.maxsize])
def test_fft_length_is_a_positive_platform_integer_without_allocation(length: int) -> None:
    assert SpectrumConfig(fft_length=length).fft_length == length


@pytest.mark.parametrize("length", [0, -1, sys.maxsize + 1])
def test_fft_length_rejects_nonpositive_or_unrepresentable_values(length: int) -> None:
    with pytest.raises(ValueError, match="fft_length"):
        SpectrumConfig(fft_length=length)


@pytest.mark.parametrize("length", [True, np.bool_(False), 64.0, "64"])
def test_fft_length_does_not_coerce_noninteger_values(length: object) -> None:
    with pytest.raises(TypeError, match="fft_length"):
        SpectrumConfig(fft_length=length)


@pytest.mark.parametrize("minimum", [0.0, 0.01, 3.0])
def test_phase_threshold_is_linear_magnitude_and_may_exceed_unity(minimum: float) -> None:
    # 相対応答は単位ゲインを超えてよい。閾値をdBや[0,1]の割合と解釈しない。
    assert SpectrumConfig(phase_min_magnitude=minimum).phase_min_magnitude == minimum


@pytest.mark.parametrize("minimum", [-0.01, math.nan, math.inf, -math.inf])
def test_phase_threshold_requires_finite_nonnegative_value(minimum: float) -> None:
    with pytest.raises(ValueError, match="phase_min_magnitude"):
        SpectrumConfig(phase_min_magnitude=minimum)


@pytest.mark.parametrize(
    "factory,field", [(IRWindowConfig, "taper_alpha"), (SpectrumConfig, "phase_min_magnitude")]
)
def test_real_settings_reject_boolean_string_and_complex_values(factory: type, field: str) -> None:
    for value in (True, np.bool_(False), "0.5", 0.5 + 0j):
        with pytest.raises(TypeError, match=field):
            factory(**{field: value})


def test_numpy_scalars_are_normalized_to_builtin_numbers() -> None:
    window = IRWindowConfig(
        start_lag_samples=np.int64(-2),
        stop_lag_samples=np.int32(5),
        taper_alpha=np.float32(0.5),
    )
    spectrum = SpectrumConfig(fft_length=np.int64(64), phase_min_magnitude=np.float64(0.25))
    assert type(window.start_lag_samples) is int
    assert type(window.stop_lag_samples) is int
    assert type(window.taper_alpha) is float
    assert (window.start_lag_samples, window.stop_lag_samples, window.taper_alpha) == (-2, 5, 0.5)
    assert type(spectrum.fft_length) is int
    assert type(spectrum.phase_min_magnitude) is float
    assert (spectrum.fft_length, spectrum.phase_min_magnitude) == (64, 0.25)


def test_frozen_window_replacement_revalidates_without_modifying_original() -> None:
    config = IRWindowConfig(start_lag_samples=-2, stop_lag_samples=5)
    with pytest.raises(FrozenInstanceError):
        config.taper_alpha = 0.5
    updated = replace(config, taper_alpha=0.5, start_lag_samples=0)
    assert config.start_lag_samples == -2
    assert config.taper_alpha == 0.0
    assert updated.start_lag_samples == 0
    assert updated.taper_alpha == 0.5
    for changes in ({"start_lag_samples": 5}, {"taper_alpha": 1.1}):
        with pytest.raises(ValueError):
            replace(config, **changes)


def test_frozen_spectrum_replacement_revalidates_without_modifying_original() -> None:
    config = SpectrumConfig()
    with pytest.raises(FrozenInstanceError):
        config.fft_length = 64
    updated = replace(config, fft_length=64, phase_min_magnitude=0.01)
    assert config.fft_length is None
    assert config.phase_min_magnitude == 0.0
    assert updated.fft_length == 64
    assert updated.phase_min_magnitude == 0.01
    for changes in ({"fft_length": 0}, {"phase_min_magnitude": -0.01}):
        with pytest.raises(ValueError):
            replace(config, **changes)


@pytest.mark.parametrize("factory", [IRWindowConfig, SpectrumConfig])
def test_settings_require_named_arguments(factory: type) -> None:
    with pytest.raises(TypeError):
        factory(1)
