"""既知の標本列から、切出し・窓・未補正時刻と処理差を独立に検証する。

窓の期待値はSciPyの窓関数を呼ばず、標本位置を用いる余弦の定義から作る。
変更ノルムは元の全長IRとの比較であり、測定精度や除去エネルギーではない。
"""

import math
from dataclasses import FrozenInstanceError, replace

import numpy as np
import pytest

from pyrir import windowing
from pyrir.config import IRWindowConfig, MeasurementConfig
from pyrir.excitation import generate_excitation
from pyrir.inverse import ImpulseResponse, design_inverse, estimate_impulse_response
from pyrir.windowing import IRView, WindowingMemoryError, prepare_impulse_response

_WINDOW_ABSOLUTE_TOLERANCE = 5e-15
_NORM_RELATIVE_TOLERANCE = 5e-15


@pytest.fixture(scope="module")
def compact_response() -> ImpulseResponse:
    """受入済みの実逆設計を使い、後続の窓試験だけ既知標本列へ差し替える。"""
    config = MeasurementConfig(
        sample_rate_hz=1024.0,
        start_frequency_hz=32.0,
        passband_start_hz=64.0,
        passband_stop_hz=400.0,
        stop_frequency_hz=450.0,
        sweep_duration_s=256 / 1024,
        pre_silence_s=0.0,
        post_silence_s=0.0,
        fade_in_s=2 / 1024,
        fade_out_s=2 / 1024,
    )
    output = generate_excitation(config)
    design = design_inverse(output, config, recording_samples=output.size)
    return estimate_impulse_response(output, design)


def _known_source(response: ImpulseResponse, taps: dict[int, float]) -> ImpulseResponse:
    """ラグを明記した人工列。配列長・逆処理の既知Dは実際の結果と共通。"""
    samples = np.zeros(response.samples.size, dtype=np.float64)
    for lag, value in taps.items():
        samples[lag + response.offset_samples] = value
    samples.flags.writeable = False
    return replace(response, samples=samples)


def _scalar_tukey(index: int, length: int, alpha: float) -> float:
    """対称窓の標本位置x=n/(N−1)から、両端の半余弦を直接計算する。"""
    if alpha == 0:
        return 1.0
    position = index / (length - 1)
    if position < alpha / 2:
        return (1 + math.cos(math.pi * (2 * position / alpha - 1))) / 2
    if position > 1 - alpha / 2:
        return (1 + math.cos(math.pi * (2 * position / alpha - 2 / alpha + 1))) / 2
    return 1.0


def _finite_sum(samples: np.ndarray, first_lag: int, frequency_hz: float) -> complex:
    """製品FFTとは独立な有限指数和。切出し後も元のラグを使う。"""
    omega = math.tau * frequency_hz / 1024
    return complex(
        math.fsum(
            float(value) * math.cos(omega * (first_lag + index))
            for index, value in enumerate(samples)
        ),
        math.fsum(
            -float(value) * math.sin(omega * (first_lag + index))
            for index, value in enumerate(samples)
        ),
    )


def test_default_keeps_full_ir_scale_and_known_time_origin(compact_response):
    source = _known_source(compact_response, {-3: 0.25, 0: 2.0, 7: -0.5})
    view = prepare_impulse_response(source)

    assert isinstance(view, IRView)
    assert view.source is source
    assert view.config == IRWindowConfig()
    assert view.first_lag_samples == -source.offset_samples
    assert view.stop_lag_samples == source.samples.size - source.offset_samples
    assert view.source_start_index == 0
    assert view.source_stop_index == source.samples.size
    assert view.sample_rate_hz == 1024.0
    assert not view.is_modified
    assert view.modification_l1_norm == view.modification_l2_norm == 0
    np.testing.assert_array_equal(view.samples, source.samples)
    np.testing.assert_array_equal(view.window_weights, np.ones(source.samples.size))
    expected_times = np.array(
        [(index - source.offset_samples) / 1024 for index in range(source.samples.size)]
    )
    np.testing.assert_array_equal(view.times_s, expected_times)
    assert view.times_s[source.offset_samples] == 0


def test_result_owns_readonly_arrays_and_keeps_source_unchanged(compact_response):
    source = _known_source(compact_response, {-2: 1.0, 0: -0.5, 4: 0.125})
    source_copy = source.samples.copy()
    recording_copy = source.recording.copy()
    config = IRWindowConfig(start_lag_samples=-2, stop_lag_samples=5, taper_alpha=0.5)
    view = prepare_impulse_response(source, config)

    assert view.config is config
    for values in (view.samples, view.window_weights, view.times_s):
        assert values.dtype == np.dtype(np.float64)
        assert values.flags.owndata and values.flags.c_contiguous
        assert not values.flags.writeable
        assert not np.shares_memory(values, source.samples)
        with pytest.raises(ValueError):
            values[0] = 99
    assert not np.shares_memory(view.samples, view.window_weights)
    with pytest.raises(FrozenInstanceError):
        view.first_lag_samples = 0
    np.testing.assert_array_equal(source.samples, source_copy)
    np.testing.assert_array_equal(source.recording, recording_copy)


@pytest.mark.parametrize("start, stop", [(-3, 8), (-8, -1), (1, 9)])
def test_crop_is_half_open_and_does_not_rezero_time(compact_response, start, stop):
    source = _known_source(compact_response, {-3: 0.25, 0: 1.0, 2: -0.5, 7: 0.125})
    config = IRWindowConfig(start_lag_samples=start, stop_lag_samples=stop)
    view = prepare_impulse_response(source, config)
    first_index, stop_index = start + source.offset_samples, stop + source.offset_samples

    assert view.first_lag_samples == start
    assert view.stop_lag_samples == stop
    assert view.source_start_index == first_index
    assert view.source_stop_index == stop_index
    assert view.samples.size == stop - start
    assert view.is_modified
    np.testing.assert_array_equal(view.samples, source.samples[first_index:stop_index])
    np.testing.assert_array_equal(view.times_s, np.array(list(range(start, stop))) / 1024)


@pytest.mark.parametrize("omit_start", [True, False])
def test_omitted_endpoint_means_original_ir_endpoint(compact_response, omit_start):
    config = (
        IRWindowConfig(stop_lag_samples=3) if omit_start else IRWindowConfig(start_lag_samples=-3)
    )
    view = prepare_impulse_response(compact_response, config)
    if omit_start:
        assert view.source_start_index == 0
        assert view.stop_lag_samples == 3
    else:
        assert view.first_lag_samples == -3
        assert view.source_stop_index == compact_response.samples.size


@pytest.mark.parametrize("alpha", [0.0, 0.25, 0.5, 1.0])
@pytest.mark.parametrize("length", [9, 10])
def test_tukey_matches_independent_cosine_and_keeps_amplitude(compact_response, alpha, length):
    start = -4
    source = _known_source(compact_response, {lag: 2.0 for lag in range(start, start + length)})
    view = prepare_impulse_response(
        source,
        IRWindowConfig(start_lag_samples=start, stop_lag_samples=start + length, taper_alpha=alpha),
    )
    weights = np.array([_scalar_tukey(index, length, alpha) for index in range(length)])
    np.testing.assert_allclose(
        view.window_weights, weights, rtol=0, atol=_WINDOW_ABSOLUTE_TOLERANCE
    )
    np.testing.assert_allclose(view.samples, 2 * weights, rtol=0, atol=2e-14)
    np.testing.assert_allclose(
        view.window_weights, view.window_weights[::-1], rtol=0, atol=_WINDOW_ABSOLUTE_TOLERANCE
    )
    if alpha > 0:
        assert view.samples[0] == view.samples[-1] == 0
        assert float(view.samples.sum()) < 2 * length


@pytest.mark.parametrize("alpha", [np.nextafter(0.0, 1.0), 1e-320, 1e-300, 1e-16])
def test_tiny_positive_taper_keeps_mathematical_endpoints(compact_response, alpha):
    # どんな正のalphaでも両端は0。内部標本が全て平坦部にある場合は、
    # alphaによる除算や「ほぼ矩形」とする丸めをせず、この厳密な形になる。
    source = _known_source(compact_response, {lag: 2.0 for lag in range(9)})
    view = prepare_impulse_response(
        source, IRWindowConfig(start_lag_samples=0, stop_lag_samples=9, taper_alpha=alpha)
    )
    expected = np.array([0.0, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 0.0])
    np.testing.assert_array_equal(view.window_weights, expected)
    np.testing.assert_array_equal(view.samples, 2 * expected)


@pytest.mark.parametrize("length", [3, 9, 10])
def test_first_interior_sample_on_taper_boundary_has_unit_weight(compact_response, length):
    # alpha/2 = 1/(N−1)では最初・最後の内部標本が平坦部の境界になる。
    # N=3ではalpha=1の最短Hann窓であり、中央標本だけを保持する。
    source = _known_source(compact_response, {lag: 2.0 for lag in range(length)})
    view = prepare_impulse_response(
        source,
        IRWindowConfig(start_lag_samples=0, stop_lag_samples=length, taper_alpha=2 / (length - 1)),
    )
    expected = np.array([0.0, *([1.0] * (length - 2)), 0.0])
    np.testing.assert_array_equal(view.window_weights, expected)
    np.testing.assert_array_equal(view.samples, 2 * expected)


def test_modification_norms_include_crop_and_taper_and_bound_fourier_difference(compact_response):
    taps = {-20: 0.125, -4: 0.25, -3: -0.5, 0: 1.0, 3: 0.75, 4: -0.125, 30: -0.0625}
    source = _known_source(compact_response, taps)
    view = prepare_impulse_response(
        source, IRWindowConfig(start_lag_samples=-4, stop_lag_samples=5, taper_alpha=1.0)
    )
    errors = [
        value * (1 - _scalar_tukey(lag + 4, 9, 1.0)) if -4 <= lag < 5 else value
        for lag, value in taps.items()
    ]
    expected_l1 = math.fsum(abs(value) for value in errors)
    expected_l2 = math.sqrt(math.fsum(value * value for value in errors))
    assert view.modification_l1_norm == pytest.approx(
        expected_l1, rel=_NORM_RELATIVE_TOLERANCE, abs=0
    )
    assert view.modification_l2_norm == pytest.approx(
        expected_l2, rel=_NORM_RELATIVE_TOLERANCE, abs=0
    )
    for frequency in (0.0, 17.3, 128.125, 450.0, 512.0):
        original = _finite_sum(source.samples, -source.offset_samples, frequency)
        processed = _finite_sum(view.samples, view.first_lag_samples, frequency)
        assert abs(original - processed) <= expected_l1 + 2e-14


@pytest.mark.parametrize("value", [1e-200, 1e200])
def test_modification_l2_is_stable_outside_square_dynamic_range(compact_response, value):
    source = _known_source(compact_response, {-1: value, 0: -value})
    view = prepare_impulse_response(source, IRWindowConfig(start_lag_samples=1, stop_lag_samples=2))
    assert view.modification_l1_norm == pytest.approx(2 * value, rel=5e-15, abs=0)
    assert view.modification_l2_norm == pytest.approx(math.hypot(value, value), rel=5e-15, abs=0)


def test_zero_ir_can_be_processed_without_claiming_identity(compact_response):
    source = _known_source(compact_response, {})
    view = prepare_impulse_response(
        source, IRWindowConfig(start_lag_samples=-4, stop_lag_samples=5, taper_alpha=1)
    )
    assert view.is_modified
    assert view.modification_l1_norm == view.modification_l2_norm == 0
    np.testing.assert_array_equal(view.samples, np.zeros(9))


@pytest.mark.parametrize("length", [1, 2])
def test_short_rectangular_selection_is_valid_but_positive_taper_is_rejected(
    compact_response, length
):
    source = _known_source(compact_response, {0: 1.0, 1: -0.5})
    config = IRWindowConfig(start_lag_samples=0, stop_lag_samples=length)
    view = prepare_impulse_response(source, config)
    np.testing.assert_array_equal(view.samples, np.array([1.0, -0.5])[:length])
    with pytest.raises(ValueError):
        prepare_impulse_response(source, replace(config, taper_alpha=0.01))


@pytest.mark.parametrize("case", ["below", "above", "empty_before", "empty_after"])
def test_crop_outside_original_ir_is_rejected_without_clamping(compact_response, case):
    first = -compact_response.offset_samples
    stop = compact_response.samples.size - compact_response.offset_samples
    configs = {
        "below": IRWindowConfig(start_lag_samples=first - 1),
        "above": IRWindowConfig(stop_lag_samples=stop + 1),
        "empty_before": IRWindowConfig(stop_lag_samples=first),
        "empty_after": IRWindowConfig(start_lag_samples=stop),
    }
    with pytest.raises(ValueError):
        prepare_impulse_response(compact_response, configs[case])


def test_explicit_full_bounds_still_mean_identity(compact_response):
    config = IRWindowConfig(
        start_lag_samples=-compact_response.offset_samples,
        stop_lag_samples=compact_response.samples.size - compact_response.offset_samples,
    )
    view = prepare_impulse_response(compact_response, config)
    assert not view.is_modified
    assert view.modification_l1_norm == view.modification_l2_norm == 0


@pytest.mark.parametrize(
    "samples, error",
    [
        (np.array([np.nan]), ValueError),
        (np.array([np.inf]), ValueError),
        (np.array([], dtype=float), ValueError),
        (np.zeros((2, 1)), ValueError),
        (np.array([1, 2]), TypeError),
        (np.array([1 + 0j]), TypeError),
        ([1.0, 2.0], TypeError),
    ],
)
def test_invalid_source_sample_boundary_is_not_silently_coerced(compact_response, samples, error):
    with pytest.raises(error):
        prepare_impulse_response(replace(compact_response, samples=samples))


def test_wrong_source_and_config_types_are_rejected(compact_response):
    with pytest.raises(TypeError):
        prepare_impulse_response(compact_response.samples)
    with pytest.raises(TypeError):
        prepare_impulse_response(compact_response, {"start_lag_samples": 0})


def test_workspace_budget_rejects_before_copy_window_or_time_allocation(
    compact_response, monkeypatch
):
    inverse_config = replace(compact_response.design.inverse_config, memory_budget_bytes=1)
    source = replace(
        compact_response, design=replace(compact_response.design, inverse_config=inverse_config)
    )
    config = IRWindowConfig(start_lag_samples=-3, stop_lag_samples=4, taper_alpha=0.5)

    def unexpected_allocation(*args, **kwargs):
        pytest.fail("workspace rejection must happen before derived-array allocation")

    monkeypatch.setattr(windowing.np, "array", unexpected_allocation)
    monkeypatch.setattr(windowing.np, "arange", unexpected_allocation)
    monkeypatch.setattr(windowing.windows, "tukey", unexpected_allocation)
    with pytest.raises(WindowingMemoryError) as caught:
        prepare_impulse_response(source, config)
    assert caught.value.memory_budget_bytes == 1
    assert caught.value.estimated_workspace_bytes == 64 * source.samples.size + 64 * 7


def test_workspace_estimate_uses_full_source_and_selected_lengths(compact_response):
    view = prepare_impulse_response(
        compact_response, IRWindowConfig(start_lag_samples=-2, stop_lag_samples=3)
    )
    assert view.estimated_workspace_bytes == 64 * compact_response.samples.size + 64 * 5


def test_unrepresentable_integer_time_origin_is_rejected(compact_response):
    source = replace(
        compact_response, design=replace(compact_response.design, offset_samples=2**53 + 1)
    )
    with pytest.raises(ValueError):
        prepare_impulse_response(source)
