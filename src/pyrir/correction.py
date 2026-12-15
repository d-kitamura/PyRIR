"""明示選択した事前校正による時間座標・周波数位相の派生補正。

zの値・長さ・原点情報は保持し、t'=t−τ_loop、H'=H exp(+j2πfτ_loop)
を別の結果として返す。API報告遅延・前無音・既知Dを重ねて差し引かない。
補正は常に暫定で、物理的な直接音や純粋な空気伝搬時間を認定しない。
"""

import math
from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray

from pyrir.analysis import FrequencyResponse, _SpectrumArrays
from pyrir.arrays import Float64Array
from pyrir.calibration import (
    DELAY_PATH_POLICY,
    AcquisitionContext,
    CalibrationCompatibility,
    LoopbackCalibration,
    check_calibration_compatibility,
)
from pyrir.calibration_policy import BoundedCalibrationAssessment, check_bounded_compatibility
from pyrir.config import _finite_real
from pyrir.delay import PeakDelayEstimate
from pyrir.windowing import IRView


class CorrectionError(ValueError):
    """補正の前提が成立しない。正常な原録音・IRを破棄する理由ではない。"""

    def __init__(self, message: str, compatibility: CalibrationCompatibility | None = None):
        self.compatibility = compatibility
        super().__init__(message)


class CorrectionMemoryError(MemoryError):
    """派生座標または位相の作業見積もりがP16を超えた。"""

    def __init__(self, estimated_workspace_bytes: int, memory_budget_bytes: int):
        self.estimated_workspace_bytes = estimated_workspace_bytes
        self.memory_budget_bytes = memory_budget_bytes
        super().__init__(
            f"correction requires an estimated {estimated_workspace_bytes} bytes, "
            f"exceeding memory_budget_bytes={memory_budget_bytes}"
        )


@dataclass(frozen=True, slots=True)
class DelayCorrection:
    """原波形への参照と、明示した校正版による新しい秒軸を保持する。

    残差は全長IRの主ピーク指標の差。viewを切り出していても、その派生列で
    遅延を再推定した値ではない。波形・未補正軸はviewに残る。
    """

    view: IRView
    estimate: PeakDelayEstimate
    calibration: LoopbackCalibration
    context: AcquisitionContext
    compatibility: CalibrationCompatibility
    times_s: Float64Array
    residual_delay_samples: float
    residual_delay_s: float
    estimated_workspace_bytes: int
    assessment: BoundedCalibrationAssessment | None = None
    # 旧校正を選んでも新しい補正は現行規則。元の校正が記録した規則とは別に保存する。
    path_policy_version: str = DELAY_PATH_POLICY

    @property
    def samples(self) -> Float64Array:
        return self.view.samples

    @property
    def correction_samples(self) -> float:
        if self.assessment is not None:
            return self.assessment.representative_samples
        return self.calibration.median_samples

    @property
    def correction_seconds(self) -> float:
        if self.assessment is not None:
            return self.assessment.representative_delay_s
        return self.calibration.delay_s


@dataclass(frozen=True, slots=True)
class CorrectedFrequencyResponse:
    """補正前の応答と位相補正後の複素列。振幅の表示値・定義マスクは保持。

    単位複素数の乗算にも丸めはあるため、abs(values)の最終bitまでの不変性は
    主張しない。magnitude_dbは理論上変化しない元の値をそのまま参照する。
    """

    response: FrequencyResponse
    correction: DelayCorrection
    values: NDArray[np.complex128]
    phase_rad: Float64Array
    estimated_workspace_bytes: int

    @property
    def frequencies_hz(self) -> Float64Array:
        return self.response.frequencies_hz

    @property
    def magnitude_db(self) -> Float64Array:
        return self.response.magnitude_db

    @property
    def phase_defined(self) -> NDArray[np.bool_]:
        return self.response.phase_defined

    @property
    def passband_mask(self) -> NDArray[np.bool_]:
        return self.response.passband_mask


def _check_budget(budget: int, estimate: int) -> None:
    if estimate > budget:
        raise CorrectionMemoryError(estimate, budget)


def apply_delay_correction(
    view: IRView,
    estimate: PeakDelayEstimate,
    calibration: LoopbackCalibration,
    context: AcquisitionContext,
    *,
    assessment: BoundedCalibrationAssessment | None = None,
) -> DelayCorrection:
    """選択した校正を照合し、元のIRを動かさず補正時間軸を作る。

    校正ID・版・構成・ブロック・経路差・暫定状態を結果から参照できる。
    初期状態はこの関数を呼ばない未補正表示。無効化時はviewへ戻ればよく、
    逆方向の補正を繰り返して丸めを蓄積しない。二重補正用の入力型は受けない。
    作業見積もり32*N byteをP16で検査する。描画・全RSSの保証ではない。
    assessmentを明示した場合だけ、同じ厳格校正を親とする検証済みD044候補の
    代表値を使う。全体のunstableと全試行は保持し、候補を自動選択しない。
    """
    if not isinstance(view, IRView) or not isinstance(estimate, PeakDelayEstimate):
        raise TypeError("view and estimate must be an IRView and a PeakDelayEstimate")
    if not isinstance(calibration, LoopbackCalibration) or not isinstance(
        context, AcquisitionContext
    ):
        raise TypeError(
            "calibration and context must be a LoopbackCalibration and AcquisitionContext"
        )
    if view.source is not estimate.source:
        raise CorrectionError("view and peak estimate must refer to the same original IR")
    if assessment is None:
        compatibility = check_calibration_compatibility(calibration, estimate, context)
        selected_delay = calibration.delay_s
        selected_samples = calibration.median_samples
    else:
        if not isinstance(assessment, BoundedCalibrationAssessment):
            raise TypeError("assessment must be a BoundedCalibrationAssessment or None")
        if assessment.calibration is not calibration:
            raise CorrectionError(
                "assessment and correction must share the same calibration object"
            )
        try:
            compatibility = check_bounded_compatibility(assessment, estimate, context)
        except ValueError as exc:
            raise CorrectionError(f"invalid bounded assessment: {exc}") from exc
        selected_delay = assessment.representative_delay_s
        selected_samples = assessment.representative_samples
    if not compatibility.can_apply:
        raise CorrectionError(
            "calibration is incompatible: " + "; ".join(compatibility.reasons), compatibility
        )
    if estimate.status != "success" or estimate.lag_samples is None:
        raise CorrectionError("a successful original-IR peak estimate is required", compatibility)

    delay = _finite_real("selected calibration delay_s", selected_delay)
    median = _finite_real("selected calibration samples", selected_samples)
    residual = _finite_real("estimate.lag_samples", estimate.lag_samples) - median
    residual_s = residual / view.sample_rate_hz
    if not math.isfinite(residual) or not math.isfinite(residual_s):
        raise CorrectionError("residual delay must be finite", compatibility)
    workspace = 32 * view.samples.size
    _check_budget(view.source.design.inverse_config.memory_budget_bytes, workspace)
    try:
        with np.errstate(over="raise", invalid="raise", under="ignore"):
            times = np.asarray(view.times_s, dtype=np.float64) - delay
    except FloatingPointError as exc:
        raise CorrectionError("corrected time coordinates must be finite", compatibility) from exc
    if not np.all(np.isfinite(times)):
        raise CorrectionError("corrected time coordinates must be finite", compatibility)
    times.setflags(write=False)
    return DelayCorrection(
        view,
        estimate,
        calibration,
        context,
        compatibility,
        times,
        residual,
        residual_s,
        workspace,
        assessment,
    )


def correct_frequency_response(
    response: FrequencyResponse, correction: DelayCorrection
) -> CorrectedFrequencyResponse:
    """同じviewの応答へ+2πfτ_loopの位相を加える。振幅・零のマスクは保持。

    遅延の整数部はDFT格子上で(k*d_integer)%Pを整数演算し、大きな角度を
    三角関数へ入れない。分数部だけk/Pを掛ける。時間列の再標本化や
    rFFTの再実行ではなく、有限列の時間座標を変えた応答の評価である。
    """
    if not isinstance(response, FrequencyResponse) or not isinstance(correction, DelayCorrection):
        raise TypeError(
            "response and correction must be uncorrected FrequencyResponse and DelayCorrection"
        )
    if response.view is not correction.view:
        raise CorrectionError("frequency response and correction must refer to the same IRView")
    budget = response.view.source.design.inverse_config.memory_budget_bytes
    values, phase, workspace = _correct_frequency_arrays(
        response, correction.correction_samples, budget
    )
    return CorrectedFrequencyResponse(response, correction, values, phase, workspace)


def _correct_frequency_arrays(
    response: FrequencyResponse | _SpectrumArrays, correction_samples: float, budget: int
) -> tuple[NDArray[np.complex128], Float64Array, int]:
    """同一測定で照合済みの参照値を、その表示に使うFFT格子で適用する。"""
    rotation, workspace = _phase_rotation(
        response.fft_length, correction_samples, budget, response.values.size
    )
    try:
        with np.errstate(over="raise", invalid="raise", under="ignore"):
            values = response.values * rotation
            if not np.all(np.isfinite(values)):
                raise CorrectionError("corrected complex response must be finite")
            phase = np.full(response.values.shape, np.nan, dtype=np.float64)
            phase[response.phase_defined] = np.angle(values[response.phase_defined])
    except FloatingPointError as exc:
        raise CorrectionError("phase correction cannot be evaluated in float64") from exc
    values.setflags(write=False)
    phase.setflags(write=False)
    return values, phase, workspace


def _phase_rotation(
    length: int, correction_samples: float, budget: int, count: int, *, first: int = 0
) -> tuple[NDArray[np.complex128], int]:
    """連続したDFT格子点 k = first, …, first + count − 1 の位相因子と作業量。"""
    delay_samples = _finite_real("correction_samples", correction_samples)
    integer = math.floor(delay_samples)
    fraction = delay_samples - integer
    remainder = integer % length
    if (length // 2) * remainder > np.iinfo(np.int64).max:
        raise CorrectionError("phase index product exceeds exact int64 arithmetic")
    workspace = 128 * count
    _check_budget(budget, workspace)
    indices = np.arange(first, first + count, dtype=np.int64)
    cycles = ((indices * remainder) % length).astype(np.float64) / length
    cycles += (indices / length) * fraction
    return np.exp(2j * np.pi * cycles), workspace
