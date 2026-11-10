"""P1.3の一軸ずつの条件行列を製品APIで検証する。

既定の4 GiB予算を変えず、資源上限に達する条件は設計未完了として検査する。
各条件は逐次実行する。FFT格子の標本評価を実機測定の成功とは解釈しない。
"""

import math

import numpy as np
import pytest

from pyrir.config import InverseConfig, MeasurementConfig
from pyrir.excitation import generate_excitation
from pyrir.inverse import InverseResourceError, design_inverse


@pytest.mark.parametrize(
    "changes,resource_limited",
    [
        ({}, False),
        ({"sample_rate_hz": 44_100.0}, False),
        ({"sample_rate_hz": 96_000.0}, True),
        ({"sweep_duration_s": 6.0}, False),
        ({"sweep_duration_s": 30.0}, True),
        ({"output_level_dbfs": -40.0}, False),
        ({"output_level_dbfs": -6.0}, False),
    ],
    ids=["default", "44k1", "96k-resource-limit", "6s", "30s-resource-limit", "minus40", "minus6"],
)
def test_inverse_design_profile_matrix(changes: dict[str, float], resource_limited: bool) -> None:
    config = MeasurementConfig(**changes)
    inverse_config = InverseConfig()
    output = generate_excitation(config)
    planned_samples = output.size
    initial_length = 1 << (2 * output.size).bit_length()
    expected_initial_bytes = 64 * (16 * initial_length) + 64 * (
        output.size + planned_samples + 2 * initial_length
    )
    assert inverse_config.memory_budget_bytes == 4 * 2**30
    if resource_limited:
        with pytest.raises(InverseResourceError) as failure:
            design_inverse(output, config, inverse_config, recording_samples=planned_samples)
        assert failure.value.required_bytes == expected_initial_bytes
        assert failure.value.required_bytes > failure.value.budget_bytes
        assert failure.value.budget_bytes == 4 * 2**30
        # 最初の候補のFFTへ入る前に拒否する。未評価を合格扱いしない。
        assert failure.value.attempts == ()
        return

    design = design_inverse(output, config, inverse_config, recording_samples=planned_samples)
    assert 1 <= len(design.attempts) <= 4
    assert design.attempts[-1].evaluation.passed
    assert design.attempts[-1].evaluation.failure_reasons == ()
    assert all(not attempt.evaluation.passed for attempt in design.attempts[:-1])
    assert design.attempts[0].fft_length == initial_length
    assert design.attempts[0].estimated_workspace_bytes == expected_initial_bytes
    assert design.measurement_config == config
    assert design.inverse_config == inverse_config
    assert design.planned_recording_samples == planned_samples
    assert design.fft_length == design.attempts[-1].fft_length
    assert design.offset_samples == design.fft_length // 2
    assert design.coefficients.shape == (design.fft_length,)
    assert design.effective_kernel.shape == (output.size + design.fft_length - 1,)
    assert design.kernel_fft_length >= design.effective_kernel.size
    assert np.all(np.isfinite(design.coefficients))
    assert np.all(np.isfinite(design.effective_kernel))
    np.testing.assert_array_equal(design.excitation, output.astype(np.float64))
    assert not np.shares_memory(design.excitation, output)
    assert not design.excitation.flags.writeable
    assert not design.coefficients.flags.writeable
    assert not design.effective_kernel.flags.writeable
    # 有限帯域の単位系カーネルをピーク1へ正規化していないことを確認する。
    assert 0 < design.effective_kernel[design.offset_samples] < 0.99
    assert math.isfinite(design.coefficient_l1_norm) and design.coefficient_l1_norm > 0
    assert math.isfinite(design.coefficient_l2_norm) and design.coefficient_l2_norm > 0
    assert math.isfinite(design.folding_l1_bound) and design.folding_l1_bound >= 0
    assert math.isfinite(design.folding_l2_bound) and design.folding_l2_bound >= 0
    assert (
        design.regularization_lambda
        == inverse_config.regularization_alpha * design.excitation_energy
    )
