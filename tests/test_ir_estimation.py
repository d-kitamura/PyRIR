"""既知の系と直接畳み込みから、IRの尺度・全長・時間原点を検証する。

逆設計が作ったκだけを正解にせず、解析式H_trueと独立な帯域関数Bを
比較対象とする。FFT適用の算術誤差と、有限逆FIRの設計誤差を分ける。
"""

import math
from dataclasses import replace

import numpy as np
import pytest

from pyrir import convolution
from pyrir.config import InverseConfig, MeasurementConfig
from pyrir.excitation import generate_excitation
from pyrir.inverse import ImpulseResponse, InverseDesign, design_inverse, estimate_impulse_response

_SYSTEM_ERROR_LIMIT = 1e-4 + 1e-10
_ARITHMETIC_ERROR_LIMIT = 1e-10
_DIRECT_FREQUENCIES = (0.0, 31.7, 32.0, 47.31, 64.0, 100.123, 256.1, 400.0, 425.7, 450.0, 511.7)


@pytest.fixture(scope="module")
def compact_design() -> InverseDesign:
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
    return design_inverse(generate_excitation(config), config, recording_samples=393)


def _band(frequencies_hz: np.ndarray) -> np.ndarray:
    """この試験の固定帯域。製品のsin²/cos²とは別の余弦形で評価する。"""
    frequencies = np.abs(frequencies_hz)
    result = np.zeros_like(frequencies)
    rising = (frequencies > 32) & (frequencies < 64)
    plateau = (frequencies >= 64) & (frequencies <= 400)
    falling = (frequencies > 400) & (frequencies < 450)
    result[rising] = (1 - np.cos(math.pi * (frequencies[rising] - 32) / 32)) / 2
    result[plateau] = 1
    result[falling] = (1 + np.cos(math.pi * (frequencies[falling] - 400) / 50)) / 2
    return result


def _direct_dtft(samples: np.ndarray, frequency_hz: float, *, origin: int = 0) -> complex:
    """FFTの補間や製品DTFTを使わず、有限和をmath.fsumで累積する。"""
    omega = math.tau * frequency_hz / 1024
    real = math.fsum(
        float(value) * math.cos(omega * (index - origin)) for index, value in enumerate(samples)
    )
    imag = math.fsum(
        -float(value) * math.sin(omega * (index - origin)) for index, value in enumerate(samples)
    )
    return complex(real, imag)


def _assert_arithmetic(
    recording: np.ndarray, result: ImpulseResponse, design: InverseDesign
) -> np.ndarray:
    # np.convolveは有限列の直接積和で、製品のFFT畳み込みとは別の算法。
    reference = np.convolve(recording, design.coefficients)
    residual = result.samples - reference
    denominator = float(np.linalg.norm(recording) * np.linalg.norm(design.coefficients))
    if denominator == 0:
        np.testing.assert_array_equal(result.samples, np.zeros_like(reference))
    else:
        assert float(np.max(np.abs(residual))) / denominator <= _ARITHMETIC_ERROR_LIMIT
    assert result.samples.shape == (recording.size + design.fft_length - 1,)
    assert result.fft_length >= result.samples.size
    assert result.offset_samples == design.fft_length // 2
    assert result.sample_rate_hz == 1024.0
    return residual


def _assert_fir_transfer(
    recording: np.ndarray, taps: np.ndarray, result: ImpulseResponse, design: InverseDesign
) -> None:
    residual = _assert_arithmetic(recording, result, design)
    scale = max(1.0, float(np.sum(np.abs(taps))))
    grid_length = 16 * design.fft_length
    frequencies = np.fft.rfftfreq(grid_length, 1 / 1024)
    omega = math.tau * frequencies / 1024
    true_response = np.zeros(frequencies.size, dtype=np.complex128)
    for index in np.flatnonzero(taps):
        true_response += taps[index] * np.exp(-1j * omega * index)
    measured_response = np.fft.rfft(result.samples, grid_length) * np.exp(
        1j * omega * design.offset_samples
    )
    assert (
        np.max(np.abs(measured_response - true_response * _band(frequencies))) / scale
        <= _SYSTEM_ERROR_LIMIT
    )
    # 時間領域のE_algと同じ数値を、周波数領域にも無条件には流用しない。
    assert np.max(np.abs(np.fft.rfft(residual, grid_length))) / scale <= _ARITHMETIC_ERROR_LIMIT
    for frequency in _DIRECT_FREQUENCIES:
        measured = _direct_dtft(result.samples, frequency, origin=design.offset_samples)
        expected = math.fsum(
            float(taps[index]) * math.cos(math.tau * frequency * index / 1024)
            for index in np.flatnonzero(taps)
        ) + 1j * math.fsum(
            -float(taps[index]) * math.sin(math.tau * frequency * index / 1024)
            for index in np.flatnonzero(taps)
        )
        assert (
            abs(measured - expected * _band(np.array([frequency]))[0]) / scale
            <= _SYSTEM_ERROR_LIMIT
        )
        assert abs(_direct_dtft(residual, frequency)) / scale <= _ARITHMETIC_ERROR_LIMIT


@pytest.mark.parametrize("gain", [0.125, -0.75, 2.0])
@pytest.mark.parametrize("delay", [0, 13, 137])
def test_known_gain_and_integer_delay(
    gain: float, delay: int, compact_design: InverseDesign
) -> None:
    taps = np.zeros(delay + 1)
    taps[delay] = gain
    recording = np.convolve(compact_design.excitation, taps)
    result = estimate_impulse_response(recording, compact_design)
    _assert_fir_transfer(recording, taps, result, compact_design)


def test_multitap_fir_full_response_and_raw_recording_are_retained(
    compact_design: InverseDesign,
) -> None:
    taps = np.zeros(138)
    taps[[0, 13, 137]] = [0.8, -0.2, 0.03]
    recording = np.convolve(compact_design.excitation, taps)
    original = recording.copy()
    result = estimate_impulse_response(recording, compact_design)
    _assert_fir_transfer(recording, taps, result, compact_design)
    np.testing.assert_array_equal(recording, original)
    np.testing.assert_array_equal(result.recording, original)
    assert not np.shares_memory(recording, result.recording)
    assert not np.shares_memory(result.recording, result.samples)
    assert not result.recording.flags.writeable
    assert not result.samples.flags.writeable
    recording[:] = 0
    np.testing.assert_array_equal(result.recording, original)


@pytest.mark.parametrize("pole", [0.9, 0.99])
def test_stable_iir_with_explicit_truncation_error(
    pole: float, compact_design: InverseDesign
) -> None:
    design = compact_design
    amplitude = float(np.max(np.abs(design.excitation)))
    scale = amplitude * design.coefficient_l1_norm
    length = max(1, math.ceil(math.log(1e-12 / scale) / math.log(pole)))
    tail_amplitude_bound = scale * pole**length
    assert tail_amplitude_bound <= 1e-12
    taps = (1 - pole) * pole ** np.arange(length)
    recording = np.convolve(design.excitation, taps)
    result = estimate_impulse_response(recording, design)
    residual = _assert_arithmetic(recording, result, design)
    grid_length = 16 * design.fft_length
    assert grid_length >= result.samples.size
    frequencies = np.fft.rfftfreq(grid_length, 1 / 1024)
    omega = math.tau * frequencies / 1024
    infinite_response = (1 - pole) / (1 - pole * np.exp(-1j * omega))
    omitted_response = (
        (1 - pole) * pole**length * np.exp(-1j * omega * length) / (1 - pole * np.exp(-1j * omega))
    )
    measured = np.fft.rfft(result.samples, grid_length) * np.exp(1j * omega * design.offset_samples)
    kernel = np.fft.rfft(design.effective_kernel, grid_length) * np.exp(
        1j * omega * design.offset_samples
    )
    # 省略した無限尾部の解析後の差はΔH_L K。これを明記した上で
    # 無限IIRの解析式H_true Bと比較し、有限記録が無限長とはしない。
    omitted_analysis = omitted_response * kernel
    assert (
        np.max(np.abs(measured + omitted_analysis - infinite_response * _band(frequencies)))
        <= _SYSTEM_ERROR_LIMIT
    )
    assert np.max(np.abs(np.fft.rfft(residual, grid_length))) <= _ARITHMETIC_ERROR_LIMIT
    assert (
        np.max(np.abs(measured - (infinite_response - omitted_response) * kernel))
        <= _ARITHMETIC_ERROR_LIMIT
    )
    for frequency in _DIRECT_FREQUENCIES:
        omega_point = math.tau * frequency / 1024
        h_true = (1 - pole) / (1 - pole * np.exp(-1j * omega_point))
        delta_h = (
            (1 - pole)
            * pole**length
            * np.exp(-1j * omega_point * length)
            / (1 - pole * np.exp(-1j * omega_point))
        )
        k_actual = _direct_dtft(design.effective_kernel, frequency, origin=design.offset_samples)
        actual = _direct_dtft(result.samples, frequency, origin=design.offset_samples)
        expected = h_true * _band(np.array([frequency]))[0]
        assert abs(actual + delta_h * k_actual - expected) <= _SYSTEM_ERROR_LIMIT
        assert abs(_direct_dtft(residual, frequency)) <= _ARITHMETIC_ERROR_LIMIT


@pytest.mark.parametrize("seed", [0, 1, 2])
@pytest.mark.parametrize("level_db", [-80.0, -40.0, -20.0])
def test_added_noise_propagates_linearly(
    seed: int, level_db: float, compact_design: InverseDesign
) -> None:
    design = compact_design
    clean = 0.8 * design.excitation
    noise = np.random.default_rng(seed).standard_normal(clean.size)
    target_rms = np.sqrt(np.mean(clean**2)) * 10 ** (level_db / 20)
    noise *= target_rms / np.sqrt(np.mean(noise**2))
    clean_result = estimate_impulse_response(clean, design)
    noisy_result = estimate_impulse_response(clean + noise, design)
    expected_change = np.convolve(noise, design.coefficients)
    residual = noisy_result.samples - clean_result.samples - expected_change
    denominator = np.linalg.norm(noise) * np.linalg.norm(design.coefficients)
    assert np.max(np.abs(residual)) / denominator <= _ARITHMETIC_ERROR_LIMIT
    assert np.max(np.abs(np.fft.rfft(residual, 16 * design.fft_length))) <= _ARITHMETIC_ERROR_LIMIT
    # 雑音を検出して消したり、SNRを理由に入力を拒否したりしない。
    assert np.linalg.norm(noisy_result.samples - clean_result.samples) > 0
    np.testing.assert_array_equal(noisy_result.recording, clean + noise)


def test_finite_dc_record_has_edges_and_is_not_automatically_removed(
    compact_design: InverseDesign,
) -> None:
    design = compact_design
    clean = 0.8 * design.excitation
    dc = np.full(clean.size, 0.01)
    baseline = estimate_impulse_response(clean, design)
    with_dc = estimate_impulse_response(clean + dc, design)
    # 有限長の矩形区間とqの直接和。qの和がほぼ0でも端点過渡は残る。
    expected_change = np.convolve(dc, design.coefficients)
    residual = with_dc.samples - baseline.samples - expected_change
    assert np.max(np.abs(expected_change)) > 1e-8
    assert (
        np.max(np.abs(residual)) / (np.linalg.norm(dc) * np.linalg.norm(design.coefficients))
        <= _ARITHMETIC_ERROR_LIMIT
    )
    np.testing.assert_array_equal(with_dc.recording, clean + dc)


def test_power_of_two_excitation_scaling_preserves_system_scale(
    compact_design: InverseDesign,
) -> None:
    design = compact_design
    output = (design.excitation * 0.5).astype(np.float32)
    changed = design_inverse(output, design.measurement_config, recording_samples=output.size)
    recording = np.convolve(design.excitation, [0.8, -0.2])
    first = estimate_impulse_response(recording, design)
    second = estimate_impulse_response(recording * 0.5, changed)
    assert changed.fft_length == design.fft_length
    assert changed.regularization_lambda == design.regularization_lambda / 4
    np.testing.assert_allclose(changed.coefficients, 2 * design.coefficients, rtol=0, atol=1e-12)
    np.testing.assert_allclose(second.samples, first.samples, rtol=0, atol=1e-12)


def test_padding_stays_in_reference_and_does_not_create_an_extra_delay(
    compact_design: InverseDesign,
) -> None:
    config = replace(
        compact_design.measurement_config, pre_silence_s=7 / 1024, post_silence_s=11 / 1024
    )
    output = generate_excitation(config)
    design = design_inverse(output, config, recording_samples=output.size + 13)
    taps = np.zeros(14)
    taps[-1] = 0.8
    recording = np.convolve(output.astype(np.float64), taps)
    result = estimate_impulse_response(recording, design)
    _assert_fir_transfer(recording, taps, result, design)
    np.testing.assert_array_equal(design.excitation, output.astype(np.float64))
    assert np.count_nonzero(design.excitation[:7]) == 0
    assert np.count_nonzero(design.excitation[-11:]) == 0


def test_truncated_tail_is_not_recovered_by_padding(compact_design: InverseDesign) -> None:
    design = compact_design
    taps = np.zeros(138)
    taps[-1] = 0.8
    full = np.convolve(design.excitation, taps)
    # 最終励振標本はフェードにより0。最後の非ゼロ応答の直前までに切る。
    last_nonzero = int(np.flatnonzero(full)[-1])
    truncated = full[:last_nonzero]
    padded = np.pad(truncated, (0, full.size - truncated.size))
    complete_result = estimate_impulse_response(full, design)
    incomplete_result = estimate_impulse_response(padded, design)
    _assert_arithmetic(padded, incomplete_result, design)
    assert np.max(np.abs(complete_result.samples - incomplete_result.samples)) > 1e-5
    # APIが返すのは与えた記録の畳み込みであり、測定完備性の自動認定ではない。
    np.testing.assert_array_equal(incomplete_result.recording, padded)


def test_zero_recording_is_preserved_as_zero(compact_design: InverseDesign) -> None:
    recording = np.zeros(19, dtype=np.float32)
    result = estimate_impulse_response(recording, compact_design)
    _assert_arithmetic(recording, result, compact_design)
    np.testing.assert_array_equal(result.recording, recording.astype(np.float64))


def test_recording_above_full_scale_is_not_clipped(compact_design: InverseDesign) -> None:
    recording = np.array([2.0, -3.0, 0.125], dtype=np.float32)
    result = estimate_impulse_response(recording, compact_design)
    _assert_arithmetic(recording, result, compact_design)
    np.testing.assert_array_equal(result.recording, recording.astype(np.float64))


def test_application_rechecks_resources_for_actual_recording_length(
    compact_design: InverseDesign, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = compact_design.measurement_config
    settings = InverseConfig(memory_budget_bytes=8 * 2**20)
    design = design_inverse(generate_excitation(config), config, settings, recording_samples=256)

    def forbid_fft(*args: object, **kwargs: object) -> None:
        raise AssertionError("FFT attempted before checking the actual recording length")

    monkeypatch.setattr(convolution, "rfft", forbid_fft)
    # 予定Ny=256で設計できても、適用するNy=100000の必要量は再計算する。
    recording = np.ones(100_000)
    with pytest.raises(convolution.ConvolutionMemoryError) as caught:
        estimate_impulse_response(recording, design)
    assert caught.value.estimated_workspace_bytes > settings.memory_budget_bytes
    assert caught.value.memory_budget_bytes == settings.memory_budget_bytes


@pytest.mark.parametrize(
    "recording,error",
    [
        (np.empty(0), ValueError),
        (np.array([np.nan]), ValueError),
        (np.array([np.inf]), ValueError),
        (np.zeros((2, 1)), ValueError),
        (np.zeros(2, dtype=np.int16), TypeError),
        ([0.1, 0.2], TypeError),
    ],
)
def test_invalid_recording_rejected(
    recording: object, error: type, compact_design: InverseDesign
) -> None:
    with pytest.raises(error):
        estimate_impulse_response(recording, compact_design)
