"""逆設計の探索・結果の保持・失敗条件を小さい実励振で確認する。

数値の受入閾値はdocs/numerical-acceptance.mdの事前基準を維持する。
IRの系応答との比較はtest_ir_estimation.py、FFTの独立算術は別試験で扱う。
"""

import math
from dataclasses import replace

import numpy as np
import pytest

from pyrir import inverse
from pyrir._inverse_validation import DirectEvaluation, ErrorMetrics, GridEvaluation, PairEvaluation
from pyrir.config import InverseConfig, MeasurementConfig
from pyrir.excitation import generate_excitation


def _config(*, sweep_samples: int = 256, output_level_dbfs: float = -20.0) -> MeasurementConfig:
    return MeasurementConfig(
        sample_rate_hz=1024.0,
        start_frequency_hz=32.0,
        passband_start_hz=64.0,
        passband_stop_hz=400.0,
        stop_frequency_hz=450.0,
        sweep_duration_s=sweep_samples / 1024,
        pre_silence_s=0.0,
        post_silence_s=0.0,
        fade_in_s=2 / 1024,
        fade_out_s=2 / 1024,
        output_level_dbfs=output_level_dbfs,
    )


@pytest.fixture(scope="module")
def designed() -> inverse.InverseDesign:
    config = _config()
    return inverse.design_inverse(generate_excitation(config), config, recording_samples=512)


def test_search_accepts_first_candidate_meeting_all_criteria(
    designed: inverse.InverseDesign,
) -> None:
    assert [attempt.fft_length for attempt in designed.attempts] == [1024, 2048, 4096]
    assert [attempt.evaluation.passed for attempt in designed.attempts] == [False, False, True]
    assert designed.fft_length == 4096
    assert designed.offset_samples == 2048
    assert designed.coefficients.shape == (4096,)
    assert designed.effective_kernel.shape == (256 + 4096 - 1,)
    assert designed.kernel_fft_length >= designed.effective_kernel.size
    assert designed.planned_recording_samples == 512
    # 両候補・両密度・直接点が合格した場合だけ小さいMを採用する。
    assert not designed.attempts[-1].evaluation.failure_reasons
    for attempt in designed.attempts:
        expected_bytes = 64 * (16 * attempt.fft_length) + 64 * (256 + 512 + 2 * attempt.fft_length)
        assert attempt.estimated_workspace_bytes == expected_bytes


def test_result_records_actual_excitation_energy_and_norms(designed: inverse.InverseDesign) -> None:
    actual = generate_excitation(designed.measurement_config).astype(np.float64)
    np.testing.assert_array_equal(designed.excitation, actual)
    energy = math.fsum(float(value) ** 2 for value in actual)
    assert designed.excitation_energy == pytest.approx(energy, rel=2e-15)
    assert designed.regularization_lambda == pytest.approx(
        designed.inverse_config.regularization_alpha * energy, rel=2e-15
    )
    l1 = math.fsum(abs(float(value)) for value in designed.coefficients)
    l2 = math.sqrt(math.fsum(float(value) ** 2 for value in designed.coefficients))
    assert designed.coefficient_l1_norm == pytest.approx(l1, rel=2e-15)
    assert designed.coefficient_l2_norm == pytest.approx(l2, rel=2e-15)
    # 循環折返しの上界はκ[M:]であり、κ[D:]等の別区間へ置き換えない。
    tail = designed.effective_kernel[designed.fft_length :]
    tail_l1 = math.fsum(abs(float(value)) for value in tail)
    tail_l2 = math.sqrt(math.fsum(float(value) ** 2 for value in tail))
    assert designed.kernel_tail_l1_norm == pytest.approx(tail_l1, rel=2e-15)
    assert designed.kernel_tail_l2_norm == pytest.approx(tail_l2, rel=2e-15)
    assert designed.folding_l1_bound == pytest.approx(2 * tail_l1, rel=2e-15)
    assert designed.folding_l2_bound == pytest.approx(math.sqrt(2) * tail_l2, rel=2e-15)


def test_result_arrays_are_readonly_and_have_independent_storage(
    designed: inverse.InverseDesign,
) -> None:
    arrays = (designed.excitation, designed.coefficients, designed.effective_kernel)
    for array in arrays:
        assert array.dtype == np.float64
        assert array.flags.c_contiguous and array.flags.owndata
        assert not array.flags.writeable
        assert np.all(np.isfinite(array))
        with pytest.raises(ValueError):
            array[0] = 1.0
    for index, array in enumerate(arrays):
        for other in arrays[index + 1 :]:
            assert not np.shares_memory(array, other)


def test_input_changes_do_not_change_validated_result() -> None:
    config = _config()
    actual = generate_excitation(config)
    original = actual.copy()
    designed = inverse.design_inverse(actual, config, recording_samples=np.int64(512))
    assert not np.shares_memory(designed.excitation, actual)
    actual[:] = 0
    np.testing.assert_array_equal(designed.excitation, original.astype(np.float64))
    assert np.any(designed.effective_kernel != 0)


def test_search_exhaustion_preserves_failed_attempts() -> None:
    config = _config(sweep_samples=64)
    with pytest.raises(inverse.InverseDesignError) as caught:
        inverse.design_inverse(generate_excitation(config), config, recording_samples=128)
    attempts = caught.value.attempts
    assert [attempt.fft_length for attempt in attempts] == [256, 512, 1024, 2048]
    assert all(not attempt.evaluation.passed for attempt in attempts)
    assert all(attempt.evaluation.failure_reasons for attempt in attempts)


def test_failed_regularization_is_not_silently_reduced() -> None:
    config = _config()
    settings = InverseConfig(regularization_alpha=1.0)
    with pytest.raises(inverse.InverseDesignError) as caught:
        inverse.design_inverse(generate_excitation(config), config, settings, recording_samples=512)
    assert settings.regularization_alpha == 1.0
    assert caught.value.attempts
    assert all(not attempt.evaluation.passed for attempt in caught.value.attempts)


def test_refinement_bias_difference_does_not_trigger_absolute_bias_abort(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # 探索の分岐だけを検査する合成診断。実際の数値精度は別の独立試験で確認する。
    # Mを変えても直らない絶対偏りと、格子を細かくした際の最大値の変化を区別する。
    calls = []

    def synthetic_evaluation(
        x: np.ndarray,
        small: np.ndarray,
        large: np.ndarray,
        config: MeasurementConfig,
        regularization_lambda: float,
    ) -> PairEvaluation:
        length = small.size
        calls.append(length)
        if len(calls) == 1:
            coarse = ErrorMetrics(4e-6, 4e-6, 0.0)
            fine = ErrorMetrics(6e-6, 6e-6, 0.0)
            refinement = ErrorMetrics(2e-6, 2e-6, 0.0)
        else:
            coarse = fine = ErrorMetrics(4e-6, 4e-6, 0.0)
            refinement = ErrorMetrics(0.0, 0.0, 0.0)
        return PairEvaluation(
            coarse=GridEvaluation(8 * length, coarse, coarse, 0.0),
            fine=GridEvaluation(16 * length, fine, fine, 0.0),
            direct=DirectEvaluation((100.0,), (coarse,), (coarse,), (0.0,)),
            small_refinement=refinement,
            large_refinement=refinement,
        )

    monkeypatch.setattr(inverse, "evaluate_pair", synthetic_evaluation)
    config = _config()
    design = inverse.design_inverse(generate_excitation(config), config, recording_samples=512)
    assert calls == [1024, 2048]
    assert [attempt.fft_length for attempt in design.attempts] == calls
    first = design.attempts[0].evaluation
    assert not first.passed
    assert not first.regularization_bias_failed
    assert any("grid_refinement regularization_bias" in reason for reason in first.failure_reasons)
    assert design.attempts[-1].evaluation.passed


def test_budget_is_checked_before_candidate_fft(monkeypatch: pytest.MonkeyPatch) -> None:
    def must_not_design(*args: object, **kwargs: object) -> None:
        raise AssertionError("candidate FFT attempted before resource rejection")

    monkeypatch.setattr(inverse, "design_candidate", must_not_design)
    config = _config()
    settings = InverseConfig(memory_budget_bytes=1)
    with pytest.raises(inverse.InverseResourceError) as caught:
        inverse.design_inverse(generate_excitation(config), config, settings, recording_samples=512)
    assert caught.value.required_bytes > caught.value.budget_bytes == 1
    assert caught.value.attempts == ()


def test_later_budget_failure_preserves_completed_attempts() -> None:
    config = _config()
    settings = InverseConfig(memory_budget_bytes=1_500_000)
    with pytest.raises(inverse.InverseResourceError) as caught:
        inverse.design_inverse(generate_excitation(config), config, settings, recording_samples=512)
    assert [attempt.fft_length for attempt in caught.value.attempts] == [1024]
    assert not caught.value.attempts[0].evaluation.passed
    assert caught.value.required_bytes > caught.value.budget_bytes == 1_500_000


def test_allocation_failure_propagates_without_automatic_retry(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    failure = MemoryError("simulated candidate allocation refusal")
    calls = 0

    def refuse_allocation(*args: object, **kwargs: object) -> None:
        nonlocal calls
        calls += 1
        raise failure

    monkeypatch.setattr(inverse, "design_candidate", refuse_allocation)
    config = _config()
    with pytest.raises(MemoryError) as caught:
        inverse.design_inverse(generate_excitation(config), config, recording_samples=512)
    assert caught.value is failure
    assert calls == 1


@pytest.mark.parametrize("recording_samples", [True, 512.0, "512", None])
def test_recording_length_requires_an_integer(recording_samples: object) -> None:
    config = _config()
    with pytest.raises(TypeError):
        inverse.design_inverse(
            generate_excitation(config), config, recording_samples=recording_samples
        )


@pytest.mark.parametrize("recording_samples", [0, -1])
def test_recording_length_must_be_positive(recording_samples: int) -> None:
    config = _config()
    with pytest.raises(ValueError):
        inverse.design_inverse(
            generate_excitation(config), config, recording_samples=recording_samples
        )


@pytest.mark.parametrize(
    "samples,error",
    [
        (np.zeros(256, dtype=np.float64), TypeError),
        ([0.1] * 256, TypeError),
        (np.zeros((256, 1), dtype=np.float32), ValueError),
        (np.array([], dtype=np.float32), ValueError),
        (np.full(256, np.nan, dtype=np.float32), ValueError),
        (np.full(256, np.inf, dtype=np.float32), ValueError),
        (np.zeros(256, dtype=np.float32), ValueError),
        (np.full(256, 1.01, dtype=np.float32), ValueError),
        (np.full(255, 0.1, dtype=np.float32), ValueError),
    ],
)
def test_invalid_actual_excitation_rejected(samples: object, error: type[Exception]) -> None:
    with pytest.raises(error):
        inverse.design_inverse(samples, _config(), recording_samples=512)


def test_configuration_types_are_explicit() -> None:
    config = _config()
    samples = generate_excitation(config)
    with pytest.raises(TypeError):
        inverse.design_inverse(samples, {}, recording_samples=512)
    with pytest.raises(TypeError):
        inverse.design_inverse(samples, config, {}, recording_samples=512)


@pytest.mark.parametrize(
    "level,alpha",
    [(-80.0, math.nextafter(0.0, 1.0)), (0.0, 1e308)],
    ids=["lambda-underflow", "lambda-overflow"],
)
def test_nonrepresentable_regularization_is_rejected(level: float, alpha: float) -> None:
    config = replace(_config(), output_level_dbfs=level)
    settings = InverseConfig(regularization_alpha=alpha)
    with pytest.raises(ValueError):
        inverse.design_inverse(generate_excitation(config), config, settings, recording_samples=512)
