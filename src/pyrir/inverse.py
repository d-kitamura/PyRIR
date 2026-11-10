"""実励振に基づく有限逆FIR設計と、全長を保持するオフラインIR推定。

P1.2の尺度・時間原点、P1.3の数値受入条件に従う。設計グリッドの一致を
合格とはせず、独立の評価グリッド・直接DTFTで確認してから結果を返す。
録音の完備性、実機の同期、音響測定の妥当性は、この計算だけでは判定しない。
"""

from __future__ import annotations

import math
import sys
from dataclasses import dataclass

import numpy as np

from pyrir._inverse_validation import PairEvaluation, evaluate_pair
from pyrir._spectral import design_candidate
from pyrir.arrays import (
    Float64Array,
    _check_float_samples,
    excitation_reference,
    to_analysis_samples,
)
from pyrir.config import InverseConfig, MeasurementConfig, _integer
from pyrir.convolution import linear_convolution

_MAX_CANDIDATES = 4
_MAX_DESIGN_LENGTH = 2**23


@dataclass(frozen=True, slots=True)
class DesignAttempt:
    """候補Mの評価結果。失敗した候補も、採用した設定とともに保持する。"""

    fft_length: int
    estimated_workspace_bytes: int
    evaluation: PairEvaluation
    small_imaginary_residual_ratio: float
    large_imaginary_residual_ratio: float


class InverseDesignError(RuntimeError):
    """数値基準を満たす設計を得られなかった。未達の履歴をattemptsに残す。"""

    def __init__(self, message: str, *, attempts: tuple[DesignAttempt, ...]) -> None:
        super().__init__(message)
        self.attempts = attempts


class InverseResourceError(MemoryError):
    """設計探索の資源条件を超えた。精度や帯域を変えて再試行しない。"""

    def __init__(
        self,
        message: str,
        *,
        required_bytes: int,
        budget_bytes: int,
        attempts: tuple[DesignAttempt, ...],
    ) -> None:
        super().__init__(message)
        self.required_bytes = required_bytes
        self.budget_bytes = budget_bytes
        self.attempts = attempts


@dataclass(frozen=True, slots=True)
class InverseDesign:
    """受入済みの設計と原参照。配列は独立コピーまたは新規生成で読取専用。

    fft_length=M、offset_samples=D=M/2。qの全係数と完全なκ=x*qを保持する。
    読取専用属性を意図的に解除して書き換えると評価記録は無効になる。
    通常はdesign_inverseで作り、保存形式や任意係数の読込みはP3で定義する。
    """

    measurement_config: MeasurementConfig
    inverse_config: InverseConfig
    excitation: Float64Array
    coefficients: Float64Array
    effective_kernel: Float64Array
    fft_length: int
    offset_samples: int
    kernel_fft_length: int
    excitation_energy: float
    regularization_lambda: float
    planned_recording_samples: int
    attempts: tuple[DesignAttempt, ...]
    coefficient_l1_norm: float
    coefficient_l2_norm: float
    kernel_tail_l1_norm: float
    kernel_tail_l2_norm: float

    @property
    def folding_l1_bound(self) -> float:
        """κをM周期へ折り返した列との差のL1上界。設計誤差K−Bとは別。"""
        return 2 * self.kernel_tail_l1_norm

    @property
    def folding_l2_bound(self) -> float:
        """折返しによるL2差の上界。係数末尾を切り捨てる許可ではない。"""
        return math.sqrt(2) * self.kernel_tail_l2_norm


@dataclass(frozen=True, slots=True)
class ImpulseResponse:
    """生録音のコピーと全長z=y*q。配列値の移動・補正・正規化を行わない。

    samples[i]の未補正ラグはi−offset_samples、秒ではその値/sample_rate_hz。
    原点は逆処理の既知オフセットで、観測ピークや物理的遅延からは決めない。
    """

    samples: Float64Array
    recording: Float64Array
    design: InverseDesign
    fft_length: int
    estimated_workspace_bytes: int

    @property
    def offset_samples(self) -> int:
        return self.design.offset_samples

    @property
    def sample_rate_hz(self) -> float:
        return self.design.measurement_config.sample_rate_hz


def _check_design_resources(
    length: int,
    excitation_samples: int,
    recording_samples: int,
    budget: int,
    attempts: tuple[DesignAttempt, ...],
) -> int:
    """P1.3の保守的な作業量見積もり。OSの空き容量や実RSSの上界ではない。"""
    required = 64 * (16 * length) + 64 * (excitation_samples + recording_samples + 2 * length)
    reason = None
    if length > _MAX_DESIGN_LENGTH:
        reason = f"candidate FFT length {length} exceeds {_MAX_DESIGN_LENGTH}"
    elif recording_samples > sys.maxsize or required > sys.maxsize:
        reason = "inverse workspace exceeds platform array limits"
    elif required > budget:
        reason = f"inverse workspace estimate {required} bytes exceeds budget {budget} bytes"
    if reason:
        raise InverseResourceError(
            reason, required_bytes=required, budget_bytes=budget, attempts=attempts
        )
    return required


def _norms(samples: Float64Array) -> tuple[float, float]:
    """診断値にも有限性を要求する。微小値の二乗underflowを避けてL2を計算。"""
    if samples.size == 0:
        return 0.0, 0.0
    peak = float(np.max(np.abs(samples)))
    with np.errstate(over="raise", invalid="raise", under="ignore"):
        try:
            norm1 = float(np.sum(np.abs(samples)))
            norm2 = peak * math.sqrt(float(np.sum((samples / peak) ** 2))) if peak else 0.0
        except FloatingPointError as exc:
            raise ValueError("inverse diagnostic norms cannot be represented") from exc
    if not math.isfinite(norm1) or not math.isfinite(norm2):
        raise ValueError("inverse diagnostic norms must be finite")
    return norm1, norm2


def design_inverse(
    output_samples: np.ndarray,
    measurement_config: MeasurementConfig,
    inverse_config: InverseConfig | None = None,
    *,
    recording_samples: int,
) -> InverseDesign:
    """実float32励振から、数値基準を満たした有限逆FIRだけを返す。

    output_samplesは前後無音込みの実出力で、長さは設定のtotal_samplesと
    一致させる。生成途中の理想float64波形では代用しない。recording_samples
    は予定する録音長Nyを明示し、探索の資源見積もりに使う。応答尾部の完備性
    を証明する値ではなく、適用時には実際のNyに対して資源を再確認する。

    M0=pow2ceil(2Nx+1)から最大4候補、M<=2**23。Mと2Mの全係数を作り、
    両者を8M・16Mグリッドと事前指定の直接DTFT点で評価する。合格なら小さい
    Mを採用し、係数・κ・既知D・試行履歴を返す。α・帯域・誤差上限を変えない。

    不正入力はTypeError/ValueError、基準未達はInverseDesignError、資源条件
    の超過はInverseResourceError。実際の確保失敗はMemoryErrorを伝える。
    """
    if not isinstance(measurement_config, MeasurementConfig):
        raise TypeError("measurement_config must be a MeasurementConfig")
    if inverse_config is None:
        inverse_config = InverseConfig()
    if not isinstance(inverse_config, InverseConfig):
        raise TypeError("inverse_config must be an InverseConfig")
    recording_samples = _integer("recording_samples", recording_samples, minimum=1)
    _check_float_samples(output_samples, "output_samples")
    if output_samples.dtype.itemsize != 4:
        raise TypeError("output_samples must contain the actual float32 output samples")
    if output_samples.size != measurement_config.sample_counts().total_samples:
        raise ValueError("output_samples length must match measurement_config total_samples")

    length = 1 << (2 * output_samples.size).bit_length()
    budget = inverse_config.memory_budget_bytes
    # 元の配列の検査は必要だが、float64コピーやFFTは予算確認後に行う。
    _check_design_resources(length, output_samples.size, recording_samples, budget, ())
    x = excitation_reference(output_samples)
    energy = float(np.dot(x, x))
    regularization_lambda = inverse_config.regularization_alpha * energy
    if not math.isfinite(energy) or energy <= 0:
        raise ValueError("excitation energy must be finite and positive")
    if not math.isfinite(regularization_lambda) or regularization_lambda <= 0:
        raise ValueError("regularization_lambda must be finite and positive")

    attempts: list[DesignAttempt] = []
    for _ in range(_MAX_CANDIDATES):
        required = _check_design_resources(
            length, x.size, recording_samples, budget, tuple(attempts)
        )
        small = design_candidate(x, measurement_config, regularization_lambda, length)
        large = design_candidate(x, measurement_config, regularization_lambda, 2 * length)
        evaluation = evaluate_pair(
            x, small.coefficients, large.coefficients, measurement_config, regularization_lambda
        )
        attempts.append(
            DesignAttempt(
                length,
                required,
                evaluation,
                small.imaginary_residual_ratio,
                large.imaginary_residual_ratio,
            )
        )
        # 比較用の大きい係数は評価後に解放し、採用する全係数だけを保持する。
        del large
        if evaluation.passed:
            coefficients = small.coefficients
            kernel = linear_convolution(x, coefficients, memory_budget_bytes=budget)
            norm1, norm2 = _norms(coefficients)
            tail1, tail2 = _norms(kernel.samples[length:])
            x.setflags(write=False)
            coefficients.setflags(write=False)
            return InverseDesign(
                measurement_config=measurement_config,
                inverse_config=inverse_config,
                excitation=x,
                coefficients=coefficients,
                effective_kernel=kernel.samples,
                fft_length=length,
                offset_samples=length // 2,
                kernel_fft_length=kernel.fft_length,
                excitation_energy=energy,
                regularization_lambda=regularization_lambda,
                planned_recording_samples=recording_samples,
                attempts=tuple(attempts),
                coefficient_l1_norm=norm1,
                coefficient_l2_norm=norm2,
                kernel_tail_l1_norm=tail1,
                kernel_tail_l2_norm=tail2,
            )
        # Rは同じx・B・λにより決まる。観測点で偏りが超過したときに
        # Mだけ増やしても解消しないため、不成立の理由と履歴を返す。
        if evaluation.regularization_bias_failed:
            raise InverseDesignError(
                "regularization bias exceeds the numerical acceptance limit",
                attempts=tuple(attempts),
            )
        del small
        length *= 2
    raise InverseDesignError(
        "no inverse filter met all criteria within four candidates", attempts=tuple(attempts)
    )


def estimate_impulse_response(recording: np.ndarray, design: InverseDesign) -> ImpulseResponse:
    """生録音yへ受入済みqを完全な線形畳み込みで適用し、全長zを返す。

    長さはNy+M−1で、適用用FFT長Pを別に選びqを再変換する。全ゼロ録音も
    数学的には全ゼロの結果となるが、測定成功とは判定しない。録音の尾部欠落を
    検出・復元できるとはせず、取得成功や必要長の確認は呼出し側で行う。
    """
    if not isinstance(design, InverseDesign):
        raise TypeError("design must be an InverseDesign")
    if not design.attempts or not design.attempts[-1].evaluation.passed:
        raise ValueError("design must have a passing numerical acceptance record")
    if (
        design.coefficients.size != design.fft_length
        or design.offset_samples != design.fft_length // 2
    ):
        raise ValueError("design coefficients and known offset must match its FFT length")
    convolution = linear_convolution(
        recording,
        design.coefficients,
        memory_budget_bytes=design.inverse_config.memory_budget_bytes,
    )
    raw = to_analysis_samples(recording, name="recording")
    raw.setflags(write=False)
    return ImpulseResponse(
        samples=convolution.samples,
        recording=raw,
        design=design,
        fft_length=convolution.fft_length,
        estimated_workspace_bytes=convolution.estimated_workspace_bytes,
    )
