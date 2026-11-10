"""既知の有限列と独立な直接和から、周波数応答の尺度と時間原点を確認する。

小さい解析列の許容誤差は事前に1e-12×max(1,L1)とする。逆設計を含む
統合試験ではP1の1e-4+1e-10を使い、FFT算術と設計誤差を混同しない。
"""

import math
import sys
from dataclasses import FrozenInstanceError, replace

import numpy as np
import pytest
from scipy import fft

from pyrir import analysis
from pyrir.config import IRWindowConfig, MeasurementConfig, SpectrumConfig
from pyrir.excitation import generate_excitation
from pyrir.inverse import ImpulseResponse, design_inverse, estimate_impulse_response
from pyrir.windowing import IRView, prepare_impulse_response

_FINITE_SUM_ERROR = 1e-12
_SYSTEM_ERROR_LIMIT = 1e-4 + 1e-10


@pytest.fixture(scope="module")
def source() -> ImpulseResponse:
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
    return estimate_impulse_response(design.excitation, design)


def _view(source: ImpulseResponse, values: np.ndarray, first_lag: int = 0) -> IRView:
    """構造が有効な原IRに数学的な列を置く。逆設計の合格を再主張しない。"""
    synthetic = np.zeros_like(source.samples)
    first_index = first_lag + source.offset_samples
    synthetic[first_index : first_index + values.size] = values
    synthetic.flags.writeable = False
    return prepare_impulse_response(
        replace(source, samples=synthetic),
        IRWindowConfig(start_lag_samples=first_lag, stop_lag_samples=first_lag + values.size),
    )


def _direct_sum(values: np.ndarray, first_lag: int, frequency_hz: float) -> complex:
    """FFT・製品実装を使わず実部/虚部の有限和をmath.fsumで求める。"""
    omega = math.tau * frequency_hz / 1024
    real = math.fsum(
        float(value) * math.cos(omega * (first_lag + index)) for index, value in enumerate(values)
    )
    imag = math.fsum(
        -float(value) * math.sin(omega * (first_lag + index)) for index, value in enumerate(values)
    )
    return complex(real, imag)


def _tolerance(values: np.ndarray) -> float:
    return _FINITE_SUM_ERROR * max(1.0, math.fsum(abs(float(value)) for value in values))


def _with_budget(view: IRView, budget: int) -> IRView:
    design = replace(
        view.source.design,
        inverse_config=replace(view.source.design.inverse_config, memory_budget_bytes=budget),
    )
    return replace(view, source=replace(view.source, design=design))


@pytest.mark.parametrize("gain", [0.125, -0.75, 2.0])
@pytest.mark.parametrize("first_lag", [-37, 0, 13])
@pytest.mark.parametrize("length", [16, 17])
def test_single_impulse_keeps_gain_and_signed_time_origin(
    source: ImpulseResponse, gain: float, first_lag: int, length: int
) -> None:
    values = np.array([gain])
    view = _view(source, values, first_lag)
    result = analysis.frequency_response(view, SpectrumConfig(fft_length=length))
    expected = np.array([_direct_sum(values, first_lag, f) for f in result.frequencies_hz])
    np.testing.assert_allclose(result.values, expected, rtol=0, atol=_tolerance(values))
    np.testing.assert_allclose(np.abs(result.values), abs(gain), rtol=0, atol=1e-12)
    np.testing.assert_allclose(result.magnitude_db, 20 * math.log10(abs(gain)), rtol=0, atol=1e-12)
    assert np.all(result.phase_defined)
    assert np.all(np.abs(result.phase_rad) <= math.pi)
    # ±πは同じ角度なので、分岐端点の符号に依存せず複素位相を比較する。
    np.testing.assert_allclose(
        np.exp(1j * result.phase_rad), expected / abs(gain), rtol=0, atol=1e-12
    )
    assert view.first_lag_samples == first_lag
    assert view.times_s[0] == first_lag / 1024


@pytest.mark.parametrize("first_lag", [-37, 0, 13])
@pytest.mark.parametrize("length", [16, 17, 32, 33])
def test_sparse_fir_matches_independent_sum_at_every_fft_bin(
    source: ImpulseResponse, first_lag: int, length: int
) -> None:
    values = np.array([0.8, 0.0, -0.2, 0.0, 0.0, 0.03])
    result = analysis.frequency_response(
        _view(source, values, first_lag), SpectrumConfig(fft_length=length)
    )
    expected = np.array([_direct_sum(values, first_lag, f) for f in result.frequencies_hz])
    np.testing.assert_allclose(result.values, expected, rtol=0, atol=_tolerance(values))
    np.testing.assert_allclose(
        result.magnitude_db, 20 * np.log10(np.abs(expected)), rtol=0, atol=1e-12
    )


def test_cosine_dft_has_no_one_sided_amplitude_doubling(source: ImpulseResponse) -> None:
    values = np.cos(math.tau * np.arange(8) / 8)
    result = analysis.frequency_response(_view(source, values), SpectrumConfig(fft_length=8))
    assert result.values[1] == pytest.approx(4.0, rel=0, abs=1e-12)
    assert result.magnitude_db[1] == pytest.approx(20 * math.log10(4), abs=1e-12)


def test_exact_zero_has_negative_infinite_db_and_undefined_phase(source: ImpulseResponse) -> None:
    result = analysis.frequency_response(
        _view(source, np.zeros(7), -3), SpectrumConfig(fft_length=32)
    )
    assert np.all(result.values == 0)
    assert np.all(np.isneginf(result.magnitude_db))
    assert not np.any(result.phase_defined)
    assert np.all(np.isnan(result.phase_rad))
    assert np.any(result.passband_mask)


def test_phase_threshold_is_strict_and_independent_of_passband(source: ImpulseResponse) -> None:
    view = _view(source, np.array([0.25]))
    at_limit = analysis.frequency_response(
        view, SpectrumConfig(fft_length=128, phase_min_magnitude=0.25)
    )
    below_limit = analysis.frequency_response(
        view,
        SpectrumConfig(fft_length=128, phase_min_magnitude=math.nextafter(0.25, 0)),
    )
    assert not np.any(at_limit.phase_defined)
    assert np.all(np.isnan(at_limit.phase_rad))
    assert np.all(below_limit.phase_defined)
    assert np.all(below_limit.phase_rad == 0)
    np.testing.assert_array_equal(at_limit.values, below_limit.values)
    np.testing.assert_array_equal(at_limit.magnitude_db, below_limit.magnitude_db)
    np.testing.assert_array_equal(at_limit.passband_mask, below_limit.passband_mask)
    expected_band = (below_limit.frequencies_hz >= 64) & (below_limit.frequencies_hz <= 400)
    np.testing.assert_array_equal(below_limit.passband_mask, expected_band)
    assert below_limit.passband_mask[8] and below_limit.passband_mask[50]
    assert not below_limit.passband_mask[0] and not below_limit.passband_mask[-1]
    assert below_limit.phase_defined[0] and below_limit.phase_defined[-1]


def test_padding_preserves_response_at_common_bins_and_keeps_ir(source: ImpulseResponse) -> None:
    view = _view(source, np.array([0.8, 0, -0.2, 0.03]), -3)
    samples = view.samples.copy()
    times = view.times_s.copy()
    coarse = analysis.frequency_response(view, SpectrumConfig(fft_length=16))
    fine = analysis.frequency_response(view, SpectrumConfig(fft_length=32))
    np.testing.assert_array_equal(coarse.frequencies_hz, fine.frequencies_hz[::2])
    np.testing.assert_allclose(coarse.values, fine.values[::2], rtol=0, atol=1e-12)
    assert coarse.frequency_spacing_hz == 2 * fine.frequency_spacing_hz == 64
    np.testing.assert_array_equal(view.samples, samples)
    np.testing.assert_array_equal(view.times_s, times)
    assert coarse.view is fine.view is view


@pytest.mark.parametrize("length", [1, 16, 17])
def test_frequency_axis_includes_nyquist_only_for_even_fft(
    source: ImpulseResponse, length: int
) -> None:
    result = analysis.frequency_response(
        _view(source, np.array([1.0])), SpectrumConfig(fft_length=length)
    )
    expected = np.arange(length // 2 + 1) * (1024 / length)
    np.testing.assert_allclose(result.frequencies_hz, expected, rtol=0, atol=1e-12)
    assert result.values.shape == (length // 2 + 1,)
    if length % 2 == 0:
        assert result.frequencies_hz[-1] == 512
    else:
        assert result.frequencies_hz[-1] < 512


def test_automatic_fft_length_and_resource_metadata(source: ImpulseResponse) -> None:
    view = _view(source, np.arange(17, dtype=np.float64), -9)
    result = analysis.frequency_response(view)
    assert result.fft_length == fft.next_fast_len(view.samples.size, real=True)
    assert result.fft_length >= view.samples.size
    assert result.config == SpectrumConfig()
    assert result.estimated_workspace_bytes == 96 * result.fft_length + 32 * view.samples.size


def test_result_arrays_are_owned_readonly_and_inputs_are_unchanged(source: ImpulseResponse) -> None:
    view = _view(source, np.array([1.0, -0.2, 0.1]), -3)
    inputs = (view.samples, view.window_weights, view.times_s, view.source.samples)
    originals = tuple(array.copy() for array in inputs)
    result = analysis.frequency_response(view, SpectrumConfig(fft_length=17))
    arrays = (
        (result.frequencies_hz, np.float64),
        (result.values, np.complex128),
        (result.magnitude_db, np.float64),
        (result.phase_rad, np.float64),
        (result.phase_defined, np.bool_),
        (result.passband_mask, np.bool_),
    )
    for array, dtype in arrays:
        assert array.dtype == dtype
        assert array.flags.owndata and array.flags.c_contiguous
        assert not array.flags.writeable
        with pytest.raises(ValueError):
            array[0] = 0
        for original in inputs:
            assert not np.shares_memory(array, original)
    for original, snapshot in zip(inputs, originals, strict=True):
        np.testing.assert_array_equal(original, snapshot)
    with pytest.raises(FrozenInstanceError):
        result.fft_length = 1


def test_fft_cannot_silently_truncate_the_ir(source: ImpulseResponse) -> None:
    with pytest.raises(ValueError, match="at least"):
        analysis.frequency_response(_view(source, np.ones(8)), SpectrumConfig(fft_length=7))


def test_resource_budget_is_checked_before_fft_or_buffer_allocation(
    source: ImpulseResponse, monkeypatch: pytest.MonkeyPatch
) -> None:
    view = _with_budget(_view(source, np.array([1.0, 0.1]), -1), 1)

    def forbid_work(*args: object, **kwargs: object) -> None:
        raise AssertionError("FFT/work allocation attempted before budget rejection")

    monkeypatch.setattr(analysis.np, "zeros", forbid_work)
    monkeypatch.setattr(analysis.fft, "rfft", forbid_work)
    with pytest.raises(analysis.SpectrumMemoryError) as caught:
        analysis.frequency_response(view, SpectrumConfig(fft_length=32))
    assert caught.value.estimated_workspace_bytes == 96 * 32 + 32 * 2
    assert caught.value.memory_budget_bytes == 1


def test_exact_budget_is_accepted(source: ImpulseResponse) -> None:
    required = 96 * 32 + 32 * 2
    view = _with_budget(_view(source, np.array([1.0, 0.1]), -1), required)
    result = analysis.frequency_response(view, SpectrumConfig(fft_length=32))
    assert result.estimated_workspace_bytes == required


def test_platform_oversize_fft_is_rejected_without_allocation(source: ImpulseResponse) -> None:
    with pytest.raises(MemoryError):
        analysis.frequency_response(
            _view(source, np.array([1.0])), SpectrumConfig(fft_length=sys.maxsize)
        )


def test_explicit_api_types_and_invalid_view_coordinates(source: ImpulseResponse) -> None:
    view = _view(source, np.array([1.0]))
    with pytest.raises(TypeError, match="IRView"):
        analysis.frequency_response(source)
    with pytest.raises(TypeError, match="SpectrumConfig"):
        analysis.frequency_response(view, {})
    with pytest.raises(ValueError, match="lag interval"):
        analysis.frequency_response(replace(view, stop_lag_samples=2))
    with pytest.raises(TypeError):
        analysis.frequency_response(replace(view, first_lag_samples=True))


@pytest.mark.parametrize("value", [np.nan, np.inf, -np.inf])
def test_nonfinite_samples_are_rejected(source: ImpulseResponse, value: float) -> None:
    view = _view(source, np.array([1.0]))
    with pytest.raises(ValueError):
        analysis.frequency_response(replace(view, samples=np.array([value])))


def test_finite_input_with_overflowing_response_fails_explicitly(source: ImpulseResponse) -> None:
    view = _view(source, np.array([1e308, 1e308]))
    with pytest.raises(ValueError, match="nonfinite|float64"):
        analysis.frequency_response(view, SpectrumConfig(fft_length=2))


def test_full_product_ir_matches_known_fir_in_passband(source: ImpulseResponse) -> None:
    # 実励振→既知FIR→実逆畳み込み→無加工IR→周波数応答を通す統合試験。
    taps = np.zeros(138)
    taps[[0, 13, 137]] = [0.8, -0.2, 0.03]
    recording = np.convolve(source.design.excitation, taps)
    estimated = estimate_impulse_response(recording, source.design)
    view = prepare_impulse_response(estimated)
    result = analysis.frequency_response(view)
    frequencies = result.frequencies_hz[result.passband_mask]
    expected = np.array([_direct_sum(taps, 0, f) for f in frequencies])
    scale = math.fsum(abs(float(tap)) for tap in taps)
    assert np.max(np.abs(result.values[result.passband_mask] - expected)) / scale <= (
        _SYSTEM_ERROR_LIMIT
    )
    assert not view.is_modified
    assert view.first_lag_samples == -estimated.offset_samples
    np.testing.assert_array_equal(view.samples, estimated.samples)


def test_finite_crop_bias_is_visible_and_bounded_by_recorded_l1(source: ImpulseResponse) -> None:
    # 遅い反射を切ると周波数応答が変わる。ゼロ埋めや逆カーネル除算で復元しない。
    values = np.zeros(14)
    values[[0, 13]] = [0.8, 0.2]
    full = _view(source, values)
    cropped = prepare_impulse_response(
        full.source, IRWindowConfig(start_lag_samples=0, stop_lag_samples=4)
    )
    complete_response = analysis.frequency_response(full, SpectrumConfig(fft_length=32))
    cropped_response = analysis.frequency_response(cropped, SpectrumConfig(fft_length=32))
    difference = complete_response.values - cropped_response.values
    np.testing.assert_allclose(np.abs(difference), 0.2, rtol=0, atol=1e-12)
    assert cropped.modification_l1_norm == pytest.approx(0.2)
    assert np.max(np.abs(difference)) <= cropped.modification_l1_norm + 1e-12
    assert np.max(np.abs(difference)) > _SYSTEM_ERROR_LIMIT
    np.testing.assert_array_equal(full.source.samples, cropped.source.samples)
