"""D044の代表遅延候補を、取得順の全試行からオフラインで判定する。

全体の安定性と代表値の候補成立を別々に保持する。取得は行わず、
既存のunstable校正のcan_referenceを変更しない。少数の別位置は取得失敗では
ないため、既存のTrialExclusionへ入れず、代表値の計算対象からだけ分ける。
数値条件は工学的な運用規則であり、次の音響試行の開始位置を保証しない。
"""

import math
import sys
from collections.abc import Iterable
from dataclasses import dataclass, fields
from itertools import islice
from statistics import median
from typing import Literal

from pyrir.calibration import (
    DELAY_PATH_POLICY,
    AcquisitionContext,
    CalibrationCompatibility,
    LoopbackCalibration,
    LoopbackTrial,
    _check_calibration_compatibility,
    summarize_loopback,
)
from pyrir.config import CalibrationConfig
from pyrir.delay import PeakDelayEstimate

AssessmentStatus = Literal[
    "stable_provisional",
    "additional_trials_required",
    "representative_candidate",
    "rejected",
]

BOUNDED_METHOD_VERSION = "bounded-representative-v1"
INITIAL_TRIALS = 5
MAXIMUM_TRIALS = 10
_MINIMUM_DOMINANT_TRIALS = 8
_GROUP_WIDTH_SAMPLES = 0.1
_MINIMUM_DEVIATION_SAMPLES = 0.9
_MAXIMUM_DEVIATION_SAMPLES = 1.1


def _assessment_notices(
    calibration_notices: tuple[str, ...], status: AssessmentStatus
) -> tuple[str, ...]:
    """候補診断の通知規約。未取得sessionのsnapshot検査でも同じ式を使う。"""
    notices = calibration_notices + ("trial_order_caller_declared", "assessment_only_not_applied")
    if status == "representative_candidate":
        notices += ("observed_start_variation",)
    return notices


@dataclass(frozen=True, slots=True, kw_only=True)
class BoundedCalibrationAssessment:
    """全試行の通常校正と、D044による代表候補の判定結果。

    calibrationは全有効値による中央値・ばらつき・無効理由を保持する。
    representative_candidateでもcalibrationはunstableのまま。選択IDは入力の
    取得順で、非選択の有効試行を削除しない。明示選択した候補の適用時にも
    この容器を参照する。additional_trials=5は診断で、自動取得の許可ではない。
    """

    calibration: LoopbackCalibration
    method_version: str
    status: AssessmentStatus
    reasons: tuple[str, ...]
    notices: tuple[str, ...]
    initial_range_samples: float | None
    representative_trial_ids: tuple[str, ...]
    nonrepresentative_trial_ids: tuple[str, ...]
    representative_samples: float | None
    representative_delay_s: float | None
    representative_range_samples: float | None
    additional_trials: int


def _largest_groups(values: tuple[float, ...]) -> tuple[tuple[int, ...], ...]:
    """幅以内の最大集合を全て返す。同じ個数でも所属が違えば一意でない。

    最大集合は整列後の連続区間になる。間にある値を除く理由がないためである。
    各左端から最も広い有効区間を調べれば最大集合を網羅できる。隣接差による
    連結では全幅が0.1を超え得るため使わない。高々10点なので単純な二重ループ。
    """
    ordered = sorted(range(len(values)), key=values.__getitem__)
    largest: list[tuple[int, ...]] = []
    size = 0
    for left, first in enumerate(ordered):
        right = left + 1
        while right < len(ordered) and (
            values[ordered[right]] - values[first] <= _GROUP_WIDTH_SAMPLES
        ):
            right += 1
        group = tuple(sorted(ordered[left:right]))
        if len(group) > size:
            largest, size = [group], len(group)
        elif len(group) == size and group not in largest:
            largest.append(group)
    return tuple(largest)


def assess_bounded_loopback(
    trials: Iterable[LoopbackTrial],
    *,
    calibration_id: str,
    version: int,
) -> BoundedCalibrationAssessment:
    """取得順の5回または10回を、固定したD044 v1条件で評価する。

    5回が全て適格で範囲>0.1なら追加固定5回を要求する。10回の場合は初回5回が
    範囲超過であったことも必要。一意の最大集合が8回以上・幅<=0.1、残りの
    主群中央値からの絶対差が[0.9, 1.1]、群外が2回連続しない場合に限り候補を返す。
    先頭/末尾の単発差は許すが、持続的な状態変化でないと確認した意味ではない。

    入力順は呼出し側が宣言する取得順で、日時や機器の履歴を自動認証しない。
    別blockや別x/qを後付け合算して適合させない。全試行をsummarize_loopbackで
    再検査するため、保存されたstatus等を単に信じて救済する経路はない。
    閾値は入力floatで直接比較し、整数丸め・iscloseによる許容拡大をしない。
    """
    # 不正な長い/無限のiterableを最後まで消費せず、11個目で上限違反とする。
    retained = tuple(islice(trials, MAXIMUM_TRIALS + 1))
    if len(retained) not in (INITIAL_TRIALS, MAXIMUM_TRIALS):
        raise ValueError("bounded assessment requires exactly 5 or 10 chronological trials")
    calibration = summarize_loopback(
        retained,
        calibration_id=calibration_id,
        version=version,
        config=CalibrationConfig(repetitions=len(retained)),
    )
    return _assess_calibration(calibration)


def _assess_calibration(calibration: LoopbackCalibration) -> BoundedCalibrationAssessment:
    """再検査済みの厳格校正を、その同一参照のまま候補判定へ渡す。"""
    retained = calibration.trials
    initial_range = None

    def report(
        status: AssessmentStatus,
        reasons: tuple[str, ...] = (),
        selected: tuple[int, ...] = (),
        *,
        additional: int = 0,
    ) -> BoundedCalibrationAssessment:
        """統計の原本を保持し、候補が成立した場合だけ選択した値を別に付ける。"""
        chosen = tuple(retained[index] for index in selected)
        values = tuple(trial.estimate.lag_samples for trial in chosen)
        center = float(median(values)) if values else None
        selected_ids = tuple(trial.trial_id for trial in chosen)
        other_ids = (
            tuple(trial.trial_id for trial in retained if trial.trial_id not in selected_ids)
            if chosen
            else ()
        )
        return BoundedCalibrationAssessment(
            calibration=calibration,
            method_version=BOUNDED_METHOD_VERSION,
            status=status,
            reasons=tuple(reasons),
            notices=_assessment_notices(calibration.notices, status),
            initial_range_samples=initial_range,
            representative_trial_ids=selected_ids,
            nonrepresentative_trial_ids=other_ids,
            representative_samples=center,
            representative_delay_s=center / calibration.sample_rate_hz if values else None,
            representative_range_samples=max(values) - min(values) if values else None,
            additional_trials=additional,
        )

    # 予定10回の途中5回等を、完了した初回5回の校正へ読み替えない。
    if calibration.config.repetitions != len(retained):
        return report("rejected", ("planned_trial_count_mismatch",))
    # 失敗やクリッピングを取り除いて「8/8」にする救済は行わない。
    if calibration.exclusions:
        return report("rejected", ("ineligible_trials",) + calibration.reasons)
    if calibration.status not in ("stable_provisional", "unstable"):
        return report("rejected", calibration.reasons)
    if calibration.reasons not in ((), ("stability_range_exceeded",)):
        return report("rejected", calibration.reasons)

    values = tuple(trial.estimate.lag_samples for trial in retained)
    initial = values[:INITIAL_TRIALS]
    initial_range = max(initial) - min(initial)
    if len(retained) == INITIAL_TRIALS:
        if calibration.stable:
            return report("stable_provisional", selected=tuple(range(INITIAL_TRIALS)))
        return report("additional_trials_required", ("stability_range_exceeded",), additional=5)
    if initial_range <= _GROUP_WIDTH_SAMPLES:
        return report("rejected", ("initial_group_already_stable",))

    groups = _largest_groups(values)
    if len(groups[0]) < _MINIMUM_DOMINANT_TRIALS:
        return report("rejected", ("dominant_group_too_small",))
    if len(groups) != 1:
        return report("rejected", ("ambiguous_dominant_group",))
    selected = groups[0]
    center = float(median(values[index] for index in selected))
    others = tuple(index for index in range(len(retained)) if index not in selected)
    if any(
        not _MINIMUM_DEVIATION_SAMPLES <= abs(values[index] - center) <= _MAXIMUM_DEVIATION_SAMPLES
        for index in others
    ):
        return report("rejected", ("nonrepresentative_offset_out_of_range",))
    # 連続する別位置を少数の偶発差と認定しないための保守的な運用規則。
    # 中間で主群へ戻る2連続も拒否し、真の状態遷移を検出したとは主張しない。
    if any(second == first + 1 for first, second in zip(others, others[1:], strict=False)):
        return report("rejected", ("consecutive_deviations",))
    return report("representative_candidate", selected=selected)


def assess_existing_loopback(calibration: LoopbackCalibration) -> BoundedCalibrationAssessment:
    """既存校正の全試行・設定・集計値を再検査し、元の親を保持して判定する。

    統計だけを書き換えた容器を信じず、同じconfigで全試行を再集計して照合する。
    配列を複製した別の校正へ置き換えず、入力オブジェクトを正本の親として残す。
    予定回数と実数が違う完成記録は判定結果をrejectedにする。録再やIR再推定は
    行わないが、原録音の有限性・クリップと実x/qの署名は通常集計と同じく調べる。
    標準偏差だけは既存の保存検証と同じ微小な丸め差を許し、保存値を変更しない。
    判定へ使う値・状態と、代表値の規則はこの許容差で緩めない。
    """
    if not isinstance(calibration, LoopbackCalibration):
        raise ValueError("calibration must be a LoopbackCalibration")
    if not isinstance(calibration.trials, tuple) or len(calibration.trials) not in (
        INITIAL_TRIALS,
        MAXIMUM_TRIALS,
    ):
        raise ValueError("bounded assessment requires exactly 5 or 10 chronological trials")
    try:
        regenerated = summarize_loopback(
            calibration.trials,
            calibration_id=calibration.calibration_id,
            version=calibration.version,
            config=calibration.config,
            path_policy_version=calibration.path_policy_version,
        )
        for field in fields(LoopbackCalibration):
            if field.name == "trials":
                # 同じ原試行を渡して再集計した。ndarrayを含むdataclassの==は使わない。
                continue
            actual = getattr(calibration, field.name)
            expected = getattr(regenerated, field.name)
            if (
                field.name == "sample_std_samples"
                and type(actual) is float
                and type(expected) is float
            ):
                # sqrtを含む統計の環境差を、従来の保存検証と同じ式で許容する。
                # これは候補の0.1/0.9/1.1標本の閾値には使わない。
                allowance = 256 * (
                    1 + math.ceil(math.log2(len(calibration.trials)))
                ) * sys.float_info.epsilon * max(abs(actual), abs(expected)) + 8 * math.ulp(0.0)
                if math.isfinite(actual) and abs(actual - expected) <= allowance:
                    continue
            if type(actual) is not type(expected) or actual != expected:
                raise ValueError(f"calibration field is inconsistent: {field.name}")
    except (TypeError, AttributeError, OverflowError) as exc:
        raise ValueError("calibration cannot be validated from its original trials") from exc
    return _assess_calibration(calibration)


def validate_bounded_assessment(assessment: BoundedCalibrationAssessment) -> None:
    """方式・選択ID・代表値・全通知を元の厳格校正から再生成して照合する。"""
    if not isinstance(assessment, BoundedCalibrationAssessment):
        raise ValueError("assessment must be a BoundedCalibrationAssessment")
    expected = assess_existing_loopback(assessment.calibration)
    for field in fields(BoundedCalibrationAssessment):
        if field.name == "calibration":
            continue
        actual_value = getattr(assessment, field.name)
        expected_value = getattr(expected, field.name)
        if type(actual_value) is not type(expected_value) or actual_value != expected_value:
            raise ValueError(f"bounded assessment field is inconsistent: {field.name}")


def check_bounded_compatibility(
    assessment: BoundedCalibrationAssessment,
    estimate: PeakDelayEstimate,
    context: AcquisitionContext,
    *,
    path_policy_version: str = DELAY_PATH_POLICY,
) -> CalibrationCompatibility:
    """明示した代表候補を再検証し、既存の全構成・解析・取得条件を照合する。

    厳格校正そのものはunstableを保つ。検証済み候補だけは全体の不安定性を
    適用不可の理由にしないが、別block・別x/q等の検査を省かない。候補以外は
    従来のstable校正でもこの経路から適用しない。通常APIを明示的に選択する。
    """
    validate_bounded_assessment(assessment)
    candidate = assessment.status == "representative_candidate"
    compatibility = _check_calibration_compatibility(
        assessment.calibration,
        estimate,
        context,
        allow_unstable=candidate,
        path_policy_version=path_policy_version,
    )
    reasons = compatibility.reasons
    notices = compatibility.notices
    if not candidate:
        reasons = ("assessment_not_representative_candidate",) + reasons
    else:
        # assessment_only_not_appliedは診断容器の意味なので、適用通知へ転記しない。
        notices += (
            "representative_delay_selected",
            "observed_start_variation",
            "trial_order_caller_declared",
        )
    return CalibrationCompatibility(
        can_apply=not reasons,
        reasons=tuple(dict.fromkeys(reasons)),
        path_difference=compatibility.path_difference,
        notices=tuple(dict.fromkeys(notices)),
    )
